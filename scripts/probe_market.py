"""Live probe of the BLS average price series. Refreshes the committed capture.

Same split as scripts/probe_usda.py and for the same reason. This script touches the
network and nothing else here does. What it writes is a frozen capture under fixtures
that every check reads, and a manifest that states its own date and says it does not
re-derive.

    python scripts/probe_market.py
    python scripts/probe_market.py --no-write

The quota is the thing to know before running it. publicAPI/v1 takes no registration
and its daily allowance is counted per address, so a machine that has already spent it
gets a REQUEST_SUCCEEDED carrying no series at all rather than an error. ingest/market
raises on that shape instead of landing nothing, and this script reports the raise.
"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ingest import generate, market, usda  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--startyear", type=int, default=2026)
    ap.add_argument("--endyear", type=int, default=2026)
    ap.add_argument("--no-write", action="store_true")
    args = ap.parse_args(argv)

    payload = market.fetch(args.startyear, args.endyear)
    rows = market.parse(payload)
    item_codes = [code for code, _, _, _ in generate.ITEMS]
    missing = market.missing_items(rows, item_codes)

    # The USDA refusal is re-probed here rather than inferred from the 11-26 note,
    # because the whole reason this file exists is that endpoint saying no.
    price_rows = usda.PRICE_ROWS_NEED_A_KEY["url"]
    import urllib.error
    import urllib.request

    try:
        urllib.request.urlopen(
            urllib.request.Request(price_rows, headers={"User-Agent": "probe"}), timeout=25
        )
        usda_status = 200
    except urllib.error.HTTPError as err:
        usda_status = err.code
    except Exception as err:  # noqa: BLE001
        usda_status = type(err).__name__

    months = market.months_covered(rows)
    manifest = {
        "reproducible": False,
        "why_not_reproducible": (
            "BLS revises and extends these series every month, so the row count and the"
            " newest month are a property of the date the capture was taken"
        ),
        # There is no captured_on here and that is deliberate. The payload carries no
        # date of its own, so a captured_on would be a date somebody typed. The newest
        # month is in the data and it is what identifies which capture this is.
        "capture_identified_by": "newest_month",
        "series_requested": len(market.series_ids()),
        "series_answered": len({r["series_id"] for r in rows}),
        "rows": len(rows),
        "months_covered": len(months),
        "newest_month": "{}-{:02d}".format(*months[-1]) if months else None,
        "items_with_no_price": missing,
        "bases_needing_conversion": sum(
            1 for s in market.SERIES if s["per_invoice_unit"] != 1.0
        ),
        "usda_price_rows_status": usda_status,
    }

    print("series requested {} answered {} rows {}".format(
        manifest["series_requested"], manifest["series_answered"], manifest["rows"]))
    print("months {} newest {}".format(manifest["months_covered"], manifest["newest_month"]))
    print("items with no price {}".format(missing or "none"))
    print("bases needing conversion {}".format(manifest["bases_needing_conversion"]))
    print("usda v1.2 price rows status {}".format(usda_status))
    print("item        series         published  unit   per invoice unit")
    for s in market.SERIES:
        newest = market.latest_price(rows, s["item_code"])
        print("{:<11} {:<14} {:>9} {:<6} {:>16}".format(
            s["item_code"], s["series_id"], newest["published_price"],
            s["published_unit"], newest["price_per_invoice_unit"]))

    if args.no_write:
        return 0
    cap = ROOT / "fixtures" / "bls-average-prices.json"
    cap.write_text(json.dumps(payload, indent=1, sort_keys=True), encoding="utf-8")
    man = ROOT / "measurements" / "bls-probe.json"
    man.write_text(json.dumps(manifest, indent=1, sort_keys=True), encoding="utf-8")
    print("wrote {} and {}".format(cap.name, man.name))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
