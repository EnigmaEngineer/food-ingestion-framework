"""Checks over what a destroy would remove, which is read rather than run.

There is no subscription to destroy from here. The useful half of a teardown is the part
that does not go, and that is readable from the configuration.
"""

import pytest

from ingest import control, snowflake_rules, teardown


@pytest.fixture(scope="module")
def cfg(root):
    return snowflake_rules.read_configuration(root / "infra")


@pytest.fixture(scope="module")
def sql_dir(root):
    return root / "infra" / "snowflake"


@pytest.fixture(scope="module")
def section(cfg, sql_dir):
    return teardown.section(cfg, control.SCHEMA, sql_dir)


def test_nothing_holding_data_is_protected_from_a_destroy(section):
    """The finding, and it is deliberate rather than an oversight to fix.

    A portfolio repository should be destroyable in one command, so adding
    prevent_destroy to everything would be the wrong answer. Knowing that the command
    takes the audit with it is the right one.
    """
    assert section["data_bearing"] > 0
    assert section["protected_by_a_lifecycle_block"] == 0
    assert any(f["severity"] == "data" for f in section["detail"])


def test_the_load_audit_is_named_separately_from_the_rest_of_the_data(section):
    """A landing table costs a reload. The audit costs the answer.

    Those are different losses and a count of data bearing resources treats them alike,
    so the audit gets a finding of its own.
    """
    evidence = [f for f in section["detail"] if f["severity"] == "evidence"]
    assert len(evidence) == 1
    assert "load_audit" in evidence[0]["detail"]
    assert "verdict" in evidence[0]["detail"]


def test_the_quarantine_and_the_baselines_exist_only_in_the_local_model(section):
    """The honest limit on everything the route does.

    Both tables were wired into the load path on 2026-12-07 and neither exists in any
    warehouse configuration. So the routing the README describes is the behaviour of the
    sqlite model, and a deployed copy of this framework would have the checks and
    nowhere to put what they set aside.
    """
    assert section["local_control_only"] == ["BASELINES", "QUARANTINE"]


def test_the_deliberately_local_tables_are_read_from_the_ddl_and_not_listed_here(section):
    """SOURCES and WATERMARKS are a decision and not a gap.

    The DDL file says so and the module reads it, so a table added to the control model
    with no entry there shows up as the gap it is rather than disappearing into a list
    somebody has to remember to extend.
    """
    assert section["declared_local_only"] == ["SOURCES", "WATERMARKS"]
    assert not set(section["declared_local_only"]) & set(section["local_control_only"])


def test_the_declaration_is_read_from_the_file_and_not_the_parsed_configuration(cfg,
                                                                               sql_dir):
    """The defect the first draft of this had.

    snowflake_rules.read_configuration strips SQL comments, because its own rules read
    DDL and a commented out column is not a column. A declaration written as a comment
    is therefore gone from that structure, and reading it there returned an empty set
    while looking right.
    """
    assert teardown.declared_local_only(sql_dir) == {"SOURCES", "WATERMARKS"}
    for sql in cfg["sql"].values():
        assert "local-only:" not in sql


def test_a_resource_whose_working_state_is_a_person_s_consent_is_named(section):
    """Destroy removes the connection and nothing records that somebody authorised it.

    The next apply then produces a workflow that looks deployed and fails at the first
    call, which is the slowest possible way to find out.
    """
    consent = [f for f in section["detail"] if f["severity"] == "consent"]
    assert len(consent) == section["consent_behind_them"]
    assert section["consent_behind_them"] == 2


def test_every_table_the_ddl_creates_is_also_a_terraform_resource(section):
    """An object created by SQL alone survives a destroy or dies with its schema.

    Either way the state stops describing the account, and the next apply collides with
    something that is already there. This comes back empty today and the check is what
    says so, because a second DDL table would otherwise arrive unnoticed.
    """
    assert section["created_by_sql_only"] == []


def test_the_lifecycle_reader_sees_a_real_prevent_destroy_block(cfg):
    """The check that keeps the count above meaningful.

    A reader that matched nothing would report zero protected resources on a
    configuration where every resource was protected, and the finding would read the
    same either way.
    """
    protected = {
        "kind": "resource",
        "type": "snowflake_table",
        "name": "guarded",
        "body": '\n  name = "GUARDED"\n  lifecycle {\n    prevent_destroy = true\n  }\n',
    }
    rows = teardown.resources({"blocks": [protected]})
    assert rows[0]["protected"] is True
    assert rows[0]["declared_name"] == "GUARDED"

    unguarded = dict(protected, body='\n  name = "PLAIN"\n')
    assert teardown.resources({"blocks": [unguarded]})[0]["protected"] is False


def test_the_resource_count_matches_the_configuration(section, cfg):
    declared = [b for b in cfg["blocks"] if b["kind"] == "resource"]
    assert section["resources"] == len(declared)


def test_every_finding_carries_a_severity_the_section_counts(section):
    counted = sum(section["findings_by_severity"].values())
    assert counted == section["findings"] == len(section["detail"])
