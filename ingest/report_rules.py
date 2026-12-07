"""Rules over the Power BI semantic model and the report, reconciled against the marts.

No Power BI account is reachable from this build, which is the position every other
tool in this repository is in. So the model is TMDL on disk and the report is JSON on
disk, and this reads both as text the way infra_rules reads HCL and dbt_rules reads a
dbt project.

What makes the report worth grading separately is that it is the only tool in the chain
with no validator at all. Terraform has validate. dbt has parse. Both of those turned
out to be weaker than they look and at least they refuse something. Power BI refuses
almost nothing worth refusing: a measure naming a column that is not there is a design
time error, but a card bound to a field the model does not define renders blank, and a
blank card on a dashboard reads as a zero. A measure that averages a per row ratio is
not an error in any sense Power BI has. It renders a number, the number is wrong, and
nothing anywhere says so.

That is the 2026-12-05 decision about a gate being green on one tool arriving at the
end of the chain. The report sits furthest from the data and has the weakest grading,
and it is the only artifact anybody outside the team ever looks at.

Three groups of rules.

The first reads the model alone. A measure referencing a column the model does not
define, a share measure built by averaging a ratio, a division written with the
operator, a relationship naming a column that is not on its table.

The second reads the report against the model. A visual bound to a field nothing
defines.

The third reconciles the model against the dbt marts. A table that is not a mart, a
column no mart selects, and the variance decomposition the Python half publishes.

The weakness is the one the other rule modules have, and the answer is the same.
Regular expressions over TMDL and JSON and SQL. Every rule is pointed at a copy
carrying a defect written for it and has to refuse that copy by name.
"""

import json
import re

# A measure, its name and its expression, up to the next declaration at the same depth.
# TMDL is indentation significant, so a measure body is everything more indented than
# the measure line, and the expression can run over several lines.
MEASURE = re.compile(
    r"^\tmeasure\s+'([^']+)'\s*=\s*(.*?)(?=^\t(?:measure|column|/// )|^table |^relationship |\Z)",
    re.M | re.S,
)
TABLE = re.compile(r"^table\s+(\S+)\s*$", re.M)
COLUMN = re.compile(r"^\tcolumn\s+(\S+)\s*$", re.M)
SOURCE_COLUMN = re.compile(r"^\t\tsourceColumn:\s*(\S+)\s*$", re.M)
RELATIONSHIP = re.compile(
    r"^relationship\s+(\S+)\s*\n((?:\t.*\n)+)", re.M
)
TMDL_COMMENT = re.compile(r"^\s*///.*$", re.M)

# A column reference inside DAX. Table[column], and the table name is unquoted here
# because every table in this model has a name that needs no quoting.
DAX_COLUMN = re.compile(r"(\w+)\[(\w+)\]")
# A measure reference. Square brackets with no table in front of them.
DAX_MEASURE = re.compile(r"(?<![\w\]])\[([^\]]+)\]")

# Measure names that answer a question about a share rather than an amount. The suffix
# is the contract: a measure called Share has to be two sums divided, because a share
# across rows carrying different amounts of money is not the average of the per row
# shares. Naming is the only signal available, which is a weakness and it is a cheap one
# to live with as long as the rule says so out loud.
SHARE_SUFFIXES = ("Share", "Rate", "Pct", "Percent", "Margin")

# Every money figure ingest/cost.py publishes, and the measure that has to carry it.
# cost.totals is the authority and this is the translation, because the two tools spell
# the same figure differently and somebody has to say which name means which.
#
# The 2026-11-30 decision says a shared figure needs an authority before it needs a
# gate. The authority is cost.totals. The gate reads its keys at run time, so a figure
# added to the Python half with no entry here is a finding rather than something that
# quietly stops being checked.
MEASURE_FOR_FIGURE = {
    "theoretical_cost": "Theoretical Cost",
    "actual_cost": "Actual Cost",
    "usage_variance": "Usage Variance",
    "price_variance": "Price Variance",
    "total_variance": "Total Variance",
    "unaccounted": "Unexplained Variance",
}

