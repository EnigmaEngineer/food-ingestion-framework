"""Rules over the dbt project, read as text, and reconciled against the warehouse.

dbt parse is the grading available with no account, and this module exists because of
what parse turned out not to grade. Parse resolved every relation in this project
against the Snowflake adapter and exited zero, and every schema it resolved into was a
schema no Terraform resource creates. Four source column names did not exist on the
table the configuration declares either. Parse checks that a project is consistent with
itself. It has no opinion about whether the warehouse it names is the warehouse the
repository builds, because it never connects and the configuration is in another tool.

That is the 2026-11-16 decision about a namespace spread across two tools arriving in a
new place, and the answer is the same one. Something has to read both sides. So the
rules below split into two groups.

The first group reads the dbt project alone. A model with no entry in a schema file, a
ref to a model that is not there, a division left out of the staging model that has to
do it.

The second group is the reconciliation, and it is the half worth having. Every source
table dbt declares has to be a table the Snowflake configuration creates. Every source
column has to be a column on that table. Every schema a model resolves into has to be
a schema some resource declares. The database in the profile has to be the database
Terraform builds.

Identifiers are compared with case folded. Snowflake upper cases an unquoted name and
dbt writes these in lower case, so a comparison that respected case would report every
name as missing and the real disagreements would be invisible inside the noise.

The weakness is the one the other two rule modules have. Regular expressions over YAML
and SQL and HCL. The answer is the same. Every rule is pointed at a copy carrying a
defect written for it and has to refuse that copy.
"""

import re

from ingest import cost, infra_rules, snowflake_rules

SQL_LINE_COMMENT = re.compile(r"^[ \t]*--.*$", re.M)
JINJA_COMMENT = re.compile(r"\{#.*?#\}", re.S)

REF = re.compile(r"\{\{\s*ref\(\s*'([^']+)'\s*\)\s*\}\}")
SOURCE = re.compile(r"\{\{\s*source\(\s*'([^']+)'\s*,\s*'([^']+)'\s*\)\s*\}\}")
VAR = re.compile(r"\{\{\s*var\(\s*'([^']+)'\s*\)\s*\}\}")

# The staging model that has to divide, and the column it has to divide by. BLS
# publishes eggs per dozen and the egg contract declares each, so a model that carries
# the published price straight through reports a price variance of about minus ninety
# two percent on an item whose price is correct. Nothing else in this repository can
# see that, because both numbers are valid dollar amounts in range.
BASIS_DIVISION = ("stg_market_prices", "per_invoice_unit")


def strip_sql_comments(text):
    return SQL_LINE_COMMENT.sub("", JINJA_COMMENT.sub("", text))


def _fold(name):
    return (name or "").strip().strip('"').lower()


def _yaml_list_under(text, key):
    """Values of `- name: x` entries, in document order. Enough for these rules.

    PyYAML is a dependency of this repository already and parsing would be better, and
    it is not used here on purpose. These rules have to refuse a defect planted as a
    string edit in a file that may no longer be valid YAML, and a parse that raises
    first reports nothing about the thing the rule was asked.
    """
    return re.findall(r"^\s*-\s+{}:\s*(\S+)".format(re.escape(key)), text, re.M)


