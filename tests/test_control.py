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


def test_the_basis_column_defaults_from_whether_a_source_total_was_given():
    """A caller that says nothing still gets a basis, because a null would be read as zero.

    queried is the default when a source total is present, which keeps every watermark
    load's audit row describing itself correctly without load_once having to be edited.
    """
    conn = control.open_control(":memory:")
    control.register_source(conn, DOC, "contracts/x.yaml")
    counts = {"rows_total": 3, "rows_flagged": 0, "verdict": "pass"}
    control.record_load(conn, DOC["source_id"], counts, {"column": "q", "source": 1.0, "target": 1.0})
    control.record_load(conn, DOC["source_id"], counts, {"column": "q"})
    rows = control.load_audit_rows(conn, DOC["source_id"])
    assert rows[0]["control_basis"] == "queried"
    assert rows[1]["control_basis"] == "none"


def test_an_explicit_basis_is_written_as_given():
    conn = control.open_control(":memory:")
    control.register_source(conn, DOC, "contracts/x.yaml")
    counts = {"rows_total": 1, "rows_flagged": 0, "verdict": "pass"}
    control.record_load(
        conn, DOC["source_id"], counts,
        {"column": "q", "source": 2.0, "target": 2.0, "basis": "declared"},
    )
    assert control.load_audit_rows(conn, DOC["source_id"])[0]["control_basis"] == "declared"


def test_the_variance_comes_back_with_the_basis_that_produced_it():
    """Two zeroes from two kinds of evidence, and the caller can tell them apart."""
    conn = control.open_control(":memory:")
    control.register_source(conn, DOC, "contracts/x.yaml")
    counts = {"rows_total": 1, "rows_flagged": 0, "verdict": "pass"}
    control.record_load(
        conn, DOC["source_id"], counts,
        {"column": "q", "source": 5.0, "target": 5.0, "basis": "queried"},
    )
    control.record_load(
        conn, DOC["source_id"], counts,
        {"column": "q", "source": 5.0, "target": 5.0, "basis": "declared"},
    )
    out = control.reconciliation_variance(conn, DOC["source_id"])
    assert [r["variance"] for r in out] == [0.0, 0.0]
    assert [r["basis"] for r in out] == ["queried", "declared"]


def test_a_control_table_written_before_the_basis_column_is_migrated(tmp_path):
    """The column is added to a file that already exists, not only to a fresh one.

    CREATE TABLE IF NOT EXISTS does nothing to an existing table, so without the
    migration a control.db left on disk by an earlier run takes the old nine columns
    into every insert and fails. The old schema is written here by hand rather than
    checked out, because the point is the shape and not the history.
    """
    import sqlite3

    path = tmp_path / "old.db"
    old = sqlite3.connect(str(path))
    old.executescript(
        """
        CREATE TABLE sources (
            source_id TEXT PRIMARY KEY, connector TEXT NOT NULL, schedule TEXT NOT NULL,
            watermark_column TEXT NOT NULL, target_schema TEXT NOT NULL,
            target_table TEXT NOT NULL, contract_path TEXT NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 1);
        CREATE TABLE watermarks (
            source_id TEXT PRIMARY KEY, last_watermark TEXT, last_load_id INTEGER);
        CREATE TABLE load_audit (
            load_id INTEGER PRIMARY KEY AUTOINCREMENT, source_id TEXT NOT NULL,
            rows_read INTEGER NOT NULL, rows_loaded INTEGER NOT NULL,
            rows_quarantined INTEGER NOT NULL, control_column TEXT,
            control_source REAL, control_target REAL, verdict TEXT NOT NULL,
            high_watermark TEXT);
        """
    )
    old.commit()
    old.close()

    conn = control.open_control(str(path))
    have = {r["name"] for r in conn.execute("PRAGMA table_info(load_audit)")}
    # Every late column and not only the first one. This check named control_basis
    # alone until a second column arrived the next day, which is the whole reason the
    # migration stopped being a hand written function per column.
    for name, _ in control.LATE_COLUMNS["load_audit"]:
        assert name in have
    control.register_source(conn, DOC, "contracts/x.yaml")
    control.record_load(
        conn, DOC["source_id"],
        {"rows_total": 1, "rows_flagged": 0, "verdict": "pass"},
        {"column": "q", "source": 1.0, "target": 1.0, "basis": "declared"},
    )
    assert control.load_audit_rows(conn, DOC["source_id"])[0]["control_basis"] == "declared"
    conn.close()


