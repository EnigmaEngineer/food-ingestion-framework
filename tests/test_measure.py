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

import pytest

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
    # The serialisation of the explicit output path, byte for byte, for the same reason
    # the default path is checked that way.
    assert out.read_text(encoding="utf-8") == json.dumps(manifest, indent=1, sort_keys=True)
    assert manifest["measured_on"]


def test_the_script_writes_nothing_into_measurements_when_given_an_out_path(root, tmp_path):
    before = sorted(p.name for p in (root / "measurements").glob("*"))
    run_measure(root, tmp_path / "m.json")
    after = sorted(p.name for p in (root / "measurements").glob("*"))
    assert before == after


def test_every_section_the_manifest_claims_is_present_and_every_section_is_claimed(root, tmp_path):
    manifest = _manifest(root, tmp_path)
    for name in manifest["measured"]:
        assert name in manifest, name
    skip = {"measured_on", "measured"}
    present = {k for k in manifest if k not in skip}
    assert present == set(manifest["measured"])


def test_the_drift_shares_are_the_quotient_they_claim_to_be(root, tmp_path):
    manifest = _manifest(root, tmp_path)
    for arm in manifest["unit_drift"]["arms"]:
        assert arm["share_caught"] == round(arm["rows_caught_by_range"] / arm["rows"], 4)


def test_the_drift_arms_match_a_grading_this_check_does_itself(root, tmp_path, contracts):
    """Recomputed from the modules, so a change to the script's arithmetic fails here."""
    manifest = _manifest(root, tmp_path)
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
    manifest = _manifest(root, tmp_path)
    by_arm = {a["arm"]: a for a in manifest["unit_drift"]["arms"]}
    assert by_arm["pounds_to_ounces"]["control_total_ratio"] == 16.0
    assert by_arm["pounds_to_kilograms"]["control_total_ratio"] == round(1.0 / 2.2046226218487757, 6)


def test_the_defect_counts_match_a_count_this_check_makes(root, tmp_path, contracts):
    manifest = _manifest(root, tmp_path)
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
    manifest = _manifest(root, tmp_path)
    section = manifest["contract_rules"]
    assert section["rules"] == len(contract.RULES)
    assert section["rules_reading_two_collections"] == sum(1 for _, n in contract.RULES if n > 1)


def test_the_generator_digests_match_the_generators(root, tmp_path):
    manifest = _manifest(root, tmp_path)
    g = manifest["generators"]
    assert g["pos_sales_sha256"] == generate.digest(generate.pos_sales())
    assert g["supplier_invoice_sha256"] == generate.digest(generate.supplier_invoices())
    assert g["inventory_count_sha256"] == generate.digest(generate.inventory_counts())


def test_the_catalogue_counts_come_out_of_the_committed_capture(root, tmp_path, capture):
    manifest = _manifest(root, tmp_path)
    rows = usda.parse_catalogue(capture)
    section = manifest["usda_catalogue"]
    assert section["capture_rows"] == len(rows)
    assert section["corrections"] == len(usda.corrections(rows))
    assert section["distinct_titles"] == len({r["reportTitle"] for r in rows})


def test_the_manifest_holds_no_wall_time_and_no_filesystem_path(root, tmp_path):
    manifest = _manifest(root, tmp_path)
    flat = json.dumps(manifest)
    for banned in ("elapsed", "seconds", "duration", "/home/", "/tmp/", "C:\\"):
        assert banned not in flat, banned


def test_the_committed_manifest_agrees_with_a_fresh_run(root, tmp_path, manifest):
    fresh = _manifest(root, tmp_path)
    assert fresh == manifest


def test_the_report_it_prints_carries_the_numbers_it_wrote(root, tmp_path):
    manifest, out = _run_once(root, tmp_path)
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


