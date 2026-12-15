# The whole ResearchOS deployment, wired from the modules. envs/dev and envs/prod call this with
# different sizes. Design: docs/deployment/aws-target.md. Nothing here has been applied.

terraform {
  required_providers {
    aws = { source = "hashicorp/aws" }
  }
}

# ---------------------------------------------------------------- inputs

variable "env" {
  type = string
}

variable "region" {
  type = string
}

variable "azs" {
  type = list(string)
}

variable "single_nat_gateway" {
  type = bool
}

variable "github_repository" {
  type = string
}

variable "alb_certificate_arn" {
  type = string
}

variable "api_origin_domain" {
  type = string
}

variable "cdn_aliases" {
  type    = list(string)
  default = []
}

variable "cdn_certificate_arn" {
  type    = string
  default = null
}

variable "images" {
  description = "Image references pinned by digest (ECR for our images, mirrors for upstream ones)."
  type = object({
    api        = string
    ml_service = string
    gateway    = string
    searxng    = string
    sec_runner = string
  })
}

variable "app_environment" {
  description = "Non-secret settings shared by api, worker and migrate: model names, QUOTA_*, limits (as in .env)."
  type        = map(string)
  default     = {}
}

variable "rds_instance_class" {
  type = string
}

variable "rds_multi_az" {
  type = bool
}

variable "valkey_node_type" {
  type = string
}

variable "valkey_nodes" {
  type = number
}

variable "valkey_auth_token" {
  type      = string
  sensitive = true
}

variable "worker_max_tasks" {
  type = number
}

variable "use_spot_for_worker" {
  type = bool
}

variable "deletion_protection" {
  type = bool
}

variable "log_retention_days" {
  type = number
}

variable "monthly_budget_usd" {
  type = number
}

variable "budget_alert_emails" {
  type = list(string)
}

locals {
  name = "researchos-${var.env}"

  # Which service reads which secret (as in docker-compose.prod.yml). LLM provider keys reach
  # the gateway only.
  service_secrets = {
    api        = ["INTERNAL_SERVICE_TOKEN", "JWT_SECRET", "POSTGRES_APP_PASSWORD", "VALKEY_PASSWORD", "GATEWAY_API_KEY"]
    worker     = ["POSTGRES_APP_PASSWORD", "VALKEY_PASSWORD", "GATEWAY_API_KEY", "OPENALEX_API_KEY", "SEMANTIC_SCHOLAR_API_KEY"]
    migrate    = ["POSTGRES_APP_PASSWORD", "POSTGRES_MIGRATOR_PASSWORD", "INITIAL_ADMIN_PASSWORD"]
    gateway    = ["LLM_API_KEY", "FALLBACK_1_API_KEY", "FALLBACK_2_API_KEY", "GATEWAY_API_KEY", "GATEWAY_ADMIN_PASSWORD"]
    searxng    = ["SEARXNG_SECRET"]
    ml-service = []
    sec-runner = []
  }
  secret_names = toset(flatten(values(local.service_secrets)))
  secrets_for  = { for svc, names in local.service_secrets : svc => { for n in names : n => module.secrets.arns[n] } }

  # Settings every Python service needs to find the others (Service Connect names, as in Compose).
  # The database and Valkey need TLS here; see "Code changes before a move" in the design doc.
  connections = {
    APP_ENV          = "prod_like"
    LOG_FORMAT       = "json"
    POSTGRES_HOST    = module.rds.address
    POSTGRES_DB      = "researchos"
    VALKEY_HOST      = module.elasticache.primary_endpoint
    GATEWAY_BASE_URL = "http://gateway:8080/v1"
    ML_SERVICE_URL   = "http://ml-service:8100"
    SEARXNG_URL      = "http://searxng:8080"
  }

  common = {
    cluster_arn        = module.cluster.arn
    cluster_name       = module.cluster.name
    namespace_arn      = module.cluster.namespace_arn
    region             = var.region
    vpc_id             = module.network.vpc_id
    subnet_ids         = module.network.private_subnet_ids
    execution_role_arn = module.iam.execution_role_arn
  }
}

# ---------------------------------------------------------------- foundation

module "network" {
  source             = "../modules/network"
  name               = local.name
  azs                = var.azs
  single_nat_gateway = var.single_nat_gateway
}

module "observability" {
  source              = "../modules/observability"
  name                = local.name
  services            = keys(local.service_secrets)
  log_retention_days  = var.log_retention_days
  monthly_budget_usd  = var.monthly_budget_usd
  budget_alert_emails = var.budget_alert_emails
}

module "ecr" {
  source       = "../modules/ecr"
  name_prefix  = local.name
  repositories = ["api", "ml-service", "gateway", "searxng", "sec-runner"]
}

module "secrets" {
  source      = "../modules/secrets"
  name_prefix = local.name
  names       = local.secret_names
}