def test_opening_a_control_table_twice_does_not_add_the_column_twice(tmp_path):
    """ALTER TABLE ADD COLUMN raises on a column that is already there."""
    path = str(tmp_path / "twice.db")
    control.open_control(path).close()
    conn = control.open_control(path)
    # Every table the migration covers, because the second one arrived on 12-07 and a
    # loop over one table would have kept reporting clean about the other.
    for table, columns in control.LATE_COLUMNS.items():
        names = [r["name"] for r in conn.execute("PRAGMA table_info({})".format(table))]
        for name, _ in columns:
            assert names.count(name) == 1
    conn.close()


def test_the_migration_reports_what_it_added_and_nothing_on_a_second_open(tmp_path):
    """The return value is the only way to tell a migration from a no change.

    Without it a run cannot say whether it migrated an old file or opened a current one,
    and the difference matters when a load fails on a column that should exist.
    """
    import sqlite3

    path = tmp_path / "partial.db"
    old = sqlite3.connect(str(path))
    old.executescript(control.SCHEMA)
    old.execute("ALTER TABLE load_audit DROP COLUMN files_skipped")
    old.commit()
    old.close()

    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    # Qualified by table. Two tables can want a column of the same name and a bare
    # list could not tell a caller which one moved.
    assert control._add_late_columns(conn) == ["load_audit.files_skipped"]
    assert control._add_late_columns(conn) == []
    conn.close()


def test_a_fresh_schema_needs_no_migration_at_all(tmp_path):
    """Every late column is in SCHEMA too, so a new file is already current.

    A column added to LATE_COLUMNS and forgotten in SCHEMA would still work, by being
    migrated in immediately after creation, and the two would then disagree about the
    column's type. This is the check that keeps them together.
    """
    import sqlite3

    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(control.SCHEMA)
    assert control._add_late_columns(conn) == []
    conn.close()


def test_the_file_counts_are_written_when_given_and_null_when_not(tmp_path):
    """A watermark load has no stage in front of it and must not record a zero.

    A zero reads as a COPY that listed no files, which is a real and different state.
    """
    conn = control.open_control(":memory:")
    control.register_source(conn, DOC, "contracts/x.yaml")
    control.record_load(
        conn, DOC["source_id"], {"rows_total": 1, "rows_flagged": 0, "verdict": "pass"}
    )
    control.record_load(
        conn, DOC["source_id"], {"rows_total": 2, "rows_flagged": 0, "verdict": "pass"},
        files={"loaded": 1, "skipped": 3},
    )
    rows = control.load_audit_rows(conn, DOC["source_id"])
    assert (rows[0]["files_loaded"], rows[0]["files_skipped"]) == (None, None)
    assert (rows[1]["files_loaded"], rows[1]["files_skipped"]) == (1, 3)
    conn.close()


def test_a_zero_file_count_is_stored_as_a_zero_and_not_dropped(tmp_path):
    """The separating case for the files or empty dict fallback.

    A COPY that listed a file and loaded none of it passes zero, and a falsy check on
    the dict rather than on its values would turn that into a null.
    """
    conn = control.open_control(":memory:")
    control.register_source(conn, DOC, "contracts/x.yaml")
    control.record_load(
        conn, DOC["source_id"], {"rows_total": 0, "rows_flagged": 0, "verdict": "break"},
        files={"loaded": 0, "skipped": 0},
    )
    row = control.load_audit_rows(conn, DOC["source_id"])[0]
    assert (row["files_loaded"], row["files_skipped"]) == (0, 0)
    conn.close()
