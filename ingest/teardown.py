"""What a destroy removes, what it refuses, and what it leaves behind paying for itself.

There is no subscription to tear down from here, which is the same position every other
tool in this repository is in, and it gets the same treatment: read the configuration and
say what the command would do.

That turns out to be more useful than running it would be, because the interesting part
of a teardown is not the resources that go. It is the three groups that do not.

**Objects no resource declares.** Anything created by a SQL file or by a script is not
in Terraform's state, so a destroy never sees it. A destroy then removes the schema
underneath it or it does not, and either way the state and the account disagree
afterwards, which is the condition where a re-apply fails on something that already
exists.

**Consent and credentials granted by hand.** A Logic Apps API connection is a resource
and the authorisation behind it is a person clicking through a consent screen. Destroy
removes the connection. Nothing records that the consent existed, so the next apply
produces a workflow that looks deployed and fails at the first call.

**Data.** This is the one worth a lifecycle block and it does not have one. Nothing in
this configuration carries prevent_destroy, so a destroy takes the data lake filesystem,
every landing table, and the load audit, which is the record of what was loaded and
reconciled. An argument with a supplier is settled by the staged file and its trailer,
and the stage is in the storage account.

The module reports rather than decides. A portfolio repository should be destroyable in
one command and that is the point of the teardown, so the answer here is not to add
prevent_destroy to everything. It is to know which command destroys the evidence.
"""

import re

# Resource types that hold data or the record of it, and what each one holds. A destroy
# of any of these is irreversible in a way a destroy of a pipeline definition is not.
#
# The classification is by type rather than by name, because a name tells you what
# somebody called it and a type tells you what the service does with it.
DATA_BEARING = {
    "azurerm_storage_account": "blobs, which includes the staged files the reconciliation reads",
    "azurerm_storage_data_lake_gen2_filesystem": "the raw landing area",
    "snowflake_table": "rows",
    "snowflake_database": "every schema and table under it",
    "snowflake_schema": "every table in it",
    "azurerm_log_analytics_workspace": "the diagnostic history for every pipeline run",
}

# The subset of the above whose content is evidence about a past load rather than data
# that can be re-landed from the source. Losing a landing table costs a reload. Losing
# the audit costs the answer to what was loaded and whether it reconciled.
EVIDENCE_BEARING = {
    "LOAD_AUDIT": "one row per load, with the control totals and the verdict",
}

# Types whose working state is a person's consent rather than anything in the
# configuration. Destroy removes the object and nothing anywhere records that somebody
# had to authorise it.
CONSENT_BEARING = (
    "azurerm_api_connection",
    "azurerm_logic_app_standard",
    "azurerm_data_factory_integration_runtime_self_hosted",
)

LIFECYCLE = re.compile(r"lifecycle\s*\{[^}]*prevent_destroy\s*=\s*true", re.S)
RESOURCE_NAME = re.compile(r'^\s*name\s*=\s*"([^"]+)"', re.M)

# The DDL file declares which control tables are deliberately local, so the rest are
# findings rather than noise. Reading the declaration beats a list here, because a
# list here would have to be edited by whoever adds a table and they are editing
# ingest/control.py and the DDL rather than this module.
LOCAL_ONLY_DECLARATION = re.compile(r"local-only:\s*(.+)$", re.M | re.I)


def resources(cfg):
    """Every resource block, classified by what destroying it costs."""
    out = []
    for block in cfg.get("blocks") or []:
        if block.get("kind") != "resource":
            continue
        body = block.get("body", "")
        declared = RESOURCE_NAME.search(body)
        out.append(
            {
                "type": block["type"],
                "label": block.get("name"),
                "declared_name": declared.group(1) if declared else None,
                "holds": DATA_BEARING.get(block["type"]),
                "consent_behind_it": block["type"] in CONSENT_BEARING,
                "protected": bool(LIFECYCLE.search(body)),
            }
        )
    return out


def objects_no_resource_declares(cfg):
    """Tables a SQL file creates that no Terraform resource creates.

    These survive a destroy or die with the schema above them, and which of the two it
    is depends on an ordering nobody controls. Either way the state no longer describes
    the account.
    """
    sql_tables = set()
    for sql in (cfg.get("sql") or {}).values():
        sql_tables.update(
            n.upper()
            for n in re.findall(
                r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?(?:[\w$]+\.)*([\w$]+)",
                sql,
                re.I,
            )
        )
    declared = set()
    for row in resources(cfg):
        if row["type"] == "snowflake_table" and row["declared_name"]:
            declared.add(row["declared_name"].upper())
    return sorted(sql_tables - declared)


