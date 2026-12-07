"""One planted defect per report rule, each refused by the rule written for it.

The argument is the one in ingest/dbt_defects.py and ingest/infra_defects.py and
ingest/snowflake_defects.py. A rule module reporting zero findings on the real artifact
reads identically whether the rules are discerning or whether they never ran, and this
module is the difference.

A rule reading two collections gets a defect on each. The collections here are the
report, which is the TMDL model together with report.json, and the dbt project. A
column renamed in the model and a column renamed in the mart are different mistakes
with different owners, and a rule that only ever sees one of them is half graded.

also_tripped is recorded rather than engineered away. A defect that trips a second rule
is usually two rules describing one mistake, which is information, and forcing every
defect to be surgical makes the defects less like the mistakes people make.
"""

import copy
import json
import re

from ingest import report_rules


def _model(r, replace, with_text, count=1):
    """A copy of the report whose model text carries one edit, re-parsed.

    Re-parsed rather than patched, because the parsed tables and measures are what the
    rules read and an edit to the text alone would be invisible to every one of them.
    That mistake is the reason this helper exists instead of a dict update at each site.
    """
    out = dict(r)
    text = r["model_text"]
    assert text.count(replace) == count, (
        "the marker {!r} appears {} times and the defect expects {}".format(
            replace, text.count(replace), count
        )
    )
    text = text.replace(replace, with_text)
    out["model_text"] = text
    out["tables"] = report_rules.model_tables(text)
    out["measures"] = report_rules.model_measures(text)
    out["relationships"] = report_rules.model_relationships(text)
    return out


def _report_json(r, mutate):
    out = dict(r)
    parsed = copy.deepcopy(r["report"])
    mutate(parsed)
    out["report"] = parsed
    out["report_text"] = json.dumps(parsed, indent=2)
    return out


def _rebind(parsed, page_name, visual_name, field):
    for page in parsed["pages"]:
        if page["name"] != page_name:
            continue
        for visual in page["visuals"]:
            if visual["name"] == visual_name:
                visual["fields"][0] = field
                return
    raise AssertionError("no visual {} on page {}".format(visual_name, page_name))


def _drop_mart_column(marts, mart, column):
    out = {k: set(v) for k, v in marts.items()}
    assert column in out[mart], "{} does not select {}".format(mart, column)
    out[mart].discard(column)
    return out


def _rename_mart(marts, old, new):
    out = {k: set(v) for k, v in marts.items()}
    out[new] = out.pop(old)
    return out


