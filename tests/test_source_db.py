"""The source has to answer its own questions, which is the point of it existing.

Every check here goes through SQL against the source table rather than through the row
list the generator produced. A check that compared the generator against itself would
reproduce the defect this module was written to remove.
"""

import sqlite3

import pytest

from ingest import generate, source_db


@pytest.fixture
def invoices():
    return generate.supplier_invoices()


@pytest.fixture
def seeded(invoices):
    conn = source_db.open_source(":memory:")
    source_db.seed_table(conn, "supplier_invoices", invoices)
    return conn


def test_the_declared_columns_leave_out_the_key_clause():
    cols = source_db.column_names("supplier_invoices")
    assert "invoice_no" in cols
    assert not any(c.startswith("PRIMARY") for c in cols)
    assert len(cols) == 9


def test_every_generated_row_lands(seeded, invoices):
    total = seeded.execute("SELECT COUNT(*) FROM supplier_invoices").fetchone()[0]
    assert total == len(invoices)


def test_the_source_refuses_a_repeated_key(seeded, invoices):
    with pytest.raises(sqlite3.IntegrityError):
        source_db.seed_table(seeded, "supplier_invoices", invoices[:1])


def test_an_empty_watermark_reads_everything(seeded, invoices):
    rows = source_db.extract_since(seeded, "supplier_invoices", "invoiced_at", None)
    assert len(rows) == len(invoices)


def test_the_window_is_strictly_after_the_watermark(seeded, invoices):
    stamps = sorted({r["invoiced_at"] for r in invoices})
    rows = source_db.extract_since(seeded, "supplier_invoices", "invoiced_at", stamps[0])
    assert all(r["invoiced_at"] > stamps[0] for r in rows)
    at_the_boundary = sum(1 for r in invoices if r["invoiced_at"] == stamps[0])
    assert len(rows) == len(invoices) - at_the_boundary
    assert at_the_boundary > 1, "this source shares a stamp across rows and that matters"


def test_the_window_comes_back_oldest_first(seeded):
    rows = source_db.extract_since(seeded, "supplier_invoices", "invoiced_at", None)
    assert [r["invoiced_at"] for r in rows] == sorted(r["invoiced_at"] for r in rows)


def test_a_limit_takes_the_oldest_rows(seeded):
    rows = source_db.extract_since(seeded, "supplier_invoices", "invoiced_at", None, limit=10)
    assert len(rows) == 10
    everything = source_db.extract_since(seeded, "supplier_invoices", "invoiced_at", None)
    assert rows[0]["invoiced_at"] == everything[0]["invoiced_at"]


def test_the_control_total_is_the_sum_the_source_computes(seeded, invoices):
    got = source_db.control_total(seeded, "supplier_invoices", "quantity")
    assert got["rows"] == len(invoices)
    assert got["total"] == pytest.approx(sum(r["quantity"] for r in invoices))


def test_the_upper_bound_excludes_what_arrives_later(seeded, invoices):
    stamps = sorted({r["invoiced_at"] for r in invoices})
    bounded = source_db.control_total(
        seeded, "supplier_invoices", "quantity", "invoiced_at", None, stamps[-2]
    )
    unbounded = source_db.control_total(seeded, "supplier_invoices", "quantity")
    assert bounded["rows"] < unbounded["rows"]
    assert bounded["total"] < unbounded["total"]


def test_a_row_inserted_after_the_bound_does_not_move_a_bounded_total(seeded, invoices):
    high = source_db.max_watermark(seeded, "supplier_invoices", "invoiced_at")
    before = source_db.control_total(
        seeded, "supplier_invoices", "quantity", "invoiced_at", None, high
    )
    late = dict(invoices[0])
    late["invoice_no"] = "INV-LATE-9999"
    late["invoiced_at"] = "2026-12-01T06:30:00"
    source_db.seed_table(seeded, "supplier_invoices", [late])
    after = source_db.control_total(
        seeded, "supplier_invoices", "quantity", "invoiced_at", None, high
    )
    assert after == before
    unbounded = source_db.control_total(seeded, "supplier_invoices", "quantity")
    assert unbounded["rows"] == before["rows"] + 1


def test_an_empty_window_totals_zero_rather_than_none(seeded):
    got = source_db.control_total(
        seeded, "supplier_invoices", "quantity", "invoiced_at", "2027-01-01T00:00:00", None
    )
    assert got == {"rows": 0, "total": 0.0}


def test_the_highest_watermark_is_the_newest_stamp(seeded, invoices):
    assert source_db.max_watermark(seeded, "supplier_invoices", "invoiced_at") == max(
        r["invoiced_at"] for r in invoices
    )


def test_pos_sales_has_its_own_table(invoices):
    conn = source_db.open_source(":memory:")
    rows = generate.pos_sales()
    source_db.seed_table(conn, "pos_sales", rows)
    got = source_db.control_total(conn, "pos_sales", "quantity_sold")
    assert got["rows"] == len(rows)
    assert got["total"] == sum(r["quantity_sold"] for r in rows)
