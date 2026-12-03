"""Rules over the Snowflake configuration and the COPY statements, read as text.

The Azure side of this repository has fourteen of these and the argument for them is a
measurement from another project in this program: terraform validate caught one planted
defect in ten, and the nine it accepted were valid configurations that are wrong.

The Snowflake side needed the same treatment for a different reason, and the reason is
also measured. The first pass of validate over infra/snowflake.tf reported four
deprecated resources and no semantic complaint at all, so this provider's validate is
good at churn and silent about choices. The sharpest case is the preview feature list.
snowflake_table is marked a preview resource in the provider schema and the provider
refuses it unless the provider block names it, and validate accepted the configuration
with the list absent and the resource present.

The weakness is the same as the Azure module's. Regular expressions over HCL and over
SQL. The answer is the same too. Every rule is pointed at a copy carrying a defect
written for it and has to refuse that copy, and a rule reading two collections gets one
defect per collection.

Whole line comments are stripped before a rule looks for a literal, in the HCL and in
the SQL both, because most of these rules search for a string that also appears in the
comment explaining the line it governs.
"""

import re

from ingest import control, infra_rules

SQL_LINE_COMMENT = re.compile(r"^[ \t]*--.*$", re.M)

# Variables naming a real Snowflake account, a real CI identity or a real storage
# account. None of them may carry a default, for the reason subscription_id may not.
TRUST_VARIABLES = (
    "snowflake_organization_name",
    "snowflake_account_name",
    "snowflake_ci_user",
    "lake_account_name",
)

GRANT_TYPE = "snowflake_grant_privileges_to_account_role"

# Resource types this provider marks as preview features, read out of
# terraform providers schema -json for snowflakedb/snowflake 2.24.0 on 2026-12-02 by
# looking for the preview marker in each resource description. Eleven resources carry it
# and these are the two this configuration uses. The list is short and hand kept on
# purpose. Deriving it needs the provider downloaded and the suite runs where it is not.
PREVIEW_RESOURCES = {
    "snowflake_table": "snowflake_table_resource",
    "snowflake_table_constraint": "snowflake_table_constraint_resource",
}

# Privileges that let the holder change or remove an audit row. SELECT and INSERT are
# the whole job of a loader.
AUDIT_WRITE_AWAY = ("DELETE", "TRUNCATE", "UPDATE", "ALL PRIVILEGES", "OWNERSHIP")

# Columns a landing table must not round more coarsely than the generator draws. The
# number is the scale the generator uses and the defect it guards against is the one
# found in the fixture builder on 2026-12-01, arriving a second time as a column type.
MINIMUM_SCALE = {"UNIT_PRICE": 4, "QUANTITY": 4}


def strip_sql_comments(text):
    return SQL_LINE_COMMENT.sub("", text)


def _of_type(blocks, type_name):
    return [b for b in blocks if b["kind"] == "resource" and b["type"] == type_name]


def _list_items(value):
    """The quoted strings inside an HCL list literal, which is all these rules need."""
    if value is None:
        return []
    return re.findall(r'"([^"]*)"', value)


def _list_attr(body, name):
    """An HCL list attribute's items, whether the list is on one line or many.

    infra_rules._attr is anchored to a line and returns the first one, so a list written
    across several lines came back as a bare opening bracket and every item was
    invisible. The preview feature rule below found that on its first run against the
    real configuration, by refusing a configuration that was correct.
    """
    m = re.search(r"^\s*{}\s*=\s*\[".format(re.escape(name)), body, re.M)
    if m is None:
        return _list_items(infra_rules._attr(body, name))
    depth = 0
    start = m.end() - 1
    for i in range(start, len(body)):
        if body[i] == "[":
            depth += 1
        elif body[i] == "]":
            depth -= 1
            if depth == 0:
                return _list_items(body[start : i + 1])
    return _list_items(body[start:])