# Each entry is a rule name, which collection the edit lands in, a function that makes
# the edit, and a fragment the refusal has to name. The fragment is the point. A rule
# that refuses for the wrong reason passes a check that only counts refusals.
#
# The edit takes the report and the marts and returns both, because the reconciliation
# rules read one of each and a defect on the dbt side has to leave the report alone.
DEFECTS = (
    (
        "a_measure_references_a_column_the_model_does_not_define",
        "report",
        lambda r, m: (
            _model(r, "SUM(fct_food_cost_variance[usage_variance])",
                   "SUM(fct_food_cost_variance[usage_var])"),
            m,
        ),
        "usage_var",
    ),
    (
        "a_measure_references_a_measure_that_is_not_there",
        "report",
        lambda r, m: (
            _model(r, "[Total Variance] - [Usage Variance] - [Price Variance]",
                   "[Total Variance] - [Usage Var] - [Price Variance]"),
            m,
        ),
        "Usage Var",
    ),
    (
        # The defect this module exists for. Power BI renders it, the number is in a
        # plausible range, and no validator anywhere has an opinion about it.
        "a_share_measure_averages_a_per_row_ratio",
        "report",
        lambda r, m: (
            _model(
                r,
                "\t\t\tDIVIDE(\n\t\t\t\tSUM(fct_food_cost_variance[price_variance]),"
                "\n\t\t\t\tSUM(fct_food_cost_variance[purchase_cost])\n\t\t\t)",
                "\t\t\tAVERAGE(fct_food_cost_variance[price_gap_share])",
            ),
            m,
        ),
        "AVERAGE",
    ),
    (
        "a_division_is_written_with_the_operator",
        "report",
        lambda r, m: (
            _model(
                r,
                "\t\t\tDIVIDE(\n\t\t\t\tSUM(fct_food_cost_variance[price_variance]),"
                "\n\t\t\t\tSUM(fct_food_cost_variance[purchase_cost])\n\t\t\t)",
                "\t\t\tSUM(fct_food_cost_variance[price_variance])"
                " / SUM(fct_food_cost_variance[purchase_cost])",
            ),
            m,
        ),
        "the operator",
    ),
    (
        "a_relationship_names_a_column_that_is_not_on_its_table",
        "report",
        lambda r, m: (
            _model(r, "fromColumn: fct_waste.item_code",
                   "fromColumn: fct_waste.item_id"),
            m,
        ),
        "item_id",
    ),
    (
        # A blank card in the same font as a real one, which is the whole reason the
        # report is graded separately from the model.
        "a_visual_binds_a_field_the_model_does_not_define",
        "report",
        lambda r, m: (
            _report_json(
                r,
                lambda p: _rebind(p, "Food cost", "price-gap",
                                  "fct_food_cost_variance.Price Gap Pct"),
            ),
            m,
        ),
        "Price Gap Pct",
    ),
    (
        # The model side of the same blank card. A measure dropped from the model leaves
        # every visual bound to it rendering nothing, and the report is unchanged, so
        # the review of the report diff shows no edit at all.
        "a_visual_binds_a_field_the_model_does_not_define",
        "model",
        lambda r, m: (
            _model(r, "measure 'Rows Quarantined' =", "measure 'Rows Held' ="),
            m,
        ),
        "Rows Quarantined",
    ),
    (
        "a_model_table_is_not_a_mart_or_a_control_table",
        "report",
        lambda r, m: (_model(r, "table fct_waste", "table vw_waste_handmade"), m),
        "vw_waste_handmade",
    ),
    (
        "a_model_table_is_not_a_mart_or_a_control_table",
        "dbt",
        lambda r, m: (r, _rename_mart(m, "fct_waste", "fct_waste_v2")),
        "fct_waste",
    ),
    (
        "a_model_column_is_not_selected_by_its_mart",
        "report",
        lambda r, m: (
            _model(
                r,
                "\tcolumn excess_quantity\n\t\tdataType: double\n"
                "\t\tsourceColumn: excess_quantity",
                "\tcolumn excess_qty\n\t\tdataType: double\n"
                "\t\tsourceColumn: excess_qty",
            ),
            m,
        ),
        "excess_qty",
    ),
    (
        "a_model_column_is_not_selected_by_its_mart",
        "dbt",
        lambda r, m: (r, _drop_mart_column(m, "fct_food_cost_variance", "purchase_cost")),
        "purchase_cost",
    ),
    (
        "the_model_does_not_carry_every_figure_the_python_half_publishes",
        "report",
        lambda r, m: (
            _model(r, "measure 'Unexplained Variance' =",
                   "measure 'Residual' ="),
            m,
        ),
        "Unexplained Variance",
    ),
    (
        # The other direction, and the one a list of measure names cannot see. A figure
        # added to the Python half with no mapping stops being checked silently, so the
        # mapping is the thing the defect removes.
        "the_model_does_not_carry_every_figure_the_python_half_publishes",
        "mapping",
        None,
        "no measure is mapped to it",
    ),
)


def _without_mapping(key):
    """The mapping with one entry removed, which stands in for a figure added upstream.

    Removing an entry and adding a key to cost.totals are the same failure seen from the
    two ends, and removing is the one a test can do without reaching into another module
    at run time.
    """
    out = dict(report_rules.MEASURE_FOR_FIGURE)
    out.pop(key)
    return out


def findings_for(entry, r, marts):
    """Run every rule against the copy one defect produced.

    Returns the whole finding list rather than only the rule under test, because the
    rules that also trip are recorded rather than engineered away.
    """
    name, collection, edit, _ = entry
    if collection == "mapping":
        original = report_rules.MEASURE_FOR_FIGURE
        try:
            report_rules.MEASURE_FOR_FIGURE = _without_mapping("unaccounted")
            return report_rules.findings(r, marts)
        finally:
            report_rules.MEASURE_FOR_FIGURE = original
    broken_report, broken_marts = edit(r, marts)
    return report_rules.findings(broken_report, broken_marts)


def refusals(r, marts):
    """One row per defect saying whether its rule refused it, and what else tripped.

    The fragment check is the part that matters. A rule refusing for a reason of its own
    passes a count of refusals and grades nothing.
    """
    out = []
    for entry in DEFECTS:
        name, collection, _, fragment = entry
        found = findings_for(entry, r, marts)
        mine = [f for f in found if f["rule"] == name]
        out.append(
            {
                "rule": name,
                "collection": collection,
                "refused": bool(mine),
                "named_the_defect": any(fragment in f["detail"] for f in mine),
                "also_tripped": sorted({f["rule"] for f in found if f["rule"] != name}),
            }
        )
    return out


def coverage(r, marts):
    """Which rules have a defect per collection they read, and which do not."""
    have = {}
    for name, collection, _, _ in DEFECTS:
        have.setdefault(name, set()).add(collection)
    out = []
    for rule, collections in report_rules.COLLECTIONS_READ.items():
        planted = len(have.get(rule, ()))
        out.append(
            {
                "rule": rule,
                "collections_read": collections,
                "defects_planted": planted,
                "covered": planted >= collections,
            }
        )
    return sorted(out, key=lambda row: row["rule"])
