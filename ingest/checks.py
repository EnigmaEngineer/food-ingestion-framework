"""Grade a batch of rows against a contract that has already passed contract.py.

Four kinds of finding, and they are not equally useful. A missing required column and
an unexpected column are loud and a type mismatch is loud. The range check is the only
one aimed at a value that is the right type and the wrong number, and the measurement
in scripts/measure.py is there to say how much it actually catches.

Ranges are compared in the family's canonical unit so that a supplier switching the
unit of a column moves the value relative to a fixed bound. Whether that is enough to
notice is a separate question and it has an answer in the README.
"""

from ingest import units

TYPE_CHECKS = {
    "string": lambda v: isinstance(v, str),
    "boolean": lambda v: isinstance(v, bool),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "timestamp": lambda v: isinstance(v, str) and len(v) >= 19,
    "date": lambda v: isinstance(v, str) and len(v) == 10,
    "identifier": lambda v: isinstance(v, (str, int)) and not isinstance(v, bool),
    "epoch_ms": lambda v: isinstance(v, int) and not isinstance(v, bool),
}


class Verdict:
    def __init__(self, source_id, rows_total):
        self.source_id = source_id
        self.rows_total = rows_total
        self.findings = []
        self.rows_flagged = set()

    def flag(self, kind, detail, row_index=None):
        self.findings.append({"kind": kind, "detail": detail, "row": row_index})
        if row_index is not None:
            self.rows_flagged.add(row_index)

    @property
    def ok(self):
        return not self.findings

    @property
    def counts(self):
        by_kind = {}
        for f in self.findings:
            by_kind[f["kind"]] = by_kind.get(f["kind"], 0) + 1
        return {
            "rows_total": self.rows_total,
            "rows_flagged": len(self.rows_flagged),
            "findings": len(self.findings),
            "by_kind": by_kind,
            "verdict": "pass" if self.ok else "break",
        }


def _range_in_canonical(col):
    low, high = col["range"]
    return units.to_canonical(low, col["unit"]), units.to_canonical(high, col["unit"])


def grade_batch(doc, rows, declared_unit_override=None):
    """Grade rows against the contract.

    declared_unit_override maps a column name to the unit the rows are actually in,
    which is how the drift arms are built. It never changes the contract, so the bound
    stays where the contract put it and only the reading moves. That is the point.
    """
    verdict = Verdict(doc["source_id"], len(rows))
    declared = {c["name"]: c for c in doc["columns"]}
    required = list(doc.get("required") or [])
    pk = list(doc.get("primary_key") or [])
    override = declared_unit_override or {}

    seen_keys = {}
    for i, row in enumerate(rows):
        for name in required:
            if name not in row or row[name] is None:
                verdict.flag("missing_required", "row {} has no {}".format(i, name), i)
        for name in row:
            if name not in declared:
                verdict.flag("unexpected_column", "row {} carries {}".format(i, name), i)
        for name, value in row.items():
            col = declared.get(name)
            if col is None or value is None:
                continue
            checker = TYPE_CHECKS.get(col["type"])
            if checker and not checker(value):
                verdict.flag(
                    "type_mismatch",
                    "row {} column {} is not {}".format(i, name, col["type"]),
                    i,
                )
                continue
            if col["type"] in ("number", "integer") and "range" in col and "unit" in col:
                low, high = _range_in_canonical(col)
                reading_unit = override.get(name, col["unit"])
                seen = units.to_canonical(value, reading_unit)
                if seen < low or seen > high:
                    verdict.flag(
                        "out_of_range",
                        "row {} column {} reads {} in canonical units".format(i, name, round(seen, 4)),
                        i,
                    )
        if pk:
            key = tuple(row.get(k) for k in pk)
            if key in seen_keys:
                verdict.flag(
                    "duplicate_key",
                    "row {} repeats the key first seen at row {}".format(i, seen_keys[key]),
                    i,
                )
            else:
                seen_keys[key] = i
    return verdict


def control_total(doc, rows, column):
    """Row count and a sum, which is what the load audit reconciles on.

    The sum is taken in canonical units so a source that changes unit changes the
    total. A count alone would not move at all.
    """
    col = {c["name"]: c for c in doc["columns"]}[column]
    total = 0.0
    for row in rows:
        value = row.get(column)
        if value is None:
            continue
        total += units.to_canonical(value, col["unit"])
    return {"rows": len(rows), "column": column, "total": round(total, 6)}


def relabel_unit(rows, column, factor):
    """Build a drift arm by scaling a column, as a unit change would.

    A supplier moving a weight column from pounds to kilograms reports a number 2.2
    times smaller for the same goods. The scale is the whole edit and the column name,
    the type and every null stay exactly where they were.
    """
    out = []
    for row in rows:
        copied = dict(row)
        if copied.get(column) is not None:
            copied[column] = copied[column] * factor
        out.append(copied)
    return out
