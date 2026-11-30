"""What happens to a batch between the source and the target.

Everything in here is a thing a real copy activity does when something goes wrong, and
each one is applied to the extracted rows rather than to the source table. That split
matters. The source keeps the truth, the transport damages the copy, and the
reconciliation is the only mechanism that can see the difference.

The substitution is the interesting one and it is the reason this module exists. Losing
a row moves the count and the sum. Duplicating one moves them the other way. Doing both
at once, on two rows whose quantity is close, moves neither by anything a tolerance
would notice.

The unit switch arm is not here. checks.relabel_unit already does it and a published
figure comes from that function, so a second copy of the same scaling would be one more
thing to keep in step for no gain.
"""


def deliver(rows):
    """The transport that works. A copy, so a caller cannot mutate the source's rows."""
    return [dict(r) for r in rows]


def lose_row(rows, index):
    """Drop one row, which is a copy activity that failed partway and was not retried."""
    out = deliver(rows)
    del out[index]
    return out


def duplicate_row(rows, index):
    """Repeat one row, which is a resent file or a retried batch."""
    out = deliver(rows)
    out.insert(index + 1, dict(out[index]))
    return out


def substitute_row(rows, lost_index, duplicated_index):
    """Lose one row and repeat another, leaving the row count where it started.

    Built in one pass over the source positions, so both indices mean what the caller
    passed and neither edit shifts the other. The earlier version inserted the copy and
    then deleted by a corrected index, which needed a comparison of the two arguments.
    A mutation pass turned that comparison from strictly less than into less than or
    equal and nothing in the suite could tell. Enumerating all 49 index pairs over a
    seven row list found no pair where the two spellings disagree, because the only
    candidate is a caller naming one row as both, and there the copy and the original
    are the same row. The comparison was never load bearing, so it is gone rather than
    pinned by a check that would pass under either version.
    """
    out = []
    for position, row in enumerate(rows):
        if position != lost_index:
            out.append(dict(row))
        if position == duplicated_index:
            out.append(dict(rows[duplicated_index]))
    return out


def closest_pair(rows, column):
    """The two rows whose values in a column are nearest, and the gap between them.

    This is a search and it is cheap at this size. The point of finding the nearest
    pair rather than any pair is that it gives the smallest reconciliation variance a
    substitution can produce on this batch, which is the number a tolerance has to sit
    below to be worth anything.
    """
    ordered = sorted(range(len(rows)), key=lambda i: rows[i][column])
    best = None
    for position in range(len(ordered) - 1):
        left = ordered[position]
        right = ordered[position + 1]
        gap = abs(rows[right][column] - rows[left][column])
        if best is None or gap < best["gap"]:
            best = {"lost_index": left, "duplicated_index": right, "gap": round(gap, 6)}
    return best
