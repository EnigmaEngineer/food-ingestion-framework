"""The generators, which every published digest depends on.

The check that earns its place is the one on the rate guard. A knob that draws from the
stream even when it is switched off shifts every later value and invalidates a digest
that was published months earlier.
"""

from ingest import generate


def test_the_default_corpus_reproduces_byte_for_byte():
    assert generate.digest(generate.pos_sales()) == generate.digest(generate.pos_sales())
    assert generate.digest(generate.supplier_invoices()) == generate.digest(generate.supplier_invoices())


def test_a_rate_of_zero_consumes_no_randomness():
    assert generate.digest(generate.pos_sales(late_rate=0.0)) == generate.digest(generate.pos_sales())
    assert generate.digest(generate.supplier_invoices(duplicate_rate=0.0)) == generate.digest(
        generate.supplier_invoices()
    )


def test_a_rate_above_zero_does_change_the_corpus():
    assert generate.digest(generate.pos_sales(late_rate=0.2)) != generate.digest(generate.pos_sales())


def test_a_different_seed_gives_a_different_corpus():
    assert generate.digest(generate.pos_sales(seed=12)) != generate.digest(generate.pos_sales(seed=11))


def test_row_counts_are_the_product_of_the_dimensions():
    assert len(generate.pos_sales(days=3)) == 3 * len(generate.STORES) * len(generate.RECIPES)
    assert len(generate.supplier_invoices(days=3)) == 3 * len(generate.ITEMS)
    assert len(generate.inventory_counts(weeks=1)) == len(generate.STORES) * len(generate.ITEMS)


def test_the_late_arrival_knob_puts_a_row_behind_its_own_day():
    plain = generate.pos_sales(days=6, late_rate=0.0)
    late = generate.pos_sales(days=6, late_rate=1.0)
    assert sum(1 for a, b in zip(plain, late) if a["sold_at"] != b["sold_at"]) > 0


def test_the_duplicate_knob_repeats_a_line_under_the_same_key():
    rows = generate.supplier_invoices(duplicate_rate=1.0)
    keys = [(r["invoice_no"], r["invoice_line"]) for r in rows]
    assert len(keys) != len(set(keys))


def test_every_invoice_line_extends_to_quantity_times_unit_price():
    for row in generate.supplier_invoices():
        assert row["extended_cost"] == round(row["quantity"] * row["unit_price"], 2)


def test_every_recipe_component_names_an_item_the_distributor_sells():
    codes = {code for code, _, _, _ in generate.ITEMS}
    for line in generate.recipe_lines():
        assert line["item_code"] in codes


def test_the_digest_ignores_key_order():
    rows = [{"a": 1, "b": 2}]
    reordered = [{"b": 2, "a": 1}]
    assert generate.digest(rows) == generate.digest(reordered)


def test_every_late_row_lands_two_days_back_with_the_origin_as_a_floor():
    """Three mutants lived in this offset and nothing asserted where a late row goes.

    The arms cannot be compared row by row, because the rate guard draws from the same
    stream and moves every later value. The shape of the whole arm is comparable.
    """
    import collections
    from datetime import timedelta

    days = 6
    late = generate.pos_sales(days=days, late_rate=1.0)
    per_day = len(generate.STORES) * len(generate.RECIPES)
    expected = collections.Counter()
    for day in range(days):
        landed = generate.ORIGIN + timedelta(days=max(day - 2, 0))
        expected[landed.isoformat()] += per_day
    seen = collections.Counter(row["sold_at"][:10] for row in late)
    assert seen == expected


def test_a_late_row_in_the_first_two_days_is_clamped_to_the_origin():
    late = generate.pos_sales(days=1, late_rate=1.0)
    assert all(row["sold_at"].startswith(generate.ORIGIN.isoformat()) for row in late)


def test_raising_the_late_rate_never_moves_fewer_rows():
    def moved(rate):
        plain = generate.pos_sales(days=8, late_rate=0.0)
        arm = generate.pos_sales(days=8, late_rate=rate)
        return sum(1 for a, b in zip(plain, arm) if a["sold_at"] != b["sold_at"])

    assert moved(0.2) <= moved(0.8)
    assert moved(0.0) == 0


def test_raising_the_duplicate_rate_never_produces_fewer_rows():
    def rows(rate):
        return len(generate.supplier_invoices(duplicate_rate=rate))

    assert rows(0.2) <= rows(0.8)
    assert rows(0.0) == len(generate.supplier_invoices())


# Pinned on 2026-11-26 from the generators as they stand. These catch an edit and they
# prove nothing about the corpus being right, because the digest in this file and the
# rows in the module came from the same run. They are here because every count in the
# README derives from these corpora, and a property check comparing a generator against
# itself cannot see a rounding constant change under it.
PINNED = {
    "pos_sales": "731f81365077d6d6edec0b7d6fd4b7d38192be1f71176d7c9405525b92085eee",
    "supplier_invoices": "3360afcb1acdee6e9a8980334f5ed6967d1817b11d5db9bf7037af9da6f525fa",
    "inventory_counts": "78058f76ae3a8400c48066e9cd43564a94ba7ad63f89bfdf6c4ec2fa73bcd4a6",
    "recipe_lines": "97a56a2c876a2e5d57d1b7ad5c836f6c7adcf2f7c562b255d2f2de0b0894161f",
}


def test_the_published_corpora_still_hash_to_what_was_published():
    actual = {
        "pos_sales": generate.digest(generate.pos_sales()),
        "supplier_invoices": generate.digest(generate.supplier_invoices()),
        "inventory_counts": generate.digest(generate.inventory_counts()),
        "recipe_lines": generate.digest(generate.recipe_lines()),
    }
    assert actual == PINNED


def test_an_invoice_quantity_is_rounded_to_two_places():
    for row in generate.supplier_invoices():
        assert row["quantity"] == round(row["quantity"], 2)
        assert row["unit_price"] == round(row["unit_price"], 4)
