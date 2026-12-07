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

CREATE TABLE IF NOT EXISTS quarantine (
    quarantine_id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id     TEXT NOT NULL REFERENCES sources(source_id),
    load_id       INTEGER NOT NULL REFERENCES load_audit(load_id),
    row_index     INTEGER NOT NULL,
    payload       TEXT NOT NULL,
    reason        TEXT NOT NULL,
    released      INTEGER NOT NULL DEFAULT 0,
    relanded_load_id INTEGER REFERENCES load_audit(load_id)
);

CREATE TABLE IF NOT EXISTS baselines (
    source_id   TEXT NOT NULL REFERENCES sources(source_id),
    column_name TEXT NOT NULL,
    group_key   TEXT NOT NULL,
    median      REAL NOT NULL,
    rows_seen   INTEGER NOT NULL,
    loads_seen  INTEGER NOT NULL,
    unit_seen   TEXT,
    PRIMARY KEY (source_id, column_name, group_key)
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
#
# This was a flat tuple over load_audit until 2026-12-07, when quarantine needed one
# too. The risk recorded against the hand written version was that a second column
# would need somebody to remember. A second table is the same risk one level up.
LATE_COLUMNS = {
    "load_audit": (
        ("control_basis", "TEXT"),
        ("files_loaded", "INTEGER"),
        ("files_skipped", "INTEGER"),
    ),
    # A released row that has landed again must stop being a candidate for relanding,
    # and released alone cannot say so. Without this a reviewer's decision replays the
    # same rows on every poll.
    "quarantine": (("relanded_load_id", "INTEGER"),),
}

# Verdicts that landed rows, so the watermark may move. A partial landed the rows that
# graded clean and set the rest aside. Holding the watermark there would re-read the
# whole window on the next poll and duplicate every row that did land, which turns one
# supplier typo into a growing duplicate.
ADVANCING_VERDICTS = ("pass", "partial")

CONNECT_KINDS = ("logic_app", "data_factory", "http_public")


def open_control(path=":memory:"):
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    _add_late_columns(conn)
    return conn


def _add_late_columns(conn):
    """Add any column that shipped after the table holding it did.

    CREATE TABLE IF NOT EXISTS does nothing to a table that already exists, so a
    control.db left on disk by an earlier run keeps the columns it was created with and
    every insert naming a newer one fails. The file is gitignored and a developer hits
    this rather than a reviewer, which is the kind of break that gets diagnosed as the
    code being wrong.

    This was one hand written function for one column and it was recorded as a risk on
    the grounds that a second column would need somebody to remember to write a second
    one. The second column arrived the next morning and the fourth arrived on a second
    table. LATE_COLUMNS is the only place either has to be named.

    Returns the names added, qualified by table, because two tables can want a column of
    the same name and a bare list of names could not tell a caller which one moved.
    """
    added = []
    for table, columns in LATE_COLUMNS.items():
        have = {row["name"] for row in conn.execute("PRAGMA table_info({})".format(table))}
        for name, kind in columns:
            if name in have:
                continue
            conn.execute("ALTER TABLE {} ADD COLUMN {} {}".format(table, name, kind))
            added.append("{}.{}".format(table, name))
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
    if counts["verdict"] in ADVANCING_VERDICTS and high_watermark is not None:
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

# The quarantine holds the row as JSON text rather than as columns. A quarantined row is
# one the contract refused, so it does not fit the shape the contract describes, and a
# typed table would refuse it a second time for the same reason. The payload is kept
# whole so a reviewer reads what arrived rather than what survived a cast.


def quarantine_rows(conn, source_id, load_id, entries):
    """Write the rows a route set aside, with the reason each one carries."""
    conn.executemany(
        "INSERT INTO quarantine (source_id, load_id, row_index, payload, reason)"
        " VALUES (?,?,?,?,?)",
        [
            (source_id, load_id, e["row_index"], e["payload"], e["reason"])
            for e in entries
        ],
    )
    conn.commit()
    return len(entries)


def quarantined(conn, source_id, include_released=False):
    sql = "SELECT * FROM quarantine WHERE source_id = ?"
    if not include_released:
        sql += " AND released = 0"
    return [dict(r) for r in conn.execute(sql + " ORDER BY quarantine_id", (source_id,))]


def release_quarantined(conn, quarantine_ids):
    """Mark rows as released, which is a reviewer saying the reason no longer holds.

    It does not re-grade and it does not land anything. Releasing is a decision and
    landing is a load, and a function that did both would mean a reviewer clearing a
    batch had also replayed it without being asked.
    """
    conn.executemany(
        "UPDATE quarantine SET released = 1 WHERE quarantine_id = ?",
        [(i,) for i in quarantine_ids],
    )
    conn.commit()
    return len(quarantine_ids)


def released_awaiting_reland(conn, source_id):
    """Rows a reviewer released that have not landed again yet.

    Both conditions are needed and only one of them existed before. released says a
    person looked at the row and decided the reason no longer holds. relanded_load_id
    says the pipeline acted on that decision. A query reading only the first replays
    every released row on every poll, which is a reviewer clearing one batch and getting
    a duplicate for each later load.
    """
    return [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM quarantine WHERE source_id = ? AND released = 1"
            " AND relanded_load_id IS NULL ORDER BY quarantine_id",
            (source_id,),
        )
    ]


