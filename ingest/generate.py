"""Seeded generators for the synthetic sources.

Sales, invoices, inventory counts and vendor orders are invented. The market prices
are not, and ingest/usda.py handles those.

Every generator takes a seed and returns the same rows for the same seed, so the
figures in the README re-derive on another machine. Two things keep that true. The
draws happen in a fixed order, and any knob that plants an unusual case is guarded by
its rate, so a rate of zero consumes no randomness and leaves the stream exactly where
it was. A bare call to the generator inside an if would shift every later draw and
quietly invalidate a published digest.
"""

import hashlib
import json
import random
from datetime import date, timedelta

STORES = (
    ("ST-101", "Harbour Grill"),
    ("ST-102", "Marcello's"),
    ("ST-103", "The Green Fork"),
    ("ST-104", "Bayside Cafeteria"),
    ("ST-105", "Nine Oaks Catering"),
)

# Four fields per item. The code and the name are first. Then the unit the
# distributor sells it in and a plausible per unit cost.
ITEMS = (
    ("BF-GRND-81", "ground beef 81/19", "lb", 6.75),
    ("CH-BRST-BL", "chicken breast boneless", "lb", 4.10),
    ("PO-RUSS-50", "russet potatoes", "lb", 0.78),
    ("TO-ROMA-25", "roma tomatoes", "lb", 1.32),
    ("FL-APUR-50", "all purpose flour", "lb", 0.54),
    ("EG-LRGE-15", "large eggs", "each", 0.19),
)

RECIPES = (
    ("MENU-BURGER", "house burger", (("BF-GRND-81", 0.5), ("FL-APUR-50", 0.12))),
    ("MENU-CHICKEN", "grilled chicken plate", (("CH-BRST-BL", 0.44), ("PO-RUSS-50", 0.6))),
    ("MENU-FRITTATA", "vegetable frittata", (("EG-LRGE-15", 3.0), ("TO-ROMA-25", 0.25))),
)

SUPPLIERS = ("SUP-ATLANTIC", "SUP-MIDWEST", "SUP-VALLEY")

ORIGIN = date(2026, 10, 1)


def _ts(day_offset, hour, minute):
    d = ORIGIN + timedelta(days=day_offset)
    return "{}T{:02d}:{:02d}:00".format(d.isoformat(), hour, minute)


def pos_sales(days=14, seed=11, late_rate=0.0):
    """Daily menu item sales per store.

    late_rate plants a row whose sold_at is behind the day being generated, which is
    the late arriving case a watermark load drops. It is off by default.
    """
    rng = random.Random(seed)
    rows = []
    for day in range(days):
        for store_id, _ in STORES:
            for menu_id, _, _ in RECIPES:
                qty = rng.randint(4, 60)
                price = round(rng.uniform(11.0, 24.5), 2)
                hour = rng.randint(11, 21)
                minute = rng.choice((0, 15, 30, 45))
                sold_at = _ts(day, hour, minute)
                if late_rate and rng.random() < late_rate:
                    sold_at = _ts(max(day - 2, 0), hour, minute)
                rows.append(
                    {
                        "store_id": store_id,
                        "sold_at": sold_at,
                        "menu_item_id": menu_id,
                        "quantity_sold": qty,
                        "net_sales": round(qty * price, 2),
                    }
                )
    return rows


def supplier_invoices(days=14, seed=23, duplicate_rate=0.0):
    """Invoice lines, one supplier per day per item group.

    duplicate_rate repeats a line under the same invoice number, which is what a
    resent file looks like and what the primary key check is for.
    """
    rng = random.Random(seed)
    rows = []
    line = 0
    for day in range(days):
        supplier = SUPPLIERS[day % len(SUPPLIERS)]
        invoice_no = "INV-{}-{:04d}".format(supplier.split("-")[1][:3], 1000 + day)
        for code, _, unit, base in ITEMS:
            line += 1
            qty = round(rng.uniform(20.0, 240.0), 2)
            unit_price = round(base * rng.uniform(0.9, 1.15), 4)
            row = {
                "invoice_no": invoice_no,
                "invoice_line": line,
                "invoiced_at": _ts(day, 6, 30),
                "supplier_id": supplier,
                "item_code": code,
                "quantity": qty,
                "quantity_unit": unit,
                "unit_price": unit_price,
                "extended_cost": round(qty * unit_price, 2),
            }
            rows.append(row)
            if duplicate_rate and rng.random() < duplicate_rate:
                rows.append(dict(row))
    return rows


def vendor_orders(days=10, seed=41):
    """Purchase order lines as the supplier portal reports them.

    Deliberately smaller than the invoice corpus. The paging measurement needs a row
    count that divides into several pages without taking a second to generate, and the
    portal is the slowest of the four sources in any case.
    """
    rng = random.Random(seed)
    rows = []
    line = 0
    for day in range(days):
        supplier = SUPPLIERS[(day + 1) % len(SUPPLIERS)]
        order_no = "PO-{}-{:04d}".format(supplier.split("-")[1][:3], 7000 + day)
        for code, _, _, base in ITEMS[:3]:
            line += 1
            qty = round(rng.uniform(40.0, 300.0), 2)
            unit_price = round(base * rng.uniform(0.92, 1.1), 4)
            rows.append(
                {
                    "order_no": order_no,
                    "order_line": line,
                    "ordered_at": _ts(day, 9, 0),
                    "supplier_id": supplier,
                    "item_code": code,
                    "order_qty": qty,
                    "order_value": round(qty * unit_price, 2),
                }
            )
    return rows


