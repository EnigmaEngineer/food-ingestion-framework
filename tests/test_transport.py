"""The damage shapes, checked against the row list rather than against a total.

A sum can be right while the rows are wrong, which is most of what the measurement in
this repository is about, so these checks look at the rows.
"""

import pytest

from ingest import generate, transport


@pytest.fixture
def rows():
    return generate.supplier_invoices()


def test_delivering_copies_rather_than_aliases(rows):
    out = transport.deliver(rows)
    out[0]["quantity"] = -1
    assert rows[0]["quantity"] != -1


def test_losing_a_row_removes_exactly_one(rows):
    out = transport.lose_row(rows, 7)
    assert len(out) == len(rows) - 1
    assert out[7] == rows[8]


def test_duplicating_a_row_puts_the_copy_next_to_the_original(rows):
    out = transport.duplicate_row(rows, 7)
    assert len(out) == len(rows) + 1
    assert out[7] == out[8] == rows[7]


def test_a_substitution_leaves_the_count_where_it_started(rows):
    out = transport.substitute_row(rows, 35, 50)
    assert len(out) == len(rows)


def test_a_substitution_repeats_the_row_the_caller_named(rows):
    out = transport.substitute_row(rows, 35, 50)
    key = (rows[50]["invoice_no"], rows[50]["invoice_line"])
    repeated = [r for r in out if (r["invoice_no"], r["invoice_line"]) == key]
    assert len(repeated) == 2


def test_a_substitution_drops_the_row_the_caller_named(rows):
    out = transport.substitute_row(rows, 35, 50)
    key = (rows[35]["invoice_no"], rows[35]["invoice_line"])
    assert not [r for r in out if (r["invoice_no"], r["invoice_line"]) == key]


def test_a_substitution_works_when_the_lost_row_comes_first(rows):
    """The index shift goes the other way here and the earlier version got it wrong."""
    out = transport.substitute_row(rows, 10, 60)
    assert len(out) == len(rows)
    lost = (rows[10]["invoice_no"], rows[10]["invoice_line"])
    kept = (rows[60]["invoice_no"], rows[60]["invoice_line"])
    assert not [r for r in out if (r["invoice_no"], r["invoice_line"]) == lost]
    assert len([r for r in out if (r["invoice_no"], r["invoice_line"]) == kept]) == 2


def test_a_substitution_works_when_the_lost_row_comes_last(rows):
    out = transport.substitute_row(rows, 60, 10)
    assert len(out) == len(rows)
    lost = (rows[60]["invoice_no"], rows[60]["invoice_line"])
    assert not [r for r in out if (r["invoice_no"], r["invoice_line"]) == lost]


def test_the_substitution_moves_the_sum_by_the_gap(rows):
    pair = transport.closest_pair(rows, "quantity")
    out = transport.substitute_row(rows, pair["lost_index"], pair["duplicated_index"])
    moved = sum(r["quantity"] for r in out) - sum(r["quantity"] for r in rows)
    assert moved == pytest.approx(pair["gap"], abs=1e-9)


def test_the_closest_pair_is_the_smallest_gap_there_is(rows):
    pair = transport.closest_pair(rows, "quantity")
    values = [r["quantity"] for r in rows]
    brute = min(
        abs(values[i] - values[j])
        for i in range(len(values))
        for j in range(len(values))
        if i != j
    )
    assert pair["gap"] == pytest.approx(brute, abs=1e-9)


def test_the_closest_pair_names_two_different_rows(rows):
    pair = transport.closest_pair(rows, "quantity")
    assert pair["lost_index"] != pair["duplicated_index"]


def test_the_closest_pair_is_ordered_by_value_not_by_position(rows):
    pair = transport.closest_pair(rows, "quantity")
    assert rows[pair["lost_index"]]["quantity"] <= rows[pair["duplicated_index"]]["quantity"]


def test_two_rows_are_enough_for_a_closest_pair():
    rows = [{"q": 1.0}, {"q": 4.5}]
    assert transport.closest_pair(rows, "q") == {
        "lost_index": 0,
        "duplicated_index": 1,
        "gap": 3.5,
    }


def test_a_tie_for_closest_takes_the_first_pair_it_finds():
    """Which pair gets reported when two are equally close, pinned on purpose.

    The published pair would otherwise be whichever one the scan happened to reach, and
    a figure in a document should not depend on that. Found by turning the comparison
    into a non strict one, which changed nothing until a tie existed.
    """
    rows = [{"q": 1.0}, {"q": 2.0}, {"q": 3.0}]
    assert transport.closest_pair(rows, "q") == {
        "lost_index": 0,
        "duplicated_index": 1,
        "gap": 1.0,
    }


def test_the_gap_is_reported_to_six_decimal_places():
    """The precision the manifest publishes, stated as a check rather than assumed."""
    rows = [{"q": 1.0}, {"q": 1.000000051}]
    pair = transport.closest_pair(rows, "q")
    assert pair["gap"] == 0.0
    assert pair["gap"] != round(1.000000051 - 1.0, 7)


def test_substituting_a_row_for_itself_changes_nothing(rows):
    """A degenerate call, and the one case where the index shift is unobservable.

    The comparison deciding the shift survives a mutation to a non strict one, because
    with both indices equal the two branches delete the original and its copy and those
    are the same row. Recorded as an equivalent mutant rather than chased.
    """
    out = transport.substitute_row(rows, 12, 12)
    assert out == rows


def test_the_copy_lands_immediately_after_the_original_whichever_side_the_loss_is(rows):
    """The ordering claim in the docstring, graded in both directions.

    The one pass rewrite makes this structural rather than arithmetic, and it is checked
    anyway, because the thing that used to carry it was a comparison no check could see.
    """
    for lost, dup in ((10, 60), (60, 10)):
        out = transport.substitute_row(rows, lost, dup)
        key = (rows[dup]["invoice_no"], rows[dup]["invoice_line"])
        at = [i for i, r in enumerate(out) if (r["invoice_no"], r["invoice_line"]) == key]
        assert len(at) == 2
        assert at[1] == at[0] + 1
