# The storage and logging the framework needs before anything can land. Everything in
# this file applies with no reference to the source network.

resource "azurerm_resource_group" "main" {
  name     = "${var.name_prefix}-rg"
  location = var.location
}

resource "azurerm_storage_account" "lake" {
  name                            = "${var.name_prefix}lake"
  resource_group_name             = azurerm_resource_group.main.name
  location                        = azurerm_resource_group.main.location
  account_tier                    = "Standard"
  account_replication_type        = "LRS"
  min_tls_version                 = "TLS1_2"
  allow_nested_items_to_be_public = false
  shared_access_key_enabled       = false

  # The hierarchical namespace is what makes this a Data Lake rather than blob storage.
  # A copy activity writing partitioned parquet needs real directories.
  is_hns_enabled = true
}

resource "azurerm_storage_data_lake_gen2_filesystem" "raw" {
  name               = "raw"
  storage_account_id = azurerm_storage_account.lake.id
}

resource "azurerm_log_analytics_workspace" "main" {
  name                = "${var.name_prefix}-logs"
  resource_group_name = azurerm_resource_group.main.name
  location            = azurerm_resource_group.main.location
  sku                 = "PerGB2018"
  retention_in_days   = var.log_retention_days
}

output "resource_group_name" {
  value = azurerm_resource_group.main.name
}

output "lake_filesystem_url" {
  value = "https://${azurerm_storage_account.lake.name}.dfs.core.windows.net/${azurerm_storage_data_lake_gen2_filesystem.raw.name}"
}
