"""The dbt rules and their planted defects.

The reconciliation half is the part worth checking hardest, because it is the half
dbt parse cannot do and the half that found eleven real disagreements on its first run
against a project that parsed clean against the Snowflake adapter.
"""

from pathlib import Path

import pytest

from ingest import cost, dbt_defects, dbt_rules, snowflake_rules

ROOT = Path(__file__).resolve().parents[1]
DBT = ROOT / "dbt"


@pytest.fixture(scope="module")
def project():
    return dbt_rules.read_project(DBT)


@pytest.fixture(scope="module")
def configuration():
    return snowflake_rules.read_configuration(ROOT / "infra", ROOT / "infra" / "snowflake")


@pytest.fixture(scope="module")
def graded(project, configuration):
    return dbt_defects.grade(project, configuration)


def test_the_committed_project_has_no_findings(project, configuration):
    assert dbt_rules.findings(project, configuration) == []


def test_both_schema_files_are_read(project):
    """Keyed by relative path and not by name.

    Both models/marts/schema.yml and models/staging/schema.yml are called schema.yml,
    which is the dbt convention, and keying on the name dropped one of them. The rule
    then reported seven described models as undescribed.
    """
    keys = set(project["schema_files"])
    assert "marts/schema.yml" in keys
    assert "staging/schema.yml" in keys
    assert "sources.yml" in keys


def test_every_model_and_seed_is_described(project):
    assert dbt_rules.a_model_has_no_entry_in_a_schema_file(project) == []
    assert len(project["models"]) == 11
    assert len(project["seeds"]) == 2


def test_the_fixtures_project_is_not_read(project):
    """It carries a deliberate defect for the parse control."""
    assert "bad_source" not in project["models"]


def test_every_source_table_is_in_the_warehouse_configuration(project, configuration):
    assert dbt_rules.a_source_table_is_not_in_the_warehouse_configuration(
        project, configuration
    ) == []
    assert set(project["source_tables"]) == {
        "pos_sales", "supplier_invoices", "inventory_counts", "market_average_prices",
    }


def test_every_source_column_is_on_its_table(project, configuration):
    assert dbt_rules.a_source_column_is_not_on_the_table(project, configuration) == []


def test_the_source_columns_follow_the_contract(project):
    """The gap this reconciliation closed, pinned against the contract itself.

    The Terraform table carried a comment saying its shape follows the contract and
    four of its column names were not in the contract at all. The authority is the
    contract, so the check reads it rather than the other file.
    """
    from ingest import contract

    doc = contract.load(ROOT / "contracts" / "supplier_invoices.yaml")
    declared = {c["name"] for c in doc["columns"]}
    assert set(project["source_tables"]["supplier_invoices"]) <= declared


def test_every_model_schema_is_created_by_terraform(project, configuration):
    assert dbt_rules.a_model_schema_is_not_created_by_terraform(
        project, configuration
    ) == []
    assert set(project["declared_schemas"]) == {"staging", "marts", "reference"}


def test_the_profile_database_is_the_one_terraform_builds(project, configuration):
    assert dbt_rules.the_profile_database_is_not_the_one_terraform_builds(
        project, configuration
    ) == []
    assert dbt_rules._database_name(configuration).lower() == "foodingest_ingest"


def test_the_basis_threshold_is_one_number(project):
    """The dbt var against the Python constant, gated rather than remembered."""
    assert dbt_rules.the_basis_threshold_disagrees_with_the_python_half(project) == []
    assert "basis_suspect_share: {}".format(cost.BASIS_SUSPECT_SHARE) in project["project"]


def test_the_staging_model_divides_by_the_basis(project):
    assert dbt_rules.the_basis_division_is_missing(project) == []


def test_the_schema_override_is_present(project):
    assert dbt_rules.the_schema_override_is_absent(project) == []


def test_no_package_is_declared(project):
    """dbt deps cannot reach the registry here, so a declared package blocks every parse."""
    assert dbt_rules.packages_names_something_that_cannot_be_installed(project) == []


