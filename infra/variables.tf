# Nothing here has a default that points at a real cloud. A variable naming a real
# subscription and carrying a default is a resource somebody applies by accident.

variable "subscription_id" {
  description = "Azure subscription the framework deploys into"
  type        = string
}

variable "tenant_id" {
  description = "Entra tenant that owns the subscription"
  type        = string
}

variable "location" {
  description = "Azure region"
  type        = string
  default     = "eastus2"
}

variable "name_prefix" {
  description = "Short prefix for every resource name"
  type        = string
  default     = "foodingest"

  validation {
    condition     = can(regex("^[a-z0-9]{4,12}$", var.name_prefix))
    error_message = "Lower case letters and digits only, four to twelve characters."
  }
}

variable "sql_server_host" {
  description = "Host name of the on premises SQL Server the runtime reaches"
  type        = string
}

variable "sql_server_database" {
  description = "Database holding the supplier invoice tables"
  type        = string
  default     = "DistributionERP"
}

variable "sql_credential_secret_name" {
  description = "Name of the Key Vault secret holding the SQL Server connection string"
  type        = string
  default     = "sql-server-connection-string"
}

variable "log_retention_days" {
  description = "Retention on the Log Analytics workspace"
  type        = number
  default     = 30

  validation {
    condition     = var.log_retention_days >= 30
    error_message = "Thirty days is the floor for reading a failed load after a weekend."
  }
}

variable "sftp_credential_secret_name" {
  description = "Key Vault secret holding the SFTP private key for the point of sale drops"
  type        = string
  default     = "sftp-pos-private-key"
}

variable "portal_client_secret_name" {
  description = "Key Vault secret holding the client secret for the supplier portal OAuth app"
  type        = string
  default     = "portal-oauth-client-secret"
}

variable "portal_token_url" {
  description = "Token endpoint of the supplier portal the vendor order workflow authenticates against"
  type        = string
}

variable "portal_orders_url" {
  description = "Paged purchase order endpoint on the supplier portal"
  type        = string
}

# The three below name a real Snowflake account and the CI identity that deploys into
# it, so none of them carries a default for the same reason subscription_id does not.
variable "snowflake_organization_name" {
  description = "Snowflake organization name, the first half of the account identifier"
  type        = string
}

variable "snowflake_account_name" {
  description = "Snowflake account name, the second half of the account identifier"
  type        = string
}

variable "snowflake_ci_user" {
  description = "Snowflake user the GitHub deploy authenticates as"
  type        = string
}

variable "lake_account_name" {
  description = "Storage account holding the landing container the external stage reads"
  type        = string
}

variable "lake_container" {
  description = "Container under that account where suppliers drop files"
  type        = string
  default     = "landing"
}
