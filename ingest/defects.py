"""Planted contract defects, one per independent condition each rule reads.

A rule that passes on the committed contracts says nothing on its own. It has to
refuse something. The part that is easy to get wrong is the count. A rule reading two
collections and carrying one planted defect looks thoroughly graded and is not, because
the single edit can break the rule for a reason the author never thought about.

So a defect records which collection it edits, and the grading asserts that the
defects for a rule cover every collection that rule reads. The grading also records
which other rules each defect trips, because a fixture doing two jobs is worth a number
rather than an assumption.
"""

import copy

from ingest import contract


def _drop_column(doc, name):
    doc["columns"] = [c for c in doc["columns"] if c.get("name") != name]
    return doc


def _find_numeric(doc):
    nums = contract.numeric_columns(doc)
    if not nums:
        raise ValueError("this contract declares no numeric column to plant against")
    return nums[0]["name"]


def _edit_column(doc, name, fn):
    for col in doc["columns"]:
        if col.get("name") == name:
            fn(col)
    return doc


def missing_top_level_key(doc):
    doc.pop("schedule", None)
    return doc


def unknown_connector(doc):
    doc["connector"] = "logic_app_ftp"
    return doc


def unknown_column_type(doc):
    return _edit_column(doc, contract.column_names(doc)[0], lambda c: c.__setitem__("type", "varchar"))


def repeated_column_name(doc):
    doc["columns"].append(copy.deepcopy(doc["columns"][0]))
    return doc


def watermark_column_removed(doc):
    return _drop_column(doc, doc["watermark_column"])


def watermark_column_not_orderable(doc):
    return _edit_column(doc, doc["watermark_column"], lambda c: c.__setitem__("type", "string"))


def primary_key_names_a_column_that_is_not_declared(doc):
    doc["primary_key"] = list(doc["primary_key"]) + ["invoice_line_seq"]
    return doc


def primary_key_emptied(doc):
    doc["primary_key"] = []
    return doc


def required_names_a_column_that_is_not_declared(doc):
    doc["required"] = list(doc["required"]) + ["supplier_ref"]
    return doc


def a_required_column_is_renamed_in_the_column_list(doc):
    target = doc["required"][0]
    return _edit_column(doc, target, lambda c: c.__setitem__("name", target + "_v2"))


def numeric_column_loses_its_unit(doc):
    return _edit_column(doc, _find_numeric(doc), lambda c: c.pop("unit", None))


def numeric_column_declares_a_unit_nobody_reads(doc):
    return _edit_column(doc, _find_numeric(doc), lambda c: c.__setitem__("unit", "stone"))


def numeric_column_loses_its_range(doc):
    return _edit_column(doc, _find_numeric(doc), lambda c: c.pop("range", None))


def numeric_column_range_is_inverted(doc):
    def flip(col):
        low, high = col["range"]
        col["range"] = [high, low]

    return _edit_column(doc, _find_numeric(doc), flip)


def target_loses_its_table(doc):
    doc["target"] = {k: v for k, v in doc["target"].items() if k != "table"}
    return doc


def _find_unit_column(doc):
    for col in doc.get("columns") or []:
        if isinstance(col, dict) and col.get("unit_column"):
            return col
    raise ValueError("this contract declares no unit_column to plant against")


def _find_banded(doc):
    for col in doc.get("columns") or []:
        if isinstance(col, dict) and col.get("baseline_band"):
            return col
    raise ValueError("this contract declares no baseline_band to plant against")


def _find_identity(doc):
    if not doc.get("identities"):
        raise ValueError("this contract declares no identity to plant against")
    return doc["identities"][0]


def unit_column_names_a_column_that_is_not_declared(doc):
    _find_unit_column(doc)["unit_column"] = "quantity_uom"
    return doc


def unit_column_points_at_a_numeric_column(doc):
    """Repoints the unit field at a numeric column rather than retyping the string one.

    Retyping the string column would also break the type rule and the required rule, and
    a defect tripping three rules grades none of them cleanly. Repointing moves one
    thing.
    """
    col = _find_unit_column(doc)
    numeric = [c["name"] for c in contract.numeric_columns(doc) if c["name"] != col["name"]]
    if not numeric:
        raise ValueError("this contract has no second numeric column to repoint at")
    col["unit_column"] = numeric[0]
    return doc


def identity_names_a_column_that_is_not_declared(doc):
    identity = _find_identity(doc)
    identity["product"] = list(identity["product"]) + ["freight_charge"]
    return doc


def identity_names_a_column_that_measures_nothing(doc):
    """Points an identity at a declared column whose type measures nothing.

    An identifier is a number in the file and not a quantity, which is the 2026-11-26
    distinction. Multiplying by an invoice line number is arithmetic that parses.
    """
    identity = _find_identity(doc)
    ident = [
        c["name"]
        for c in doc["columns"]
        if isinstance(c, dict) and c.get("type") in ("identifier", "epoch_ms")
    ]
    if not ident:
        raise ValueError("this contract declares no identifier column to point at")
    identity["product"] = list(identity["product"]) + [ident[0]]
    return doc


