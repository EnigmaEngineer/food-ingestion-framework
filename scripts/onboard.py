"""Register every contract in contracts/ into the control table.

This is the whole claim the framework makes, so it is worth saying plainly. Adding a
source means writing one YAML file and getting it reviewed. This script is what a
review runs. It refuses the set rather than the file, because a repository where three
contracts are good and one is broken has a broken control table either way.

    python scripts/onboard.py --db control.db
    python scripts/onboard.py --db :memory: --dry-run

Exits nonzero when any contract has a finding, so it can stand in a workflow.
"""

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ingest import contract, control  # noqa: E402


def collect(contract_dir):
    found = []
    for path in sorted(Path(contract_dir).glob("*.yaml")):
        doc = contract.load(path)
        found.append((path, doc, contract.findings(doc)))
    return found


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(ROOT / "control.db"))
    ap.add_argument("--contracts", default=str(ROOT / "contracts"))
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)

    found = collect(args.contracts)
    if not found:
        print("no contracts found under {}".format(args.contracts))
        return 1

    bad = 0
    for path, doc, findings in found:
        if findings:
            bad += 1
            print("REFUSED {}".format(path.name))
            for f in findings:
                print("   {}".format(f))
        else:
            print("ok      {:<24} {:<26} watermark {}".format(
                path.name, doc["connector"], doc["watermark_column"]))
    if bad:
        print("{} of {} contracts have findings, nothing was registered".format(bad, len(found)))
        return 1

    if args.dry_run:
        print("{} contracts would register".format(len(found)))
        return 0

    conn = control.open_control(args.db)
    for path, doc, _ in found:
        control.register_source(conn, doc, path.relative_to(ROOT))
    rows = control.list_sources(conn)
    print("registered {} sources".format(len(rows)))
    for row in rows:
        print("  {:<22} {:<26} {}.{}".format(
            row["source_id"], row["connector"], row["target_schema"], row["target_table"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