def read_project(dbt_dir):
    """Everything these rules read, with no dbt installed and no warehouse.

    fixtures/ is skipped for the reason infra_rules skips infra/fixtures. It holds a
    project carrying a deliberate defect for the parse control, and a rule reading it
    would refuse the real repository.
    """
    project = (dbt_dir / "dbt_project.yml").read_text(encoding="utf-8")
    profiles = (dbt_dir / "profiles.yml").read_text(encoding="utf-8")
    packages_path = dbt_dir / "packages.yml"
    packages = packages_path.read_text(encoding="utf-8") if packages_path.exists() else ""

    models = {}
    schema_files = {}
    for path in sorted((dbt_dir / "models").rglob("*.sql")):
        models[path.stem] = path.read_text(encoding="utf-8")
    for path in sorted((dbt_dir / "models").rglob("*.yml")):
        # Keyed by the path relative to models/ and not by the file name. Both
        # models/marts/schema.yml and models/staging/schema.yml are called schema.yml,
        # which is the dbt convention, so keying on the name dropped one of them and
        # a_model_has_no_entry_in_a_schema_file reported seven models as undescribed on
        # its first run against a project where every one of them was described.
        schema_files[str(path.relative_to(dbt_dir / "models"))] = path.read_text(
            encoding="utf-8"
        )

    macros = {}
    for path in sorted((dbt_dir / "macros").rglob("*.sql")):
        macros[path.stem] = path.read_text(encoding="utf-8")

    seeds = {}
    for path in sorted((dbt_dir / "seeds").rglob("*.csv")):
        seeds[path.stem] = path.read_text(encoding="utf-8")

    sources_yml = schema_files.get("sources.yml", "")
    return {
        "project": project,
        "profiles": profiles,
        "packages": packages,
        "models": models,
        "schema_files": schema_files,
        "macros": macros,
        "seeds": seeds,
        "source_tables": source_tables(sources_yml),
        "declared_schemas": declared_schemas(project),
    }


def source_tables(sources_yml):
    """Table name to its declared column names, from the sources file.

    The split is on the table entries rather than a parse, so a column block that lost
    its indentation lands under the table above it. That is the shape a defect takes
    here and the rule is meant to see it as a missing column rather than raise.
    """
    out = {}
    chunks = re.split(r"^      - name: ", sources_yml, flags=re.M)[1:]
    for chunk in chunks:
        name = chunk.split("\n", 1)[0].strip()
        cols = re.findall(r"^\s+-\s+name:\s*(\S+)", chunk, re.M)
        out[name] = [c for c in cols]
    return out


def declared_schemas(project_yml):
    """Schema names dbt_project.yml sets with +schema, plus the seed schema."""
    return [m.strip() for m in re.findall(r"^\s*\+schema:\s*(\S+)", project_yml, re.M)]


def refs(model_sql):
    return REF.findall(strip_sql_comments(model_sql))


def sources_used(model_sql):
    return SOURCE.findall(strip_sql_comments(model_sql))


# The rules below this point read the dbt project and nothing else. They are the half
# dbt parse mostly duplicates, and they are here because the suite runs on a clone with
# no dbt installed.


def a_model_has_no_entry_in_a_schema_file(p):
    """Every model is described somewhere, so a column test has a place to live."""
    described = set()
    for text in p["schema_files"].values():
        described.update(_yaml_list_under(text, "name"))
    missing = [name for name in sorted(p["models"]) if name not in described]
    return ["model {} has no schema file entry".format(n) for n in missing]


def a_ref_names_something_that_is_not_there(p):
    """A ref or a seed reference that resolves to nothing.

    dbt parse catches this and the rule is here anyway, because the suite runs on a
    clone with no dbt and a project that cannot be parsed locally is a project whose
    graph nothing checks between runs.
    """
    known = set(p["models"]) | set(p["seeds"])
    bad = []
    for name, sql in sorted(p["models"].items()):
        for target in refs(sql):
            if target not in known:
                bad.append("{} refs {} which does not exist".format(name, target))
    return bad


def the_basis_division_is_missing(p):
    """The staging model that converts a published unit has to divide.

    This rule is the whole reason the module exists. Leaving the division out gives a
    model that parses, runs, returns a number for every row and is wrong on one item by
    a factor of twelve.
    """
    model, column = BASIS_DIVISION
    sql = p["models"].get(model)
    if sql is None:
        return ["{} is missing".format(model)]
    body = strip_sql_comments(sql)
    if not re.search(r"/\s*(cast\(\s*)?{}".format(re.escape(column)), body, re.I):
        return ["{} does not divide by {}".format(model, column)]
    return []


def the_schema_override_is_absent(p):
    """Without the generate_schema_name override dbt appends rather than replaces.

    A profile schema of analytics and a model schema of marts resolve to
    analytics_marts, which is a schema nothing creates, and the failure arrives at run
    time rather than at parse time.
    """
    macro = p["macros"].get("generate_schema_name")
    if macro is None:
        return ["generate_schema_name is not overridden"]
    if "custom_schema_name" not in macro:
        return ["generate_schema_name does not read custom_schema_name"]
    return []


