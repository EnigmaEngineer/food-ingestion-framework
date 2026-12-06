"""Live probe of the USDA Market News service. Refreshes the committed capture.

This is the only script here that touches the network, and it is separate from
scripts/measure.py on purpose. Its answers change every time the service publishes
something, so they cannot be re-derived on another day and they do not belong in a
manifest of counts beside figures that do.

What it writes is therefore two different kinds of file. The capture under fixtures is
frozen evidence and every check in this repository reads it instead of the network. The
probe manifest records what the service answered at a named date and says so in its own
fields.

    python scripts/probe_usda.py
    python scripts/probe_usda.py --capture-window 7 --no-write
"""

import argparse
import json
import sys
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ingest import config, doc_dates, usda  # noqa: E402

WINDOWS = (None, 1, 2, 7, 30)
ROOT = Path(__file__).resolve().parents[1]


def probe_windows(opener=None):
    out = []
    for window in WINDOWS:
        url = usda.published_reports_url(window)
        payload = usda.fetch(url, opener=opener)
        rows = usda.parse_catalogue(payload)
        out.append(
            {
                "window": "current_date" if window is None else window,
                "reports": len(rows),
                "declared": payload.get("numberOfReports"),
                "distinct_ids": len({r["id"] for r in rows}),
                "distinct_titles": len({r["reportTitle"] for r in rows}),
                "corrections": len(usda.corrections(rows)),
            }
        )
    return out


def probe_price_rows(opener=None):
    """Confirm the row endpoint still refuses an unauthenticated caller.

    A probe that reports a refusal reads the same whether the service refused or the
    call never happened, so the status code is recorded and so is whether this process
    held a key at all.
    """
    url = usda.BASE + "/v1.2/reports"
    try:
        usda.fetch(url, opener=opener)
    except urllib.error.HTTPError as err:
        return {"url": url, "status": err.code, "key_present": config.have_market_api_key()}
    except Exception as err:  # noqa: BLE001
        return {"url": url, "status": type(err).__name__, "key_present": config.have_market_api_key()}
    return {"url": url, "status": 200, "key_present": config.have_market_api_key()}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--capture-window", type=int, default=7)
    # Not required and not the authority. The capture states its own date and this
    # argument is a cross check on it, so a run that types the wrong day is refused
    # rather than publishing a capture attributed to a date the service never said.
    ap.add_argument("--measured-on", help="optional cross check on the capture's own date")
    ap.add_argument("--no-write", action="store_true")
    # Writes the window counts and never the capture. A re-probe that replaces the
    # capture moves every window figure the README derives from it, and the whole point
    # of reading these windows again is to show that they move. So a reading taken to
    # be compared against the committed one goes into its own dated manifest and leaves
    # the capture where it is.
    ap.add_argument("--windows-only", action="store_true",
                    help="write a dated window manifest and leave the capture alone")
    args = ap.parse_args(argv)

    windows = probe_windows()
    price = probe_price_rows()

    if args.windows_only:
        if args.measured_on is None:
            print("--windows-only needs --measured-on, because this manifest carries no"
                  " payload that states its own date", file=sys.stderr)
            return 1
        print("window        reports  declared  ids  titles  corrections")
        for w in windows:
            print(
                "{:<12} {:>8} {:>9} {:>4} {:>7} {:>12}".format(
                    str(w["window"]), w["reports"], w["declared"], w["distinct_ids"],
                    w["distinct_titles"], w["corrections"],
                )
            )
        out = {
            "measured_on": args.measured_on,
            "reproducible": False,
            "why_not_reproducible": (
                "the service publishes new reports every day, so these counts are a"
                " property of the date they were taken"
            ),
            "capture_replaced": False,
            "windows": windows,
            "price_rows": price,
        }
        if args.no_write:
            return 0
        path = ROOT / "measurements" / "usda-windows-{}.json".format(args.measured_on)
        path.write_text(json.dumps(out, indent=1, sort_keys=True), encoding="utf-8")
        print("wrote {}".format(path.name))
        return 0

    capture_url = usda.published_reports_url(args.capture_window)
    payload = usda.fetch(capture_url)
    rows = usda.parse_catalogue(payload)

    captured_on = doc_dates.capture_date(payload)
    complaint = doc_dates.cross_check(captured_on, args.measured_on)
    if complaint is not None:
        print(complaint, file=sys.stderr)
        return 1

    manifest = {
        "captured_on": captured_on,
        "reproducible": False,
        "why_not_reproducible": (
            "the service publishes new reports every day, so these counts are a"
            " property of the date they were taken"
        ),
        "capture_window_days": args.capture_window,
        "capture_reports": len(rows),
        "windows": windows,
        "price_rows": price,
    }

    print("window        reports  declared  ids  titles  corrections")
    for w in windows:
        print(
            "{:<12} {:>8} {:>9} {:>4} {:>7} {:>12}".format(
                str(w["window"]), w["reports"], w["declared"], w["distinct_ids"],
                w["distinct_titles"], w["corrections"],
            )
        )
    print("price rows status {} with key_present {}".format(price["status"], price["key_present"]))

    if args.no_write:
        return 0
    cap = ROOT / "fixtures" / "usda-published-{}.json".format(args.capture_window)
    cap.write_text(json.dumps(payload, indent=1, sort_keys=True), encoding="utf-8")
    man = ROOT / "measurements" / "usda-probe.json"
    man.write_text(json.dumps(manifest, indent=1, sort_keys=True), encoding="utf-8")
    print("wrote {} and {}".format(cap.name, man.name))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
