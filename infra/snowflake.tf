# Snowflake side of the framework. Nothing here has been applied.
#
# cloud-ids.md carries a blank account identifier and a blank CI user name, so there is
# no trust for this provider to authenticate against and no plan has ever been run. The
# configuration is graded the way the Azure side is graded, by terraform validate for
# the schema and by the text rules in ingest/snowflake_rules.py for the choices a
# validator has no opinion about.
#
# TODO: needs the Snowflake trust. Fill the account identifier and the CI user name in
# cloud-ids.md, add a Snowflake workload identity federation trust for this repository's
# GitHub OIDC subject, then run plan from CI. No credential is read here and none is
# read by a scheduled run.

resource "snowflake_database" "ingest" {
  name    = upper("${var.name_prefix}_ingest")
  comment = "Landing and control for the metadata driven ingestion framework"
}

resource "snowflake_schema" "raw" {
  database = snowflake_database.ingest.name
  name     = "RAW"
  comment  = "One table per contract, loaded by COPY INTO from the external stage"

  # A dropped raw schema is a reload of every source from the stage, and the files in
  # the stage are the only copy of what a supplier sent. Time travel is the thing that
  # makes that recoverable rather than a phone call.
  data_retention_time_in_days = 7
}

# staging, marts and reference are where the dbt project under dbt/ resolves its
# models. dbt parse exited zero against the Snowflake adapter with none of these
# declared, because parse grades a project against itself and the warehouse is in
# another tool. ingest/dbt_rules.py is what reads both sides.
resource "snowflake_schema" "staging" {
  database = snowflake_database.ingest.name
  name     = "STAGING"
  comment  = "dbt staging views. Casts and the market price basis conversion."

  with_managed_access = "true"
}

resource "snowflake_schema" "marts" {
  database = snowflake_database.ingest.name
  name     = "MARTS"
  comment  = "dbt marts. Food cost variance, waste and the basis suspects."

  with_managed_access = "true"
}

resource "snowflake_schema" "reference" {
  database = snowflake_database.ingest.name
  name     = "REFERENCE"
  comment  = "dbt seeds. The recipe and the standard costs, generated from ingest/generate.py."

  with_managed_access = "true"
}

resource "snowflake_schema" "control" {
  database = snowflake_database.ingest.name
  name     = "CONTROL"
  comment  = "Sources, watermarks and the load audit. Operational state, never generated"

  data_retention_time_in_days = 7
}

# The integration is what makes a credential unnecessary on the stage below. Snowflake
# holds the trust to the storage account and the stage names the integration, so the
# configuration never carries a key and neither does the state file.
#
# The per cloud resource rather than snowflake_storage_integration. The generic one is
# marked deprecated in the provider schema in favour of three typed replacements, which
# terraform validate reported on this file minutes after it was written.
resource "snowflake_storage_integration_azure" "lake" {
  name    = upper("${var.name_prefix}_lake")
  enabled = true

  azure_tenant_id           = var.tenant_id
  storage_allowed_locations = ["azure://${var.lake_account_name}.blob.core.windows.net/${var.lake_container}/"]

  # Everything outside the landing path is blocked by name. The allow list already
  # scopes the integration and this is the half that matters when somebody later points
  # a second stage at the same integration and a different container.
  storage_blocked_locations = ["azure://${var.lake_account_name}.blob.core.windows.net/curated/"]

  comment = "Reads the landing container. Consent is granted once in Entra after the first apply"
}

# The typed resource. snowflake_file_format is deprecated in favour of one per format
# and validate named it on the third pass over this file today.
resource "snowflake_file_format_csv" "supplier_csv" {
  name     = "SUPPLIER_CSV"
  database = snowflake_database.ingest.name
  schema   = snowflake_schema.raw.name

  field_delimiter                = ","
  skip_header                    = 1
  null_if                        = [""]
  compression                    = "AUTO"
  trim_space                     = false
  error_on_column_count_mismatch = true

  # A row that is short or long is a parse error and not a null. The alternative pads
  # the row out and the load succeeds carrying a record nobody wrote, which is the
  # failure the contract checks downstream cannot see because the row looks well formed.
  comment = "Supplier drops. A column count mismatch is an error rather than a pad"
}