def packages_names_something_that_cannot_be_installed(p):
    """A declared package blocks every parse until it is on disk.

    dbt refuses to parse a project whose packages.yml names a package that is not in
    dbt_packages, and dbt deps cannot reach the registry from the machine this is built
    on. So a package named here takes every other check in this repository down with it.
    """
    body = p["packages"]
    if not body.strip():
        return []
    named = re.findall(r"^\s*-\s+package:\s*(\S+)", body, re.M)
    return ["packages.yml names {} and dbt deps cannot reach the registry".format(n)
            for n in named]


def the_basis_threshold_disagrees_with_the_python_half(p):
    """One number, two files, and a gate rather than somebody remembering.

    cost.BASIS_SUSPECT_SHARE and the dbt var are the same threshold. The 2026-11-25
    decision says a figure a document and a manifest share needs a gate, and this is
    that shape with a model file in place of the document.
    """
    m = re.search(r"^\s*basis_suspect_share:\s*([0-9.]+)", p["project"], re.M)
    if m is None:
        return ["dbt_project.yml declares no basis_suspect_share"]
    declared = float(m.group(1))
    if declared != cost.BASIS_SUSPECT_SHARE:
        return ["dbt var basis_suspect_share is {} and cost.BASIS_SUSPECT_SHARE is {}".format(
            declared, cost.BASIS_SUSPECT_SHARE)]
    return []


def a_model_uses_a_var_the_project_does_not_declare(p):
    """A var with no value in dbt_project.yml fails at compile and not at parse."""
    declared = set(re.findall(r"^\s{2}(\w+):", _vars_block(p["project"]), re.M))
    bad = []
    for name, sql in sorted(p["models"].items()):
        for used in VAR.findall(strip_sql_comments(sql)):
            if used not in declared:
                bad.append("{} uses var {} which the project does not declare".format(
                    name, used))
    return bad


def _vars_block(project_yml):
    m = re.search(r"^vars:\n((?:[ \t]+.*\n)+)", project_yml, re.M)
    return m.group(1) if m else ""


# The rules below this point take the configuration as a second argument. They are the
# half parse cannot do at all, because the warehouse is in another tool.


def a_source_table_is_not_in_the_warehouse_configuration(p, cfg):
    """Every table dbt reads has to be a table some resource creates.

    Case folded, because Snowflake upper cases an unquoted identifier and dbt writes
    these in lower case.
    """
    built = {_fold(n) for n in _table_names(cfg)}
    bad = [name for name in sorted(p["source_tables"]) if _fold(name) not in built]
    return ["source table {} is not declared in the configuration".format(n) for n in bad]


def a_source_column_is_not_on_the_table(p, cfg):
    """Every source column dbt names has to exist on the table it reads.

    This is the rule that found four names on its first run. The Terraform table
    carried a comment saying its shape follows the contract and it did not.
    """
    tables = _table_columns(cfg)
    bad = []
    for table, columns in sorted(p["source_tables"].items()):
        have = tables.get(_fold(table))
        if have is None:
            continue
        for column in columns:
            if _fold(column) not in have:
                bad.append("{}.{} is not a column on the declared table".format(
                    table, column))
    return bad


def a_model_schema_is_not_created_by_terraform(p, cfg):
    """Every schema a model resolves into has to be a schema some resource creates.

    A dbt run against a schema nothing created fails per model at run time, which is
    after the warehouse has been paid for and after the pipeline reported a deploy.
    """
    built = {_fold(_attr_value(b["body"], "name")) for b in snowflake_rules._of_type(
        cfg["blocks"], "snowflake_schema")}
    bad = [s for s in p["declared_schemas"] if _fold(s) not in built]
    return ["model schema {} is not created by any snowflake_schema resource".format(s)
            for s in sorted(set(bad))]