def mark_relanded(conn, quarantine_ids, load_id):
    """Stamp the load that landed each released row."""
    conn.executemany(
        "UPDATE quarantine SET relanded_load_id = ? WHERE quarantine_id = ?",
        [(load_id, i) for i in quarantine_ids],
    )
    conn.commit()
    return len(quarantine_ids)


def write_baseline(conn, source_id, column_name, medians, units_seen=None):
    """Replace the trailing median per group for one column.

    Only a load that passed should reach this. A held load's medians are the drifted
    ones, and writing them would move the baseline onto the drift, after which the next
    load agrees with it and the check reports clean. That is the specific way a
    distributional check destroys itself and the guard lives in the caller, in
    stage_load.land_batch, because this function cannot see the verdict.
    """
    units_seen = units_seen or {}
    rows = []
    for key, stats in medians.items():
        seen = units_seen.get(key)
        # One unit per group or nothing. A group that sent two units inside one load is
        # already a finding, and recording either of them as the baseline would make the
        # next load agree with half a disagreement.
        unit = next(iter(seen)) if seen and len(seen) == 1 else None
        rows.append(
            (
                source_id,
                column_name,
                _group_key(key),
                float(stats["median"]),
                int(stats["rows"]),
                1,
                unit,
            )
        )
    conn.executemany(
        "INSERT INTO baselines (source_id, column_name, group_key, median, rows_seen,"
        " loads_seen, unit_seen) VALUES (?,?,?,?,?,?,?)"
        " ON CONFLICT(source_id, column_name, group_key) DO UPDATE SET"
        " median=excluded.median, rows_seen=excluded.rows_seen,"
        " loads_seen=baselines.loads_seen + 1, unit_seen=excluded.unit_seen",
        rows,
    )
    conn.commit()
    return len(rows)


def read_baseline(conn, source_id, column_name):
    """The trailing medians for one column, keyed the way drift.group_medians keys them."""
    out = {}
    for r in conn.execute(
        "SELECT group_key, median, rows_seen, loads_seen, unit_seen FROM baselines"
        " WHERE source_id = ? AND column_name = ?",
        (source_id, column_name),
    ):
        out[_ungroup_key(r["group_key"])] = {
            "median": r["median"],
            "rows": r["rows_seen"],
            "loads": r["loads_seen"],
            "unit": r["unit_seen"],
        }
    return out


def _group_key(key):
    """A tuple group key as one text column.

    The separator is a unit separator rather than a comma or a pipe, because an item
    code or a store name can hold either of those and a key that collides merges two
    groups into one median. Nothing in this corpus holds a control character.
    """
    return "\x1f".join("" if k is None else str(k) for k in key)


def _ungroup_key(text):
    return tuple(text.split("\x1f"))
