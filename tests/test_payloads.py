"""The payload builders, graded on what they produce.

These are fixtures and that is exactly why they need checking. Every arm in the
connector measurement consumes what this module writes, so a builder that is quietly
wrong produces a measurement that is quietly wrong and every arm still prints a verdict.
A mutation pass over it survived nine of seventeen sites, which is the same shape the
measurement script's printing function had.
"""

import pytest

from ingest import connectors, generate, payloads

COLUMNS = (
    "invoice_no", "invoice_line", "invoiced_at", "supplier_id", "item_code",
    "quantity", "quantity_unit", "unit_price", "extended_cost",
)
NUMERIC = frozenset({"quantity", "unit_price", "extended_cost"})
ORDER_COLUMNS = (
    "order_no", "order_line", "ordered_at", "supplier_id", "item_code",
    "order_qty", "order_value",
)


@pytest.fixture(scope="module")
def rows():
    return generate.supplier_invoices(days=3)


@pytest.fixture(scope="module")
def orders():
    return generate.vendor_orders()


def test_every_numeric_value_survives_the_round_trip(rows):
    """The defect this file had. Four decimal unit prices came back with two.

    The arms reconcile extended_cost, which is a two place figure, so no published
    number moved. The measurement was still being run on rows that were not the rows
    the generator produced, and that is the kind of gap that is invisible until the
    column somebody cares about is the one with the precision in it.
    """
    text = payloads.sftp_file(rows, COLUMNS, "extended_cost")
    back = connectors.read_sftp_drop(text, numeric=NUMERIC).rows
    assert len(back) == len(rows)
    for original, parsed in zip(rows, back):
        for column in NUMERIC:
            assert parsed[column] == original[column], column


def test_the_generator_draws_a_column_with_more_than_two_decimals(rows):
    """Otherwise the check above is vacuous and would pass under the old formatter."""
    assert any(round(r["unit_price"], 2) != r["unit_price"] for r in rows)


def test_the_trailer_total_is_two_places_and_the_rows_are_not(rows):
    """The asymmetry is the design, so it is pinned rather than left to look like a bug.

    The supplier computes its own total in money and writes two places. The rows carry
    whatever precision the source had. That gap is the reason the reconciliation has a
    tolerance, and a change making both sides agree exactly would remove the only thing
    the tolerance is for.
    """
    text = payloads.sftp_file(rows, COLUMNS, "extended_cost")
    trailer = text.splitlines()[-1]
    total = [p for p in trailer.split() if p.startswith("total=")][0].split("=", 1)[1]
    assert len(total.split(".")[1]) == 2


def test_the_trailer_names_the_column_it_totalled(rows):
    text = payloads.sftp_file(rows, COLUMNS, "quantity")
    trailer = text.splitlines()[-1]
    assert "column=quantity" in trailer
    assert trailer.startswith(connectors.TRAILER_PREFIX)


def test_the_header_is_the_columns_in_the_order_given(rows):
    text = payloads.sftp_file(rows, COLUMNS, "extended_cost")
    assert text.splitlines()[0] == ",".join(COLUMNS)


def test_a_file_has_one_line_per_row_plus_a_header_and_a_trailer(rows):
    text = payloads.sftp_file(rows, COLUMNS, "extended_cost")
    assert len(text.splitlines()) == len(rows) + 2


def test_the_attachments_partition_the_rows_without_losing_or_repeating_one(rows):
    """Three attachments, and the union has to be the batch exactly once."""
    message = payloads.mailbox_message(rows, COLUMNS, "extended_cost", parts=3)
    assert len(message["attachments"]) == 3
    seen = []
    for attachment in message["attachments"]:
        body = [l for l in attachment["body"].splitlines() if l.strip()]
        assert body[0] == ",".join(COLUMNS)
        seen.extend(body[1:])
    assert len(seen) == len(rows)
    assert len(set(seen)) == len(rows)


def test_the_attachments_are_named_from_one_and_not_from_zero(rows):
    """A mutation pass moved this index and nothing read an attachment name."""
    message = payloads.mailbox_message(rows, COLUMNS, "extended_cost", parts=3)
    names = [a["name"] for a in message["attachments"]]
    assert names == ["invoices-part1.csv", "invoices-part2.csv", "invoices-part3.csv"]


def test_the_message_declaration_covers_the_whole_batch_and_not_one_attachment(rows):
    message = payloads.mailbox_message(rows, COLUMNS, "extended_cost", parts=3)
    assert message["declared_rows"] == len(rows)
    assert message["declared_column"] == "extended_cost"
    assert str(len(rows)) in message["subject"]


def test_a_single_part_message_holds_every_row_in_one_attachment(rows):
    message = payloads.mailbox_message(rows, COLUMNS, "extended_cost")
    assert len(message["attachments"]) == 1
    body = [l for l in message["attachments"][0]["body"].splitlines() if l.strip()]
    assert len(body) == len(rows) + 1


