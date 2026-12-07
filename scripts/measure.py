"""Derive every published figure in the README and write a manifest of counts.

    python scripts/measure.py
    python scripts/measure.py --out /tmp/anywhere.json

Three rules this file follows and each of them came from a defect somewhere else.

It writes counts and digests and nothing a machine or a clock decides. No wall times, no
file paths, no line counts. Every number here re-derives on another machine from the
committed inputs, and the USDA catalogue figures are derived from the committed capture
rather than from the network for exactly that reason.

It takes an output path, so the suite can run it into a temporary directory instead of
republishing the committed manifest from whatever code happens to be in the tree.

It refuses to overwrite a dated manifest that carries a different measured_on, because
a hand maintained date constant is the kind of coupling that goes stale with every check
still green. If the target file is present and untracked it refuses as well, because
that file is the only copy of a previous run's numbers.
"""

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ingest import (  # noqa: E402
    arrivals,
    checks,
    drift,
    quarantine,
    connectors,
    contract,
    control,
    cost,
    dbt_defects,
    dbt_rules,
    defects,
    doc_dates,
    generate,
    market,
    infra_defects,
    infra_rules,
    loader,
    payloads,
    connector_cost,
    report_defects,
    report_rules,
    snowflake_defects,
    snowflake_rules,
    teardown,
    source_db,
    stage_load,
    units,
    transport,
    usda,
)

MEASURED_ON = "2026-12-07"

CONTRACT_DIR = ROOT / "contracts"
CAPTURE = ROOT / "fixtures" / "usda-published-7.json"
INFRA_DIR = ROOT / "infra"
PIPELINE = INFRA_DIR / "pipelines" / "copy_sql_server_incremental.json"
SNOWFLAKE_SQL = INFRA_DIR / "snowflake"
PROBE = ROOT / "measurements" / "usda-probe.json"
PRICE_CAPTURE = ROOT / "fixtures" / "bls-average-prices.json"
DBT_DIR = ROOT / "dbt"
REPORT_DIR = ROOT / "report"
WORKFLOW_DIR = INFRA_DIR / "workflows"
README = ROOT / "README.md"

# The seeds behind the band calibration, and recovering them is why this constant
# exists. On 2026-12-06 the band was chosen from sixty seeds and five figures went into
# the README prose and the contract comments. The code was never committed, so the only
# record of the method was its output.
#
# Reproducing those five took four attempts. Sixty seeds starting at zero gives the
# published max and a different min. The base is 23, which is the generator's own
# default seed, so the calibration ran from there rather than from zero. The other
# uncommitted choice was the percentile convention: the index is the share times the
# count and not times the count less one, which moves p05 from 0.9086 to 0.9101.
#
# Both are now named. The figures were right and that is not the point. A number nobody
# can re-derive is a number nobody can check, and the two choices that decided these
# were in nothing but somebody's shell history.
BAND_SEED_BASE = 23
SEEDS_FOR_THE_BAND = 60

KG_PER_LB = 2.2046226218487757
OZ_PER_LB = 16.0


def contract_section():
    docs = {}
    rows = []
    for path in sorted(CONTRACT_DIR.glob("*.yaml")):
        doc = contract.load(path)
        docs[doc["source_id"]] = doc
        rows.append(
            {
                "source_id": doc["source_id"],
                "connector": doc["connector"],
                "columns": len(doc["columns"]),
                "numeric_columns": len(contract.numeric_columns(doc)),
                "findings": len(contract.findings(doc)),
            }
        )
    return docs, {
        "contracts": len(rows),
        "per_contract": rows,
        # Published as its own field because the report used to add this up while
        # printing, which put a figure on screen that the manifest did not hold.
        "total_columns": sum(r["columns"] for r in rows),
        "total_findings": sum(r["findings"] for r in rows),
    }


def rule_section():
    cov = defects.coverage()
    return {
        "rules": len(contract.RULES),
        "rules_reading_two_collections": sum(1 for _, n in contract.RULES if n > 1),
        "rules_with_full_collection_coverage": sum(
            1 for v in cov.values() if v["collections_covered"] >= v["collections_read"]
        ),
        "per_rule": [
            {"rule": k, "read": v["collections_read"], "covered": v["collections_covered"]}
            for k, v in sorted(cov.items())
        ],
    }


def defect_section(docs):
    """Counted with comprehensions rather than with a conditional increment.

    The earlier version added one or zero per row. Every row in the committed contracts
    is refused, so the zero branch was never taken and a mutation changing it to one
    passed every check. Counting what is true is the same arithmetic with nothing
    unreachable in it.
    """
    rows = []
    unplantable = []
    for source_id, doc in sorted(docs.items()):
        for row in defects.grade_defects(doc):
            rows.append(row)
            if not row["planted"]:
                unplantable.append(
                    {"source_id": source_id, "rule": row["rule"], "defect": row["defect"]}
                )
    graded = [r for r in rows if r["planted"]]
    planted = len(graded)
    refused = sum(1 for r in graded if r["refused"])
    detail = sum(1 for r in graded if r["expected_detail_found"])
    multi = sum(1 for r in graded if r["also_tripped"])
    total = len(rows)
    return {
        "pairs": total,
        "planted": planted,
        "refused": refused,
        "expected_detail_found": detail,
        "defects_that_trip_a_second_rule": multi,
        "unplantable": unplantable,
    }


def generator_section():
    sales = generate.pos_sales()
    invoices = generate.supplier_invoices()
    counts = generate.inventory_counts()
    recipe = generate.recipe_lines()
    return {
        "pos_sales_rows": len(sales),
        "pos_sales_sha256": generate.digest(sales),
        "supplier_invoice_rows": len(invoices),
        "supplier_invoice_sha256": generate.digest(invoices),
        "inventory_count_rows": len(counts),
        "inventory_count_sha256": generate.digest(counts),
        "recipe_lines": len(recipe),
        "stream_is_unchanged_at_rate_zero": generate.digest(generate.pos_sales(late_rate=0.0))
        == generate.digest(sales),
    }


def batch_section(docs):
    doc = docs["supplier_invoices"]
    rows = generate.supplier_invoices()
    clean = checks.grade_batch(doc, rows)
    dirty_rows = generate.supplier_invoices(duplicate_rate=0.25)
    dirty = checks.grade_batch(doc, dirty_rows)
    renamed = [dict(r, qty=r.pop("quantity")) for r in [dict(x) for x in rows]]
    drift = checks.grade_batch(doc, renamed)
    return {
        "clean_batch": clean.counts,
        "resent_lines_batch": dirty.counts,
        "renamed_column_batch": drift.counts,
    }


def unit_drift_section(docs):
    """What a plausible range actually catches when a supplier changes unit.

    Both arms change one thing. The number in the quantity column moves by the factor a
    real unit switch would move it by, and the contract is untouched, so the bound stays
    where the review left it. Nothing else about the row changes, which is the point.
    """
    doc = docs["supplier_invoices"]
    rows = generate.supplier_invoices()
    base = checks.grade_batch(doc, rows)
    base_total = checks.control_total(doc, rows, "quantity")

    arms = []
    for label, factor in (("pounds_to_kilograms", 1.0 / KG_PER_LB), ("pounds_to_ounces", OZ_PER_LB)):
        moved = checks.relabel_unit(rows, "quantity", factor)
        verdict = checks.grade_batch(doc, moved)
        total = checks.control_total(doc, moved, "quantity")
        caught = verdict.counts["by_kind"].get("out_of_range", 0)
        arms.append(
            {
                "arm": label,
                "factor": round(factor, 6),
                "rows": len(moved),
                "rows_caught_by_range": caught,
                "share_caught": round(caught / len(moved), 4),
                "type_mismatches": verdict.counts["by_kind"].get("type_mismatch", 0),
                "control_total": total["total"],
                "control_total_ratio": round(total["total"] / base_total["total"], 6),
            }
        )
    return {
        "baseline_rows": len(rows),
        "baseline_out_of_range": base.counts["by_kind"].get("out_of_range", 0),
        "baseline_control_total": base_total["total"],
        "arms": arms,
    }


def periods_with_a_second_publish(periods):
    """How many title and period pairs the capture holds more than once.

    Its own function because the answer is zero on the committed capture, and a figure
    that is zero is graded by nothing. A check can hand this a dictionary that is not.
    """
    return sum(1 for count in periods.values() if count > 1)


def catalogue_section():
    """Derived from the committed capture, so it re-derives to the digit."""
    payload = json.loads(CAPTURE.read_text(encoding="utf-8"))
    rows = usda.parse_catalogue(payload)
    periods = usda.slug_periods(rows)
    wm = usda.watermark_of(rows)
    stamps = [r["publishedDateMilliseconds"] for r in rows]
    return {
        "capture_rows": len(rows),
        "declared_rows": payload.get("numberOfReports"),
        "distinct_ids": len({r["id"] for r in rows}),
        "distinct_titles": len({r["reportTitle"] for r in rows}),
        "distinct_title_and_period": len(periods),
        "periods_carrying_more_than_one_publish": periods_with_a_second_publish(periods),
        "corrections": len(usda.corrections(rows)),
        "duplicate_publish_stamps": len(stamps) - len(set(stamps)),
        "rows_new_since_the_high_watermark": len(usda.new_since(rows, wm)),
        "rows_new_from_an_empty_watermark": len(usda.new_since(rows, None)),
        "price_rows_status": usda.PRICE_ROWS_NEED_A_KEY["status"],
        "public_endpoints_documented": sum(1 for e in usda.ENDPOINTS if e["security"] == "Public"),
        "endpoints_probed": sum(1 for e in usda.ENDPOINTS if e["probed"]),
    }


