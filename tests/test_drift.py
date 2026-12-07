"""Grade the three drift checks, including what each one is blind to.

Every check here has an arm that it misses, and the misses are the reason the module
exists. A test file that only asserted the catches would publish three checks and leave
a reader thinking drift is covered.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ingest import checks, contract, control, drift, generate  # noqa: E402

KG_PER_LB = 2.2046226218487757


@pytest.fixture(scope="module")
def doc():
    return contract.load(Path(__file__).resolve().parents[1] / "contracts" / "supplier_invoices.yaml")


@pytest.fixture(scope="module")
def rows():
    return generate.supplier_invoices()


def consistent_kilogram_relabel(rows):
    """The silent case, written the way a real extract would produce it.

    The supplier starts emitting kilograms in the quantity field. The money they bill
    does not change, because the goods did not change, so the unit price becomes a price
    per kilogram and is 2.2 times larger. The unit field still says lb, which is the
    defect. Every column is individually plausible and the product still reconciles.
    """
    out = []
    for row in rows:
        copied = dict(row)
        copied["quantity"] = round(row["quantity"] / KG_PER_LB, 4)
        copied["unit_price"] = round(row["extended_cost"] / copied["quantity"], 4)
        out.append(copied)
    return out


def partial_kilogram_relabel(rows):
    """The quantity field changes unit and nothing else does."""
    out = []
    for row in rows:
        copied = dict(row)
        copied["quantity"] = round(row["quantity"] / KG_PER_LB, 4)
        out.append(copied)
    return out


def test_a_unit_the_contract_does_not_permit_is_refused(doc, rows):
    moved = [dict(r) for r in rows]
    for row in moved:
        row["quantity_unit"] = "kg"
    findings = drift.the_declared_unit_is_permitted_and_unchanged(doc, moved)
    unpermitted = [f for f in findings if f.kind == "unpermitted_declared_unit"]
    assert len(unpermitted) == 1
    assert unpermitted[0].observed == "kg"
    assert unpermitted[0].expected == ["each", "lb"]
    assert len(unpermitted[0].rows) == len(moved)


def test_a_permitted_unit_on_the_committed_corpus_is_not_a_finding(doc, rows):
    """The regression this rule earned on the day it was written.

    Eggs legitimately carry each and everything else carries lb. The first version of
    this check declared one unit and refused the 14 egg rows, so the assertion is that
    a clean corpus is clean.
    """
    assert drift.the_declared_unit_is_permitted_and_unchanged(doc, rows) == []


def test_a_group_changing_its_unit_against_the_baseline_is_caught(doc, rows):
    """The honest supplier. The unit field moves and the baseline remembers the old one."""
    conn = control.open_control(":memory:")
    control.register_source(conn, doc, "contracts/supplier_invoices.yaml")
    control.write_baseline(
        conn,
        doc["source_id"],
        "quantity",
        drift.group_medians(rows, "quantity", ["item_code"]),
        drift.group_units(rows, "quantity_unit", ["item_code"]),
    )
    baseline = control.read_baseline(conn, doc["source_id"], "quantity")
    assert baseline[("EG-LRGE-15",)]["unit"] == "each"

    moved = [dict(r) for r in rows]
    for row in moved:
        if row["item_code"] == "EG-LRGE-15":
            row["quantity_unit"] = "lb"
    findings = drift.the_declared_unit_is_permitted_and_unchanged(doc, moved, baseline)
    changed = [f for f in findings if f.kind == "declared_unit_change"]
    assert len(changed) == 1
    assert changed[0].expected == "each"
    assert changed[0].observed == "lb"


def test_a_group_sending_two_units_in_one_batch_needs_no_history(doc, rows):
    """The switch happening mid file, which is the one case a baseline is not needed for."""
    moved = [dict(r) for r in rows]
    for row in moved:
        if row["item_code"] == "BF-GRND-81" and row["invoice_no"].endswith("1000"):
            row["quantity_unit"] = "each"
    findings = drift.the_declared_unit_is_permitted_and_unchanged(doc, moved)
    changed = [f for f in findings if f.kind == "declared_unit_change"]
    assert len(changed) == 1
    assert changed[0].observed == ["each", "lb"]


def test_the_unit_check_is_blind_to_a_silent_relabel(doc, rows):
    """The whole argument of the module in one assertion.

    The numbers moved by the factor a real switch moves them by and the unit field was
    left alone, which is what an extract bug looks like. Neither question reaches it.
    """
    moved = consistent_kilogram_relabel(rows)
    assert drift.the_declared_unit_is_permitted_and_unchanged(doc, moved) == []


def test_a_baseline_records_no_unit_for_a_group_that_sent_two(doc, rows):
    """Otherwise the next load agrees with half a disagreement and the check goes quiet."""
    conn = control.open_control(":memory:")
    control.register_source(conn, doc, "contracts/supplier_invoices.yaml")
    mixed = [dict(r) for r in rows]
    for row in mixed[:3]:
        row["quantity_unit"] = "each"
    control.write_baseline(
        conn,
        doc["source_id"],
        "quantity",
        drift.group_medians(mixed, "quantity", ["item_code"]),
        drift.group_units(mixed, "quantity_unit", ["item_code"]),
    )
    baseline = control.read_baseline(conn, doc["source_id"], "quantity")
    assert baseline[("BF-GRND-81",)]["unit"] is None


def test_the_identity_holds_on_the_committed_corpus(doc, rows):
    assert drift.the_declared_identity_holds(doc, rows) == []


def test_the_identity_catches_a_partial_relabel(doc, rows):
    moved = partial_kilogram_relabel(rows)
    findings = drift.the_declared_identity_holds(doc, moved)
    assert [f.kind for f in findings] == ["identity_break"]
    assert findings[0].observed == 1.0


def test_the_identity_is_blind_to_a_consistent_relabel(doc, rows):
    """The second blind spot. The product is preserved by construction."""
    moved = consistent_kilogram_relabel(rows)
    assert drift.the_declared_identity_holds(doc, moved) == []


def test_one_bad_row_is_a_row_break_and_not_a_batch_break(doc, rows):
    """The share threshold is what separates a bad row from a changed source."""
    moved = [dict(r) for r in rows]
    moved[0]["extended_cost"] = round(moved[0]["extended_cost"] + 50.0, 2)
    findings = drift.the_declared_identity_holds(doc, moved)
    assert [f.kind for f in findings] == ["identity_row_break"]
    assert findings[0].rows == [0]


def test_the_range_check_still_sees_nothing_on_either_relabel(doc, rows):
    """The 2026-11-26 measurement, pinned so a contract edit cannot quietly undo it.

    If somebody narrows the quantity range enough that the shrinking direction starts
    firing, this fails and the README table has to be re-measured rather than left.
    """
    for moved in (consistent_kilogram_relabel(rows), partial_kilogram_relabel(rows)):
        verdict = checks.grade_batch(doc, moved)
        assert verdict.counts["by_kind"].get("out_of_range", 0) == 0


def test_the_baseline_catches_the_consistent_relabel(doc, rows):
    """The only check that reaches the silent case, and it needs a history to do it."""
    conn = control.open_control(":memory:")
    control.register_source(conn, doc, "contracts/supplier_invoices.yaml")
    medians = drift.group_medians(rows, "unit_price", ["item_code"])
    control.write_baseline(conn, doc["source_id"], "unit_price", medians)
    baseline = control.read_baseline(conn, doc["source_id"], "unit_price")

    clean = drift.the_batch_agrees_with_its_baseline(doc, rows, baseline)
    assert [f for f in clean if f.kind == "baseline_shift"] == []

    moved = consistent_kilogram_relabel(rows)
    shifted = [f for f in drift.the_batch_agrees_with_its_baseline(doc, moved, baseline)
               if f.kind == "baseline_shift"]
    assert len(shifted) == len(medians)
    assert all(f.observed > 2.0 for f in shifted)


def test_a_group_with_no_baseline_is_reported_rather_than_passed(doc, rows):
    """The cold start hole, named by the check instead of being silence."""
    findings = drift.the_batch_agrees_with_its_baseline(doc, rows, baseline={})
    kinds = {f.kind for f in findings}
    assert "unbaselined_group" in kinds
    assert "baseline_shift" not in kinds


def test_a_group_smaller_than_the_floor_is_not_compared(doc):
    """Two rows is not a median worth grading and the check says so by not grading it."""
    small = [
        {"item_code": "BF-GRND-81", "unit_price": 6.0, "quantity": 10.0,
         "quantity_unit": "lb", "extended_cost": 60.0},
        {"item_code": "BF-GRND-81", "unit_price": 6.0, "quantity": 10.0,
         "quantity_unit": "lb", "extended_cost": 60.0},
    ]
    baseline = {("BF-GRND-81",): {"median": 1.0, "rows": 9, "loads": 3}}
    findings = drift.the_batch_agrees_with_its_baseline(doc, small, baseline, min_rows=3)
    assert findings == []


def test_group_medians_uses_the_middle_value_and_carries_the_count():
    rows = [{"k": "a", "v": 1.0}, {"k": "a", "v": 100.0}, {"k": "a", "v": 3.0}]
    out = drift.group_medians(rows, "v", ["k"])
    assert out[("a",)] == {"median": 3.0, "rows": 3}


def test_group_medians_averages_the_middle_pair_on_an_even_count():
    rows = [{"k": "a", "v": 1.0}, {"k": "a", "v": 3.0}]
    assert drift.group_medians(rows, "v", ["k"])[("a",)]["median"] == 2.0


def test_group_medians_skips_a_null_rather_than_counting_it():
    rows = [{"k": "a", "v": None}, {"k": "a", "v": 4.0}]
    assert drift.group_medians(rows, "v", ["k"])[("a",)] == {"median": 4.0, "rows": 1}


def test_batch_level_separates_the_holding_kinds_from_the_advisories(doc, rows):
    findings = [
        drift.DriftFinding("baseline_shift", "unit_price", "x"),
        drift.DriftFinding("unbaselined_group", "unit_price", "y"),
        drift.DriftFinding("identity_row_break", "extended_cost", "z"),
    ]
    assert [f.kind for f in drift.batch_level(findings)] == ["baseline_shift"]


# The mutation pass on 2026-12-06 killed 41 of 58 sites on this module. The checks below
# were written against seven of the seventeen survivors, each of which was a real thing
# nothing graded rather than a mutant that could not be killed. The rest are measured for
# equivalence in the audit instead of being pinned.


def test_group_units_counts_the_rows_behind_each_unit():
    """Two survivors sat in this counter because nothing read the counts.

    The unit keys were asserted everywhere and the numbers beside them nowhere, so
    starting the count at one or stepping it by two changed nothing any check looked at.
    """
    rows = [
        {"k": "a", "u": "lb"},
        {"k": "a", "u": "lb"},
        {"k": "a", "u": "each"},
        {"k": "b", "u": "lb"},
        {"k": "b", "u": None},
    ]
    out = drift.group_units(rows, "u", ["k"])
    assert out[("a",)] == {"lb": 2, "each": 1}
    assert out[("b",)] == {"lb": 1}


def test_group_medians_picks_the_middle_on_four_and_five_values():
    """Three values could not tell n // 2 from n // 3 and neither could two.

    On a two element list both spellings land on the same pair by accident, and on a
    three element list both index the middle. Four and five separate them.
    """
    four = [{"k": "a", "v": v} for v in (1.0, 2.0, 10.0, 100.0)]
    assert drift.group_medians(four, "v", ["k"])[("a",)]["median"] == 6.0
    five = [{"k": "a", "v": v} for v in (1.0, 2.0, 7.0, 10.0, 100.0)]
    assert drift.group_medians(five, "v", ["k"])[("a",)]["median"] == 7.0


def test_an_unpermitted_unit_names_the_rows_it_found_and_not_other_rows(doc, rows):
    moved = [dict(r) for r in rows]
    for i in (0, 7, 19):
        moved[i]["quantity_unit"] = "kg"
    findings = drift.the_declared_unit_is_permitted_and_unchanged(doc, moved)
    unpermitted = [f for f in findings if f.kind == "unpermitted_declared_unit"]
    assert unpermitted[0].rows == [0, 7, 19]


def test_a_unit_change_names_every_row_of_that_group_and_only_those(doc, rows):
    """Two survivors sat in the comparison that builds this row list.

    Inverting it put every row except the group's into the finding, and the assertions
    all read the finding's kind and its observed value rather than its rows.
    """
    conn = control.open_control(":memory:")
    control.register_source(conn, doc, "contracts/supplier_invoices.yaml")
    control.write_baseline(
        conn,
        doc["source_id"],
        "quantity",
        drift.group_medians(rows, "quantity", ["item_code"]),
        drift.group_units(rows, "quantity_unit", ["item_code"]),
    )
    baseline = control.read_baseline(conn, doc["source_id"], "quantity")

    moved = [dict(r) for r in rows]
    for row in moved:
        if row["item_code"] == "EG-LRGE-15":
            row["quantity_unit"] = "lb"
    expected = [i for i, r in enumerate(moved) if r["item_code"] == "EG-LRGE-15"]
    assert expected
    findings = drift.the_declared_unit_is_permitted_and_unchanged(doc, moved, baseline)
    changed = [f for f in findings if f.kind == "declared_unit_change"]
    assert changed[0].rows == expected


def test_the_identity_share_boundary_is_the_value_it_claims(doc):
    """At exactly the share, the finding is a batch break and not a row break.

    A mutant moved this from greater or equal to greater and survived, because no arm
    landed on the boundary. Ten rows with one bad one was exactly a tenth and it was the
    arm that killed it.

    The derived floor then took that arm away. A share only means anything once one bad
    row sits below the threshold, which needs eleven rows against a tenth, so ten rows
    no longer reach the comparison at all. Twenty rows with two bad is the smallest batch
    that is over the floor and lands exactly on the share, and it is the arm that keeps
    the mutant killable. Moving the floor without moving this number puts the survivor
    back.
    """
    def row(i, bad=False):
        return {
            "invoice_no": "INV-1", "invoice_line": i, "invoiced_at": "2026-10-01T06:30:00",
            "supplier_id": "SUP-ATLANTIC", "item_code": "BF-GRND-81",
            "quantity": 10.0, "quantity_unit": "lb", "unit_price": 2.0,
            "extended_cost": 25.0 if bad else 20.0,
        }
    twenty = [row(i, bad=(i < 2)) for i in range(20)]
    on_the_share = drift.the_declared_identity_holds(doc, twenty)
    assert [f.kind for f in on_the_share] == ["identity_break"]
    assert on_the_share[0].observed == 0.1
    eleven = [row(i, bad=(i == 0)) for i in range(11)]
    assert [f.kind for f in drift.the_declared_identity_holds(doc, eleven)] == ["identity_row_break"]


def test_the_identity_tolerance_separates_a_rounding_from_a_real_gap(doc):
    """What the tolerance can be asserted about, which is less than it looks.

    The comparison is strictly greater than the tolerance, and a mutant turning it into
    greater or equal survived the pass. It is not killable at the boundary and the
    reason is arithmetic rather than coverage: a difference of exactly 0.01 does not
    exist in these floats. 20.01 minus 20.0 is 0.010000000000001776, which is already
    over. That is the 2026-11-23 rule about a boundary a float cannot reach, so the
    assertion is on either side of it and the survivor is recorded rather than pinned.
    """
    base = {
        "invoice_no": "INV-1", "invoice_line": 1, "invoiced_at": "2026-10-01T06:30:00",
        "supplier_id": "SUP-ATLANTIC", "item_code": "BF-GRND-81",
        "quantity": 10.0, "quantity_unit": "lb", "unit_price": 2.0,
    }
    assert abs(20.01 - 20.0) > 0.01, "the boundary is unreachable and this says why"
    under = dict(base, extended_cost=20.005)
    assert drift.the_declared_identity_holds(doc, [under]) == []
    over = dict(base, extended_cost=20.02)
    # One row of one is under the derived floor, so the share cannot be read and the
    # finding is a row break. It was a batch break here until 12-07, which is what made
    # a replay of a single released row read as a changed source.
    assert [f.kind for f in drift.the_declared_identity_holds(doc, [over])] == [
        "identity_row_break"
    ]


def test_a_row_with_a_null_in_the_identity_is_skipped_and_not_failed(doc):
    """A mutant turned the null guard from or into and and survived on a corpus with no nulls.

    A row missing the money or missing a factor cannot be graded by the identity. The
    required column rule in checks.py is what reports it, and failing it here would
    report one defect as two.
    """
    base = {
        "invoice_no": "INV-1", "invoice_line": 1, "invoiced_at": "2026-10-01T06:30:00",
        "supplier_id": "SUP-ATLANTIC", "item_code": "BF-GRND-81",
        "quantity": 10.0, "quantity_unit": "lb", "unit_price": 2.0, "extended_cost": 20.0,
    }
    assert drift.the_declared_identity_holds(doc, [dict(base, extended_cost=None)]) == []
    assert drift.the_declared_identity_holds(doc, [dict(base, unit_price=None)]) == []
    assert drift.the_declared_identity_holds(doc, [dict(base, quantity=None)]) == []


def test_a_group_sending_two_units_names_that_group_and_only_it(doc, rows):
    """The in batch branch builds its own row list and it needed its own check.

    The baseline branch is graded above. This one fires with no history at all, so a
    single test covering the other path left the comparison here ungraded.
    """
    moved = [dict(r) for r in rows]
    for row in moved:
        if row["item_code"] == "BF-GRND-81" and row["invoice_no"].endswith("1000"):
            row["quantity_unit"] = "each"
    expected = [i for i, r in enumerate(moved) if r["item_code"] == "BF-GRND-81"]
    assert expected
    findings = drift.the_declared_unit_is_permitted_and_unchanged(doc, moved)
    changed = [f for f in findings if f.kind == "declared_unit_change"]
    assert changed[0].rows == expected


def test_a_baseline_shift_reports_its_ratio_at_the_precision_it_claims(doc, rows):
    """Four survivors were rounding digits on figures nothing asserted.

    Measured rather than assumed: widening the round by one place moved 5 of the 6
    ratios on this corpus, so these are killable and not equivalent. The detail string
    and the observed field carry different precisions on purpose, four places for a
    human and six for a comparison, and both are pinned here.
    """
    conn = control.open_control(":memory:")
    control.register_source(conn, doc, "contracts/supplier_invoices.yaml")
    half = [r for r in rows if r["invoice_no"].endswith(("1000", "1001", "1002"))]
    control.write_baseline(
        conn, doc["source_id"], "unit_price",
        drift.group_medians(half, "unit_price", ["item_code"]),
    )
    baseline = control.read_baseline(conn, doc["source_id"], "unit_price")

    doubled = [dict(r, unit_price=r["unit_price"] * 3.0) for r in rows]
    shifted = [f for f in drift.the_batch_agrees_with_its_baseline(doc, doubled, baseline)
               if f.kind == "baseline_shift"]
    assert shifted
    for f in shifted:
        assert f.observed == round(f.observed, 6)
        assert "{}".format(round(f.observed, 4)) in f.detail


def test_an_unbaselined_group_reports_its_median_at_the_precision_it_claims(doc, rows):
    findings = [f for f in drift.the_batch_agrees_with_its_baseline(doc, rows, {})
                if f.kind == "unbaselined_group"]
    assert findings
    for f in findings:
        assert f.observed == round(f.observed, 6)


def test_the_share_floor_is_derived_from_the_share_and_not_a_constant(doc):
    """Move the share and the floor moves with it.

    A chosen floor goes stale the moment somebody widens the share, and nothing in the
    file says the two disagree. Eleven rows against a tenth and six against a fifth are
    the two smallest batches where one bad row is under the threshold.
    """
    def row(i, bad=False):
        return {
            "invoice_no": "INV-1", "invoice_line": i, "invoiced_at": "2026-10-01T06:30:00",
            "supplier_id": "SUP-ATLANTIC", "item_code": "BF-GRND-81",
            "quantity": 10.0, "quantity_unit": "lb", "unit_price": 2.0,
            "extended_cost": 25.0 if bad else 20.0,
        }

    def kinds(n, bad, share):
        batch = [row(i, bad=(i < bad)) for i in range(n)]
        return [f.kind for f in drift.the_declared_identity_holds(doc, batch, share)]

    # At a tenth the floor is eleven. Ten rows with two bad is a fifth of the batch and
    # still reads as rows, because the batch is too small for a share to mean anything.
    assert kinds(10, 2, 0.1) == ["identity_row_break"]
    assert kinds(11, 2, 0.1) == ["identity_break"]
    # At a fifth the floor drops to six, so the same eleven row case is unaffected and a
    # six row batch now reaches the comparison.
    assert kinds(5, 2, 0.2) == ["identity_row_break"]
    assert kinds(6, 2, 0.2) == ["identity_break"]


def test_one_bad_row_in_a_batch_at_the_floor_is_still_a_row_break(doc):
    """The case the floor exists for, stated as the thing a reviewer does.

    A reviewer releases ten rows and one of them is still wrong. Under the share alone
    that is a tenth of the batch and the nine good rows were refused with it.
    """
    def row(i, bad=False):
        return {
            "invoice_no": "INV-1", "invoice_line": i, "invoiced_at": "2026-10-01T06:30:00",
            "supplier_id": "SUP-ATLANTIC", "item_code": "BF-GRND-81",
            "quantity": 10.0, "quantity_unit": "lb", "unit_price": 2.0,
            "extended_cost": 25.0 if bad else 20.0,
        }

    ten = [row(i, bad=(i == 0)) for i in range(10)]
    found = drift.the_declared_identity_holds(doc, ten)
    assert [f.kind for f in found] == ["identity_row_break"]
    assert found[0].rows == [0]
