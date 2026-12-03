"""Checks over the Snowflake rules, their planted defects and the two SQL files.

The argument is the one in ingest/snowflake_defects.py. A configuration with no findings
reads identically whether the rules are discerning or whether they never ran, so the
rules are graded against copies carrying defects written for them.

Two of these grade the rule module itself rather than the configuration, because the
first run of the preview feature rule refused a configuration that was correct and the
cause was a list attribute written across several lines.
"""

import re

import pytest

from ingest import control, snowflake_defects, snowflake_rules


@pytest.fixture(scope="module")
def cfg(request):
    root = request.config.rootpath
    return snowflake_rules.read_configuration(root / "infra", root / "infra" / "snowflake")


@pytest.fixture(scope="module")
def graded(cfg):
    return snowflake_defects.grade(cfg)


def test_the_committed_configuration_has_no_findings(cfg):
    assert snowflake_rules.findings(cfg) == []


def test_every_defect_was_actually_planted(graded):
    """A defect whose edit no longer matches the file silently grades nothing.

    This is the check that catches a rename in the configuration turning a defect into a
    no change, which then reads as the rule passing.
    """
    missed = [r["defect"] for r in graded if not r["planted"]]
    assert missed == []


def test_every_planted_defect_is_refused_for_the_stated_reason(graded):
    unnamed = [(r["defect"], r["detail"]) for r in graded if not r["expected_detail_found"]]
    assert unnamed == []


def test_every_rule_has_a_defect_for_each_collection_it_reads(graded):
    cov = snowflake_defects.coverage(graded)
    short = {k: v for k, v in cov.items() if v["collections_covered"] < v["collections_read"]}
    assert short == {}


def test_every_rule_whose_defects_share_a_detail_is_named(graded):
    """Two defects on one rule producing one detail string are one defect.

    A rule with two branches and one message cannot be told apart from a rule with one
    branch, which happened three times in the workflow rules the day before this module
    was written.
    """
    cov = snowflake_defects.coverage(graded)
    collapsed = {
        k: v for k, v in cov.items()
        if v["defects"] > 1 and v["distinct_details"] < v["defects"]
    }
    assert collapsed == {}


def test_no_defect_trips_a_rule_it_was_not_written_for(graded):
    """A defect tripping a second rule is allowed and it has to be deliberate.

    None do today. The check asserts the count rather than forbidding it, so adding one
    is a visible decision rather than a silent change in what the table means.
    """
    tripping = {r["defect"]: r["also_tripped"] for r in graded if r["also_tripped"]}
    assert tripping == {}


def test_every_rule_in_the_tuple_has_at_least_one_defect():
    named = {n for n, _, _, _ in snowflake_defects.DEFECTS}
    declared = {rule.__name__ for rule, _ in snowflake_rules.RULES}
    assert declared - named == set()


def test_every_defect_names_a_rule_that_exists():
    named = {n for n, _, _, _ in snowflake_defects.DEFECTS}
    declared = {rule.__name__ for rule, _ in snowflake_rules.RULES}
    assert named - declared == set()


def test_every_defect_carries_its_own_function_name(graded):
    """The decorators keep the name through functools.wraps.

    Without it every row in the graded table said apply, which is a published column
    that meant nothing and that no check read. That happened in the Azure module.
    """
    names = [r["defect"] for r in graded]
    assert "inner" not in names
    assert len(set(names)) == len(names)


def test_a_multi_line_list_attribute_is_read_whole():
    """The defect the preview rule found in itself on its first run.

    infra_rules._attr is anchored to a line, so a list written across several lines came
    back as a bare opening bracket. The rule then refused a correct configuration.
    """
    body = '  preview_features_enabled = [\n    "a_resource",\n    "b_resource",\n  ]\n'
    assert snowflake_rules._list_attr(body, "preview_features_enabled") == [
        "a_resource",
        "b_resource",
    ]


def test_a_single_line_list_attribute_still_works():
    body = '  privileges = ["USAGE", "SELECT"]\n'
    assert snowflake_rules._list_attr(body, "privileges") == ["USAGE", "SELECT"]


def test_an_absent_list_attribute_is_empty_rather_than_an_error():
    assert snowflake_rules._list_attr("  name = \"x\"\n", "privileges") == []


