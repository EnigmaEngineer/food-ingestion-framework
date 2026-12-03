"""Checks over the external stage model and the per load reconciliation.

The module these grade is a model of three documented COPY INTO behaviours. A model is
the component between the code and a published number, which is the thing nothing
grades, so it gets the same treatment the fixture builder got the day it turned out to
have a real defect in it.
"""

import pytest

from ingest import checks, control, generate, stage_load


@pytest.fixture
def doc(contracts):
    return contracts["supplier_invoices"]


@pytest.fixture
def rows():
    return [
        r for r in generate.supplier_invoices(days=14, seed=23)
        if r["invoiced_at"][:10] == "2026-10-03"
    ]


@pytest.fixture
def declared(doc, rows):
    total = checks.control_total(doc, rows, "extended_cost")
    return {"rows": total["rows"], "total": total["total"]}


def _staged(path, rows, declared=None, malformed=0):
    return stage_load.StagedFile(path, rows, declared, malformed=malformed)


def _ctl(doc):
    ctl = control.open_control(":memory:")
    control.register_source(ctl, doc, "contracts/supplier_invoices.yaml")
    return ctl


def test_the_etag_reads_the_trailer_as_well_as_the_rows(rows, declared):
    """A corrected trailer over unchanged rows is a different file.

    A digest over the rows alone would call it the same file and skip it, which is the
    one case where skipping loses a correction rather than preventing a duplicate.
    """
    moved = dict(declared, total=round(declared["total"] + 1.0, 2))
    assert stage_load.etag(rows, declared) != stage_load.etag(rows, moved)
    assert stage_load.etag(rows, declared) == stage_load.etag(list(rows), dict(declared))


def test_the_etag_does_not_depend_on_the_order_of_a_row_s_keys(rows, declared):
    reordered = [dict(reversed(list(r.items()))) for r in rows]
    assert stage_load.etag(reordered, declared) == stage_load.etag(rows, declared)


def test_a_reordered_batch_is_a_different_file(rows, declared):
    """Row order is part of the payload, because a reorder is not a no change.

    This is the other side of the key order check above. A supplier that sends the same
    rows in a different order has written a different file and the digest says so.
    """
    assert stage_load.etag(list(reversed(rows)), declared) != stage_load.etag(rows, declared)


def test_the_listing_comes_back_in_path_order(rows):
    stage = stage_load.Stage()
    for path in ("b.csv", "a.csv", "c.csv"):
        stage.put(_staged(path, rows))
    assert [f.path for f in stage.listing()] == ["a.csv", "b.csv", "c.csv"]


def test_the_prefix_filters_the_listing(rows):
    stage = stage_load.Stage()
    stage.put(_staged("invoices/one.csv", rows))
    stage.put(_staged("orders/one.csv", rows))
    assert [f.path for f in stage.listing("invoices/")] == ["invoices/one.csv"]


def test_putting_a_file_at_a_known_path_replaces_it(rows, declared):
    stage = stage_load.Stage()
    stage.put(_staged("one.csv", rows, declared))
    stage.put(_staged("one.csv", rows[:2], declared))
    assert len(stage.listing()) == 1
    assert stage.listing()[0].rows_parsed == 2


def test_a_known_path_and_etag_is_skipped_and_nothing_lands(doc, rows, declared):
    stage = stage_load.Stage()
    stage.put(_staged("one.csv", rows, declared))
    meta = stage_load.LoadMetadata()
    table = doc["target"]["table"]

    first = stage_load.copy_into(stage, meta, table)
    assert [f["status"] for f in first["files"]] == ["LOADED"]

    second = stage_load.copy_into(stage, meta, table)
    assert [f["status"] for f in second["files"]] == ["SKIPPED"]
    assert second["rows"] == []


def test_load_metadata_is_per_target_table(doc, rows, declared):
    """A second table loading the same file is a load and not a skip.

    The metadata is keyed per table in the service and a model keyed globally would make
    a second target silently empty.
    """
    stage = stage_load.Stage()
    stage.put(_staged("one.csv", rows, declared))
    meta = stage_load.LoadMetadata()
    stage_load.copy_into(stage, meta, "supplier_invoices")
    other = stage_load.copy_into(stage, meta, "supplier_invoices_archive")
    assert [f["status"] for f in other["files"]] == ["LOADED"]
    assert len(other["rows"]) == len(rows)


