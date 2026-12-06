"""Theoretical against actual food cost, split into a usage half and a price half.

This is the arithmetic the dbt marts under dbt/models/marts implement, written once in
Python so the figures in the README come from something the suite can grade. The SQL is
the deployable half and this is the graded half, and dbt/README records which figures
each one is responsible for.

The split is the only part worth defending in an interview. A single number saying food
cost came in over theoretical tells a kitchen nothing, because two different things
produce it. They used more of something than the recipe says, or they paid more for it
than the standard cost says. Those have different owners. So the gap is decomposed:

    usage variance  = (actual quantity used - theoretical quantity) * standard unit cost
    price variance  = (actual unit price - reference unit price) * actual quantity
    total variance  = actual cost - theoretical cost

and the two halves reconcile to the total only when the reference and the standard cost
are the same number. They are not here, because the standard cost is what the contract
declares and the reference is the published market price. So reconcile_variance returns
the residual rather than hiding it, and the residual is the standard cost drifting away
from the market.

Grain. Sales carry a store and invoices do not, because the distributor bills a
restaurant group rather than a kitchen. So everything below is per item across all
stores. A per store actual cost needs the invoice to carry a delivery location and no
source in this project has one. That is in the README limitations.

Actual usage is the inventory identity and not the purchase total. Buying a pallet in
week one does not mean it was eaten in week one.

    usage = opening inventory + purchases - closing inventory
"""

from ingest import units

# A reference price that moves an item's whole cost by more than this is not a supplier
# pricing differently. It is two different products, or two different bases. The number
# is a threshold on a judgement rather than a measured bound and that is said out loud
# in the README. Twenty five percent is wide enough that no month of real food
# inflation in these series reaches it and narrow enough to catch a basis error.
BASIS_SUSPECT_SHARE = 0.25


def theoretical_usage(sales, recipe_lines):
    """Quantity of each item the recipes say the sales consumed.

    A menu item sold with no recipe line contributes nothing and is reported, because
    silently contributing nothing is how a new menu item makes theoretical cost look
    good for a month.
    """
    by_menu = {}
    for line in recipe_lines:
        by_menu.setdefault(line["menu_item_id"], []).append(line)

    usage = {}
    unpriced_menu_items = set()
    for row in sales:
        lines = by_menu.get(row["menu_item_id"])
        if not lines:
            unpriced_menu_items.add(row["menu_item_id"])
            continue
        for line in lines:
            qty = row["quantity_sold"] * line["quantity_per_serving"]
            canonical = units.to_canonical(qty, line["quantity_unit"])
            key = line["item_code"]
            usage[key] = usage.get(key, 0.0) + canonical
    return usage, sorted(unpriced_menu_items)


def purchases(invoices):
    """Quantity and cost bought per item, in the canonical unit of its family."""
    out = {}
    for row in invoices:
        key = row["item_code"]
        entry = out.setdefault(key, {"quantity": 0.0, "cost": 0.0, "lines": 0})
        entry["quantity"] += units.to_canonical(row["quantity"], row["quantity_unit"])
        entry["cost"] += row["extended_cost"]
        entry["lines"] += 1
    return out


def inventory_movement(counts):
    """Opening and closing count per item, summed over stores.

    Opening is the earliest counted_at and closing the latest. A single count gives the
    same value for both, so the movement is zero and the usage identity collapses to the
    purchase total. That is reported in the row rather than inferred from the numbers.
    """
    per_item = {}
    for row in counts:
        key = row["item_code"]
        qty = units.to_canonical(row["counted_quantity"], row["quantity_unit"])
        stamps = per_item.setdefault(key, {})
        stamps.setdefault(row["counted_at"], 0.0)
        stamps[row["counted_at"]] += qty

    out = {}
    for key, stamps in per_item.items():
        ordered = sorted(stamps)
        out[key] = {
            "opening": stamps[ordered[0]],
            "closing": stamps[ordered[-1]],
            "count_dates": len(ordered),
            "single_count": len(ordered) == 1,
        }
    return out


def standard_costs(items):
    """The contract's standard unit cost per item code."""
    return {code: cost for code, _, _, cost in items}


def reference_prices(price_rows, item_codes, market):
    """The newest market price per invoice unit, per item.

    Raises through market.latest_price for an item with no series, because a reference
    of zero would read as a supplier charging infinitely over market.
    """
    out = {}
    for code in item_codes:
        row = market.latest_price(price_rows, code)
        out[code] = row
    return out


