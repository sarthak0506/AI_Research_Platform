# Secrets Manager entries, created empty. Values are put outside Terraform
# (`aws secretsmanager put-secret-value`), so they never enter the state or this repository.

terraform {
  required_providers {
    aws = { source = "hashicorp/aws" }
  }
}

variable "name_prefix" {
  type = string
}

variable "names" {
  description = "The same names as in .env, e.g. JWT_SECRET."
  type        = set(string)
}

variable "recovery_window_days" {
  type    = number
  default = 7
}

resource "aws_secretsmanager_secret" "this" {
  for_each                = var.names
  name                    = "${var.name_prefix}/${each.key}"
  recovery_window_in_days = var.recovery_window_days
}

output "arns" {
  value = { for k, s in aws_secretsmanager_secret.this : k => s.arn }
}