def test_a_second_path_carrying_the_same_rows_is_not_skipped(doc, rows, declared):
    """The finding. Load metadata is keyed by a path and not by the rows."""
    stage = stage_load.Stage()
    stage.put(_staged("one.csv", rows, declared))
    stage.put(_staged("one-resend.csv", rows, declared))
    meta = stage_load.LoadMetadata()
    result = stage_load.copy_into(stage, meta, doc["target"]["table"])
    assert sorted(f["status"] for f in result["files"]) == ["LOADED", "LOADED"]
    assert len(result["rows"]) == 2 * len(rows)


def test_the_same_path_with_a_changed_etag_is_not_skipped(doc, rows, declared):
    stage = stage_load.Stage()
    stage.put(_staged("one.csv", rows, declared))
    meta = stage_load.LoadMetadata()
    stage_load.copy_into(stage, meta, doc["target"]["table"])
    changed = [dict(r) for r in rows]
    changed[0]["extended_cost"] = round(changed[0]["extended_cost"] + 5.0, 2)
    stage.put(_staged("one.csv", changed, declared))
    again = stage_load.copy_into(stage, meta, doc["target"]["table"])
    assert [f["status"] for f in again["files"]] == ["LOADED"]


def test_force_ignores_load_metadata(doc, rows, declared):
    stage = stage_load.Stage()
    stage.put(_staged("one.csv", rows, declared))
    meta = stage_load.LoadMetadata()
    table = doc["target"]["table"]
    stage_load.copy_into(stage, meta, table)
    forced = stage_load.copy_into(stage, meta, table, force=True)
    assert [f["status"] for f in forced["files"]] == ["LOADED"]
    assert len(forced["rows"]) == len(rows)


def test_abort_statement_loads_nothing_at_all_and_not_only_the_bad_file(doc, rows, declared):
    """The whole statement fails and the clean file in the same COPY does not land.

    This is the behaviour that makes ABORT_STATEMENT expensive and it is the reason the
    tempting alternative is CONTINUE. A model that failed only the bad file would make
    the choice look free.
    """
    stage = stage_load.Stage()
    stage.put(_staged("bad.csv", rows[:3], declared, malformed=1))
    stage.put(_staged("good.csv", rows, declared))
    result = stage_load.copy_into(
        stage, stage_load.LoadMetadata(), doc["target"]["table"], on_error="ABORT_STATEMENT"
    )
    assert sorted(f["status"] for f in result["files"]) == ["LOAD_FAILED", "LOAD_FAILED"]
    assert result["rows"] == []


def test_skip_file_drops_the_bad_file_and_keeps_the_clean_one(doc, rows, declared):
    stage = stage_load.Stage()
    stage.put(_staged("bad.csv", rows[:3], declared, malformed=1))
    stage.put(_staged("good.csv", rows, declared))
    result = stage_load.copy_into(
        stage, stage_load.LoadMetadata(), doc["target"]["table"], on_error="SKIP_FILE"
    )
    by_file = {f["file"]: f["status"] for f in result["files"]}
    assert by_file == {"bad.csv": "LOAD_FAILED", "good.csv": "LOADED"}
    assert len(result["rows"]) == len(rows)


def test_continue_loads_the_rows_that_parsed_and_reports_both_numbers(doc, rows, declared):
    stage = stage_load.Stage()
    stage.put(_staged("bad.csv", rows[:4], declared, malformed=2))
    result = stage_load.copy_into(
        stage, stage_load.LoadMetadata(), doc["target"]["table"], on_error="CONTINUE"
    )
    row = result["files"][0]
    assert row["status"] == "PARTIALLY_LOADED"
    assert row["rows_parsed"] == 6
    assert row["rows_loaded"] == 4
    assert row["errors_seen"] == 2


def test_a_partially_loaded_file_still_goes_into_load_metadata(doc, rows, declared):
    """The documented behaviour and the one that costs something.

    The rows the format refused are gone and the file will not be read again, so the fix
    is a new path or a FORCE. A model that left a partial file out of the metadata would
    make the second COPY quietly repair it.
    """
    stage = stage_load.Stage()
    stage.put(_staged("bad.csv", rows[:4], declared, malformed=2))
    meta = stage_load.LoadMetadata()
    table = doc["target"]["table"]
    stage_load.copy_into(stage, meta, table, on_error="CONTINUE")
    again = stage_load.copy_into(stage, meta, table, on_error="CONTINUE")
    assert [f["status"] for f in again["files"]] == ["SKIPPED"]


