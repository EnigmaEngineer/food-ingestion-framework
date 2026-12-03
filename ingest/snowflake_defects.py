"""One planted defect per rule per collection, and the grading of what refused it.

The same argument as ingest/infra_defects.py. A rule that returns a boolean cannot be
told apart from a rule reading the wrong field, and a configuration with no findings
reads identically whether the rules are discerning or whether they never ran. So every
rule here is handed a copy of the real configuration carrying a defect written for it
and has to refuse that copy, and it has to refuse it for the stated reason rather than
for any reason at all.

A rule reading two collections gets one defect per collection. A single edit that moves
both grades neither, which is the 2026-11-23 note.
"""

import functools
import re

from ingest import snowflake_rules


def _text_only(fn):
    """Wrap a defect that edits the HCL and leaves the SQL alone."""

    @functools.wraps(fn)
    def inner(text, sql):
        return fn(text), sql

    return inner


def _sql_only(fn):
    """Wrap a defect that edits one SQL file and leaves the HCL alone."""

    @functools.wraps(fn)
    def inner(text, sql):
        return text, fn(dict(sql))

    return inner


@_text_only
def the_account_variable_gains_a_default(text):
    return text.replace(
        'variable "snowflake_account_name" {\n'
        '  description = "Snowflake account name, the second half of the account identifier"\n'
        "  type        = string\n",
        'variable "snowflake_account_name" {\n'
        '  description = "Snowflake account name, the second half of the account identifier"\n'
        "  type        = string\n"
        '  default     = "ab12345"\n',
        1,
    )


@_text_only
def a_grant_stops_managing_privileges_strictly(text):
    return text.replace(
        "  privileges                  = [\"USAGE\"]\n"
        "  strict_privilege_management = true\n",
        "  privileges                  = [\"USAGE\"]\n",
        1,
    )


@_text_only
def a_grant_gains_always_apply(text):
    return text.replace(
        '  account_role_name           = snowflake_account_role.loader.name\n'
        '  privileges                  = ["USAGE"]\n'
        "  strict_privilege_management = true\n",
        '  account_role_name           = snowflake_account_role.loader.name\n'
        '  privileges                  = ["USAGE"]\n'
        "  strict_privilege_management = true\n"
        "  always_apply                = true\n",
        1,
    )


@_text_only
def a_grant_gains_an_always_apply_trigger(text):
    return text.replace(
        '  account_role_name           = snowflake_account_role.loader.name\n'
        '  privileges                  = ["USAGE"]\n'
        "  strict_privilege_management = true\n",
        '  account_role_name           = snowflake_account_role.loader.name\n'
        '  privileges                  = ["USAGE"]\n'
        "  strict_privilege_management = true\n"
        '  always_apply_trigger        = "rerun"\n',
        1,
    )


@_text_only
def the_stage_gains_a_sas_token(text):
    return text.replace(
        "  file_format {\n",
        "  credentials {\n"
        '    azure_sas_token = "sp=rl&sv=2022-11-02&sr=c&sig=redacted"\n'
        "  }\n\n"
        "  file_format {\n",
        1,
    )


@_text_only
def the_stage_drops_its_storage_integration(text):
    return re.sub(
        r"\n\s*storage_integration = snowflake_storage_integration_azure\.lake\.name",
        "",
        text,
        count=1,
    )


@_text_only
def the_provider_stops_enabling_the_table_preview(text):
    return text.replace('    "snowflake_table_resource",\n', "", 1)


@_text_only
def the_loader_gains_delete_on_the_audit(text):
    return text.replace(
        '  privileges                  = ["INSERT", "SELECT"]',
        '  privileges                  = ["INSERT", "SELECT", "DELETE"]',
        1,
    )


@_text_only
def the_warehouse_loses_its_auto_suspend(text):
    return re.sub(r"\n\s*auto_suspend\s*=\s*60", "", text, count=1)


