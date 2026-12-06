"""Rules over a source contract document.

Onboarding a source here means writing a YAML file and getting it reviewed, so the
file itself is the thing most likely to be wrong. These rules grade the document, not
the data. The data checks live in checks.py and they read a contract that has already
passed this.

Two properties of this module are deliberate and both came from earlier projects.

Every rule reports a detail string naming what it found, because a rule that returns a
boolean cannot be told apart from a rule that is looking at the wrong field. And four
of the rules fire on an absence rather than on a wrong value. A number column with no
declared unit is the whole reason units.py exists, and nothing about the YAML being
well formed says a word about it.
"""

from ingest import units

KNOWN_CONNECTORS = {
    "logic_app_sftp",
    "logic_app_mailbox",
    "logic_app_http_oauth",
    "data_factory_sql_server",
    "data_factory_blob",
    "http_public",
}

# identities is deliberately not here. A source with no arithmetic relation between
# its columns is a normal source, and requiring the key would have every contract
# declare an empty list to satisfy a rule. The identities a contract does declare
# are graded.
TOP_LEVEL = (
    "source_id",
    "connector",
    "schedule",
    "watermark_column",
    "target",
    "primary_key",
    "required",
    "columns",
)

# number and integer mean a measured quantity, so both have to declare a unit and a
# plausible range. identifier and epoch_ms are also numbers in the file and they measure
# nothing, so neither does. The first run of the unit rule refused the market report
# contract over its report id and its publish stamp, which is what put this distinction
# in the vocabulary rather than in a comment somewhere.
NUMERIC_TYPES = {"number", "integer"}
ORDERABLE_TYPES = {"timestamp", "number", "integer", "epoch_ms"}
KNOWN_TYPES = {
    "string",
    "number",
    "integer",
    "timestamp",
    "date",
    "boolean",
    "identifier",
    "epoch_ms",
}


class ContractError(ValueError):
    pass


def load(path, loader=None):
    """Read a contract from disk.

    The loader is injectable so the rules can be graded against a dictionary a test
    built, without a file existing anywhere.
    """
    if loader is None:
        import yaml

        loader = yaml.safe_load
    with open(path, "r", encoding="utf-8") as handle:
        doc = loader(handle.read())
    if not isinstance(doc, dict):
        raise ContractError("{} does not parse to a mapping".format(path))
    return doc


def column_names(doc):
    out = []
    for col in doc.get("columns") or []:
        if isinstance(col, dict) and "name" in col:
            out.append(col["name"])
    return out


def numeric_columns(doc):
    # The name is part of the filter because the unit and range rules report by name. An
    # entry with a type and no name used to reach them and raise, and the column rule
    # already reports it, so dropping it here loses no finding.
    return [
        col
        for col in (doc.get("columns") or [])
        if isinstance(col, dict) and "name" in col and col.get("type") in NUMERIC_TYPES
    ]


def every_top_level_key_is_present(doc):
    return ["missing key {}".format(k) for k in TOP_LEVEL if k not in doc]


def the_connector_is_one_this_framework_runs(doc):
    conn = doc.get("connector")
    if conn in KNOWN_CONNECTORS:
        return []
    return ["connector {} is not one this framework runs".format(conn)]


def every_column_declares_a_known_type(doc):
    out = []
    for col in doc.get("columns") or []:
        if not isinstance(col, dict) or "name" not in col:
            out.append("a column entry declares no name")
            continue
        typ = col.get("type")
        if typ not in KNOWN_TYPES:
            out.append("column {} declares type {}".format(col["name"], typ))
    return out


def no_column_name_is_declared_twice(doc):
    seen = set()
    out = []
    for name in column_names(doc):
        if name in seen:
            out.append("column {} is declared twice".format(name))
        seen.add(name)
    return out


def the_watermark_column_is_declared_and_orderable(doc):
    """Reads the watermark name and the column list, so it carries two defects.

    A watermark naming a column nobody declared and a watermark on a column that
    cannot be ordered are different mistakes and the detail strings say which.
    """
    wm = doc.get("watermark_column")
    names = column_names(doc)
    if wm not in names:
        return ["watermark {} is not a declared column".format(wm)]
    out = []
    for col in doc["columns"]:
        if isinstance(col, dict) and col.get("name") == wm:
            if col.get("type") not in ORDERABLE_TYPES:
                out.append(
                    "watermark {} has type {} and cannot be ordered".format(
                        wm, col.get("type")
                    )
                )
    return out


def every_primary_key_column_is_declared(doc):
    names = set(column_names(doc))
    pk = doc.get("primary_key") or []
    if not pk:
        return ["no primary key is declared"]
    return [
        "primary key column {} is not declared".format(k) for k in pk if k not in names
    ]