def control_section(docs):
    conn = control.open_control(":memory:")
    for source_id, doc in sorted(docs.items()):
        control.register_source(conn, doc, "contracts/{}.yaml".format(source_id))
    registered = len(control.list_sources(conn))

    doc = docs["supplier_invoices"]
    rows = generate.supplier_invoices()
    good = checks.grade_batch(doc, rows)
    total = checks.control_total(doc, rows, "quantity")
    control.record_load(
        conn,
        doc["source_id"],
        good.counts,
        {"column": "quantity", "source": total["total"], "target": total["total"]},
        high_watermark=max(r["invoiced_at"] for r in rows),
    )
    after_pass = control.get_watermark(conn, doc["source_id"])

    moved = checks.relabel_unit(rows, "quantity", OZ_PER_LB)
    bad = checks.grade_batch(doc, moved)
    bad_total = checks.control_total(doc, moved, "quantity")
    control.record_load(
        conn,
        doc["source_id"],
        bad.counts,
        {"column": "quantity", "source": total["total"], "target": bad_total["total"]},
        high_watermark="2026-10-20T06:30:00",
    )
    after_break = control.get_watermark(conn, doc["source_id"])

    for source_id, d in sorted(docs.items()):
        control.register_source(conn, d, "contracts/{}.yaml".format(source_id))
    after_reregister = control.get_watermark(conn, doc["source_id"])

    variance = control.reconciliation_variance(conn, doc["source_id"])
    return {
        "sources_registered": registered,
        "watermark_after_a_passing_load": after_pass,
        "watermark_after_a_breaking_load": after_break,
        "watermark_survives_reregistration": after_reregister == after_pass,
        "loads_audited": len(variance),
        "reconciliation_variance": [v["variance"] for v in variance],
    }


def _seeded(doc, rows):
    """A fresh source and a fresh control table, with one source registered."""
    src = source_db.open_source(":memory:")
    source_db.seed_table(src, doc["target"]["table"], rows)
    ctl = control.open_control(":memory:")
    control.register_source(ctl, doc, "contracts/{}.yaml".format(doc["source_id"]))
    return src, ctl


def incremental_load_section(docs):
    """What a two sided reconciliation sees for each shape of transport damage.

    The source counts and sums the window itself over its own table. The loader sums
    what arrived and what survived grading. Those are three numbers from two stores and
    the arms below are the only reason any of them is worth printing.

    The substitution arm is the one to read. It drops one row and repeats another, so
    the row count comes back exactly right and the sum moves by the gap between the two
    quantities. The pair is chosen by searching for the closest pair in the batch, which
    makes it the smallest variance a substitution can produce here.
    """
    doc = docs["supplier_invoices"]
    rows = generate.supplier_invoices()
    pair = transport.closest_pair(rows, "quantity")

    arms = [
        ("clean", None),
        ("lost_one_row", lambda r: transport.lose_row(r, 7)),
        ("duplicated_one_row", lambda r: transport.duplicate_row(r, 7)),
        (
            "substituted_one_row",
            lambda r: transport.substitute_row(r, pair["lost_index"], pair["duplicated_index"]),
        ),
        (
            "unit_switch_to_kilograms",
            lambda r: checks.relabel_unit(r, "quantity", 1.0 / KG_PER_LB),
        ),
    ]

    out = []
    for label, damage in arms:
        src, ctl = _seeded(doc, rows)
        result = loader.load_once(src, ctl, doc, "quantity", damage=damage)
        out.append(
            {
                "arm": label,
                "rows_in_source_window": result["rows_in_source_window"],
                "rows_arrived": result["rows_arrived"],
                "rows_landed": result["rows_landed"],
                "row_count_variance": result["row_count_variance"],
                "variance_on_arrival": result["variance_on_arrival"],
                "variance_after_quarantine": result["variance_after_quarantine"],
                "findings_by_kind": result["findings_by_kind"],
                "verdict": result["verdict"],
                "watermark_advanced": result["watermark_after"] is not None,
            }
        )
    return {
        "source_rows": len(rows),
        "closest_quantity_pair": pair,
        "tolerance": loader.TOLERANCE,
        "source_and_loader_totals_agree_exactly": _totals_agree(doc, rows),
        "arms": out,
        "late_arrival_race": _late_arrival_race(doc, rows),
    }


def _late_arrival_race(doc, rows):
    """What a reconciliation with no ceiling does to a load that was merely punctual.

    The extra row is inserted by the damage callable, which runs after the extract and
    before the reconciliation query, because that is where the race is.
    """
    late = dict(rows[0])
    late["invoice_no"] = "INV-LATE-9999"
    late["invoiced_at"] = "2026-12-24T06:30:00"
    out = {}
    for label, bound in (("with_a_ceiling", True), ("without_a_ceiling", False)):
        src, ctl = _seeded(doc, rows)

        def damage(batch, src=src):
            source_db.seed_table(src, doc["target"]["table"], [late])
            return transport.deliver(batch)

        result = loader.load_once(src, ctl, doc, "quantity", damage=damage, bound_high=bound)
        out[label] = {
            "verdict": result["verdict"],
            "row_count_variance": result["row_count_variance"],
            "variance_on_arrival": result["variance_on_arrival"],
        }
    return out


def _totals_agree(doc, rows):
    """Whether the source sum and the loader sum land on the same float.

    The two sides add the same values in different orders, so this is not guaranteed in
    general. It is a property of the corpus and it is measured rather than assumed.
    """
    src, _ = _seeded(doc, rows)
    sql = source_db.control_total(src, doc["target"]["table"], "quantity")
    mine = checks.control_total(doc, rows, "quantity")
    return sql["total"] == mine["total"]


def watermark_source_section(docs):
    """Whether taking the high watermark from what arrived recovers a dropped newest row.

    Four settings over two sources. The transport fails once by dropping the newest row
    and then works, which is the only failure shape that can tell the settings apart. A
    transport that fails the same way every run never recovers under any of them.

    The two sources differ in one property and it is the whole result. Invoice lines
    share a timestamp across a whole invoice. Point of sale rows mostly do not.
    """
    drop_newest = lambda r: transport.lose_row(r, len(r) - 1)  # noqa: E731
    cases = (
        ("supplier_invoices", "quantity", generate.supplier_invoices()),
        ("pos_sales", "quantity_sold", generate.pos_sales()),
    )
    out = []
    for source_id, column, rows in cases:
        doc = docs[source_id]
        stamps = [r[doc["watermark_column"]] for r in rows]
        newest = max(stamps)
        for watermark_from in ("extract", "delivered"):
            for gate in (False, True):
                src, ctl = _seeded(doc, rows)
                played = loader.replay(
                    src,
                    ctl,
                    doc,
                    column,
                    [drop_newest, None],
                    watermark_from=watermark_from,
                    gate_on_reconciliation=gate,
                )
                out.append(
                    {
                        "source_id": source_id,
                        "watermark_from": watermark_from,
                        "reconciliation_gate": gate,
                        "rows_ever_landed": played["distinct_rows_ever_landed"],
                        "rows_lost_for_good": played["rows_lost_for_good"],
                        "verdicts": [r["verdict"] for r in played["per_run"]],
                    }
                )
        out.append(
            {
                "source_id": source_id,
                "rows": len(rows),
                "distinct_watermark_values": len(set(stamps)),
                "rows_at_the_newest_watermark": stamps.count(newest),
            }
        )
    return {"runs_per_setting": 2, "results": out}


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


def _registered(doc):
    """A control table holding one source and nothing else, for a single load."""
    ctl = control.open_control(":memory:")
    control.register_source(ctl, doc, "contracts/{}.yaml".format(doc["source_id"]))
    return ctl


def _arm(label, transport_name, doc, arrival, control_column, note):
    ctl = _registered(doc)
    try:
        result = loader.load_arrival(ctl, doc, arrival, control_column)
    finally:
        ctl.close()
    return {
        "arm": label,
        "transport": transport_name,
        "declaration_scope": arrival.scope,
        "parts": result["parts"],
        "basis": result["basis"],
        "rows_arrived": result["rows_arrived"],
        "rows_landed": result["rows_landed"],
        "declared_rows": result["declared_rows"],
        "row_count_variance": result["row_count_variance"],
        "variance_on_arrival": result["variance_on_arrival"],
        "variance_after_quarantine": result["variance_after_quarantine"],
        "findings_by_kind": result["findings_by_kind"],
        "reconciled": result["reconciled"],
        "verdict": result["verdict"],
        "note": note,
    }


def _refused(label, transport_name, reader, note):
    """An arm whose payload the reader would not parse at all.

    A refusal is a result and it needs a row in the table beside the arms that loaded,
    because the alternative is a table where the worst outcome is missing. The detail
    string is recorded rather than the exception type, since the type is the same for
    every refusal and the string is the part that names what was found.
    """
    try:
        reader()
    except connectors.ArrivalError as exc:
        return {
            "arm": label,
            "transport": transport_name,
            "refused_by_reader": True,
            "detail": str(exc)[:90],
            "note": note,
        }
    return {
        "arm": label,
        "transport": transport_name,
        "refused_by_reader": False,
        "detail": "the reader accepted a payload this arm expected it to refuse",
        "note": note,
    }


