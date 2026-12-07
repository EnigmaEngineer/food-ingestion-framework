"""Checks over the per connector cost counting.

Two kinds of figure come out of the module and the checks treat them differently. The
execution counts re-derive from the workflow definitions and they are asserted. The
rates are declared list prices nobody here has verified, so what is asserted about them
is that the unverified flag travels with every currency figure.
"""

import pytest

from ingest import connector_cost


@pytest.fixture(scope="module")
def workflows(root):
    return root / "infra" / "workflows"


@pytest.fixture(scope="module")
def section(workflows):
    return connector_cost.section(workflows)


def test_an_action_inside_a_loop_is_counted_per_item_and_not_once(workflows):
    """The finding the module exists for.

    A consumption workflow bills per action execution and an action inside a Foreach
    executes once per item. Counting the four actions inside the SFTP loop as four is
    the mistake, because the bill is four times the file count.
    """
    row = connector_cost.per_workflow(workflows / "sftp_pos_sales.json", items_per_run=1)
    assert row["has_a_loop"]
    assert sum(row["per_item_per_run"].values()) == 4
    at_one = sum(row["executions_per_run"].values())
    at_ten = sum(
        connector_cost.per_workflow(
            workflows / "sftp_pos_sales.json", items_per_run=10
        )["executions_per_run"].values()
    )
    assert at_ten - at_one == 9 * 4


def test_a_loop_body_is_split_by_the_rate_it_bills_at(workflows):
    """Three of the four actions in the SFTP loop are connector calls and one is not.

    They bill at different rates, so a single per item count would be priced wrong
    whichever rate it was multiplied by.
    """
    row = connector_cost.per_workflow(workflows / "sftp_pos_sales.json")
    assert row["per_item_per_run"] == {"built_in_action": 1, "standard_connector": 3}
    assert row["fixed_per_run"] == {"built_in_action": 2, "standard_connector": 1}


def test_a_recurrence_trigger_bills_on_a_fire_that_finds_nothing(workflows):
    """182 paid trigger executions a month before any data arrives.

    This is the figure that makes a quiet source cost something, and it is a property of
    the trigger rather than of anything in this repository.
    """
    row = connector_cost.per_workflow(workflows / "sftp_pos_sales.json")
    assert row["trigger"]["bills_when_idle"] is True
    assert row["runs_per_month"] == 182.5
    # The schedule gives a fractional run count over a 730 hour month and the executions
    # are rounded to whole ones, because a third of an action execution does not happen.
    assert row["executions_per_month"]["trigger"] == 182
    assert all(isinstance(v, int) for v in row["executions_per_month"].values())


def test_a_webhook_trigger_has_no_runs_a_month_and_the_module_says_so(workflows):
    """None rather than a guess.

    Nothing in this repository knows how many invoices arrive by email, and a number
    invented for it would make every figure downstream an estimate written like a
    measurement.
    """
    row = connector_cost.per_workflow(workflows / "mailbox_supplier_invoices.json")
    assert row["trigger"]["bills_when_idle"] is False
    assert row["runs_per_month"] is None
    assert row["executions_per_month"] is None
    assert connector_cost.usd_per_month(row["executions_per_month"]) is None


def test_the_unverified_flag_travels_with_every_currency_figure(workflows):
    """A caller cannot print the dollars without reading past the flag.

    The flag is in the return value rather than in a comment, because a caller that
    prints the number and drops the caveat is the failure this guards against.
    """
    row = connector_cost.per_workflow(workflows / "sftp_pos_sales.json", 10)
    priced = connector_cost.usd_per_month(row["executions_per_month"])
    assert priced["rates_verified"] is False
    assert "not measured on this machine" in priced["basis"]
    assert priced["usd"] > 0
    for rate in connector_cost.RATES.values():
        assert rate["verified"] is False
        assert rate["basis"]
        assert rate["meter"]


def test_the_crossover_is_a_reversal_and_not_a_starting_position(workflows, section):
    """The defect the first draft of this shipped with.

    The first version returned the first item count where one workflow exceeded the
    other, which answered one for a pair already in that order at one item. That is a
    starting position. The second treated the tie at two items as the reversal, which is
    off by one in the direction that looks right. Equal is equal, and the order does not
    actually change until three.
    """
    pair = next(
        p for p in section["crossovers"]
        if {p["left"], p["right"]} == {"oauth_vendor_orders", "sftp_pos_sales"}
    )
    assert pair["cheaper_at_one_item"] == "sftp_pos_sales"
    assert pair["items_where_they_are_equal"] == [2]
    assert pair["items_where_the_order_reverses"] == 3

    sftp = workflows / "sftp_pos_sales.json"
    oauth = workflows / "oauth_vendor_orders.json"
    assert connector_cost._monthly_total(sftp, 1) < connector_cost._monthly_total(oauth, 1)
    assert connector_cost._monthly_total(sftp, 2) == connector_cost._monthly_total(oauth, 2)
    assert connector_cost._monthly_total(sftp, 3) > connector_cost._monthly_total(oauth, 3)