# Keys cost.totals publishes that are not money and want no measure of their own.
NOT_A_MONEY_FIGURE = ("items",)

SQL_LINE_COMMENT = re.compile(r"^[ \t]*--.*$", re.M)


def read_report(report_dir):
    """The model and the report, as text and as parsed JSON.

    The raw model text travels with the parsed version because three of the rules below
    are about how a measure is written rather than about what it names, and a parse that
    kept only the identifiers would throw away the evidence.
    """
    model_text = (report_dir / "model.tmdl").read_text(encoding="utf-8")
    report_text = (report_dir / "report.json").read_text(encoding="utf-8")
    return {
        "model_text": model_text,
        "report_text": report_text,
        "report": json.loads(report_text),
        "tables": model_tables(model_text),
        "measures": model_measures(model_text),
        "relationships": model_relationships(model_text),
    }


def model_tables(model_text):
    """Table name to the column names declared under it.

    The split is on the table lines rather than a parse, so a column that lost its
    indentation lands under the table above it. That is the shape a defect takes here
    and the rule should see it as a missing column rather than raise.
    """
    out = {}
    chunks = re.split(r"^table\s+", model_text, flags=re.M)[1:]
    for chunk in chunks:
        name = chunk.split("\n", 1)[0].strip()
        out[name] = COLUMN.findall(chunk)
    return out


def model_measures(model_text):
    """Measure name to its expression, with the TMDL comments stripped out.

    A comment above a measure explains why the measure is written the way it is, and
    several of them quote the wrong form in order to warn about it. Leaving them in the
    expression makes a rule refuse the explanation rather than the code.
    """
    out = {}
    for name, body in MEASURE.findall(model_text):
        lines = []
        for line in body.splitlines():
            stripped = line.strip()
            if stripped.startswith("///"):
                continue
            if stripped.startswith("formatString:") or stripped.startswith("summarizeBy:"):
                continue
            lines.append(stripped)
        out[name] = " ".join(l for l in lines if l)
    return out


def model_relationships(model_text):
    out = {}
    for name, body in RELATIONSHIP.findall(model_text):
        ends = {}
        for key in ("fromColumn", "toColumn"):
            found = re.search(r"^\t" + key + r":\s*(\S+)\s*$", body, re.M)
            if found:
                ends[key] = found.group(1)
        out[name] = ends
    return out


def report_fields(report):
    """Every field every visual binds, as a page and visual and field triple."""
    out = []
    for page in report.get("pages") or []:
        for visual in page.get("visuals") or []:
            for field in visual.get("fields") or []:
                out.append((page.get("name"), visual.get("name"), field))
    return out


def a_measure_references_a_column_the_model_does_not_define(r):
    """Every Table[column] in a measure has to be a column the model declares.

    Power BI does refuse this one at design time, and the rule is here because this file
    is edited as text by whatever is to hand. A model edited in a text editor and pushed
    without opening the service gets no design time anything.
    """
    out = []
    for name, expression in sorted(r["measures"].items()):
        for table, column in DAX_COLUMN.findall(expression):
            if table not in r["tables"]:
                out.append(
                    "measure {} reads {}[{}] and no table {} is declared".format(
                        name, table, column, table
                    )
                )
            elif column not in r["tables"][table]:
                out.append(
                    "measure {} reads {}[{}] and that column is not on the table".format(
                        name, table, column
                    )
                )
    return out


def a_measure_references_a_measure_that_is_not_there(r):
    out = []
    names = set(r["measures"])
    for name, expression in sorted(r["measures"].items()):
        # The column pattern is removed first. Table[column] also matches the bare
        # measure pattern once the table name is consumed by something else, and a
        # reference to a column would otherwise be read as a missing measure.
        bare = DAX_COLUMN.sub(" ", expression)
        for referenced in DAX_MEASURE.findall(bare):
            if referenced not in names:
                out.append(
                    "measure {} reads [{}] and no measure of that name is defined".format(
                        name, referenced
                    )
                )
    return out