def test_a_failed_file_does_not_go_into_load_metadata(doc, rows, declared):
    stage = stage_load.Stage()
    stage.put(_staged("bad.csv", rows[:3], declared, malformed=1))
    meta = stage_load.LoadMetadata()
    table = doc["target"]["table"]
    stage_load.copy_into(stage, meta, table, on_error="SKIP_FILE")
    assert meta.paths(table) == []


def test_an_unknown_on_error_is_refused_rather_than_treated_as_a_default():
    with pytest.raises(ValueError) as exc:
        stage_load.copy_into(
            stage_load.Stage(), stage_load.LoadMetadata(), "t", on_error="IGNORE"
        )
    assert "ABORT_STATEMENT" in str(exc.value)


def test_a_clean_copy_reconciles_against_the_trailers_of_the_files_it_read(doc, rows, declared):
    stage = stage_load.Stage()
    stage.put(_staged("one.csv", rows, declared))
    result = stage_load.copy_into(stage, stage_load.LoadMetadata(), doc["target"]["table"])
    recon = stage_load.reconcile_copy(doc, result, "extended_cost")
    assert recon["verdict"] == "pass"
    assert recon["variance"] == 0.0
    assert recon["row_variance"] == 0
    assert recon["control_basis"] == "declared"


def test_a_skipped_file_contributes_to_neither_side_of_the_reconciliation(doc, rows, declared):
    """A COPY that read one file and skipped another reconciles against the one it read.

    If the skipped file's trailer counted, every resend would look like a shortfall of
    exactly its own size and the audit would fill with breaks that are correct loads.
    """
    stage = stage_load.Stage()
    stage.put(_staged("one.csv", rows, declared))
    meta = stage_load.LoadMetadata()
    table = doc["target"]["table"]
    stage_load.copy_into(stage, meta, table)
    stage.put(_staged("two.csv", rows, declared))
    result = stage_load.copy_into(stage, meta, table)
    recon = stage_load.reconcile_copy(doc, result, "extended_cost")
    assert recon["files_skipped"] == 1
    assert recon["files_loaded"] == 1
    assert recon["declared_rows"] == declared["rows"]
    assert recon["verdict"] == "pass"


def test_everything_skipped_is_a_no_op_and_nothing_skipped_is_a_break(doc, rows, declared):
    """The two cases the row count cannot tell apart, which is why files_skipped exists."""
    stage = stage_load.Stage()
    stage.put(_staged("one.csv", rows, declared))
    meta = stage_load.LoadMetadata()
    table = doc["target"]["table"]
    stage_load.copy_into(stage, meta, table)

    skipped = stage_load.reconcile_copy(
        doc, stage_load.copy_into(stage, meta, table), "extended_cost"
    )
    assert (skipped["rows_loaded"], skipped["files_skipped"]) == (0, 1)
    assert skipped["verdict"] == "no_op"

    empty = stage_load.reconcile_copy(
        doc, stage_load.copy_into(stage_load.Stage(), stage_load.LoadMetadata(), table),
        "extended_cost",
    )
    assert (empty["rows_loaded"], empty["files_skipped"]) == (0, 0)
    assert empty["verdict"] == "break"


def test_rows_dropped_by_the_format_are_a_break_even_though_the_copy_returned(doc, rows, declared):
    stage = stage_load.Stage()
    stage.put(_staged("bad.csv", rows[:4], declared, malformed=2))
    result = stage_load.copy_into(
        stage, stage_load.LoadMetadata(), doc["target"]["table"], on_error="CONTINUE"
    )
    recon = stage_load.reconcile_copy(doc, result, "extended_cost")
    assert recon["rows_dropped_by_format"] == 2
    assert recon["verdict"] == "break"
    assert recon["variance"] < 0


def test_a_file_with_no_trailer_breaks_and_records_its_basis(doc, rows):
    stage = stage_load.Stage()
    stage.put(_staged("one.csv", rows))
    result = stage_load.copy_into(stage, stage_load.LoadMetadata(), doc["target"]["table"])
    recon = stage_load.reconcile_copy(doc, result, "extended_cost")
    assert recon["control_basis"] == "none"
    assert recon["variance"] is None
    assert recon["verdict"] == "break"
    assert recon["undeclared_files"] == ["one.csv"]