def test_the_pages_partition_the_result_set_in_order(orders):
    pages = payloads.oauth_pages(orders, ORDER_COLUMNS, "order_value", per_page=8)
    flat = [row for page in pages for row in page["rows"]]
    assert len(flat) == len(orders)
    assert flat[0][0] == orders[0]["order_no"]
    assert flat[-1][0] == orders[-1]["order_no"]


def test_only_the_last_page_omits_a_cursor(orders):
    """The boundary a mutation pass moved twice, in the comparison and in the addition."""
    pages = payloads.oauth_pages(orders, ORDER_COLUMNS, "order_value", per_page=8)
    assert all("next" in p for p in pages[:-1])
    assert "next" not in pages[-1]


def test_a_result_set_that_divides_exactly_still_ends_without_a_cursor(orders):
    """Thirty rows in pages of ten. The off by one here is the one that loops forever."""
    pages = payloads.oauth_pages(orders[:30], ORDER_COLUMNS, "order_value", per_page=10)
    assert len(pages) == 3
    assert "next" not in pages[-1]
    assert all(len(p["rows"]) == 10 for p in pages)


def test_the_envelope_sits_on_the_first_page_only(orders):
    pages = payloads.oauth_pages(orders, ORDER_COLUMNS, "order_value", per_page=8)
    assert pages[0]["total"] == len(orders)
    assert pages[0]["total_column"] == "order_value"
    assert [i for i, p in enumerate(pages) if "total" in p] == [0]


def test_the_default_page_size_is_the_one_the_builder_documents(orders):
    """The default was never passed by anything, so it was never graded either."""
    pages = payloads.oauth_pages(orders, ORDER_COLUMNS, "order_value")
    assert len(pages[0]["rows"]) == 8
    assert len(pages) == 4


def test_a_single_page_result_set_carries_the_envelope_and_no_cursor(orders):
    pages = payloads.oauth_pages(orders[:3], ORDER_COLUMNS, "order_value", per_page=50)
    assert len(pages) == 1
    assert pages[0]["total"] == 3
    assert "next" not in pages[0]


def test_the_json_form_parses_back_to_the_same_pages(orders):
    import json

    pages = payloads.oauth_pages(orders, ORDER_COLUMNS, "order_value", per_page=8)
    assert [json.loads(t) for t in payloads.as_json(pages)] == pages


def test_the_declared_total_is_a_two_place_figure_everywhere_and_not_only_in_the_trailer(rows):
    """The round in _declaration, which only the trailer's own formatting was hiding.

    The SFTP trailer goes through a two place format string, so rounding the value to
    three before writing it made no difference there. The mailbox header and the API
    envelope take the number straight, and a third decimal in either is under the
    reconciliation tolerance, so every arm still reconciled and the mutant lived.
    """
    message = payloads.mailbox_message(rows, COLUMNS, "extended_cost", parts=2)
    assert round(message["declared_total"], 2) == message["declared_total"]
    pages = payloads.oauth_pages(rows, COLUMNS, "extended_cost", per_page=8)
    assert round(pages[0]["total_amount"], 2) == pages[0]["total_amount"]


def test_an_empty_result_set_is_one_empty_page_carrying_a_zero_envelope():
    """A portal with nothing to report, which nothing else reaches.

    The `or [0]` fallback in oauth_pages exists for this and no arm passes an empty
    batch, so a mutation pass moved it and survived. The behaviour matters because
    declared_rows of zero and no declaration at all are different states downstream.
    """
    pages = payloads.oauth_pages([], ORDER_COLUMNS, "order_value", per_page=8)
    assert len(pages) == 1
    assert pages[0]["rows"] == []
    assert pages[0]["total"] == 0
    assert "next" not in pages[0]
    arrival = connectors.read_oauth_pages(
        lambda cursor: pages[0], numeric=frozenset({"order_value"})
    )
    assert arrival.rows == []
    assert arrival.declared["rows"] == 0


def test_the_declaration_is_two_places_whatever_the_column_precision_is(rows):
    """Pointed at a four decimal column, because every other column is already two.

    The round in `_declaration` is invisible on extended_cost, which the generator
    draws to two places, so a mutation pass moved it to three and no arm could tell.
    unit_price is drawn to four and separates the two spellings. Nobody would reconcile
    over a unit price, and that is not the point: the function promises two places for
    whatever it is handed, and a control column with real precision in it would
    otherwise inherit a silent third decimal.
    """
    count, total = payloads._declaration(rows, "unit_price")
    assert count == len(rows)
    assert round(total, 2) == total
    raw = sum(r["unit_price"] for r in rows)
    assert round(raw, 4) != round(raw, 2)
