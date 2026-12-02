"""Reading a batch out of the three things a Logic App can be pointed at.

loader.load_once reconciles a batch against the source it came from, by asking SQL
Server for its own count and sum over the window. That mechanism needs a source that is
still there and still answerable. Two of the three transports here are not.

An SFTP drop is a file. The supplier wrote it, the server holds it until somebody takes
it, and nothing on the other side can be asked what it should have contained. A mailbox
attachment is worse, because the message is the only record that the attachment existed
and a message is not a table. Only the OAuth API can be asked again.

So for the first two the control total has to come from inside the payload. That is what
every EDI format on earth does and the name for it is a trailer. The supplier counts its
own rows and sums its own quantity and writes both at the end of the file.

A declaration is not free and the cost is the thing this module exists to show. A
trailer is scoped to its file. It says what one file holds and it is correct about that
file no matter how many times the file arrives. The envelope on a paged API is scoped to
the whole result set, so it can see a page boundary repeat itself. Same mechanism, two
scopes, and the scope decides what the reconciliation can possibly catch.

The readers are deliberately dumb about rows. Parsing is a line split and a float cast
and nothing here validates a value, because checks.grade_batch already does that against
the contract and a second opinion in a reader would be a second place to keep in step.
"""

import json


class ArrivalError(ValueError):
    """The payload could not be read at all, as against read and found wanting."""


class Arrival:
    """A batch and whatever the transport claimed about it.

    declared is None when the transport makes no claim. That is a real state and not a
    missing value: a public endpoint answering a list has nothing to declare, and an
    SFTP file whose trailer was lost to a truncated transfer has lost its claim along
    with its rows. The loader treats the two differently and it has to, because one is a
    source that never counted and the other is a source that counted and the count did
    not arrive.
    """

    def __init__(self, rows, declared=None, scope=None, parts=1):
        self.rows = rows
        self.declared = declared
        self.scope = scope
        self.parts = parts

    def __repr__(self):
        return "Arrival(rows={}, declared={}, scope={})".format(
            len(self.rows), self.declared, self.scope
        )


TRAILER_PREFIX = "#TRAILER"


def _cast(header, fields, numeric):
    row = {}
    for name, raw in zip(header, fields):
        row[name] = float(raw) if name in numeric else raw
    return row


def read_sftp_drop(text, numeric=()):
    """Parse one file off an SFTP server, trailer included.

    The trailer is the last line and that placement is doing real work. A transfer that
    stops partway takes the tail of the file with it, so a file that lost rows has also
    lost its claim, and a reader that requires the trailer refuses the file rather than
    loading a short batch. Put the counts in a header instead and a truncated file
    arrives carrying a confident declaration about rows that are not in it.

    A row count short of the trailer is not refused here. That is a reconciliation
    result and it belongs in the audit beside every other variance, not in a parser.
    """
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        raise ArrivalError("the file is empty")
    if not lines[-1].startswith(TRAILER_PREFIX):
        raise ArrivalError(
            "the last line is not a trailer, so the transfer was cut short: {!r}".format(
                lines[-1][:40]
            )
        )
    trailer = dict(
        part.split("=", 1) for part in lines[-1].split()[1:] if "=" in part
    )
    header = lines[0].split(",")
    rows = []
    for line in lines[1:-1]:
        fields = line.split(",")
        if len(fields) != len(header):
            # A line that lost fields is a line the transfer cut, and the trailer above
            # is what will notice. Dropping it silently is the lenient behaviour this
            # module is measuring, so it is explicit rather than incidental.
            continue
        rows.append(_cast(header, fields, numeric))
    declared = {
        "rows": int(trailer["rows"]),
        "total": float(trailer["total"]),
        "column": trailer.get("column"),
    }
    return Arrival(rows, declared=declared, scope="file")


