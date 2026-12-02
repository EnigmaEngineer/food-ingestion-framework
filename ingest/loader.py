"""The watermark incremental load.

A Data Factory copy activity sits in front of a SQL Server instance behind a self
hosted integration runtime. The copy activity is configuration and it lives in infra/.
What is worth measuring is everything around it: which window gets read,
which rows land, what the two sides say the total is, and whether the watermark moves.

Three decisions in here can each be got wrong quietly.

The reconciliation asks the source for its own count and sum over the window, bounded
above by the high watermark the load is about to record. Without the ceiling a source
still taking rows reports a bigger total than the batch and the load fails for being
on time.

The target total is computed twice, over the rows that arrived and over the rows that
survived grading. Those are different questions and neither is obviously the right one.
A total over what arrived cannot see a quarantine, and a total over what landed treats
every quarantined row as a transport loss.

The high watermark comes from the delivered batch and not from the extract. If a copy
activity drops the newest row and the loader takes its watermark from what the source
offered, the load advances past a row that never landed and no later run will look for
it again.
"""

from ingest import checks, control, source_db, transport

# The two sides sum in different orders over float columns, so an exact comparison is
# not safe in general. On the committed corpus the gap measured zero, which is a
# property of 84 values carrying two decimal places rather than a guarantee.
TOLERANCE = 0.005


def load_once(
    source,
    ctl,
    doc,
    control_column,
    damage=None,
    watermark_from="delivered",
    bound_high=True,
    gate_on_reconciliation=True,
):
    """Run one incremental load and record it in the audit.

    damage is a callable taking the extracted rows and returning what arrived. Passing
    None means the copy worked.

    gate_on_reconciliation off is not a convenience for the tests. It is what a pipeline
    that grades rows and does not reconcile totals looks like, which is most of them and
    was this repository until the source got a store of its own.
    """
    table = doc["target"]["table"]
    source_id = doc["source_id"]
    watermark_column = doc["watermark_column"]

    low = control.get_watermark(ctl, source_id)
    extracted = source_db.extract_since(source, table, watermark_column, low)
    arrived = transport.deliver(extracted) if damage is None else damage(extracted)

    verdict = checks.grade_batch(doc, arrived)
    landed = [r for i, r in enumerate(arrived) if i not in verdict.rows_flagged]

    pool = extracted if watermark_from == "extract" else arrived
    high = max((r[watermark_column] for r in pool), default=None)

    src = source_db.control_total(
        source,
        table,
        control_column,
        watermark_column,
        low,
        high if bound_high else None,
    )
    arrived_total = checks.control_total(doc, arrived, control_column)
    landed_total = checks.control_total(doc, landed, control_column)

    variance_arrived = round(arrived_total["total"] - src["total"], 6)
    variance_landed = round(landed_total["total"] - src["total"], 6)
    reconciled = abs(variance_arrived) <= TOLERANCE

    counts = dict(verdict.counts)
    if gate_on_reconciliation and not reconciled:
        counts["verdict"] = "break"

    load_id = control.record_load(
        ctl,
        source_id,
        counts,
        {"column": control_column, "source": src["total"], "target": arrived_total["total"]},
        high_watermark=high,
    )

    return {
        "load_id": load_id,
        "watermark_read": low,
        "watermark_recorded": high,
        "watermark_after": control.get_watermark(ctl, source_id),
        "rows_in_source_window": src["rows"],
        "rows_extracted": len(extracted),
        "rows_arrived": len(arrived),
        "rows_landed": len(landed),
        "rows_quarantined": verdict.counts["rows_flagged"],
        "findings_by_kind": verdict.counts["by_kind"],
        "source_total": src["total"],
        "arrived_total": arrived_total["total"],
        "landed_total": landed_total["total"],
        "variance_on_arrival": variance_arrived,
        "variance_after_quarantine": variance_landed,
        "row_count_variance": len(arrived) - src["rows"],
        "reconciled": reconciled,
        "verdict": counts["verdict"],
        "landed_keys": [_key(doc, r) for r in landed],
    }


def _key(doc, row):
    """A row's primary key as a string, so a replay can count what ever landed."""
    return "|".join(str(row.get(k)) for k in (doc.get("primary_key") or []))


def replay(source, ctl, doc, control_column, damages, **kwargs):
    """Run several loads in order, each with its own transport, and say what ever landed.

    The damages list is one entry per run, because the case worth measuring is a copy
    activity that fails once and then works. A transport that fails the same way every
    run never recovers under any of these settings and says nothing about the choice.
    """
    loads = []
    ever = set()
    for damage in damages:
        out = load_once(source, ctl, doc, control_column, damage=damage, **kwargs)
        ever.update(out.pop("landed_keys"))
        loads.append(out)
    in_source = source_db.control_total(source, doc["target"]["table"], control_column)
    return {
        "runs": len(loads),
        "per_run": loads,
        "distinct_rows_ever_landed": len(ever),
        "rows_in_source": in_source["rows"],
        "rows_lost_for_good": in_source["rows"] - len(ever),
        "final_watermark": control.get_watermark(ctl, doc["source_id"]),
    }


