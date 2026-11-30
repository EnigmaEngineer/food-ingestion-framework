"""Direct checks on the date coupling, with the answers written out.

The checks in test_readme.py run this rule over the committed files, which grades the
files. These grade the functions. A rule reached only through the artifacts it judges is
graded by whatever those artifacts happen to say, and the committed artifacts agree.
"""

import pytest

from ingest import doc_dates

PROSE = "`fixtures/usda-published-7.json` is a committed capture of 660 reports taken on 2026-11-26."


def test_the_capture_date_is_the_date_part_of_the_stamp():
    assert doc_dates.capture_date({"createdDate": "2026-11-26 13:54:06 MST"}) == "2026-11-26"


def test_a_capture_with_no_created_date_raises_rather_than_returning_nothing():
    for payload in ({}, {"createdDate": ""}, {"createdDate": None}):
        with pytest.raises(ValueError):
            doc_dates.capture_date(payload)


def test_a_created_date_that_is_not_a_date_raises():
    with pytest.raises(ValueError):
        doc_dates.capture_date({"createdDate": "last Thursday"})


def test_a_bare_date_with_no_time_is_accepted():
    assert doc_dates.capture_date({"createdDate": "2026-11-26"}) == "2026-11-26"


def test_the_prose_date_is_read_across_a_line_break():
    wrapped = PROSE.replace("taken on ", "taken on\n")
    assert doc_dates.prose_date(wrapped) == "2026-11-26"


def test_the_prose_date_is_none_when_the_sentence_changes_shape():
    assert doc_dates.prose_date("the capture was taken on 2026-11-26.") is None


def test_a_comma_in_the_report_count_still_matches():
    assert doc_dates.prose_date(PROSE.replace("660", "1,660")) == "2026-11-26"


def test_no_disagreement_when_all_three_agree():
    found = doc_dates.disagreements(
        PROSE, {"captured_on": "2026-11-26"}, {"createdDate": "2026-11-26 13:54:06 MST"}
    )
    assert found == []


def test_the_probe_field_is_named_when_it_is_wrong():
    found = doc_dates.disagreements(
        PROSE, {"captured_on": "2026-03-14"}, {"createdDate": "2026-11-26 00:00:00 MST"}
    )
    assert len(found) == 1
    assert "captured_on 2026-03-14" in found[0]
    assert "capture says 2026-11-26" in found[0]


def test_a_missing_probe_field_is_a_disagreement_rather_than_a_pass():
    found = doc_dates.disagreements(PROSE, {}, {"createdDate": "2026-11-26"})
    assert len(found) == 1
    assert "captured_on None" in found[0]


def test_a_vanished_prose_sentence_is_named():
    found = doc_dates.disagreements(
        "nothing here dates anything", {"captured_on": "2026-11-26"},
        {"createdDate": "2026-11-26"},
    )
    assert found == [
        "the README no longer prints a capture date in the sentence that named it"
    ]


def test_moving_the_capture_alone_puts_both_copies_wrong():
    found = doc_dates.disagreements(
        PROSE, {"captured_on": "2026-11-26"}, {"createdDate": "2026-03-14 13:54:06 MST"}
    )
    assert len(found) == 2


def test_the_three_defects_each_edit_a_different_collection():
    collections = [c for c, _, _ in doc_dates.DATE_DEFECTS]
    assert len(set(collections)) == len(collections)


def test_each_defect_fails_the_rule_with_its_own_detail():
    rows = doc_dates.grade(
        PROSE, {"captured_on": "2026-11-26"}, {"createdDate": "2026-11-26 13:54:06 MST"}
    )
    details = set()
    for row in rows:
        assert row["planted"] and row["refused"] and row["expected_detail_found"], row
        details.add(row["expected"])
    assert len(details) == len(rows)


def test_a_defect_leaves_the_caller_objects_alone():
    probe = {"captured_on": "2026-11-26"}
    capture = {"createdDate": "2026-11-26 13:54:06 MST"}
    doc_dates.grade(PROSE, probe, capture)
    assert probe == {"captured_on": "2026-11-26"}
    assert capture == {"createdDate": "2026-11-26 13:54:06 MST"}


def test_the_source_table_names_the_capture_first():
    assert doc_dates.SOURCES[0][0] == "fixtures/usda-published-7.json"
    assert doc_dates.SOURCES[0][2] == "the service"


def test_no_supplied_date_passes_the_cross_check():
    assert doc_dates.cross_check("2026-11-26", None) is None


def test_a_matching_supplied_date_passes():
    assert doc_dates.cross_check("2026-11-26", "2026-11-26") is None


def test_a_wrong_supplied_date_names_both_sides():
    out = doc_dates.cross_check("2026-11-26", "2026-03-14")
    assert "capture says 2026-11-26" in out
    assert "--measured-on says 2026-03-14" in out


def test_an_empty_supplied_date_is_not_treated_as_absent():
    assert doc_dates.cross_check("2026-11-26", "") is not None


def test_the_prose_defect_moves_the_sentence_and_leaves_other_copies_alone():
    """The README can hold that date twice and only the dated sentence is the rule's.

    This is the check the mutation pass asked for. With a count argument instead of the
    match span, replacing one occurrence and replacing two read identically on a document
    that prints the date once, so the defect was graded by nothing.
    """
    text = "Released 2026-11-26. " + PROSE + " Reviewed 2026-11-26."
    moved, _, _ = doc_dates.DATE_DEFECTS[1][1](
        text, {"captured_on": "2026-11-26"}, {"createdDate": "2026-11-26"}
    )
    assert moved.count("2026-11-26") == 2
    assert moved.count("2026-03-14") == 1
    assert "taken on 2026-03-14" in moved
    assert moved.startswith("Released 2026-11-26.")
    assert moved.endswith("Reviewed 2026-11-26.")


def test_the_prose_defect_is_a_no_op_when_the_sentence_is_gone():
    text = "nothing here dates anything"
    moved, _, _ = doc_dates.DATE_DEFECTS[1][1](
        text, {"captured_on": "2026-11-26"}, {"createdDate": "2026-11-26"}
    )
    assert moved == text