def a_snowflake_trust_variable_carries_a_default(cfg):
    """A variable naming a real account or a real identity must not have a default.

    The same defect as the Azure one and worth repeating per cloud rather than widening
    that rule, because the two configurations are read as separate text and a shared
    rule would have to be handed both.
    """
    bad = []
    for b in cfg["blocks"]:
        if b["kind"] != "variable" or b["type"] not in TRUST_VARIABLES:
            continue
        if infra_rules._attr(b["body"], "default") is not None:
            bad.append(b["type"])
    return ["variable {} carries a default".format(n) for n in bad]


def a_grant_does_not_manage_privileges_strictly(cfg):
    """Every grant sets strict_privilege_management.

    Read out of the provider schema. With it false the resource is only concerned with
    the privileges named in the configuration, so a privilege granted by hand outside
    Terraform survives every apply and the configuration still reads like the whole
    picture. That is a drift the plan output cannot show.
    """
    bad = []
    for b in _of_type(cfg["blocks"], GRANT_TYPE):
        value = infra_rules._attr(b["body"], "strict_privilege_management")
        if value is None or value.strip() != "true":
            bad.append(b["name"])
    return [
        "grant {} does not set strict_privilege_management".format(n) for n in bad
    ]


def a_grant_always_applies(cfg):
    """always_apply is refused outright.

    The provider's own description says it is not compliant with the assumption that a
    configuration converges. A repository using it has no drift signal left, because
    every plan reports a change whether anything moved or not.
    """
    bad = []
    for b in _of_type(cfg["blocks"], GRANT_TYPE):
        # Both attributes get named in the detail rather than collapsing into one
        # message. A rule with two branches and one detail string cannot be told apart
        # from a rule with one branch, which is a mistake this repository made yesterday
        # in three workflow rules at once.
        for attribute in ("always_apply", "always_apply_trigger"):
            if infra_rules._attr(b["body"], attribute) is not None:
                bad.append((b["name"], attribute))
    return ["grant {} uses {}".format(n, a) for n, a in bad]


def the_stage_carries_a_credential(cfg):
    """An external stage names a storage integration and never a token.

    The provider marks the token sensitive, which keeps it out of a plan log and does
    nothing about the state file. A stage with a shared access signature in it has put
    that signature somewhere every later apply reads.
    """
    bad = []
    for b in _of_type(cfg["blocks"], "snowflake_stage_external_azure"):
        # The two halves say different things because they are different mistakes. One
        # is a token written into the configuration. The other is a stage with no
        # declared way of reaching the account at all, which falls back to whatever the
        # session has.
        if infra_rules._has_sub_block(b["body"], "credentials"):
            bad.append((b["name"], "carries a credentials block"))
        elif infra_rules._attr(b["body"], "storage_integration") is None:
            bad.append((b["name"], "names no storage integration"))
    return ["stage {} {}".format(n, why) for n, why in bad]


def a_preview_resource_is_not_declared_in_the_provider(cfg):
    """A preview resource has to be named in preview_features_enabled.

    This is the rule with the best evidence behind it in the module. The provider
    refuses a preview resource unless the provider block lists its feature name, and
    terraform validate accepted this configuration with snowflake_table present and the
    list absent. So it is valid and it cannot apply, which is the exact category the
    text rules exist for.
    """
    # Unioned over every snowflake provider block rather than taking the last one. An
    # aliased second provider block is ordinary and the earlier version read whichever
    # came last in the concatenated text, so the answer depended on file name order.
    declared = set()
    for b in cfg["blocks"]:
        if b["kind"] == "provider" and b["type"] == "snowflake":
            declared |= set(_list_attr(b["body"], "preview_features_enabled"))
    used = {b["type"] for b in cfg["blocks"] if b["kind"] == "resource"}
    bad = []
    for resource_type, feature in sorted(PREVIEW_RESOURCES.items()):
        if resource_type in used and feature not in declared:
            bad.append((resource_type, feature))
    return [
        "{} is a preview resource and {} is not enabled".format(r, f) for r, f in bad
    ]


