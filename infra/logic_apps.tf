# The three Logic Apps that pick up the sources Data Factory does not reach. Each one is
# a standard logic app with its definition held as a separate JSON file, so the workflow
# can be read and graded on its own rather than through a heredoc inside Terraform.
#
# None of this has been applied. cloud-ids.md still carries a blank Tenant ID,
# Subscription ID and CI app ID, so there is no federated credential for GitHub to
# assume and no subscription to plan against.
#
# TODO: apply needs the Azure trust from cloud-ids.md. Until the CI app has a federated
# credential on this tenant, the configuration job in .github/workflows/infra.yml runs
# fmt and validate only and the deploy job stays behind its environment gate.

locals {
  # The connector each source is onboarded under in the control table. Keeping the map
  # here and the row counts out of it is deliberate. Terraform knows which transport a
  # source uses because it has to create the connection. It has no business knowing
  # anything about the contract, which is reviewed as YAML and not as HCL.
  workflow_sources = {
    pos_sales = {
      definition = "sftp_pos_sales.json"
      # Four hourly, matching the schedule in contracts/pos_sales.yaml. The poll is the
      # thing that catches a store whose drop never fired, so it is not decoration.
      recurrence_hours = 4
    }
    supplier_invoices = {
      definition       = "mailbox_supplier_invoices.json"
      recurrence_hours = 1
    }
    vendor_orders = {
      definition       = "oauth_vendor_orders.json"
      recurrence_hours = 6
    }
  }
}

resource "azurerm_service_plan" "workflows" {
  name                = "${var.name_prefix}-wf-plan"
  resource_group_name = azurerm_resource_group.main.name
  location            = azurerm_resource_group.main.location
  os_type             = "Windows"

  # WS1 is the smallest workflow standard tier. Consumption would be cheaper per run and
  # it cannot reach the integration runtime's virtual network, which is the whole reason
  # the SFTP host is reachable at all.
  sku_name = "WS1"
}

resource "azurerm_storage_account" "workflows" {
  name                            = "${var.name_prefix}wfstate"
  resource_group_name             = azurerm_resource_group.main.name
  location                        = azurerm_resource_group.main.location
  account_tier                    = "Standard"
  account_replication_type        = "LRS"
  min_tls_version                 = "TLS1_2"
  allow_nested_items_to_be_public = false

  # Workflow standard keeps its run history here and the host needs the access key for
  # it, which is why this account cannot disable shared keys the way the lake does.
  shared_access_key_enabled = true
}

resource "azurerm_logic_app_standard" "source" {
  for_each = local.workflow_sources

  name                       = "${var.name_prefix}-${replace(each.key, "_", "-")}"
  resource_group_name        = azurerm_resource_group.main.name
  location                   = azurerm_resource_group.main.location
  app_service_plan_id        = azurerm_service_plan.workflows.id
  storage_account_name       = azurerm_storage_account.workflows.name
  storage_account_access_key = azurerm_storage_account.workflows.primary_access_key
  https_only                 = true

  identity {
    type = "SystemAssigned"
  }

  app_settings = {
    FUNCTIONS_WORKER_RUNTIME  = "node"
    WORKFLOWS_SUBSCRIPTION_ID = var.subscription_id
    WORKFLOWS_TENANT_ID       = var.tenant_id
    LAKE_FILESYSTEM_URL       = "https://${azurerm_storage_account.lake.name}.dfs.core.windows.net/${azurerm_storage_data_lake_gen2_filesystem.raw.name}"
    SOURCE_ID                 = each.key
    RECURRENCE_HOURS          = each.value.recurrence_hours
    KEY_VAULT_URI             = azurerm_key_vault.main.vault_uri
    # The workflow reads its own secret name and never a secret. A Logic App resolving a
    # Key Vault reference at runtime is the only arrangement here where no credential is
    # written into a file anybody can read.
    SFTP_SECRET_NAME          = var.sftp_credential_secret_name
    PORTAL_CLIENT_SECRET_NAME = var.portal_client_secret_name
    WORKFLOW_DEFINITION_FILE  = each.value.definition
  }

  site_config {
    ftps_state             = "Disabled"
    min_tls_version        = "1.2"
    always_on              = false
    vnet_route_all_enabled = true
  }
}

resource "azurerm_key_vault_access_policy" "workflows" {
  for_each = azurerm_logic_app_standard.source

  key_vault_id = azurerm_key_vault.main.id
  tenant_id    = var.tenant_id
  object_id    = each.value.identity[0].principal_id

  # Get and List and nothing else. A workflow that can set a secret can rotate the
  # credential it authenticates with, which is how a pipeline locks itself out.
  secret_permissions = ["Get", "List"]
}

resource "azurerm_monitor_diagnostic_setting" "workflows" {
  for_each = azurerm_logic_app_standard.source

  name                       = "${each.value.name}-diag"
  target_resource_id         = each.value.id
  log_analytics_workspace_id = azurerm_log_analytics_workspace.main.id

  enabled_log {
    category = "FunctionAppLogs"
  }

  # enabled_metric and not metric. terraform validate on this file reported metric as
  # deprecated in favour of it and due for removal in provider v5, which is one minor
  # version of the pin away. A warning nobody reads becomes an error on an upgrade
  # nobody planned.
  enabled_metric {
    category = "AllMetrics"
  }
}

output "logic_app_names" {
  value = [for app in azurerm_logic_app_standard.source : app.name]
}