def test_one_undeclared_file_among_declared_ones_takes_the_whole_copy_to_none(doc, rows, declared):
    """A mixed COPY must not reconcile on the subset that declared.

    Summing the trailers that exist and comparing against every row loaded would report
    a shortfall of exactly the undeclared file, which reads like a transport loss rather
    than like a supplier that stopped sending trailers.
    """
    stage = stage_load.Stage()
    stage.put(_staged("one.csv", rows, declared))
    stage.put(_staged("two.csv", rows))
    result = stage_load.copy_into(stage, stage_load.LoadMetadata(), doc["target"]["table"])
    recon = stage_load.reconcile_copy(doc, result, "extended_cost")
    assert recon["control_basis"] == "none"
    assert recon["undeclared_files"] == ["two.csv"]
    assert recon["verdict"] == "break"


def test_a_row_count_that_agrees_while_the_total_does_not_still_breaks(doc, rows, declared):
    """The separating case for the and in the verdict.

    A trailer with the right count and a wrong total is a supplier arithmetic error and
    a verdict gated on the row count alone would pass it.
    """
    stage = stage_load.Stage()
    wrong = dict(declared, total=round(declared["total"] + 50.0, 2))
    stage.put(_staged("one.csv", rows, wrong))
    result = stage_load.copy_into(stage, stage_load.LoadMetadata(), doc["target"]["table"])
    recon = stage_load.reconcile_copy(doc, result, "extended_cost")
    assert recon["row_variance"] == 0
    assert recon["variance"] == -50.0
    assert recon["verdict"] == "break"


def test_a_total_that_agrees_while_the_row_count_does_not_still_breaks(doc, rows, declared):
    """The other separating case, and the one the and was added for.

    A trailer claiming one more row at the same total is what a dropped zero valued row
    looks like, and the sum agrees to the cent.
    """
    stage = stage_load.Stage()
    wrong = dict(declared, rows=declared["rows"] + 1)
    stage.put(_staged("one.csv", rows, wrong))
    result = stage_load.copy_into(stage, stage_load.LoadMetadata(), doc["target"]["table"])
    recon = stage_load.reconcile_copy(doc, result, "extended_cost")
    assert recon["variance"] == 0.0
    assert recon["row_variance"] == -1
    assert recon["verdict"] == "break"


def test_a_failed_file_breaks_the_copy_even_when_another_file_landed(doc, rows, declared):
    stage = stage_load.Stage()
    stage.put(_staged("bad.csv", rows[:3], declared, malformed=1))
    stage.put(_staged("good.csv", rows, declared))
    result = stage_load.copy_into(
        stage, stage_load.LoadMetadata(), doc["target"]["table"], on_error="SKIP_FILE"
    )
    recon = stage_load.reconcile_copy(doc, result, "extended_cost")
    assert recon["files_failed"] == 1
    assert recon["rows_loaded"] == len(rows)
    assert recon["verdict"] == "break"


def test_the_audit_row_carries_the_file_counts(doc, rows, declared):
    ctl = _ctl(doc)
    try:
        stage = stage_load.Stage()
        stage.put(_staged("one.csv", rows, declared))
        stage.put(_staged("two.csv", rows, declared))
        meta = stage_load.LoadMetadata()
        table = doc["target"]["table"]
        stage_load.copy_into(stage, meta, table)
        stage.put(_staged("three.csv", rows, declared))
        result = stage_load.copy_into(stage, meta, table)
        stage_load.load_stage_copy(ctl, doc, result, "extended_cost")
        row = control.load_audit_rows(ctl, doc["source_id"])[-1]
        assert (row["files_loaded"], row["files_skipped"]) == (1, 2)
    finally:
        ctl.close()


def test_a_no_op_does_not_advance_the_watermark(doc, rows, declared):
    """A COPY that read nothing must not move the watermark past rows it never saw."""
    ctl = _ctl(doc)
    try:
        stage = stage_load.Stage()
        stage.put(_staged("one.csv", rows, declared))
        meta = stage_load.LoadMetadata()
        table = doc["target"]["table"]
        first = stage_load.copy_into(stage, meta, table)
        stage_load.load_stage_copy(ctl, doc, first, "extended_cost")
        moved = control.get_watermark(ctl, doc["source_id"])
        assert moved is not None

        second = stage_load.copy_into(stage, meta, table)
        out = stage_load.load_stage_copy(ctl, doc, second, "extended_cost")
        assert out["audit_verdict"] == "no_op"
        assert out["watermark_recorded"] is None
        assert control.get_watermark(ctl, doc["source_id"]) == moved
    finally:
        ctl.close()