def the_audit_role_can_change_its_own_evidence(cfg):
    """The loader role gets INSERT and SELECT on the audit and nothing that edits it.

    An audit table is the record of what every load did. A role that can delete from it
    can delete the record of the load that went wrong, and the role that would want to
    is the one running the load.
    """
    bad = []
    for b in _of_type(cfg["blocks"], GRANT_TYPE):
        body = b["body"]
        if "load_audit" not in body:
            continue
        privileges = [p.upper() for p in _list_attr(body, "privileges")]
        for privilege in privileges:
            if privilege in AUDIT_WRITE_AWAY:
                bad.append((b["name"], privilege))
    return [
        "grant {} gives {} on the load audit".format(n, p) for n, p in bad
    ]


def the_warehouse_never_suspends(cfg):
    """A warehouse used by scheduled loads suspends, and auto_suspend says how fast.

    These loads are seconds of work on a schedule. A warehouse left warm between them is
    the whole bill and the default on this resource is not a number this repository
    chose.
    """
    bad = []
    for b in _of_type(cfg["blocks"], "snowflake_warehouse"):
        value = infra_rules._attr(b["body"], "auto_suspend")
        if value is None:
            bad.append((b["name"], "sets no auto_suspend"))
            continue
        try:
            seconds = int(value.strip())
        except ValueError:
            bad.append((b["name"], "has an auto_suspend that is not a number"))
            continue
        if seconds <= 0:
            bad.append((b["name"], "never suspends"))
        elif seconds > 600:
            bad.append((b["name"], "suspends after {} seconds".format(seconds)))
    return ["warehouse {} {}".format(n, why) for n, why in bad]


def a_landing_column_rounds_finer_data(cfg):
    """A landing column must not have a smaller scale than the generator draws.

    This is yesterday's defect arriving as a column definition. The fixture builder
    rounded a four decimal unit price to two and every load reconciled anyway, because
    the figure the reconciliation reads is a two place extended cost. A NUMBER(12,2)
    here does the same thing in the warehouse and the same reconciliation stays quiet.
    """
    bad = []
    for b in _of_type(cfg["blocks"], "snowflake_table"):
        for match in re.finditer(
            r'name\s*=\s*"([A-Z_]+)"\s*\n\s*type\s*=\s*"NUMBER\(\d+,(\d+)\)"', b["body"]
        ):
            # The precision group is not captured. An earlier version bound it to an
            # underscore and a mutation pass could move its index to anything at all,
            # because the value was discarded. A group nothing reads is a group nothing
            # should capture.
            name, scale = match.group(1), int(match.group(2))
            floor = MINIMUM_SCALE.get(name)
            if floor is not None and scale < floor:
                bad.append((b["name"], name, scale, floor))
    return [
        "table {} column {} has scale {} and the generator draws {}".format(t, c, s, f)
        for t, c, s, f in bad
    ]


def the_copy_forces_a_reload(cfg):
    """No committed COPY statement carries FORCE.

    FORCE ignores load metadata, so a retry after a partial failure reads every file
    again and duplicates everything that already landed. It is the correct flag for a
    deliberate backfill and the wrong one to leave in a scheduled statement.
    """
    bad = []
    for name, text in sorted(cfg["sql"].items()):
        if re.search(r"\bFORCE\s*=\s*TRUE\b", text, re.I):
            bad.append(name)
    return ["{} carries FORCE on a COPY".format(n) for n in bad]


def the_copy_purges_the_stage(cfg):
    """No committed COPY purges the files it read.

    The staged file is the only evidence of what the supplier sent and the
    reconciliation reads its trailer. PURGE on success saves storage and deletes the one
    artifact a disagreement with a supplier needs.
    """
    bad = []
    for name, text in sorted(cfg["sql"].items()):
        if re.search(r"\bPURGE\s*=\s*TRUE\b", text, re.I):
            bad.append(name)
    return ["{} purges the stage after a COPY".format(n) for n in bad]