def connector_arrival_section(docs):
    """What a declaration can and cannot catch, over three transports.

    The incremental load reconciles against a source that can be queried. Two of the
    three transports here cannot be, so the control total travels inside the payload and
    the question becomes what a travelling figure is worth.

    The answer turns on scope and the arms are built to show it rather than to argue it.
    A trailer describes one file. A mail header describes one message, which may carry
    several attachments. An API envelope describes a whole result set. A duplication
    below the declaration's scope moves the arrived side only and the variance sees it.
    A duplication at the same scope moves both sides together and no arithmetic over
    the two numbers can see it at all.

    The redelivered arms are the ones to read. Both reconcile to a variance of zero on
    a batch that is exactly twice what it should be. The duplicate key check is what
    catches them, which is a uniqueness constraint rather than a sum, and a source whose
    key is not genuinely unique would have nothing left.
    """
    invoices = docs["supplier_invoices"]
    orders = docs["vendor_orders"]
    inv_rows = generate.supplier_invoices(days=3)
    ord_rows = generate.vendor_orders()

    text = payloads.sftp_file(inv_rows, INVOICE_COLUMNS, "extended_cost")
    message = payloads.mailbox_message(
        inv_rows, INVOICE_COLUMNS, "extended_cost", parts=3
    )
    pages = payloads.oauth_pages(ord_rows, ORDER_COLUMNS, "order_value", per_page=8)

    def sftp(t):
        return connectors.read_sftp_drop(t, numeric=INVOICE_NUMERIC)

    def mail(msg):
        return connectors.read_mailbox_attachment(msg, numeric=INVOICE_NUMERIC)

    def api(pgs):
        return connectors.read_oauth_pages(
            arrivals.pages_as_fetch(pgs), numeric=ORDER_NUMERIC
        )

    arms = [
        _arm("sftp.clean", "sftp", invoices, sftp(text), "extended_cost",
             "the file as the supplier wrote it"),
        _arm("sftp.lost_one_line", "sftp", invoices, sftp(arrivals.lose_one_line(text, 1)),
             "extended_cost", "one data line gone, header and trailer intact"),
        _arm("sftp.redelivered", "sftp", invoices,
             connectors.merge([sftp(t) for t in arrivals.redeliver(text)]),
             "extended_cost", "the same file twice, so both sides of the sum double"),
        _arm("mailbox.clean", "mailbox", invoices, mail(message), "extended_cost",
             "one message, three attachments, one declaration"),
        _arm("mailbox.quoted_in_reply", "mailbox", invoices,
             mail(arrivals.quote_attachment_in_reply(message)), "extended_cost",
             "an attachment repeated inside the message, below the declared scope"),
        _arm("mailbox.redelivered", "mailbox", invoices,
             connectors.merge([mail(m) for m in arrivals.redeliver_message(message)]),
             "extended_cost", "the same message twice, at the declared scope"),
        _arm("api.clean", "oauth_api", orders, api(pages), "order_value",
             "four pages walked to the end of the cursor"),
        _arm("api.page_boundary_overlap", "oauth_api", orders,
             api(arrivals.overlap_page_boundary(pages, 0)), "order_value",
             "one record repeated across a page edge, below the envelope scope"),
        _arm("api.page_capped_silently", "oauth_api", orders,
             api(arrivals.cap_page(pages, 1, 2)), "order_value",
             "a page returns fewer rows than it holds and says nothing"),
        _arm("api.token_expired_midway", "oauth_api", orders,
             api(arrivals.expire_token(pages, after=2)), "order_value",
             "paging stops early and the client reads it as the end"),
        _arm("mailbox.declaration_stripped", "mailbox", invoices,
             mail(arrivals.strip_declaration(message)), "extended_cost",
             "the supplier stops writing the count, so there is nothing to compare"),
    ]

    refusals = [
        _refused("sftp.transfer_cut", "sftp",
                 lambda: sftp(arrivals.cut_transfer(text, 0.6)),
                 "the trailer goes with the tail, so the file has lost its own claim"),
    ]

    caught = [a for a in arms if not a["reconciled"]]
    missed = [
        a for a in arms
        if a["reconciled"] and a["arm"] not in ("sftp.clean", "mailbox.clean", "api.clean")
    ]
    return {
        "invoice_rows": len(inv_rows),
        "order_rows": len(ord_rows),
        "page_size": 8,
        "attachments_per_message": 3,
        "arms": arms,
        "reader_refusals": refusals,
        "arms_total": len(arms),
        "arms_reconciliation_caught": len(caught),
        "arms_reconciliation_missed": len(missed),
        "arms_missed_but_flagged_by_key_check": len(
            [a for a in missed if a["findings_by_kind"].get("duplicate_key")]
        ),
        "declaration_scopes": sorted({a["declaration_scope"] for a in arms}),
    }


def azure_configuration_section():
    """The rules over the Terraform and the pipeline, and their planted defects.

    Nothing here deploys. terraform is not installed on every machine this runs on, so
    the rules read the files as text and the validator result is recorded in the README
    beside the command rather than shelled out to from the suite.
    """
    cfg = infra_rules.read_configuration(INFRA_DIR, PIPELINE)
    rows = infra_defects.grade(cfg)
    cov = infra_defects.coverage(rows)
    return {
        "tf_files": len(sorted(INFRA_DIR.glob("*.tf"))),
        "blocks": len(cfg["blocks"]),
        "pipeline_activities": len(cfg["activities"]),
        "workflow_definitions": len(cfg["workflows"]),
        "workflow_actions": sum(
            len(infra_rules._actions(wf.get("definition") or {}))
            for wf in cfg["workflows"].values()
        ),
        "rules": len(infra_rules.RULES),
        "rules_reading_two_collections": sum(1 for _, n in infra_rules.RULES if n > 1),
        "findings_on_the_committed_configuration": len(infra_rules.findings(cfg)),
        "defects": len(rows),
        "defects_planted": sum(1 for r in rows if r["planted"]),
        "defects_refused": sum(1 for r in rows if r["refused"]),
        "defects_naming_the_expected_reason": sum(1 for r in rows if r["expected_detail_found"]),
        "defects_that_trip_a_second_rule": sum(1 for r in rows if r["also_tripped"]),
        "rules_with_full_collection_coverage": sum(
            1 for v in cov.values() if v["collections_covered"] >= v["collections_read"]
        ),
        "rules_whose_defects_all_fail_differently": sum(
            1 for v in cov.values() if v["distinct_details"] == v["defects"]
        ),
        "per_rule": [
            {"rule": k, "read": v["collections_read"], "covered": v["collections_covered"],
             "defects": v["defects"], "details": v["distinct_details"]}
            for k, v in sorted(cov.items())
        ],
    }


STAGE_PREFIX = "supplier_invoices/"


def _trailer(doc, rows, control_column):
    """The declaration a supplier writes at the end of its own file."""
    total = checks.control_total(doc, rows, control_column)
    return {"rows": total["rows"], "total": total["total"]}


def _stage_arm(label, doc, control_column, build, note):
    """One COPY, audited, with the stage and the load metadata built by the caller.

    build returns the stage, the metadata and the COPY keyword arguments, because the
    arms differ in what happened before the COPY as much as in the COPY itself. A
    redelivery arm needs a previous load in the metadata and a forced arm needs the same
    history with a different flag.
    """
    stage, metadata, kwargs = build()
    result = stage_load.copy_into(
        stage, metadata, doc["target"]["table"], prefix=STAGE_PREFIX, **kwargs
    )
    ctl = _registered(doc)
    try:
        out = stage_load.load_stage_copy(ctl, doc, result, control_column)
        audited = control.load_audit_rows(ctl, doc["source_id"])[-1]
    finally:
        ctl.close()
    return {
        "arm": label,
        "on_error": out["on_error"],
        "forced": out["forced"],
        "files_listed": out["files_listed"],
        "files_loaded": out["files_loaded"],
        "files_skipped": out["files_skipped"],
        "files_failed": out["files_failed"],
        "rows_parsed": out["rows_parsed"],
        "rows_loaded": out["rows_loaded"],
        "rows_dropped_by_format": out["rows_dropped_by_format"],
        "declared_rows": out["declared_rows"],
        "row_variance": out["row_variance"],
        "variance": out["variance"],
        "control_basis": out["control_basis"],
        "duplicate_keys": out["findings_by_kind"].get("duplicate_key", 0),
        "verdict": out["verdict"],
        "audit_verdict": out["audit_verdict"],
        "audit_files_loaded": audited["files_loaded"],
        "audit_files_skipped": audited["files_skipped"],
        "note": note,
    }


