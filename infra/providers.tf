terraform {
  required_version = ">= 1.6.0"

  required_providers {
    azurerm = {
      source  = "hashicorp/azurerm"
      version = "~> 4.14"
    }
  }
}

# No backend block yet. A remote state container is itself a resource in the
# subscription this configuration has no trust for, so declaring one here would make
# even terraform init need credentials.
#
# This is not only about convenience. Read out of terraform providers schema, both
# authorization keys on the self hosted runtime are computed and neither is marked
# sensitive. The key a node registers with therefore lands in state as plain text and
# nothing in the provider stops it reaching a plan log. State belongs in a storage
# account with restricted access and never on a laptop.
#
# TODO: add the backend in the same change that adds the federated credential.

provider "azurerm" {
  subscription_id = var.subscription_id
  tenant_id       = var.tenant_id

  features {}
}
