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
"""

CANONICAL = {
    "weight": "lb",
    "volume": "gal",
    "count": "each",
    "currency": "usd",
}

# Multiply a value in the key's unit by the factor to get the family's canonical unit.
TO_CANONICAL = {
    "lb": ("weight", 1.0),
    "oz": ("weight", 0.0625),
    "kg": ("weight", 2.2046226218487757),
    "g": ("weight", 0.0022046226218487757),
    "gal": ("volume", 1.0),
    "qt": ("volume", 0.25),
    "floz": ("volume", 0.0078125),
    "l": ("volume", 0.2641720523581484),
    "each": ("count", 1.0),
    "usd": ("currency", 1.0),
}


class UnknownUnit(KeyError):
    """Raised for a unit no contract may declare.

    A lookup that returns a default here would let a source declare a unit nobody
    read and still pass every check, which is the failure this module is for.
    """


def family_of(unit):
    try:
        return TO_CANONICAL[unit][0]
    except KeyError:
        raise UnknownUnit(unit)


def to_canonical(value, unit):
    """Return the value in its family's canonical unit."""
    fam, factor = _lookup(unit)
    return value * factor


def canonical_unit(unit):
    return CANONICAL[family_of(unit)]


def same_family(left, right):
    return family_of(left) == family_of(right)


def convert(value, frm, to):
    """Convert between two units of one family.

    Crossing families is a programming error rather than a data error, so it raises
    instead of returning a verdict. Nothing in a contract can ask for it.
    """
    if not same_family(frm, to):
        raise UnknownUnit("{} and {} are different families".format(frm, to))
    _, from_factor = _lookup(frm)
    _, to_factor = _lookup(to)
    return value * from_factor / to_factor


def _lookup(unit):
    try:
        return TO_CANONICAL[unit]
    except KeyError:
        raise UnknownUnit(unit)