def declared_local_only(sql_dir):
    """Control tables the DDL file says are deliberately absent from the warehouse.

    SOURCES and WATERMARKS are written by scripts/onboard.py from the contracts and the
    sqlite shape is the authority for them, which the DDL file states and this reads.

    Read from the file rather than from the parsed configuration, and the reason is
    worth keeping. snowflake_rules.read_configuration strips SQL comments before storing
    the text, because its own rules read DDL and a commented out column is not a column.
    So a declaration written as a comment is gone by the time that structure is handed
    on, and the first version of this returned nothing while looking correct.
    """
    out = set()
    if sql_dir is None or not sql_dir.is_dir():
        return out
    for path in sorted(sql_dir.glob("*.sql")):
        for line in LOCAL_ONLY_DECLARATION.findall(path.read_text(encoding="utf-8")):
            out.update(n.strip().upper() for n in line.split(",") if n.strip())
    return out


def tables_only_the_local_control_model_has(cfg, control_schema, sql_dir=None):
    """Tables ingest/control.py creates that no warehouse configuration creates.

    The route wired on 2026-12-07 writes to two of these. A reviewer's queue and the
    trailing medians live in sqlite and in nothing the Terraform builds, so the
    behaviour the README describes is the behaviour of the local model rather than of a
    deployed framework. That belongs in the limitations and not in a sentence saying
    quarantine works.

    The deliberate ones are excluded by reading the DDL file's own declaration, so this
    returns the gap and not the design.
    """
    local = {
        n.upper()
        for n in re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", control_schema)
    }
    warehouse = set(objects_no_resource_declares(cfg))
    for row in resources(cfg):
        if row["type"] == "snowflake_table" and row["declared_name"]:
            warehouse.add(row["declared_name"].upper())
    return sorted(local - warehouse - declared_local_only(sql_dir))


def findings(cfg, control_schema, sql_dir=None):
    """What a reader should know before running destroy, worst first."""
    out = []
    rows = resources(cfg)

    for row in rows:
        if not row["holds"] or row["protected"]:
            continue
        evidence = EVIDENCE_BEARING.get((row["declared_name"] or "").upper())
        if evidence:
            out.append(
                {
                    "severity": "evidence",
                    "detail": "{}.{} holds {} and carries no prevent_destroy".format(
                        row["type"], row["label"], evidence
                    ),
                }
            )

    unprotected = [r for r in rows if r["holds"] and not r["protected"]]
    if unprotected:
        out.append(
            {
                "severity": "data",
                "detail": "{} of {} resources hold data and none carries"
                " prevent_destroy".format(len(unprotected), len(rows)),
            }
        )

    for name in objects_no_resource_declares(cfg):
        out.append(
            {
                "severity": "orphan",
                "detail": "{} is created by a SQL file and by no resource, so destroy"
                " never sees it and the next apply may collide with it".format(name),
            }
        )

    for name in tables_only_the_local_control_model_has(cfg, control_schema, sql_dir):
        out.append(
            {
                "severity": "local_only",
                "detail": "{} exists in the sqlite control model and in no warehouse"
                " configuration".format(name),
            }
        )

    for row in rows:
        if row["consent_behind_it"]:
            out.append(
                {
                    "severity": "consent",
                    "detail": "{}.{} works because somebody authorised it and nothing"
                    " here records that".format(row["type"], row["label"]),
                }
            )

    return out


def section(cfg, control_schema, sql_dir=None):
    rows = resources(cfg)
    found = findings(cfg, control_schema, sql_dir)
    by_severity = {}
    for item in found:
        by_severity[item["severity"]] = by_severity.get(item["severity"], 0) + 1
    return {
        "resources": len(rows),
        "data_bearing": len([r for r in rows if r["holds"]]),
        "protected_by_a_lifecycle_block": len([r for r in rows if r["protected"]]),
        "consent_behind_them": len([r for r in rows if r["consent_behind_it"]]),
        "created_by_sql_only": objects_no_resource_declares(cfg),
        "local_control_only": tables_only_the_local_control_model_has(
            cfg, control_schema, sql_dir
        ),
        "declared_local_only": sorted(declared_local_only(sql_dir)),
        "findings": len(found),
        "findings_by_severity": by_severity,
        "detail": found,
    }
