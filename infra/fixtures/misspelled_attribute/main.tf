# A control for the configuration gate. This directory exists so that a report saying
# terraform validate found nothing can be told apart from a report where validate never
# ran. The attribute below does not exist on the resource and validate has to refuse it.
#
# Nothing here is ever applied and the values are not real.

terraform {
  required_providers {
    azurerm = {
      source  = "hashicorp/azurerm"
      version = "~> 4.14"
    }
  }
}

provider "azurerm" {
  subscription_id = "00000000-0000-0000-0000-000000000000"

  features {}
}

resource "azurerm_data_factory" "control" {
  name                = "controlfactory"
  resource_group_name = "control-rg"
  location            = "eastus2"

  # This is the planted defect. The real attribute is public_network_enabled.
  public_netowrk_enabled = true
}