def test_identifiers_are_compared_case_folded(project, configuration):
    """Snowflake upper cases an unquoted name and dbt writes these in lower case.

    Without folding, every name would be reported missing and the real disagreements
    would be invisible inside the noise.
    """
    tables = dbt_rules._table_columns(configuration)
    assert "supplier_invoices" in tables
    assert "invoice_no" in tables["supplier_invoices"]


def test_the_rules_tuple_is_the_authority_on_how_many_collections_each_reads(graded):
    """One fact, one place. It was in two and the copy nobody read was the tuple.

    coverage kept its own set of which rules read two collections, so a mutation pass
    could move every count in the tuple from one to two and eleven mutants survived.
    """
    assert dbt_rules.COLLECTIONS_READ == {
        r.__name__: n for r, n in dbt_rules.RULES
    }
    for rule, _ in dbt_rules.PROJECT_RULES:
        assert dbt_rules.COLLECTIONS_READ[rule.__name__] == 1, rule.__name__
    for rule, _ in dbt_rules.RECONCILIATION_RULES:
        assert dbt_rules.COLLECTIONS_READ[rule.__name__] == 2, rule.__name__

    cov = dbt_defects.coverage(graded)
    for name, entry in cov.items():
        assert entry["collections_read"] == dbt_rules.COLLECTIONS_READ[name]


def test_the_database_name_comes_from_the_database_resource(configuration):
    """And not from whichever resource happens to be first in the text.

    A mutation pass turned the kind and type test into an or and survived, because the
    first resource block in the committed configuration answered the same way by luck.
    These two configurations put something else first.
    """
    import re as _re

    from ingest import infra_rules as _infra_rules

    text = (configuration["text"]
            .replace('resource "snowflake_database" "ingest" {',
                     'resource "snowflake_database" "ingest2" {'))
    shuffled = {
        "text": 'resource "azurerm_resource_group" "first" {\n  name = "rg-decoy"\n}\n'
                + text,
    }
    shuffled["blocks"] = _infra_rules.parse_blocks(shuffled["text"])
    assert dbt_rules._database_name(shuffled).lower() == "foodingest_ingest"

    # And a configuration that creates no database at all answers nothing rather than
    # naming the first resource it finds.
    bare = {"text": 'resource "azurerm_resource_group" "only" {\n  name = "rg"\n}\n'}
    bare["blocks"] = _infra_rules.parse_blocks(bare["text"])
    assert dbt_rules._database_name(bare) is None


def test_the_profile_rule_says_nothing_when_the_prefix_has_no_default():
    """A prefix with no default makes the built name underivable, so the rule abstains.

    Guessing there would refuse a correct profile on a configuration whose name is set
    at apply time.
    """
    from ingest import infra_rules as _infra_rules

    text = ('variable "name_prefix" {\n  type = string\n}\n'
            'resource "snowflake_database" "ingest" {\n'
            '  name = upper("${var.name_prefix}_ingest")\n}\n')
    cfg = {"text": text, "blocks": _infra_rules.parse_blocks(text)}
    assert dbt_rules._database_name(cfg) is None
    project = {"profiles": "      database: ANYTHING\n"}
    assert dbt_rules.the_profile_database_is_not_the_one_terraform_builds(
        project, cfg
    ) == []


def test_a_configuration_edit_changes_one_occurrence(configuration):
    """QUANTITY_UNIT is a column on two tables, so the count on the replace matters.

    Nothing asserted it. The grading asks whether a defect was refused and whether the
    refusal named the right reason, and breaking both tables answers yes to both. So a
    mutation pass widening the replace survived while planting twice the defect the row
    claimed. The finding count is what separates them.
    """
    assert configuration["text"].count('name = "QUANTITY_UNIT"') == 2
    broken = dbt_defects._edit_cfg(
        configuration, 'name = "QUANTITY_UNIT"', 'name = "QTY_UNIT"'
    )
    assert broken["text"].count('name = "QUANTITY_UNIT"') == 1
    assert broken["text"].count('name = "QTY_UNIT"') == 1


