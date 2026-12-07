"""Drift a per row range check cannot see.

The 2026-11-26 measurement in this repository is the reason this module exists. A
contract declares a unit and a plausible range per quantity column, and a supplier
switching that column from pounds to kilograms was caught 0 times in 84 rows, because
the quiet direction sends a smaller number and every row lands further inside a range
it already passed. The loud direction was caught 46 times in 84, and only on the rows
whose original value was high enough that the factor pushed them over the bound.

So the three checks here are all about the batch rather than about a row. Each one is
blind to something the next one sees, and the table in the README is the point of the
module rather than any single check.

``the_declared_unit_is_permitted_and_unchanged`` reads the unit the row carries in its
own field. The first version of it compared that field against the one unit the contract
declared, and it refused 14 of the 84 rows in this repository's own corpus on its first
run. Those 14 were right and the contract was wrong: eggs are bought by the each and
everything else by the pound, so a quantity column on a distributor's invoice does not
have one unit. That is the fourth time here that a new rule has failed against committed
configuration before it caught anything, and it is the reason the contract now declares a
permitted set and a group.

So the check asks two questions. Is this unit one the contract permits at all, and is it
the unit this group sent last time. The second is what catches an honest supplier, the
one who changes the number and updates the field beside it. Neither reaches a supplier
whose extract changes the quantity and leaves the unit field alone. Writing a check that
only fires where the answer is already visible is a mistake recorded here on 2026-10-26,
so the check ships with its blind arm measured beside it.

``the_declared_identity_holds`` reads an arithmetic relation the contract declares
between columns, which on an invoice is quantity times unit price against extended
cost. It catches a partial relabel, where the quantity field changes unit and the price
and the money do not. It does not catch a consistent relabel, because a supplier
billing the same money for the same goods sends a quantity 2.2 times smaller and a unit
price 2.2 times larger and the product is unchanged.

``the_batch_agrees_with_its_baseline`` is the only one that reaches the consistent case.
It compares the batch's median per group against a trailing median from loads already
accepted. A consistent relabel moves both medians by the factor, and no bound on a
single value can see that because every value is still a plausible dollar amount. Its
cost is a history. The first load of a source has no baseline, which is exactly the
moment a wrong unit lands, and that hole is measured rather than described.
"""

from ingest import units


class DriftFinding:
    """One batch level finding.

    Carries the numbers it was computed from rather than a sentence about them. A
    finding a reviewer cannot recompute is a finding they have to take on trust, and the
    whole argument of this repository is that a check states its evidence.
    """

    def __init__(self, kind, column, detail, observed=None, expected=None, rows=None):
        self.kind = kind
        self.column = column
        self.detail = detail
        self.observed = observed
        self.expected = expected
        self.rows = rows or []

    def as_dict(self):
        return {
            "kind": self.kind,
            "column": self.column,
            "detail": self.detail,
            "observed": self.observed,
            "expected": self.expected,
            "rows": list(self.rows),
        }

    def __repr__(self):
        return "DriftFinding({}, {}, {})".format(self.kind, self.column, self.detail)


def unit_bearing_columns(doc):
    """Columns whose contract entry names a second column carrying the unit.

    A contract opting in is the design. A framework that guessed at a name like
    ``<column>_unit`` would silently stop checking the day a source spelled it
    differently, and nothing would report that the check had gone quiet.
    """
    out = []
    for col in doc.get("columns") or []:
        if isinstance(col, dict) and col.get("unit_column"):
            out.append(col)
    return out


def permitted_units(col):
    """The units a contract allows in a column's unit field.

    Falls back to the single declared unit when no set is given, so a contract written
    before the set existed keeps the stricter reading rather than silently permitting
    anything.
    """
    values = col.get("unit_values")
    if values:
        return list(values)
    return [col["unit"]]


def group_units(rows, unit_field, group_by):
    """The distinct units each group sent, with the row count behind each one."""
    out = {}
    for row in rows:
        unit = row.get(unit_field)
        if unit is None:
            continue
        key = tuple(row.get(g) for g in group_by)
        out.setdefault(key, {}).setdefault(unit, 0)
        out[key][unit] += 1
    return out


