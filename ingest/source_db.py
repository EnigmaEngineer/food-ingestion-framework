"""A source the loader has to ask for its own numbers.

This stands in for the SQL Server instance the blueprint puts behind a self hosted
integration runtime. It is sqlite because the engine is not the point. What matters is
that the rows live somewhere the loader does not own, and that a count and a sum over
them are computed by the source over the source table rather than by the loader over
the batch it already holds.

An earlier load recorded a reconciliation variance of 0.0 and that figure was the same number
twice. The loader summed the rows it had, called the answer the source total, summed
the same rows again and called that the target total. Nothing could have disagreed.
A reconciliation needs two computations over two stores or it is a tautology with a
column name.

One detail here is not cosmetic. control_total takes an upper bound as well as a lower
one. A source that is still receiving rows will answer a different question a second
later, so a reconciliation query with no ceiling compares the batch against a table
that has moved. The ceiling is the high watermark the extract actually returned.
"""

import sqlite3

TABLES = {
    "supplier_invoices": (
        "invoice_no TEXT NOT NULL",
        "invoice_line INTEGER NOT NULL",
        "invoiced_at TEXT NOT NULL",
        "supplier_id TEXT NOT NULL",
        "item_code TEXT NOT NULL",
        "quantity REAL NOT NULL",
        "quantity_unit TEXT NOT NULL",
        "unit_price REAL NOT NULL",
        "extended_cost REAL NOT NULL",
        "PRIMARY KEY (invoice_no, invoice_line)",
    ),
    "pos_sales": (
        "store_id TEXT NOT NULL",
        "sold_at TEXT NOT NULL",
        "menu_item_id TEXT NOT NULL",
        "quantity_sold INTEGER NOT NULL",
        "net_sales REAL NOT NULL",
        "PRIMARY KEY (store_id, sold_at, menu_item_id)",
    ),
}


def open_source(path=":memory:"):
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    for table, columns in TABLES.items():
        conn.execute("CREATE TABLE IF NOT EXISTS {} ({})".format(table, ", ".join(columns)))
    conn.commit()
    return conn


def column_names(table):
    """The declared columns, without the primary key clause at the end."""
    return [c.split()[0] for c in TABLES[table] if not c.startswith("PRIMARY KEY")]


def seed_table(conn, table, rows):
    """Insert rows, failing loudly on a key collision rather than replacing.

    A source that silently accepts a second copy of a line is not the source this
    framework is written against. The resend happens in transit and ingest/transport.py
    is where that case lives.
    """
    cols = column_names(table)
    sql = "INSERT INTO {} ({}) VALUES ({})".format(
        table, ", ".join(cols), ", ".join("?" for _ in cols)
    )
    conn.executemany(sql, [tuple(r[c] for c in cols) for r in rows])
    conn.commit()
    return len(rows)


def extract_since(conn, table, watermark_column, watermark=None, limit=None):
    """Read every row strictly after the watermark, oldest first.

    Strictly after, so a load that already took a row does not take it twice. The cost
    is that two rows sharing the watermark value to the second are either both inside
    the window or both outside it, and a source whose watermark column is only accurate
    to the second can therefore lose a row to the boundary, which is measured rather
    than assumed. TODO: the arms cover a boundary at the newest stamp and not one in
    the middle of a window.
    """
    sql = "SELECT * FROM {}".format(table)
    params = []
    if watermark is not None:
        sql += " WHERE {} > ?".format(watermark_column)
        params.append(watermark)
    sql += " ORDER BY {} ASC".format(watermark_column)
    if limit is not None:
        sql += " LIMIT {:d}".format(int(limit))
    return [dict(r) for r in conn.execute(sql, params)]


def control_total(conn, table, column, watermark_column=None, low=None, high=None):
    """A count and a sum over the source table, computed by the source.

    low is exclusive and high is inclusive, which matches the window extract_since
    reads. Passing no high bound is allowed and it is the thing worth not doing on a
    live source, so the caller has to choose it rather than inherit it.
    """
    sql = "SELECT COUNT(*) AS n_rows, SUM({}) AS total FROM {}".format(column, table)
    clauses = []
    params = []
    if low is not None:
        clauses.append("{} > ?".format(watermark_column))
        params.append(low)
    if high is not None:
        clauses.append("{} <= ?".format(watermark_column))
        params.append(high)
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    row = conn.execute(sql, params).fetchone()
    return {"rows": row["n_rows"], "total": row["total"] if row["total"] is not None else 0.0}


def max_watermark(conn, table, watermark_column):
    row = conn.execute("SELECT MAX({}) AS hi FROM {}".format(watermark_column, table)).fetchone()
    return row["hi"]
