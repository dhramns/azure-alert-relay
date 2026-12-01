terraform {
  required_version = ">= 1.6.0"

  required_providers {
    azurerm = {
      source  = "hashicorp/azurerm"
      version = "~> 4.0"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
  }

  backend "azurerm" {}
}

provider "azurerm" {
  features {}

  subscription_id = var.subscription_id
}

variable "subscription_id" {
  type    = string
  default = null
}

variable "name_prefix" {
  type    = string
  default = "alertrelay"
}

variable "location" {
  type    = string
  default = "uksouth"
}

variable "min_severity" {
  description = "Highest severity number to forward (0 = only Sev0, 4 = everything)."
  type        = number
  default     = 3
}

variable "tags" {
  type    = map(string)
  default = {}
}

data "azurerm_client_config" "current" {}

resource "random_string" "suffix" {
  length  = 6
  special = false
  upper   = false
}

locals {
  suffix = random_string.suffix.result
  tags   = merge(var.tags, { managed_by = "terraform", app = "alert-relay" })
}

resource "azurerm_resource_group" "this" {
  name     = "rg-${var.name_prefix}"
  location = var.location
  tags     = local.tags
}

resource "azurerm_log_analytics_workspace" "this" {
  name                = "log-${var.name_prefix}-${local.suffix}"
  location            = var.location
  resource_group_name = azurerm_resource_group.this.name
  sku                 = "PerGB2018"
  retention_in_days   = 30
  tags                = local.tags
}

resource "azurerm_application_insights" "this" {
  name                = "appi-${var.name_prefix}-${local.suffix}"
  location            = var.location
  resource_group_name = azurerm_resource_group.this.name
  workspace_id        = azurerm_log_analytics_workspace.this.id
  application_type    = "other"
  tags                = local.tags
}

resource "azurerm_storage_account" "this" {
  name                            = "st${var.name_prefix}${local.suffix}"
  resource_group_name             = azurerm_resource_group.this.name
  location                        = var.location
  account_tier                    = "Standard"
  account_replication_type        = "LRS"
  min_tls_version                 = "TLS1_2"
  allow_nested_items_to_be_public = false
  tags                            = local.tags
}

# Webhook URLs are secrets: they live in Key Vault, and the Function reads
# them through Key Vault references using its managed identity.
resource "azurerm_key_vault" "this" {
  name                       = "kv-${var.name_prefix}-${local.suffix}"
  location                   = var.location
  resource_group_name        = azurerm_resource_group.this.name
  tenant_id                  = data.azurerm_client_config.current.tenant_id
  sku_name                   = "standard"
  enable_rbac_authorization  = true
  purge_protection_enabled   = true
  soft_delete_retention_days = 7
  tags                       = local.tags
}

resource "azurerm_service_plan" "this" {
  name                = "asp-${var.name_prefix}"
  location            = var.location
  resource_group_name = azurerm_resource_group.this.name
  os_type             = "Linux"
  sku_name            = "Y1"
  tags                = local.tags
}

resource "azurerm_linux_function_app" "this" {
  name                       = "func-${var.name_prefix}-${local.suffix}"
  location                   = var.location
  resource_group_name        = azurerm_resource_group.this.name
  service_plan_id            = azurerm_service_plan.this.id
  storage_account_name       = azurerm_storage_account.this.name
  storage_account_access_key = azurerm_storage_account.this.primary_access_key
  https_only                 = true
  tags                       = local.tags

  identity {
    type = "SystemAssigned"
  }

  site_config {
    minimum_tls_version                    = "1.2"
    ftps_state                             = "Disabled"
    application_insights_connection_string = azurerm_application_insights.this.connection_string

    application_stack {
      python_version = "3.11"
    }
  }

  app_settings = {
    FUNCTIONS_WORKER_RUNTIME = "python"
    MIN_SEVERITY             = tostring(var.min_severity)
    NOTIFY_RESOLVED          = "true"
    TEAMS_WEBHOOK_URL        = "@Microsoft.KeyVault(VaultName=${azurerm_key_vault.this.name};SecretName=teams-webhook-url)"
    SLACK_WEBHOOK_URL        = "@Microsoft.KeyVault(VaultName=${azurerm_key_vault.this.name};SecretName=slack-webhook-url)"
    DISCORD_WEBHOOK_URL      = "@Microsoft.KeyVault(VaultName=${azurerm_key_vault.this.name};SecretName=discord-webhook-url)"
  }
}

resource "azurerm_role_assignment" "function_reads_secrets" {
  scope                = azurerm_key_vault.this.id
  role_definition_name = "Key Vault Secrets User"
  principal_id         = azurerm_linux_function_app.this.identity[0].principal_id
}

output "function_app_name" {
  value = azurerm_linux_function_app.this.name
}

output "key_vault_name" {
  description = "Add secrets teams-webhook-url / slack-webhook-url / discord-webhook-url here."
  value       = azurerm_key_vault.this.name
}

output "alerts_endpoint" {
  description = "Append ?code=<function key> and use as the action group webhook."
  value       = "https://${azurerm_linux_function_app.this.default_hostname}/api/alerts"
}