def test_a_no_op_audit_row_records_no_rows_and_one_skipped_file(doc, rows, declared):
    ctl = _ctl(doc)
    try:
        stage = stage_load.Stage()
        stage.put(_staged("one.csv", rows, declared))
        meta = stage_load.LoadMetadata()
        table = doc["target"]["table"]
        stage_load.copy_into(stage, meta, table)
        result = stage_load.copy_into(stage, meta, table)
        stage_load.load_stage_copy(ctl, doc, result, "extended_cost")
        row = control.load_audit_rows(ctl, doc["source_id"])[-1]
        assert row["verdict"] == "no_op"
        assert (row["rows_read"], row["files_loaded"], row["files_skipped"]) == (0, 0, 1)
        assert row["control_basis"] == "none"
    finally:
        ctl.close()


def test_a_duplication_inside_one_copy_reconciles_and_the_key_check_catches_it(
    doc, rows, declared
):
    out = stage_load.duplication_visibility(doc, "extended_cost", rows, declared)
    one = out["single_path"]
    two = out["second_path_same_rows"]
    assert one["rows_loaded"] == len(rows)
    assert two["rows_loaded"] == 2 * len(rows)
    assert one["variance"] == two["variance"] == 0.0
    assert one["duplicate_keys"] == 0
    assert two["duplicate_keys"] == len(rows)
    assert two["reconciliation_verdict"] == "pass"


def test_a_resend_on_a_later_copy_leaves_every_audit_row_correct(doc, rows, declared):
    """The result the day turned on, asserted rather than only measured.

    Two COPYs, each reconciling against its own file's trailer, each recorded as a pass
    with a variance of zero. The target holds twice the rows. Nothing in a per load
    reconciliation can see it, and the duplicate keys only appear when the two loads are
    graded together, which no per load check does.
    """
    ctl = _ctl(doc)
    try:
        first = _staged("one.csv", rows, declared)
        resend = _staged("one-resend.csv", rows, declared)

        def step(files):
            def build():
                stage = stage_load.Stage()
                for f in files:
                    stage.put(f)
                return stage, {}

            return build

        out = stage_load.replay_copies(
            ctl, doc, "extended_cost", [step([first]), step([first, resend])]
        )
    finally:
        ctl.close()

    assert out["copies"] == 2
    assert out["audited_rows_loaded"] == 2 * len(rows)
    assert out["audited_absolute_variance"] == 0.0
    assert out["audit_rows_reporting_a_break"] == 0
    assert out["rows_in_target"] == 2 * len(rows)
    assert out["distinct_keys_in_target"] == len(rows)
    assert out["duplicated_rows_in_target"] == len(rows)
    assert out["duplicate_key_findings"] == len(rows)


def test_a_replay_with_no_resend_leaves_the_target_free_of_duplicates(doc, rows, declared):
    """The control arm. Without it the check above grades nothing about the resend."""
    ctl = _ctl(doc)
    try:
        first = _staged("one.csv", rows, declared)

        def build():
            stage = stage_load.Stage()
            stage.put(first)
            return stage, {}

        out = stage_load.replay_copies(ctl, doc, "extended_cost", [build, build])
    finally:
        ctl.close()

    assert out["copies"] == 2
    assert out["per_copy"][1]["verdict"] == "no_op"
    assert out["rows_in_target"] == len(rows)
    assert out["duplicated_rows_in_target"] == 0
    assert out["duplicate_key_findings"] == 0


def test_the_replay_shares_load_metadata_across_its_copies(doc, rows, declared):
    """A replay building fresh metadata per COPY would report no skips at all.

    The shared metadata is the thing being modelled and a mutation moving it inside the
    loop makes every arm above look like a first load.
    """
    ctl = _ctl(doc)
    try:
        def build():
            stage = stage_load.Stage()
            stage.put(_staged("one.csv", rows, declared))
            return stage, {}

        out = stage_load.replay_copies(ctl, doc, "extended_cost", [build, build, build])
    finally:
        ctl.close()
    assert [c["files_skipped"] for c in out["per_copy"]] == [0, 1, 1]


