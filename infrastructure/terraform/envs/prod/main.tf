# ResearchOS prod. Nothing here has been applied: `plan` it, read the plan, and only then decide.
# Design and the steps before a first apply: docs/deployment/aws-target.md.

terraform {
  required_version = ">= 1.10.0" # OpenTofu or Terraform; S3 native locking needs 1.10+

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.75"
    }
  }

  # State in S3 with native locking (no DynamoDB table). Bucket and region come from
  # backend.hcl (copy backend.hcl.example); `init -backend=false` skips this for validation.
  backend "s3" {
    key          = "researchos/prod/terraform.tfstate"
    encrypt      = true
    use_lockfile = true
  }
}

provider "aws" {
  region = var.region

  default_tags {
    tags = {
      project = "researchos"
      env     = "prod"
      owner   = var.owner
    }
  }
}

variable "region" {
  type    = string
  default = "ap-south-1"
}

variable "azs" {
  type    = list(string)
  default = ["ap-south-1a", "ap-south-1b"]
}

variable "owner" {
  description = "Team or person tag, e.g. research-platform."
  type        = string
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
  type = object({
    api        = string
    ml_service = string
    gateway    = string
    searxng    = string
    sec_runner = string
  })
}

variable "app_environment" {
  type    = map(string)
  default = {}
}

variable "valkey_auth_token" {
  description = "Set as TF_VAR_valkey_auth_token in the shell, never in a file."
  type        = string
  sensitive   = true
}

variable "budget_alert_emails" {
  type = list(string)
}

module "stack" {
  source = "../../stack"

  env                 = "prod"
  region              = var.region
  azs                 = var.azs
  github_repository   = var.github_repository
  alb_certificate_arn = var.alb_certificate_arn
  api_origin_domain   = var.api_origin_domain
  cdn_aliases         = var.cdn_aliases
  cdn_certificate_arn = var.cdn_certificate_arn
  images              = var.images
  app_environment     = var.app_environment
  valkey_auth_token   = var.valkey_auth_token
  budget_alert_emails = var.budget_alert_emails

  # prod sizing
  single_nat_gateway  = false
  rds_instance_class  = "db.t4g.small"
  rds_multi_az        = true
  valkey_node_type    = "cache.t4g.small"
  valkey_nodes        = 2
  worker_max_tasks    = 4
  use_spot_for_worker = false
  deletion_protection = true
  log_retention_days  = 90
  monthly_budget_usd  = 350
}

output "site_domain" {
  value = module.stack.site_domain
}

output "alb_dns_name" {
  value = module.stack.alb_dns_name
}

output "ecr_repository_urls" {
  value = module.stack.ecr_repository_urls
}

output "github_deploy_role_arn" {
  value = module.stack.github_deploy_role_arn
}