def inventory_counts(weeks=2, seed=37):
    """A weekly physical count per item per store."""
    rng = random.Random(seed)
    rows = []
    for week in range(weeks):
        for store_id, _ in STORES:
            for code, _, unit, _ in ITEMS:
                rows.append(
                    {
                        "store_id": store_id,
                        "counted_at": _ts(week * 7 + 6, 22, 0),
                        "item_code": code,
                        "counted_quantity": round(rng.uniform(2.0, 90.0), 2),
                        "quantity_unit": unit,
                    }
                )
    return rows


def recipe_lines():
    """The bill of materials, which is configuration rather than a generated source."""
    out = []
    for menu_id, name, components in RECIPES:
        for code, qty in components:
            unit = {c: u for c, _, u, _ in ITEMS}[code]
            out.append(
                {
                    "menu_item_id": menu_id,
                    "menu_item_name": name,
                    "item_code": code,
                    "quantity_per_serving": qty,
                    "quantity_unit": unit,
                }
            )
    return out



# Refrigerated trucks and the compartments in each. A frozen compartment runs near zero
# Fahrenheit and a chilled one near 38. The last two trucks report Celsius, which is the
# real condition this source was onboarded to expose: the telematics vendor documents
# Fahrenheit and part of its fleet does not send it.
TRUCKS = (
    ("TRK-401", "degF"),
    ("TRK-402", "degF"),
    ("TRK-403", "degF"),
    ("TRK-404", "degC"),
    ("TRK-405", "degC"),
)

COMPARTMENTS = (("frozen", 2.0), ("chilled", 38.0))


def cold_chain_readings(days=3, per_day=8, seed=59):
    """Temperature readings per truck, per compartment, through the day.

    The two Celsius trucks are converted from their Fahrenheit set point rather than
    given their own numbers, so both halves of the fleet are the same temperature and
    only the scale differs. A generator that drew Celsius numbers independently would
    make the arms measure two different fleets.
    """
    rng = random.Random(seed)
    rows = []
    for day in range(days):
        for hour_index in range(per_day):
            hour = 5 + (hour_index * 2) % 18
            for truck, unit in TRUCKS:
                for compartment, set_point_f in COMPARTMENTS:
                    drift_f = rng.uniform(-3.0, 3.0)
                    reading_f = set_point_f + drift_f
                    if unit == "degC":
                        reading = round((reading_f - 32.0) / 1.8, 2)
                    else:
                        reading = round(reading_f, 2)
                    rows.append(
                        {
                            "truck_id": truck,
                            "reading_at": _ts(day, hour, 0),
                            "compartment": compartment,
                            "temperature": reading,
                            "temperature_unit": unit,
                            "door_open": compartment == "chilled" and hour_index == 3,
                        }
                    )
    return rows


def waste_log(days=14, seed=67):
    """Store waste declarations. One line per store per item per day it threw anything out.

    Sparse on purpose. A store declares waste on a minority of items, so the row count is
    well under stores times items times days and a reader who multiplies those will get a
    number the corpus does not have.
    """
    rng = random.Random(seed)
    rows = []
    for day in range(days):
        for store_id, _ in STORES:
            for code, _, unit, _ in ITEMS:
                if rng.random() > 0.3:
                    continue
                rows.append(
                    {
                        "store_id": store_id,
                        "wasted_at": _ts(day, 22, 30),
                        "item_code": code,
                        "wasted_quantity": round(rng.uniform(0.5, 24.0), 2),
                        "quantity_unit": "lb" if unit == "lb" else "each",
                        "reason_code": rng.choice(("SPOIL", "PREP", "DROP", "RETURN")),
                    }
                )
    return rows


def vendor_credits(days=14, seed=71):
    """Credit memo lines. The money is derived from the quantity and the price.

    Derived rather than drawn, because the contract declares an identity over the three
    and a generator drawing all three independently would break it on every row. The
    rounding is to two places on the money and four on the price, which is what the
    invoice generator does.
    """
    rng = random.Random(seed)
    rows = []
    line = 0
    for day in range(0, days, 3):
        supplier = SUPPLIERS[day % len(SUPPLIERS)]
        credit_no = "CRD-{}-{:04d}".format(supplier.split("-")[1][:3], 500 + day)
        for code, _, unit, base in ITEMS:
            if rng.random() > 0.5:
                continue
            line += 1
            qty = round(rng.uniform(1.0, 60.0), 2)
            unit_price = round(base * rng.uniform(0.9, 1.15), 4)
            rows.append(
                {
                    "credit_no": credit_no,
                    "credit_line": line,
                    "credited_at": _ts(day, 9, 15),
                    "supplier_id": supplier,
                    "item_code": code,
                    "credited_quantity": qty,
                    "quantity_unit": "lb" if unit == "lb" else "each",
                    "unit_price": unit_price,
                    "credit_amount": round(qty * unit_price, 2),
                }
            )
    return rows

def digest(rows):
    """A stable digest of a row list, for publishing a corpus without publishing it."""
    payload = json.dumps(rows, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()
