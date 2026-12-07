"""Compare the whole printed block against the manifest, line for line.

The checks that graded this script's printing used to grep two numbers out of standard
output. A mutation sweep then left most of its survivors inside the printing function,
because a format string, a field choice or a boolean could all be changed without moving
either of the two numbers anybody looked at.

The format strings below are written out a second time on purpose. That duplication is
the mechanism. An edit to a width, a label or a field name in the script now disagrees
with the copy here and the check fails. It is the one place in this repository where
saying the same thing twice is the point rather than a smell.

Nothing here reads the committed manifest. The script is run into a temporary path and
the block it printed is compared against the manifest that same run wrote.
"""

import json
import subprocess
import sys
from pathlib import Path


def run(root, out):
    proc = subprocess.run(
        [sys.executable, str(root / "scripts" / "measure.py"), "--out", str(out)],
        cwd=str(root),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(Path(out).read_text(encoding="utf-8")), proc.stdout


def expected(m):
    c, d, r = m["contracts"], m["planted_defects"], m["contract_rules"]
    g, u, ct = m["generators"], m["usda_catalogue"], m["control_table"]
    il, ws, az = m["incremental_load"], m["watermark_source"], m["azure_configuration"]
    dd, ca = m["document_dates"], m["connector_arrivals"]

    out = []
    out.append("contracts %d columns %d findings %d" % (
        c["contracts"], c["total_columns"], c["total_findings"]))
    out.append("rules %d of which %d read two collections, %d fully covered" % (
        r["rules"], r["rules_reading_two_collections"],
        r["rules_with_full_collection_coverage"]))
    out.append("planted defects %d of %d pairs, %d refused, %d with the expected detail" % (
        d["planted"], d["pairs"], d["refused"], d["expected_detail_found"]))
    out.append("generated rows sales %d invoices %d counts %d recipe %d" % (
        g["pos_sales_rows"], g["supplier_invoice_rows"], g["inventory_count_rows"],
        g["recipe_lines"]))
    out.append("unit drift arms")
    out.append("  arm                  factor     rows  caught  share   control total ratio")
    for a in m["unit_drift"]["arms"]:
        out.append("  %-20s %7s %7s %7s %7s %21s" % (
            a["arm"], a["factor"], a["rows"], a["rows_caught_by_range"],
            a["share_caught"], a["control_total_ratio"]))

    out.append("incremental load, %d rows in the source, tolerance %s" % (
        il["source_rows"], il["tolerance"]))
    out.append(
        "  arm                        arrived  landed  rowvar     on arrival  after quarantine")
    for a in il["arms"]:
        out.append("  %-26s %7s %7s %6s %14s %17s" % (
            a["arm"], a["rows_arrived"], a["rows_landed"], a["row_count_variance"],
            a["variance_on_arrival"], a["variance_after_quarantine"]))
    pair = il["closest_quantity_pair"]
    out.append("  closest quantity pair rows %d and %d, gap %s" % (
        pair["lost_index"], pair["duplicated_index"], pair["gap"]))
    out.append("  source and loader totals agree exactly %s" % (
        il["source_and_loader_totals_agree_exactly"],))
    for label, row in sorted(il["late_arrival_race"].items()):
        out.append("  a row arriving mid load %-18s %-6s rowvar %3s variance %s" % (
            label, row["verdict"], row["row_count_variance"], row["variance_on_arrival"]))

    out.append("watermark source over %d runs per setting" % ws["runs_per_setting"])
    out.append("  source             watermark   gate   ever landed  lost for good")
    for row in ws["results"]:
        if "watermark_from" not in row:
            out.append("  %-18s rows %d distinct stamps %d at the newest %d" % (
                row["source_id"], row["rows"], row["distinct_watermark_values"],
                row["rows_at_the_newest_watermark"]))
        else:
            out.append("  %-18s %-11s %-6s %11s %14s" % (
                row["source_id"], row["watermark_from"], str(row["reconciliation_gate"]),
                row["rows_ever_landed"], row["rows_lost_for_good"]))

    out.append(
        "catalogue rows %d titles %d periods with a second publish %d corrections %d" % (
            u["capture_rows"], u["distinct_titles"],
            u["periods_carrying_more_than_one_publish"], u["corrections"]))
    out.append("price rows status %s" % (u["price_rows_status"],))
    out.append("control table sources %d loads %d variance %s" % (
        ct["sources_registered"], ct["loads_audited"], ct["reconciliation_variance"]))
    out.append("azure configuration %d files %d blocks %d activities, %d findings" % (
        az["tf_files"], az["blocks"], az["pipeline_activities"],
        az["findings_on_the_committed_configuration"]))
    out.append("azure rules %d of which %d read two collections, %d fully covered" % (
        az["rules"], az["rules_reading_two_collections"],
        az["rules_with_full_collection_coverage"]))
    out.append("azure defects %d planted %d refused %d naming the reason, %d trip a second rule" % (
        az["defects"], az["defects_refused"], az["defects_naming_the_expected_reason"],
        az["defects_that_trip_a_second_rule"]))
    out.append("capture date %s held in %d places, %d disagree, %d of %d moves refused" % (
        dd["capture_date"], dd["copies"], dd["disagreements_on_the_committed_files"],
        dd["arms_refused"], dd["arms"]))

    out.append("connector arrivals, %d invoice rows and %d order rows, pages of %d" % (
        ca["invoice_rows"], ca["order_rows"], ca["page_size"]))
    out.append(
        "  arm                            scope        arr land decl rowvar"
        "     variance recon verdict")
    for a in ca["arms"]:
        out.append("  %-30s %-12s %3s %4s %4s %6s %12s %5s %s" % (
            a["arm"], a["declaration_scope"], a["rows_arrived"], a["rows_landed"],
            a["declared_rows"], a["row_count_variance"], a["variance_on_arrival"],
            a["reconciled"], a["verdict"]))
    for refusal in ca["reader_refusals"]:
        out.append("  %-30s refused by the reader %s" % (
            refusal["arm"], refusal["refused_by_reader"]))
    out.append(
        "  %d arms, reconciliation caught %d, missed %d, of which %d were flagged"
        " by the key check" % (
            ca["arms_total"], ca["arms_reconciliation_caught"],
            ca["arms_reconciliation_missed"],
            ca["arms_missed_but_flagged_by_key_check"]))

    sl, sf = m["stage_loads"], m["snowflake_configuration"]
    out.append(
        "stage loads, a model of COPY INTO and not a Snowflake run, %d rows in a day"
        " declaring %s" % (sl["source_rows_in_one_day"], sl["declared_total"]))
    out.append(
        "  arm                          on_error         load skip fail parsed loaded"
        "    variance dupk verdict")
    for a in sl["arms"]:
        out.append("  %-28s %-16s %4s %4s %4s %6s %6s %11s %4s %s" % (
            a["arm"], a["on_error"], a["files_loaded"], a["files_skipped"],
            a["files_failed"], a["rows_parsed"], a["rows_loaded"],
            "none" if a["variance"] is None else a["variance"],
            a["duplicate_keys"], a["verdict"]))
    out.append("  %d arms, %d pass, %d no_op, %d break" % (
        sl["arms_total"], sl["arms_passing"], sl["arms_no_op"], sl["arms_breaking"]))
    across, over = sl["second_name_across_two_copies"], sl["overwritten_in_place_across_two_copies"]
    out.append(
        "  one COPY carrying the resend too: %d rows loaded, variance %s, %d duplicate"
        " keys" % (sl["one_copy_rows_loaded"], sl["one_copy_variance"],
                   sl["one_copy_duplicate_keys"]))
    out.append(
        "  the resend on a later COPY: %d copies, %d rows audited, absolute variance %s,"
        " %d audit rows breaking" % (
            across["copies"], across["audited_rows_loaded"],
            across["audited_absolute_variance"], across["audit_rows_reporting_a_break"]))
    out.append("  and the target holds %d rows over %d distinct keys" % (
        across["rows_in_target"], across["distinct_keys_in_target"]))
    out.append(
        "  a file overwritten in place: %d rows audited over %d distinct keys, %d audit"
        " rows breaking" % (
            over["audited_rows_loaded"], over["distinct_keys_in_target"],
            over["audit_rows_reporting_a_break"]))
    out.append(
        "snowflake rules %d of which %d read two collections, %d fully covered, %d"
        " findings on the committed configuration" % (
            sf["rules"], sf["rules_reading_two_collections"],
            sf["rules_with_full_collection_coverage"],
            sf["findings_on_the_committed_configuration"]))
    out.append(
        "snowflake defects %d of which %d planted %d refused %d naming the reason, %d"
        " trip a second rule" % (
            sf["defects"], sf["defects_planted"], sf["defects_refused"],
            sf["defects_naming_the_expected_reason"],
            sf["defects_that_trip_a_second_rule"]))
    cv, db = m["cost_variance"], m["dbt_project"]
    out.append(
        "market series %d rows %d months %d newest %s, bases needing conversion %d" % (
            cv["price_series"], cv["price_rows_in_the_capture"], cv["months_covered"],
            cv["newest_month"], cv["bases_needing_conversion"]))
    out.append("standard costs within two percent of market %d of %d" % (
        cv["standard_costs_within_two_percent_of_market"], len(cv["agreement"])))
    out.append("  item         standard  reference  share apart")
    for a in cv["agreement"]:
        out.append("  %-12s %8s %10s %12s" % (
            a["item_code"], a["standard_unit_cost"], a["reference_unit_price"],
            a["share_apart"]))
    out.append("cost variance arms")
    out.append(
        "  arm                        suspects  unpriced  egg gap   theoretical"
        "     actual    usage var    price var  unaccounted")
    for a in cv["arms"]:
        tt = a["totals"]
        out.append("  %-26s %8s %9s %8s %13s %10s %12s %12s %12s" % (
            a["arm"], a["basis_suspects"], a["unpriced_menu_items"],
            a["egg_price_gap_share"], tt["theoretical_cost"], tt["actual_cost"],
            tt["usage_variance"], tt["price_variance"], tt["unaccounted"]))
    out.append("  items below theoretical usage %d, unaccounted share of total %s" % (
        cv["items_below_theoretical_usage"],
        cv["unaccounted_share_of_total_variance"]))
    out.append(
        "dbt models %d seeds %d source tables %d source columns %d model schemas %d" % (
            db["models"], db["seeds"], db["source_tables"], db["source_columns"],
            db["model_schemas"]))
    out.append(
        "dbt rules %d of which %d reconcile against the warehouse, %d fully covered,"
        " %d findings" % (
            db["rules"], db["reconciliation_rules"],
            db["rules_with_full_collection_coverage"],
            db["findings_on_the_committed_project"]))
    out.append(
        "dbt defects %d of which %d planted %d refused %d naming the reason, %d"
        " trip a second rule" % (
            db["defects"], db["defects_planted"], db["defects_refused"],
            db["defects_naming_the_expected_reason"],
            db["defects_that_trip_a_second_rule"]))

    dq = m["drift_quarantine"]
    out.append(
        "drift baseline from %d rows over %d groups, arms graded over %d rows" % (
            dq["baseline_built_from_rows"], dq["baseline_groups"],
            dq["arms_graded_over_rows"]))
    out.append("drift arms")
    out.append(
        "  arm                         rows  range  unperm  change  ident   base"
        "  landed   quar   held")
    for arm in dq["arms"] + dq["cold_chain"]["arms"]:
        out.append(
            "  %-26s %5d %6d %7d %7d %6d %6d %7d %6d %6s" % (
                arm["arm"], arm["rows"], arm["rows_out_of_range"],
                arm["unpermitted_declared_unit"], arm["declared_unit_change"],
                arm["identity_break"], arm["baseline_shift_groups"],
                arm["rows_landed"], arm["rows_quarantined"],
                str(arm["held"]).lower()))
    out.append(
        "  drifted arms %d, caught by nothing %d, clean arms %d of which %d landed"
        " every row" % (
            dq["drifted_arms"], dq["drifted_arms_caught_by_nothing"],
            dq["clean_arms"], dq["clean_arms_that_landed_every_row"]))
    out.append(
        "quarantine policy %d kinds of which %d hold the batch, %d advisory, an"
        " unlisted kind holds the batch %s" % (
            dq["policy_kinds"], dq["policy_kinds_holding_the_batch"],
            dq["advisory_kinds"],
            str(dq["unknown_kind_disposition"] == "hold_batch").lower()))
    out.append(
        "invoice quantity total spans families %s, cross family %s" % (
            ", ".join(dq["quantity_total_families"]),
            str(dq["quantity_total_is_cross_family"]).lower()))
    out.append(
        "cold chain %d rows of which %d report celsius, temperature additive %s" % (
            dq["cold_chain"]["rows"], dq["cold_chain"]["rows_reporting_celsius"],
            str(dq["cold_chain"]["temperature_family_is_additive"]).lower()))

    ob = m["onboarding"]
    out.append(
        "onboarding %d sources, %d configuration only, %d needed a module change" % (
            ob["sources_onboarded"], ob["configuration_only"],
            ob["needed_a_module_change"]))
    out.append("  source                 yaml  cols  modules  refused before")
    for row in ob["per_source"]:
        out.append("  %-22s %4d %5d %8d %15d" % (
            row["source_id"], row["yaml_lines"], row["columns_declared"],
            row["modules_changed"],
            row["findings_against_the_earlier_unit_table"]))

    bc = m["band_calibration"]
    out.append(
        "band calibration %d seeds, %d day halves, band %s to %s on %s" % (
            bc["seeds"], bc["day_halves"], bc["band"][0], bc["band"][1],
            bc["banded_column"]))
    out.append("  column           comparisons      min      p05   median      p95      max  outside")
    for name in sorted(bc["per_column"]):
        col = bc["per_column"][name]
        out.append("  %-14s %12d %8s %8s %8s %8s %8s %8d" % (
            name, col["comparisons"], col["min"], col["p05"], col["median"],
            col["p95"], col["max"], bc["clean_ratios_outside_the_band"][name]))
    out.append(
        "  unit confusion factors %s and %s, band available for %s, unavailable for"
        " %s" % (
            bc["unit_confusion_factors"]["lb_read_as_kg"],
            bc["unit_confusion_factors"]["kg_read_as_lb"],
            ", ".join(bc["band_is_available_for"]) or "nothing",
            ", ".join(bc["band_is_unavailable_for"]) or "nothing"))

    rm = m["report_model"]
    out.append(
        "report model %d tables %d measures %d relationships, %d pages %d visuals %d"
        " field bindings" % (
            rm["tables"], rm["measures"], rm["relationships"], rm["pages"],
            rm["visuals"], rm["field_bindings"]))
    out.append(
        "report rules %d with %d defects planted, %d refused, %d naming the reason,"
        " %d findings on the real report" % (
            rm["rules"], rm["defects_planted"], rm["defects_refused"],
            rm["defects_naming_their_own_defect"],
            rm["findings_on_the_real_report"]))
    out.append(
        "  warehouse tables the model may import %d, figures mapped from the python"
        " half %d" % (
            len(rm["warehouse_tables_allowed"]),
            rm["figures_mapped_from_the_python_half"]))

    cc = m["connector_cost"]
    out.append(
        "connector cost %d workflows of which %d bill per item, rates verified %s" % (
            cc["workflows"], cc["workflows_with_a_loop"],
            str(cc["rates_verified"]).lower()))
    out.append(
        "  workflow                   trigger                   idle  runs/mo"
        "   fixed  per item   at 1   at 10   at 50")
    for row in cc["per_workflow"]:
        totals = row["executions_per_month_total_at"]
        out.append(
            "  %-26s %-24s %6s %8s %7d %9d %6s %7s %7s" % (
                row["workflow"], row["trigger_type"],
                str(row["bills_when_idle"]).lower(),
                "none" if row["runs_per_month"] is None else row["runs_per_month"],
                sum(row["fixed_per_run"].values()),
                sum(row["per_item_per_run"].values()),
                "none" if totals["1"] is None else totals["1"],
                "none" if totals["10"] is None else totals["10"],
                "none" if totals["50"] is None else totals["50"]))
    for pair in cc["crossovers"]:
        out.append(
            "  %s against %s, cheaper at one item %s, equal at %s, order reverses"
            " at %s" % (
                pair["left"], pair["right"], pair["cheaper_at_one_item"],
                ", ".join(str(n) for n in pair["items_where_they_are_equal"])
                or "nothing",
                pair["items_where_the_order_reverses"]
                if pair["items_where_the_order_reverses"] is not None else "nothing"))

    td = m["teardown"]
    out.append(
        "teardown %d resources of which %d hold data, %d protected by a lifecycle"
        " block, %d rest on somebody's consent" % (
            td["resources"], td["data_bearing"],
            td["protected_by_a_lifecycle_block"], td["consent_behind_them"]))
    out.append(
        "  created by sql only %s, local control model only %s, deliberately local"
        " %s" % (
            ", ".join(td["created_by_sql_only"]) or "nothing",
            ", ".join(td["local_control_only"]) or "nothing",
            ", ".join(td["declared_local_only"]) or "nothing"))
    for item in td["detail"]:
        out.append("  %-11s %s" % (item["severity"], item["detail"]))
    return out


def test_the_printed_block_is_the_manifest_line_for_line(root, tmp_path):
    manifest, stdout = run(root, tmp_path / "m.json")
    printed = [l for l in stdout.splitlines() if not l.startswith("wrote ")]
    assert printed == expected(manifest)


def test_every_printed_number_appears_in_the_manifest(root, tmp_path):
    """A format string that invents a figure is caught here rather than by eye.

    Each printed token that parses as a number has to be a value the manifest holds
    somewhere. A width or a label can still be wrong and the previous check catches
    that. This one refuses a number with no source at all.
    """
    import re

    manifest, stdout = run(root, tmp_path / "m.json")
    values = set()

    def walk(node):
        if isinstance(node, dict):
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)
        elif isinstance(node, bool):
            values.add(str(node))
        elif isinstance(node, (int, float)):
            values.add(repr(node))
            values.add(str(node))
        elif isinstance(node, str):
            values.add(node)

    walk(manifest)
    # A date in a printed line is one manifest value and this scan would read it as
    # three, because it splits on the hyphen and takes the month for a negative integer.
    # So a date the manifest holds is removed from the line before the scan rather than
    # added to the allowed set, which would also excuse a wrong month.
    # Widened on 2026-12-05 from a full date to any manifest string that carries a
    # digit. A year-month like 2026-10 read as a negative month and an item code like
    # BF-GRND-81 read as a negative eighty one, and neither is a figure. Removing the
    # string rather than allowing the token is still the stricter choice, because a
    # wrong month or a wrong code fails the line for line check above.
    dates = sorted(
        (str(v) for v in values
         if isinstance(v, str) and re.search(r"\d", v)
         and not re.fullmatch(r"-?\d+(\.\d+)?", v)),
        key=len, reverse=True,
    )
    # The header rows are labels and the widths carry no figures.
    unsourced = []
    for line in stdout.splitlines():
        if (line.startswith("wrote ") or "arm  " in line
                or "watermark   gate" in line or "item         standard" in line):
            continue
        for known in dates:
            line = line.replace(known, "")
        for token in re.findall(r"-?\d+\.\d+|-?\d+", line):
            if token not in values and token.lstrip("-") not in values:
                unsourced.append((token, line.strip()))
    assert not unsourced, unsourced


def test_the_report_is_a_function_the_suite_can_call_without_printing(root, tmp_path):
    """report_lines returns the block so a check does not have to capture a stream."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("measure_for_report", root / "scripts" / "measure.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    manifest, stdout = run(root, tmp_path / "m.json")
    assert mod.report_lines(manifest) == [
        l for l in stdout.splitlines() if not l.startswith("wrote ")
    ]