def stage_load_section(docs):
    """What a per load reconciliation can see once a COPY sits in front of it.

    Snowflake is not reachable from here and these arms run against the model in
    ingest/stage_load.py, which implements three documented behaviours and nothing else.
    Every figure below is a property of that model and the README says so where it
    publishes them.

    The result worth reading is the pair of redelivery arms. Load metadata is keyed by a
    file's path together with its etag, so the same payload written under a second name
    is a second file and it loads. The reconciliation then sees two declarations summing
    to the two batches, reports a variance of zero, and the only thing that notices is
    the uniqueness constraint. That is yesterday's finding about a declaration arriving
    through the mechanism people believe protects them.

    The second result is smaller and it is the one that changed the audit table. A COPY
    that loaded nothing because every file was already in load metadata did the right
    thing. A COPY that loaded nothing with no file skipped is broken. Both wrote a row of
    zeroes until files_skipped existed.
    """
    doc = docs["supplier_invoices"]
    control_column = "extended_cost"
    rows = [r for r in generate.supplier_invoices(days=14, seed=23) if r["invoiced_at"][:10] == "2026-10-03"]
    declared = _trailer(doc, rows, control_column)

    corrected = [dict(r) for r in rows]
    corrected[0]["extended_cost"] = round(corrected[0]["extended_cost"] + 10.0, 2)

    def one_file():
        stage = stage_load.Stage()
        stage.put(stage_load.StagedFile(STAGE_PREFIX + "2026-10-03.csv", rows, declared))
        return stage, stage_load.LoadMetadata(), {}

    def already_loaded(flags=None, second_path=None, replace_with=None):
        """A stage whose file has already been through one COPY.

        The first COPY is run and discarded. That is the history the arm needs and it is
        built by running the real thing rather than by writing the metadata by hand,
        because a hand written entry would agree with whatever keying this module
        happens to use.
        """
        stage = stage_load.Stage()
        first = STAGE_PREFIX + "2026-10-03.csv"
        stage.put(stage_load.StagedFile(first, rows, declared))
        metadata = stage_load.LoadMetadata()
        stage_load.copy_into(stage, metadata, doc["target"]["table"], prefix=STAGE_PREFIX)
        if replace_with is not None:
            stage.put(
                stage_load.StagedFile(first, replace_with, _trailer(doc, replace_with, control_column))
            )
        if second_path is not None:
            stage.put(stage_load.StagedFile(second_path, rows, declared))
        return stage, metadata, flags or {}

    def malformed(count, on_error, extra_clean=False):
        def build():
            stage = stage_load.Stage()
            kept = rows[:-count]
            stage.put(
                stage_load.StagedFile(
                    STAGE_PREFIX + "2026-10-03.csv", kept, declared, malformed=count
                )
            )
            if extra_clean:
                later = [r for r in generate.supplier_invoices(days=14, seed=23)
                         if r["invoiced_at"][:10] == "2026-10-04"]
                stage.put(
                    stage_load.StagedFile(
                        STAGE_PREFIX + "2026-10-04.csv", later,
                        _trailer(doc, later, control_column),
                    )
                )
            return stage, stage_load.LoadMetadata(), {"on_error": on_error}

        return build

    arms = [
        _stage_arm(
            "stage.clean", doc, control_column, one_file,
            "one file, one COPY, nothing in load metadata yet",
        ),
        _stage_arm(
            "stage.same_path_redelivered", doc, control_column,
            lambda: already_loaded(),
            "the supplier sent the same file again under the same name",
        ),
        _stage_arm(
            "stage.resend_second_name", doc, control_column,
            lambda: already_loaded(second_path=STAGE_PREFIX + "2026-10-03-resend.csv"),
            "the same rows under a second name, which load metadata has never seen",
        ),
        _stage_arm(
            "stage.overwritten_in_place", doc, control_column,
            lambda: already_loaded(replace_with=corrected),
            "the supplier corrected one row and overwrote the file at the same path",
        ),
        _stage_arm(
            "stage.forced_reload", doc, control_column,
            lambda: already_loaded(flags={"force": True}),
            "FORCE on a path already in load metadata",
        ),
        _stage_arm(
            "stage.on_error_continue", doc, control_column,
            malformed(2, "CONTINUE"),
            "two rows the file format cannot parse, loaded past",
        ),
        _stage_arm(
            "stage.on_error_abort", doc, control_column,
            malformed(2, "ABORT_STATEMENT"),
            "the same file with the default, which fails the whole statement",
        ),
        _stage_arm(
            "stage.on_error_skip_file", doc, control_column,
            malformed(2, "SKIP_FILE", extra_clean=True),
            "the bad file dropped and a clean file in the same COPY kept",
        ),
        _stage_arm(
            "stage.no_trailer", doc, control_column,
            lambda: _stage_no_trailer(rows),
            "a file with no declaration at the end of it",
        ),
        _stage_arm(
            "stage.empty_prefix", doc, control_column,
            lambda: (stage_load.Stage(), stage_load.LoadMetadata(), {}),
            "nothing in the stage at all, which is not the same as everything skipped",
        ),
    ]

    visibility = stage_load.duplication_visibility(doc, control_column, rows, declared)

    # Inside one COPY, which is what duplication_visibility builds. Two files carrying
    # the same rows land together, the variance reads zero because both declarations
    # came with them, and the key check flags every repeated key.
    #
    # None of the arms above is this case and that is deliberate rather than an
    # omission. Every arm that involves a resend runs a COPY first to put the original
    # into load metadata, which is what really happens, so the later COPY loads the
    # resend alone. Reading the one COPY case off the arms gave zero and the zero was
    # the measurement looking in the wrong place.
    one_copy = visibility["second_path_same_rows"]

    # Across two COPYs, which is what a second file name actually produces. Each load
    # reconciles against its own trailer and every audit row is right. This is the arm
    # that changed what this section is about.
    def step(paths, flags=None):
        def build():
            stage = stage_load.Stage()
            for path, payload in paths:
                stage.put(
                    stage_load.StagedFile(path, payload, _trailer(doc, payload, control_column))
                )
            return stage, dict(flags or {}, prefix=STAGE_PREFIX)

        return build

    first = STAGE_PREFIX + "2026-10-03.csv"
    resend = STAGE_PREFIX + "2026-10-03-resend.csv"
    ctl = _registered(doc)
    try:
        across = stage_load.replay_copies(
            ctl, doc, control_column,
            [step([(first, rows)]), step([(first, rows), (resend, rows)])],
        )
    finally:
        ctl.close()

    ctl = _registered(doc)
    try:
        overwritten = stage_load.replay_copies(
            ctl, doc, control_column,
            [step([(first, rows)]), step([(first, corrected)])],
        )
    finally:
        ctl.close()

    return {
        "model": True,
        "model_note": (
            "a local model of three documented COPY INTO behaviours and not a Snowflake"
            " run, because this repository has no Snowflake trust"
        ),
        "source_rows_in_one_day": declared["rows"],
        "declared_total": declared["total"],
        "control_column": control_column,
        "arms": arms,
        "arms_total": len(arms),
        "arms_passing": len([a for a in arms if a["verdict"] == "pass"]),
        "arms_no_op": len([a for a in arms if a["verdict"] == "no_op"]),
        "arms_breaking": len([a for a in arms if a["verdict"] == "break"]),
        "one_copy_variance": one_copy["variance"],
        "one_copy_rows_loaded": one_copy["rows_loaded"],
        "one_copy_duplicate_keys": one_copy["duplicate_keys"],
        "duplication_visibility": visibility,
        "second_name_across_two_copies": across,
        "overwritten_in_place_across_two_copies": overwritten,
    }


def _stage_no_trailer(rows):
    stage = stage_load.Stage()
    stage.put(stage_load.StagedFile(STAGE_PREFIX + "2026-10-03.csv", rows))
    return stage, stage_load.LoadMetadata(), {}


def snowflake_configuration_section():
    """The rules over the Snowflake configuration and the COPY statements.

    Nothing here deploys and nothing here reads a credential. terraform fmt and validate
    are run in a staging container and recorded in the README beside the command, and
    these rules read the files as text so they run on a clone with no terraform.
    """
    cfg = snowflake_rules.read_configuration(INFRA_DIR, SNOWFLAKE_SQL)
    rows = snowflake_defects.grade(cfg)
    cov = snowflake_defects.coverage(rows)
    return {
        "sql_files": len(cfg["sql"]),
        "audit_columns": len(cfg["audit_columns"]),
        "rules": len(snowflake_rules.RULES),
        "rules_reading_two_collections": sum(1 for _, n in snowflake_rules.RULES if n > 1),
        "findings_on_the_committed_configuration": len(snowflake_rules.findings(cfg)),
        "preview_resources_in_use": len(
            [r for r in snowflake_rules.PREVIEW_RESOURCES
             if any(b["type"] == r for b in cfg["blocks"])]
        ),
        "defects": len(rows),
        "defects_planted": sum(1 for r in rows if r["planted"]),
        "defects_refused": sum(1 for r in rows if r["refused"]),
        "defects_naming_the_expected_reason": sum(1 for r in rows if r["expected_detail_found"]),
        "defects_that_trip_a_second_rule": sum(1 for r in rows if r["also_tripped"]),
        "rules_with_full_collection_coverage": sum(
            1 for v in cov.values() if v["collections_covered"] >= v["collections_read"]
        ),
        "rules_whose_defects_all_fail_differently": sum(
            1 for v in cov.values() if v["distinct_details"] == v["defects"]
        ),
        "per_rule": [
            {"rule": k, "read": v["collections_read"], "covered": v["collections_covered"],
             "defects": v["defects"], "details": v["distinct_details"]}
            for k, v in sorted(cov.items())
        ],
    }


def document_date_section():
    """The capture date, who decides each copy of it, and what moving one costs.

    Three artifacts hold this date and before today nothing compared any two of them.
    The arms below are what measured that. Each one moves a single copy four months and
    puts the result to the coupling rule. Asking the whole suite would say nothing here,
    because the suite is what was already measured as blind to all three.
    """
    capture = json.loads(CAPTURE.read_text(encoding="utf-8"))
    probe = json.loads(PROBE.read_text(encoding="utf-8"))
    readme = README.read_text(encoding="utf-8")
    rows = doc_dates.grade(readme, probe, capture)
    return {
        "capture_date": doc_dates.capture_date(capture),
        "copies": len(doc_dates.SOURCES),
        "authority": doc_dates.SOURCES[0][0],
        "disagreements_on_the_committed_files": len(
            doc_dates.disagreements(readme, probe, capture)
        ),
        "arms": len(rows),
        "arms_planted": sum(1 for r in rows if r["planted"]),
        "arms_refused": sum(1 for r in rows if r["refused"]),
        "arms_naming_the_expected_reason": sum(1 for r in rows if r["expected_detail_found"]),
        "per_arm": [
            {"collection": r["collection"], "refused": r["refused"], "findings": r["findings"]}
            for r in rows
        ],
    }


def _price_rows():
    """The committed BLS capture, parsed. Never the network, for the usual reason."""
    return market.parse(json.loads(PRICE_CAPTURE.read_text(encoding="utf-8")))


def _cost_arm(label, price_rows, note, sales=None, counts=None, recipe=None):
    sales = generate.pos_sales() if sales is None else sales
    counts = generate.inventory_counts() if counts is None else counts
    recipe = generate.recipe_lines() if recipe is None else recipe
    invoices = generate.supplier_invoices()
    rows, unpriced = cost.build(
        sales, invoices, counts, recipe, generate.ITEMS, price_rows, market
    )
    suspects = cost.basis_suspects(rows)
    eggs = [r for r in rows if r["item_code"] == "EG-LRGE-15"]
    return {
        "arm": label,
        "note": note,
        "items": len(rows),
        "unpriced_menu_items": len(unpriced),
        "basis_suspects": len(suspects),
        "suspect_items": [s["item_code"] for s in suspects],
        "egg_price_gap_share": eggs[0]["price_gap_share"] if eggs else None,
        "widest_gap_share": max((abs(r["price_gap_share"]) for r in rows), default=None),
        "totals": cost.totals(rows),
    }


def _flatten_basis(price_rows):
    """Every per_invoice_unit forced to one, which is the conversion left out.

    This is the control for the whole price half. A staging model that carries the
    published price straight through produces exactly this, and it parses, runs and
    returns a number for every row.
    """
    out = []
    for row in dict_rows(price_rows):
        copy_of = dict(row)
        copy_of["per_invoice_unit"] = 1.0
        copy_of["price_per_invoice_unit"] = copy_of["published_price"]
        out.append(copy_of)
    return out


def dict_rows(rows):
    return [dict(r) for r in rows]


