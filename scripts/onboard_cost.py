"""What onboarding a source actually costs, measured rather than claimed.

The framework's headline is that adding a source is configuration. That claim is worth
something only if somebody checks it, so this script checks it against the three sources
added on 2026-12-06 and reports where it held and where it did not.

    python scripts/onboard_cost.py
    python scripts/onboard_cost.py --repeats 20

Two kinds of figure come out and they are kept apart on purpose.

The counts go in the manifest and re-derive on any machine: how many lines the contract
is, how many columns it declares, how many findings a review returned on the file as
first written, and how many modules outside contracts/ had to change before the review
could pass at all. That last number is the one that matters and for one of the three it
is not zero.

The wall times print and are never written to the manifest. That is the rule recorded here
on 2026-10-13: a committed figure has to re-derive on another machine and a millisecond
does not. They are printed as a spread over repeats with the machine named,
because the useful thing about them is the ratio between a review of six contracts and a
review of nine, not the absolute number.
"""

import argparse
import copy
import json
import platform
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ingest import contract, units  # noqa: E402

# The sources added on 2026-12-06, with what each one needed beyond its own YAML file.
# modules_changed is counted here rather than derived, because nothing in the repository
# records which commit a module changed in and inferring it from git would make this
# script's answer depend on the history being tidy.
ONBOARDED = (
    ("waste_log", ()),
    ("vendor_credits", ()),
    ("cold_chain_readings", ("ingest/units.py",)),
)

# The unit families units.py knew before the cold chain source arrived. Grading the new
# contracts against this is what turns "it needed a code change" from a sentence into a
# refusal naming its own reason.
UNITS_BEFORE = ("lb", "oz", "kg", "g", "gal", "qt", "floz", "l", "each", "usd")


def grade_against_the_earlier_unit_table(doc):
    """Findings this contract would have drawn before units.py gained the family.

    Swaps the module's table for the earlier one, grades, and puts it back. A copy of
    the rules would drift from the real ones, and the point is to run the rules that
    actually ship.
    """
    original = units.TO_CANONICAL
    units.TO_CANONICAL = {k: v for k, v in original.items() if k in UNITS_BEFORE}
    try:
        return contract.findings(copy.deepcopy(doc))
    finally:
        units.TO_CANONICAL = original


def per_source(contract_dir):
    rows = []
    for source_id, modules in ONBOARDED:
        path = Path(contract_dir) / "{}.yaml".format(source_id)
        text = path.read_text(encoding="utf-8")
        doc = contract.load(path)
        before = grade_against_the_earlier_unit_table(doc)
        after = contract.findings(doc)
        rows.append(
            {
                "source_id": source_id,
                "yaml_lines": len(text.splitlines()),
                "comment_lines": sum(1 for ln in text.splitlines() if ln.strip().startswith("#")),
                "columns_declared": len(contract.column_names(doc)),
                "numeric_columns": len(contract.numeric_columns(doc)),
                "modules_changed": len(modules),
                "modules": list(modules),
                "findings_against_the_earlier_unit_table": len(before),
                "first_finding_against_the_earlier_unit_table": before[0] if before else None,
                "findings_now": len(after),
                "configuration_only": not modules,
            }
        )
    return rows


def review_spread(contract_dir, repeats):
    """Wall time of one full review over every contract in the directory.

    One review is what a reviewer runs, so the unit being timed is the whole directory
    rather than a file. Returns the sorted samples and the caller prints the spread.
    """
    paths = sorted(Path(contract_dir).glob("*.yaml"))
    samples = []
    for _ in range(repeats):
        start = time.perf_counter()
        for path in paths:
            contract.findings(contract.load(path))
        samples.append(time.perf_counter() - start)
    samples.sort()
    return paths, samples


def section(contract_dir=None):
    """The counts only, which is what goes in the manifest."""
    rows = per_source(contract_dir or (ROOT / "contracts"))
    return {
        "sources_onboarded": len(rows),
        "configuration_only": sum(1 for r in rows if r["configuration_only"]),
        "needed_a_module_change": sum(1 for r in rows if not r["configuration_only"]),
        "refused_by_the_earlier_unit_table": sum(
            1 for r in rows if r["findings_against_the_earlier_unit_table"]
        ),
        "per_source": rows,
    }


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--contracts", default=str(ROOT / "contracts"))
    ap.add_argument("--repeats", type=int, default=12)
    ap.add_argument("--json", action="store_true", help="print the counts and nothing else")
    args = ap.parse_args(argv)

    counts = section(args.contracts)
    if args.json:
        print(json.dumps(counts, indent=1, sort_keys=True))
        return 0

    print("onboarding cost for the three sources added on 2026-12-06")
    print("  source                 yaml  cols  modules  refused before  findings now")
    for row in counts["per_source"]:
        print("  {:<22} {:>4} {:>5} {:>8} {:>15} {:>13}".format(
            row["source_id"], row["yaml_lines"], row["columns_declared"],
            row["modules_changed"], row["findings_against_the_earlier_unit_table"],
            row["findings_now"]))
    print("  {} of {} were configuration only, {} needed a module change".format(
        counts["configuration_only"], counts["sources_onboarded"],
        counts["needed_a_module_change"]))
    for row in counts["per_source"]:
        first = row["first_finding_against_the_earlier_unit_table"]
        if first:
            print("  {} against the earlier unit table: {}".format(row["source_id"], first))

    paths, samples = review_spread(args.contracts, args.repeats)
    print("review of {} contracts, {} repeats on {} {}".format(
        len(paths), len(samples), platform.system(), platform.python_version()))
    print("  fastest {:.1f} ms   median {:.1f} ms   slowest {:.1f} ms".format(
        samples[0] * 1000, samples[len(samples) // 2] * 1000, samples[-1] * 1000))
    print("  a wall time is not written to the manifest, which is the 2026-10-13 rule")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