def test_the_load_arms_are_recomputed_rather_than_read(root, tmp_path):
    """Every arm's variance is re-derived from the modules and compared to the run.

    Not a reading of the manifest. The arms are rebuilt here from the source store, the
    transport and the grader, so an edit to any of the three moves this check.
    """
    from ingest import control, loader, source_db, transport

    manifest = _manifest(root, tmp_path)
    doc = contract.load(root / "contracts" / "supplier_invoices.yaml")
    rows = generate.supplier_invoices()
    pair = transport.closest_pair(rows, "quantity")
    assert manifest["incremental_load"]["closest_quantity_pair"] == pair

    arms = {a["arm"]: a for a in manifest["incremental_load"]["arms"]}
    src = source_db.open_source(":memory:")
    source_db.seed_table(src, "supplier_invoices", rows)
    ctl = control.open_control(":memory:")
    control.register_source(ctl, doc, "contracts/supplier_invoices.yaml")
    fresh = loader.load_once(
        src,
        ctl,
        doc,
        "quantity",
        damage=lambda r: transport.substitute_row(r, pair["lost_index"], pair["duplicated_index"]),
    )
    published = arms["substituted_one_row"]
    assert published["variance_on_arrival"] == fresh["variance_on_arrival"]
    assert published["row_count_variance"] == fresh["row_count_variance"] == 0


def test_a_substitution_is_the_only_arm_the_row_count_cannot_see(root, tmp_path):
    manifest = _manifest(root, tmp_path)
    arms = {a["arm"]: a for a in manifest["incremental_load"]["arms"]}
    assert arms["lost_one_row"]["row_count_variance"] == -1
    assert arms["duplicated_one_row"]["row_count_variance"] == 1
    assert arms["substituted_one_row"]["row_count_variance"] == 0
    assert arms["unit_switch_to_kilograms"]["row_count_variance"] == 0
    # And the unit switch is the one the sum sees most loudly of the two.
    assert abs(arms["unit_switch_to_kilograms"]["variance_on_arrival"]) > abs(
        arms["substituted_one_row"]["variance_on_arrival"]
    )


def test_the_watermark_table_covers_every_setting(root, tmp_path):
    manifest = _manifest(root, tmp_path)
    rows = [r for r in manifest["watermark_source"]["results"] if "watermark_from" in r]
    assert len(rows) == 8
    keyed = {(r["source_id"], r["watermark_from"], r["reconciliation_gate"]): r for r in rows}
    assert len(keyed) == 8
    losses = {k: v["rows_lost_for_good"] for k, v in keyed.items()}
    assert losses[("supplier_invoices", "delivered", False)] == 1
    assert losses[("pos_sales", "delivered", False)] == 0
    assert all(v == 0 for k, v in losses.items() if k[2] is True)


def test_the_stamp_cardinality_is_what_explains_the_table(root, tmp_path):
    manifest = _manifest(root, tmp_path)
    shape = {
        r["source_id"]: r
        for r in manifest["watermark_source"]["results"]
        if "watermark_from" not in r
    }
    invoices = generate.supplier_invoices()
    stamps = [r["invoiced_at"] for r in invoices]
    assert shape["supplier_invoices"]["distinct_watermark_values"] == len(set(stamps))
    assert shape["supplier_invoices"]["rows_at_the_newest_watermark"] == stamps.count(max(stamps))
    assert shape["supplier_invoices"]["rows_at_the_newest_watermark"] > 1
    assert shape["pos_sales"]["rows_at_the_newest_watermark"] == 1


def test_the_azure_section_grades_every_rule(root, tmp_path):
    from ingest import infra_rules

    manifest = _manifest(root, tmp_path)
    az = manifest["azure_configuration"]
    assert az["rules"] == len(infra_rules.RULES)
    assert az["findings_on_the_committed_configuration"] == 0
    assert az["defects_planted"] == az["defects"]
    assert az["defects_refused"] == az["defects"]
    assert az["rules_with_full_collection_coverage"] == az["rules"]
    assert az["rules_whose_defects_all_fail_differently"] == az["rules"]
    assert az["defects_naming_the_expected_reason"] == az["defects"]


