"""The cost arithmetic, graded against figures worked out by hand where it matters.

The split into a usage half and a price half is the part worth checking rather than the
totals, because the totals move with the generator and the split is a claim about what
each half means.
"""

import json
from pathlib import Path

import pytest

from ingest import cost, generate, market

CAPTURE = Path(__file__).resolve().parents[1] / "fixtures" / "bls-average-prices.json"


@pytest.fixture(scope="module")
def prices():
    return market.parse(json.loads(CAPTURE.read_text(encoding="utf-8")))


@pytest.fixture(scope="module")
def rows(prices):
    built, _ = cost.build(
        generate.pos_sales(), generate.supplier_invoices(),
        generate.inventory_counts(), generate.recipe_lines(), generate.ITEMS,
        prices, market,
    )
    return built


def test_theoretical_usage_is_the_recipe_times_the_servings():
    """Worked out by hand on one item rather than against the function's own output."""
    sales = [
        {"store_id": "ST-101", "sold_at": "2026-10-01T12:00:00",
         "menu_item_id": "MENU-BURGER", "quantity_sold": 10, "net_sales": 150.0},
        {"store_id": "ST-102", "sold_at": "2026-10-01T13:00:00",
         "menu_item_id": "MENU-BURGER", "quantity_sold": 4, "net_sales": 60.0},
    ]
    usage, unpriced = cost.theoretical_usage(sales, generate.recipe_lines())
    assert unpriced == []
    # 14 burgers, half a pound of beef each.
    assert usage["BF-GRND-81"] == pytest.approx(7.0)
    # and 0.12 lb of flour each.
    assert usage["FL-APUR-50"] == pytest.approx(1.68)


def test_a_sold_menu_item_with_no_recipe_is_reported_and_not_swallowed():
    """Contributing nothing silently is how a new menu item flatters food cost."""
    sales = [{"store_id": "ST-101", "sold_at": "2026-10-01T12:00:00",
              "menu_item_id": "MENU-SPECIAL", "quantity_sold": 50, "net_sales": 900.0}]
    usage, unpriced = cost.theoretical_usage(sales, generate.recipe_lines())
    assert usage == {}
    assert unpriced == ["MENU-SPECIAL"]


def test_usage_is_the_inventory_identity_and_not_the_purchase_total(prices):
    """Opening plus purchases minus closing, checked against a hand built case."""
    invoices = [{
        "invoice_no": "INV-A-1", "invoice_line": 1, "invoiced_at": "2026-10-02T06:30:00",
        "supplier_id": "SUP-ATLANTIC", "item_code": "FL-APUR-50", "quantity": 100.0,
        "quantity_unit": "lb", "unit_price": 0.5, "extended_cost": 50.0,
    }]
    counts = [
        {"store_id": "ST-101", "counted_at": "2026-10-01T22:00:00",
         "item_code": "FL-APUR-50", "counted_quantity": 30.0, "quantity_unit": "lb"},
        {"store_id": "ST-101", "counted_at": "2026-10-08T22:00:00",
         "item_code": "FL-APUR-50", "counted_quantity": 20.0, "quantity_unit": "lb"},
    ]
    sales = [{"store_id": "ST-101", "sold_at": "2026-10-03T12:00:00",
              "menu_item_id": "MENU-BURGER", "quantity_sold": 100, "net_sales": 1500.0}]
    built, _ = cost.build(sales, invoices, counts, generate.recipe_lines(),
                          (("FL-APUR-50", "all purpose flour", "lb", 0.54),),
                          prices, market)
    row = built[0]
    assert row["purchased_quantity"] == pytest.approx(100.0)
    assert row["opening_inventory"] == pytest.approx(30.0)
    assert row["closing_inventory"] == pytest.approx(20.0)
    # 100 bought, 30 on hand at the start, 20 left. 110 used, not 100.
    assert row["actual_usage"] == pytest.approx(110.0)


def test_a_single_count_date_collapses_usage_to_purchases_and_says_so(prices):
    counts = [{"store_id": "ST-101", "counted_at": "2026-10-01T22:00:00",
               "item_code": "FL-APUR-50", "counted_quantity": 30.0,
               "quantity_unit": "lb"}]
    moved = cost.inventory_movement(counts)
    assert moved["FL-APUR-50"]["single_count"] is True
    assert moved["FL-APUR-50"]["opening"] == moved["FL-APUR-50"]["closing"]


