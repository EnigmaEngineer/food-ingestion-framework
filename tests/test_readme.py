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
    """Both numbers in that sentence come from the manifest, including the total.

    The total was the literal word sixty in this check, and adding a fifth contract took
    the pair count to seventy five. So a check written to stop the prose going stale was
    itself the stale thing, and it failed on a README that was right.

    Third instance on 2026-12-06. Three new rules took the pair count to 189 and the
    spelling helper raised rather than failing, because it stops at ninety nine. The
    helper's range was the defect both earlier times and extending it again would be the
    same patch a third time. The prose uses digits past ninety nine instead, which is
    what the rest of this document does with a figure that size.
    """
    d = manifest["planted_defects"]
    # Digits for both, because the total passed ninety nine and a sentence mixing a
    # spelled number with a written one reads worse than either.
    expected = "{} of the {} pairs could not be planted".format(
        len(d["unplantable"]), d["pairs"]
    )
    assert expected in readme(root)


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


LOAD_ARM_LINE = re.compile(
    r"^\s{2}(?P<arm>\w+)\s+(?P<arrived>\d+)\s+(?P<landed>\d+)\s+(?P<rowvar>-?\d+)\s+"
    r"(?P<arrival>-?[\d.]+)\s+(?P<quarantine>-?[\d.]+)\s*$"
)
WATERMARK_LINE = re.compile(
    r"^\s{2}(?P<source>\w+)\s+(?P<watermark>extract|delivered)\s+(?P<gate>True|False)\s+"
    r"(?P<ever>\d+)\s+(?P<lost>\d+)\s*$"
)
STAMP_LINE = re.compile(
    r"^\s{2}(?P<source>\w+)\s+rows (?P<rows>\d+) distinct stamps (?P<distinct>\d+)"
    r" at the newest (?P<newest>\d+)\s*$"
)


def test_the_load_fence_is_the_arms_the_manifest_holds(root, manifest):
    arms = {a["arm"]: a for a in manifest["incremental_load"]["arms"]}
    found = {}
    for line in readme(root).splitlines():
        m = LOAD_ARM_LINE.match(line)
        if m and m.group("arm") in arms:
            found[m.group("arm")] = m
    assert set(found) == set(arms)
    for name, m in found.items():
        arm = arms[name]
        assert int(m.group("arrived")) == arm["rows_arrived"]
        assert int(m.group("landed")) == arm["rows_landed"]
        assert int(m.group("rowvar")) == arm["row_count_variance"]
        assert float(m.group("arrival")) == arm["variance_on_arrival"]
        assert float(m.group("quarantine")) == arm["variance_after_quarantine"]


def test_the_watermark_fence_is_every_setting_the_manifest_holds(root, manifest):
    rows = {
        (r["source_id"], r["watermark_from"], r["reconciliation_gate"]): r
        for r in manifest["watermark_source"]["results"]
        if "watermark_from" in r
    }
    found = {}
    for line in readme(root).splitlines():
        m = WATERMARK_LINE.match(line)
        if m:
            key = (m.group("source"), m.group("watermark"), m.group("gate") == "True")
            found[key] = m
    assert set(found) == set(rows)
    for key, m in found.items():
        assert int(m.group("ever")) == rows[key]["rows_ever_landed"]
        assert int(m.group("lost")) == rows[key]["rows_lost_for_good"]


def test_the_stamp_cardinality_lines_are_the_manifest(root, manifest):
    shape = {
        r["source_id"]: r
        for r in manifest["watermark_source"]["results"]
        if "watermark_from" not in r
    }
    found = {}
    for line in readme(root).splitlines():
        m = STAMP_LINE.match(line)
        if m and m.group("source") in shape:
            found[m.group("source")] = m
    assert set(found) == set(shape)
    for name, m in found.items():
        assert int(m.group("rows")) == shape[name]["rows"]
        assert int(m.group("distinct")) == shape[name]["distinct_watermark_values"]
        assert int(m.group("newest")) == shape[name]["rows_at_the_newest_watermark"]


