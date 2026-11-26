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