def every_required_column_is_declared(doc):
    names = set(column_names(doc))
    return [
        "required column {} is not declared".format(k)
        for k in (doc.get("required") or [])
        if k not in names
    ]


def every_numeric_column_declares_a_unit(doc):
    out = []
    for col in numeric_columns(doc):
        if "unit" not in col:
            out.append("numeric column {} declares no unit".format(col["name"]))
            continue
        try:
            units.family_of(col["unit"])
        except units.UnknownUnit:
            out.append(
                "column {} declares unit {} which is not a known unit".format(
                    col["name"], col["unit"]
                )
            )
    return out


def every_numeric_column_declares_a_plausible_range(doc):
    out = []
    for col in numeric_columns(doc):
        rng = col.get("range")
        if rng is None:
            out.append("numeric column {} declares no range".format(col["name"]))
            continue
        if not isinstance(rng, (list, tuple)) or len(rng) != 2:
            out.append("column {} declares a range that is not a pair".format(col["name"]))
            continue
        low, high = rng
        if low > high:
            out.append(
                "column {} declares a range of {} to {}".format(col["name"], low, high)
            )
    return out


def a_declared_unit_column_is_a_declared_string_column(doc):
    """Grade the pointer from a quantity column to the column carrying its unit.

    Reads the column list and the column types, so it carries two defects. A pointer at
    a column nobody declared and a pointer at a column that is not text are different
    mistakes. The second one matters because the drift check compares that field against
    the contract's unit string, and a numeric field would never equal it, so every load
    would report a unit change and somebody would turn the check off inside a week.
    """
    declared = {
        c["name"]: c
        for c in (doc.get("columns") or [])
        if isinstance(c, dict) and "name" in c
    }
    out = []
    for col in declared.values():
        field = col.get("unit_column")
        if not field:
            continue
        if col.get("type") not in NUMERIC_TYPES:
            out.append(
                "column {} declares a unit_column and is type {}".format(
                    col["name"], col.get("type")
                )
            )
        target = declared.get(field)
        if target is None:
            out.append(
                "column {} names unit_column {} which is not a declared column".format(
                    col["name"], field
                )
            )
        elif target.get("type") != "string":
            out.append(
                "unit_column {} has type {} and has to be string".format(
                    field, target.get("type")
                )
            )
        out.extend(_grade_permitted_units(col))
        out.extend(_grade_unit_group(col, declared))
    return out


def _grade_permitted_units(col):
    """The permitted unit set, and the per unit ranges it then needs.

    A set spanning two families is legitimate on a distributor's invoice, because eggs
    are bought by the each and flour by the pound. It makes the single declared range
    wrong for every unit but one, so a set of more than one unit has to declare a range
    per unit. That requirement is here rather than in the range rule because it is a
    consequence of the set.
    """
    values = col.get("unit_values")
    out = []
    if values is None:
        return out
    if not isinstance(values, (list, tuple)) or not values:
        return ["column {} declares an empty unit_values".format(col["name"])]
    for value in values:
        try:
            units.family_of(value)
        except units.UnknownUnit:
            out.append(
                "column {} permits unit {} which is not a known unit".format(
                    col["name"], value
                )
            )
    if col.get("unit") not in values:
        out.append(
            "column {} declares unit {} which is not in its own unit_values".format(
                col["name"], col.get("unit")
            )
        )
    if len(values) > 1:
        by_unit = col.get("range_by_unit") or {}
        missing = [v for v in values if v not in by_unit]
        if missing:
            out.append(
                "column {} permits {} units and declares no range for {}".format(
                    col["name"], len(values), ", ".join(sorted(str(m) for m in missing))
                )
            )
    return out


def _grade_unit_group(col, declared):
    group = col.get("unit_group")
    if group is None:
        return []
    if not isinstance(group, (list, tuple)) or not group:
        return ["column {} declares an empty unit_group".format(col["name"])]
    return [
        "column {} groups its unit by {} which is not a declared column".format(
            col["name"], name
        )
        for name in group
        if name not in declared
    ]


def every_identity_names_declared_numeric_columns(doc):
    """Grade the arithmetic relations a contract declares between its own columns.

    Reads the identity list and the column list. An identity naming a column nobody
    declared is a typo. An identity over a column that measures nothing is a reviewer
    multiplying an invoice number by a timestamp.
    """
    numeric = {c["name"] for c in numeric_columns(doc)}
    declared = set(column_names(doc))
    out = []
    for i, identity in enumerate(doc.get("identities") or []):
        if not isinstance(identity, dict):
            out.append("identity {} does not parse to a mapping".format(i))
            continue
        factors = identity.get("product")
        target = identity.get("equals")
        if not isinstance(factors, (list, tuple)) or len(factors) < 2:
            out.append("identity {} declares no product of two or more columns".format(i))
            factors = []
        if not target:
            out.append("identity {} declares no equals column".format(i))
        for name in list(factors) + ([target] if target else []):
            if name not in declared:
                out.append(
                    "identity {} names {} which is not a declared column".format(i, name)
                )
            elif name not in numeric:
                out.append(
                    "identity {} names {} which is not a measured quantity".format(i, name)
                )
    return out