def test_a_skipped_file_reports_zeroes_and_not_the_rows_it_would_have_loaded(doc, rows, declared):
    """Every field of a SKIPPED row, because the reconciliation filters them out.

    reconcile_copy drops skipped files before it sums anything, so these numbers never
    reach a published figure and nothing was checking them. A mutation pass moved all of
    them by one and survived. They are read by anybody looking at a COPY result by hand,
    which is the audience a result row has.
    """
    stage = stage_load.Stage()
    stage.put(_staged("one.csv", rows, declared))
    meta = stage_load.LoadMetadata()
    table = doc["target"]["table"]
    stage_load.copy_into(stage, meta, table)
    row = stage_load.copy_into(stage, meta, table)["files"][0]
    assert row == {
        "file": "one.csv",
        "status": "SKIPPED",
        "rows_parsed": 0,
        "rows_loaded": 0,
        "errors_seen": 0,
        "declared_rows": None,
        "declared_total": None,
    }


def test_a_failed_file_reports_what_it_parsed_and_that_it_loaded_none_of_it(doc, rows, declared):
    """A LOAD_FAILED row carries the parse count, which is the number worth having.

    rows_loaded is zero and rows_parsed is the whole file, so a reader can tell a file
    that failed at row one from a file that failed at row nine hundred.
    """
    stage = stage_load.Stage()
    stage.put(_staged("bad.csv", rows[:4], declared, malformed=2))
    result = stage_load.copy_into(
        stage, stage_load.LoadMetadata(), doc["target"]["table"], on_error="SKIP_FILE"
    )
    assert result["files"][0] == {
        "file": "bad.csv",
        "status": "LOAD_FAILED",
        "rows_parsed": 6,
        "rows_loaded": 0,
        "errors_seen": 2,
        "declared_rows": None,
        "declared_total": None,
    }


def test_an_aborted_statement_reports_the_same_shape_for_every_candidate(doc, rows, declared):
    """Including the clean file, which parsed fine and loaded nothing anyway."""
    stage = stage_load.Stage()
    stage.put(_staged("bad.csv", rows[:4], declared, malformed=2))
    stage.put(_staged("good.csv", rows, declared))
    result = stage_load.copy_into(
        stage, stage_load.LoadMetadata(), doc["target"]["table"], on_error="ABORT_STATEMENT"
    )
    by_file = {f["file"]: f for f in result["files"]}
    assert by_file["good.csv"]["rows_parsed"] == len(rows)
    assert by_file["good.csv"]["rows_loaded"] == 0
    assert by_file["good.csv"]["errors_seen"] == 0
    assert by_file["bad.csv"]["errors_seen"] == 2


def test_a_file_with_no_malformed_rows_defaults_to_none_of_them(rows):
    """The malformed default. Every arm above passes it, so nothing exercised zero."""
    assert _staged("one.csv", rows).malformed == 0
    assert _staged("one.csv", rows).rows_parsed == len(rows)


def test_a_variance_of_exactly_the_tolerance_reconciles_and_one_cent_more_does_not(
    doc, rows, declared
):
    """The boundary the comparison is written on, both sides of it.

    A tolerance compared with a strict greater than and one compared with greater or
    equal agree on every input except a variance of exactly the tolerance. That input is
    buildable here because the trailer total is whatever this check writes into it.
    """
    stage = stage_load.Stage()
    exact = dict(declared, total=round(declared["total"] - 0.005, 6))
    stage.put(_staged("one.csv", rows, exact))
    recon = stage_load.reconcile_copy(
        doc,
        stage_load.copy_into(stage, stage_load.LoadMetadata(), doc["target"]["table"]),
        "extended_cost",
    )
    assert recon["variance"] == 0.005
    assert recon["verdict"] == "pass"

    over = stage_load.Stage()
    beyond = dict(declared, total=round(declared["total"] - 0.006, 6))
    over.put(_staged("one.csv", rows, beyond))
    worse = stage_load.reconcile_copy(
        doc,
        stage_load.copy_into(over, stage_load.LoadMetadata(), doc["target"]["table"]),
        "extended_cost",
    )
    assert worse["variance"] == 0.006
    assert worse["verdict"] == "break"
