"""Batch grading against a contract.

The drift arms are the part worth reading. Each one changes exactly one thing about the
rows and leaves the contract alone, so the bound stays where a review put it.
"""

from ingest import checks, generate

DOC = {
    "source_id": "weights",
    "watermark_column": "seen_at",
    "primary_key": ["row_id"],
    "required": ["row_id", "seen_at", "weight"],
    "columns": [
        {"name": "row_id", "type": "string"},
        {"name": "seen_at", "type": "timestamp"},
        {"name": "weight", "type": "number", "unit": "lb", "range": [10, 100]},
    ],
}


def rows(*weights):
    return [
        {"row_id": "r{}".format(i), "seen_at": "2026-11-01T00:00:00", "weight": w}
        for i, w in enumerate(weights)
    ]


def test_a_clean_batch_passes():
    verdict = checks.grade_batch(DOC, rows(10.0, 55.0, 100.0))
    assert verdict.ok
    assert verdict.counts["verdict"] == "pass"


def test_both_bounds_are_inclusive_and_a_step_outside_either_is_caught():
    inside = checks.grade_batch(DOC, rows(10.0, 100.0))
    outside = checks.grade_batch(DOC, rows(9.999, 100.001))
    assert inside.ok
    assert outside.counts["by_kind"]["out_of_range"] == 2


def test_a_missing_required_value_is_caught_whether_the_key_is_absent_or_null():
    absent = [{"row_id": "a", "seen_at": "2026-11-01T00:00:00"}]
    null = [{"row_id": "a", "seen_at": "2026-11-01T00:00:00", "weight": None}]
    assert checks.grade_batch(DOC, absent).counts["by_kind"]["missing_required"] == 1
    assert checks.grade_batch(DOC, null).counts["by_kind"]["missing_required"] == 1


def test_an_unexpected_column_is_loud():
    batch = rows(20.0)
    batch[0]["discount_pct"] = 3
    assert checks.grade_batch(DOC, batch).counts["by_kind"]["unexpected_column"] == 1


def test_a_repeated_primary_key_is_caught_and_names_the_first_row():
    batch = rows(20.0, 30.0)
    batch[1]["row_id"] = batch[0]["row_id"]
    verdict = checks.grade_batch(DOC, batch)
    assert verdict.counts["by_kind"]["duplicate_key"] == 1
    assert "first seen at row 0" in verdict.findings[0]["detail"]


def test_a_string_in_a_number_column_is_a_type_mismatch_and_not_a_range_hit():
    verdict = checks.grade_batch(DOC, [{"row_id": "a", "seen_at": "2026-11-01T00:00:00", "weight": "55"}])
    assert verdict.counts["by_kind"] == {"type_mismatch": 1}


def test_a_boolean_is_not_accepted_as_a_number():
    verdict = checks.grade_batch(DOC, [{"row_id": "a", "seen_at": "2026-11-01T00:00:00", "weight": True}])
    assert verdict.counts["by_kind"]["type_mismatch"] == 1


def test_the_range_is_compared_in_canonical_units_so_the_override_moves_the_reading():
    # 30 kilograms is 66 pounds and inside the bound. Read as kilograms against a bound
    # written in pounds it is 66 and still inside, so this pair shows the override is
    # doing arithmetic rather than nothing.
    plain = checks.grade_batch(DOC, rows(30.0))
    as_kg = checks.grade_batch(DOC, rows(30.0), declared_unit_override={"weight": "kg"})
    assert plain.ok
    assert as_kg.ok
    high = checks.grade_batch(DOC, rows(50.0), declared_unit_override={"weight": "kg"})
    assert high.counts["by_kind"]["out_of_range"] == 1


def test_relabelling_a_unit_changes_the_number_and_nothing_else():
    base = rows(20.0, 30.0)
    moved = checks.relabel_unit(base, "weight", 2.0)
    assert [r["weight"] for r in moved] == [40.0, 60.0]
    assert [r["row_id"] for r in moved] == [r["row_id"] for r in base]
    assert [r["weight"] for r in base] == [20.0, 30.0]


def test_relabelling_leaves_a_null_alone():
    moved = checks.relabel_unit([{"row_id": "a", "weight": None}], "weight", 2.0)
    assert moved[0]["weight"] is None


def test_a_control_total_moves_by_the_unit_factor_where_a_row_count_does_not():
    doc = {
        "source_id": "s",
        "columns": [{"name": "weight", "type": "number", "unit": "lb", "range": [0, 1000]}],
    }
    base = [{"weight": 10.0}, {"weight": 20.0}]
    moved = checks.relabel_unit(base, "weight", 16.0)
    before = checks.control_total(doc, base, "weight")
    after = checks.control_total(doc, moved, "weight")
    assert before["rows"] == after["rows"]
    assert after["total"] == before["total"] * 16.0


def test_the_shrinking_unit_arm_is_the_one_a_plausible_range_cannot_see(contracts):
    """The measured claim, asserted here rather than only recorded in a manifest."""
    doc = contracts["supplier_invoices"]
    batch = generate.supplier_invoices()
    kg = checks.relabel_unit(batch, "quantity", 1.0 / 2.2046226218487757)
    oz = checks.relabel_unit(batch, "quantity", 16.0)
    assert checks.grade_batch(doc, batch).counts["by_kind"].get("out_of_range", 0) == 0
    assert checks.grade_batch(doc, kg).counts["by_kind"].get("out_of_range", 0) == 0
    caught = checks.grade_batch(doc, oz).counts["by_kind"]["out_of_range"]
    assert 0 < caught < len(batch)