def baseline_band_does_not_hold_one(doc):
    """Widens the band upward only, which is the mistake that reads as caution.

    1.2 to 2.0 looks like somebody allowing for growth. Every clean load sits near 1.0
    and would be refused by it.
    """
    _find_banded(doc)["baseline_band"] = [1.2, 2.0]
    return doc


def baseline_group_names_a_column_that_is_not_declared(doc):
    _find_banded(doc)["baseline_group"] = ["item_sku"]
    return doc


# Four fields per row. The rule name and the defect function come first. Then the
# collection this defect edits. Then the substring the rule's detail has to contain.
DEFECTS = (
    ("every_top_level_key_is_present", missing_top_level_key, "top_level_keys", "missing key schedule"),
    ("the_connector_is_one_this_framework_runs", unknown_connector, "connector", "is not one this framework runs"),
    ("every_column_declares_a_known_type", unknown_column_type, "column_type", "declares type varchar"),
    ("no_column_name_is_declared_twice", repeated_column_name, "column_list", "is declared twice"),
    ("the_watermark_column_is_declared_and_orderable", watermark_column_removed, "column_list", "is not a declared column"),
    ("the_watermark_column_is_declared_and_orderable", watermark_column_not_orderable, "column_type", "cannot be ordered"),
    ("every_primary_key_column_is_declared", primary_key_names_a_column_that_is_not_declared, "primary_key_list", "primary key column invoice_line_seq is not declared"),
    ("every_primary_key_column_is_declared", primary_key_emptied, "primary_key_presence", "no primary key is declared"),
    ("every_required_column_is_declared", required_names_a_column_that_is_not_declared, "required_list", "required column supplier_ref is not declared"),
    ("every_required_column_is_declared", a_required_column_is_renamed_in_the_column_list, "column_list", "is not declared"),
    ("every_numeric_column_declares_a_unit", numeric_column_loses_its_unit, "column_unit", "declares no unit"),
    ("every_numeric_column_declares_a_unit", numeric_column_declares_a_unit_nobody_reads, "unit_vocabulary", "is not a known unit"),
    ("every_numeric_column_declares_a_plausible_range", numeric_column_loses_its_range, "column_range", "declares no range"),
    ("every_numeric_column_declares_a_plausible_range", numeric_column_range_is_inverted, "range_bounds", "declares a range of"),
    ("a_declared_unit_column_is_a_declared_string_column", unit_column_names_a_column_that_is_not_declared, "column_list", "is not a declared column"),
    ("a_declared_unit_column_is_a_declared_string_column", unit_column_points_at_a_numeric_column, "column_type", "has to be string"),
    ("every_identity_names_declared_numeric_columns", identity_names_a_column_that_is_not_declared, "identity_list", "names freight_charge which is not a declared column"),
    ("every_identity_names_declared_numeric_columns", identity_names_a_column_that_measures_nothing, "column_list", "which is not a measured quantity"),
    ("a_baseline_band_straddles_one_and_names_declared_columns", baseline_band_does_not_hold_one, "band_bounds", "which does not hold 1"),
    ("a_baseline_band_straddles_one_and_names_declared_columns", baseline_group_names_a_column_that_is_not_declared, "baseline_group_list", "groups its baseline by item_sku"),
    ("the_target_names_a_schema_and_a_table", target_loses_its_table, "target", "target declares no table"),
)


def grade_defects(doc):
    """Plant every defect into a copy of the document and report what each one did.

    Returns one row per defect carrying whether its own rule refused it, the detail
    string that rule produced, and the other rules that also fired. The caller decides
    what is acceptable. This function only measures.
    """
    rows = []
    for rule_name, fn, touches, expect in DEFECTS:
        try:
            broken = fn(copy.deepcopy(doc))
        except ValueError as err:
            # A defect that cannot be planted leaves its rule ungraded against this
            # contract. Skipping it silently would read exactly like a kill, so the row
            # stays in the output carrying the reason.
            rows.append(
                {
                    "rule": rule_name,
                    "defect": fn.__name__,
                    "touches": touches,
                    "planted": False,
                    "reason": str(err),
                    "refused": False,
                    "expected_detail_found": False,
                    "details": [],
                    "also_tripped": [],
                }
            )
            continue
        graded = contract.grade(broken)
        own = graded[rule_name]
        rows.append(
            {
                "rule": rule_name,
                "defect": fn.__name__,
                "touches": touches,
                "planted": True,
                "reason": None,
                "refused": bool(own),
                "expected_detail_found": any(expect in hit for hit in own),
                "details": own,
                "also_tripped": sorted(
                    name for name, hits in graded.items() if hits and name != rule_name
                ),
            }
        )
    return rows


def coverage(doc=None):
    """Collections covered against collections read, per rule."""
    out = {}
    for rule, collections in contract.RULES:
        touched = {t for name, _, t, _ in DEFECTS if name == rule.__name__}
        out[rule.__name__] = {
            "collections_read": collections,
            "collections_covered": len(touched),
            "touches": sorted(touched),
        }
    return out