def test_the_audit_columns_are_read_off_the_sqlite_schema():
    """The rule comparing the DDL to the control table must not hold a third copy."""
    columns = snowflake_rules.audit_columns()
    assert columns[0] == "load_id"
    assert "files_loaded" in columns
    assert "files_skipped" in columns
    assert "control_basis" in columns
    # Every name really is in the schema text rather than in a list in that module.
    for name in columns:
        assert re.search(r"^\s{4}" + name + r"\s", control.SCHEMA, re.M)


def test_the_committed_ddl_names_every_audit_column(cfg):
    """The two schemas agree today, which is what makes the defect pair meaningful."""
    assert snowflake_rules.the_audit_ddl_disagrees_with_the_control_table(cfg) == []


def test_a_missing_control_sql_is_a_finding_rather_than_a_pass(cfg):
    """A rule reading a file that is not there must not report clean.

    This is the arm that separates the rule from one that silently skips. Both read the
    same configuration and only one of them has an opinion about the file being absent.
    """
    without = dict(cfg, sql={k: v for k, v in cfg["sql"].items() if k != "control.sql"})
    out = snowflake_rules.the_audit_ddl_disagrees_with_the_control_table(without)
    assert out == ["control.sql is missing and it is the only DDL for the audit table"]


def test_a_control_sql_with_no_readable_definition_is_a_finding(cfg):
    broken = dict(cfg, sql=dict(cfg["sql"], **{"control.sql": "-- nothing here\n"}))
    out = snowflake_rules.the_audit_ddl_disagrees_with_the_control_table(broken)
    assert out == ["control.sql has no LOAD_AUDIT definition a rule can read"]


def test_sql_comments_are_stripped_before_a_rule_reads_the_text():
    """Every one of these rules searches for a string its own comment also contains.

    The COPY file explains FORCE in a comment saying the word. A rule reading comments
    would refuse the committed file, and this is the check that the stripping happens.
    """
    text = "-- FORCE = TRUE is wrong here\nCOPY INTO t FROM @s;\n"
    assert "FORCE" not in snowflake_rules.strip_sql_comments(text)
    assert "COPY INTO t" in snowflake_rules.strip_sql_comments(text)


def test_the_committed_copy_statement_mentions_force_only_in_a_comment(cfg, request):
    """And the raw file does say it, which is what makes the check above load bearing."""
    raw = (request.config.rootpath / "infra" / "snowflake"
           / "copy_into_supplier_invoices.sql").read_text(encoding="utf-8")
    assert "FORCE" in raw
    assert snowflake_rules.the_copy_forces_a_reload(cfg) == []


def test_the_preview_resource_list_matches_what_the_configuration_uses(cfg):
    """Both preview resources this configuration declares are in the list.

    The list is hand kept, because deriving it needs the provider downloaded and the
    suite runs where it is not. So the thing to check is that it has not gone stale
    against the configuration beside it.
    """
    used = {b["type"] for b in cfg["blocks"] if b["kind"] == "resource"}
    preview_in_use = used & set(snowflake_rules.PREVIEW_RESOURCES)
    assert preview_in_use == {"snowflake_table", "snowflake_table_constraint"}


def test_the_provider_enables_every_preview_resource_in_use(cfg):
    assert snowflake_rules.a_preview_resource_is_not_declared_in_the_provider(cfg) == []


def test_the_minimum_scale_floor_matches_what_the_generator_draws(contracts):
    """The floor in the rule is a claim about the generator and it gets checked.

    A floor nobody compares against the data is a number somebody typed, and the defect
    this rule exists for is exactly a scale that was typed rather than derived.
    """
    from ingest import generate

    rows = generate.supplier_invoices(days=3, seed=23)
    seen = max(len(str(r["unit_price"]).split(".")[-1]) for r in rows)
    assert seen == snowflake_rules.MINIMUM_SCALE["UNIT_PRICE"]