def closed_window_gap(source, ctl, doc, control_column):
    """What the source holds inside the closed window, against what the audit says landed.

    This is the only question still available once a load has moved the watermark, and
    the answer is a count and a sum rather than a row. The audit stores totals and not
    keys, so a load that lost a row can be told apart from one that did not and the row
    itself cannot be named. Naming it needs the keys held on both sides, which is a
    different and more expensive design than this one.
    """
    table = doc["target"]["table"]
    watermark_column = doc["watermark_column"]
    high = control.get_watermark(ctl, doc["source_id"])
    src = source_db.control_total(
        source, table, control_column, watermark_column, None, high
    )
    # The rounding below was recorded as unreachable and that was half right. A mutation
    # pass turned the six into a seven and survived, because every control_target this
    # loader writes was already rounded to six by checks.control_total. The accumulation
    # does reach it, and only at a scale nothing here is near: summing invoice sized
    # values already rounded to six places, the float sum starts carrying a seventh
    # decimal somewhere between one thousand and five thousand rows, measured over sixty
    # trials per size. Two loads are audited on this corpus. What does reach it today is
    # a stored value with more decimals than six, which the audit table accepts from any
    # caller, so that is where the check went.
    audited_rows = 0
    audited_total = 0.0
    for row in control.load_audit_rows(ctl, doc["source_id"]):
        if row["verdict"] != "pass":
            continue
        audited_rows += row["rows_loaded"]
        audited_total += row["control_target"] or 0.0
    return {
        "watermark_closed_at": high,
        "source_rows_in_closed_window": src["rows"],
        "source_total_in_closed_window": src["total"],
        "audited_rows_loaded": audited_rows,
        "audited_target_total": round(audited_total, 6),
        "gap_rows": audited_rows - src["rows"],
        "gap_total": round(audited_total - src["total"], 6),
    }


def load_arrival(
    ctl,
    doc,
    arrival,
    control_column,
    require_declaration=True,
    gate_on_reconciliation=True,
):
    """Load a batch that has no source left to query, against its own declaration.

    load_once above asks the source for its count and sum. An SFTP file and a mail
    attachment cannot be asked, so the only control total available is the one the
    supplier wrote into the payload. Everything else about the load is the same: the
    rows are graded against the contract, the quarantine is the quarantine, the audit
    takes a row.

    require_declaration is the decision in here worth arguing about. A batch with no
    claim attached reconciles against nothing, and the tempting behaviour is to pass it
    and record a null variance. That reads in the audit exactly like a load that
    reconciled, which is how a supplier dropping its trailer becomes invisible for
    months. So the default is to break, and the audit records the basis as none so
    nobody has to infer it from a null.

    The watermark still comes from the delivered batch, which is what load_once does and
    for the same reason. A file whose tail was cut must not advance a watermark past
    rows that were in the tail.

    One limit of this reconciliation is worth stating where somebody will read it. It
    compares a batch against a figure that travelled with the batch. Duplicate the
    whole payload and both sides double, the equation balances, and reconciled comes
    back true on a load that is twice what it should be. No arithmetic over these two
    numbers can see that. What sees it is the uniqueness constraint in checks.py, which
    is a different kind of check and is the only reason this is caught at all. The
    measurement arm is sftp.redelivered and it reconciles to zero while flagging every
    repeated key.
    """
    watermark_column = doc["watermark_column"]
    source_id = doc["source_id"]
    low = control.get_watermark(ctl, source_id)

    rows = arrival.rows
    verdict = checks.grade_batch(doc, rows)
    landed = [r for i, r in enumerate(rows) if i not in verdict.rows_flagged]
    high = max((r[watermark_column] for r in rows), default=None)

    arrived_total = checks.control_total(doc, rows, control_column)
    landed_total = checks.control_total(doc, landed, control_column)

    declared = arrival.declared
    basis = "declared" if declared else "none"
    if declared:
        variance_total = round(arrived_total["total"] - declared["total"], 6)
        variance_landed = round(landed_total["total"] - declared["total"], 6)
        variance_rows = len(rows) - declared["rows"]
        reconciled = abs(variance_total) <= TOLERANCE and variance_rows == 0
        declared_total = declared["total"]
        declared_rows = declared["rows"]
    else:
        variance_total = None
        variance_landed = None
        variance_rows = None
        reconciled = not require_declaration
        declared_total = None
        declared_rows = None

    counts = dict(verdict.counts)
    if gate_on_reconciliation and not reconciled:
        counts["verdict"] = "break"

    load_id = control.record_load(
        ctl,
        source_id,
        counts,
        {
            "column": control_column,
            "source": declared_total,
            "target": arrived_total["total"],
            "basis": basis,
        },
        high_watermark=high,
    )

    return {
        "load_id": load_id,
        "basis": basis,
        "scope": arrival.scope,
        "parts": arrival.parts,
        "watermark_read": low,
        "watermark_recorded": high,
        "watermark_after": control.get_watermark(ctl, source_id),
        "rows_arrived": len(rows),
        "rows_landed": len(landed),
        "rows_quarantined": verdict.counts["rows_flagged"],
        "findings_by_kind": verdict.counts["by_kind"],
        "declared_rows": declared_rows,
        "declared_total": declared_total,
        "arrived_total": arrived_total["total"],
        "landed_total": landed_total["total"],
        "row_count_variance": variance_rows,
        "variance_on_arrival": variance_total,
        "variance_after_quarantine": variance_landed,
        "reconciled": reconciled,
        "verdict": counts["verdict"],
    }
