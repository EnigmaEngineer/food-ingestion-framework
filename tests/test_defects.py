"""Two sided grading of the contract rules.

A rule reading two collections carries two planted defects, one per collection. The
reason is that a single edit can empty one collection and fill another, so the rule
refuses it for two independent reasons and neither of them is graded. The coverage
check below is what makes that mechanical rather than remembered.
"""

from ingest import contract, defects


def test_every_defect_is_refused_by_the_rule_it_was_planted_for(contracts):
    for source_id, doc in sorted(contracts.items()):
        for row in defects.grade_defects(doc):
            if not row["planted"]:
                continue
            assert row["refused"], "{} {}".format(source_id, row["defect"])
            assert row["expected_detail_found"], "{} {}".format(source_id, row["defect"])


def test_every_rule_has_a_defect_per_collection_it_reads():
    cov = defects.coverage()
    for rule, collections in contract.RULES:
        entry = cov[rule.__name__]
        assert entry["collections_covered"] >= collections, rule.__name__


def test_the_two_watermark_defects_fail_for_different_reasons():
    doc = {
        "source_id": "s",
        "connector": "http_public",
        "schedule": "0 * * * *",
        "watermark_column": "seen_at",
        "target": {"schema": "raw", "table": "s"},
        "primary_key": ["seen_at"],
        "required": ["seen_at"],
        "columns": [{"name": "seen_at", "type": "timestamp"}],
    }
    removed = contract.the_watermark_column_is_declared_and_orderable(
        defects.watermark_column_removed({**doc, "columns": [dict(c) for c in doc["columns"]]})
    )
    unordered = contract.the_watermark_column_is_declared_and_orderable(
        defects.watermark_column_not_orderable({**doc, "columns": [dict(c) for c in doc["columns"]]})
    )
    assert removed and unordered
    assert removed[0] != unordered[0]


def test_an_unplantable_defect_is_reported_rather_than_skipped(contracts):
    doc = contracts["usda_market_reports"]
    rows = defects.grade_defects(doc)
    unplanted = [r for r in rows if not r["planted"]]
    assert unplanted, "this contract declares no quantity so four defects cannot be planted"
    assert all(r["reason"] for r in unplanted)
    assert all(not r["refused"] for r in unplanted)


def test_the_defect_table_names_a_rule_that_exists():
    for rule_name, _, _, _ in defects.DEFECTS:
        assert rule_name in contract.RULES_BY_NAME