@_text_only
def the_warehouse_suspends_after_an_hour(text):
    return text.replace("auto_suspend        = 60", "auto_suspend        = 3600", 1)


@_text_only
def the_unit_price_column_rounds_to_cents(text):
    return text.replace(
        '    name = "UNIT_PRICE"\n    type = "NUMBER(12,4)"',
        '    name = "UNIT_PRICE"\n    type = "NUMBER(12,2)"',
        1,
    )


@_sql_only
def the_copy_gains_force(sql):
    sql["copy_into_supplier_invoices.sql"] = sql["copy_into_supplier_invoices.sql"].replace(
        "ON_ERROR = ABORT_STATEMENT", "ON_ERROR = ABORT_STATEMENT\nFORCE = TRUE", 1
    )
    return sql


@_sql_only
def the_copy_gains_purge(sql):
    sql["copy_into_supplier_invoices.sql"] = sql["copy_into_supplier_invoices.sql"].replace(
        "PURGE = FALSE", "PURGE = TRUE", 1
    )
    return sql


@_sql_only
def the_copy_continues_and_counts_the_table(sql):
    """ON_ERROR becomes CONTINUE and the audit stops reading the COPY result."""
    body = sql["copy_into_supplier_invoices.sql"]
    body = body.replace("ON_ERROR = ABORT_STATEMENT", "ON_ERROR = CONTINUE", 1)
    body = body.replace('c."rows_loaded"', 'c."rows_counted"')
    sql["copy_into_supplier_invoices.sql"] = body
    return sql


@_sql_only
def a_second_statement_continues_past_errors(sql):
    """A new file continuing past errors with no reference to the COPY result at all.

    The first defect for this rule edits the statement that already exists. This one
    adds a second file, because a rule looping over the SQL directory and a rule reading
    only the file it knows about are the same rule until a second file turns up.
    """
    sql["copy_into_inventory_counts.sql"] = (
        "COPY INTO FOODINGEST_INGEST.RAW.INVENTORY_COUNTS\n"
        "FROM @FOODINGEST_INGEST.RAW.LANDING/inventory_counts/\n"
        "ON_ERROR = CONTINUE\n"
        "PURGE = FALSE;\n"
    )
    return sql


@_sql_only
def the_audit_ddl_loses_the_files_skipped_column(sql):
    sql["control.sql"] = re.sub(
        r"\n\s{4}FILES_SKIPPED\s+NUMBER\(9,0\),", "", sql["control.sql"], count=1
    )
    return sql


@_sql_only
def the_audit_ddl_gains_a_column_the_control_table_does_not_have(sql):
    sql["control.sql"] = sql["control.sql"].replace(
        "    VERDICT          VARCHAR(16)  NOT NULL,",
        "    LOADED_BY        VARCHAR(64),\n    VERDICT          VARCHAR(16)  NOT NULL,",
        1,
    )
    return sql


