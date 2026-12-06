"""One planted defect per dbt rule, each refused by the rule written for it.

The argument is the one in ingest/infra_defects.py and ingest/snowflake_defects.py. A
rule module that reports zero findings on the real project reads identically whether
the rules are discerning or whether they never ran. So each rule gets a copy of the
project carrying a defect written for it and has to refuse that copy by name.

A rule reading two collections gets a defect per collection, and the collections here
are the dbt project and the Snowflake configuration. The reconciliation rules read both
sides, so each of those gets a defect on each side. Breaking the dbt side and breaking
the Terraform side are different failures with different owners, and a rule that only
ever sees one of them is half graded.

also_tripped is recorded rather than engineered away. A defect that trips a second rule
is usually two rules describing one mistake, which is information, and forcing every
defect to be surgical makes the defects less like the mistakes people make.
"""

import copy
import re

from ingest import dbt_rules

# A table entry in sources.yml, which sits at six spaces. The columns under it sit at
# ten, and ten spaces contain six, so anything matching this marker has to be anchored
# to the line start or it matches a column as well.
TABLE_ENTRY = "      - name: {}\n"

# Each entry is a rule name, which collection the edit lands in, a function that makes
# the edit, and a fragment the refusal has to name. The fragment is the point. A rule
# that refuses for the wrong reason passes a check that only counts refusals.
DEFECTS = (
    (
        "a_model_has_no_entry_in_a_schema_file",
        "project",
        lambda p: _drop_schema_entry(p, "fct_waste"),
        "fct_waste",
    ),
    (
        "a_ref_names_something_that_is_not_there",
        "project",
        lambda p: _edit_model(p, "fct_waste", "fct_food_cost_variance",
                              "fct_food_cost_varience"),
        "fct_food_cost_varience",
    ),
    (
        "the_basis_division_is_missing",
        "project",
        lambda p: _edit_model(
            p, "stg_market_prices",
            'cast(published_price as decimal(14, 6)) / cast(per_invoice_unit as decimal(14, 6))',
            'cast(published_price as decimal(14, 6))',
        ),
        "does not divide by per_invoice_unit",
    ),
    (
        "the_schema_override_is_absent",
        "project",
        lambda p: _edit_macro(p, "generate_schema_name", "custom_schema_name",
                              "custom_schema"),
        "does not read custom_schema_name",
    ),
    (
        "packages_names_something_that_cannot_be_installed",
        "project",
        lambda p: _set(p, "packages", "packages:\n  - package: dbt-labs/dbt_utils\n    version: 1.3.0\n"),
        "dbt-labs/dbt_utils",
    ),
    (
        "the_basis_threshold_disagrees_with_the_python_half",
        "project",
        lambda p: _edit(p, "project", "basis_suspect_share: 0.25",
                        "basis_suspect_share: 0.4"),
        "basis_suspect_share is 0.4",
    ),
    (
        "a_model_uses_a_var_the_project_does_not_declare",
        "project",
        lambda p: _edit_model(p, "fct_price_basis_suspects",
                              "{{ var('basis_suspect_share') }}",
                              "{{ var('basis_threshold') }}"),
        "var basis_threshold",
    ),
    # The reconciliation rules, broken from the dbt side.
    (
        "a_source_table_is_not_in_the_warehouse_configuration",
        "project",
        lambda p: _rename_source_table(p, "pos_sales", "point_of_sale"),
        "point_of_sale",
    ),
    (
        "a_source_column_is_not_on_the_table",
        "project",
        lambda p: _rename_source_column(p, "item_code", "product_id"),
        "product_id",
    ),
    (
        "a_model_schema_is_not_created_by_terraform",
        "project",
        lambda p: _edit(p, "project", "+schema: marts", "+schema: gold"),
        "model schema gold",
    ),
    (
        "the_profile_database_is_not_the_one_terraform_builds",
        "project",
        lambda p: _edit(p, "profiles", "database: FOODINGEST_INGEST",
                        "database: FOODINGEST_WAREHOUSE"),
        "foodingest_warehouse",
    ),
    # And from the Terraform side. The same four rules, the other collection.
    (
        "a_source_table_is_not_in_the_warehouse_configuration",
        "configuration",
        lambda c: _edit_cfg(c, 'name     = "INVENTORY_COUNTS"', 'name     = "STOCK_COUNTS"'),
        "inventory_counts is not declared",
    ),
    (
        "a_source_column_is_not_on_the_table",
        "configuration",
        lambda c: _edit_cfg(c, 'name = "QUANTITY_UNIT"', 'name = "QTY_UNIT"'),
        "quantity_unit is not a column",
    ),
    (
        "a_model_schema_is_not_created_by_terraform",
        "configuration",
        lambda c: _edit_cfg(c, 'name     = "STAGING"', 'name     = "STG"'),
        "model schema staging",
    ),
    (
        "the_profile_database_is_not_the_one_terraform_builds",
        "configuration",
        lambda c: _edit_cfg(c, 'default     = "foodingest"', 'default     = "fooding"'),
        "fooding_ingest",
    ),
)


def _copy_project(p):
    out = copy.deepcopy(p)
    return out


