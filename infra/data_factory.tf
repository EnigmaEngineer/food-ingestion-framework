# The factory, the runtime that reaches the source network, and the one pipeline that
# does the incremental copy. The copy activity is in infra/pipelines/ as JSON rather
# than inline, because an activity list inline is a wall of escaped quotes nobody reads.

resource "azurerm_data_factory" "main" {
  name                = "${var.name_prefix}-adf"
  resource_group_name = azurerm_resource_group.main.name
  location            = azurerm_resource_group.main.location

  identity {
    type = "SystemAssigned"
  }

  # Public network access stays on. The runtime dials out to the factory rather than
  # the other way round, so turning it off would need a private endpoint and a managed
  # virtual network, and neither is justified before anything is deployed.
  public_network_enabled = true
}

# A self hosted runtime resource creates the runtime object inside the factory. It does
# NOT install anything. A node on the source network has to be registered against it
# with an auth key, by hand, and that key is a credential this repository never holds.
# Until a node is registered the runtime reports as unavailable and every copy fails.

resource "azurerm_data_factory_integration_runtime_self_hosted" "onprem" {
  name            = "${var.name_prefix}-shir"
  data_factory_id = azurerm_data_factory.main.id
  description     = "Reaches the distribution SQL Server over the private network"
}

resource "azurerm_data_factory_linked_service_key_vault" "main" {
  name            = "ls_key_vault"
  data_factory_id = azurerm_data_factory.main.id
  key_vault_id    = azurerm_key_vault.main.id
}

resource "azurerm_data_factory_linked_service_sql_server" "erp" {
  name                     = "ls_distribution_erp"
  data_factory_id          = azurerm_data_factory.main.id
  integration_runtime_name = azurerm_data_factory_integration_runtime_self_hosted.onprem.name

  key_vault_connection_string {
    linked_service_name = azurerm_data_factory_linked_service_key_vault.main.name
    secret_name         = var.sql_credential_secret_name
  }
}

resource "azurerm_data_factory_linked_service_data_lake_storage_gen2" "lake" {
  name                 = "ls_raw_lake"
  data_factory_id      = azurerm_data_factory.main.id
  url                  = "https://${azurerm_storage_account.lake.name}.dfs.core.windows.net"
  use_managed_identity = true
}

resource "azurerm_data_factory_dataset_sql_server_table" "invoices" {
  name                = "ds_supplier_invoices_source"
  data_factory_id     = azurerm_data_factory.main.id
  linked_service_name = azurerm_data_factory_linked_service_sql_server.erp.name
  table_name          = "dbo.SupplierInvoiceLine"
}

resource "azurerm_data_factory_dataset_parquet" "invoices" {
  name                = "ds_supplier_invoices_raw"
  data_factory_id     = azurerm_data_factory.main.id
  linked_service_name = azurerm_data_factory_linked_service_data_lake_storage_gen2.lake.name
  compression_codec   = "snappy"

  azure_blob_fs_location {
    file_system = azurerm_storage_data_lake_gen2_filesystem.raw.name
    path        = "supplier_invoices"
    filename    = "part.parquet"
  }
}

# The watermark lives in the control table and not in the pipeline. The pipeline is
# handed a low and a high bound as parameters and copies the half open window between
# them. That keeps the only copy of the watermark in one place, which is the same
# reason ingest/control.py refuses to let a contract reset one.

resource "azurerm_data_factory_pipeline" "copy_invoices" {
  name            = "pl_copy_supplier_invoices_incremental"
  data_factory_id = azurerm_data_factory.main.id

  parameters = {
    watermark_low  = ""
    watermark_high = ""
  }

  activities_json = file("${path.module}/pipelines/copy_sql_server_incremental.json")
}

resource "azurerm_data_factory_trigger_schedule" "hourly" {
  name            = "tr_supplier_invoices_hourly"
  data_factory_id = azurerm_data_factory.main.id
  pipeline_name   = azurerm_data_factory_pipeline.copy_invoices.name
  frequency       = "Hour"
  interval        = 1

  # Off until a runtime node exists. A trigger that fires against an unavailable
  # runtime produces a failed run every hour and trains everybody to ignore the alert.
  activated = false
}

resource "azurerm_monitor_diagnostic_setting" "factory" {
  name                       = "adf-to-log-analytics"
  target_resource_id         = azurerm_data_factory.main.id
  log_analytics_workspace_id = azurerm_log_analytics_workspace.main.id

  enabled_log {
    category = "ActivityRuns"
  }

  enabled_log {
    category = "PipelineRuns"
  }

  enabled_log {
    category = "TriggerRuns"
  }

  enabled_metric {
    category = "AllMetrics"
  }
}