def a_share_measure_averages_a_per_row_ratio(r):
    """A share across rows is two sums divided, never the mean of the per row shares.

    This is the rule worth having and it is the one no tool in the chain can produce.
    AVERAGE over price_gap_share weights a sixty cent bag of flour the same as a four
    hundred dollar beef line. The number it returns is a real number in a plausible
    range, the card renders it with a percent sign, and nothing is wrong anywhere a
    validator can see.

    The signal is the measure's name, which is weak and is stated as weak. A share
    measure called something else is missed. The cost of the alternative, a declared
    list of which measures are shares, is a second place to forget.
    """
    out = []
    for name, expression in sorted(r["measures"].items()):
        if not name.endswith(SHARE_SUFFIXES):
            continue
        aggregates = re.findall(r"\b(AVERAGE|AVERAGEX|MEDIAN|MEDIANX)\s*\(", expression)
        if aggregates:
            out.append(
                "measure {} is a share and aggregates with {}, which weights every row"
                " the same whatever money it carries".format(name, aggregates[0])
            )
            continue
        if "DIVIDE" not in expression and "/" not in expression:
            out.append(
                "measure {} is a share and divides nothing".format(name)
            )
    return out


def a_division_is_written_with_the_operator(r):
    """DIVIDE rather than a slash, because the denominator reaches zero on a filter.

    An empty selection makes a sum zero, and the operator returns infinity there while
    DIVIDE returns blank. A card showing infinity is at least loud. The reason this is a
    rule rather than taste is that the filter producing the empty selection is usually a
    slicer a reader moved, so it happens in front of the audience.
    """
    out = []
    for name, expression in sorted(r["measures"].items()):
        if "/" not in expression:
            continue
        out.append(
            "measure {} divides with the operator, so an empty filter returns"
            " infinity rather than blank".format(name)
        )
    return out


def a_relationship_names_a_column_that_is_not_on_its_table(r):
    out = []
    for name, ends in sorted(r["relationships"].items()):
        for key, reference in sorted(ends.items()):
            table, _, column = reference.partition(".")
            if table not in r["tables"]:
                out.append(
                    "relationship {} {} names table {} and the model has no such"
                    " table".format(name, key, table)
                )
            elif column not in r["tables"][table]:
                out.append(
                    "relationship {} {} names {} and that column is not on {}".format(
                        name, key, column, table
                    )
                )
    return out


def a_visual_binds_a_field_the_model_does_not_define(r):
    """A card bound to nothing renders blank, and a blank card reads as a zero.

    This is the one that decided the module. Every other artifact in this repository
    fails loudly when it names something absent. A Power BI visual bound to a missing
    field shows an empty card in the same font as a real one, so a page can lose a
    number and look finished.
    """
    out = []
    for page, visual, field in report_fields(r["report"]):
        table, _, item = field.partition(".")
        if table not in r["tables"]:
            out.append(
                "visual {} on page {} binds {} and the model declares no table"
                " {}".format(visual, page, field, table)
            )
            continue
        if item in r["tables"][table] or item in r["measures"]:
            continue
        out.append(
            "visual {} on page {} binds {} and the model defines neither a column nor"
            " a measure of that name".format(visual, page, field)
        )
    return out


def a_model_table_is_not_a_mart_or_a_control_table(r, marts, control_tables):
    """Every table imports from something this repository builds.

    A table name that is not a mart is usually a model pointed at a view somebody made
    by hand in the service, which is the thing that makes a report impossible to rebuild
    from the repository.
    """
    out = []
    known = set(marts) | set(control_tables)
    for table in sorted(r["tables"]):
        if table not in known:
            out.append(
                "table {} is neither a dbt mart nor a control table, so nothing in this"
                " repository builds it".format(table)
            )
    return out