def a_copy_continues_past_errors_without_reading_rows_loaded(cfg):
    """ON_ERROR = CONTINUE is allowed only where the audit reads rows_loaded.

    CONTINUE loads the rows that parsed and returns a status a caller reads as success.
    The only place the shortfall appears is rows_parsed against rows_loaded in the
    COPY's own result, so a statement that continues and then counts the target table
    has dropped rows and recorded a clean load.
    """
    bad = []
    for name, text in sorted(cfg["sql"].items()):
        if not re.search(r"ON_ERROR\s*=\s*CONTINUE", text, re.I):
            continue
        # The quoted lower case spelling and not the bare word. RESULT_SCAN gives a
        # COPY's result columns back in lower case and they have to be quoted to be
        # read, so that spelling is the only thing that proves the statement read the
        # COPY rather than the target table. The first version of this searched for the
        # bare word with the case ignored, which also matched ROWS_LOADED in the audit
        # table's own insert list, so a statement that stopped reading the COPY result
        # entirely still passed. Its own planted defect caught that.
        if '"rows_loaded"' not in text:
            bad.append(name)
    return [
        "{} continues past errors and never reads rows_loaded".format(n) for n in bad
    ]


def the_audit_ddl_disagrees_with_the_control_table(cfg):
    """The SQL DDL and the sqlite schema name the same audit columns.

    Two hand maintained copies of one schema drift and the drift is silent, because the
    sqlite one is what every check in this repository exercises and the Snowflake one is
    what a load would actually write to. The sqlite schema is the authority and this
    rule is the only thing comparing them.
    """
    ddl = cfg["sql"].get("control.sql")
    if ddl is None:
        return ["control.sql is missing and it is the only DDL for the audit table"]
    body = re.search(r"LOAD_AUDIT\s*\((.*?)\n\);", ddl, re.S)
    if body is None:
        return ["control.sql has no LOAD_AUDIT definition a rule can read"]
    in_ddl = {
        m.group(1).upper()
        for m in re.finditer(r"^\s{4}([A-Z_]+)\s", body.group(1), re.M)
    }
    expected = {name.upper() for name in cfg["audit_columns"]}
    missing = sorted(expected - in_ddl)
    extra = sorted(in_ddl - expected)
    out = ["control.sql has no {} column".format(c) for c in missing]
    out += ["control.sql declares {} and the control table does not".format(c) for c in extra]
    return out


RULES = (
    (a_snowflake_trust_variable_carries_a_default, 1),
    (a_grant_does_not_manage_privileges_strictly, 1),
    (a_grant_always_applies, 1),
    (the_stage_carries_a_credential, 2),
    (a_preview_resource_is_not_declared_in_the_provider, 1),
    (the_audit_role_can_change_its_own_evidence, 1),
    (the_warehouse_never_suspends, 2),
    (a_landing_column_rounds_finer_data, 1),
    (the_copy_forces_a_reload, 1),
    (the_copy_purges_the_stage, 1),
    (a_copy_continues_past_errors_without_reading_rows_loaded, 2),
    (the_audit_ddl_disagrees_with_the_control_table, 2),
)


def audit_columns():
    """Column names in load_audit, read off the sqlite schema rather than listed here.

    A list in this module would be a third copy of the schema and the rule above exists
    because two is already one too many.
    """
    body = re.search(r"CREATE TABLE IF NOT EXISTS load_audit \((.*?)\n\);", control.SCHEMA, re.S)
    return [
        m.group(1)
        for m in re.finditer(r"^\s{4}([a-z_]+)\s", body.group(1), re.M)
    ]


def read_configuration(infra_dir, sql_dir=None):
    """Every .tf in a directory plus every .sql under infra/snowflake.

    glob is not recursive and that is wanted, because infra/fixtures holds a
    deliberately broken configuration for the terraform control and a rule reading it
    would refuse the real repository.
    """
    text = "\n".join(
        sorted(p.read_text(encoding="utf-8") for p in sorted(infra_dir.glob("*.tf")))
    )
    if sql_dir is None:
        sql_dir = infra_dir / "snowflake"
    sql = {}
    if sql_dir.is_dir():
        for path in sorted(sql_dir.glob("*.sql")):
            sql[path.name] = strip_sql_comments(path.read_text(encoding="utf-8"))
    return {
        "text": text,
        "blocks": infra_rules.parse_blocks(text),
        "sql": sql,
        "audit_columns": audit_columns(),
    }


def findings(cfg):
    out = []
    for rule, _ in RULES:
        for detail in rule(cfg):
            out.append({"rule": rule.__name__, "detail": detail})
    return out
