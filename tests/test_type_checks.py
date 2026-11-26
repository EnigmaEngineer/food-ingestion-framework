"""The type checkers, graded one at a time with the answer written out.

A mutation pass over checks.py put nine of its eleven survivors in this table, and the
reason is that the batch level checks only ever exercise three of the eight types. A
check reaching a predicate through a whole batch grades the batch assembly. These reach
each predicate directly, which is what a surviving mutant in a one line lambda needs.

The boolean cases are the ones worth stating. In Python a bool is an int, so a type
checker for a number that does not exclude it accepts True as a quantity and the range
check then reads it as 1.
"""

import pytest

from ingest import checks

TRUE_CASES = (
    ("string", "ST-101"),
    ("string", ""),
    ("boolean", True),
    ("boolean", False),
    ("integer", 0),
    ("integer", -4),
    ("number", 0),
    ("number", 1.5),
    ("number", -2),
    ("timestamp", "2026-11-26T09:18:36"),
    ("timestamp", "2026-11-26 09:18:36 MST"),
    ("date", "2026-11-26"),
    ("identifier", "INV-1000"),
    ("identifier", 4211),
    ("epoch_ms", 1795709916883),
    ("epoch_ms", 0),
)

FALSE_CASES = (
    ("string", 4),
    ("string", None),
    ("boolean", 1),
    ("boolean", "true"),
    ("integer", 1.5),
    ("integer", True),
    ("integer", "4"),
    ("number", "1.5"),
    ("number", True),
    ("timestamp", "2026-11-26"),
    ("timestamp", 1795709916883),
    ("date", "2026-11-2"),
    ("date", "2026-11-26T09:18:36"),
    ("date", 20261126),
    ("identifier", True),
    ("identifier", 4.5),
    ("epoch_ms", 1795709916883.0),
    ("epoch_ms", True),
    ("epoch_ms", "1795709916883"),
)


@pytest.mark.parametrize("type_name,value", TRUE_CASES)
def test_the_checker_accepts_what_the_type_means(type_name, value):
    assert checks.TYPE_CHECKS[type_name](value) is True


@pytest.mark.parametrize("type_name,value", FALSE_CASES)
def test_the_checker_refuses_what_the_type_does_not_mean(type_name, value):
    assert checks.TYPE_CHECKS[type_name](value) is False


def test_a_date_is_exactly_ten_characters_and_a_timestamp_is_at_least_nineteen():
    assert checks.TYPE_CHECKS["date"]("1234567890") is True
    assert checks.TYPE_CHECKS["date"]("12345678901") is False
    assert checks.TYPE_CHECKS["date"]("123456789") is False
    assert checks.TYPE_CHECKS["timestamp"]("1" * 19) is True
    assert checks.TYPE_CHECKS["timestamp"]("1" * 18) is False
    assert checks.TYPE_CHECKS["timestamp"]("1" * 40) is True


def test_every_type_the_contract_vocabulary_allows_has_a_checker():
    from ingest import contract

    assert set(contract.KNOWN_TYPES) == set(checks.TYPE_CHECKS)


def test_a_column_missing_a_range_is_skipped_rather_than_raising():
    doc = {
        "source_id": "s",
        "primary_key": [],
        "required": [],
        "columns": [{"name": "q", "type": "number", "unit": "lb"}],
    }
    verdict = checks.grade_batch(doc, [{"q": 10_000_000.0}])
    assert verdict.ok


def test_a_column_missing_a_unit_is_skipped_rather_than_raising():
    doc = {
        "source_id": "s",
        "primary_key": [],
        "required": [],
        "columns": [{"name": "q", "type": "number", "range": [0, 1]}],
    }
    verdict = checks.grade_batch(doc, [{"q": 99.0}])
    assert verdict.ok


def test_a_string_column_carrying_a_range_is_never_range_checked():
    doc = {
        "source_id": "s",
        "primary_key": [],
        "required": [],
        "columns": [{"name": "label", "type": "string", "unit": "lb", "range": [0, 1]}],
    }
    verdict = checks.grade_batch(doc, [{"label": "anything"}])
    assert verdict.ok


def test_an_integer_column_is_range_checked_like_a_number():
    doc = {
        "source_id": "s",
        "primary_key": [],
        "required": [],
        "columns": [{"name": "n", "type": "integer", "unit": "each", "range": [0, 5]}],
    }
    assert checks.grade_batch(doc, [{"n": 5}]).ok
    assert checks.grade_batch(doc, [{"n": 6}]).counts["by_kind"]["out_of_range"] == 1


def test_the_out_of_range_detail_rounds_the_canonical_reading_to_four_places():
    doc = {
        "source_id": "s",
        "primary_key": [],
        "required": [],
        "columns": [{"name": "q", "type": "number", "unit": "kg", "range": [0, 1]}],
    }
    verdict = checks.grade_batch(doc, [{"q": 1.23456789}])
    assert "2.7218" in verdict.findings[0]["detail"]


def test_a_verdict_with_no_findings_reports_no_flagged_rows():
    verdict = checks.Verdict("s", 3)
    assert verdict.ok
    assert verdict.counts["rows_flagged"] == 0
    assert verdict.counts["by_kind"] == {}


def test_a_finding_with_no_row_index_does_not_flag_a_row():
    verdict = checks.Verdict("s", 3)
    verdict.flag("config", "something about the contract")
    assert not verdict.ok
    assert verdict.counts["rows_flagged"] == 0
    assert verdict.counts["findings"] == 1
