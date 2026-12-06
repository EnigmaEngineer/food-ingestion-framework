"""Write the two dbt seeds from ingest/generate.py.

The recipe and the standard costs are configuration rather than a landed source, so in
dbt they are seeds. Typing them into CSV would put the same numbers in two places and
the tests would still pass while the two drifted, which is the shape of the 2026-11-25
decision about a figure a document and a manifest share. So the CSVs are generated from
the module that already holds them and tests/test_dbt_seeds.py refuses a seed that does
not match what the generator says today.

    python scripts/build_seeds.py
    python scripts/build_seeds.py --check
"""

import argparse
import csv
import io
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ingest import generate  # noqa: E402

SEEDS = ROOT / "dbt" / "seeds"


def standard_costs_csv():
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["item_code", "item_name", "quantity_unit", "standard_unit_cost"])
    for code, name, unit, cost in generate.ITEMS:
        w.writerow([code, name, unit, "{:.4f}".format(cost)])
    return buf.getvalue()


def recipe_lines_csv():
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow([
        "menu_item_id", "menu_item_name", "item_code", "quantity_per_serving",
        "quantity_unit",
    ])
    for row in generate.recipe_lines():
        w.writerow([
            row["menu_item_id"], row["menu_item_name"], row["item_code"],
            "{:.4f}".format(row["quantity_per_serving"]), row["quantity_unit"],
        ])
    return buf.getvalue()


TARGETS = (
    ("item_standard_costs.csv", standard_costs_csv),
    ("recipe_lines.csv", recipe_lines_csv),
)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="report drift and write nothing")
    args = ap.parse_args(argv)
    drifted = []
    for name, builder in TARGETS:
        want = builder()
        path = SEEDS / name
        have = path.read_text(encoding="utf-8") if path.exists() else None
        if have == want:
            print("{} matches the generator".format(name))
            continue
        drifted.append(name)
        if args.check:
            print("{} does not match the generator".format(name))
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(want, encoding="utf-8")
        print("wrote {}".format(name))
    if args.check and drifted:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
