"""The control table, including the thing it must refuse to do.

The split between declarative and operational state is the design decision here, so the
check that matters is that re-reading the contracts never moves a watermark.
"""

from ingest import control

DOC = {
    "source_id": "pos_sales",
    "connector": "logic_app_sftp",
    "schedule": "0 * * * *",
    "watermark_column": "sold_at",
    "target": {"schema": "raw", "table": "pos_sales"},
}

PASSED = {"rows_total": 10, "rows_flagged": 0, "verdict": "pass"}
BROKE = {"rows_total": 10, "rows_flagged": 4, "verdict": "break"}


def fresh():
    conn = control.open_control(":memory:")
    control.register_source(conn, DOC, "contracts/pos_sales.yaml")
    return conn


def test_registering_a_source_twice_updates_the_row_rather_than_failing():
    conn = fresh()
    control.register_source(conn, dict(DOC, schedule="30 * * * *"), "contracts/pos_sales.yaml")
    rows = control.list_sources(conn)
    assert len(rows) == 1
    assert rows[0]["schedule"] == "30 * * * *"


def test_a_watermark_survives_reregistration():
    conn = fresh()
    control.record_load(conn, "pos_sales", PASSED, high_watermark="2026-11-01T00:00:00")
    control.register_source(conn, DOC, "contracts/pos_sales.yaml")
    assert control.get_watermark(conn, "pos_sales") == "2026-11-01T00:00:00"


def test_a_breaking_load_does_not_advance_the_watermark():
    conn = fresh()
    control.record_load(conn, "pos_sales", PASSED, high_watermark="2026-11-01T00:00:00")
    control.record_load(conn, "pos_sales", BROKE, high_watermark="2026-11-02T00:00:00")
    assert control.get_watermark(conn, "pos_sales") == "2026-11-01T00:00:00"


def test_a_breaking_load_is_still_audited():
    conn = fresh()
    control.record_load(conn, "pos_sales", BROKE, high_watermark="2026-11-02T00:00:00")
    rows = list(conn.execute("SELECT verdict, rows_quarantined FROM load_audit"))
    assert rows[0]["verdict"] == "break"
    assert rows[0]["rows_quarantined"] == 4


def test_a_passing_load_with_no_watermark_leaves_the_watermark_alone():
    conn = fresh()
    control.record_load(conn, "pos_sales", PASSED, high_watermark=None)
    assert control.get_watermark(conn, "pos_sales") is None


def test_variance_is_reported_per_load_and_never_summed():
    conn = fresh()
    control.record_load(conn, "pos_sales", PASSED, {"column": "q", "source": 100.0, "target": 110.0})
    control.record_load(conn, "pos_sales", PASSED, {"column": "q", "source": 100.0, "target": 90.0})
    variance = control.reconciliation_variance(conn, "pos_sales")
    assert [v["variance"] for v in variance] == [10.0, -10.0]


def test_a_load_with_no_control_total_reports_no_variance_rather_than_zero():
    conn = fresh()
    control.record_load(conn, "pos_sales", PASSED)
    assert control.reconciliation_variance(conn, "pos_sales")[0]["variance"] is None


def test_a_new_source_gets_a_watermark_row_with_nothing_in_it():
    conn = fresh()
    assert control.get_watermark(conn, "pos_sales") is None
    rows = list(conn.execute("SELECT COUNT(*) AS n FROM watermarks"))
    assert rows[0]["n"] == 1


def test_disabling_a_source_hides_it_from_the_enabled_list():
    conn = fresh()
    control.register_source(conn, dict(DOC, enabled=False), "contracts/pos_sales.yaml")
    assert control.list_sources(conn, enabled_only=True) == []
    assert len(control.list_sources(conn)) == 1


def test_a_contract_with_no_enabled_key_registers_as_enabled():
    """Five mutants lived in the enabled flag and the audit arithmetic. These are them."""
    conn = fresh()
    assert len(control.list_sources(conn, enabled_only=True)) == 1
    row = control.list_sources(conn)[0]
    assert row["enabled"] == 1


def test_an_enabled_source_is_stored_as_the_integer_the_query_filters_on():
    conn = fresh()
    control.register_source(conn, dict(DOC, enabled=True), "contracts/pos_sales.yaml")
    rows = list(conn.execute("SELECT enabled FROM sources"))
    assert rows[0]["enabled"] == 1
    assert len(control.list_sources(conn, enabled_only=True)) == 1


def test_rows_loaded_is_the_total_less_the_flagged_rows():
    conn = fresh()
    control.record_load(conn, "pos_sales", {"rows_total": 10, "rows_flagged": 4, "verdict": "break"})
    row = list(conn.execute("SELECT rows_read, rows_loaded, rows_quarantined FROM load_audit"))[0]
    assert row["rows_read"] == 10
    assert row["rows_loaded"] == 6
    assert row["rows_quarantined"] == 4


def test_a_load_carrying_only_one_control_side_reports_no_variance():
    conn = fresh()
    control.record_load(conn, "pos_sales", PASSED, {"column": "q", "source": 100.0})
    control.record_load(conn, "pos_sales", PASSED, {"column": "q", "target": 100.0})
    assert [v["variance"] for v in control.reconciliation_variance(conn, "pos_sales")] == [None, None]


def test_the_variance_is_rounded_to_six_places():
    conn = fresh()
    control.record_load(conn, "pos_sales", PASSED, {"column": "q", "source": 0.0, "target": 1.0 / 3.0})
    assert control.reconciliation_variance(conn, "pos_sales")[0]["variance"] == 0.333333
