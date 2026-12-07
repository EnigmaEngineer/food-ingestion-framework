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


# The route, wired on 2026-12-07. Everything above this line graded a COPY and an audit
# row. These grade what the control table does about what the COPY brought in.


@pytest.fixture
def halves():
    """Two consecutive windows from one corpus, split on the day.

    The baseline has to come from loads that were accepted and the batch being graded
    has to arrive after them. A split on the row index would put the same days on both
    sides and compare a window against itself.
    """
    rows = generate.supplier_invoices()
    days = sorted({r["invoiced_at"][:10] for r in rows})
    cut = days[len(days) // 2]
    return (
        [r for r in rows if r["invoiced_at"][:10] < cut],
        [r for r in rows if r["invoiced_at"][:10] >= cut],
    )


def _copy(ctl, doc, payload, path, route=True):
    stage = stage_load.Stage()
    total = checks.control_total(doc, payload, "extended_cost")
    stage.put(_staged(path, payload, {"rows": total["rows"], "total": total["total"]}))
    result = stage_load.copy_into(stage, stage_load.LoadMetadata(), doc["target"]["table"])
    return stage_load.load_stage_copy(ctl, doc, result, "extended_cost", route=route)


def _out_of_range(row, quantity=99999.0):
    """A row whose quantity is outside its range and whose money still reconciles.

    Moving the quantity alone breaks the declared identity too, so the row carries two
    findings and the batch can tip into a hold on the share. That is correct behaviour
    and it made the first draft of these checks assert the wrong verdict. The extended
    cost moves with the quantity here, so the range is the only thing that fires.
    """
    return dict(row, quantity=quantity,
                extended_cost=round(quantity * row["unit_price"], 2))


def _silent_kg(rows):
    """Quantity divided and price multiplied, so the money still reconciles.

    This is the case the whole project exists for. Every type check passes, the identity
    holds, the control total agrees, and the column means something different.
    """
    factor = 2.2046226218487757
    return [
        dict(r, quantity=round(r["quantity"] / factor, 4),
             unit_price=round(r["unit_price"] * factor, 4))
        for r in rows
    ]


def test_a_per_row_finding_lands_the_rest_and_leaves_the_bad_rows_in_the_table(doc, halves):
    """Three bad rows cost three rows and not the load.

    The audit row said rows_quarantined 3 for five days while the quarantine table held
    nothing and all 84 rows landed. That number is now the number of rows a reviewer can
    actually go and read.
    """
    _, later = halves
    payload = [dict(r) for r in later]
    for i in (0, 4, 9):
        payload[i] = _out_of_range(payload[i])

    ctl = _ctl(doc)
    out = _copy(ctl, doc, payload, "bad.csv")

    assert out["audit_verdict"] == "partial"
    assert out["held"] is False
    assert out["rows_landed"] == len(payload) - 3
    held_rows = control.quarantined(ctl, doc["source_id"])
    assert len(held_rows) == 3
    assert all("out_of_range" in r["reason"] for r in held_rows)
    # The watermark moves, because 39 rows did land and re-reading the window would
    # duplicate every one of them.
    assert control.get_watermark(ctl, doc["source_id"]) is not None


def test_a_batch_level_finding_holds_the_load_and_the_watermark(doc, halves):
    earlier, later = halves
    ctl = _ctl(doc)
    first = _copy(ctl, doc, earlier, "one.csv")
    assert first["audit_verdict"] == "pass"
    after_first = control.get_watermark(ctl, doc["source_id"])

    second = _copy(ctl, doc, _silent_kg(later), "two.csv")
    assert second["held"] is True
    assert second["audit_verdict"] == "hold"
    assert second["rows_landed"] == 0
    assert any("baseline_shift" in r for r in second["hold_reasons"])
    # The whole batch sits in quarantine under the batch's reason rather than a row's.
    assert len(control.quarantined(ctl, doc["source_id"])) == len(later)
    assert control.get_watermark(ctl, doc["source_id"]) == after_first


def test_the_unrouted_path_lands_every_drifted_row_and_reports_a_pass(doc, halves):
    """The result the wiring is worth, measured against the behaviour it replaced.

    The old path never wrote a baseline, so the check that catches a silent unit switch
    had nothing to compare against and could not fire at all. Both loads report pass and
    42 changed rows land. This is asserted rather than only described, because it is the
    number the completion write-up leads with.
    """
    earlier, later = halves
    ctl = _ctl(doc)
    first = _copy(ctl, doc, earlier, "one.csv", route=False)
    second = _copy(ctl, doc, _silent_kg(later), "two.csv", route=False)

    assert first["audit_verdict"] == "pass"
    assert second["audit_verdict"] == "pass"
    assert second["rows_landed"] == len(later)
    assert control.quarantined(ctl, doc["source_id"]) == []
    assert control.read_baseline(ctl, doc["source_id"], "unit_price") == {}


def test_a_held_load_does_not_move_the_baseline_onto_the_drift(doc, halves):
    """The specific way a distributional check destroys itself.

    If a held batch writes its medians, the next load agrees with the drift and reports
    clean. loads_seen is the tell: it counts the loads that contributed, so a second
    value in that set means the held load got in.
    """
    earlier, later = halves
    ctl = _ctl(doc)
    _copy(ctl, doc, earlier, "one.csv")
    before = control.read_baseline(ctl, doc["source_id"], "unit_price")
    _copy(ctl, doc, _silent_kg(later), "two.csv")
    after = control.read_baseline(ctl, doc["source_id"], "unit_price")

    assert after == before
    assert {v["loads"] for v in after.values()} == {1}


def test_the_baseline_comes_from_the_rows_that_landed_and_not_the_batch(doc, halves):
    """A quarantined row is not in the median either.

    One group's rows are pushed far out of range so the route sets them aside. If the
    baseline were built from the batch, that group's median would carry the rejected
    value. The group should be absent instead, because nothing of it landed.
    """
    earlier, _ = halves
    group = earlier[0]["item_code"]
    payload = [
        _out_of_range(r) if r["item_code"] == group else dict(r)
        for r in earlier
    ]
    ctl = _ctl(doc)
    out = _copy(ctl, doc, payload, "mixed.csv")
    assert out["audit_verdict"] == "partial"

    baseline = control.read_baseline(ctl, doc["source_id"], "unit_price")
    landed_groups = {r["item_code"] for r in out_landed(payload, group)}
    assert group not in {k[0] for k in baseline}
    assert {k[0] for k in baseline} <= landed_groups


def out_landed(payload, excluded):
    return [r for r in payload if r["item_code"] != excluded]


def test_the_watermark_never_passes_a_row_that_was_set_aside(doc, halves):
    """The newest row is the bad one, which is the case that costs something.

    Taking the maximum over the batch advances past a row that never landed, so the row
    is skipped for good and a reviewer releasing it has nothing to replay against.
    """
    earlier, _ = halves
    payload = sorted((dict(r) for r in earlier), key=lambda r: r["invoiced_at"])
    # The generator gives every row in a day the same stamp, so the bad row is moved to
    # a stamp of its own. Without that this check passes for the wrong reason.
    newest = "2026-10-20T06:30:00"
    payload[-1] = _out_of_range(dict(payload[-1], invoiced_at=newest))

    ctl = _ctl(doc)
    out = _copy(ctl, doc, payload, "newest-bad.csv")
    assert out["audit_verdict"] == "partial"
    assert out["watermark_recorded"] is not None
    assert out["watermark_recorded"] < newest


def test_a_shared_watermark_stamp_advances_past_a_quarantined_row(doc, halves):
    """The limitation the check above would have hidden, asserted so it stays visible.

    The watermark is taken over the rows that landed, which is correct, and it is only
    as precise as the column. Every invoice in a day carries one timestamp here, so a
    sibling row landing at the same stamp carries the watermark past the quarantined row
    anyway. A released row is then outside the next poll's window and the replay is the
    only way back in. A strictly increasing key per row is what would fix it and no
    source in this project has one.
    """
    earlier, _ = halves
    payload = sorted((dict(r) for r in earlier), key=lambda r: r["invoiced_at"])
    newest = payload[-1]["invoiced_at"]
    siblings = [r for r in payload if r["invoiced_at"] == newest]
    assert len(siblings) > 1
    payload[-1] = _out_of_range(payload[-1])

    ctl = _ctl(doc)
    out = _copy(ctl, doc, payload, "shared-stamp.csv")
    assert out["audit_verdict"] == "partial"
    assert out["watermark_recorded"] == newest


def test_a_released_row_goes_back_through_the_route_rather_than_into_the_table(doc, halves):
    """A release is a decision to re-examine and not a decision to accept.

    The row released here is still out of range, so the replay quarantines it again
    under the current reason. A function that landed it on the reviewer's say so would
    have put a row in the target that no check ever accepted.
    """
    _, later = halves
    payload = [dict(r) for r in later]
    payload[0] = _out_of_range(payload[0])

    ctl = _ctl(doc)
    _copy(ctl, doc, payload, "bad.csv")
    held = control.quarantined(ctl, doc["source_id"])
    assert len(held) == 1

    control.release_quarantined(ctl, [held[0]["quarantine_id"]])
    replay = stage_load.reland_released(ctl, doc, "extended_cost")

    assert replay["released_rows_offered"] == 1
    assert replay["rows_landed"] == 0
    assert replay["verdict"] == "partial"
    # The decision is now stamped, so the next call has nothing to offer and the row
    # does not replay on every poll.
    assert stage_load.reland_released(ctl, doc, "extended_cost") is None


def test_a_released_row_that_is_now_fine_lands_on_the_replay(doc, halves):
    import json

    _, later = halves
    payload = [dict(r) for r in later]
    original = dict(payload[0])
    payload[0] = _out_of_range(payload[0])

    ctl = _ctl(doc)
    _copy(ctl, doc, payload, "bad.csv")
    held = control.quarantined(ctl, doc["source_id"])
    # The reviewer went to the source, found the real quantity, and released the row.
    # The corrected payload is written back the way a re-extract would deliver it.
    ctl.execute(
        "UPDATE quarantine SET payload = ? WHERE quarantine_id = ?",
        (json.dumps(original, sort_keys=True, default=str), held[0]["quarantine_id"]),
    )
    control.release_quarantined(ctl, [held[0]["quarantine_id"]])

    replay = stage_load.reland_released(ctl, doc, "extended_cost")
    assert replay["rows_landed"] == 1
    assert replay["verdict"] == "pass"


def test_a_release_of_ten_rows_lands_the_nine_that_are_fine(doc, halves):
    """The defect the derived share floor fixes, and the reason it was found.

    One bad row in ten is a tenth of the batch, so the identity break read as the source
    having changed and the whole replay was refused. Nine correct releases cost a
    reviewer nothing to make and bought them nothing.
    """
    _, later = halves
    payload = [dict(r) for r in later]
    for i in range(10):
        payload[i] = _out_of_range(payload[i])

    ctl = _ctl(doc)
    _copy(ctl, doc, payload, "ten-bad.csv")
    held = control.quarantined(ctl, doc["source_id"])
    assert len(held) == 10

    # Nine are corrected at source and one is released still wrong, which is the case
    # a reviewer actually produces.
    import json

    for entry, source_row in zip(held[1:], payload[1:10]):
        fixed = dict(source_row)
        fixed["quantity"] = 12.0
        fixed["extended_cost"] = round(12.0 * fixed["unit_price"], 2)
        ctl.execute(
            "UPDATE quarantine SET payload = ? WHERE quarantine_id = ?",
            (json.dumps(fixed, sort_keys=True, default=str), entry["quarantine_id"]),
        )
    control.release_quarantined(ctl, [e["quarantine_id"] for e in held])

    replay = stage_load.reland_released(ctl, doc, "extended_cost")
    assert replay["held"] is False
    assert replay["rows_landed"] == 9
    assert replay["rows_quarantined"] == 1


def test_nothing_released_is_not_an_audit_row_of_zeroes(doc, halves):
    _, later = halves
    ctl = _ctl(doc)
    _copy(ctl, doc, later, "clean.csv")
    before = len(control.load_audit_rows(ctl, doc["source_id"]))
    assert stage_load.reland_released(ctl, doc, "extended_cost") is None
    assert len(control.load_audit_rows(ctl, doc["source_id"])) == before


def test_a_cold_start_lands_the_whole_drifted_batch_and_says_so(doc, halves):
    """The hole, asserted rather than described in a limitations list.

    A distributional check needs loads it already accepted. The first load of a source
    is both the moment there is no history and the moment a wrong unit is most likely,
    and the advisory that names the missing baseline does not hold the load.
    """
    _, later = halves
    ctl = _ctl(doc)
    out = _copy(ctl, doc, _silent_kg(later), "first.csv")

    assert out["held"] is False
    assert out["audit_verdict"] == "pass"
    assert out["rows_landed"] == len(later)
    assert "unbaselined_group" in out["advisories"]


def test_a_reconciliation_break_holds_the_batch_rather_than_a_row(doc, halves):
    """A variance is a property of the batch, so it takes the same route as a unit change.

    The trailer is moved rather than the rows, so no row is individually wrong and the
    only thing that disagrees is the total.
    """
    _, later = halves
    ctl = _ctl(doc)
    stage = stage_load.Stage()
    total = checks.control_total(doc, later, "extended_cost")
    stage.put(_staged("skew.csv", later, {"rows": total["rows"], "total": total["total"] + 50.0}))
    result = stage_load.copy_into(stage, stage_load.LoadMetadata(), doc["target"]["table"])
    out = stage_load.load_stage_copy(ctl, doc, result, "extended_cost")

    assert out["held"] is True
    assert out["rows_landed"] == 0
    assert any(r.startswith("reconciliation_") for r in out["hold_reasons"])
    assert control.get_watermark(ctl, doc["source_id"]) is None


# Gaps a mutation pass over this module found on 2026-12-07. Each one below is something
# nothing graded rather than a mutant that could not be killed.


def test_the_drift_finding_counts_are_the_counts_they_claim(doc, halves):
    """The per kind tally, asserted by value.

    Three mutants in the counter survived: the initial value, the increment and its
    sign. All three lived because the tally was returned and read by nothing, which is
    the whole shape of a figure that travels without a check behind it.
    """
    earlier, later = halves
    ctl = _ctl(doc)
    _copy(ctl, doc, earlier, "one.csv")
    out = _copy(ctl, doc, _silent_kg(later), "two.csv")

    counts = out["drift_findings_by_kind"]
    # One finding per group that shifted, and six groups is every item in the corpus.
    assert counts == {"baseline_shift": 6}
    assert sum(counts.values()) == 6


def test_an_advisory_is_counted_once_per_group_with_no_history(doc, halves):
    _, later = halves
    ctl = _ctl(doc)
    out = _copy(ctl, doc, later, "first.csv")
    assert out["drift_findings_by_kind"]["unbaselined_group"] == 6
    assert out["held"] is False


def test_a_no_op_reports_zero_landed_and_zero_quarantined(doc, halves):
    """The no_op branch's own fields, which three mutants showed nothing read.

    A COPY that skipped every file in the stage did the right thing and has nothing to
    grade. The branch was asserted on its verdict and its watermark and not on the two
    row counts it also sets, so a constant in either was free.
    """
    _, later = halves
    ctl = _ctl(doc)
    stage = stage_load.Stage()
    total = checks.control_total(doc, later, "extended_cost")
    staged = _staged("once.csv", later, {"rows": total["rows"], "total": total["total"]})
    stage.put(staged)
    meta = stage_load.LoadMetadata()
    table = doc["target"]["table"]
    stage_load.copy_into(stage, meta, table)
    again = stage_load.copy_into(stage, meta, table)
    out = stage_load.load_stage_copy(ctl, doc, again, "extended_cost")

    assert out["audit_verdict"] == "no_op"
    assert out["rows_landed"] == 0
    assert out["rows_quarantined"] == 0
    assert out["held"] is False
    assert out["hold_reasons"] == []
    assert out["watermark_recorded"] is None
    assert out["routed"] is True
    assert out["findings_by_kind"] == {}


def test_the_routed_and_unrouted_paths_report_the_same_fields(doc, halves):
    """Two mutants in each return dict survived because the fields were never compared.

    The two paths are the comparison this module ends on, and a comparison needs both
    sides to report the same things. A field present on one and absent on the other is
    a table with a hole in it.
    """
    _, later = halves
    payload = [dict(r) for r in later]
    payload[0] = _out_of_range(payload[0])

    routed = _copy(_ctl(doc), doc, payload, "a.csv", route=True)
    plain = _copy(_ctl(doc), doc, payload, "b.csv", route=False)

    shared = ("load_id", "rows_quarantined", "rows_landed", "findings_by_kind",
              "audit_verdict", "held", "hold_reasons", "watermark_recorded",
              "watermark_after", "routed")
    for field in shared:
        assert field in routed, field
        assert field in plain, field

    # The one difference that matters, stated as a number rather than as a sentence.
    assert plain["rows_landed"] == len(payload)
    assert routed["rows_landed"] == len(payload) - 1
    assert plain["rows_quarantined"] == routed["rows_quarantined"] == 1

    # The flags each path sets about itself. Three mutants flipped these and survived,
    # because the fields were checked for presence and never for value, and a result
    # that lies about which path produced it makes the comparison above meaningless.
    assert routed["routed"] is True
    assert plain["routed"] is False
    assert plain["held"] is False
    assert plain["hold_reasons"] == []


def test_a_held_batch_lands_nothing_so_there_is_nothing_to_baseline(doc, halves):
    """What the baseline guarantee actually rests on.

    There was a `not routed.held` condition beside this and a mutation pass could not
    kill it, because a held batch has no landed rows and the write over an empty list
    does nothing. The emptiness is the mechanism and the condition was decoration next
    to it, so the condition is gone and this asserts the property instead.
    """
    earlier, later = halves
    ctl = _ctl(doc)
    _copy(ctl, doc, earlier, "one.csv")
    out = _copy(ctl, doc, _silent_kg(later), "two.csv")

    assert out["held"] is True
    assert out["rows_landed"] == 0
    assert out["baselines_written"] == {}


def test_the_unit_baseline_is_keyed_the_way_the_unit_check_reads_it(doc, halves):
    """A real defect this module shipped with for about an hour.

    unit_group is optional in a contract. The first version fell back to the level
    column's baseline_group, which is a different column's grouping, so the unit
    baseline would be written under keys the check that reads it never asks for and
    every group would report unbaselined on a contract declaring no unit_group.
    """
    from ingest import drift as drift_module

    earlier, _ = halves
    ctl = _ctl(doc)
    out = _copy(ctl, doc, earlier, "one.csv")
    assert out["baselines_written"]["quantity"] > 0

    col = next(c for c in drift_module.unit_bearing_columns(doc) if c["name"] == "quantity")
    written = control.read_baseline(ctl, doc["source_id"], "quantity")
    # The keys the check would ask for, built the way the check builds them.
    expected = set(drift_module.group_units(earlier, col["unit_column"], col["unit_group"]))
    assert set(written) == expected

    # A contract with no unit_group keys on the empty tuple, which is one group, and the
    # fallback must not reach for another column's grouping.
    bare = dict(doc)
    bare["columns"] = [
        dict(c, unit_group=None) if isinstance(c, dict) and c.get("unit_column") else c
        for c in doc["columns"]
    ]
    ctl2 = _ctl(doc)
    stage_load.land_batch(ctl2, bare, earlier, "extended_cost")
    assert set(control.read_baseline(ctl2, doc["source_id"], "quantity")) == {("",)}


def test_the_etag_digest_is_the_width_a_column_would_have_to_hold(rows, declared):
    """Sixteen characters, pinned because a mutant widening it survived.

    The digest is truncated and any prefix of a sha256 is a valid digest, so nothing
    about the behaviour changes when the width moves. What changes is the column a real
    load metadata table would need, and this is the only place that number is written
    down.
    """
    digest = stage_load.etag(rows, declared)
    assert len(digest) == 16
    assert all(c in "0123456789abcdef" for c in digest)