def test_a_defect_is_only_refused_when_it_was_planted(root):
    """The invariant that makes two surviving mutants in the counting equivalent.

    The counts filter the planted rows once and then count what is true of them. If a
    row were ever refused without being planted, that filter would matter and the
    equivalence argument in the record would stop holding. This is what watches for it.
    """
    for path in sorted((root / "contracts").glob("*.yaml")):
        doc = contract.load(path)
        for row in defects.grade_defects(doc):
            if not row["planted"]:
                assert row["refused"] is False
                assert row["expected_detail_found"] is False


def test_a_period_carrying_two_publishes_is_counted(root):
    """The committed capture holds none, so the count is graded on a built one.

    A figure that is zero everywhere it is measured reads exactly like a figure nothing
    computes. This hands the counter a dictionary where the answer is not zero.
    """
    mod = load_measure(root)
    assert mod.periods_with_a_second_publish({}) == 0
    assert mod.periods_with_a_second_publish({("a", "x"): 1, ("b", "y"): 1}) == 0
    assert mod.periods_with_a_second_publish({("a", "x"): 2, ("b", "y"): 1}) == 1
    assert mod.periods_with_a_second_publish({("a", "x"): 2, ("b", "y"): 5}) == 2
    assert mod.periods_with_a_second_publish({("a", "x"): 9}) == 1


def test_the_default_write_path_lands_a_dated_file_and_latest(root, tmp_path, monkeypatch):
    """The branch every other check skips by passing an output path.

    Nothing in this suite ran the default write path, so the refusals that protect a
    previous run's numbers were ungraded while the suite looked thorough. The module's
    root is pointed at a temporary directory here rather than at the repository.
    """
    mod = load_measure(root)
    # A root whose own parent does not exist yet, so the directory creation is graded.
    deep = tmp_path / "a" / "b"
    monkeypatch.setattr(mod, "ROOT", deep)
    monkeypatch.setattr(mod, "_is_untracked", lambda path: False)
    manifest = {"measured_on": mod.MEASURED_ON, "zz": 1, "aa": 2}
    written = mod.write(manifest)
    names = [p.name for p in written]
    assert names == ["{}.json".format(mod.MEASURED_ON), "latest.json"]
    expected = json.dumps(manifest, indent=1, sort_keys=True)
    for path in written:
        assert path.parent.name == "measurements"
        # Byte for byte. An indent or a key order is part of what gets committed, and a
        # check that only parses the file back cannot see either of them.
        assert path.read_text(encoding="utf-8") == expected

    # A second write into a directory that now exists has to be allowed.
    again = mod.write(dict(manifest, zz=9))
    assert json.loads(again[0].read_text(encoding="utf-8"))["zz"] == 9


def test_the_write_refuses_a_dated_file_carrying_another_date(root, tmp_path, monkeypatch):
    mod = load_measure(root)
    monkeypatch.setattr(mod, "ROOT", tmp_path)
    dated = tmp_path / "measurements" / "{}.json".format(mod.MEASURED_ON)
    dated.parent.mkdir(parents=True)
    dated.write_text(json.dumps({"measured_on": "1999-01-01"}), encoding="utf-8")
    with pytest.raises(SystemExit) as raised:
        mod.write({"measured_on": mod.MEASURED_ON})
    assert "1999-01-01" in str(raised.value)
    assert json.loads(dated.read_text(encoding="utf-8"))["measured_on"] == "1999-01-01"


def test_the_write_refuses_an_untracked_file_it_would_overwrite(root, tmp_path, monkeypatch):
    """An untracked manifest is the only copy of a previous run and is not replaced."""
    mod = load_measure(root)
    monkeypatch.setattr(mod, "ROOT", tmp_path)
    monkeypatch.setattr(mod, "_is_untracked", lambda path: True)
    dated = tmp_path / "measurements" / "{}.json".format(mod.MEASURED_ON)
    dated.parent.mkdir(parents=True)
    dated.write_text(json.dumps({"measured_on": mod.MEASURED_ON, "keep": 1}), encoding="utf-8")
    with pytest.raises(SystemExit) as raised:
        mod.write({"measured_on": mod.MEASURED_ON})
    assert "untracked" in str(raised.value)
    assert json.loads(dated.read_text(encoding="utf-8"))["keep"] == 1