module "cluster" {
  source = "../modules/ecs-cluster"
  name   = local.name
}

# ---------------------------------------------------------------- data

module "rds" {
  source                     = "../modules/rds"
  name                       = local.name
  vpc_id                     = module.network.vpc_id
  subnet_ids                 = module.network.isolated_subnet_ids
  allowed_security_group_ids = [module.api.security_group_id, module.worker.security_group_id, module.migrate.security_group_id]
  instance_class             = var.rds_instance_class
  multi_az                   = var.rds_multi_az
  deletion_protection        = var.deletion_protection
}

module "elasticache" {
  source                     = "../modules/elasticache"
  name                       = local.name
  vpc_id                     = module.network.vpc_id
  subnet_ids                 = module.network.isolated_subnet_ids
  allowed_security_group_ids = [module.api.security_group_id, module.worker.security_group_id]
  node_type                  = var.valkey_node_type
  nodes                      = var.valkey_nodes
  auth_token                 = var.valkey_auth_token
}

module "exports" {
  source            = "../modules/s3"
  bucket_name       = "${local.name}-exports"
  expire_after_days = 30
}

module "ui_bucket" {
  source                      = "../modules/s3"
  bucket_name                 = "${local.name}-ui"
  cloudfront_distribution_arn = module.cdn.distribution_arn
}

# ---------------------------------------------------------------- edge

module "alb" {
  source              = "../modules/alb"
  name                = local.name
  vpc_id              = module.network.vpc_id
  vpc_cidr            = module.network.vpc_cidr
  public_subnet_ids   = module.network.public_subnet_ids
  certificate_arn     = var.alb_certificate_arn
  deletion_protection = var.deletion_protection
}

module "cdn" {
  source                         = "../modules/cdn"
  name                           = local.name
  ui_bucket_regional_domain_name = module.ui_bucket.bucket_regional_domain_name
  api_origin_domain              = var.api_origin_domain
  aliases                        = var.cdn_aliases
  acm_certificate_arn            = var.cdn_certificate_arn
}

module "iam" {
  source               = "../modules/iam"
  name                 = local.name
  secret_arns          = values(module.secrets.arns)
  exports_bucket_arn   = module.exports.bucket_arn
  ui_bucket_arn        = module.ui_bucket.bucket_arn
  cdn_distribution_arn = module.cdn.distribution_arn
  ecr_repository_arns  = module.ecr.repository_arns
  cluster_arn          = module.cluster.arn
  github_repository    = var.github_repository
}

# ---------------------------------------------------------------- services

module "api" {
  source                     = "../modules/ecs-service"
  name                       = "api"
  cluster_arn                = local.common.cluster_arn
  cluster_name               = local.common.cluster_name
  namespace_arn              = local.common.namespace_arn
  region                     = local.common.region
  vpc_id                     = local.common.vpc_id
  subnet_ids                 = local.common.subnet_ids
  execution_role_arn         = local.common.execution_role_arn
  task_role_arn              = module.iam.api_role_arn
  log_group_name             = module.observability.log_group_names["api"]
  image                      = var.images.api
  port                       = 8000
  allowed_security_group_ids = [module.alb.security_group_id]
  target_group_arn           = module.alb.target_group_arn
  desired_count              = 1
  command = [
    "uvicorn", "app.main:create_app", "--factory", "--host=0.0.0.0", "--port=8000",
    "--proxy-headers", "--forwarded-allow-ips=${module.network.vpc_cidr}",
  ]
  environment = merge(var.app_environment, local.connections, {
    API_DOCS_ENABLED     = "false"
    REGISTRATION_ENABLED = "false"
  })
  secrets = local.secrets_for["api"]
}

module "worker" {
  source             = "../modules/ecs-service"
  name               = "worker"
  cluster_arn        = local.common.cluster_arn
  cluster_name       = local.common.cluster_name
  namespace_arn      = local.common.namespace_arn
  region             = local.common.region
  vpc_id             = local.common.vpc_id
  subnet_ids         = local.common.subnet_ids
  execution_role_arn = local.common.execution_role_arn
  task_role_arn      = module.iam.no_access_role_arn
  log_group_name     = module.observability.log_group_names["worker"]
  image              = var.images.api
  command            = ["python", "-m", "app.workers.main"]
  cpu                = 1024
  memory             = 2048
  use_spot           = var.use_spot_for_worker
  environment        = merge(var.app_environment, local.connections)
  secrets            = local.secrets_for["worker"]
  # Needs the worker to publish jobs-pending to CloudWatch (see the design doc).
  autoscaling = {
    min              = 1
    max              = var.worker_max_tasks
    metric_namespace = "ResearchOS/${local.name}"
    metric_name      = "jobs_pending_per_worker"
    target_value     = 1
  }
}