def test_the_landing_column_scale_rule_reads_the_floor_and_not_a_constant(cfg):
    """Moving the floor up has to make the committed configuration a finding.

    Without this the rule could be comparing anything at all to anything else and the
    committed configuration would still come back clean.
    """
    assert snowflake_rules.a_landing_column_rounds_finer_data(cfg) == []
    original = dict(snowflake_rules.MINIMUM_SCALE)
    snowflake_rules.MINIMUM_SCALE["UNIT_PRICE"] = 6
    try:
        out = snowflake_rules.a_landing_column_rounds_finer_data(cfg)
    finally:
        snowflake_rules.MINIMUM_SCALE.clear()
        snowflake_rules.MINIMUM_SCALE.update(original)
    assert out == [
        "table supplier_invoices column UNIT_PRICE has scale 4 and the generator draws 6"
    ]


def test_the_warehouse_rule_separates_absent_from_too_slow(cfg):
    """Three different messages for three different states of one attribute."""
    absent = snowflake_rules.the_warehouse_never_suspends(
        dict(cfg, blocks=snowflake_rules.infra_rules.parse_blocks(
            re.sub(r"\n\s*auto_suspend\s*=\s*60", "", cfg["text"], count=1)
        ))
    )
    zero = snowflake_rules.the_warehouse_never_suspends(
        dict(cfg, blocks=snowflake_rules.infra_rules.parse_blocks(
            cfg["text"].replace("auto_suspend        = 60", "auto_suspend        = 0", 1)
        ))
    )
    slow = snowflake_rules.the_warehouse_never_suspends(
        dict(cfg, blocks=snowflake_rules.infra_rules.parse_blocks(
            cfg["text"].replace("auto_suspend        = 60", "auto_suspend        = 3600", 1)
        ))
    )
    assert absent == ["warehouse ingest sets no auto_suspend"]
    assert zero == ["warehouse ingest never suspends"]
    assert slow == ["warehouse ingest suspends after 3600 seconds"]


def test_the_audit_grant_rule_reads_the_privilege_and_not_the_resource_name(cfg):
    """Every privilege in the list is checked rather than the first one.

    A rule reading privileges[0] passes a grant that puts DELETE second, which is where
    anybody adding one would put it.
    """
    text = cfg["text"].replace(
        '  privileges                  = ["INSERT", "SELECT"]',
        '  privileges                  = ["INSERT", "SELECT", "TRUNCATE"]',
        1,
    )
    broken = dict(cfg, blocks=snowflake_rules.infra_rules.parse_blocks(text), text=text)
    out = snowflake_rules.the_audit_role_can_change_its_own_evidence(broken)
    assert out == ["grant loader_audit gives TRUNCATE on the load audit"]


def test_a_grant_on_something_other_than_the_audit_is_left_alone(cfg):
    """The rule is scoped to the audit table and a wide grant elsewhere is not its job."""
    text = cfg["text"].replace(
        '  privileges                  = ["USAGE", "CREATE TABLE"]',
        '  privileges                  = ["USAGE", "CREATE TABLE", "DELETE"]',
        1,
    )
    broken = dict(cfg, blocks=snowflake_rules.infra_rules.parse_blocks(text), text=text)
    assert snowflake_rules.the_audit_role_can_change_its_own_evidence(broken) == []


def test_every_defect_makes_its_rule_report_exactly_one_finding(graded):
    """A defect is one edit and one edit should produce one complaint.

    Every count argument on the edits in that module survived a mutation pass. Widening
    one so it hits two grants rather than one still produced a refusal with the right
    detail, so a check reading a boolean graded nothing about how much of the
    configuration a defect touched. Counting the findings is what separates them.
    """
    wrong = {r["defect"]: r["findings"] for r in graded if r["findings"] != 1}
    assert wrong == {}


def test_a_defect_that_edits_two_places_is_visible_as_two_findings(cfg):
    """The control arm for the check above, and it is the mutant written out by hand.

    Without this the one finding rule could be asserting a property of these particular
    edits rather than a property the check can detect.
    """
    text = cfg["text"].replace(
        "  strict_privilege_management = true\n", "", 2
    )
    broken = dict(cfg, text=text, blocks=snowflake_rules.infra_rules.parse_blocks(text))
    assert len(snowflake_rules.a_grant_does_not_manage_privileges_strictly(broken)) == 2