def test_the_two_item_counts_being_compared_are_not_the_same_unit(section):
    """A file is not a page, and the comparison has to say so.

    Both looping workflows are evaluated at the same item count, and one iterates the
    files in a drop folder while the other pages an API cursor. Ten is ten of different
    things. The names are published beside the crossover so a reader is not handed an
    equivalence nobody established.
    """
    pair = next(
        p for p in section["crossovers"]
        if {p["left"], p["right"]} == {"oauth_vendor_orders", "sftp_pos_sales"}
    )
    assert pair["left_iterates"] == ["walk_the_cursor"]
    assert pair["right_iterates"] == ["for_each_file"]
    assert pair["left_iterates"] != pair["right_iterates"]


def test_a_pair_with_no_schedule_reports_nothing_rather_than_zero(section):
    """A missing total is unknown and not free.

    The first version coerced it to zero, so the webhook workflow came out cheaper than
    everything by arithmetic. Nothing here knows how often a webhook fires, and a
    comparison against an unknown is not a comparison.
    """
    for pair in section["crossovers"]:
        if "mailbox_supplier_invoices" in (pair["left"], pair["right"]):
            assert pair["items_where_the_order_reverses"] is None
            assert pair["cheaper_at_one_item"] is None
            assert pair["items_where_they_are_equal"] == []


def test_every_pair_of_looping_workflows_is_compared_exactly_once(section):
    """The pair enumeration, asserted as a set.

    A mutant moved the inner slice from i plus one to i minus one and survived, which
    produces a workflow paired with itself and pairs repeated in both orders. Nothing
    read the pair list closely enough to notice.
    """
    pairs = [(p["left"], p["right"]) for p in section["crossovers"]]
    assert len(pairs) == len(set(pairs))
    for left, right in pairs:
        assert left != right
        assert (right, left) not in pairs
    looped = section["workflows_with_a_loop"]
    assert len(pairs) == looped * (looped - 1) // 2


def test_a_tie_walk_against_a_workflow_with_no_schedule_returns_nothing(workflows):
    """One side missing is not a tie at every item count.

    The guard read or and a mutant made it and, which would walk five hundred items
    comparing a number against None.
    """
    from ingest import connector_cost as cc

    mailbox = workflows / "mailbox_supplier_invoices.json"
    sftp = workflows / "sftp_pos_sales.json"
    assert cc._tie(mailbox, sftp) == []
    assert cc._tie(sftp, mailbox) == []
    assert cc._cheaper_at_one_item(mailbox, sftp) is None


def test_the_nested_action_reader_covers_every_shape_that_holds_actions(workflows):
    """A missed shape undercounts a workflow silently, which is the worst failure here.

    An If carries actions and else.actions. A Switch carries cases and a default. A
    reader reaching for a single key finds the Foreach and misses the branch, and the
    answer is a smaller number with nothing wrong with it.
    """
    holder = {
        "type": "If",
        "actions": {"a": {"type": "Http"}},
        "else": {"actions": {"b": {"type": "Http"}}},
    }
    assert sorted(connector_cost._nested_actions(holder)) == ["a", "b"]

    switch = {
        "type": "Switch",
        "cases": {"one": {"actions": {"c": {"type": "Http"}}}},
        "default": {"actions": {"d": {"type": "Http"}}},
    }
    assert sorted(connector_cost._nested_actions(switch)) == ["c", "d"]


def test_a_loop_inside_a_loop_is_not_handled_and_the_count_says_so(workflows):
    """The limitation, asserted rather than left in a docstring.

    Nested loops multiply their coefficients and this adds them. No workflow here has
    one, so the check builds the shape by hand and records what the module returns. If
    somebody fixes it, this check fails and points at the sentence to delete.
    """
    nested = {
        "outer": {
            "type": "Foreach",
            "actions": {
                "inner": {
                    "type": "Foreach",
                    "actions": {"call": {"type": "ApiConnection"}},
                }
            },
        }
    }
    counted = connector_cost.count_actions(nested)
    # The outer loop itself runs once a run and is fixed, which is right. Everything
    # under it is one execution per item of the outer loop, which is correct only when
    # the inner loop carries exactly one item. The honest coefficient is a product and
    # this is a sum, so a drop folder of ten files each holding ten pages is counted at
    # twenty executions rather than a hundred.
    assert counted["fixed"] == {"built_in_action": 1, "standard_connector": 0}
    assert counted["per_item"] == {"built_in_action": 1, "standard_connector": 1}


def test_every_one_of_the_three_connectors_bills_per_item(section, workflows):
    """The headline, and it was written down as two of three before it was counted.

    The mailbox workflow's loop is nested inside a Switch case, so reading the file by
    eye missed it. Not one of these three sources has a cost that is a property of its
    configuration, which is the honest limit on a framework whose claim is that
    onboarding a source is configuration.
    """
    assert section["workflows"] == len(list(workflows.glob("*.json")))
    assert section["workflows"] == 3
    assert section["workflows_with_a_loop"] == 3
    for row in section["per_workflow"]:
        assert row["has_a_loop"], "{} has no loop".format(row["workflow"])
        assert sum(row["per_item_per_run"].values()) > 0


def test_several_item_counts_are_published_rather_than_one(section):
    """One number would read as the cost, and the finding is that there is not one."""
    assert len(section["item_counts"]) > 1
    for row in section["per_workflow"]:
        assert set(row["executions_per_month_at"]) == {
            str(n) for n in section["item_counts"]
        }