def the_profile_database_is_not_the_one_terraform_builds(p, cfg):
    """The database in profiles.yml against the one the configuration creates.

    The Terraform name is built from a prefix variable, so the comparison is against
    the variable's own default rather than against the expression.
    """
    m = re.search(r"^\s*database:\s*(\S+)", p["profiles"], re.M)
    if m is None:
        return ["profiles.yml names no database"]
    declared = _fold(m.group(1))
    built = _fold(_database_name(cfg))
    if built and declared != built:
        return ["profiles.yml reads {} and the configuration builds {}".format(
            declared, built)]
    return []


def _attr_value(body, name):
    raw = infra_rules._attr(body, name)
    if raw is None:
        return None
    m = re.search(r'"([^"]*)"', raw)
    return m.group(1) if m else raw.strip()


def _table_names(cfg):
    out = []
    for b in snowflake_rules._of_type(cfg["blocks"], "snowflake_table"):
        name = _attr_value(b["body"], "name")
        if name:
            out.append(name)
    return out


def _table_columns(cfg):
    """Table name folded, to the set of its folded column names."""
    out = {}
    for b in snowflake_rules._of_type(cfg["blocks"], "snowflake_table"):
        name = _attr_value(b["body"], "name")
        if not name:
            continue
        cols = re.findall(r"column\s*\{[^}]*?name\s*=\s*\"([^\"]+)\"", b["body"], re.S)
        out[_fold(name)] = {_fold(c) for c in cols}
    return out


def _database_name(cfg):
    """The database the configuration creates, with the prefix variable substituted.

    upper("${var.name_prefix}_ingest") is the expression and the prefix has a default,
    so the name is derivable without a plan. A prefix with no default returns None and
    the rule above says nothing rather than guessing.
    """
    for b in cfg["blocks"]:
        if b["kind"] == "resource" and b["type"] == "snowflake_database":
            raw = infra_rules._attr(b["body"], "name") or ""
            m = re.search(r'\$\{var\.(\w+)\}([a-z_]*)', raw)
            if m is None:
                return _attr_value(b["body"], "name")
            prefix = _variable_default(cfg, m.group(1))
            if prefix is None:
                return None
            return prefix + m.group(2)
    return None


def _variable_default(cfg, name):
    for b in cfg["blocks"]:
        if b["kind"] == "variable" and b["type"] == name:
            return _attr_value(b["body"], "default")
    return None


# The second element is how many independent collections the rule reads, and it is the
# authority for that number. ingest/dbt_defects.py reads it rather than keeping its own
# list, which it did at first. A mutation pass moved every one of these from one to two
# and all eleven survived, because the only thing that knew which rules read two
# collections was a set literal in the other module. One fact in two places, and the
# copy nobody read was this one.
PROJECT_RULES = (
    (a_model_has_no_entry_in_a_schema_file, 1),
    (a_ref_names_something_that_is_not_there, 1),
    (the_basis_division_is_missing, 1),
    (the_schema_override_is_absent, 1),
    (packages_names_something_that_cannot_be_installed, 1),
    (the_basis_threshold_disagrees_with_the_python_half, 1),
    (a_model_uses_a_var_the_project_does_not_declare, 1),
)

# Two each. The dbt project and the Snowflake configuration, and a defect in one of
# them is a different failure with a different owner from a defect in the other.
RECONCILIATION_RULES = (
    (a_source_table_is_not_in_the_warehouse_configuration, 2),
    (a_source_column_is_not_on_the_table, 2),
    (a_model_schema_is_not_created_by_terraform, 2),
    (the_profile_database_is_not_the_one_terraform_builds, 2),
)

RULES = PROJECT_RULES + RECONCILIATION_RULES

COLLECTIONS_READ = {rule.__name__: n for rule, n in RULES}


def findings(p, cfg):
    out = []
    for rule, _ in PROJECT_RULES:
        for detail in rule(p):
            out.append({"rule": rule.__name__, "detail": detail})
    for rule, _ in RECONCILIATION_RULES:
        for detail in rule(p, cfg):
            out.append({"rule": rule.__name__, "detail": detail})
    return out