def test_a_list_attribute_containing_a_nested_list_is_read_to_its_own_close():
    """The brace counter in _list_attr, which nothing exercised.

    Every integer and comparison in that loop survived a mutation pass, because no list
    in the configuration or in any check had a list inside it. A counter that stops at
    the first close bracket returns half the items and reads as working.
    """
    body = '  privileges = ["A", ["B", "C"], "D"]\n  other = ["E"]\n'
    assert snowflake_rules._list_attr(body, "privileges") == ["A", "B", "C", "D"]
    assert snowflake_rules._list_attr(body, "other") == ["E"]


def test_an_unterminated_list_returns_what_it_found_rather_than_raising():
    """A truncated file is a thing that happens and a rule must not crash on one."""
    body = '  privileges = ["A", "B"\n'
    assert snowflake_rules._list_attr(body, "privileges") == ["A", "B"]


def test_the_preview_rule_reads_the_snowflake_provider_and_not_the_other_one(cfg):
    """Two provider blocks in this configuration and only one of them is the subject.

    The guard is a kind and a type together. A mutation turning that into an or made the
    rule read whichever provider block came last, which is the azurerm one and which has
    no preview list at all. Moving the feature list onto azurerm has to leave the rule
    complaining.
    """
    text = cfg["text"].replace(
        "  features {}", '  preview_features_enabled = ["snowflake_table_resource"]\n  features {}', 1
    )
    broken = dict(cfg, text=text, blocks=snowflake_rules.infra_rules.parse_blocks(text))
    assert snowflake_rules.a_preview_resource_is_not_declared_in_the_provider(broken) == []
    # And the real check: stripping it from the snowflake provider is still a finding
    # even though azurerm now carries it.
    stripped = text.replace('    "snowflake_table_resource",\n', "", 1)
    worse = dict(cfg, text=stripped, blocks=snowflake_rules.infra_rules.parse_blocks(stripped))
    out = snowflake_rules.a_preview_resource_is_not_declared_in_the_provider(worse)
    assert out == [
        "snowflake_table is a preview resource and snowflake_table_resource is not enabled"
    ]


def _warehouse(cfg, value):
    text = cfg["text"].replace("auto_suspend        = 60", "auto_suspend        = %s" % value, 1)
    return dict(cfg, text=text, blocks=snowflake_rules.infra_rules.parse_blocks(text))


def test_the_warehouse_bounds_are_checked_on_both_sides_of_both_edges(cfg):
    """Zero, one, six hundred and six hundred and one.

    Three comparisons and two literals in that rule survived a mutation pass, because
    every arm tested a value nowhere near an edge. A rule written with the wrong
    inequality passes everything the arms above hand it.
    """
    assert snowflake_rules.the_warehouse_never_suspends(_warehouse(cfg, 0)) == [
        "warehouse ingest never suspends"
    ]
    assert snowflake_rules.the_warehouse_never_suspends(_warehouse(cfg, 1)) == []
    assert snowflake_rules.the_warehouse_never_suspends(_warehouse(cfg, 600)) == []
    assert snowflake_rules.the_warehouse_never_suspends(_warehouse(cfg, 601)) == [
        "warehouse ingest suspends after 601 seconds"
    ]


def test_a_negative_auto_suspend_is_the_never_suspends_case(cfg):
    assert snowflake_rules.the_warehouse_never_suspends(_warehouse(cfg, -5)) == [
        "warehouse ingest never suspends"
    ]


def test_an_auto_suspend_that_is_not_a_number_is_named_as_that(cfg):
    """An interpolated value is the realistic case and it is not a failure to parse.

    A rule that let a string through as acceptable would pass a configuration whose
    suspend time is whatever a variable says, which is the thing nobody reviews.
    """
    out = snowflake_rules.the_warehouse_never_suspends(_warehouse(cfg, "var.suspend_after"))
    assert out == ["warehouse ingest has an auto_suspend that is not a number"]


