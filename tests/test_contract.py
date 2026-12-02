"""The contract rules, graded directly against documents built here.

Every rule is also graded by a planted defect in test_defects.py. These checks are the
other half, which is that a rule passes on something correct. A rule that refuses
everything would satisfy the defect checks on its own.
"""

import pytest

from ingest import contract

GOOD = {
    "source_id": "sample",
    "connector": "logic_app_sftp",
    "schedule": "0 * * * *",
    "watermark_column": "seen_at",
    "target": {"schema": "raw", "table": "sample"},
    "primary_key": ["row_id"],
    "required": ["row_id", "seen_at", "weight"],
    "columns": [
        {"name": "row_id", "type": "string"},
        {"name": "seen_at", "type": "timestamp"},
        {"name": "weight", "type": "number", "unit": "lb", "range": [0, 100]},
    ],
}


def test_a_correct_contract_has_no_findings():
    assert contract.findings(GOOD) == []


def test_every_rule_runs_and_reports_a_list():
    graded = contract.grade(GOOD)
    assert set(graded) == set(contract.RULES_BY_NAME)
    assert all(isinstance(v, list) for v in graded.values())


def test_a_detail_string_names_the_thing_it_found():
    broken = dict(GOOD, watermark_column="arrived_at")
    hits = contract.the_watermark_column_is_declared_and_orderable(broken)
    assert hits and "arrived_at" in hits[0]


def test_an_identifier_and_an_epoch_are_numbers_that_need_no_unit():
    doc = dict(
        GOOD,
        watermark_column="stamp",
        primary_key=["ident"],
        required=["ident", "stamp"],
        columns=[
            {"name": "ident", "type": "identifier"},
            {"name": "stamp", "type": "epoch_ms"},
        ],
    )
    assert contract.every_numeric_column_declares_a_unit(doc) == []
    assert contract.every_numeric_column_declares_a_plausible_range(doc) == []
    assert contract.the_watermark_column_is_declared_and_orderable(doc) == []


def test_a_quantity_still_needs_both_even_when_it_sits_beside_an_identifier():
    doc = dict(
        GOOD,
        columns=[
            {"name": "row_id", "type": "identifier"},
            {"name": "seen_at", "type": "timestamp"},
            {"name": "weight", "type": "number", "unit": "lb"},
        ],
    )
    assert contract.every_numeric_column_declares_a_unit(doc) == []
    assert len(contract.every_numeric_column_declares_a_plausible_range(doc)) == 1


def test_a_range_whose_bounds_are_equal_is_allowed_because_a_constant_column_is_legal():
    doc = dict(
        GOOD,
        columns=[
            {"name": "row_id", "type": "string"},
            {"name": "seen_at", "type": "timestamp"},
            {"name": "weight", "type": "number", "unit": "lb", "range": [5, 5]},
        ],
    )
    assert contract.every_numeric_column_declares_a_plausible_range(doc) == []


def test_loading_something_that_is_not_a_mapping_raises(tmp_path):
    path = tmp_path / "bad.yaml"
    path.write_text("- one\n- two\n", encoding="utf-8")
    with pytest.raises(contract.ContractError):
        contract.load(path)


def test_the_committed_contracts_all_pass(contracts):
    for source_id, doc in sorted(contracts.items()):
        assert contract.findings(doc) == [], source_id


def test_every_committed_contract_names_a_distinct_target(contracts):
    """Five contracts now, and no two of them share a table.

    The count was pinned at four and the pin is now the directory listing rather than a
    literal. A hard four was a check that had to be edited by the person
    adding a source, which is the one person who already knows the number went up. The
    property worth holding is that no two contracts write to the same table, because
    that is the one a reviewer cannot see by counting files.
    """
    targets = {(d["target"]["schema"], d["target"]["table"]) for d in contracts.values()}
    assert len(contracts) >= 4
    assert len(targets) == len(contracts)
    assert len({d["source_id"] for d in contracts.values()}) == len(contracts)


def test_a_column_entry_that_is_not_a_mapping_is_reported_and_not_crashed_on():
    """A mutation pass put three survivors behind this case and nothing exercised it."""
    doc = dict(GOOD, columns=list(GOOD["columns"]) + ["weight"])
    hits = contract.every_column_declares_a_known_type(doc)
    assert any("declares no name" in h for h in hits)


def test_a_column_entry_with_no_name_is_reported_rather_than_typed():
    doc = dict(GOOD, columns=list(GOOD["columns"]) + [{"type": "string"}])
    hits = contract.every_column_declares_a_known_type(doc)
    assert any("declares no name" in h for h in hits)


def test_a_malformed_column_entry_is_left_out_of_the_name_list():
    doc = dict(GOOD, columns=list(GOOD["columns"]) + ["weight", {"type": "string"}])
    assert contract.column_names(doc) == ["row_id", "seen_at", "weight"]


def test_a_malformed_column_entry_is_left_out_of_the_numeric_list():
    doc = dict(GOOD, columns=list(GOOD["columns"]) + ["weight", {"type": "number"}])
    numeric = contract.numeric_columns(doc)
    assert [c["name"] for c in numeric] == ["weight"]


def test_a_contract_with_a_malformed_column_still_grades_every_other_rule():
    doc = dict(GOOD, columns=list(GOOD["columns"]) + ["weight"])
    graded = contract.grade(doc)
    assert set(graded) == set(contract.RULES_BY_NAME)
    assert graded["every_required_column_is_declared"] == []


def test_a_contract_with_no_columns_key_at_all_reports_rather_than_raising():
    doc = {k: v for k, v in GOOD.items() if k != "columns"}
    findings = contract.findings(doc)
    assert any("missing key columns" in f for f in findings)
    assert any("is not a declared column" in f for f in findings)


def test_a_range_of_three_values_is_reported_and_never_unpacked():
    """The surviving mutant here turned the shape guard into a crash on unpacking."""
    doc = dict(
        GOOD,
        columns=[
            {"name": "row_id", "type": "string"},
            {"name": "seen_at", "type": "timestamp"},
            {"name": "weight", "type": "number", "unit": "lb", "range": [0, 50, 100]},
        ],
    )
    hits = contract.every_numeric_column_declares_a_plausible_range(doc)
    assert hits == ["column weight declares a range that is not a pair"]


def test_a_range_that_is_a_single_number_is_reported_rather_than_measured():
    doc = dict(
        GOOD,
        columns=[
            {"name": "row_id", "type": "string"},
            {"name": "seen_at", "type": "timestamp"},
            {"name": "weight", "type": "number", "unit": "lb", "range": 50},
        ],
    )
    hits = contract.every_numeric_column_declares_a_plausible_range(doc)
    assert hits == ["column weight declares a range that is not a pair"]


def test_a_range_of_one_value_is_reported():
    doc = dict(
        GOOD,
        columns=[
            {"name": "row_id", "type": "string"},
            {"name": "seen_at", "type": "timestamp"},
            {"name": "weight", "type": "number", "unit": "lb", "range": [50]},
        ],
    )
    assert contract.every_numeric_column_declares_a_plausible_range(doc) != []