def the_declared_unit_is_permitted_and_unchanged(doc, rows, baseline=None):
    """Two questions about the unit a row carries in its own field.

    An unpermitted unit is reported once per distinct value rather than once per row.
    Eighty four rows that all say kg are one supplier change, and eighty four findings
    would bury the two rows that say something else.

    A group sending two units inside one batch is reported as well, because that is the
    switch happening mid file and it is the one case where no history is needed to see
    it.
    """
    findings = []
    for col in unit_bearing_columns(doc):
        name = col["name"]
        field = col["unit_column"]
        permitted = set(permitted_units(col))
        group_by = col.get("unit_group") or []

        seen = {}
        for i, row in enumerate(rows):
            value = row.get(field)
            if value is None or value in permitted:
                continue
            seen.setdefault(value, []).append(i)
        for value, indexes in sorted(seen.items()):
            findings.append(
                DriftFinding(
                    "unpermitted_declared_unit",
                    name,
                    "{} rows declare {} in {} and the contract permits {}".format(
                        len(indexes), value, field, ", ".join(sorted(permitted))
                    ),
                    observed=value,
                    expected=sorted(permitted),
                    rows=indexes,
                )
            )
        if not group_by:
            continue
        per_group = group_units(rows, field, group_by)
        for key in sorted(per_group, key=lambda k: tuple("" if v is None else str(v) for v in k)):
            units_here = per_group[key]
            label = "/".join(str(k) for k in key)
            if len(units_here) > 1:
                findings.append(
                    DriftFinding(
                        "declared_unit_change",
                        name,
                        "group {} sends {} inside one batch".format(
                            label, " and ".join(sorted(units_here))
                        ),
                        observed=sorted(units_here),
                        rows=[
                            i
                            for i, row in enumerate(rows)
                            if tuple(row.get(g) for g in group_by) == key
                        ],
                    )
                )
                continue
            prior = (baseline or {}).get(key)
            was = prior.get("unit") if prior else None
            now = next(iter(units_here))
            if was is None:
                continue
            if was != now:
                findings.append(
                    DriftFinding(
                        "declared_unit_change",
                        name,
                        "group {} sent {} before and sends {} now".format(label, was, now),
                        observed=now,
                        expected=was,
                        rows=[
                            i
                            for i, row in enumerate(rows)
                            if tuple(row.get(g) for g in group_by) == key
                        ],
                    )
                )
    return findings


def the_declared_identity_holds(doc, rows, share_to_break=0.1):
    """Grade each identity the contract declares between its own columns.

    share_to_break is a share of the rows and not a count, because a batch is whatever
    arrived in the window and a fixed count would be strict on a small file and loose on
    a large one. One row failing an identity is a bad row and belongs in quarantine. Most
    of them failing is the source having changed, and a route that quarantines the batch
    one row at a time has only refused the load with extra bookkeeping.

    The floor is the part that was missing until the route got a caller. A share only
    separates those two readings once the batch is big enough that one bad row sits
    below the threshold, and at ten rows against a tenth it does not. So a single bad row
    in a batch of ten read as the source having changed, and a reviewer releasing ten
    rows with one still wrong got the nine good ones refused with it.

    The floor is derived from the share rather than chosen, because a chosen one goes
    stale the moment somebody moves the share and nothing says they disagree.
    """
    min_rows_for_share = int(1 / share_to_break) + 1
    findings = []
    for identity in doc.get("identities") or []:
        factors = identity["product"]
        target = identity["equals"]
        tolerance = identity.get("tolerance", 0.01)
        bad = []
        graded = 0
        for i, row in enumerate(rows):
            values = [row.get(f) for f in factors]
            expected = row.get(target)
            if expected is None or any(v is None for v in values):
                continue
            graded += 1
            product = 1.0
            for v in values:
                product *= v
            if abs(product - expected) > tolerance:
                bad.append(i)
        if not graded or not bad:
            continue
        share = len(bad) / graded
        batch_level = graded >= min_rows_for_share and share >= share_to_break
        findings.append(
            DriftFinding(
                "identity_break" if batch_level else "identity_row_break",
                target,
                "{} of {} rows fail {} equals {} within {}".format(
                    len(bad), graded, " times ".join(factors), target, tolerance
                ),
                observed=round(share, 4),
                expected=0.0,
                rows=bad,
            )
        )
    return findings