def a_model_column_is_not_selected_by_its_mart(r, marts, control_tables):
    """Every column on a mart backed table is a column that mart actually selects.

    This is the reconciliation half and it is the reason the module reads two sides. The
    model says it imports the mart. Nothing compared the column list to the mart's
    select list, so a column renamed in the SQL leaves a column in the model that
    refreshes to nothing.
    """
    out = []
    for table in sorted(r["tables"]):
        if table not in marts:
            continue
        selected = marts[table]
        if not selected:
            continue
        for column in r["tables"][table]:
            if column.lower() not in selected:
                out.append(
                    "column {}[{}] is not selected by the {} model".format(
                        table, column, table
                    )
                )
    return out


def the_model_does_not_carry_every_figure_the_python_half_publishes(r, marts,
                                                                    control_tables):
    """Every money figure cost.totals publishes has a measure, and every key is mapped.

    ingest/cost.py splits the gap into a usage half and a price half and keeps the part
    neither explains, because those three have three different owners. A report that
    publishes the total and one half lets a reader infer the other half by subtraction
    and get the residual mixed into it.

    Two directions, which is why this reads two collections rather than one. A mapped
    measure the model does not define is the report falling behind. A key cost.totals
    publishes with no entry in the mapping is the Python half moving ahead, and that one
    is the direction a hand written list of measure names cannot see.
    """
    out = []
    figures = sorted(_published_figures())
    for key in figures:
        if key in NOT_A_MONEY_FIGURE:
            continue
        measure = MEASURE_FOR_FIGURE.get(key)
        if measure is None:
            out.append(
                "cost.totals publishes {} and no measure is mapped to it, so the report"
                " cannot be checked against that figure".format(key)
            )
            continue
        if measure not in r["measures"]:
            out.append(
                "cost.totals publishes {} and the model defines no measure {}".format(
                    key, measure
                )
            )
    return out


def _published_figures():
    """The keys cost.totals returns, taken from the function rather than from a list.

    One synthetic row is enough, because the keys do not depend on the values. Reading
    the keys this way is what makes the rule notice a figure added to the Python half,
    which is the half more likely to move.
    """
    from ingest import cost

    row = {
        "item_code": "PROBE",
        "theoretical_cost": 1.0,
        "actual_cost": 1.0,
        "usage_variance": 0.0,
        "price_variance": 0.0,
        "total_variance": 0.0,
    }
    return cost.totals([row]).keys()


def mart_columns(dbt_project):
    """Column names each mart selects, read off the select list as text.

    Aliases only. A select list is parsed for the name each expression lands under,
    because that is the name the model binds to. An expression with no alias is skipped
    rather than guessed at, and a mart whose list cannot be read at all comes back empty
    so the rule above declines to grade it rather than refusing every column.
    """
    out = {}
    for name, sql in (dbt_project.get("models") or {}).items():
        if not name.startswith("fct_") and not name.startswith("dim_"):
            continue
        out[name] = _select_aliases(sql)
    return out


def _select_aliases(sql):
    """Names in the outermost select list of a model.

    The final select is taken rather than the first, because a model opening with a
    common table expression has a select inside it that is not the one the mart
    publishes.
    """
    text = SQL_LINE_COMMENT.sub("", sql)
    starts = [m.start() for m in re.finditer(r"(?mi)^select\b", text)]
    if not starts:
        return set()
    body = text[starts[-1] + len("select"):]
    end = re.search(r"(?mi)^from\b", body)
    if end:
        body = body[: end.start()]
    names = set()
    for item in _split_top_level(body):
        item = " ".join(item.split())
        if not item:
            continue
        alias = re.search(r"\bas\s+([A-Za-z_]\w*)\s*$", item, re.I)
        if alias:
            names.add(alias.group(1).lower())
            continue
        bare = re.fullmatch(r"(?:\w+\.)?([A-Za-z_]\w*)", item)
        if bare:
            names.add(bare.group(1).lower())
    return names


def _split_top_level(body):
    """Split a select list on commas that are not inside brackets.

    A case expression and a window function both carry commas, and splitting on every
    comma turns one column into several fragments that match nothing.
    """
    out = []
    depth = 0
    current = []
    for ch in body:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            out.append("".join(current))
            current = []
            continue
        current.append(ch)
    out.append("".join(current))
    return out