# The typed Azure stage, and no credentials block anywhere in it. A stage carrying a
# shared access signature puts that signature in the state file, and the provider marks
# the attribute sensitive which keeps it out of a plan log and not out of state.
resource "snowflake_stage_external_azure" "landing" {
  name     = "LANDING"
  database = snowflake_database.ingest.name
  schema   = snowflake_schema.raw.name

  url                 = "azure://${var.lake_account_name}.blob.core.windows.net/${var.lake_container}/landing/"
  storage_integration = snowflake_storage_integration_azure.lake.name

  file_format {
    format_name = "${snowflake_database.ingest.name}.${snowflake_schema.raw.name}.${snowflake_file_format_csv.supplier_csv.name}"
  }

  # The typed resource has no copy_options and the deprecated one did, so ON_ERROR and
  # PURGE cannot be defaulted on the stage any more. Every COPY statement has to carry
  # them itself. That is better than it looks. A stage level default is invisible at the
  # call site and the two options decide whether a load can silently drop rows.
  #
  # PURGE off is a deliberate cost. The staged file is the only evidence of what the
  # supplier sent and the reconciliation reads its trailer. Purging on success saves
  # storage and destroys the one artifact an argument with a supplier needs.

  # Directory tables off. The listing this framework walks comes from the COPY result and
  # the audit, and a directory table is a second source of truth about the same files.
  directory {
    enable = false
  }
}

resource "snowflake_table" "supplier_invoices" {
  database = snowflake_database.ingest.name
  schema   = snowflake_schema.raw.name
  name     = "SUPPLIER_INVOICES"
  comment  = "Landed invoice lines. Shape follows contracts/supplier_invoices.yaml"

  column {
    name = "INVOICE_NO"
    type = "VARCHAR(32)"
  }

  column {
    name = "INVOICE_LINE"
    type = "NUMBER(9,0)"
  }

  column {
    name = "SUPPLIER_ID"
    type = "VARCHAR(32)"
  }

  column {
    name = "ITEM_CODE"
    type = "VARCHAR(32)"
  }

  column {
    name = "QUANTITY"
    type = "NUMBER(12,4)"
  }

  # Required by the contract and missing until 2026-12-05. A supplier switching pounds
  # for kilograms is the one drift case that passes every type check, and the defence is
  # comparing the declared unit against the arriving one. With no column to land it in,
  # the warehouse half of that defence did not exist.
  column {
    name = "QUANTITY_UNIT"
    type = "VARCHAR(8)"
  }

  # The generator draws a unit price to four decimal places. A two place column here
  # would round every row on the way in and the load would reconcile anyway, because the
  # figure the reconciliation reads is the extended cost. That is the defect found in the
  # fixture builder yesterday, arriving a second time as a column definition.
  column {
    name = "UNIT_PRICE"
    type = "NUMBER(12,4)"
  }

  column {
    name = "EXTENDED_COST"
    type = "NUMBER(14,2)"
  }

  column {
    name = "INVOICED_AT"
    type = "TIMESTAMP_NTZ(9)"
  }

}

# The primary_key block on snowflake_table is deprecated in favour of this resource, and
# validate said so on the same pass that caught the storage integration. The key is not
# decoration. It is the only mechanism that catches a payload loaded twice, which is the
# measured result in the README, so it belongs in the configuration and not in a comment.
resource "snowflake_table_constraint" "supplier_invoices_pk" {
  name     = "SUPPLIER_INVOICES_PK"
  table_id = snowflake_table.supplier_invoices.fully_qualified_name
  type     = "PRIMARY KEY"
  columns  = ["INVOICE_NO", "INVOICE_LINE"]

  # Snowflake does not enforce a primary key. It is metadata and the optimiser may rely
  # on it, which is why rely stays off: a key the loader can violate and the optimiser
  # trusts is worse than no key at all.
  rely = false
}

