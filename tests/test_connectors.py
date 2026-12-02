"""Checks over the three readers and the declaration each transport carries."""

import pytest

from ingest import arrivals, connectors, generate, payloads

INVOICE_COLUMNS = (
    "invoice_no", "invoice_line", "invoiced_at", "supplier_id", "item_code",
    "quantity", "quantity_unit", "unit_price", "extended_cost",
)
INVOICE_NUMERIC = frozenset({"quantity", "unit_price", "extended_cost"})
ORDER_COLUMNS = (
    "order_no", "order_line", "ordered_at", "supplier_id", "item_code",
    "order_qty", "order_value",
)
ORDER_NUMERIC = frozenset({"order_qty", "order_value"})


@pytest.fixture(scope="module")
def invoice_rows():
    return generate.supplier_invoices(days=3)


@pytest.fixture(scope="module")
def order_rows():
    return generate.vendor_orders()


@pytest.fixture(scope="module")
def drop(invoice_rows):
    return payloads.sftp_file(invoice_rows, INVOICE_COLUMNS, "extended_cost")


@pytest.fixture(scope="module")
def message(invoice_rows):
    return payloads.mailbox_message(invoice_rows, INVOICE_COLUMNS, "extended_cost", parts=3)


@pytest.fixture(scope="module")
def pages(order_rows):
    return payloads.oauth_pages(order_rows, ORDER_COLUMNS, "order_value", per_page=8)


def read_drop(text):
    return connectors.read_sftp_drop(text, numeric=INVOICE_NUMERIC)


def read_message(msg):
    return connectors.read_mailbox_attachment(msg, numeric=INVOICE_NUMERIC)


def read_pages(pgs):
    return connectors.read_oauth_pages(arrivals.pages_as_fetch(pgs), numeric=ORDER_NUMERIC)


def test_a_file_round_trips_through_text_and_keeps_its_numbers(drop, invoice_rows):
    """Through the serialiser and back, because that is the path the arms take."""
    arrival = read_drop(drop)
    assert len(arrival.rows) == len(invoice_rows)
    assert arrival.rows[0]["invoice_no"] == invoice_rows[0]["invoice_no"]
    assert isinstance(arrival.rows[0]["extended_cost"], float)
    assert isinstance(arrival.rows[0]["invoice_line"], str)


def test_the_trailer_is_the_supplier_count_and_not_the_row_count(drop):
    """The declaration has to be able to disagree with the file or it grades nothing."""
    arrival = read_drop(arrivals.lose_one_line(drop, 1))
    assert arrival.declared["rows"] == len(arrival.rows) + 1


def test_a_cut_transfer_is_refused_rather_than_loaded_short(drop):
    with pytest.raises(connectors.ArrivalError) as exc:
        read_drop(arrivals.cut_transfer(drop, 0.6))
    assert "cut short" in str(exc.value)


def test_a_file_with_no_lines_at_all_is_refused_with_its_own_reason():
    with pytest.raises(connectors.ArrivalError) as exc:
        read_drop("\n   \n")
    assert "empty" in str(exc.value)


def test_a_half_line_in_the_middle_is_dropped_and_the_trailer_notices(invoice_rows):
    """A short line is skipped on purpose and the count is what catches it.

    Built by hand rather than by cutting, because a cut takes the trailer and this is
    the case where the trailer survives and still disagrees.
    """
    text = payloads.sftp_file(invoice_rows, INVOICE_COLUMNS, "extended_cost")
    lines = text.splitlines()
    lines[2] = ",".join(lines[2].split(",")[:4])
    arrival = read_drop("\n".join(lines))
    assert len(arrival.rows) == len(invoice_rows) - 1
    assert arrival.declared["rows"] == len(invoice_rows)


def test_a_message_declaration_covers_every_attachment_on_it(message, invoice_rows):
    arrival = read_message(message)
    assert arrival.parts == 3
    assert len(arrival.rows) == len(invoice_rows)
    assert arrival.declared["rows"] == len(invoice_rows)
    assert arrival.scope == "message"