def test_each_defect_plants_exactly_the_findings_its_edit_should(graded):
    """One edit, one finding, except where a rule genuinely reports per item.

    A defect row saying planted and refused does not say how much it broke, and a
    defect that breaks more than it claims grades the rule against a situation nobody
    wrote down.
    """
    by_key = {(r["rule"], r["collection"]): r for r in graded}
    assert by_key[("a_source_column_is_not_on_the_table", "configuration")]["findings"] == 1
    assert by_key[("a_source_table_is_not_in_the_warehouse_configuration",
                   "configuration")]["findings"] == 1
    assert by_key[("a_model_schema_is_not_created_by_terraform",
                   "configuration")]["findings"] == 1
    assert by_key[("the_profile_database_is_not_the_one_terraform_builds",
                   "configuration")]["findings"] == 1
    for row in graded:
        assert row["findings"] >= 1, (row["rule"], row["collection"])


def test_every_defect_is_refused_by_its_own_rule(graded):
    for row in graded:
        assert row["refused"], (row["rule"], row["collection"])


def test_every_defect_is_refused_for_the_expected_reason(graded):
    """A refusal for the wrong reason passes a check that only counts refusals."""
    for row in graded:
        assert row["expected_detail_found"], (row["rule"], row["collection"], row["expected"])


def test_every_rule_has_a_defect_in_every_collection_it_reads(graded):
    cov = dbt_defects.coverage(graded)
    assert len(cov) == len(dbt_rules.RULES)
    for name, entry in cov.items():
        assert entry["collections_covered"] >= entry["collections_read"], name


def test_the_reconciliation_rules_are_broken_from_both_sides(graded):
    """Breaking the dbt side and the Terraform side are different failures."""
    for rule, _ in dbt_rules.RECONCILIATION_RULES:
        sides = {r["collection"] for r in graded if r["rule"] == rule.__name__}
        assert sides == {"project", "configuration"}, rule.__name__


def test_a_defect_helper_refuses_to_edit_what_is_not_there(project):
    """The defect this file's own module had, and it was a silent no-op.

    _rename_source_column found its table boundary with an unanchored search, so the
    boundary landed on the first column of the table rather than on the next table.
    The rename then had nothing to find, replace returned the text unchanged, and the
    rule was graded against an unedited project while the row said planted.
    """
    with pytest.raises(AssertionError):
        dbt_defects._rename_source_column(project, "no_such_column", "x")
    with pytest.raises(AssertionError):
        dbt_defects._rename_source_table(project, "no_such_table", "x")
    with pytest.raises(AssertionError):
        dbt_defects._edit(project, "project", "no such text", "x")


def test_the_rename_helper_reaches_a_column_of_the_named_table(project):
    """And the positive half, because an assertion alone does not prove the edit lands."""
    broken = dbt_defects._rename_source_column(project, "item_code", "product_id")
    assert "product_id" in broken["source_tables"]["supplier_invoices"]
    # Scoped to one table. item_code is declared under three of them.
    assert "item_code" in broken["source_tables"]["inventory_counts"]


def test_a_ref_to_a_missing_model_is_refused(project):
    broken = dbt_defects._edit_model(
        project, "fct_waste", "fct_food_cost_variance", "fct_nothing"
    )
    details = dbt_rules.a_ref_names_something_that_is_not_there(broken)
    assert any("fct_nothing" in d for d in details)


def test_the_source_parse_survives_yaml_that_no_longer_parses(project):
    """A defect planted as a string edit can leave the file invalid.

    A rule that parses first raises before it answers the question it was asked, which
    is why these rules read the text.
    """
    broken = dict(project)
    broken["schema_files"] = dict(project["schema_files"])
    broken["schema_files"]["sources.yml"] = project["schema_files"]["sources.yml"].replace(
        "    tables:", "    tables:\n      ???:"
    )
    tables = dbt_rules.source_tables(broken["schema_files"]["sources.yml"])
    assert "supplier_invoices" in tables