def a_baseline_band_straddles_one_and_names_declared_columns(doc):
    """Grade a trailing baseline declaration on a column.

    Reads the band bounds and the column list, and it also refuses a band on a unit
    whose family carries an offset. Three things worth saying.

    The bounds have to hold 1.0, because the ratio of a clean batch's median to its own
    trailing median is about 1. A band of 1.2 to 2.0 reads like a sensible widening and
    flags every load that did not drift.

    A family with an offset cannot be graded by a ratio at all. 38 degF and 3.3 degC are
    the same reading and divide against a baseline differently, so the ratio is a
    property of the scale rather than of the quantity. That is why the cold chain
    contract declares no band, and the rule is here so the next person to add one gets
    told rather than getting a number.
    """
    declared = set(column_names(doc))
    out = []
    for col in doc.get("columns") or []:
        if not isinstance(col, dict) or "name" not in col:
            continue
        band = col.get("baseline_band")
        group = col.get("baseline_group")
        if band is None and group is None:
            continue
        if band is None or group is None:
            out.append(
                "column {} declares one of baseline_band and baseline_group and not"
                " the other".format(col["name"])
            )
            continue
        unit = col.get("unit")
        if unit:
            try:
                additive = units.is_additive(unit)
            except units.UnknownUnit:
                additive = True
            if not additive:
                out.append(
                    "column {} declares a baseline_band on unit {} whose family carries"
                    " an offset, so a ratio against a baseline is not a ratio of the"
                    " quantity".format(col["name"], unit)
                )
        if not isinstance(band, (list, tuple)) or len(band) != 2:
            out.append(
                "column {} declares a baseline_band that is not a pair".format(col["name"])
            )
        else:
            low, high = band
            if not low < 1.0 < high:
                out.append(
                    "column {} declares a baseline_band of {} to {} which does not"
                    " hold 1".format(col["name"], low, high)
                )
        if not isinstance(group, (list, tuple)) or not group:
            out.append("column {} declares an empty baseline_group".format(col["name"]))
            continue
        for name in group:
            if name not in declared:
                out.append(
                    "column {} groups its baseline by {} which is not a declared"
                    " column".format(col["name"], name)
                )
    return out


def the_target_names_a_schema_and_a_table(doc):
    target = doc.get("target")
    if not isinstance(target, dict):
        return ["target is not a mapping"]
    return ["target declares no {}".format(k) for k in ("schema", "table") if not target.get(k)]


# Each rule records how many independent collections it reads. A rule reading two needs
# two planted defects that fail it for different reasons, because one edit that moves
# both collections grades neither of them.
RULES = (
    (every_top_level_key_is_present, 1),
    (the_connector_is_one_this_framework_runs, 1),
    (every_column_declares_a_known_type, 1),
    (no_column_name_is_declared_twice, 1),
    (the_watermark_column_is_declared_and_orderable, 2),
    (every_primary_key_column_is_declared, 2),
    (every_required_column_is_declared, 2),
    (every_numeric_column_declares_a_unit, 2),
    (every_numeric_column_declares_a_plausible_range, 2),
    (a_declared_unit_column_is_a_declared_string_column, 2),
    (every_identity_names_declared_numeric_columns, 2),
    (a_baseline_band_straddles_one_and_names_declared_columns, 2),
    (the_target_names_a_schema_and_a_table, 1),
)

RULES_BY_NAME = {rule.__name__: rule for rule, _ in RULES}

# The rules that can fire because something is absent rather than because a value is
# wrong. A schema validator cannot reach any of these, because the file is well formed
# and the thing that is missing was optional as far as the format is concerned.
ABSENCE_RULES = (
    "every_top_level_key_is_present",
    "every_primary_key_column_is_declared",
    "every_numeric_column_declares_a_unit",
    "every_numeric_column_declares_a_plausible_range",
    "a_baseline_band_straddles_one_and_names_declared_columns",
    "the_target_names_a_schema_and_a_table",
)


def grade(doc):
    """Run every rule and return a mapping of rule name to its findings."""
    return {rule.__name__: rule(doc) for rule, _ in RULES}


def findings(doc):
    out = []
    for name, hits in grade(doc).items():
        for hit in hits:
            out.append("{}: {}".format(name, hit))
    return sorted(out)
