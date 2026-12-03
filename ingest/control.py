"""The control table, in sqlite because the point is the shape rather than the engine.

Three tables and the split between them is the design decision worth defending.

sources is declarative. It is written from the YAML contracts and a review of the YAML
is a review of the pipeline, which is the whole claim this framework makes. Re-reading
the contracts has to be safe to run at any time, so registering a source that already
exists updates its row.

watermarks and load_audit are operational. They are what the last run left behind and
nothing in a contract may reset them. A re-registration that cleared a watermark would
turn a configuration review into a full reload of the source, which is the kind of
surprise that makes people stop trusting configuration.

In Snowflake this is a table in a control schema. The columns are the same and the DDL
is in infra/snowflake/control.sql, which is checked against this schema rather than
written twice and hoped about.
"""

import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS sources (
    source_id        TEXT PRIMARY KEY,
    connector        TEXT NOT NULL,
    schedule         TEXT NOT NULL,
    watermark_column TEXT NOT NULL,
    target_schema    TEXT NOT NULL,
    target_table     TEXT NOT NULL,
    contract_path    TEXT NOT NULL,
    enabled          INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS watermarks (
    source_id      TEXT PRIMARY KEY REFERENCES sources(source_id),
    last_watermark TEXT,
    last_load_id   INTEGER
);

CREATE TABLE IF NOT EXISTS load_audit (
    load_id           INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id         TEXT NOT NULL REFERENCES sources(source_id),
    rows_read         INTEGER NOT NULL,
    rows_loaded       INTEGER NOT NULL,
    rows_quarantined  INTEGER NOT NULL,
    control_column    TEXT,
    control_source    REAL,
    control_target    REAL,
    control_basis     TEXT,
    files_loaded      INTEGER,
    files_skipped     INTEGER,
    verdict           TEXT NOT NULL,
    high_watermark    TEXT
);
"""

# control_basis matters more than it looks. A watermark load puts a number in
# control_source that came back from a query against the source table. An SFTP or
# mailbox load puts a number in the same column that the supplier wrote at the bottom of
# its own file. Those are not the same evidence and an audit that cannot tell them apart
# invites somebody to read a reconciled load as proof the source agrees, when the only
# thing that agrees is the payload with itself.
CONTROL_BASES = ("queried", "declared", "none")

# Every column added to load_audit after the table first shipped, oldest first. The
# names are also the only thing _add_late_columns needs, so adding a column is one entry
# here rather than one entry plus a migration somebody writes by hand.
#
# files_loaded and files_skipped exist because a stage load that reports zero rows is
# either a correct no_op or a silent failure, and the row count cannot tell those apart.
# A COPY that skipped every file in the stage did the right thing. A COPY that skipped
# nothing and loaded nothing did not. Both wrote the same audit row before these two.
LATE_COLUMNS = (
    ("control_basis", "TEXT"),
    ("files_loaded", "INTEGER"),
    ("files_skipped", "INTEGER"),
)

CONNECT_KINDS = ("logic_app", "data_factory", "http_public")


def open_control(path=":memory:"):
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    _add_late_columns(conn)
    return conn


def _add_late_columns(conn):
    """Add any load_audit column that shipped after the table did.

    CREATE TABLE IF NOT EXISTS does nothing to a table that already exists, so a
    control.db left on disk by an earlier run keeps the columns it was created with and
    every insert naming a newer one fails. The file is gitignored and a developer hits
    this rather than a reviewer, which is the kind of break that gets diagnosed as the
    code being wrong.

    This was one hand written function for one column yesterday and it was recorded as a
    risk on the grounds that a second column would need somebody to remember to write a
    second one. The second column arrived the next morning. So the list below is the
    mechanism and LATE_COLUMNS is the only place a third one has to be named.
    """
    have = {row["name"] for row in conn.execute("PRAGMA table_info(load_audit)")}
    added = []
    for name, kind in LATE_COLUMNS:
        if name in have:
            continue
        conn.execute("ALTER TABLE load_audit ADD COLUMN {} {}".format(name, kind))
        added.append(name)
    if added:
        conn.commit()
    return added


def register_source(conn, doc, contract_path):
    """Write one contract into sources, leaving any watermark alone."""
    row = (
        doc["source_id"],
        doc["connector"],
        doc["schedule"],
        doc["watermark_column"],
        doc["target"]["schema"],
        doc["target"]["table"],
        str(contract_path),
        1 if doc.get("enabled", True) else 0,
    )
    conn.execute(
        "INSERT INTO sources (source_id, connector, schedule, watermark_column,"
        " target_schema, target_table, contract_path, enabled)"
        " VALUES (?,?,?,?,?,?,?,?)"
        " ON CONFLICT(source_id) DO UPDATE SET"
        " connector=excluded.connector, schedule=excluded.schedule,"
        " watermark_column=excluded.watermark_column,"
        " target_schema=excluded.target_schema, target_table=excluded.target_table,"
        " contract_path=excluded.contract_path, enabled=excluded.enabled",
        row,
    )
    conn.execute(
        "INSERT INTO watermarks (source_id, last_watermark, last_load_id)"
        " VALUES (?, NULL, NULL) ON CONFLICT(source_id) DO NOTHING",
        (doc["source_id"],),
    )
    conn.commit()
    return doc["source_id"]


def list_sources(conn, enabled_only=False):
    sql = "SELECT * FROM sources"
    if enabled_only:
        sql += " WHERE enabled = 1"
    return [dict(r) for r in conn.execute(sql + " ORDER BY source_id")]


def get_watermark(conn, source_id):
    row = conn.execute(
        "SELECT last_watermark FROM watermarks WHERE source_id = ?", (source_id,)
    ).fetchone()
    return None if row is None else row["last_watermark"]


def record_load(conn, source_id, counts, control=None, high_watermark=None, files=None):
    """Append a load to the audit and advance the watermark if the load passed.

    A broken load does not advance anything. That is deliberate and it means a source
    whose contract keeps breaking will re-read the same window until somebody looks,
    which is the behaviour you want from a framework that quarantines.
    """
    control = control or {}
    # files stays None for a load that had no stage in front of it, which is every
    # watermark load and every arrival. A zero would read as a COPY that listed nothing.
    files = files or {}
    cur = conn.execute(
        "INSERT INTO load_audit (source_id, rows_read, rows_loaded, rows_quarantined,"
        " control_column, control_source, control_target, control_basis, files_loaded,"
        " files_skipped, verdict, high_watermark) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            source_id,
            counts["rows_total"],
            counts["rows_total"] - counts["rows_flagged"],
            counts["rows_flagged"],
            control.get("column"),
            control.get("source"),
            control.get("target"),
            control.get("basis", "queried" if control.get("source") is not None else "none"),
            files.get("loaded"),
            files.get("skipped"),
            counts["verdict"],
            high_watermark,
        ),
    )
    load_id = cur.lastrowid
    if counts["verdict"] == "pass" and high_watermark is not None:
        conn.execute(
            "UPDATE watermarks SET last_watermark = ?, last_load_id = ?"
            " WHERE source_id = ?",
            (high_watermark, load_id, source_id),
        )
    else:
        conn.execute(
            "UPDATE watermarks SET last_load_id = ? WHERE source_id = ?",
            (load_id, source_id),
        )
    conn.commit()
    return load_id


def load_audit_rows(conn, source_id):
    """Every audited load for a source, oldest first."""
    rows = conn.execute(
        "SELECT * FROM load_audit WHERE source_id = ? ORDER BY load_id", (source_id,)
    )
    return [dict(r) for r in rows]


def reconciliation_variance(conn, source_id):
    """Signed difference between the source and target control totals per load.

    Returned per load rather than summed, because two loads out by equal and opposite
    amounts are two problems and a sum of zero would report none.

    The basis comes back with the variance. A variance of zero against a queried source
    and a variance of zero against the payload's own trailer are worth different amounts
    and a caller that cannot see which it got will treat them alike.
    """
    rows = conn.execute(
        "SELECT load_id, control_source, control_target, control_basis FROM load_audit"
        " WHERE source_id = ? ORDER BY load_id",
        (source_id,),
    )
    out = []
    for r in rows:
        basis = r["control_basis"]
        if r["control_source"] is None or r["control_target"] is None:
            out.append({"load_id": r["load_id"], "variance": None, "basis": basis})
        else:
            out.append(
                {
                    "load_id": r["load_id"],
                    "variance": round(r["control_target"] - r["control_source"], 6),
                    "basis": basis,
                }
            )
    return out
