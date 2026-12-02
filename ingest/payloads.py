"""Rows written out in the shape each transport actually delivers them in.

The generators produce dictionaries. A Logic App never sees a dictionary. It sees a
comma separated file on an SFTP server, a mail message with an attachment on it, or a
JSON page with a cursor in it, and the measurement is worth nothing if it skips that
step and hands parsed rows to a reader that is supposed to be doing the parsing.

So these build the payload and the readers in connectors.py read it back. A round trip
through text is also the only way the cut transfer arm means anything, because cutting
a list of dictionaries in half is not what a failed transfer does.

The declarations are computed from the rows here rather than passed in. A supplier
writing a trailer computes it from what it is about to send, and a trailer the caller
supplies is a trailer that cannot disagree with the file, which would remove the one
thing the arms are measuring.
"""

import json


def _lines(rows, columns):
    out = [",".join(columns)]
    for row in rows:
        out.append(",".join(_format(row[c]) for c in columns))
    return out


def _format(value):
    """Write a float so that reading it back gives the same float.

    This was "{:.2f}" on the grounds that money and weight are two place figures in a
    supplier's file. It is money in two of the columns and it is not in all of them.
    The generator draws unit_price to four places and every one of them came back
    rounded, so the arms were measured on rows that were not the rows the generator
    made, and nothing compared the two.

    repr is what round trips. A supplier would write fewer digits than this and a
    supplier would also not be standing in for a generator, which is the job this file
    is doing. The trailer total stays at two places on purpose, because that is the
    figure the supplier itself computes and it is the reason the reconciliation has a
    tolerance at all.
    """
    if isinstance(value, float):
        return repr(value)
    return str(value)


def _declaration(rows, control_column):
    """The count and the total a supplier would write, in money, at two places.

    Two places whatever the column's own precision is. That is a property of the
    declaration rather than of the data: a supplier writes a figure its own accounting
    rounded, and the gap between that and the sum the loader computes is the reason the
    reconciliation carries a tolerance.
    """
    return len(rows), round(sum(float(r[control_column]) for r in rows), 2)


def sftp_file(rows, columns, control_column):
    """One file as it sits on the server, trailer last.

    The trailer total is rounded to two places because that is what the file carries.
    A reconciliation against it therefore compares a two place figure against a sum the
    loader computes to six, which is the real tolerance question on this transport and
    not an artefact of the fixture.
    """
    count, total = _declaration(rows, control_column)
    body = _lines(rows, columns)
    body.append(
        "{} rows={} total={:.2f} column={}".format("#TRAILER", count, total, control_column)
    )
    return "\n".join(body) + "\n"


def mailbox_message(rows, columns, control_column, message_id="AAMkAD-0001", parts=1):
    """A message with the rows split across its attachments.

    parts above one is the case that makes the per message scope visible. Three
    attachments on one message is one declaration covering three files, so a supplier
    that repeats a file inside a single message is caught, and the same supplier
    sending the message twice is not.
    """
    count, total = _declaration(rows, control_column)
    chunks = [rows[i::parts] for i in range(parts)]
    attachments = []
    for index, chunk in enumerate(chunks):
        attachments.append(
            {
                "name": "invoices-part{}.csv".format(index + 1),
                "body": "\n".join(_lines(chunk, columns)) + "\n",
            }
        )
    return {
        "id": message_id,
        "subject": "Invoices {} rows".format(count),
        "attachments": attachments,
        "declared_rows": count,
        "declared_total": total,
        "declared_column": control_column,
    }


def oauth_pages(rows, columns, control_column, per_page=8):
    """The result set as the portal pages it, envelope total on the first page.

    The total sits on page one only. That is how most portals do it and it is the
    property the overlap arm exploits, because a figure fixed before the walk starts
    cannot be moved by anything the walk does wrong.
    """
    count, total = _declaration(rows, control_column)
    # Chunked first and then walked, which is a rewrite a mutation pass asked for. The
    # earlier version iterated over the start offsets, so it carried three pieces of
    # arithmetic over start and per_page and two of them were unkillable. The offset
    # fallback for an empty batch could be any index at all, because slicing an empty
    # list gives an empty list from anywhere, and the cursor string was built from the
    # offset, so moving the arithmetic inside it changed the token and not the walk.
    # Counting pages instead leaves one index that decides whether a page is last, and
    # the cursor and the boundary now read it from the same place.
    chunks = [rows[i : i + per_page] for i in range(0, len(rows), per_page)] or [[]]
    pages = []
    for index, chunk in enumerate(chunks):
        page = {
            "columns": list(columns),
            "rows": [[row[c] for c in columns] for row in chunk],
        }
        if index + 1 < len(chunks):
            page["next"] = "cursor-{}".format(index + 1)
        pages.append(page)
    pages[0]["total"] = count
    pages[0]["total_amount"] = total
    pages[0]["total_column"] = control_column
    return pages


def as_json(pages):
    """Pages as the strings an HTTP client hands back, for the reader's json branch."""
    return [json.dumps(p) for p in pages]