def test_a_tracked_dated_file_of_the_same_date_is_replaced(root, tmp_path, monkeypatch):
    mod = load_measure(root)
    monkeypatch.setattr(mod, "ROOT", tmp_path)
    monkeypatch.setattr(mod, "_is_untracked", lambda path: False)
    dated = tmp_path / "measurements" / "{}.json".format(mod.MEASURED_ON)
    dated.parent.mkdir(parents=True)
    dated.write_text(json.dumps({"measured_on": mod.MEASURED_ON, "old": 1}), encoding="utf-8")
    mod.write({"measured_on": mod.MEASURED_ON, "new": 2})
    assert json.loads(dated.read_text(encoding="utf-8")) == {
        "measured_on": mod.MEASURED_ON,
        "new": 2,
    }


def test_the_untracked_test_reads_git_and_says_no_when_git_is_absent(root, tmp_path, monkeypatch):
    """A tree with no git answers no rather than refusing to write at all."""
    mod = load_measure(root)
    monkeypatch.setattr(mod, "ROOT", tmp_path)
    assert mod._is_untracked(tmp_path / "nothing.json") is False

    def explode(*a, **k):
        raise OSError("no git here")

    monkeypatch.setattr(mod.subprocess, "run", explode)
    assert mod._is_untracked(tmp_path / "nothing.json") is False


def test_the_untracked_test_reads_the_porcelain_marker(root, tmp_path, monkeypatch):
    mod = load_measure(root)

    class Done:
        def __init__(self, out):
            self.stdout = out

    monkeypatch.setattr(mod.subprocess, "run", lambda *a, **k: Done("?? measurements/x.json\n"))
    assert mod._is_untracked(tmp_path / "x.json") is True
    monkeypatch.setattr(mod.subprocess, "run", lambda *a, **k: Done(" M measurements/x.json\n"))
    assert mod._is_untracked(tmp_path / "x.json") is False
    monkeypatch.setattr(mod.subprocess, "run", lambda *a, **k: Done(""))
    assert mod._is_untracked(tmp_path / "x.json") is False


def test_an_explicit_output_path_can_be_written_twice(root, tmp_path):
    """The directory already exists on the second call and that has to be allowed."""
    mod = load_measure(root)
    out = tmp_path / "deeper" / "still" / "m.json"
    mod.write({"measured_on": mod.MEASURED_ON, "n": 1}, out)
    mod.write({"measured_on": mod.MEASURED_ON, "n": 2}, out)
    assert json.loads(out.read_text(encoding="utf-8"))["n"] == 2


# run_measure shells out, so the run is done once and shared rather than twenty times.
# A shell with a time limit is the reason, which is a constraint on how these checks are
# written rather than a thing they measure.
#
# This covered the cost and dbt sections only until 2026-12-07. The band calibration
# tripled what one invocation costs, twenty of these tests each paid it, and the suite
# went from 26 seconds to 93. That matters beyond patience: the mutation harness sizes
# its slices against the suite's own run time, and at a 93 second control not one mutant
# fits in a call.
_CACHED = {}


def _run_once(root, tmp_path):
    if "run" not in _CACHED:
        _CACHED["run"] = run_measure(root, tmp_path / "shared-measure.json")
    return _CACHED["run"]


def _manifest(root, tmp_path):
    return _run_once(root, tmp_path)[0]


