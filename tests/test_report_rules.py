"""Checks over the Power BI rules and the planted defects they have to refuse.

The report is the artifact with no validator. Terraform has validate and dbt has parse,
and both of those turned out weaker than they look while still refusing something. A
Power BI visual bound to a field nothing defines renders a blank card in the same font
as a real one, and a share measure built by averaging a per row ratio is not an error in
any sense the tool has. So everything that grades this report is in this repository, and
these are the checks on the checks.
"""

import re

import pytest

from ingest import cost, dbt_rules, report_defects, report_rules


@pytest.fixture(scope="module")
def report(root):
    return report_rules.read_report(root / "report")


@pytest.fixture(scope="module")
def marts(root):
    return report_rules.mart_columns(dbt_rules.read_project(root / "dbt"))


def test_the_real_report_has_no_findings(report, marts):
    assert report_rules.findings(report, marts) == []


def test_every_rule_refuses_the_defect_written_for_it_and_names_it(report, marts):
    """Refusing is not enough. The refusal has to name the thing that was broken.

    A rule that refuses for a reason of its own passes a check that counts refusals and
    grades nothing. The fragment in each defect entry is the evidence.
    """
    for row in report_defects.refusals(report, marts):
        assert row["refused"], "{} on the {} side was not refused".format(
            row["rule"], row["collection"]
        )
        assert row["named_the_defect"], "{} refused without naming its defect".format(
            row["rule"]
        )


def test_every_rule_has_a_defect_for_each_collection_it_reads(report, marts):
    """A reconciliation rule reads two artifacts and needs a defect in each.

    A rule graded only on the model side keeps reporting clean when the mart moves, and
    that direction is the one nobody watches because the report diff is empty.
    """
    for row in report_defects.coverage(report, marts):
        assert row["covered"], "{} reads {} collections and has {} defects".format(
            row["rule"], row["collections_read"], row["defects_planted"]
        )


def test_the_averaged_share_defect_is_the_one_no_other_tool_catches(report, marts):
    """Named on its own, because it is the rule this module was written for.

    Every other rule here catches something that is absent. This one catches something
    present, plausible and wrong. The measure returns a real number in a real range and
    the card renders it with a percent sign.
    """
    entry = next(
        d for d in report_defects.DEFECTS
        if d[0] == "a_share_measure_averages_a_per_row_ratio"
    )
    found = report_defects.findings_for(entry, report, marts)
    mine = [f for f in found if f["rule"] == entry[0]]
    assert len(mine) == 1
    assert "Price Gap Share" in mine[0]["detail"]
    assert "whatever money it carries" in mine[0]["detail"]
    # Nothing else trips, which is the point. No column is missing, no field is
    # unbound, and every name resolves.
    assert [f["rule"] for f in found] == [entry[0]]


def test_a_share_measure_that_divides_two_sums_is_accepted(report):
    """The counterexample, so the rule is not simply refusing every share.

    A rule that refuses the correct form as well as the wrong one would be caught by
    the clean run above, and asserting it here says which form is the correct one rather
    than leaving a reader to infer it from a defect.
    """
    assert report_rules.a_share_measure_averages_a_per_row_ratio(report) == []
    for name in ("Price Gap Share", "Usage Overrun Share"):
        assert "DIVIDE" in report["measures"][name]
        assert "AVERAGE" not in report["measures"][name]


def test_a_share_measure_that_divides_nothing_is_refused(report):
    """The third wrong form, which is a share measure that is a bare sum.

    AVERAGE is the interesting mistake and this is the dull one. It is covered because
    the rule has two branches and only one of them had an arm.
    """
    broken = report_defects._model(
        report,
        "measure 'Usage Overrun Share' =",
        "measure 'Excess Share' = SUM(fct_waste[excess_cost])\n\n\tmeasure 'Dropped' =",
    )
    found = report_rules.a_share_measure_averages_a_per_row_ratio(broken)
    assert any("divides nothing" in f for f in found)


def test_the_mapping_covers_every_money_figure_the_python_half_publishes(report, marts):
    """The direction a hand written list of measure names cannot see.

    A figure added to cost.totals with no entry in the mapping stops being checked, and
    nothing about the report changes, so no review of the report would find it.
    """
    published = set(report_rules._published_figures())
    mapped = set(report_rules.MEASURE_FOR_FIGURE)
    assert published - mapped == set(report_rules.NOT_A_MONEY_FIGURE)
    assert mapped <= published, "the mapping names a figure cost.totals does not publish"


def test_the_measure_names_in_the_mapping_are_all_defined(report):
    for figure, measure in sorted(report_rules.MEASURE_FOR_FIGURE.items()):
        assert measure in report["measures"], "{} maps to a measure nobody defines".format(
            figure
        )


def test_the_residual_measure_is_the_arithmetic_the_python_half_does(report):
    """The DAX and the Python have to be the same subtraction.

    cost.reconcile_variance is total minus usage minus price. A residual measure written
    the other way round would publish a sign flip, and a sign flip on a residual reads as
    the standard cost being under the market rather than over it.
    """
    expression = report["measures"]["Unexplained Variance"]
    assert re.search(
        r"\[Total Variance\]\s*-\s*\[Usage Variance\]\s*-\s*\[Price Variance\]",
        expression,
    )
    row = {
        "theoretical_cost": 100.0, "actual_cost": 130.0,
        "usage_variance": 20.0, "price_variance": 5.0, "total_variance": 30.0,
    }
    assert cost.reconcile_variance(row) == 5.0


def test_every_table_in_the_model_is_built_by_this_repository(report, marts):
    known = set(marts) | set(report_rules.CONTROL_TABLES)
    assert set(report["tables"]) <= known


