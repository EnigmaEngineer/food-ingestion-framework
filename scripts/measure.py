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

from ingest import checks, contract, control, defects, generate, usda  # noqa: E402

MEASURED_ON = "2026-11-26"

CONTRACT_DIR = ROOT / "contracts"
CAPTURE = ROOT / "fixtures" / "usda-published-7.json"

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
    planted = refused = detail = multi = 0
    unplantable = []
    total = 0
    for source_id, doc in sorted(docs.items()):
        for row in defects.grade_defects(doc):
            total += 1
            if not row["planted"]:
                unplantable.append(
                    {"source_id": source_id, "rule": row["rule"], "defect": row["defect"]}
                )
                continue
            planted += 1
            refused += 1 if row["refused"] else 0
            detail += 1 if row["expected_detail_found"] else 0
            multi += 1 if row["also_tripped"] else 0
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
        "periods_carrying_more_than_one_publish": sum(1 for v in periods.values() if v > 1),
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
            "usda_catalogue",
            "control_table",
        ],
        "contracts": contracts,
        "contract_rules": rule_section(),
        "planted_defects": defect_section(docs),
        "generators": generator_section(),
        "batch_checks": batch_section(docs),
        "unit_drift": unit_drift_section(docs),
        "usda_catalogue": catalogue_section(),
        "control_table": control_section(docs),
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


def report(m):
    c = m["contracts"]
    d = m["planted_defects"]
    r = m["contract_rules"]
    g = m["generators"]
    u = m["usda_catalogue"]
    print("contracts {} columns {} findings {}".format(
        c["contracts"], sum(x["columns"] for x in c["per_contract"]), c["total_findings"]))
    print("rules {} of which {} read two collections, {} fully covered".format(
        r["rules"], r["rules_reading_two_collections"], r["rules_with_full_collection_coverage"]))
    print("planted defects {} of {} pairs, {} refused, {} with the expected detail".format(
        d["planted"], d["pairs"], d["refused"], d["expected_detail_found"]))
    print("generated rows sales {} invoices {} counts {} recipe {}".format(
        g["pos_sales_rows"], g["supplier_invoice_rows"], g["inventory_count_rows"], g["recipe_lines"]))
    print("unit drift arms")
    print("  arm                  factor     rows  caught  share   control total ratio")
    for arm in m["unit_drift"]["arms"]:
        print("  {:<20} {:>7} {:>7} {:>7} {:>7} {:>21}".format(
            arm["arm"], arm["factor"], arm["rows"], arm["rows_caught_by_range"],
            arm["share_caught"], arm["control_total_ratio"]))
    print("catalogue rows {} titles {} periods with a second publish {} corrections {}".format(
        u["capture_rows"], u["distinct_titles"],
        u["periods_carrying_more_than_one_publish"], u["corrections"]))
    print("price rows status {}".format(u["price_rows_status"]))
    ct = m["control_table"]
    print("control table sources {} loads {} variance {}".format(
        ct["sources_registered"], ct["loads_audited"], ct["reconciliation_variance"]))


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