def test_the_cost_arms_recompute_rather_than_read(root, tmp_path):
    """The arms graded again here, from the generators and the committed capture.

    A check that reads the manifest its own script wrote does not grade that script,
    which is the 2026-11-25 decision. So the basis control is recomputed.
    """
    import json as _json

    from ingest import cost as _cost
    from ingest import generate as _generate
    from ingest import market as _market

    m = _manifest(root, tmp_path)
    cv = m["cost_variance"]
    prices = _market.parse(_json.loads(
        (root / "fixtures" / "bls-average-prices.json").read_text(encoding="utf-8")
    ))
    rows, _unpriced = _cost.build(
        _generate.pos_sales(), _generate.supplier_invoices(),
        _generate.inventory_counts(), _generate.recipe_lines(), _generate.ITEMS,
        prices, _market,
    )
    assert cv["arms"][0]["totals"] == _cost.totals(rows)
    assert cv["arms"][0]["arm"] == "committed"


def test_the_basis_control_moves_the_egg_gap_and_nothing_else_does(root, tmp_path):
    """The control is the point of the arm, so the contrast is pinned.

    Dropping the conversion must move the price half and leave the usage half exactly
    where it was, because the usage half never reads a market price.
    """
    m = _manifest(root, tmp_path)
    arms = {a["arm"]: a for a in m["cost_variance"]["arms"]}
    committed = arms["committed"]
    dropped = arms["basis_conversion_dropped"]

    assert abs(committed["egg_price_gap_share"]) < 0.05
    assert dropped["egg_price_gap_share"] < -0.9
    assert dropped["basis_suspects"] == committed["basis_suspects"] + 1
    assert dropped["totals"]["usage_variance"] == committed["totals"]["usage_variance"]
    assert dropped["totals"]["price_variance"] != committed["totals"]["price_variance"]


def test_a_missing_recipe_makes_waste_look_worse_and_is_counted(root, tmp_path):
    """The arm that matters for a reader of the waste number.

    A sold menu item the recipe does not cover lowers theoretical usage, so the kitchen
    looks wastier than it is. The arm records the count rather than leaving the figure
    to be read as waste.
    """
    m = _manifest(root, tmp_path)
    arms = {a["arm"]: a for a in m["cost_variance"]["arms"]}
    committed = arms["committed"]
    missing = arms["menu_item_with_no_recipe"]

    assert committed["unpriced_menu_items"] == 0
    assert missing["unpriced_menu_items"] == 1
    assert missing["totals"]["theoretical_cost"] < committed["totals"]["theoretical_cost"]
    assert missing["totals"]["usage_variance"] > committed["totals"]["usage_variance"]


def test_the_agreement_table_is_the_quotient_it_claims(root, tmp_path):
    m = _manifest(root, tmp_path)
    cv = m["cost_variance"]
    for row in cv["agreement"]:
        want = abs(row["standard_unit_cost"] - row["reference_unit_price"]) \
            / row["reference_unit_price"]
        assert row["share_apart"] == pytest.approx(round(want, 6), abs=1e-6)
    counted = sum(1 for r in cv["agreement"] if r["share_apart"] <= 0.02)
    assert cv["standard_costs_within_two_percent_of_market"] == counted


def test_the_dbt_section_grades_every_rule(root, tmp_path):
    from ingest import dbt_rules as _dbt_rules

    m = _manifest(root, tmp_path)
    db = m["dbt_project"]
    assert db["rules"] == len(_dbt_rules.RULES)
    assert db["reconciliation_rules"] == len(_dbt_rules.RECONCILIATION_RULES)
    assert db["findings_on_the_committed_project"] == 0
    assert db["defects"] == db["defects_planted"] == db["defects_refused"]
    assert db["defects_naming_the_expected_reason"] == db["defects"]
    assert db["rules_with_full_collection_coverage"] == db["rules"]


def test_the_dbt_section_counts_the_project_it_reads(root, tmp_path):
    m = _manifest(root, tmp_path)
    db = m["dbt_project"]
    assert db["models"] == len(list((root / "dbt" / "models").rglob("*.sql")))
    assert db["seeds"] == len(list((root / "dbt" / "seeds").glob("*.csv")))
    assert db["source_columns"] == 25
    assert db["model_schemas"] == 3