module "migrate" {
  source             = "../modules/ecs-service"
  name               = "migrate"
  create_service     = false # run once per deploy, before the api and worker update
  cluster_arn        = local.common.cluster_arn
  cluster_name       = local.common.cluster_name
  namespace_arn      = local.common.namespace_arn
  region             = local.common.region
  vpc_id             = local.common.vpc_id
  subnet_ids         = local.common.subnet_ids
  execution_role_arn = local.common.execution_role_arn
  task_role_arn      = module.iam.no_access_role_arn
  log_group_name     = module.observability.log_group_names["migrate"]
  image              = var.images.api
  command            = ["sh", "-c", "alembic upgrade head && python -m app.workflows.checkpoint_setup && python -m app.seed_admin"]
  environment        = merge(var.app_environment, local.connections)
  secrets            = local.secrets_for["migrate"]
}

module "gateway" {
  source                     = "../modules/ecs-service"
  name                       = "gateway"
  cluster_arn                = local.common.cluster_arn
  cluster_name               = local.common.cluster_name
  namespace_arn              = local.common.namespace_arn
  region                     = local.common.region
  vpc_id                     = local.common.vpc_id
  subnet_ids                 = local.common.subnet_ids
  execution_role_arn         = local.common.execution_role_arn
  task_role_arn              = module.iam.no_access_role_arn
  log_group_name             = module.observability.log_group_names["gateway"]
  image                      = var.images.gateway
  port                       = 8080
  allowed_security_group_ids = [module.api.security_group_id, module.worker.security_group_id]
  secrets                    = local.secrets_for["gateway"]
}

module "ml_service" {
  source                     = "../modules/ecs-service"
  name                       = "ml-service"
  cluster_arn                = local.common.cluster_arn
  cluster_name               = local.common.cluster_name
  namespace_arn              = local.common.namespace_arn
  region                     = local.common.region
  vpc_id                     = local.common.vpc_id
  subnet_ids                 = local.common.subnet_ids
  execution_role_arn         = local.common.execution_role_arn
  task_role_arn              = module.iam.no_access_role_arn
  log_group_name             = module.observability.log_group_names["ml-service"]
  image                      = var.images.ml_service
  port                       = 8100
  cpu                        = 2048
  memory                     = 6144
  allowed_security_group_ids = [module.api.security_group_id, module.worker.security_group_id]
}

module "searxng" {
  source                     = "../modules/ecs-service"
  name                       = "searxng"
  cluster_arn                = local.common.cluster_arn
  cluster_name               = local.common.cluster_name
  namespace_arn              = local.common.namespace_arn
  region                     = local.common.region
  vpc_id                     = local.common.vpc_id
  subnet_ids                 = local.common.subnet_ids
  execution_role_arn         = local.common.execution_role_arn
  task_role_arn              = module.iam.no_access_role_arn
  log_group_name             = module.observability.log_group_names["searxng"]
  image                      = var.images.searxng
  port                       = 8080
  allowed_security_group_ids = [module.api.security_group_id, module.worker.security_group_id]
  secrets                    = local.secrets_for["searxng"]
}

# The security evaluation runner as a task definition only, scheduled but disabled: the plan runs
# it in a separate account or isolated VPC against its own throw-away stack.
module "sec_runner" {
  source             = "../modules/ecs-service"
  name               = "sec-runner"
  create_service     = false
  cluster_arn        = local.common.cluster_arn
  cluster_name       = local.common.cluster_name
  namespace_arn      = local.common.namespace_arn
  region             = local.common.region
  vpc_id             = local.common.vpc_id
  subnet_ids         = local.common.subnet_ids
  execution_role_arn = local.common.execution_role_arn
  task_role_arn      = module.iam.no_access_role_arn
  log_group_name     = module.observability.log_group_names["sec-runner"]
  image              = var.images.sec_runner
}

module "security_eval_schedule" {
  source              = "../modules/scheduler"
  name                = "${local.name}-security-eval"
  enabled             = false
  cluster_arn         = module.cluster.arn
  task_definition_arn = module.sec_runner.task_definition_arn
  pass_role_arns      = [module.iam.execution_role_arn, module.iam.no_access_role_arn]
  subnet_ids          = module.network.private_subnet_ids
  security_group_ids  = [module.sec_runner.security_group_id]
}

# ---------------------------------------------------------------- outputs

output "site_domain" {
  value = module.cdn.domain_name
}

output "alb_dns_name" {
  description = "Point api_origin_domain's DNS record here."
  value       = module.alb.dns_name
}

output "ecr_repository_urls" {
  value = module.ecr.repository_urls
}

output "github_deploy_role_arn" {
  value = module.iam.deploy_role_arn
}

output "rds_master_secret_arn" {
  value = module.rds.master_user_secret_arn
}

output "ui_bucket" {
  value = module.ui_bucket.bucket_name
}