MODEL_RULES = (
    (a_measure_references_a_column_the_model_does_not_define, 1),
    (a_measure_references_a_measure_that_is_not_there, 1),
    (a_share_measure_averages_a_per_row_ratio, 1),
    (a_division_is_written_with_the_operator, 1),
    (a_relationship_names_a_column_that_is_not_on_its_table, 1),
)

# Two sides each. A column renamed in the mart and a column renamed in the model are
# different mistakes with different owners, and a rule that only ever sees one of them
# is half graded.
RECONCILIATION_RULES = (
    # This one reads the report and the model, which are two artifacts and two owners.
    # A typo in a visual's field name and a measure dropped from the model produce the
    # same blank card, so a defect on one side alone grades half of it.
    (a_visual_binds_a_field_the_model_does_not_define, 2),
    (a_model_table_is_not_a_mart_or_a_control_table, 2),
    (a_model_column_is_not_selected_by_its_mart, 2),
    (the_model_does_not_carry_every_figure_the_python_half_publishes, 2),
)

RULES = MODEL_RULES + RECONCILIATION_RULES

COLLECTIONS_READ = {rule.__name__: n for rule, n in RULES}

# Fallback only, for a caller with no Snowflake configuration in front of it. The real
# list comes from warehouse_tables below.
#
# The first version of this was a hand written pair naming load_audit and quarantine,
# and quarantine was wrong: the route writes to it in sqlite and no Terraform resource
# and no DDL file creates it in the warehouse. So the allowlist permitted a model
# importing a table the warehouse does not have, which is the same mistake this module
# was written to catch, made inside the module that catches it.
CONTROL_TABLES = ("load_audit",)


def warehouse_tables(snowflake_config):
    """Table names the Snowflake configuration creates, folded to the model's spelling.

    Read rather than listed. A list goes stale in the direction that passes, because a
    table removed from the configuration stays on the list and keeps being an allowed
    source for the report.

    The resource blocks are read rather than the raw text. A regular expression over
    every name attribute in the file was the first version and it returned forty seven
    names, because every column inside a table resource carries one too. An allowlist
    holding unit_price as a table is not an allowlist.

    Both sides are read. Terraform creates the landing tables and the audit, and
    infra/snowflake/control.sql carries DDL for the reader who wants the shape without
    reading HCL. Either one creating a table makes it a table the report may import.

    Snowflake upper cases an unquoted name and the model writes them lower case, so the
    fold is the same one dbt_rules does.
    """
    if not snowflake_config:
        return set(CONTROL_TABLES)
    names = set()
    for block in snowflake_config.get("blocks") or []:
        if block.get("kind") != "resource" or block.get("type") != "snowflake_table":
            continue
        declared = re.search(r'^\s*name\s*=\s*"([^"]+)"', block.get("body", ""), re.M)
        if declared:
            names.add(declared.group(1))
    for sql in (snowflake_config.get("sql") or {}).values():
        names.update(
            re.findall(
                r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?(?:[\w$]+\.)*([\w$]+)",
                sql,
                re.I,
            )
        )
    return {n.lower() for n in names}


# Rules that take the report alone, whatever group they are counted in. The grouping
# above is about how many artifacts a rule reads, which is what decides how many
# defects it needs. This is about the call signature. Keeping them apart stopped the
# visual rule being called with three arguments the day it was recounted as a
# reconciliation.
ONE_ARGUMENT = tuple(
    rule for rule, _ in RULES
    if rule.__name__ != "a_model_table_is_not_a_mart_or_a_control_table"
    and rule.__name__ != "a_model_column_is_not_selected_by_its_mart"
    and rule.__name__ != "the_model_does_not_carry_every_figure_the_python_half_publishes"
)


def findings(r, marts, control_tables=CONTROL_TABLES):
    out = []
    for rule, _ in RULES:
        if rule in ONE_ARGUMENT:
            details = rule(r)
        else:
            details = rule(r, marts, control_tables)
        for detail in details:
            out.append({"rule": rule.__name__, "detail": detail})
    return out
