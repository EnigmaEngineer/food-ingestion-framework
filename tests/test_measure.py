"""Grade the measurement script by running it, not by reading what it wrote.

A check that opens a committed manifest and asserts the numbers in it is checking the
file. The arithmetic that produced those numbers can be changed and the file on disk
still says what it said, so the script itself ends up ungraded while the suite looks
thorough. Every check here either runs the script into a temporary path or recomputes
the figure from the modules and compares.

The committed manifest is also compared against a fresh run, which is what catches a
manifest that was written before the last edit to the code.
"""

import json
import subprocess
import sys

from ingest import checks, contract, defects, generate, usda

import importlib.util
from pathlib import Path


def load_measure(root):
    spec = importlib.util.spec_from_file_location("measure_mod", root / "scripts" / "measure.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def run_measure(root, out):
    proc = subprocess.run(
        [sys.executable, str(root / "scripts" / "measure.py"), "--out", str(out)],
        cwd=str(root),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(Path(out).read_text(encoding="utf-8")), proc.stdout


def test_the_script_runs_and_writes_where_it_was_told(root, tmp_path):
    out = tmp_path / "nested" / "m.json"
    manifest, _ = run_measure(root, out)
    assert out.exists()
    assert manifest["measured_on"]


def test_the_script_writes_nothing_into_measurements_when_given_an_out_path(root, tmp_path):
    before = sorted(p.name for p in (root / "measurements").glob("*"))
    run_measure(root, tmp_path / "m.json")
    after = sorted(p.name for p in (root / "measurements").glob("*"))
    assert before == after


def test_every_section_the_manifest_claims_is_present_and_every_section_is_claimed(root, tmp_path):
    manifest, _ = run_measure(root, tmp_path / "m.json")
    for name in manifest["measured"]:
        assert name in manifest, name
    skip = {"measured_on", "measured"}
    present = {k for k in manifest if k not in skip}
    assert present == set(manifest["measured"])


def test_the_drift_shares_are_the_quotient_they_claim_to_be(root, tmp_path):
    manifest, _ = run_measure(root, tmp_path / "m.json")
    for arm in manifest["unit_drift"]["arms"]:
        assert arm["share_caught"] == round(arm["rows_caught_by_range"] / arm["rows"], 4)


def test_the_drift_arms_match_a_grading_this_check_does_itself(root, tmp_path, contracts):
    """Recomputed from the modules, so a change to the script's arithmetic fails here."""
    manifest, _ = run_measure(root, tmp_path / "m.json")
    doc = contracts["supplier_invoices"]
    rows = generate.supplier_invoices()
    expected = {}
    for label, factor in (("pounds_to_kilograms", 1.0 / 2.2046226218487757), ("pounds_to_ounces", 16.0)):
        moved = checks.relabel_unit(rows, "quantity", factor)
        verdict = checks.grade_batch(doc, moved)
        expected[label] = verdict.counts["by_kind"].get("out_of_range", 0)
    for arm in manifest["unit_drift"]["arms"]:
        assert arm["rows_caught_by_range"] == expected[arm["arm"]], arm["arm"]
        assert arm["rows"] == len(rows)


def test_the_control_total_ratio_is_the_factor_and_not_something_near_it(root, tmp_path):
    manifest, _ = run_measure(root, tmp_path / "m.json")
    by_arm = {a["arm"]: a for a in manifest["unit_drift"]["arms"]}
    assert by_arm["pounds_to_ounces"]["control_total_ratio"] == 16.0
    assert by_arm["pounds_to_kilograms"]["control_total_ratio"] == round(1.0 / 2.2046226218487757, 6)


def test_the_defect_counts_match_a_count_this_check_makes(root, tmp_path, contracts):
    manifest, _ = run_measure(root, tmp_path / "m.json")
    planted = refused = pairs = 0
    for doc in contracts.values():
        for row in defects.grade_defects(doc):
            pairs += 1
            if row["planted"]:
                planted += 1
                refused += 1 if row["refused"] else 0
    section = manifest["planted_defects"]
    assert section["pairs"] == pairs
    assert section["planted"] == planted
    assert section["refused"] == refused
    assert pairs == len(contracts) * len(defects.DEFECTS)


def test_the_rule_counts_match_the_rule_table(root, tmp_path):
    manifest, _ = run_measure(root, tmp_path / "m.json")
    section = manifest["contract_rules"]
    assert section["rules"] == len(contract.RULES)
    assert section["rules_reading_two_collections"] == sum(1 for _, n in contract.RULES if n > 1)


def test_the_generator_digests_match_the_generators(root, tmp_path):
    manifest, _ = run_measure(root, tmp_path / "m.json")
    g = manifest["generators"]
    assert g["pos_sales_sha256"] == generate.digest(generate.pos_sales())
    assert g["supplier_invoice_sha256"] == generate.digest(generate.supplier_invoices())
    assert g["inventory_count_sha256"] == generate.digest(generate.inventory_counts())


def test_the_catalogue_counts_come_out_of_the_committed_capture(root, tmp_path, capture):
    manifest, _ = run_measure(root, tmp_path / "m.json")
    rows = usda.parse_catalogue(capture)
    section = manifest["usda_catalogue"]
    assert section["capture_rows"] == len(rows)
    assert section["corrections"] == len(usda.corrections(rows))
    assert section["distinct_titles"] == len({r["reportTitle"] for r in rows})


def test_the_manifest_holds_no_wall_time_and_no_filesystem_path(root, tmp_path):
    manifest, _ = run_measure(root, tmp_path / "m.json")
    flat = json.dumps(manifest)
    for banned in ("elapsed", "seconds", "duration", "/home/", "/tmp/", "C:\\"):
        assert banned not in flat, banned


def test_the_committed_manifest_agrees_with_a_fresh_run(root, tmp_path, manifest):
    fresh, _ = run_measure(root, tmp_path / "m.json")
    assert fresh == manifest


def test_the_report_it_prints_carries_the_numbers_it_wrote(root, tmp_path):
    manifest, out = run_measure(root, tmp_path / "m.json")
    assert str(manifest["usda_catalogue"]["capture_rows"]) in out
    assert str(manifest["planted_defects"]["refused"]) in out


def test_a_dated_manifest_carrying_another_date_is_refused(root, tmp_path, monkeypatch):
    """The coupling between a hand maintained date and a filename, graded directly."""
    mod = load_measure(root)
    stale = tmp_path / "measurements"
    stale.mkdir()
    (stale / "{}.json".format(mod.MEASURED_ON)).write_text(
        json.dumps({"measured_on": "1999-01-01"}), encoding="utf-8"
    )
    monkeypatch.setattr(mod, "ROOT", tmp_path)
    try:
        mod.write({"measured_on": mod.MEASURED_ON})
    except SystemExit as err:
        assert "1999-01-01" in str(err)
    else:
        raise AssertionError("writing over another date was allowed")


def test_an_untracked_dated_manifest_is_refused_because_it_is_the_only_copy(root, tmp_path, monkeypatch):
    mod = load_measure(root)
    stale = tmp_path / "measurements"
    stale.mkdir()
    (stale / "{}.json".format(mod.MEASURED_ON)).write_text(
        json.dumps({"measured_on": mod.MEASURED_ON}), encoding="utf-8"
    )
    monkeypatch.setattr(mod, "ROOT", tmp_path)
    monkeypatch.setattr(mod, "_is_untracked", lambda path: True)
    try:
        mod.write({"measured_on": mod.MEASURED_ON})
    except SystemExit as err:
        assert "untracked" in str(err)
    else:
        raise AssertionError("writing over an untracked manifest was allowed")


def test_the_measured_on_constant_matches_the_committed_dated_file(root, manifest):
    mod = load_measure(root)
    dated = root / "measurements" / "{}.json".format(mod.MEASURED_ON)
    assert dated.exists()
    assert json.loads(dated.read_text(encoding="utf-8"))["measured_on"] == mod.MEASURED_ON
    assert manifest["measured_on"] == mod.MEASURED_ON