def read_mailbox_attachment(message, numeric=()):
    """Pull the rows out of every attachment on one mail message.

    A shared mailbox is at least once and the Logic App trigger fires per message, so
    the unit of work is a message and the declaration has to be scoped to one. The
    header count is the supplier's own claim about the message, which means it covers
    every attachment on it and cannot say a word about the message arriving twice.

    An attachment quoted back inside a reply is the case worth having. The rows are
    genuinely in the message, the header still says what the original said, and the
    arrived total goes up. That one the declaration catches.
    """
    attachments = message.get("attachments") or []
    if not attachments:
        raise ArrivalError("message {} carries no attachment".format(message.get("id")))
    rows = []
    for att in attachments:
        lines = [ln for ln in att["body"].splitlines() if ln.strip()]
        header = lines[0].split(",")
        for line in lines[1:]:
            fields = line.split(",")
            if len(fields) != len(header):
                continue
            rows.append(_cast(header, fields, numeric))
    declared = None
    if "declared_rows" in message:
        declared = {
            "rows": int(message["declared_rows"]),
            "total": float(message["declared_total"]),
            "column": message.get("declared_column"),
        }
    return Arrival(rows, declared=declared, scope="message", parts=len(attachments))


def read_oauth_pages(fetch, numeric=(), page_cap=20):
    """Follow a cursor until the API stops offering one.

    fetch takes a cursor and returns one page, which is how the token expiry arm gets
    in without a network. The envelope total comes off the first page and is scoped to
    the whole result set, so this is the one transport of the three whose declaration
    can see a duplicate that the client itself introduced.

    page_cap is a stop and not a tuning knob. A cursor that keeps pointing at itself is
    a real API behaviour and without a bound this loops until the call is killed.
    """
    rows = []
    declared = None
    cursor = None
    pages = 0
    seen_cursors = set()
    while True:
        page = fetch(cursor)
        pages += 1
        if isinstance(page, str):
            page = json.loads(page)
        if declared is None and "total" in page:
            declared = {
                "rows": int(page["total"]),
                "total": float(page.get("total_amount", 0.0)),
                "column": page.get("total_column"),
            }
        header = page["columns"]
        for record in page["rows"]:
            rows.append(_cast(header, record, numeric))
        cursor = page.get("next")
        if not cursor:
            break
        if cursor in seen_cursors:
            raise ArrivalError("the cursor {!r} was offered twice".format(cursor))
        seen_cursors.add(cursor)
        if pages >= page_cap:
            raise ArrivalError(
                "stopped after {} pages with a cursor still offered".format(pages)
            )
    return Arrival(rows, declared=declared, scope="result_set", parts=pages)


def merge(arrivals):
    """Several arrivals of the same shape as one batch, declarations added up.

    This is what a Logic App run does when it takes four files off a server in one
    trigger, and it is also where a per file trailer stops being able to help. Adding
    two correct declarations gives a correct declaration of a batch that may hold the
    same file twice, because each half was internally consistent and the sum of two
    consistent halves is consistent.
    """
    rows = []
    declared_rows = 0
    declared_total = 0.0
    column = None
    any_declaration = False
    for arrival in arrivals:
        rows.extend(arrival.rows)
        if arrival.declared is None:
            continue
        any_declaration = True
        declared_rows += arrival.declared["rows"]
        declared_total += arrival.declared["total"]
        # First declared column wins and a later one does not overwrite it. Two
        # arrivals declaring different columns is a caller merging batches that are not
        # the same shape, which this function cannot fix and should not hide. The
        # mismatch surfaces as a variance against whichever column came first.
        if column is None:
            column = arrival.declared.get("column")
    declared = None
    if any_declaration:
        declared = {
            "rows": declared_rows,
            # Six places, and the mutant that moves it to seven is not killable at the
            # sizes this function sees. A declaration is already rounded to two by the
            # supplier writing the file, so summing them reaches a seventh decimal only
            # somewhere past two thousand merged declarations, measured over three
            # hundred trials per size: zero of three hundred at one thousand, nineteen
            # at two thousand, a hundred and eighty one at five thousand. A Logic App
            # run merges the files one trigger picked up, so the real number is single
            # digits.
            "total": round(declared_total, 6),
            "column": column,
        }
    scopes = {a.scope for a in arrivals}
    return Arrival(
        rows,
        declared=declared,
        scope=scopes.pop() if len(scopes) == 1 else "mixed",
        parts=sum(a.parts for a in arrivals),
    )