def test_an_attachment_quoted_back_moves_the_rows_and_not_the_declaration(message):
    before = read_message(message)
    after = read_message(arrivals.quote_attachment_in_reply(message))
    assert len(after.rows) > len(before.rows)
    assert after.declared["rows"] == before.declared["rows"]


def test_a_message_with_no_attachment_is_refused_and_names_the_message(message):
    empty = dict(message, attachments=[])
    with pytest.raises(connectors.ArrivalError) as exc:
        read_message(empty)
    assert message["id"] in str(exc.value)


def test_a_stripped_declaration_reads_as_none_rather_than_as_zero(message):
    """None and zero are different states and a reader that confuses them hides one."""
    arrival = read_message(arrivals.strip_declaration(message))
    assert arrival.declared is None
    assert len(arrival.rows) > 0


def test_the_envelope_total_comes_off_the_first_page_only(pages, order_rows):
    arrival = read_pages(pages)
    assert arrival.declared["rows"] == len(order_rows)
    assert arrival.parts == len(pages)
    assert arrival.scope == "result_set"
    assert sum("total" in p for p in pages) == 1


def test_a_cursor_offered_twice_is_refused_rather_than_walked_forever():
    """A self referencing cursor is a real API behaviour and the loop has to stop.

    The fetch is built here rather than from pages_as_fetch, because that helper keys a
    dictionary on the cursor and a page pointing back cannot be expressed in it.
    """
    columns = list(ORDER_COLUMNS)

    def fetch(cursor):
        return {"columns": columns, "rows": [], "total": 0, "next": "cursor-same"}

    with pytest.raises(connectors.ArrivalError) as exc:
        connectors.read_oauth_pages(fetch)
    assert "offered twice" in str(exc.value)
    assert "cursor-same" in str(exc.value)


def test_the_page_cap_stops_a_walk_that_keeps_being_offered_a_new_cursor():
    """Distinct cursors every time, so the seen set cannot be what stops it."""
    columns = list(ORDER_COLUMNS)
    calls = {"n": 0}

    def fetch(cursor):
        calls["n"] += 1
        return {"columns": columns, "rows": [], "next": "cursor-{}".format(calls["n"])}

    with pytest.raises(connectors.ArrivalError) as exc:
        connectors.read_oauth_pages(fetch, page_cap=5)
    assert "after 5 pages" in str(exc.value)
    assert calls["n"] == 5


def test_a_page_handed_back_as_a_string_is_parsed(order_rows, pages):
    """The HTTP client returns text and the reader takes either.

    Walked twice over the same pages, once as objects and once as the JSON a client
    hands back, and the two arrivals have to agree on every number.
    """
    as_text = payloads.as_json(pages)
    by_cursor = {None: 0}
    for index, page in enumerate(pages):
        if page.get("next"):
            by_cursor[page["next"]] = index + 1

    def fetch(cursor):
        return as_text[by_cursor[cursor]]

    objects = connectors.read_oauth_pages(
        arrivals.pages_as_fetch(pages), numeric=ORDER_NUMERIC
    )
    text = connectors.read_oauth_pages(fetch, numeric=ORDER_NUMERIC)
    assert text.declared == objects.declared
    assert len(text.rows) == len(objects.rows) == len(order_rows)
    assert text.rows[0] == objects.rows[0]


def test_merging_two_consistent_halves_gives_a_consistent_whole(drop):
    """The mechanism behind the day's finding, stated as a property on its own.

    Two arrivals that each reconcile merge into one that reconciles, whatever they hold.
    That is why a per file trailer cannot see a file arriving twice.
    """
    halves = [read_drop(t) for t in arrivals.redeliver(drop)]
    merged = connectors.merge(halves)
    assert len(merged.rows) == sum(len(h.rows) for h in halves)
    assert merged.declared["rows"] == sum(h.declared["rows"] for h in halves)
    assert merged.parts == 2
    assert merged.scope == "file"