DEFECTS = (
    (
        "a_snowflake_trust_variable_carries_a_default",
        "variables",
        the_account_variable_gains_a_default,
        "variable snowflake_account_name carries a default",
    ),
    (
        "a_grant_does_not_manage_privileges_strictly",
        "grants",
        a_grant_stops_managing_privileges_strictly,
        "does not set strict_privilege_management",
    ),
    (
        "a_grant_always_applies",
        "grants",
        a_grant_gains_always_apply,
        "uses always_apply",
    ),
    (
        "a_grant_always_applies",
        "grants",
        a_grant_gains_an_always_apply_trigger,
        "uses always_apply_trigger",
    ),
    (
        "the_stage_carries_a_credential",
        "stage_credentials",
        the_stage_gains_a_sas_token,
        "carries a credentials block",
    ),
    (
        "the_stage_carries_a_credential",
        "stage_integration",
        the_stage_drops_its_storage_integration,
        "names no storage integration",
    ),
    (
        "a_preview_resource_is_not_declared_in_the_provider",
        "provider",
        the_provider_stops_enabling_the_table_preview,
        "snowflake_table is a preview resource",
    ),
    (
        "the_audit_role_can_change_its_own_evidence",
        "grants",
        the_loader_gains_delete_on_the_audit,
        "gives DELETE on the load audit",
    ),
    (
        "the_warehouse_never_suspends",
        "warehouse_absent",
        the_warehouse_loses_its_auto_suspend,
        "sets no auto_suspend",
    ),
    (
        "the_warehouse_never_suspends",
        "warehouse_too_slow",
        the_warehouse_suspends_after_an_hour,
        "suspends after 3600 seconds",
    ),
    (
        "a_landing_column_rounds_finer_data",
        "tables",
        the_unit_price_column_rounds_to_cents,
        "column UNIT_PRICE has scale 2 and the generator draws 4",
    ),
    (
        "the_copy_forces_a_reload",
        "copy_sql",
        the_copy_gains_force,
        "carries FORCE on a COPY",
    ),
    (
        "the_copy_purges_the_stage",
        "copy_sql",
        the_copy_gains_purge,
        "purges the stage after a COPY",
    ),
    (
        "a_copy_continues_past_errors_without_reading_rows_loaded",
        "copy_sql_existing",
        the_copy_continues_and_counts_the_table,
        "continues past errors and never reads rows_loaded",
    ),
    (
        "a_copy_continues_past_errors_without_reading_rows_loaded",
        "copy_sql_second_file",
        a_second_statement_continues_past_errors,
        "continues past errors and never reads rows_loaded",
    ),
    (
        "the_audit_ddl_disagrees_with_the_control_table",
        "ddl_missing",
        the_audit_ddl_loses_the_files_skipped_column,
        "control.sql has no FILES_SKIPPED column",
    ),
    (
        "the_audit_ddl_disagrees_with_the_control_table",
        "ddl_extra",
        the_audit_ddl_gains_a_column_the_control_table_does_not_have,
        "control.sql declares LOADED_BY and the control table does not",
    ),
)

RULES_BY_NAME = {rule.__name__: rule for rule, _ in snowflake_rules.RULES}


def grade(cfg):
    """Apply every defect to a copy of the configuration and record what refused it."""
    rows = []
    for rule_name, collection, apply, expected in DEFECTS:
        text, sql = apply(cfg["text"], cfg["sql"])
        broken = {
            "text": text,
            "blocks": snowflake_rules.infra_rules.parse_blocks(text),
            "sql": sql,
            "audit_columns": cfg["audit_columns"],
        }
        planted = text != cfg["text"] or sql != cfg["sql"]
        own = RULES_BY_NAME[rule_name](broken)
        others = [
            other.__name__
            for other, _ in snowflake_rules.RULES
            if other.__name__ != rule_name and other(broken)
        ]
        rows.append(
            {
                "rule": rule_name,
                "collection": collection,
                "defect": apply.__name__,
                "planted": planted,
                "refused": bool(own),
                "expected": expected,
                "expected_detail_found": any(expected in d for d in own),
                # How many findings the rule returned, not only whether it returned
                # any. A defect is one targeted edit and a rule should report one
                # thing. Every count argument on the edits below survived a mutation
                # pass, because an edit that hit two grants instead of one still got
                # refused and a check reading a boolean could not tell.
                "findings": len(own),
                "detail": own[0] if own else None,
                "also_tripped": others,
            }
        )
    return rows


def coverage(rows=None):
    """Which collections each rule reads, against how many its defects edit."""
    out = {}
    for rule, reads in snowflake_rules.RULES:
        name = rule.__name__
        edited = {c for n, c, _, _ in DEFECTS if n == name}
        details = None
        if rows is not None:
            details = len({r["detail"] for r in rows if r["rule"] == name})
        out[name] = {
            "collections_read": reads,
            "collections_covered": len(edited),
            "defects": sum(1 for n, _, _, _ in DEFECTS if n == name),
            "distinct_details": details,
        }
    return out
