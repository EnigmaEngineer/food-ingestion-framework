"""Unit conversion, including the constants.

The round trip and the family rules are properties and a property holds for any factor,
so it cannot see a typo in the number itself. The pinned values below do catch an edit
and they prove nothing about the reading, because the number in the test and the number
in the module came off the same page. That is why the pinned test says so in its name.
"""

import pytest

from ingest import units


def test_a_pound_is_the_canonical_weight_and_a_gallon_the_canonical_volume():
    assert units.canonical_unit("kg") == "lb"
    assert units.canonical_unit("l") == "gal"


def test_the_pinned_factors_catch_an_edit_and_not_a_misreading():
    assert units.to_canonical(1.0, "kg") == pytest.approx(2.2046226218487757, abs=1e-12)
    assert units.to_canonical(1.0, "oz") == pytest.approx(0.0625, abs=1e-12)
    assert units.to_canonical(1.0, "l") == pytest.approx(0.2641720523581484, abs=1e-12)
    assert units.to_canonical(1.0, "qt") == pytest.approx(0.25, abs=1e-12)


def test_an_ounce_is_a_sixteenth_of_a_pound_which_is_exact_rather_than_read():
    assert units.to_canonical(16.0, "oz") == pytest.approx(1.0, abs=1e-12)
    assert units.to_canonical(4.0, "qt") == pytest.approx(1.0, abs=1e-12)


def test_conversion_round_trips_for_every_unit_in_its_family():
    for unit in units.TO_CANONICAL:
        canon = units.canonical_unit(unit)
        back = units.convert(units.convert(7.5, unit, canon), canon, unit)
        assert back == pytest.approx(7.5, rel=1e-12)


def test_an_unknown_unit_raises_rather_than_defaulting():
    with pytest.raises(units.UnknownUnit):
        units.family_of("stone")
    with pytest.raises(units.UnknownUnit):
        units.to_canonical(1.0, "bushel")


def test_crossing_families_raises_because_no_contract_can_ask_for_it():
    with pytest.raises(units.UnknownUnit):
        units.convert(1.0, "lb", "gal")


def test_every_family_has_a_canonical_unit_that_is_itself_a_known_unit():
    for family, canon in units.CANONICAL.items():
        assert units.TO_CANONICAL[canon] == (family, 1.0, 0.0)