def test_the_substitution_claim_in_prose_is_the_measured_gap(root, manifest):
    """The two numbers that carry the day's argument are written out in a sentence.

    A figure in prose is the one a gate cannot see, which is why it has its own check.
    """
    text = readme(root)
    gap = manifest["incremental_load"]["closest_quantity_pair"]["gap"]
    arms = {a["arm"]: a for a in manifest["incremental_load"]["arms"]}
    assert "sum moves by {} against a total of".format(gap) in text
    assert arms["substituted_one_row"]["variance_on_arrival"] == gap
    baseline = manifest["unit_drift"]["baseline_control_total"]
    assert "{:,}".format(baseline) in text


def test_the_azure_fence_is_the_azure_section_of_the_manifest(root, manifest):
    az = manifest["azure_configuration"]
    text = readme(root)
    assert "azure configuration {} files {} blocks {} activities, {} findings".format(
        az["tf_files"], az["blocks"], az["pipeline_activities"],
        az["findings_on_the_committed_configuration"]
    ) in text
    assert "azure rules {} of which {} read two collections, {} fully covered".format(
        az["rules"], az["rules_reading_two_collections"],
        az["rules_with_full_collection_coverage"]
    ) in text
    assert "azure defects {} planted {} refused {} naming the reason, {} trip a second rule".format(
        az["defects"], az["defects_refused"], az["defects_naming_the_expected_reason"],
        az["defects_that_trip_a_second_rule"]
    ) in text


def test_the_rule_count_in_prose_matches_the_manifest(root, manifest):
    """Spelled out numbers in prose, which no fence gate can reach.

    Matched against the lower cased document because one of these phrases opens a
    sentence. Lower casing is the smaller compromise. The alternative is writing the
    prose around the gate, which is how a document ends up reading like a test fixture.
    """
    az = manifest["azure_configuration"]
    text = readme(root).lower()
    assert "so {} rules read the files as text".format(_spelled(az["rules"])) in text
    assert "{} rules read two collections".format(_spelled(az["rules_reading_two_collections"])) in text