def test_counts_in_another_unit_convert_before_they_are_summed():
    """A store counting in kilograms must not land as pounds.

    This is the drift case ingest/units.py exists for, arriving in the cost model.
    """
    counts = [
        {"store_id": "ST-101", "counted_at": "2026-10-01T22:00:00",
         "item_code": "FL-APUR-50", "counted_quantity": 10.0, "quantity_unit": "kg"},
        {"store_id": "ST-102", "counted_at": "2026-10-01T22:00:00",
         "item_code": "FL-APUR-50", "counted_quantity": 10.0, "quantity_unit": "lb"},
    ]
    moved = cost.inventory_movement(counts)
    assert moved["FL-APUR-50"]["opening"] == pytest.approx(10.0 * 2.2046226218487757 + 10.0)


def test_the_invoice_line_count_is_the_lines_that_were_invoiced(rows):
    """Nothing asserted this and it is published in the row and in the mart.

    A mutation pass moved the counter's increment and its default and survived three
    times. A line count that is quietly one too many is how somebody reads a per line
    average and gets a number nobody can reproduce.
    """
    invoices = generate.supplier_invoices()
    expected = {}
    for line in invoices:
        expected[line["item_code"]] = expected.get(line["item_code"], 0) + 1
    for row in rows:
        assert row["invoice_lines"] == expected[row["item_code"]]
    assert sum(r["invoice_lines"] for r in rows) == len(invoices)


def test_an_item_nobody_invoiced_counts_no_lines(prices):
    """The default on the other side of the lookup, which survived as well."""
    counts = [{"store_id": "ST-101", "counted_at": "2026-10-01T22:00:00",
               "item_code": "FL-APUR-50", "counted_quantity": 5.0,
               "quantity_unit": "lb"}]
    built, _ = cost.build(
        [], [], counts, generate.recipe_lines(),
        (("FL-APUR-50", "all purpose flour", "lb", 0.54),), prices, market,
    )
    row = built[0]
    assert row["invoice_lines"] == 0
    assert row["purchased_quantity"] == 0.0
    assert row["actual_unit_price"] == 0.0


def test_purchases_counts_a_line_per_invoice_row():
    """And directly, because the two checks above both read it through build."""
    rows = [
        {"item_code": "X", "quantity": 1.0, "quantity_unit": "lb", "extended_cost": 1.0},
        {"item_code": "X", "quantity": 2.0, "quantity_unit": "lb", "extended_cost": 2.0},
        {"item_code": "Y", "quantity": 3.0, "quantity_unit": "lb", "extended_cost": 3.0},
    ]
    out = cost.purchases(rows)
    assert out["X"]["lines"] == 2
    assert out["Y"]["lines"] == 1


def test_an_item_with_no_inventory_count_is_not_called_a_single_count(prices):
    """The fallback nothing reached. single_inventory_count is published in the row.

    An item nobody counted and an item counted once are different situations and the
    second one says so. Reporting the first as a single count would tell a reader the
    usage figure collapsed to purchases for a reason that did not happen.
    """
    invoices = [{
        "invoice_no": "INV-A-1", "invoice_line": 1, "invoiced_at": "2026-10-02T06:30:00",
        "supplier_id": "SUP-ATLANTIC", "item_code": "FL-APUR-50", "quantity": 10.0,
        "quantity_unit": "lb", "unit_price": 0.5, "extended_cost": 5.0,
    }]
    built, _ = cost.build(
        [], invoices, [], generate.recipe_lines(),
        (("FL-APUR-50", "all purpose flour", "lb", 0.54),), prices, market,
    )
    row = built[0]
    assert row["single_inventory_count"] is False
    assert row["opening_inventory"] == 0.0
    assert row["closing_inventory"] == 0.0
    assert row["actual_usage"] == pytest.approx(10.0)


def test_the_actual_unit_price_keeps_six_places(rows):
    """A division carries more digits than its inputs, so the round is load bearing.

    The quantity rounds in this row are not. Summing two place figures leaves the
    fourth place empty and widening those rounds by one place moved none of thirty
    values. This one moved four of six, so it is pinned and they are an accepted risk
    with the measurement written down.
    """
    invoices = generate.supplier_invoices()
    bought = cost.purchases(invoices)
    for row in rows:
        quotient = bought[row["item_code"]]["cost"] / bought[row["item_code"]]["quantity"]
        assert row["actual_unit_price"] == round(quotient, 6)
        assert row["actual_unit_price"] != round(quotient, 7) or \
            round(quotient, 6) == round(quotient, 7)
    moved = [r for r in rows
             if round(bought[r["item_code"]]["cost"] / bought[r["item_code"]]["quantity"], 6)
             != round(bought[r["item_code"]]["cost"] / bought[r["item_code"]]["quantity"], 7)]
    assert len(moved) == 4


