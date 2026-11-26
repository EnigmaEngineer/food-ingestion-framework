"""Every figure the README publishes has to derive from a manifest or from a count.

The docstring of this file is the rule it enforces. A number in this document either
comes out of `measurements/latest.json`, out of the probe manifest, or out of a count
this check makes itself. A number that is typed and checked by nobody is the defect this
file exists to refuse.

The check count is derived from the collection this run made rather than from a constant,
because a count gate reading one number cannot describe a run that reports three.
"""

import json
import re

from ingest import contract

ARM_LINE = re.compile(
    r"^\s+(?P<arm>\w+)\s+(?P<factor>[\d.]+)\s+(?P<rows>\d+)\s+(?P<caught>\d+)\s+"
    r"(?P<share>[\d.]+)\s+(?P<ratio>[\d.]+)\s*$"
)
WINDOW_LINE = re.compile(
    r"^(?P<window>current_date|\d+)\s+(?P<reports>\d+)\s+(?P<declared>\d+)\s+"
    r"(?P<ids>\d+)\s+(?P<titles>\d+)\s+(?P<corrections>\d+)\s*$"
)


def readme(root):
    return (root / "README.md").read_text(encoding="utf-8")


def probe(root):
    return json.loads((root / "measurements" / "usda-probe.json").read_text(encoding="utf-8"))


def test_the_check_count_is_the_count_this_run_collected(root, collected_count, skipped_count):
    text = readme(root)
    match = re.search(r"(\d+) checks, none skipped", text)
    assert match, "the README no longer publishes a check count"
    assert int(match.group(1)) == collected_count
    assert skipped_count == 0, "the README says none skipped and this run skipped some"


def test_the_drift_fence_is_the_arms_the_manifest_holds(root, manifest):
    arms = {a["arm"]: a for a in manifest["unit_drift"]["arms"]}
    found = {}
    for line in readme(root).splitlines():
        m = ARM_LINE.match(line)
        if m and m.group("arm") in arms:
            found[m.group("arm")] = m
    assert set(found) == set(arms)
    for name, m in found.items():
        arm = arms[name]
        assert int(m.group("rows")) == arm["rows"]
        assert int(m.group("caught")) == arm["rows_caught_by_range"]
        assert float(m.group("share")) == arm["share_caught"]
        assert float(m.group("ratio")) == arm["control_total_ratio"]
        assert float(m.group("factor")) == arm["factor"]


def test_the_window_table_is_the_probe_manifest(root):
    manifest = probe(root)
    rows = {str(w["window"]): w for w in manifest["windows"]}
    found = {}
    for line in readme(root).splitlines():
        m = WINDOW_LINE.match(line.strip())
        if m and m.group("window") in rows:
            found[m.group("window")] = m
    assert set(found) == set(rows)
    for key, m in found.items():
        row = rows[key]
        assert int(m.group("reports")) == row["reports"]
        assert int(m.group("declared")) == row["declared"]
        assert int(m.group("ids")) == row["distinct_ids"]
        assert int(m.group("titles")) == row["distinct_titles"]
        assert int(m.group("corrections")) == row["corrections"]


def test_the_contract_summary_line_is_the_manifest(root, manifest):
    c = manifest["contracts"]
    columns = sum(x["columns"] for x in c["per_contract"])
    expected = "contracts {} columns {} findings {}".format(
        c["contracts"], columns, c["total_findings"]
    )
    assert expected in readme(root)


def test_the_rule_summary_line_is_the_manifest(root, manifest):
    r = manifest["contract_rules"]
    expected = "rules {} of which {} read two collections, {} fully covered".format(
        r["rules"], r["rules_reading_two_collections"], r["rules_with_full_collection_coverage"]
    )
    assert expected in readme(root)


def test_the_defect_summary_line_is_the_manifest(root, manifest):
    d = manifest["planted_defects"]
    expected = "planted defects {} of {} pairs, {} refused, {} with the expected detail".format(
        d["planted"], d["pairs"], d["refused"], d["expected_detail_found"]
    )
    assert expected in readme(root)


def test_the_generator_line_is_the_manifest(root, manifest):
    g = manifest["generators"]
    expected = "generated rows sales {} invoices {} counts {} recipe {}".format(
        g["pos_sales_rows"], g["supplier_invoice_rows"], g["inventory_count_rows"], g["recipe_lines"]
    )
    assert expected in readme(root)


def test_the_absence_rule_count_in_the_prose_is_the_declared_list(root):
    words = {4: "Four", 5: "Five", 6: "Six", 3: "Three"}
    expected = "{} of them fire on an absence".format(words[len(contract.ABSENCE_RULES)])
    assert expected in readme(root)


def test_every_declared_absence_rule_is_a_rule_that_exists():
    for name in contract.ABSENCE_RULES:
        assert name in contract.RULES_BY_NAME


def test_the_capture_size_in_the_prose_is_the_capture(root, manifest):
    rows = manifest["usda_catalogue"]["capture_rows"]
    corrections = manifest["usda_catalogue"]["corrections"]
    text = readme(root)
    assert "a committed capture of {} reports".format(rows) in text
    assert "{} of the {} reports".format(corrections, rows) in text


def test_the_unplantable_count_in_the_prose_is_the_manifest(root, manifest):
    words = {4: "Four", 5: "Five", 3: "Three"}
    n = len(manifest["planted_defects"]["unplantable"])
    assert "{} of the sixty pairs could not be planted".format(words[n]) in readme(root)


def test_the_pound_threshold_in_the_prose_derives_from_the_contract(root, contracts):
    quantity = [c for c in contracts["supplier_invoices"]["columns"] if c["name"] == "quantity"][0]
    threshold = quantity["range"][1] / 16.0
    assert "above {:g} pounds".format(threshold) in readme(root)


def test_the_readme_says_nothing_is_deployed_while_nothing_is_deployed(root):
    assert not list(root.rglob("*.tfstate"))
    assert "No cloud resource has been created." in readme(root)


def test_the_readme_names_only_scripts_that_exist(root):
    text = readme(root)
    for path in re.findall(r"`((?:scripts|tests|ingest|fixtures|measurements)/[\w./-]+)`", text):
        assert (root / path).exists(), path


def test_the_readme_has_a_limitations_section_with_more_than_one_bullet(root):
    body = readme(root).split("## Known limitations", 1)[1]
    bullets = [line for line in body.splitlines() if line.startswith("- ")]
    assert len(bullets) >= 4