ONES = (
    "zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
    "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen",
    "seventeen", "eighteen", "nineteen",
)
TENS = ("", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety")


def _spelled(n):
    """Spell a number the way the prose in the README spells it.

    This was a dict stopping at ten and the rule count reached fourteen, so the check
    raised KeyError on a README that was correct. That is the 10-31 fact arriving
    through a different door: a check that cannot describe the repository it grades
    argues for keeping the repository small. It now covers anything up to ninety nine,
    which is well past where either rule set is going.
    """
    if n < 0 or n > 99:
        raise ValueError("no spelling for {}".format(n))
    if n < 20:
        return ONES[n]
    tens, ones = divmod(n, 10)
    return TENS[tens] if not ones else "{} {}".format(TENS[tens], ONES[ones])




def test_the_spelling_helper_covers_the_range_the_prose_uses():
    """The helper is a check's own dependency, so it gets graded like anything else."""
    assert _spelled(9) == "nine"
    assert _spelled(10) == "ten"
    assert _spelled(14) == "fourteen"
    assert _spelled(20) == "twenty"
    assert _spelled(42) == "forty two"


def test_the_tolerance_in_prose_is_the_loader_constant(root, manifest):
    from ingest import loader

    text = readme(root)
    assert "tolerance is {} and it is not doing any work".format(loader.TOLERANCE) in text
    assert manifest["incremental_load"]["tolerance"] == loader.TOLERANCE
    assert manifest["incremental_load"]["source_and_loader_totals_agree_exactly"] is True


def test_the_capture_date_in_the_prose_is_the_capture(root, capture):
    from ingest import doc_dates

    found = doc_dates.disagreements(readme(root), probe(root), capture)
    assert found == [], found


def test_every_planted_move_of_the_capture_date_is_refused(root, capture):
    from ingest import doc_dates

    rows = doc_dates.grade(readme(root), probe(root), capture)
    assert len(rows) == len(doc_dates.DATE_DEFECTS)
    for row in rows:
        assert row["planted"], row
        assert row["refused"], row
        assert row["expected_detail_found"], row


def test_the_derived_on_line_is_the_manifest(root, manifest):
    text = readme(root)
    match = re.search(r"derived on (\d{4}-\d{2}-\d{2}) by `scripts/measure\.py`", text)
    assert match, "the README no longer says when its counts were derived"
    assert match.group(1) == manifest["measured_on"]


def test_the_date_fence_is_the_document_date_section(root, manifest):
    dd = manifest["document_dates"]
    line = "capture date {} held in {} places, {} disagree, {} of {} moves refused".format(
        dd["capture_date"], dd["copies"], dd["disagreements_on_the_committed_files"],
        dd["arms_refused"], dd["arms"],
    )
    assert line in readme(root)


def test_the_stage_fence_is_the_arms_the_manifest_holds(root, manifest):
    """Every row of the stage arm table in the prose is the manifest's own row.

    Same mechanism as the connector fence. The table is the script's output and never a
    tidier version of it, which is the 2026-11-22 rule, so the fence is compared line for
    line rather than searched for numbers.
    """
    text = (root / "README.md").read_text(encoding="utf-8")
    sl = manifest["stage_loads"]
    for arm in sl["arms"]:
        line = "  {:<28} {:<16} {:>4} {:>4} {:>4} {:>6} {:>6} {:>11} {:>4} {}".format(
            arm["arm"], arm["on_error"], arm["files_loaded"], arm["files_skipped"],
            arm["files_failed"], arm["rows_parsed"], arm["rows_loaded"],
            "none" if arm["variance"] is None else arm["variance"],
            arm["duplicate_keys"], arm["verdict"],
        )
        assert line in text, arm["arm"]
    assert "  {} arms, {} pass, {} no_op, {} break".format(
        sl["arms_total"], sl["arms_passing"], sl["arms_no_op"], sl["arms_breaking"]
    ) in text


def test_the_duplication_lines_in_the_prose_are_the_manifest(root, manifest):
    """The three figures the day turned on, each gated against the run that made it."""
    text = (root / "README.md").read_text(encoding="utf-8")
    sl = manifest["stage_loads"]
    across = sl["second_name_across_two_copies"]
    over = sl["overwritten_in_place_across_two_copies"]
    assert "  one COPY carrying the resend too: {} rows loaded, variance {}, {} duplicate" \
        " keys".format(
            sl["one_copy_rows_loaded"], sl["one_copy_variance"], sl["one_copy_duplicate_keys"]
        ) in text
    assert "  the resend on a later COPY: {} copies, {} rows audited, absolute variance" \
        " {}, {} audit rows breaking".format(
            across["copies"], across["audited_rows_loaded"],
            across["audited_absolute_variance"], across["audit_rows_reporting_a_break"],
        ) in text
    assert "  and the target holds {} rows over {} distinct keys".format(
        across["rows_in_target"], across["distinct_keys_in_target"]
    ) in text
    assert "  a file overwritten in place: {} rows audited over {} distinct keys, {}" \
        " audit rows breaking".format(
            over["audited_rows_loaded"], over["distinct_keys_in_target"],
            over["audit_rows_reporting_a_break"],
        ) in text


def test_the_snowflake_fence_is_the_snowflake_section_of_the_manifest(root, manifest):
    text = (root / "README.md").read_text(encoding="utf-8")
    sf = manifest["snowflake_configuration"]
    assert "snowflake rules {} of which {} read two collections, {} fully covered, {}" \
        " findings on the committed configuration".format(
            sf["rules"], sf["rules_reading_two_collections"],
            sf["rules_with_full_collection_coverage"],
            sf["findings_on_the_committed_configuration"],
        ) in text
    assert "snowflake defects {} of which {} planted {} refused {} naming the reason," \
        " {} trip a second rule".format(
            sf["defects"], sf["defects_planted"], sf["defects_refused"],
            sf["defects_naming_the_expected_reason"],
            sf["defects_that_trip_a_second_rule"],
        ) in text


def test_the_snowflake_rule_count_in_prose_matches_the_manifest(root, manifest):
    """The spelled out count in the sentence, not only the figure in the fence.

    The Azure half of this file learned the hard way that a number appears twice in a
    README and only one of the two is gated. The prose is the copy a reader believes.
    """
    text = (root / "README.md").read_text(encoding="utf-8")
    sf = manifest["snowflake_configuration"]
    assert "So {} rules read the HCL and the SQL as text".format(
        _spelled(sf["rules"])
    ) in text


def test_the_deprecation_count_in_prose_is_the_number_that_was_fixed(root):
    """Four, and the four are named in the next sentence rather than only counted.

    A count with nothing behind it is the shape of a number nobody can check. This
    cannot be gated against a manifest because terraform is absent where the suite runs,
    so the check is that the prose names as many as it claims.
    """
    # Whitespace folded before the search. The first version of this check compared raw
    # text and a rewrap put a line break inside "generic file format", so a correct
    # README failed on where a word landed rather than on what it said.
    text = " ".join((root / "README.md").read_text(encoding="utf-8").split())
    assert "reported four deprecated resources" in text
    named = [
        "generic storage integration",
        "generic file format",
        "generic stage",
        "primary key block",
    ]
    for phrase in named:
        assert phrase in text, phrase
    assert len(named) == 4


def test_the_readme_says_the_stage_figures_come_from_a_model(root):
    """The honesty line, gated.

    Every figure in that section is a property of a local model and not of Snowflake. A
    section that drops the word reads as a measurement against a warehouse.
    """
    text = (root / "README.md").read_text(encoding="utf-8")
    section = text.split("## What the per load reconciliation can see")[1]
    section = section.split("## ")[0]
    assert "local model" in section
    assert "not a Snowflake run" in section


def test_the_preview_feature_claim_names_both_resources(root, manifest):
    """The claim that validate accepted a configuration it cannot apply.

    The two resource names are the evidence and the count in the rule module is the
    other half, so the prose and the module have to agree about how many there are.
    """
    from ingest import snowflake_rules

    text = (root / "README.md").read_text(encoding="utf-8")
    for name in snowflake_rules.PREVIEW_RESOURCES:
        assert "`{}`".format(name) in text, name
    assert manifest["snowflake_configuration"]["preview_resources_in_use"] == len(
        snowflake_rules.PREVIEW_RESOURCES
    )


def test_the_cost_fence_is_the_cost_section_of_the_manifest(root, manifest):
    """Every line of the cost fence against the manifest, by value.

    The fence is the script's stdout and never a tidier version of it, which is the
    2026-11-22 decision. So the comparison is against the printer rather than against
    a reading of the numbers.
    """
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "measure_for_readme", root / "scripts" / "measure.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    lines = mod.report_lines(manifest)
    body = readme(root)

    cost_lines = [
        l for l in lines
        if l.startswith(("market series", "standard costs within", "cost variance arms"))
        or l.startswith("  items below theoretical")
    ]
    assert cost_lines
    for line in cost_lines:
        assert line in body, line

    for row in manifest["cost_variance"]["agreement"]:
        rendered = "  {:<12} {:>8} {:>10} {:>12}".format(
            row["item_code"], row["standard_unit_cost"], row["reference_unit_price"],
            row["share_apart"])
        assert rendered in body, rendered

    for arm in manifest["cost_variance"]["arms"]:
        tt = arm["totals"]
        rendered = "  {:<26} {:>8} {:>9} {:>8} {:>13} {:>10} {:>12} {:>12} {:>12}".format(
            arm["arm"], arm["basis_suspects"], arm["unpriced_menu_items"],
            arm["egg_price_gap_share"], tt["theoretical_cost"], tt["actual_cost"],
            tt["usage_variance"], tt["price_variance"], tt["unaccounted"])
        assert rendered in body, rendered


def test_the_dbt_fence_is_the_dbt_section_of_the_manifest(root, manifest):
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "measure_for_readme_dbt", root / "scripts" / "measure.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    body = readme(root)
    dbt_lines = [l for l in mod.report_lines(manifest) if l.startswith("dbt ")]
    assert len(dbt_lines) == 3
    for line in dbt_lines:
        assert line in body, line


def test_the_prose_claim_about_the_egg_gap_is_the_measured_arms(root, manifest):
    """The two percentages in the prose derive from the committed and control arms.

    A sentence naming a figure the arms do not hold is the specific failure this
    repository guards against, so the sentence is checked rather than read.
    """
    arms = {a["arm"]: a for a in manifest["cost_variance"]["arms"]}
    committed = abs(arms["committed"]["egg_price_gap_share"]) * 100
    dropped = abs(arms["basis_conversion_dropped"]["egg_price_gap_share"]) * 100
    body = readme(root)
    assert "minus {:.1f} percent".format(committed) in body
    assert "minus {:.1f} percent".format(dropped) in body


def test_the_agreement_claim_in_the_prose_is_the_manifest(root, manifest):
    cv = manifest["cost_variance"]
    body = readme(root)
    assert cv["standard_costs_within_two_percent_of_market"] == 4
    assert "Four of the six standard costs" in body
    low, high = cv["generator_price_multiplier"]
    assert "{} to {} of the standard cost".format(low, high) in body


def test_the_basis_threshold_in_the_prose_is_the_constant(root, manifest):
    from ingest import cost as _cost

    body = readme(root)
    assert manifest["cost_variance"]["basis_suspect_threshold"] == _cost.BASIS_SUSPECT_SHARE
    assert "threshold of {}".format(_cost.BASIS_SUSPECT_SHARE) in body


def test_the_readme_names_the_dbt_commands_that_were_actually_run(root):
    """A command in the README is one a run executed, and the control beside it.

    A parse that passes reads identically whether the project resolved or whether it
    never ran, so the planted defect's exit code is published with it.
    """
    body = readme(root)
    assert "dbt parse --profiles-dir . --target duckdb" in body
    assert "dbt parse --profiles-dir . --target snowflake" in body
    assert "dbt/fixtures/undeclared_source" in body
    assert (root / "dbt" / "fixtures" / "undeclared_source" / "dbt_project.yml").exists()


def test_the_two_reading_table_is_the_two_committed_window_manifests(root):
    """Both columns derived, neither typed.

    The first is the capture's own probe manifest and the second is a dated window
    manifest taken with --windows-only, which never replaces the capture. A table of
    numbers somebody transcribed is the thing this check exists to refuse, and the
    whole point of that table is that the numbers move.
    """
    import json as _json

    first = _json.loads(
        (root / "measurements" / "usda-probe.json").read_text(encoding="utf-8")
    )
    second = _json.loads(
        (root / "measurements" / "usda-windows-2026-12-05.json").read_text(
            encoding="utf-8"
        )
    )
    a = {str(w["window"]): w["reports"] for w in first["windows"]}
    b = {str(w["window"]): w["reports"] for w in second["windows"]}
    body = readme(root)

    header = "window        {:>12} {:>12}".format(
        first["captured_on"], second["measured_on"]
    )
    assert header in body, header
    for key in ("current_date", "1", "2", "7", "30"):
        line = "{:<12} {:>12} {:>12}".format(key, a[key], b[key])
        assert line in body, line

    # And the claim the prose makes about the pair, rather than a number beside it.
    assert a["1"] != b["1"]
    assert b["1"] < b["2"]


def test_the_second_window_manifest_did_not_replace_the_capture(root):
    """A re-probe that overwrites the capture moves every figure this document derives.

    So the dated window manifest records that it left the capture alone, and the
    capture's own date is still the one the document publishes.
    """
    import json as _json

    second = _json.loads(
        (root / "measurements" / "usda-windows-2026-12-05.json").read_text(
            encoding="utf-8"
        )
    )
    assert second["capture_replaced"] is False
    assert second["reproducible"] is False
    capture = _json.loads(
        (root / "fixtures" / "usda-published-7.json").read_text(encoding="utf-8")
    )
    from ingest import doc_dates

    assert doc_dates.capture_date(capture) == "2026-11-26"


def test_the_readme_does_not_argue_from_the_size_of_a_window(root):
    """The sentence that was there and had to go.

    It read that the thirty day window holds 957 against 242 in the last day, so a
    month is not four times a week. The second reading answered 961 against 15, which
    would have made it sixty four times a week. The ratio was never a property of the
    service.
    """
    body = readme(root)
    assert "a month is not four times a week" not in body
    assert "Do not read anything into the size of a window" in body