def test_the_price_half_is_the_gap_against_market_times_the_quantity(rows):
    for row in rows:
        expected = (
            row["actual_unit_price"] - row["reference_unit_price"]
        ) * row["purchased_quantity"]
        assert row["price_variance"] == pytest.approx(round(expected, 2), abs=0.01)


def test_the_usage_half_is_the_quantity_gap_at_standard_cost(rows):
    for row in rows:
        expected = (
            row["actual_usage"] - row["theoretical_quantity"]
        ) * row["standard_unit_cost"]
        assert row["usage_variance"] == pytest.approx(round(expected, 2), abs=0.01)


def test_the_two_halves_do_not_reconcile_and_the_residual_is_kept(rows):
    """The residual is the standard cost drifting from the market, not a rounding error.

    A test asserting it is zero would be asserting that the standard cost equals the
    published price, which is the claim this project measured and found false for two
    of six items.
    """
    residuals = {r["item_code"]: cost.reconcile_variance(r) for r in rows}
    assert any(abs(v) > 1.0 for v in residuals.values())
    # And the items where it is large are the ones whose standard cost is far from
    # market, rather than being spread evenly across the basket.
    wide = {r["item_code"] for r in rows if abs(r["price_gap_share"]) > 0.25}
    assert wide
    for code in wide:
        assert abs(residuals[code]) > 100.0


def test_the_basis_check_catches_the_conversion_being_dropped(prices):
    """One division, and an item priced correctly reads about ninety two percent under.

    This is the control for the whole price half, and it is the reason the basis field
    is in ingest/market.py rather than being assumed to be one.
    """
    flat = []
    for row in prices:
        copied = dict(row)
        copied["per_invoice_unit"] = 1.0
        copied["price_per_invoice_unit"] = copied["published_price"]
        flat.append(copied)

    before, _ = cost.build(
        generate.pos_sales(), generate.supplier_invoices(),
        generate.inventory_counts(), generate.recipe_lines(), generate.ITEMS,
        prices, market,
    )
    after, _ = cost.build(
        generate.pos_sales(), generate.supplier_invoices(),
        generate.inventory_counts(), generate.recipe_lines(), generate.ITEMS,
        flat, market,
    )
    eggs_before = [r for r in before if r["item_code"] == "EG-LRGE-15"][0]
    eggs_after = [r for r in after if r["item_code"] == "EG-LRGE-15"][0]

    assert abs(eggs_before["price_gap_share"]) < 0.05
    assert eggs_after["price_gap_share"] < -0.9
    assert "EG-LRGE-15" not in {s["item_code"] for s in cost.basis_suspects(before)}
    assert "EG-LRGE-15" in {s["item_code"] for s in cost.basis_suspects(after)}


def test_the_basis_check_cannot_tell_a_basis_error_from_a_different_product(rows):
    """Every suspect on the committed data is the second kind and that is admitted.

    A check whose findings are all false positives on the real data is still worth
    having here, because the one true positive it catches is a factor of twelve. The
    cost of saying so is a line in the README rather than a quiet threshold.
    """
    suspects = {s["item_code"] for s in cost.basis_suspects(rows)}
    assert suspects == {"PO-RUSS-50", "TO-ROMA-25"}
    for row in rows:
        if row["item_code"] in suspects:
            assert row["reference_basis_converted"] is False


def test_waste_does_not_read_a_negative_excess_as_a_saving(rows):
    for row in cost.waste(rows):
        over = row["excess_quantity"]
        assert row["below_theoretical"] == (over < 0)


def test_the_waste_share_is_the_excess_over_the_theoretical(rows):
    """The value and not only the sign. It was the sign only and a mutation pass
    turned the division into a multiplication and nothing failed.

    This is the figure a kitchen gets handed as a percentage, so it is the one figure
    in the waste table that has to be right.
    """
    by_item = {r["item_code"]: r for r in rows}
    for row in cost.waste(rows):
        source = by_item[row["item_code"]]
        over = source["actual_usage"] - source["theoretical_quantity"]
        assert row["excess_quantity"] == round(over, 4)
        assert row["excess_share"] == round(over / source["theoretical_quantity"], 6)
        assert row["excess_share"] > 0 or source["actual_usage"] < source["theoretical_quantity"]