# The three landing tables the dbt project reads besides supplier_invoices. Only one
# table was declared while the COPY was written for one source, and the dbt models
# source four. Each shape follows its contract under contracts/ and ingest/dbt_rules.py
# is what compares the two rather than this comment.
resource "snowflake_table" "pos_sales" {
  database = snowflake_database.ingest.name
  schema   = snowflake_schema.raw.name
  name     = "POS_SALES"
  comment  = "Landed menu item sales. Shape follows contracts/pos_sales.yaml"

  column {
    name = "STORE_ID"
    type = "VARCHAR(32)"
  }

  column {
    name = "SOLD_AT"
    type = "TIMESTAMP_NTZ(9)"
  }

  column {
    name = "MENU_ITEM_ID"
    type = "VARCHAR(32)"
  }

  column {
    name = "QUANTITY_SOLD"
    type = "NUMBER(9,0)"
  }

  column {
    name = "NET_SALES"
    type = "NUMBER(14,2)"
  }
}

resource "snowflake_table" "inventory_counts" {
  database = snowflake_database.ingest.name
  schema   = snowflake_schema.raw.name
  name     = "INVENTORY_COUNTS"
  comment  = "Landed weekly physical counts. Shape follows contracts/inventory_counts.yaml"

  column {
    name = "STORE_ID"
    type = "VARCHAR(32)"
  }

  column {
    name = "COUNTED_AT"
    type = "TIMESTAMP_NTZ(9)"
  }

  column {
    name = "ITEM_CODE"
    type = "VARCHAR(32)"
  }

  column {
    name = "COUNTED_QUANTITY"
    type = "NUMBER(12,4)"
  }

  column {
    name = "QUANTITY_UNIT"
    type = "VARCHAR(8)"
  }
}

resource "snowflake_table" "market_average_prices" {
  database = snowflake_database.ingest.name
  schema   = snowflake_schema.raw.name
  name     = "MARKET_AVERAGE_PRICES"
  comment  = "Landed BLS average prices. Shape follows contracts/market_average_prices.yaml"

  column {
    name = "ITEM_CODE"
    type = "VARCHAR(32)"
  }

  column {
    name = "SERIES_ID"
    type = "VARCHAR(32)"
  }

  column {
    name = "PRICE_YEAR"
    type = "NUMBER(4,0)"
  }

  column {
    name = "PRICE_MONTH"
    type = "NUMBER(2,0)"
  }

  # Three decimal places because that is what BLS publishes. A two place column rounds
  # every row on the way in and the rounding lands in the price variance, which is the
  # same defect as the unit price column below arriving on the other side of the join.
  column {
    name = "PUBLISHED_PRICE"
    type = "NUMBER(12,3)"
  }

  column {
    name = "PUBLISHED_UNIT"
    type = "VARCHAR(8)"
  }

  # The divisor. A null here drops the row from every downstream join and a zero
  # divides, and neither is expressible as a column constraint in this provider, so
  # the refusal lives in the dbt test on stg_market_prices.
  column {
    name = "PER_INVOICE_UNIT"
    type = "NUMBER(12,4)"
  }
}

