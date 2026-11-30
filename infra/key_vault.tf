# The vault exists so that no connection string is ever an attribute in this
# configuration. Terraform creates the vault and grants the factory read access on it.
# The secret itself is written by hand, out of band, by somebody who has the credential.
# That is deliberate. A secret in a Terraform resource is a secret in the state file.

resource "azurerm_key_vault" "main" {
  name                       = "${var.name_prefix}-kv"
  resource_group_name        = azurerm_resource_group.main.name
  location                   = azurerm_resource_group.main.location
  tenant_id                  = var.tenant_id
  sku_name                   = "standard"
  rbac_authorization_enabled = true
  purge_protection_enabled   = true
  soft_delete_retention_days = 30
}

# TODO: this role assignment is the one thing in the repository that needs the factory
# to exist before it can be reasoned about, because the principal id is only known
# after the apply. It is correct and it has never been applied.

resource "azurerm_role_assignment" "factory_reads_secrets" {
  scope                = azurerm_key_vault.main.id
  role_definition_name = "Key Vault Secrets User"
  principal_id         = azurerm_data_factory.main.identity[0].principal_id
}
