"""Grade the routing policy rather than the table it writes to.

The interesting claim this module makes is not that rows can be set aside. It is that
a batch level finding cannot be answered by setting rows aside, so the route holds the
whole load instead. Both halves of that get a test, and so does the default for a
finding kind nothing has heard of, because that default is the thing that decides
whether a check added next week grades anything.
"""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ingest import checks, contract, drift, generate, quarantine  # noqa: E402


@pytest.fixture(scope="module")
def doc():
    return contract.load(Path(__file__).resolve().parents[1] / "contracts" / "supplier_invoices.yaml")


@pytest.fixture(scope="module")
def rows():
    return generate.supplier_invoices()


def test_a_clean_batch_lands_every_row(doc, rows):
    verdict = checks.grade_batch(doc, rows)
    routed = quarantine.route(doc["source_id"], rows, verdict, [])
    assert routed.held is False
    assert routed.counts["rows_landed"] == len(rows)
    assert routed.counts["rows_quarantined"] == 0
    assert routed.counts["verdict"] == "pass"


def test_a_row_level_finding_sets_that_row_aside_and_lands_the_rest(doc, rows):
    bad = [dict(r) for r in rows]
    bad[3]["quantity"] = 99999.0
    verdict = checks.grade_batch(doc, bad)
    routed = quarantine.route(doc["source_id"], bad, verdict, [])
    assert routed.held is False
    assert routed.quarantined_indexes == [3]
    assert routed.counts["rows_landed"] == len(bad) - 1
    assert routed.counts["verdict"] == "partial"
    assert "out_of_range" in routed.reason_for(3)


def test_a_batch_level_finding_holds_the_whole_load(doc, rows):
    """The point of the module. Nothing lands, including the rows with no finding.

    A route that quarantined 84 of 84 rows and called the load partial would write an
    audit row that reads as a success with some losses, which is the reading this whole
    design is trying to stop.
    """
    moved = [dict(r) for r in rows]
    for row in moved:
        row["quantity_unit"] = "kg"
    findings = drift.the_declared_unit_is_permitted_and_unchanged(doc, moved)
    assert findings, "the fixture has to produce a finding or this test grades nothing"
    routed = quarantine.route(doc["source_id"], moved, checks.grade_batch(doc, moved), findings)
    assert routed.held is True
    assert routed.landed_indexes == []
    assert routed.quarantined_indexes == list(range(len(moved)))
    assert routed.counts["verdict"] == "hold"


def test_an_unexpected_column_holds_rather_than_quarantining_its_rows(doc, rows):
    """A shape change arrives carrying a row number and is not a property of the row."""
    widened = [dict(r) for r in rows]
    for row in widened:
        row["pallet_id"] = "PAL-1"
    routed = quarantine.route(doc["source_id"], widened, checks.grade_batch(doc, widened), [])
    assert routed.held is True
    assert any("unexpected_column" in r for r in routed.hold_reasons)


def test_a_finding_kind_nothing_lists_holds_the_batch():
    assert quarantine.disposition("a_kind_added_next_week") == quarantine.HOLD_BATCH


def test_an_advisory_kind_does_not_hold_and_does_not_quarantine(doc, rows):
    advisory = drift.DriftFinding("unbaselined_group", "quantity", "no trailing median")
    routed = quarantine.route(doc["source_id"], rows, checks.grade_batch(doc, rows), [advisory])
    assert routed.held is False
    assert routed.counts["rows_landed"] == len(rows)
    assert routed.counts["advisories"] == 1


def test_every_kind_either_check_produces_has_a_disposition(doc, rows):
    """Catches a new finding kind reaching the route without anybody deciding about it.

    The default is a hold, so an unlisted kind is safe rather than silent. This test is
    about noticing, which is a different job.
    """
    produced = set()
    moved = checks.relabel_unit(rows, "quantity", 16.0)
    for v in (checks.grade_batch(doc, moved), checks.grade_batch(doc, rows)):
        produced.update(f["kind"] for f in v.findings)
    for name in ("missing_required", "type_mismatch", "duplicate_key", "unexpected_column"):
        produced.add(name)
    for finding in drift.grade_batch(doc, moved, baseline=None):
        produced.add(finding.kind)
    unlisted = sorted(
        k for k in produced if k not in quarantine.POLICY and k not in quarantine.ADVISORY
    )
    assert unlisted == []


def test_a_quarantined_row_serialises_whole(doc, rows):
    bad = [dict(r) for r in rows]
    bad[0]["quantity"] = -5.0
    routed = quarantine.route(doc["source_id"], bad, checks.grade_batch(doc, bad), [])
    entries = quarantine.payloads(routed)
    assert len(entries) == 1
    back = json.loads(entries[0]["payload"])
    assert back == bad[0]
    assert entries[0]["reason"]


def test_a_held_batch_quarantines_every_row_with_the_batch_reason(doc, rows):
    moved = [dict(r) for r in rows]
    for row in moved:
        row["quantity_unit"] = "kg"
    findings = drift.the_declared_unit_is_permitted_and_unchanged(doc, moved)
    routed = quarantine.route(doc["source_id"], moved, checks.grade_batch(doc, moved), findings)
    entries = quarantine.payloads(routed)
    assert len(entries) == len(moved)
    assert all("unpermitted_declared_unit" in e["reason"] for e in entries)


def test_a_quarantined_payload_is_written_with_its_keys_sorted(doc, rows):
    """The mutant that turned sort_keys off survived, because the only check parsed the text.

    A payload that is compared or digested has to be stable, and a dictionary written in
    insertion order is stable only until somebody reorders a generator.
    """
    bad = [dict(r) for r in rows]
    bad[0]["quantity"] = -5.0
    routed = quarantine.route(doc["source_id"], bad, checks.grade_batch(doc, bad), [])
    text = quarantine.payloads(routed)[0]["payload"]
    keys = [k.strip('"') for k in __import__("re").findall(r'"[^"]+":', text)]
    assert keys == sorted(keys)


def test_a_row_finding_carrying_no_row_number_does_not_become_a_row(doc, rows):
    """The and in the row branch survived as an or, because nothing produced this shape.

    A per row kind with no row index is a check reporting about the batch under a row
    level name. It must not land as a quarantine entry keyed on None.
    """

    class Bare:
        findings = [{"kind": "out_of_range", "detail": "no row number", "row": None}]

    routed = quarantine.route(doc["source_id"], rows, Bare(), [])
    assert routed.row_reasons == {}
    assert routed.counts["rows_landed"] == len(rows)