def test_waste_at_and_either_side_of_the_boundary():
    """Three hand built rows, because every row on the real corpus is far from zero.

    Exactly theoretical is not below theoretical. A little over is not either. Those
    two boundaries were both ungraded and a strict comparison and a loose one read the
    same on this corpus.
    """
    def row(usage, theoretical):
        return {"item_code": "X", "actual_usage": usage,
                "theoretical_quantity": theoretical, "usage_variance": 0.0}

    exactly, a_little_over, under = cost.waste([
        row(100.0, 100.0), row(100.5, 100.0), row(99.5, 100.0),
    ])
    assert exactly["excess_quantity"] == 0.0
    assert exactly["below_theoretical"] is False
    assert a_little_over["excess_quantity"] == pytest.approx(0.5)
    assert a_little_over["below_theoretical"] is False
    assert under["below_theoretical"] is True


def test_the_basis_threshold_is_exclusive_at_its_own_value():
    """A gap exactly on the threshold is not a suspect.

    Nothing on the real corpus lands on it, so a strict comparison and a loose one
    could not be told apart. The choice is deliberate. The threshold is a judgement
    and a value sitting exactly on a judgement is not evidence of anything.
    """
    on_it = {"item_code": "ON", "price_gap_share": cost.BASIS_SUSPECT_SHARE}
    just_over = {"item_code": "OVER",
                 "price_gap_share": cost.BASIS_SUSPECT_SHARE + 0.000001}
    just_under = {"item_code": "UNDER",
                  "price_gap_share": cost.BASIS_SUSPECT_SHARE - 0.000001}
    negative = {"item_code": "NEG", "price_gap_share": -cost.BASIS_SUSPECT_SHARE - 0.01}
    found = {s["item_code"] for s in cost.basis_suspects(
        [on_it, just_over, just_under, negative])}
    assert found == {"OVER", "NEG"}


def test_waste_leaves_the_share_null_rather_than_dividing_by_zero():
    row = {
        "item_code": "X", "actual_usage": 5.0, "theoretical_quantity": 0.0,
        "usage_variance": 1.0,
    }
    out = cost.waste([row])[0]
    assert out["excess_share"] is None


def test_a_reference_price_for_an_item_with_no_series_raises(prices):
    """A reference of zero would read as a supplier charging infinitely over market."""
    with pytest.raises(market.BasisMissing):
        cost.reference_prices(prices, ["NO-SUCH-ITEM"], market)


def test_four_of_six_standard_costs_sit_on_the_market_price(rows):
    """The uncomfortable measurement, pinned so a generator change surfaces it.

    The generator draws a unit price from 0.9 to 1.15 of the standard cost, so where
    the standard cost already equals the published market price the price variance is
    measuring that multiplier and nothing else. Four of six are inside two percent.
    """
    close = [
        r for r in rows
        if abs(r["standard_unit_cost"] - r["reference_unit_price"])
        / r["reference_unit_price"] <= 0.02
    ]
    assert len(close) == 4
    for row in close:
        assert -0.10 < row["price_gap_share"] < 0.15


def test_totals_add_up_from_the_rows_to_the_place_they_publish(rows):
    """Exact equality and not a tolerance, and the tolerance is the point.

    This check used approx with a hundredth of absolute slack. Every one of the six
    rounds in totals could then be widened by a place and the check still passed, so a
    mutation pass left all six alive. A tolerance wide enough to absorb the rounding is
    a check that does not grade the rounding. These are currency figures and two places
    is the claim, so the claim is asserted.
    """
    t = cost.totals(rows)
    assert t["items"] == len(rows)
    assert t["theoretical_cost"] == round(sum(r["theoretical_cost"] for r in rows), 2)
    assert t["actual_cost"] == round(sum(r["actual_cost"] for r in rows), 2)
    assert t["usage_variance"] == round(sum(r["usage_variance"] for r in rows), 2)
    assert t["price_variance"] == round(sum(r["price_variance"] for r in rows), 2)
    assert t["total_variance"] == round(sum(r["total_variance"] for r in rows), 2)
    assert t["unaccounted"] == round(sum(cost.reconcile_variance(r) for r in rows), 2)


def test_the_residual_is_published_at_two_places(rows):
    for row in rows:
        want = row["total_variance"] - row["usage_variance"] - row["price_variance"]
        assert cost.reconcile_variance(row) == round(want, 2)
