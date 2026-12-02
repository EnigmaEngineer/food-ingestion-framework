"""Checks over the payload faults, graded on what they change rather than on what loads.

Every fault here has to change the payload and change it in the one way it is named for.
A fault that quietly does nothing turns a measurement arm into a second clean run, and
the arm still prints a verdict, so nothing downstream would say a word.
"""

from ingest import arrivals, generate, payloads

COLUMNS = (
    "invoice_no", "invoice_line", "invoiced_at", "supplier_id", "item_code",
    "quantity", "quantity_unit", "unit_price", "extended_cost",
)
ORDER_COLUMNS = (
    "order_no", "order_line", "ordered_at", "supplier_id", "item_code",
    "order_qty", "order_value",
)

ROWS = generate.supplier_invoices(days=3)
ORDERS = generate.vendor_orders()
DROP = payloads.sftp_file(ROWS, COLUMNS, "extended_cost")
MESSAGE = payloads.mailbox_message(ROWS, COLUMNS, "extended_cost", parts=3)
PAGES = payloads.oauth_pages(ORDERS, ORDER_COLUMNS, "order_value", per_page=8)


def test_a_cut_takes_the_trailer_and_leaves_a_half_line():
    cut = arrivals.cut_transfer(DROP, 0.6)
    assert len(cut) < len(DROP)
    assert "#TRAILER" not in cut
    assert not cut.endswith("\n")


def test_a_cut_is_measured_in_characters_and_not_in_lines():
    """A transfer does not stop on a line boundary, which is the point of the fault."""
    cut = arrivals.cut_transfer(DROP, 0.5)
    assert len(cut) == int(len(DROP) * 0.5)


def test_losing_a_line_keeps_the_header_and_the_trailer():
    lost = arrivals.lose_one_line(DROP, 1)
    assert lost.splitlines()[0] == DROP.splitlines()[0]
    assert lost.splitlines()[-1] == DROP.splitlines()[-1]
    assert len(lost.splitlines()) == len(DROP.splitlines()) - 1


def test_losing_a_line_takes_the_one_it_was_asked_for():
    body = DROP.splitlines()[1:-1]
    lost = arrivals.lose_one_line(DROP, 2)
    assert body[2] not in lost.splitlines()
    assert body[1] in lost.splitlines()


def test_redelivery_returns_two_payloads_rather_than_one_longer_one():
    """The unit of redelivery is the file, so the loader has to see two arrivals."""
    out = arrivals.redeliver(DROP)
    assert out == [DROP, DROP]
    assert len(out) == 2


def test_redelivering_a_message_copies_it_rather_than_aliasing_it():
    first, second = arrivals.redeliver_message(MESSAGE)
    first["subject"] = "edited"
    assert second["subject"] == MESSAGE["subject"]


def test_quoting_an_attachment_adds_one_and_leaves_the_declaration_alone():
    out = arrivals.quote_attachment_in_reply(MESSAGE)
    assert len(out["attachments"]) == len(MESSAGE["attachments"]) + 1
    assert out["declared_rows"] == MESSAGE["declared_rows"]
    assert out["attachments"][-1]["body"] == MESSAGE["attachments"][0]["body"]


def test_quoting_does_not_mutate_the_message_it_was_handed():
    before = len(MESSAGE["attachments"])
    arrivals.quote_attachment_in_reply(MESSAGE)
    assert len(MESSAGE["attachments"]) == before


def test_quoting_a_message_with_no_attachment_changes_nothing():
    """The guard exists and it is reachable, so it gets a check rather than a comment."""
    empty = dict(MESSAGE, attachments=[])
    out = arrivals.quote_attachment_in_reply(empty)
    assert out["attachments"] == []


def test_stripping_the_declaration_removes_all_three_fields():
    out = arrivals.strip_declaration(MESSAGE)
    for field in ("declared_rows", "declared_total", "declared_column"):
        assert field not in out
    assert out["attachments"] == MESSAGE["attachments"]


def test_an_overlap_repeats_the_edge_record_and_only_that_one():
    out = arrivals.overlap_page_boundary(PAGES, 0)
    assert out[1]["rows"][0] == PAGES[0]["rows"][-1]
    assert len(out[1]["rows"]) == len(PAGES[1]["rows"]) + 1
    assert len(out[0]["rows"]) == len(PAGES[0]["rows"])


def test_an_overlap_on_the_last_page_changes_nothing():
    out = arrivals.overlap_page_boundary(PAGES, len(PAGES) - 1)
    assert [p["rows"] for p in out] == [p["rows"] for p in PAGES]