def test_the_select_list_reader_takes_the_last_select_and_not_the_first(report):
    """A model opening with a common table expression has two select lists.

    The first one belongs to the CTE and is not what the mart publishes. This read the
    wrong one on its first draft, which is why the assertion names a column that is in
    the CTE and not in the output.
    """
    sql = """
with usage as (
    select p.item_code, p.purchase_cost, p.internal_only
    from x
)
select
    u.item_code,
    u.purchase_cost,
    sum(a) as actual_cost,
    case when b = 0 then null else c / b end as excess_share
from usage as u
"""
    names = report_rules._select_aliases(sql)
    assert names == {"item_code", "purchase_cost", "actual_cost", "excess_share"}
    assert "internal_only" not in names


def test_the_select_list_reader_does_not_split_a_case_expression(report):
    """A comma inside brackets is not a column boundary.

    Splitting on every comma turns one window function into several fragments that match
    nothing, and the rule then reports every column of that mart as absent.
    """
    sql = """
select
    item_code,
    row_number() over (partition by item_code, store_id order by y desc) as recency,
    coalesce(a, b, c) as filled
from x
"""
    assert report_rules._select_aliases(sql) == {"item_code", "recency", "filled"}


def test_a_mart_whose_select_list_cannot_be_read_is_not_graded(report):
    """An empty read declines rather than refusing every column.

    The alternative is a rule that reports every column of a mart as missing the moment
    the SQL takes a shape the regular expression cannot follow, which is a false refusal
    on a file nobody touched.
    """
    broken = {"fct_waste": set(), "fct_food_cost_variance": set()}
    assert report_rules.a_model_column_is_not_selected_by_its_mart(
        report, broken, report_rules.CONTROL_TABLES
    ) == []


def test_the_comments_above_a_measure_are_not_read_as_its_expression(report):
    """Several comments quote the wrong form in order to warn about it.

    The comment above Price Gap Share names the average it is not doing. Reading it as
    part of the expression would make the share rule refuse the explanation, which is a
    check that fails on the documentation of its own finding.
    """
    assert "AVERAGE" not in report["measures"]["Price Gap Share"]
    assert "averaging" not in report["measures"]["Price Gap Share"]
    assert "AVERAGE" in report["model_text"] or "Averaging" in report["model_text"]


def test_the_control_table_list_is_not_derived_from_the_sqlite_schema(report):
    """Named rather than read, and the reason is written down.

    A list read out of control.SCHEMA would go stale in the direction that passes: a
    table dropped from the schema would quietly stop being an allowed source for the
    model. The cost is a second place to add a table and that is the cheaper mistake.
    """
    from ingest import control

    assert set(report_rules.CONTROL_TABLES) <= set(
        re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", control.SCHEMA)
    )


def test_the_load_page_excludes_the_clean_verdicts_rather_than_listing_the_bad_ones(report):
    """An allowlist of three verdicts goes quiet the day a fourth is written.

    hold and partial only started being written when the route was wired, and a measure
    naming them explicitly would have to be edited again for the next one. The exclusion
    form counts an unrecognised verdict, which is the same default the routing policy
    uses when it meets a finding kind it has never heard of.

    no_op is the only other clean outcome. It means the load correctly read nothing,
    which is a success and not a shortfall.
    """
    from ingest import control

    expression = report["measures"]["Loads Not Fully Landed"]
    assert "load_audit[verdict]" in expression
    for clean in ("pass", "no_op"):
        assert '<> "{}"'.format(clean) in expression
    # The verdicts a routed load can write, none of which is named in the measure.
    for verdict in ("hold", "partial", "break"):
        assert '"{}"'.format(verdict) not in expression
    assert set(control.ADVANCING_VERDICTS) == {"pass", "partial"}


def test_every_page_in_the_report_has_a_visual(report):
    for page in report["report"]["pages"]:
        assert page["visuals"], "page {} has no visual".format(page["name"])


@pytest.fixture(scope="module")
def warehouse(root):
    from ingest import snowflake_rules

    return report_rules.warehouse_tables(snowflake_rules.read_configuration(root / "infra"))


def test_the_allowlist_is_read_from_the_configuration_and_not_written_by_hand(warehouse):
    """Five tables, and every one of them is a table some resource or DDL creates.

    The first version of this list was written by hand and it named a table nothing in
    the warehouse creates. A regular expression over every name attribute was the second
    and it returned forty seven, because every column inside a table resource carries a
    name too. An allowlist holding unit_price as a table is not an allowlist.
    """
    assert warehouse == {
        "supplier_invoices",
        "pos_sales",
        "inventory_counts",
        "market_average_prices",
        "load_audit",
    }


def test_the_quarantine_table_is_not_an_allowed_source_for_the_report(warehouse, report,
                                                                     marts):
    """The defect the derived list fixed, kept as a check so it cannot come back.

    The route writes quarantined rows to a table in the sqlite control model and no
    Terraform resource and no DDL file creates it in the warehouse. So a report page
    showing a reviewer their queue has nothing to bind to, and the hand written
    allowlist said it did.
    """
    assert "quarantine" not in warehouse
    broken = report_defects._model(
        report, "table load_audit", "table quarantine"
    )
    found = report_rules.a_model_table_is_not_a_mart_or_a_control_table(
        broken, marts, sorted(warehouse)
    )
    assert any("quarantine" in f for f in found)


def test_the_real_model_passes_against_the_derived_allowlist(report, marts, warehouse):
    assert report_rules.findings(report, marts, sorted(warehouse)) == []