def build(sales, invoices, counts, recipe_lines, items, price_rows, market):
    """One row per item carrying both halves of the variance."""
    theo, unpriced = theoretical_usage(sales, recipe_lines)
    bought = purchases(invoices)
    moved = inventory_movement(counts)
    standard = standard_costs(items)
    codes = sorted(standard)
    reference = reference_prices(price_rows, codes, market)

    rows = []
    for code in codes:
        buy = bought.get(code, {"quantity": 0.0, "cost": 0.0, "lines": 0})
        # Only the three keys build reads. count_dates is in inventory_movement's real
        # output and not here, because a fallback carrying a field nobody reads is a
        # field no check can grade.
        inv = moved.get(code, {"opening": 0.0, "closing": 0.0, "single_count": False})
        actual_usage = buy["quantity"] + inv["opening"] - inv["closing"]
        theoretical_qty = theo.get(code, 0.0)
        std = standard[code]
        ref = reference[code]
        actual_unit_price = buy["cost"] / buy["quantity"] if buy["quantity"] else 0.0

        usage_variance = (actual_usage - theoretical_qty) * std
        price_variance = (actual_unit_price - ref["price_per_invoice_unit"]) * buy["quantity"]
        theoretical_cost = theoretical_qty * std
        actual_cost = actual_usage * actual_unit_price

        rows.append(
            {
                "item_code": code,
                "theoretical_quantity": round(theoretical_qty, 4),
                "purchased_quantity": round(buy["quantity"], 4),
                "opening_inventory": round(inv["opening"], 4),
                "closing_inventory": round(inv["closing"], 4),
                "actual_usage": round(actual_usage, 4),
                "invoice_lines": buy["lines"],
                "single_inventory_count": inv["single_count"],
                "standard_unit_cost": std,
                "actual_unit_price": round(actual_unit_price, 6),
                "reference_unit_price": ref["price_per_invoice_unit"],
                "reference_month": "{}-{:02d}".format(ref["year"], ref["month"]),
                "reference_basis_converted": ref["per_invoice_unit"] != 1.0,
                "theoretical_cost": round(theoretical_cost, 2),
                "actual_cost": round(actual_cost, 2),
                "usage_variance": round(usage_variance, 2),
                "price_variance": round(price_variance, 2),
                "total_variance": round(actual_cost - theoretical_cost, 2),
                "price_gap_share": round(
                    (actual_unit_price - ref["price_per_invoice_unit"])
                    / ref["price_per_invoice_unit"], 6
                ),
            }
        )
    return rows, unpriced


def waste(rows):
    """The usage half on its own, which is what a kitchen calls waste.

    Negative is not a credit. It means the count says less was consumed than the
    recipes consumed, which is an inventory error or a recipe that overstates its
    portion, and either way it is not money saved.
    """
    out = []
    for row in rows:
        over = row["actual_usage"] - row["theoretical_quantity"]
        out.append(
            {
                "item_code": row["item_code"],
                "excess_quantity": round(over, 4),
                "excess_cost": row["usage_variance"],
                "excess_share": (
                    round(over / row["theoretical_quantity"], 6)
                    if row["theoretical_quantity"] else None
                ),
                "below_theoretical": over < 0,
            }
        )
    return out


def basis_suspects(rows, threshold=BASIS_SUSPECT_SHARE):
    """Items whose price gap is too wide to be a price.

    This is the check that catches a published dozen compared against an invoiced
    each. It does not know which side is wrong and it does not try to. It says the
    pair is not comparable and names the share.
    """
    return [
        {"item_code": r["item_code"], "price_gap_share": r["price_gap_share"]}
        for r in rows
        if abs(r["price_gap_share"]) > threshold
    ]


def reconcile_variance(row):
    """How much of the total variance the two halves do not account for.

    Zero would mean the standard cost and the market reference are the same number. A
    residual is the standard cost being stale against the market, which is a third
    thing and it has an owner of its own.
    """
    return round(row["total_variance"] - row["usage_variance"] - row["price_variance"], 2)


def totals(rows):
    return {
        "items": len(rows),
        "theoretical_cost": round(sum(r["theoretical_cost"] for r in rows), 2),
        "actual_cost": round(sum(r["actual_cost"] for r in rows), 2),
        "usage_variance": round(sum(r["usage_variance"] for r in rows), 2),
        "price_variance": round(sum(r["price_variance"] for r in rows), 2),
        "total_variance": round(sum(r["total_variance"] for r in rows), 2),
        "unaccounted": round(sum(reconcile_variance(r) for r in rows), 2),
    }
