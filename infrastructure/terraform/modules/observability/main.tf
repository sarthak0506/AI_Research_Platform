# CloudWatch log groups (30-90 days, not the 7 a demo might pick), an error-count metric from the
# JSON logs, and the AWS Budgets alert that should exist before anything else is created.

terraform {
  required_providers {
    aws = { source = "hashicorp/aws" }
  }
}

variable "name" {
  type = string
}

variable "services" {
  type = set(string)
}

variable "log_retention_days" {
  type    = number
  default = 30
}

variable "monthly_budget_usd" {
  type = number
}

variable "budget_alert_emails" {
  description = "Who is told at 80 % (forecast) and 100 % (actual) of the budget. Set in tfvars, not here."
  type        = list(string)
  validation {
    condition     = length(var.budget_alert_emails) > 0
    error_message = "A budget alert needs at least one recipient."
  }
}

resource "aws_cloudwatch_log_group" "this" {
  for_each          = var.services
  name              = "/${var.name}/${each.key}"
  retention_in_days = var.log_retention_days
}

# The API and worker log JSON (LOG_FORMAT=json) with a "level" field.
resource "aws_cloudwatch_log_metric_filter" "errors" {
  for_each       = setintersection(var.services, ["api", "worker"])
  name           = "${each.key}-errors"
  log_group_name = aws_cloudwatch_log_group.this[each.key].name
  pattern        = "{ $.level = \"error\" }"

  metric_transformation {
    name          = "${each.key}_errors"
    namespace     = "ResearchOS/${var.name}"
    value         = "1"
    default_value = "0"
  }
}

resource "aws_budgets_budget" "monthly" {
  name         = var.name
  budget_type  = "COST"
  limit_amount = tostring(var.monthly_budget_usd)
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 80
    threshold_type             = "PERCENTAGE"
    notification_type          = "FORECASTED"
    subscriber_email_addresses = var.budget_alert_emails
  }

  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 100
    threshold_type             = "PERCENTAGE"
    notification_type          = "ACTUAL"
    subscriber_email_addresses = var.budget_alert_emails
  }
}

output "log_group_names" {
  value = { for k, g in aws_cloudwatch_log_group.this : k => g.name }
}
