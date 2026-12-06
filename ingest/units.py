"""Unit families and conversion to a canonical unit per family.

This exists because of the one drift case that is not loud. A supplier renaming a
column breaks a load and somebody gets paged. A supplier switching a weight column
from pounds to kilograms passes every type check and every null check, and then every
food cost figure downstream is wrong by a factor of 2.2 with nothing complaining.

The defence is that a contract declares the unit it expects and a plausible range, the
range is converted into the family's canonical unit once, and the incoming values are
converted the same way before they are compared. A kilogram value read as pounds lands
outside the range it would have passed in its own unit.

The factors below were read from the NIST definition of the international pound and
from the US liquid gallon. They are pinned by value in the tests, which catches an edit
and proves nothing about the reading, because the test number and the module number came
from the same page. That is stated in the test rather than implied.

An entry carries a scale and an offset because of the cold chain source onboarded on
2026-12-06. Every other family here converts by multiplying and so did every unit in
this table until that day. Celsius to Fahrenheit does not. A table holding only a factor
has no way to say so. The naive entry is then a plausible looking number that is wrong by
32 at every reading, and nothing in this repository would have refused it. The offset
makes the shape explicit instead.

The second consequence is the one worth reading. A family carrying an offset cannot be
summed. The sum of n converted values picks up n offsets, so a control total over a
temperature column is not a temperature. ``sum_to_canonical`` refuses rather than
returning a number, because the control total is the one mechanism that can see a unit
change at all, and a column in this family therefore has no total to reconcile.
"""

CANONICAL = {
    "weight": "lb",
    "volume": "gal",
    "count": "each",
    "currency": "usd",
    "temperature": "degF",
}

# canonical_value = value * scale + offset. An offset of zero is a unit that converts by
# multiplying, which is every unit here apart from Celsius.
TO_CANONICAL = {
    "lb": ("weight", 1.0, 0.0),
    "oz": ("weight", 0.0625, 0.0),
    "kg": ("weight", 2.2046226218487757, 0.0),
    "g": ("weight", 0.0022046226218487757, 0.0),
    "gal": ("volume", 1.0, 0.0),
    "qt": ("volume", 0.25, 0.0),
    "floz": ("volume", 0.0078125, 0.0),
    "l": ("volume", 0.2641720523581484, 0.0),
    "each": ("count", 1.0, 0.0),
    "usd": ("currency", 1.0, 0.0),
    "degF": ("temperature", 1.0, 0.0),
    "degC": ("temperature", 1.8, 32.0),
}


class UnknownUnit(KeyError):
    """Raised for a unit no contract may declare.

    A lookup that returns a default here would let a source declare a unit nobody
    read and still pass every check, which is the failure this module is for.
    """


class NotAdditive(TypeError):
    """Raised when something asks for a total over a family that carries an offset.

    Separate from UnknownUnit because the unit is known and the question is wrong.
    A caller catching the wrong one of these would report a declared temperature as an
    unreadable unit, which sends a reviewer to the contract instead of to the check.
    """


def family_of(unit):
    return _lookup(unit)[0]


def is_additive(unit):
    """Whether values in this unit can be summed after conversion.

    Asked of the unit rather than of the family because a contract declares a unit.
    Fahrenheit has an offset of zero and is still not additive, because the family it
    belongs to holds Celsius and the whole point of a canonical total is that two
    sources declaring different units of one family produce comparable numbers.
    """
    return family_is_additive(family_of(unit))


def family_is_additive(family):
    return all(
        offset == 0.0 for fam, _, offset in TO_CANONICAL.values() if fam == family
    )


def to_canonical(value, unit):
    """Return the value in its family's canonical unit."""
    _, scale, offset = _lookup(unit)
    return value * scale + offset


def sum_to_canonical(values, unit):
    """Total a column of values in the family's canonical unit.

    Refuses on a family with an offset. Adding the converted values adds the offset
    once per row, so the answer scales with the row count and reads as a total.
    """
    if not is_additive(unit):
        raise NotAdditive(
            "{} is in the {} family, which carries an offset and has no total".format(
                unit, family_of(unit)
            )
        )
    _, scale, _ = _lookup(unit)
    return sum(value * scale for value in values)


def canonical_unit(unit):
    return CANONICAL[family_of(unit)]


def same_family(left, right):
    return family_of(left) == family_of(right)


def convert(value, frm, to):
    """Convert between two units of one family.

    Crossing families is a programming error rather than a data error, so it raises
    instead of returning a verdict. Nothing in a contract can ask for it.

    Goes through the canonical unit in both directions, which is what keeps an offset
    correct. Dividing one scale by the other is the version that looks right and loses
    the 32.
    """
    if not same_family(frm, to):
        raise UnknownUnit("{} and {} are different families".format(frm, to))
    _, to_scale, to_offset = _lookup(to)
    return (to_canonical(value, frm) - to_offset) / to_scale


def _lookup(unit):
    try:
        return TO_CANONICAL[unit]
    except KeyError:
        raise UnknownUnit(unit)
