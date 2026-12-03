terraform {
  required_version = ">= 1.6.0"

  required_providers {
    azurerm = {
      source  = "hashicorp/azurerm"
      version = "~> 4.14"
    }

    # Pinned tighter than the azurerm one and the reason was measured today. The schema
    # for snowflake_table changed shape between 2.23.0 and 2.24.0. A row access policy
    # block appeared on it and the column masking attribute became a nested block, so a
    # configuration written against the earlier minor says something different under the
    # later one. A provider that moves policy attachment between minor versions is not a
    # provider to float on.
    snowflake = {
      source  = "snowflakedb/snowflake"
      version = "~> 2.24"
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

# No credential and no private key. The account identifier and the CI user name arrive
# from variables with no defaults, and CI authenticates with a workload identity
# federation trust rather than a key this configuration could hold.
#
# TODO: needs the Snowflake trust. cloud-ids.md has the account identifier and the CI
# user name blank, so terraform plan against Snowflake has never run.
provider "snowflake" {
  organization_name = var.snowflake_organization_name
  account_name      = var.snowflake_account_name
  user              = var.snowflake_ci_user
  role              = "TERRAFORM_DEPLOY"
  authenticator     = "SNOWFLAKE_JWT"

  # snowflake_table and snowflake_table_constraint are both marked as preview features
  # in the provider schema and the provider refuses them unless they are named here.
  # terraform validate has no opinion about it. It accepted this configuration with the
  # list absent and both resources present, which makes this the kind of defect the text
  # rules exist for rather than the kind a validator catches.
  preview_features_enabled = [
    "snowflake_table_resource",
    "snowflake_table_constraint_resource",
  ]
}