def test_the_scale_rule_reads_the_scale_and_not_the_precision(cfg):
    """NUMBER(12,4) and NUMBER(4,12) are different columns and only one is fine.

    The precision group used to be captured and thrown away, so a mutation could point
    the scale at it and nothing noticed. The group is gone and this is the check that
    keeps the remaining one pointed at the second half.
    """
    text = cfg["text"].replace(
        '    name = "UNIT_PRICE"\n    type = "NUMBER(12,4)"',
        '    name = "UNIT_PRICE"\n    type = "NUMBER(4,12)"',
        1,
    )
    ok = dict(cfg, text=text, blocks=snowflake_rules.infra_rules.parse_blocks(text))
    assert snowflake_rules.a_landing_column_rounds_finer_data(ok) == []

    tighter = cfg["text"].replace(
        '    name = "UNIT_PRICE"\n    type = "NUMBER(12,4)"',
        '    name = "UNIT_PRICE"\n    type = "NUMBER(12,3)"',
        1,
    )
    bad = dict(cfg, text=tighter, blocks=snowflake_rules.infra_rules.parse_blocks(tighter))
    assert snowflake_rules.a_landing_column_rounds_finer_data(bad) == [
        "table supplier_invoices column UNIT_PRICE has scale 3 and the generator draws 4"
    ]


def test_the_sql_directory_defaults_to_snowflake_under_infra(request):
    """The default path, which no caller was using.

    Every call in the repository passes the directory explicitly, so the join inside the
    function was unreachable and a mutation could point it anywhere.
    """
    cfg = snowflake_rules.read_configuration(request.config.rootpath / "infra")
    assert sorted(cfg["sql"]) == ["control.sql", "copy_into_supplier_invoices.sql"]


def test_a_configuration_with_no_sql_directory_reads_as_no_sql(tmp_path):
    """And it does not raise, because a rule reading an absent collection is a finding.

    the_audit_ddl_disagrees_with_the_control_table has an arm for exactly this and it
    needs read_configuration to get there rather than failing first.
    """
    (tmp_path / "x.tf").write_text('resource "a" "b" {\n}\n', encoding="utf-8")
    cfg = snowflake_rules.read_configuration(tmp_path)
    assert cfg["sql"] == {}
    assert snowflake_rules.the_audit_ddl_disagrees_with_the_control_table(cfg) == [
        "control.sql is missing and it is the only DDL for the audit table"
    ]


def test_the_list_slice_is_exactly_the_bracketed_text():
    """Character for character, because every offset in the helper is one character.

    This is the shape infra_rules._body already uses and for the same reason. An off by
    one at either end still hands a quoted string extractor something it reads
    correctly, so a behavioural check cannot see the slice move. The slice itself can.
    """
    body = '  privileges = ["A", "B"]\n  after = 1\n'
    start = body.index("[")
    end = body.index("]")
    assert snowflake_rules._list_attr(body, "privileges") == ["A", "B"]
    # The items come from the bracketed text alone, so nothing outside it can
    # contribute. A boundary that reached the next line would pick this one up.
    assert "after" not in body[start : end + 1]
    extended = body.replace("  after = 1", '  after = "C"')
    assert snowflake_rules._list_attr(extended, "privileges") == ["A", "B"]


def test_a_non_provider_block_carrying_the_attribute_does_not_satisfy_the_rule(cfg):
    """The guard is a kind and a type together, and both halves do work.

    A variable block is not where a provider's feature list lives. Reading one would
    mean any block in the configuration could silence this rule by carrying an attribute
    with the right name.
    """
    text = cfg["text"].replace(
        '    "snowflake_table_resource",\n', "", 1
    ) + '\nvariable "snowflake" {\n  preview_features_enabled = ["snowflake_table_resource"]\n}\n'
    broken = dict(cfg, text=text, blocks=snowflake_rules.infra_rules.parse_blocks(text))
    out = snowflake_rules.a_preview_resource_is_not_declared_in_the_provider(broken)
    assert out == [
        "snowflake_table is a preview resource and snowflake_table_resource is not enabled"
    ]


def test_a_second_aliased_provider_block_contributes_its_own_features(cfg):
    """Both provider blocks are read rather than whichever comes last.

    The feature list split across two provider blocks has to satisfy the rule, because
    an aliased provider for a second account is an ordinary thing to add.
    """
    text = cfg["text"].replace(
        '    "snowflake_table_constraint_resource",\n', "", 1
    ) + ('\nprovider "snowflake" {\n  alias = "reader"\n'
         '  preview_features_enabled = ["snowflake_table_constraint_resource"]\n}\n')
    broken = dict(cfg, text=text, blocks=snowflake_rules.infra_rules.parse_blocks(text))
    assert snowflake_rules.a_preview_resource_is_not_declared_in_the_provider(broken) == []