def group_medians(rows, column, group_by):
    """Median of a column per group key, with the row count behind each median.

    A median rather than a mean because one mistyped quantity moves a mean on a small
    group and a unit change moves every row. The count travels with it so a caller can
    refuse to compare a group of one.
    """
    buckets = {}
    for row in rows:
        value = row.get(column)
        if value is None:
            continue
        key = tuple(row.get(g) for g in group_by)
        buckets.setdefault(key, []).append(value)
    out = {}
    for key, values in buckets.items():
        values.sort()
        n = len(values)
        mid = n // 2
        median = values[mid] if n % 2 else (values[mid - 1] + values[mid]) / 2.0
        out[key] = {"median": median, "rows": n}
    return out


def the_batch_agrees_with_its_baseline(doc, rows, baseline, min_rows=3):
    """Compare each group's median against the trailing median for that group.

    baseline maps a group key to a mapping holding a median and a row count, which is
    what control.read_baseline returns. A group absent from the baseline is reported as
    unbaselined rather than passed, because a silent no opinion is how this check goes
    quiet without anybody noticing.
    """
    findings = []
    for col in doc.get("columns") or []:
        if not isinstance(col, dict):
            continue
        band = col.get("baseline_band")
        group_by = col.get("baseline_group")
        if not band or not group_by:
            continue
        name = col["name"]
        low, high = band
        unit = col.get("unit")
        current = group_medians(rows, name, group_by)
        for key in sorted(current, key=lambda k: tuple("" if v is None else str(v) for v in k)):
            seen = current[key]
            if seen["rows"] < min_rows:
                continue
            prior = (baseline or {}).get(key)
            if prior is None:
                findings.append(
                    DriftFinding(
                        "unbaselined_group",
                        name,
                        "group {} has no trailing median, so nothing grades its level".format(
                            "/".join(str(k) for k in key)
                        ),
                        observed=round(seen["median"], 6),
                        expected=None,
                    )
                )
                continue
            if not prior.get("median"):
                continue
            ratio = seen["median"] / prior["median"]
            if low <= ratio <= high:
                continue
            findings.append(
                DriftFinding(
                    "baseline_shift",
                    name,
                    "group {} sits at {} times its trailing median, outside {} to {}".format(
                        "/".join(str(k) for k in key), round(ratio, 4), low, high
                    ),
                    observed=round(ratio, 6),
                    expected=[low, high],
                )
            )
        if unit and not units.is_additive(unit):
            findings.append(
                DriftFinding(
                    "no_total_available",
                    name,
                    "{} is in the {} family, so there is no control total to reconcile"
                    " and the baseline is the only level check on this column".format(
                        unit, units.family_of(unit)
                    ),
                    observed=unit,
                )
            )
    return findings


# the unit check takes the baseline and the identity check does not, so grade_batch
# calls them by name rather than looping. A loop would need every check to take the
# same arguments, and the version of that which passes the baseline to everything is how
# a check ends up ignoring it without anybody noticing.
CHECKS = (
    the_declared_unit_is_permitted_and_unchanged,
    the_declared_identity_holds,
    the_batch_agrees_with_its_baseline,
)

# Kinds that say the source changed rather than that a row is bad. A route cannot fix
# any of these by setting rows aside, because every row carries the same defect.
BATCH_KINDS = (
    "unpermitted_declared_unit",
    "declared_unit_change",
    "identity_break",
    "baseline_shift",
)


def grade_batch(doc, rows, baseline=None, unit_baseline=None):
    """Every drift check over one batch, in a fixed order.

    Two baselines because they key on different things. The level baseline is per group
    for one numeric column and the unit baseline is per group for the unit field, and a
    single mapping holding both would make the level check read a unit.
    """
    findings = []
    findings.extend(
        the_declared_unit_is_permitted_and_unchanged(doc, rows, unit_baseline)
    )
    findings.extend(the_declared_identity_holds(doc, rows))
    findings.extend(the_batch_agrees_with_its_baseline(doc, rows, baseline))
    return findings


def batch_level(findings):
    return [f for f in findings if f.kind in BATCH_KINDS]