def test_merging_a_declared_arrival_with_an_undeclared_one_keeps_a_declaration(drop, message):
    """And that is a hole, so it is pinned rather than left to be discovered.

    The merged declaration covers only the half that declared, so the whole is short by
    the undeclared half and the variance reads as a loss. It is the honest arithmetic
    and it is not the same thing as a reconciliation, which is why load_arrival records
    the basis rather than only the number.
    """
    declared = read_drop(drop)
    silent = read_message(arrivals.strip_declaration(message))
    merged = connectors.merge([declared, silent])
    assert merged.declared is not None
    assert merged.declared["rows"] == declared.declared["rows"]
    assert len(merged.rows) > merged.declared["rows"]
    assert merged.scope == "mixed"


def test_merging_nothing_but_undeclared_arrivals_declares_nothing(message):
    silent = read_message(arrivals.strip_declaration(message))
    merged = connectors.merge([silent, silent])
    assert merged.declared is None


def test_the_repr_names_the_counts_a_reader_would_want():
    """Cheap, and it is the thing printed in a traceback when an arm goes wrong."""
    arrival = connectors.Arrival([{"a": 1}], declared={"rows": 1}, scope="file")
    assert "rows=1" in repr(arrival)
    assert "file" in repr(arrival)


def test_the_reader_page_cap_is_the_bound_the_workflow_declares(root):
    """Two copies of the same number, one in Python and one in a Logic App definition.

    `read_oauth_pages` stops at page_cap and `walk_the_cursor` stops at its limit count.
    Both were twenty and nothing connected them, so a mutation pass moved the default to
    twenty one and no check could tell. They are one decision about how many pages a
    portal read is allowed to be, and the configuration is the authority because that is
    the bound the engine will actually enforce.
    """
    import inspect
    import json as _json

    definition = _json.loads(
        (root / "infra" / "workflows" / "oauth_vendor_orders.json").read_text(
            encoding="utf-8"
        )
    )["definition"]
    declared = definition["actions"]["walk_the_cursor"]["limit"]["count"]
    default = inspect.signature(connectors.read_oauth_pages).parameters["page_cap"].default
    assert default == declared


def test_the_default_page_cap_stops_a_walk_without_being_passed(root):
    """The default itself, exercised. Every other check hands it a smaller cap."""
    columns = list(ORDER_COLUMNS)
    calls = {"n": 0}

    def fetch(cursor):
        calls["n"] += 1
        return {"columns": columns, "rows": [], "next": "cursor-{}".format(calls["n"])}

    with pytest.raises(connectors.ArrivalError):
        connectors.read_oauth_pages(fetch)
    assert calls["n"] == connectors.read_oauth_pages.__defaults__[-1]


def test_a_merged_declaration_names_the_column_it_was_declared_over(drop):
    """The column survived a mutation pass unchecked, which is a column nobody read.

    Turning the `or` in merge into an `and` left every merged declaration with a column
    of None and nothing in the suite noticed. A variance is meaningless without knowing
    which column it is a variance of, so this is not cosmetic.
    """
    halves = [read_drop(t) for t in arrivals.redeliver(drop)]
    merged = connectors.merge(halves)
    assert merged.declared["column"] == "extended_cost"


def test_the_first_declared_column_wins_over_a_later_disagreement(drop, message):
    """Two batches declared over different columns is a caller error, not a merge job.

    It cannot be fixed here, so the behaviour is defined rather than accidental: the
    first column is kept and the disagreement shows up as a variance against it.
    """
    first = read_drop(drop)
    second = read_message(message)
    second.declared = dict(second.declared, column="quantity")
    merged = connectors.merge([first, second])
    assert merged.declared["column"] == "extended_cost"
    flipped = connectors.merge([second, first])
    assert flipped.declared["column"] == "quantity"