def _reread(p):
    """Recompute the derived collections after an edit to a raw one.

    read_project derives source_tables and declared_schemas, and an edit to the YAML
    that did not refresh them would be graded against a stale copy. That is the shape
    of the 2026-11-14 note about a check reading a committed manifest.
    """
    p["source_tables"] = dbt_rules.source_tables(p["schema_files"].get("sources.yml", ""))
    p["declared_schemas"] = dbt_rules.declared_schemas(p["project"])
    return p


def _set(p, key, value):
    out = _copy_project(p)
    out[key] = value
    return _reread(out)


def _edit(p, key, old, new):
    out = _copy_project(p)
    if old not in out[key]:
        raise AssertionError("{} does not contain {!r}".format(key, old))
    out[key] = out[key].replace(old, new, 1)
    return _reread(out)


def _edit_model(p, model, old, new):
    out = _copy_project(p)
    sql = out["models"][model]
    if old not in sql:
        raise AssertionError("{} does not contain {!r}".format(model, old))
    out["models"][model] = sql.replace(old, new, 1)
    return _reread(out)


def _edit_macro(p, macro, old, new):
    out = _copy_project(p)
    out["macros"][macro] = out["macros"][macro].replace(old, new)
    return _reread(out)


def _drop_schema_entry(p, model):
    out = _copy_project(p)
    for name, text in out["schema_files"].items():
        if "- name: {}\n".format(model) in text:
            out["schema_files"][name] = re.sub(
                r"^  - name: {}\n(?:    .*\n|      .*\n|        .*\n|          .*\n|\n)*".format(
                    re.escape(model)
                ),
                "",
                text,
                flags=re.M,
            )
    return _reread(out)


def _rename_source_table(p, old, new):
    out = _copy_project(p)
    text = out["schema_files"]["sources.yml"]
    marker = TABLE_ENTRY.format(old)
    if marker not in text:
        raise AssertionError("sources.yml declares no table {!r}".format(old))
    out["schema_files"]["sources.yml"] = text.replace(
        marker, TABLE_ENTRY.format(new), 1
    )
    return _reread(out)


def _rename_source_column(p, old, new):
    """Rename a column inside the supplier_invoices table entry only.

    Scoped to one table because item_code appears under three of them, and a rename
    everywhere would be four findings from one edit and would make the count argument
    about the defect rather than about the rule.
    """
    out = _copy_project(p)
    text = out["schema_files"]["sources.yml"]
    head, sep, tail = text.partition(TABLE_ENTRY.format("supplier_invoices"))
    if not sep:
        raise AssertionError("sources.yml declares no supplier_invoices table")
    # Anchored to the newline. A find on the bare six space marker matches inside a
    # ten space column entry too, because the column line contains those six spaces,
    # so the next table boundary landed on the first column of this one. The rename
    # then had nothing to find and replace returned the text unchanged, and the defect
    # graded a rule against an unedited project while reporting that it was planted.
    nxt = tail.find("\n" + TABLE_ENTRY.format("").rstrip("\n"))
    body, rest = (tail[:nxt], tail[nxt:]) if nxt != -1 else (tail, "")
    column = "- name: {}\n".format(old)
    if column not in body:
        raise AssertionError(
            "supplier_invoices declares no column {!r}".format(old)
        )
    body = body.replace(column, "- name: {}\n".format(new), 1)
    out["schema_files"]["sources.yml"] = head + sep + body + rest
    return _reread(out)


def _edit_cfg(cfg, old, new):
    from ingest import infra_rules

    out = dict(cfg)
    if old not in out["text"]:
        raise AssertionError("the configuration does not contain {!r}".format(old))
    out["text"] = out["text"].replace(old, new, 1)
    out["blocks"] = infra_rules.parse_blocks(out["text"])
    return out


def grade(project, configuration):
    """Run every defect against its own rule and report what happened."""
    rules = {r.__name__: r for r, _ in dbt_rules.RULES}
    project_rule_names = {r.__name__ for r, _ in dbt_rules.PROJECT_RULES}
    rows = []
    for rule_name, collection, edit, expected in DEFECTS:
        rule = rules[rule_name]
        if collection == "project":
            broken_project = edit(project)
            broken_cfg = configuration
        else:
            broken_project = project
            broken_cfg = edit(configuration)

        if rule_name in project_rule_names:
            details = rule(broken_project)
        else:
            details = rule(broken_project, broken_cfg)

        blob = " ".join(details).lower()
        others = []
        for other_name, other in sorted(rules.items()):
            if other_name == rule_name:
                continue
            if other_name in project_rule_names:
                hit = other(broken_project)
            else:
                hit = other(broken_project, broken_cfg)
            if hit:
                others.append(other_name)

        rows.append(
            {
                "rule": rule_name,
                "collection": collection,
                "planted": True,
                "refused": bool(details),
                "expected_detail_found": expected.lower() in blob,
                "expected": expected,
                "findings": len(details),
                "also_tripped": len(others),
                "also_tripped_rules": others,
            }
        )
    return rows


def coverage(rows):
    """Per rule, how many of its collections carry a defect and whether they differ."""
    out = {}
    for row in rows:
        entry = out.setdefault(
            row["rule"],
            {"collections_read": dbt_rules.COLLECTIONS_READ[row["rule"]],
             "collections_covered": 0, "defects": 0, "distinct_details": set()},
        )
        entry["defects"] += 1
        entry["collections_covered"] += 1
        entry["distinct_details"].add(row["expected"])
    for entry in out.values():
        entry["distinct_details"] = len(entry["distinct_details"])
    return out