def cost_variance_section():
    """Theoretical against actual, and what the price half is actually measuring.

    Two things here are worth more than the variance figures and both are measured.

    The first is the basis control. Dropping the published unit conversion is one
    division and it moves one item's price gap from under one percent to about minus
    ninety two, and no range check anywhere in this repository fires, because both
    numbers are valid dollar amounts.

    The second is harder on the project. Four of the six standard costs agree with the
    published market price to within two percent, so for those four the price variance
    is measuring the generator's own price multiplier rather than a supplier's
    behaviour. The multiplier is drawn from 0.9 to 1.15, and all four measured gaps sit
    inside that band. That is a property of a synthetic corpus whose base prices sit on
    a retail average, and a reader who takes the figure as a procurement result has
    been misled by arithmetic that is correct.
    """
    price_rows = _price_rows()
    standard = cost.standard_costs(generate.ITEMS)

    agreement = []
    for code in sorted(standard):
        ref = market.latest_price(price_rows, code)["price_per_invoice_unit"]
        agreement.append(
            {
                "item_code": code,
                "standard_unit_cost": standard[code],
                "reference_unit_price": ref,
                "share_apart": round(abs(standard[code] - ref) / ref, 6),
            }
        )

    one_count = [r for r in generate.inventory_counts() if r["counted_at"].startswith(
        sorted({x["counted_at"] for x in generate.inventory_counts()})[0][:10])]

    arms = [
        _cost_arm("committed", price_rows,
                  "the capture and the generator as committed"),
        _cost_arm("basis_conversion_dropped", _flatten_basis(price_rows),
                  "every published unit treated as one invoice unit"),
        _cost_arm("one_inventory_count", price_rows,
                  "a single count date, so usage collapses to purchases",
                  counts=one_count),
        _cost_arm("menu_item_with_no_recipe", price_rows,
                  "a sold menu item the recipe seed does not cover",
                  recipe=[r for r in generate.recipe_lines()
                          if r["menu_item_id"] != "MENU-FRITTATA"]),
    ]

    rows, _ = cost.build(
        generate.pos_sales(), generate.supplier_invoices(), generate.inventory_counts(),
        generate.recipe_lines(), generate.ITEMS, price_rows, market,
    )
    waste_rows = cost.waste(rows)
    return {
        "price_series": len(market.SERIES),
        "price_rows_in_the_capture": len(price_rows),
        "months_covered": len(market.months_covered(price_rows)),
        "newest_month": "{}-{:02d}".format(*market.months_covered(price_rows)[-1]),
        "bases_needing_conversion": sum(
            1 for s in market.SERIES if s["per_invoice_unit"] != 1.0
        ),
        "basis_suspect_threshold": cost.BASIS_SUSPECT_SHARE,
        "standard_costs_within_two_percent_of_market": sum(
            1 for a in agreement if a["share_apart"] <= 0.02
        ),
        "generator_price_multiplier": [0.9, 1.15],
        "agreement": agreement,
        "arms": arms,
        "items_below_theoretical_usage": sum(1 for w in waste_rows if w["below_theoretical"]),
        "unaccounted_share_of_total_variance": round(
            abs(cost.totals(rows)["unaccounted"])
            / abs(cost.totals(rows)["total_variance"]), 6
        ),
        "per_item": [
            {
                "item_code": r["item_code"],
                "theoretical_cost": r["theoretical_cost"],
                "actual_cost": r["actual_cost"],
                "usage_variance": r["usage_variance"],
                "price_variance": r["price_variance"],
                "unaccounted": cost.reconcile_variance(r),
                "price_gap_share": r["price_gap_share"],
            }
            for r in rows
        ],
    }


def dbt_project_section():
    """The dbt project read as text and reconciled against the Snowflake configuration.

    dbt parse is run in a staging container and recorded in the README beside the
    command, the same way terraform validate is. These rules read the files as text so
    they run on a clone with no dbt installed, and the reconciliation is the half that
    parse cannot do, because parse grades a project against itself.
    """
    project = dbt_rules.read_project(DBT_DIR)
    cfg = snowflake_rules.read_configuration(INFRA_DIR, SNOWFLAKE_SQL)
    rows = dbt_defects.grade(project, cfg)
    cov = dbt_defects.coverage(rows)
    return {
        "models": len(project["models"]),
        "seeds": len(project["seeds"]),
        "macros": len(project["macros"]),
        "schema_files": len(project["schema_files"]),
        "source_tables": len(project["source_tables"]),
        "source_columns": sum(len(v) for v in project["source_tables"].values()),
        "model_schemas": len(set(project["declared_schemas"])),
        "rules": len(dbt_rules.RULES),
        "reconciliation_rules": len(dbt_rules.RECONCILIATION_RULES),
        "rules_reading_two_collections": sum(
            1 for _, n in dbt_rules.RULES if n > 1
        ),
        "findings_on_the_committed_project": len(dbt_rules.findings(project, cfg)),
        "defects": len(rows),
        "defects_planted": sum(1 for r in rows if r["planted"]),
        "defects_refused": sum(1 for r in rows if r["refused"]),
        "defects_naming_the_expected_reason": sum(
            1 for r in rows if r["expected_detail_found"]
        ),
        "defects_that_trip_a_second_rule": sum(1 for r in rows if r["also_tripped"]),
        "rules_with_full_collection_coverage": sum(
            1 for v in cov.values() if v["collections_covered"] >= v["collections_read"]
        ),
        "per_rule": [
            {"rule": k, "read": v["collections_read"], "covered": v["collections_covered"],
             "defects": v["defects"], "details": v["distinct_details"]}
            for k, v in sorted(cov.items())
        ],
    }



def _kg_arms(rows):
    """The three ways a pound to kilogram switch can reach a batch.

    Separated because they are caught by three different checks and collapsing them
    into one arm would report an average of a catch and a miss.
    """
    declared = []
    consistent = []
    partial = []
    for row in rows:
        money = row["extended_cost"]
        qty = round(row["quantity"] / KG_PER_LB, 4)
        price = round(money / qty, 4)

        honest = dict(row)
        honest["quantity"] = qty
        honest["unit_price"] = price
        honest["quantity_unit"] = "kg"
        declared.append(honest)

        silent = dict(row)
        silent["quantity"] = qty
        silent["unit_price"] = price
        consistent.append(silent)

        half = dict(row)
        half["quantity"] = qty
        partial.append(half)
    return declared, consistent, partial


def _drift_arm(label, doc, rows, baseline, note, unit_baseline=None, drifted=True):
    verdict = checks.grade_batch(doc, rows)
    findings = drift.grade_batch(doc, rows, baseline, unit_baseline)
    routed = quarantine.route(doc["source_id"], rows, verdict, findings)
    by_kind = {}
    for f in findings:
        by_kind[f.kind] = by_kind.get(f.kind, 0) + 1
    counts = routed.counts
    return {
        "arm": label,
        "rows": len(rows),
        "rows_out_of_range": verdict.counts["by_kind"].get("out_of_range", 0),
        "unpermitted_declared_unit": by_kind.get("unpermitted_declared_unit", 0),
        "declared_unit_change": by_kind.get("declared_unit_change", 0),
        "identity_break": by_kind.get("identity_break", 0),
        "identity_row_break": by_kind.get("identity_row_break", 0),
        "baseline_shift_groups": by_kind.get("baseline_shift", 0),
        "unbaselined_groups": by_kind.get("unbaselined_group", 0),
        "rows_landed": counts["rows_landed"],
        "rows_quarantined": counts["rows_quarantined"],
        "held": counts["held"],
        "verdict": counts["verdict"],
        "drifted": drifted,
        "caught_by_anything": bool(
            verdict.counts["by_kind"].get("out_of_range", 0)
            or by_kind.get("unpermitted_declared_unit", 0)
            or by_kind.get("declared_unit_change", 0)
            or by_kind.get("identity_break", 0)
            or by_kind.get("baseline_shift", 0)
        ),
        "note": note,
    }