resource "snowflake_table" "load_audit" {
  database = snowflake_database.ingest.name
  schema   = snowflake_schema.control.name
  name     = "LOAD_AUDIT"
  comment  = "One row per load. Columns match ingest/control.py and the check reads both"

  column {
    name     = "LOAD_ID"
    type     = "NUMBER(18,0)"
    not_null = true
  }

  column {
    name     = "SOURCE_ID"
    type     = "VARCHAR(64)"
    not_null = true
  }

  column {
    name = "ROWS_READ"
    type = "NUMBER(18,0)"
  }

  column {
    name = "ROWS_LOADED"
    type = "NUMBER(18,0)"
  }

  column {
    name = "ROWS_QUARANTINED"
    type = "NUMBER(18,0)"
  }

  column {
    name = "CONTROL_COLUMN"
    type = "VARCHAR(64)"
  }

  column {
    name = "CONTROL_SOURCE"
    type = "NUMBER(18,6)"
  }

  column {
    name = "CONTROL_TARGET"
    type = "NUMBER(18,6)"
  }

  # queried or declared or none. A zero variance against a source that was asked and a
  # zero variance against the payload's own trailer are different evidence, and an audit
  # that cannot tell them apart invites somebody to read the second as the first.
  column {
    name = "CONTROL_BASIS"
    type = "VARCHAR(16)"
  }

  # A COPY that loaded no rows is a correct no_op when every file was already in load
  # metadata and a failure when nothing was skipped. The row count cannot separate those.
  column {
    name = "FILES_LOADED"
    type = "NUMBER(9,0)"
  }

  column {
    name = "FILES_SKIPPED"
    type = "NUMBER(9,0)"
  }

  column {
    name     = "VERDICT"
    type     = "VARCHAR(16)"
    not_null = true
  }

  column {
    name = "HIGH_WATERMARK"
    type = "VARCHAR(64)"
  }
}

resource "snowflake_warehouse" "ingest" {
  name           = upper("${var.name_prefix}_wh")
  warehouse_size = "XSMALL"
  auto_resume    = "true"

  # Sixty seconds. These loads are a few seconds of work on a schedule and the warehouse
  # sitting warm between them is the whole bill. The budget alert is in the Azure half and
  # the teardown drops this warehouse with everything else.
  auto_suspend        = 60
  initially_suspended = true
}

resource "snowflake_account_role" "loader" {
  name    = upper("${var.name_prefix}_loader")
  comment = "Role the CI deploy and the scheduled loads run as"
}

resource "snowflake_grant_privileges_to_account_role" "loader_warehouse" {
  account_role_name = snowflake_account_role.loader.name
  privileges        = ["USAGE"]

  # Read out of the provider schema rather than assumed. With this false the resource is
  # only concerned with the privileges named here, so a privilege granted by hand outside
  # Terraform survives every apply while the configuration still reads like the whole
  # picture. It costs two applies before a removal is planned, which is a provider
  # limitation and is worth paying.
  strict_privilege_management = true

  on_account_object {
    object_type = "WAREHOUSE"
    object_name = snowflake_warehouse.ingest.name
  }
}

resource "snowflake_grant_privileges_to_account_role" "loader_database" {
  account_role_name           = snowflake_account_role.loader.name
  privileges                  = ["USAGE"]
  strict_privilege_management = true

  on_account_object {
    object_type = "DATABASE"
    object_name = snowflake_database.ingest.name
  }
}

resource "snowflake_grant_privileges_to_account_role" "loader_raw" {
  account_role_name           = snowflake_account_role.loader.name
  privileges                  = ["USAGE", "CREATE TABLE"]
  strict_privilege_management = true

  on_schema {
    schema_name = "\"${snowflake_database.ingest.name}\".\"${snowflake_schema.raw.name}\""
  }
}

resource "snowflake_grant_privileges_to_account_role" "loader_stage" {
  account_role_name           = snowflake_account_role.loader.name
  privileges                  = ["USAGE"]
  strict_privilege_management = true

  on_schema_object {
    object_type = "STAGE"
    object_name = "\"${snowflake_database.ingest.name}\".\"${snowflake_schema.raw.name}\".\"${snowflake_stage_external_azure.landing.name}\""
  }
}

resource "snowflake_grant_privileges_to_account_role" "loader_audit" {
  account_role_name = snowflake_account_role.loader.name

  # No DELETE and no TRUNCATE. The audit is the record of what every load did and a role
  # that can tidy it can tidy the evidence of a load that went wrong.
  privileges                  = ["INSERT", "SELECT"]
  strict_privilege_management = true

  on_schema_object {
    object_type = "TABLE"
    object_name = "\"${snowflake_database.ingest.name}\".\"${snowflake_schema.control.name}\".\"${snowflake_table.load_audit.name}\""
  }
}