def test_an_overlap_on_the_second_to_last_page_still_lands():
    """The separating input for the guard, which the last page check cannot reach.

    `at + 1 >= len(out)` and `at + 2 >= len(out)` agree on the last page and disagree
    here, so a mutation pass moved the one to a two and nothing could tell. The
    penultimate page is a real boundary: it is the last one that has a next page to
    push a duplicate into.
    """
    at = len(PAGES) - 2
    out = arrivals.overlap_page_boundary(PAGES, at)
    assert out[at + 1]["rows"][0] == PAGES[at]["rows"][-1]
    assert len(out[at + 1]["rows"]) == len(PAGES[at + 1]["rows"]) + 1


def test_capping_a_page_keeps_the_envelope_total_where_it_was():
    """The whole value of the arm is that one side moves and the other does not."""
    out = arrivals.cap_page(PAGES, 1, 2)
    assert len(out[1]["rows"]) == 2
    assert out[0]["total"] == PAGES[0]["total"]
    assert len(out) == len(PAGES)


def test_capping_a_page_past_the_end_changes_nothing():
    out = arrivals.cap_page(PAGES, 99, 2)
    assert [p["rows"] for p in out] == [p["rows"] for p in PAGES]


def test_capping_the_page_one_past_the_last_index_changes_nothing():
    """`at < len(out)` against `at <= len(out)`, which only this index separates.

    A page number of ninety nine is refused by both spellings, so the check that was
    there graded nothing. One past the end is the index where the loose version reaches
    for a page that is not in the list.
    """
    out = arrivals.cap_page(PAGES, len(PAGES), 2)
    assert [p["rows"] for p in out] == [p["rows"] for p in PAGES]


def test_an_expired_token_drops_the_cursor_rather_than_raising():
    """Modelled as a silent end, because the loud failure is not the one worth measuring."""
    out = arrivals.expire_token(PAGES, after=2)
    assert len(out) == 2
    assert "next" not in out[-1]
    assert "next" in PAGES[1]


def test_expiring_after_nothing_returns_nothing():
    assert arrivals.expire_token(PAGES, after=0) == []


def test_the_fetch_helper_answers_an_empty_page_past_the_end():
    """A walk that runs off the list gets a well formed empty page and not a KeyError."""
    fetch = arrivals.pages_as_fetch(PAGES)
    page = fetch("cursor-does-not-exist")
    assert page["rows"] == []
    assert page["columns"] == PAGES[0]["columns"]


def test_no_fault_mutates_the_payload_it_was_given():
    """One check over all of them, because a shared fixture makes this a real risk."""
    before = [[list(r) for r in p["rows"]] for p in PAGES]
    arrivals.overlap_page_boundary(PAGES, 0)
    arrivals.cap_page(PAGES, 1, 2)
    arrivals.expire_token(PAGES, after=1)
    after = [[list(r) for r in p["rows"]] for p in PAGES]
    assert before == after


def test_every_fault_does_something_when_called_with_no_argument_but_the_payload():
    """The defaults, which nothing exercised.

    A mutation pass moved three of them by one and survived every time, because the
    measurement arms always pass the index explicitly. A default nobody calls is a
    default nobody has read either, so each one is asserted here against the behaviour
    its docstring claims rather than against the literal in the signature.
    """
    assert "#TRAILER" not in arrivals.cut_transfer(DROP)

    lost = arrivals.lose_one_line(DROP)
    body = DROP.splitlines()[1:-1]
    assert len(lost.splitlines()) == len(DROP.splitlines()) - 1
    assert body[1] not in lost.splitlines()
    assert body[0] in lost.splitlines()

    overlapped = arrivals.overlap_page_boundary(PAGES)
    assert overlapped[1]["rows"][0] == PAGES[0]["rows"][-1]

    capped = arrivals.cap_page(PAGES)
    assert len(capped[0]["rows"]) == 2
    assert len(capped[1]["rows"]) == len(PAGES[1]["rows"])

    expired = arrivals.expire_token(PAGES)
    assert len(expired) == 1
    assert "next" not in expired[0]


def test_the_fetch_helper_answers_empty_for_a_cursor_one_past_the_last_page():
    """A last page that still offers a next, which is a portal that never says stop.

    `pages_as_fetch` keys the cursor on the page after the one offering it, so a final
    page carrying a next maps to exactly len(pages). That is the index where
    `position >= len(pages)` and `position > len(pages)` disagree, and the fixture used
    everywhere else has no next on its last page, so nothing reached it.
    """
    pages = [dict(p) for p in PAGES]
    pages[-1] = dict(pages[-1], next="cursor-past-the-end")
    fetch = arrivals.pages_as_fetch(pages)
    page = fetch("cursor-past-the-end")
    assert page["rows"] == []
    assert page["columns"] == pages[0]["columns"]