def drift_quarantine_section(docs):
    """What each drift check catches, and the route each finding takes.

    The table is the deliverable rather than any one number. Every arm changes the
    quantity column by the factor a real unit switch moves it by and leaves the contract
    alone, so the bound stays where the review put it. What differs between the arms is
    how much else the supplier's extract changed with it, and that is what decides which
    check can see it.

    The baseline comes from the first half of the corpus and every arm is graded over
    the second half, so the trailing median is built from loads that were accepted and
    the arm is a load arriving after them. Building it from the same rows being graded
    would compare a batch against itself.
    """
    doc = docs["supplier_invoices"]
    rows = generate.supplier_invoices()
    days = sorted({r["invoiced_at"][:10] for r in rows})
    cut = days[len(days) // 2]
    earlier = [r for r in rows if r["invoiced_at"][:10] < cut]
    later = [r for r in rows if r["invoiced_at"][:10] >= cut]

    conn = control.open_control(":memory:")
    control.register_source(conn, doc, "contracts/supplier_invoices.yaml")
    medians = drift.group_medians(earlier, "unit_price", ["item_code"])
    control.write_baseline(conn, doc["source_id"], "unit_price", medians)
    baseline = control.read_baseline(conn, doc["source_id"], "unit_price")
    control.write_baseline(
        conn,
        doc["source_id"],
        "quantity",
        drift.group_medians(earlier, "quantity", ["item_code"]),
        drift.group_units(earlier, "quantity_unit", ["item_code"]),
    )
    unit_baseline = control.read_baseline(conn, doc["source_id"], "quantity")

    declared, consistent, partial = _kg_arms(later)
    loud = checks.relabel_unit(later, "quantity", OZ_PER_LB)
    egg_switch = []
    for row in later:
        copied = dict(row)
        if row["item_code"] == "EG-LRGE-15":
            copied["quantity_unit"] = "lb"
        egg_switch.append(copied)

    arms = [
        _drift_arm("no_drift", doc, later, baseline,
                   "the committed corpus, second half", unit_baseline, drifted=False),
        _drift_arm("eggs_switch_to_pounds", doc, egg_switch, baseline,
                   "one group changes to the other permitted unit", unit_baseline),
        _drift_arm("declared_kg", doc, declared, baseline,
                   "the unit field says kg, which the contract does not permit",
                   unit_baseline),
        _drift_arm("silent_kg_consistent", doc, consistent, baseline,
                   "quantity down, price up, money held, unit field stale", unit_baseline),
        _drift_arm("silent_kg_partial", doc, partial, baseline,
                   "only the quantity field moved, so the money stops reconciling",
                   unit_baseline),
        _drift_arm("ounces_second_half", doc, loud, baseline,
                   "the loud direction, partly caught by the range alone", unit_baseline),
        _drift_arm("silent_kg_cold_start", doc, consistent, {},
                   "the same silent batch against a source with no history", {}),
    ]

    cold = docs["cold_chain_readings"]
    cold_rows = generate.cold_chain_readings()
    celsius_rows = sum(1 for r in cold_rows if r["temperature_unit"] == "degC")
    cold_conn = control.open_control(":memory:")
    control.register_source(cold_conn, cold, "contracts/cold_chain_readings.yaml")
    control.write_baseline(
        cold_conn,
        cold["source_id"],
        "temperature",
        drift.group_medians(cold_rows, "temperature", ["truck_id"]),
        drift.group_units(cold_rows, "temperature_unit", ["truck_id"]),
    )
    cold_baseline = control.read_baseline(cold_conn, cold["source_id"], "temperature")
    switched = []
    for row in cold_rows:
        copied = dict(row)
        if row["truck_id"] == "TRK-404":
            copied["temperature_unit"] = "degF"
        switched.append(copied)
    cold_arms = [
        _drift_arm("cold_chain_as_generated", cold, cold_rows, {},
                   "two of five trucks report Celsius and both are permitted",
                   cold_baseline, drifted=False),
        _drift_arm("cold_chain_truck_relabels", cold, switched, {},
                   "one Celsius truck starts claiming Fahrenheit for the same readings",
                   cold_baseline),
    ]

    quantity_band = any(
        c.get("baseline_band")
        for c in doc["columns"]
        if isinstance(c, dict) and c["name"] == "quantity"
    )
    quantity_total = checks.control_total(doc, later, "quantity")

    every_arm = arms + cold_arms
    clean = [a for a in every_arm if not a["drifted"]]

    return {
        "baseline_loads": 1,
        "baseline_groups": len(medians),
        "baseline_built_from_rows": len(earlier),
        "arms_graded_over_rows": len(later),
        "arms": arms,
        # Counted over the arms that actually carry drift. The clean arm catching
        # nothing is the check working and folding it into a miss count would report a
        # pass as a failure.
        "drifted_arms": sum(1 for a in every_arm if a["drifted"]),
        "drifted_arms_caught_by_nothing": sum(
            1 for a in every_arm if a["drifted"] and not a["caught_by_anything"]
        ),
        "clean_arms": len(clean),
        "clean_arms_that_landed_every_row": sum(
            1 for a in clean if a["rows_landed"] == a["rows"]
        ),
        "policy_kinds": len(quarantine.POLICY),
        "policy_kinds_holding_the_batch": sum(
            1 for v in quarantine.POLICY.values() if v == quarantine.HOLD_BATCH
        ),
        "advisory_kinds": len(quarantine.ADVISORY),
        "unknown_kind_disposition": quarantine.disposition("a_kind_nothing_lists"),
        "a_band_is_declared_on_quantity": bool(quantity_band),
        "quantity_total_families": quantity_total["families"],
        "quantity_total_is_cross_family": quantity_total["cross_family"],
        "cold_chain": {
            "rows": len(cold_rows),
            "rows_reporting_celsius": celsius_rows,
            "temperature_family_is_additive": units.is_additive("degF"),
            "arms": cold_arms,
        },
    }


def onboarding_section():
    """The cost of adding the three sources, counts only.

    Imports the script rather than copying its arithmetic, because the script is what a
    reviewer runs by hand and two copies of this would disagree within a week. Wall
    times stay in that script's stdout and never reach this manifest, which is the
    2026-10-13 rule.
    """
    sys.path.insert(0, str(ROOT / "scripts"))
    import onboard_cost

    return onboard_cost.section(CONTRACT_DIR)

def _band_seeds():
    """The seed range the band was calibrated over, base included.

    A function rather than a comprehension at each site, because the two loops below have
    to walk the same seeds and the first draft of this file had one of them starting at
    zero.
    """
    return range(BAND_SEED_BASE, BAND_SEED_BASE + SEEDS_FOR_THE_BAND)


def _percentile(sorted_values, share):
    """The share times the count, floored, as an index.

    Written out because the convention is a choice and the choice moves the figure. The
    other reading, the share times the count less one, gives 0.9086 where this gives
    0.9101, and the README has published the second of those since 2026-12-06 with
    nothing saying which one produced it.
    """
    return sorted_values[int(share * len(sorted_values))]


def band_calibration_section(docs):
    """Re-derive the clean median ratio spread the band on unit_price was chosen from.

    The band is 0.7 to 1.4 and the contract comment says it was measured rather than
    judged. Until today the measurement existed only in that comment and in the README
    prose. A figure a document publishes about itself gets derived and never typed, and
    a write-up that quotes a band figure should not be the first thing to depend on it.

    The method is the one the band was chosen with. Sixty seeds, each one a fourteen day
    corpus split into two seven day halves, and the per item median ratio of the later
    half against the earlier one. A ratio per item per seed, so sixty seeds over six
    items is three hundred and sixty comparisons.

    Both columns are measured because the comparison is the finding. A band on the
    quantity is unavailable and the numbers are why, so publishing only the column that
    worked would hide the reason the other one was rejected.
    """
    doc = docs["supplier_invoices"]
    factors = {
        "lb_read_as_kg": round(1.0 / KG_PER_LB, 4),
        "kg_read_as_lb": round(KG_PER_LB, 4),
    }

    band = next(
        c["baseline_band"] for c in doc["columns"]
        if isinstance(c, dict) and c.get("baseline_band")
    )
    low, high = band
    banded_column = next(
        c["name"] for c in doc["columns"]
        if isinstance(c, dict) and c.get("baseline_band")
    )

    measured = ("unit_price", "quantity")
    # One corpus per seed, both columns off it. The first version looped the columns on
    # the outside and generated sixty fourteen day corpora twice, which made this the
    # slowest thing in the measurement and the measurement is run by twenty checks.
    per_column = {c: [] for c in measured}
    for seed in _band_seeds():
        rows = generate.supplier_invoices(days=14, seed=seed)
        days = sorted({r["invoiced_at"][:10] for r in rows})
        cut = days[len(days) // 2]
        earlier = [r for r in rows if r["invoiced_at"][:10] < cut]
        later = [r for r in rows if r["invoiced_at"][:10] >= cut]
        for column in measured:
            before = drift.group_medians(earlier, column, ["item_code"])
            after = drift.group_medians(later, column, ["item_code"])
            for key in sorted(before):
                if key not in after or not before[key]["median"]:
                    continue
                per_column[column].append(after[key]["median"] / before[key]["median"])

    columns = {}
    outside = {}
    for column in measured:
        ratios = sorted(per_column[column])
        columns[column] = {
            "comparisons": len(ratios),
            "min": round(ratios[0], 4),
            "p05": round(_percentile(ratios, 0.05), 4),
            "median": round(ratios[len(ratios) // 2], 4),
            "p95": round(_percentile(ratios, 0.95), 4),
            "max": round(ratios[-1], 4),
        }
        # Counted from the ratios already in hand. The first draft walked all sixty
        # seeds a second time to get this, which doubled the slowest section of the
        # measurement for a number the first pass could have returned.
        outside[column] = len([r for r in ratios if r < low or r > high])

    excludes = {}
    for column, stats in columns.items():
        # Whether the band excludes both unit confusion factors, which is the other
        # half of the choice. A band that fires on no clean load and also fires on no
        # unit switch is a band that does nothing.
        excludes[column] = all(
            factor < low or factor > high for factor in factors.values()
        ) and stats["min"] >= low and stats["max"] <= high

    return {
        "seeds": SEEDS_FOR_THE_BAND,
        "seed_base": BAND_SEED_BASE,
        "day_halves": 7,
        "band": list(band),
        "banded_column": banded_column,
        "unit_confusion_factors": factors,
        # The two percentile labels, in the manifest because they name the convention
        # the figures were taken under and because the printed header uses them.
        "percentile_labels": ["p05", "p95"],
        "per_column": columns,
        "clean_ratios_outside_the_band": outside,
        "band_is_available_for": sorted(k for k, v in excludes.items() if v),
        "band_is_unavailable_for": sorted(k for k, v in excludes.items() if not v),
    }


def report_model_section():
    """The Power BI rules and their planted defects, and the derived table allowlist.

    The report is the only tool in the chain with no validator worth the name. A visual
    bound to a field nothing defines renders a blank card in the same font as a real
    one, so every rule that grades it lives in this repository.
    """
    r = report_rules.read_report(REPORT_DIR)
    marts = report_rules.mart_columns(dbt_rules.read_project(DBT_DIR))
    warehouse = report_rules.warehouse_tables(
        snowflake_rules.read_configuration(INFRA_DIR)
    )
    allowed = sorted(warehouse)
    refusals = report_defects.refusals(r, marts)
    coverage = report_defects.coverage(r, marts)
    fields = report_rules.report_fields(r["report"])
    return {
        "rules": len(report_rules.RULES),
        "defects_planted": len(report_defects.DEFECTS),
        "defects_refused": len([row for row in refusals if row["refused"]]),
        "defects_naming_their_own_defect": len(
            [row for row in refusals if row["named_the_defect"]]
        ),
        "rules_without_a_defect_per_collection": [
            row["rule"] for row in coverage if not row["covered"]
        ],
        "findings_on_the_real_report": len(report_rules.findings(r, marts, allowed)),
        "tables": len(r["tables"]),
        "measures": len(r["measures"]),
        "relationships": len(r["relationships"]),
        "pages": len(r["report"]["pages"]),
        "visuals": len({(p, v) for p, v, _ in fields}),
        "field_bindings": len(fields),
        "warehouse_tables_allowed": allowed,
        "figures_mapped_from_the_python_half": len(report_rules.MEASURE_FOR_FIGURE),
    }


def connector_cost_section():
    """Billable executions a month per connector, and the item count that decides them.

    Executions re-derive from the workflow definitions. The rates do not and no run here
    has measured one, so the price per execution is declared with its meter and a flag
    saying nobody verified it. The flag is in the manifest beside the figures.
    """
    section = connector_cost.section(WORKFLOW_DIR)
    return section


def teardown_section():
    """What a destroy removes and the three groups it does not.

    Read rather than run, because there is no subscription here and because the useful
    half of a teardown is the part that stays behind.
    """
    cfg = snowflake_rules.read_configuration(INFRA_DIR)
    return teardown.section(cfg, control.SCHEMA, INFRA_DIR / "snowflake")


def build():
    docs, contracts = contract_section()
    manifest = {
        "measured_on": MEASURED_ON,
        "measured": [
            "contracts",
            "contract_rules",
            "planted_defects",
            "generators",
            "batch_checks",
            "unit_drift",
            "drift_quarantine",
            "band_calibration",
            "onboarding",
            "usda_catalogue",
            "control_table",
            "incremental_load",
            "watermark_source",
            "connector_arrivals",
            "stage_loads",
            "azure_configuration",
            "snowflake_configuration",
            "cost_variance",
            "dbt_project",
            "report_model",
            "connector_cost",
            "teardown",
            "document_dates",
        ],
        "contracts": contracts,
        "contract_rules": rule_section(),
        "planted_defects": defect_section(docs),
        "generators": generator_section(),
        "batch_checks": batch_section(docs),
        "unit_drift": unit_drift_section(docs),
        "drift_quarantine": drift_quarantine_section(docs),
        "band_calibration": band_calibration_section(docs),
        "onboarding": onboarding_section(),
        "usda_catalogue": catalogue_section(),
        "control_table": control_section(docs),
        "incremental_load": incremental_load_section(docs),
        "watermark_source": watermark_source_section(docs),
        "connector_arrivals": connector_arrival_section(docs),
        "stage_loads": stage_load_section(docs),
        "azure_configuration": azure_configuration_section(),
        "snowflake_configuration": snowflake_configuration_section(),
        "cost_variance": cost_variance_section(),
        "dbt_project": dbt_project_section(),
        "report_model": report_model_section(),
        "connector_cost": connector_cost_section(),
        "teardown": teardown_section(),
        "document_dates": document_date_section(),
    }
    return manifest


def _is_untracked(path):
    try:
        out = subprocess.run(
            ["git", "status", "--porcelain", "--", str(path)],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            check=False,
        ).stdout
    except OSError:
        return False
    return out.startswith("??")


def write(manifest, out=None):
    if out is not None:
        target = Path(out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(manifest, indent=1, sort_keys=True), encoding="utf-8")
        return [target]

    dated = ROOT / "measurements" / "{}.json".format(MEASURED_ON)
    if dated.exists():
        existing = json.loads(dated.read_text(encoding="utf-8"))
        if existing.get("measured_on") != MEASURED_ON:
            raise SystemExit(
                "{} already holds measured_on {} and this run is {}".format(
                    dated.name, existing.get("measured_on"), MEASURED_ON
                )
            )
        if _is_untracked(dated):
            raise SystemExit(
                "{} is untracked, so it is the only copy of an earlier run."
                " Commit it or pass --out.".format(dated.name)
            )
    latest = ROOT / "measurements" / "latest.json"
    body = json.dumps(manifest, indent=1, sort_keys=True)
    dated.parent.mkdir(parents=True, exist_ok=True)
    dated.write_text(body, encoding="utf-8")
    latest.write_text(body, encoding="utf-8")
    return [dated, latest]


def report_lines(m):
    """Every line the script prints, built from the manifest and nothing else.

    This exists as a separate function because printing used to be the only part of this
    script nothing graded. A mutation pass left eighteen survivors and most of them were
    in here, since the only check on the output grepped two numbers out of it. Returning
    the lines lets a check compare the whole block against the manifest.
    """
    c = m["contracts"]
    d = m["planted_defects"]
    r = m["contract_rules"]
    g = m["generators"]
    u = m["usda_catalogue"]
    ct = m["control_table"]
    il = m["incremental_load"]
    ws = m["watermark_source"]
    az = m["azure_configuration"]
    ca = m["connector_arrivals"]

    lines = [
        "contracts {} columns {} findings {}".format(
            c["contracts"], c["total_columns"], c["total_findings"]
        ),
        "rules {} of which {} read two collections, {} fully covered".format(
            r["rules"], r["rules_reading_two_collections"], r["rules_with_full_collection_coverage"]
        ),
        "planted defects {} of {} pairs, {} refused, {} with the expected detail".format(
            d["planted"], d["pairs"], d["refused"], d["expected_detail_found"]
        ),
        "generated rows sales {} invoices {} counts {} recipe {}".format(
            g["pos_sales_rows"], g["supplier_invoice_rows"], g["inventory_count_rows"],
            g["recipe_lines"],
        ),
        "unit drift arms",
        "  arm                  factor     rows  caught  share   control total ratio",
    ]
    for arm in m["unit_drift"]["arms"]:
        lines.append("  {:<20} {:>7} {:>7} {:>7} {:>7} {:>21}".format(
            arm["arm"], arm["factor"], arm["rows"], arm["rows_caught_by_range"],
            arm["share_caught"], arm["control_total_ratio"]))

    lines.append("incremental load, {} rows in the source, tolerance {}".format(
        il["source_rows"], il["tolerance"]))
    lines.append("  arm                        arrived  landed  rowvar     on arrival  after quarantine")
    for arm in il["arms"]:
        lines.append("  {:<26} {:>7} {:>7} {:>6} {:>14} {:>17}".format(
            arm["arm"], arm["rows_arrived"], arm["rows_landed"], arm["row_count_variance"],
            arm["variance_on_arrival"], arm["variance_after_quarantine"]))
    pair = il["closest_quantity_pair"]
    lines.append("  closest quantity pair rows {} and {}, gap {}".format(
        pair["lost_index"], pair["duplicated_index"], pair["gap"]))
    lines.append("  source and loader totals agree exactly {}".format(
        il["source_and_loader_totals_agree_exactly"]))
    for label, row in sorted(il["late_arrival_race"].items()):
        lines.append("  a row arriving mid load {:<18} {:<6} rowvar {:>3} variance {}".format(
            label, row["verdict"], row["row_count_variance"], row["variance_on_arrival"]))

    lines.append("watermark source over {} runs per setting".format(ws["runs_per_setting"]))
    lines.append("  source             watermark   gate   ever landed  lost for good")
    for row in ws["results"]:
        if "watermark_from" not in row:
            lines.append("  {:<18} rows {} distinct stamps {} at the newest {}".format(
                row["source_id"], row["rows"], row["distinct_watermark_values"],
                row["rows_at_the_newest_watermark"]))
            continue
        lines.append("  {:<18} {:<11} {:<6} {:>11} {:>14}".format(
            row["source_id"], row["watermark_from"], str(row["reconciliation_gate"]),
            row["rows_ever_landed"], row["rows_lost_for_good"]))

    lines.append("catalogue rows {} titles {} periods with a second publish {} corrections {}".format(
        u["capture_rows"], u["distinct_titles"],
        u["periods_carrying_more_than_one_publish"], u["corrections"]))
    lines.append("price rows status {}".format(u["price_rows_status"]))
    lines.append("control table sources {} loads {} variance {}".format(
        ct["sources_registered"], ct["loads_audited"], ct["reconciliation_variance"]))
    lines.append(
        "azure configuration {} files {} blocks {} activities, {} findings".format(
            az["tf_files"], az["blocks"], az["pipeline_activities"],
            az["findings_on_the_committed_configuration"]
        )
    )
    lines.append(
        "azure rules {} of which {} read two collections, {} fully covered".format(
            az["rules"], az["rules_reading_two_collections"],
            az["rules_with_full_collection_coverage"]
        )
    )
    lines.append(
        "azure defects {} planted {} refused {} naming the reason, {} trip a second rule".format(
            az["defects"], az["defects_refused"], az["defects_naming_the_expected_reason"],
            az["defects_that_trip_a_second_rule"]
        )
    )
    dd = m["document_dates"]
    lines.append(
        "capture date {} held in {} places, {} disagree, {} of {} moves refused".format(
            dd["capture_date"], dd["copies"],
            dd["disagreements_on_the_committed_files"], dd["arms_refused"], dd["arms"]
        )
    )
    lines.append(
        "connector arrivals, {} invoice rows and {} order rows, pages of {}".format(
            ca["invoice_rows"], ca["order_rows"], ca["page_size"]
        )
    )
    lines.append(
        "  arm                            scope        arr land decl rowvar"
        "     variance recon verdict"
    )
    for arm in ca["arms"]:
        lines.append(
            "  {:<30} {:<12} {:>3} {:>4} {:>4} {:>6} {:>12} {:>5} {}".format(
                arm["arm"], arm["declaration_scope"], arm["rows_arrived"],
                arm["rows_landed"], str(arm["declared_rows"]),
                str(arm["row_count_variance"]), str(arm["variance_on_arrival"]),
                str(arm["reconciled"]), arm["verdict"],
            )
        )
    for refusal in ca["reader_refusals"]:
        lines.append(
            "  {:<30} refused by the reader {}".format(
                refusal["arm"], refusal["refused_by_reader"]
            )
        )
    lines.append(
        "  {} arms, reconciliation caught {}, missed {}, of which {} were flagged"
        " by the key check".format(
            ca["arms_total"], ca["arms_reconciliation_caught"],
            ca["arms_reconciliation_missed"],
            ca["arms_missed_but_flagged_by_key_check"],
        )
    )

    sl = m["stage_loads"]
    sf = m["snowflake_configuration"]
    lines.append(
        "stage loads, a model of COPY INTO and not a Snowflake run, {} rows in a day"
        " declaring {}".format(sl["source_rows_in_one_day"], sl["declared_total"])
    )
    lines.append(
        "  arm                          on_error         load skip fail parsed loaded"
        "    variance dupk verdict"
    )
    for arm in sl["arms"]:
        lines.append(
            "  {:<28} {:<16} {:>4} {:>4} {:>4} {:>6} {:>6} {:>11} {:>4} {}".format(
                arm["arm"], arm["on_error"], arm["files_loaded"], arm["files_skipped"],
                arm["files_failed"], arm["rows_parsed"], arm["rows_loaded"],
                "none" if arm["variance"] is None else arm["variance"],
                arm["duplicate_keys"], arm["verdict"],
            )
        )
    lines.append(
        "  {} arms, {} pass, {} no_op, {} break".format(
            sl["arms_total"], sl["arms_passing"], sl["arms_no_op"], sl["arms_breaking"]
        )
    )
    across = sl["second_name_across_two_copies"]
    over = sl["overwritten_in_place_across_two_copies"]
    lines.append(
        "  one COPY carrying the resend too: {} rows loaded, variance {}, {} duplicate"
        " keys".format(
            sl["one_copy_rows_loaded"], sl["one_copy_variance"], sl["one_copy_duplicate_keys"]
        )
    )
    lines.append(
        "  the resend on a later COPY: {} copies, {} rows audited, absolute variance {},"
        " {} audit rows breaking".format(
            across["copies"], across["audited_rows_loaded"],
            across["audited_absolute_variance"], across["audit_rows_reporting_a_break"],
        )
    )
    lines.append(
        "  and the target holds {} rows over {} distinct keys".format(
            across["rows_in_target"], across["distinct_keys_in_target"]
        )
    )
    lines.append(
        "  a file overwritten in place: {} rows audited over {} distinct keys, {} audit"
        " rows breaking".format(
            over["audited_rows_loaded"], over["distinct_keys_in_target"],
            over["audit_rows_reporting_a_break"],
        )
    )
    lines.append(
        "snowflake rules {} of which {} read two collections, {} fully covered, {}"
        " findings on the committed configuration".format(
            sf["rules"], sf["rules_reading_two_collections"],
            sf["rules_with_full_collection_coverage"],
            sf["findings_on_the_committed_configuration"],
        )
    )
    lines.append(
        "snowflake defects {} of which {} planted {} refused {} naming the reason, {}"
        " trip a second rule".format(
            sf["defects"], sf["defects_planted"], sf["defects_refused"],
            sf["defects_naming_the_expected_reason"],
            sf["defects_that_trip_a_second_rule"],
        )
    )
    cv = m["cost_variance"]
    lines.append(
        "market series {} rows {} months {} newest {}, bases needing conversion {}".format(
            cv["price_series"], cv["price_rows_in_the_capture"], cv["months_covered"],
            cv["newest_month"], cv["bases_needing_conversion"],
        )
    )
    lines.append(
        "standard costs within two percent of market {} of {}".format(
            cv["standard_costs_within_two_percent_of_market"], len(cv["agreement"]),
        )
    )
    lines.append("  item         standard  reference  share apart")
    for a in cv["agreement"]:
        lines.append("  {:<12} {:>8} {:>10} {:>12}".format(
            a["item_code"], a["standard_unit_cost"], a["reference_unit_price"],
            a["share_apart"]))
    lines.append("cost variance arms")
    lines.append("  arm                        suspects  unpriced  egg gap   theoretical     actual    usage var    price var  unaccounted")
    for arm in cv["arms"]:
        tt = arm["totals"]
        lines.append("  {:<26} {:>8} {:>9} {:>8} {:>13} {:>10} {:>12} {:>12} {:>12}".format(
            arm["arm"], arm["basis_suspects"], arm["unpriced_menu_items"],
            arm["egg_price_gap_share"], tt["theoretical_cost"], tt["actual_cost"],
            tt["usage_variance"], tt["price_variance"], tt["unaccounted"]))
    lines.append("  items below theoretical usage {}, unaccounted share of total {}".format(
        cv["items_below_theoretical_usage"], cv["unaccounted_share_of_total_variance"]))

    db = m["dbt_project"]
    lines.append(
        "dbt models {} seeds {} source tables {} source columns {} model schemas {}".format(
            db["models"], db["seeds"], db["source_tables"], db["source_columns"],
            db["model_schemas"],
        )
    )
    lines.append(
        "dbt rules {} of which {} reconcile against the warehouse, {} fully covered,"
        " {} findings".format(
            db["rules"], db["reconciliation_rules"],
            db["rules_with_full_collection_coverage"],
            db["findings_on_the_committed_project"],
        )
    )
    lines.append(
        "dbt defects {} of which {} planted {} refused {} naming the reason, {}"
        " trip a second rule".format(
            db["defects"], db["defects_planted"], db["defects_refused"],
            db["defects_naming_the_expected_reason"],
            db["defects_that_trip_a_second_rule"],
        )
    )
    dq = m["drift_quarantine"]
    lines.append(
        "drift baseline from {} rows over {} groups, arms graded over {} rows".format(
            dq["baseline_built_from_rows"], dq["baseline_groups"],
            dq["arms_graded_over_rows"],
        )
    )
    lines.append("drift arms")
    lines.append(
        "  arm                         rows  range  unperm  change  ident   base"
        "  landed   quar   held"
    )
    for arm in dq["arms"] + dq["cold_chain"]["arms"]:
        lines.append(
            "  {:<26} {:>5} {:>6} {:>7} {:>7} {:>6} {:>6} {:>7} {:>6} {:>6}".format(
                arm["arm"], arm["rows"], arm["rows_out_of_range"],
                arm["unpermitted_declared_unit"], arm["declared_unit_change"],
                arm["identity_break"], arm["baseline_shift_groups"],
                arm["rows_landed"], arm["rows_quarantined"], str(arm["held"]).lower(),
            )
        )
    lines.append(
        "  drifted arms {}, caught by nothing {}, clean arms {} of which {} landed"
        " every row".format(
            dq["drifted_arms"], dq["drifted_arms_caught_by_nothing"],
            dq["clean_arms"], dq["clean_arms_that_landed_every_row"],
        )
    )
    lines.append(
        "quarantine policy {} kinds of which {} hold the batch, {} advisory, an"
        " unlisted kind holds the batch {}".format(
            dq["policy_kinds"], dq["policy_kinds_holding_the_batch"],
            dq["advisory_kinds"],
            str(dq["unknown_kind_disposition"] == quarantine.HOLD_BATCH).lower(),
        )
    )
    lines.append(
        "invoice quantity total spans families {}, cross family {}".format(
            ", ".join(dq["quantity_total_families"]),
            str(dq["quantity_total_is_cross_family"]).lower(),
        )
    )
    lines.append(
        "cold chain {} rows of which {} report celsius, temperature additive {}".format(
            dq["cold_chain"]["rows"], dq["cold_chain"]["rows_reporting_celsius"],
            str(dq["cold_chain"]["temperature_family_is_additive"]).lower(),
        )
    )

    ob = m["onboarding"]
    lines.append(
        "onboarding {} sources, {} configuration only, {} needed a module change".format(
            ob["sources_onboarded"], ob["configuration_only"],
            ob["needed_a_module_change"],
        )
    )
    lines.append("  source                 yaml  cols  modules  refused before")
    for row in ob["per_source"]:
        lines.append("  {:<22} {:>4} {:>5} {:>8} {:>15}".format(
            row["source_id"], row["yaml_lines"], row["columns_declared"],
            row["modules_changed"], row["findings_against_the_earlier_unit_table"]))

    bc = m["band_calibration"]
    lines.append(
        "band calibration {} seeds, {} day halves, band {} to {} on {}".format(
            bc["seeds"], bc["day_halves"], bc["band"][0], bc["band"][1],
            bc["banded_column"],
        )
    )
    lines.append("  column           comparisons      min      p05   median      p95      max  outside")
    for name in sorted(bc["per_column"]):
        col = bc["per_column"][name]
        lines.append("  {:<14} {:>12} {:>8} {:>8} {:>8} {:>8} {:>8} {:>8}".format(
            name, col["comparisons"], col["min"], col["p05"], col["median"],
            col["p95"], col["max"], bc["clean_ratios_outside_the_band"][name]))
    lines.append(
        "  unit confusion factors {} and {}, band available for {}, unavailable for"
        " {}".format(
            bc["unit_confusion_factors"]["lb_read_as_kg"],
            bc["unit_confusion_factors"]["kg_read_as_lb"],
            ", ".join(bc["band_is_available_for"]) or "nothing",
            ", ".join(bc["band_is_unavailable_for"]) or "nothing",
        )
    )

    rm = m["report_model"]
    lines.append(
        "report model {} tables {} measures {} relationships, {} pages {} visuals {}"
        " field bindings".format(
            rm["tables"], rm["measures"], rm["relationships"], rm["pages"],
            rm["visuals"], rm["field_bindings"],
        )
    )
    lines.append(
        "report rules {} with {} defects planted, {} refused, {} naming the reason,"
        " {} findings on the real report".format(
            rm["rules"], rm["defects_planted"], rm["defects_refused"],
            rm["defects_naming_their_own_defect"], rm["findings_on_the_real_report"],
        )
    )
    lines.append(
        "  warehouse tables the model may import {}, figures mapped from the python"
        " half {}".format(
            len(rm["warehouse_tables_allowed"]),
            rm["figures_mapped_from_the_python_half"],
        )
    )

    cc = m["connector_cost"]
    lines.append(
        "connector cost {} workflows of which {} bill per item, rates verified"
        " {}".format(
            cc["workflows"], cc["workflows_with_a_loop"],
            str(cc["rates_verified"]).lower(),
        )
    )
    lines.append(
        "  workflow                   trigger                   idle  runs/mo"
        "   fixed  per item   at 1   at 10   at 50"
    )
    for row in cc["per_workflow"]:
        totals = row["executions_per_month_total_at"]
        def total(key):
            return "none" if totals[key] is None else totals[key]
        lines.append(
            "  {:<26} {:<24} {:>6} {:>8} {:>7} {:>9} {:>6} {:>7} {:>7}".format(
                row["workflow"], row["trigger_type"],
                str(row["bills_when_idle"]).lower(),
                "none" if row["runs_per_month"] is None else row["runs_per_month"],
                sum(row["fixed_per_run"].values()),
                sum(row["per_item_per_run"].values()),
                total("1"), total("10"), total("50"),
            )
        )
    for pair in cc["crossovers"]:
        lines.append(
            "  {} against {}, cheaper at one item {}, equal at {}, order reverses"
            " at {}".format(
                pair["left"], pair["right"], pair["cheaper_at_one_item"],
                ", ".join(str(n) for n in pair["items_where_they_are_equal"]) or "nothing",
                pair["items_where_the_order_reverses"]
                if pair["items_where_the_order_reverses"] is not None else "nothing",
            )
        )

    td = m["teardown"]
    lines.append(
        "teardown {} resources of which {} hold data, {} protected by a lifecycle"
        " block, {} rest on somebody's consent".format(
            td["resources"], td["data_bearing"], td["protected_by_a_lifecycle_block"],
            td["consent_behind_them"],
        )
    )
    lines.append(
        "  created by sql only {}, local control model only {}, deliberately local"
        " {}".format(
            ", ".join(td["created_by_sql_only"]) or "nothing",
            ", ".join(td["local_control_only"]) or "nothing",
            ", ".join(td["declared_local_only"]) or "nothing",
        )
    )
    for item in td["detail"]:
        lines.append("  {:<11} {}".format(item["severity"], item["detail"]))
    return lines


def report(m):
    for line in report_lines(m):
        print(line)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", help="write the manifest here instead of measurements/")
    args = ap.parse_args(argv)
    manifest = build()
    report(manifest)
    written = write(manifest, args.out)
    print("wrote {}".format(" and ".join(p.name for p in written)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
