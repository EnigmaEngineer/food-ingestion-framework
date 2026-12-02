"""The ways a payload is wrong before anybody has parsed a row out of it.

ingest/transport.py already holds the row level faults. Those are applied to an
extracted batch and they model a copy activity that lost or repeated a record. These
are applied to the payload: the bytes on the SFTP server, the message in the mailbox,
the pages the API handed back. A fault here can change what parsing is even possible,
which is the whole reason it cannot live in the other module.

Three per transport and they are chosen to separate two questions that a single
duplication arm cannot. One is whether the reconciliation sees a defect at all. The
other is whether it sees it because of where the declaration is scoped. A file arriving
twice and a page boundary repeating itself are the same defect in different clothes and
the mechanism answers them differently, which is the day's finding.

None of these raises. A payload that is wrong is still a payload and the refusal, when
there is one, belongs to the reader.
"""


def cut_transfer(text, keep=0.6):
    """Stop the transfer partway, which takes the tail of the file and its trailer.

    keep is a fraction of the characters rather than of the lines, because a transfer
    does not stop on a line boundary and the half line it leaves behind is the thing a
    lenient parser drops without saying so.
    """
    cut = int(len(text) * keep)
    return text[:cut]


def lose_one_line(text, index=1):
    """Drop one data line and leave the header and the trailer where they are.

    This is the arm the trailer exists for. Nothing about the file looks wrong, every
    line that is there parses, and the only thing that knows a row is missing is the
    count the supplier wrote at the bottom.
    """
    lines = text.splitlines()
    body = lines[1:-1]
    del body[index]
    return "\n".join([lines[0]] + body + [lines[-1]])


def redeliver(text):
    """Hand the same file over twice, which is a transfer that was retried.

    Returned as a list because the unit of redelivery is the file and the loader has to
    see two arrivals rather than one longer one. Merging them is the caller's decision
    and it is the decision that loses the defect.
    """
    return [text, text]


def redeliver_message(message):
    """The same mail message delivered twice, which a shared mailbox is entitled to do."""
    return [dict(message), dict(message)]


def quote_attachment_in_reply(message):
    """A reply that quotes the original, so the attachment is on the message twice.

    The rows really are in the message and the header count still describes the original
    only. So this is the duplication the per message declaration can see, and it sits one
    level below the one it cannot.
    """
    out = dict(message)
    attachments = list(out.get("attachments") or [])
    if attachments:
        attachments.append(dict(attachments[0]))
    out["attachments"] = attachments
    return out


def strip_declaration(message):
    """The supplier stops writing the row count in the subject line.

    Not a transport failure. It is a supplier changing a habit nobody wrote down, and
    the result is a batch with no claim attached, which is the state the loader has to
    refuse rather than pass.
    """
    out = dict(message)
    out.pop("declared_rows", None)
    out.pop("declared_total", None)
    out.pop("declared_column", None)
    return out


def overlap_page_boundary(pages, at=0):
    """Repeat the last record of one page as the first record of the next.

    A cursor built from a non unique sort key does this, and it is the commonest paging
    bug there is. The envelope total was read off the first page and covers the whole
    result set, so the arrived count goes past a number that was already fixed.
    """
    out = [dict(p) for p in pages]
    if at + 1 >= len(out):
        return out
    tail = out[at]["rows"][-1]
    out[at + 1] = dict(out[at + 1])
    out[at + 1]["rows"] = [list(tail)] + [list(r) for r in out[at + 1]["rows"]]
    return out


def cap_page(pages, at=0, cap=2):
    """A page quietly returns fewer rows than it was asked for and says nothing.

    The envelope keeps its total, so this one is loud in the reconciliation and silent
    everywhere else. A client that trusts the page it got and not the total it was given
    loads a short batch and advances its watermark over the gap.
    """
    out = [dict(p) for p in pages]
    if at < len(out):
        out[at] = dict(out[at])
        out[at]["rows"] = [list(r) for r in out[at]["rows"][:cap]]
    return out


def expire_token(pages, after=1):
    """The token dies partway through paging and the client reads that as the end.

    Modelled by dropping the cursor rather than by raising, because the failure worth
    measuring is the one where nothing goes wrong loudly. The client believes it has
    read everything and the only disagreement left is with the envelope total.
    """
    out = [dict(p) for p in pages[:after]]
    if out:
        out[-1] = dict(out[-1])
        out[-1].pop("next", None)
    return out


def pages_as_fetch(pages):
    """Turn a list of pages into the fetch callable read_oauth_pages expects.

    The cursor is the position in the list and the pages carry their own next, so a
    fault that drops a cursor stops the walk exactly where a dead token would.
    """
    by_cursor = {None: 0}
    for index, page in enumerate(pages):
        nxt = page.get("next")
        if nxt:
            by_cursor[nxt] = index + 1

    def fetch(cursor):
        position = by_cursor.get(cursor)
        if position is None or position >= len(pages):
            return {"columns": pages[0]["columns"], "rows": []}
        return pages[position]

    return fetch
