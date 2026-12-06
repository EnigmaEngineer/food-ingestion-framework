"""Route a graded batch into what lands, what gets set aside, and what holds the load.

The README said for five days that quarantine was not built, and the honest reason it
was left until now is that the interesting part is not the table. It is the question of
which findings a route can answer by setting rows aside.

A per row finding can be. A missing required field, a wrong type, a value outside its
range, a repeated primary key: each of those is a property of one row, the rest of the
batch is fine, and setting the bad rows aside lands the good ones and advances the
watermark. That is the behaviour worth having, because a load that refuses in full on
one bad row makes a supplier's typo into an outage.

A batch level finding cannot be. A supplier that changed the unit of a column changed it
for every row. Quarantining 84 rows out of 84 is a refusal carrying more bookkeeping
than a refusal, and the damage is that the audit row then reads as a partial success.
So those findings hold the load: nothing lands, the watermark stays where it was, and
the rows sit in quarantine under one reason naming the batch rather than the row.

The split is in POLICY and a kind this module has never heard of holds the load rather
than landing. An unknown finding defaulting to a pass is how a new check ships and
grades nothing, which happened here on 2026-11-16 in a different file.
"""

import json

QUARANTINE_ROW = "quarantine_row"
HOLD_BATCH = "hold_batch"

# Every finding kind either check produces, and what a route does about it. The per row
# kinds come from ingest/checks.py and the batch kinds from ingest/drift.py.
POLICY = {
    "missing_required": QUARANTINE_ROW,
    "type_mismatch": QUARANTINE_ROW,
    "out_of_range": QUARANTINE_ROW,
    "duplicate_key": QUARANTINE_ROW,
    "identity_row_break": QUARANTINE_ROW,
    "unexpected_column": HOLD_BATCH,
    "unpermitted_declared_unit": HOLD_BATCH,
    "declared_unit_change": HOLD_BATCH,
    "identity_break": HOLD_BATCH,
    "baseline_shift": HOLD_BATCH,
}

# Kinds that report what a check could not grade rather than something being wrong. They
# belong in the audit and they are not a reason to hold a load, because holding every
# first load of every source would mean no source ever onboards.
ADVISORY = ("unbaselined_group", "no_total_available")


def disposition(kind):
    """What a route does about one finding kind.

    An unknown kind holds the batch. A check added next week reaches this with a name
    nothing here lists, and the two available defaults are to stop the load or to land
    rows nothing graded. Stopping is the one somebody notices.
    """
    if kind in ADVISORY:
        return None
    return POLICY.get(kind, HOLD_BATCH)


class Routed:
    def __init__(self, source_id, rows):
        self.source_id = source_id
        self.rows = rows
        self.row_reasons = {}
        self.hold_reasons = []
        self.advisories = []

    @property
    def held(self):
        return bool(self.hold_reasons)

    @property
    def quarantined_indexes(self):
        if self.held:
            return list(range(len(self.rows)))
        return sorted(self.row_reasons)

    @property
    def landed_indexes(self):
        if self.held:
            return []
        return [i for i in range(len(self.rows)) if i not in self.row_reasons]

    def reason_for(self, index):
        if self.held:
            return "; ".join(self.hold_reasons)
        return "; ".join(self.row_reasons.get(index, []))

    @property
    def counts(self):
        return {
            "rows_total": len(self.rows),
            "rows_landed": len(self.landed_indexes),
            "rows_quarantined": len(self.quarantined_indexes),
            "held": self.held,
            "hold_reasons": len(self.hold_reasons),
            "advisories": len(self.advisories),
            "verdict": "hold" if self.held else ("pass" if not self.row_reasons else "partial"),
        }


def route(source_id, rows, verdict=None, drift_findings=None):
    """Split a batch using the row verdict from checks.py and the drift findings.

    Takes both because they answer different questions and a caller that had only one
    of them would route on half the evidence. The per row verdict never holds a load on
    its own apart from an unexpected column, which is a shape change wearing a row
    number.
    """
    routed = Routed(source_id, rows)
    for finding in (verdict.findings if verdict is not None else []):
        where = disposition(finding["kind"])
        if where == HOLD_BATCH:
            reason = "{}: {}".format(finding["kind"], finding["detail"])
            if reason not in routed.hold_reasons:
                routed.hold_reasons.append(reason)
        elif where == QUARANTINE_ROW and finding["row"] is not None:
            routed.row_reasons.setdefault(finding["row"], []).append(
                "{}: {}".format(finding["kind"], finding["detail"])
            )
    for finding in drift_findings or []:
        where = disposition(finding.kind)
        if where is None:
            routed.advisories.append(finding.as_dict())
            continue
        if where == HOLD_BATCH:
            reason = "{}: {}".format(finding.kind, finding.detail)
            if reason not in routed.hold_reasons:
                routed.hold_reasons.append(reason)
            continue
        for index in finding.rows:
            routed.row_reasons.setdefault(index, []).append(
                "{}: {}".format(finding.kind, finding.detail)
            )
    return routed


def payloads(routed):
    """The quarantined rows as JSON text with the reason that put each one there.

    JSON rather than the dictionary because this is what goes into a column, and a row
    that cannot be serialised has to fail here rather than at the insert, where the
    error names sqlite instead of naming the row.
    """
    out = []
    for index in routed.quarantined_indexes:
        out.append(
            {
                "row_index": index,
                "payload": json.dumps(routed.rows[index], sort_keys=True, default=str),
                "reason": routed.reason_for(index),
            }
        )
    return out
