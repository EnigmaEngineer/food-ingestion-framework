"""An external stage and COPY INTO, modelled locally, because the load metadata decides.

Snowflake is not reachable from this run. cloud-ids.md carries a blank account
identifier and a blank CI user name, and a scheduled run never handles a credential, so
the SQL and the Terraform under infra/ go out ungraded by any Snowflake. What is
gradeable without an account is the part of the design the SQL does not decide. Which
numbers the audit records per load, and which of the things a COPY can do to a batch the
reconciliation can see.

So this is a model of three documented behaviours and nothing else. Everything that
publishes a figure from it calls it a model.

    A stage is a directory listing and COPY INTO walks it.
    Load metadata lives per target table and is keyed by the file's path together with
    its etag. A file whose path and etag are both in the metadata is skipped.
    ON_ERROR decides what a malformed row does. CONTINUE loads the rest of the file and
    reports rows_parsed separately from rows_loaded.

The keying is the reason this module exists. Load metadata is keyed by a path and not by
the rows inside it. The same payload written to the stage under a second name is a
second file and it loads. Yesterday's measurement said a control total travelling with
its payload cannot see a duplication at its own scope. This is the same blindness
arriving through a different mechanism, and the mechanism is the one people believe
protects them.

The vocabulary is Snowflake's on purpose. rows_parsed and rows_loaded and status are the
columns a COPY INTO result really has, so a reader comparing this against the SQL in
infra/snowflake is comparing like with like.
"""

import hashlib
import json

from ingest import checks, control, drift, quarantine

# Snowflake keeps load metadata for 64 days per target table. Nothing here expires it,
# because a model that expires on a clock would publish a figure that depends on when
# the suite ran. The expiry is in the README limitations instead.
ON_ERROR_MODES = ("ABORT_STATEMENT", "CONTINUE", "SKIP_FILE")

STATUSES = ("LOADED", "PARTIALLY_LOADED", "SKIPPED", "LOAD_FAILED")


def etag(rows, declared):
    """A content digest standing in for the etag the object store would return.

    Both halves of the payload go in. A supplier that corrects a trailer and leaves the
    rows alone has written a different file, and a digest over the rows alone would call
    that the same file and skip it.
    """
    body = repr([sorted(r.items()) for r in rows]) + repr(sorted((declared or {}).items()))
    return hashlib.sha256(body.encode("utf-8")).hexdigest()[:16]


class StagedFile:
    """One object in the stage. The path is what load metadata keys on."""

    def __init__(self, path, rows, declared=None, malformed=0):
        self.path = path
        self.rows = list(rows)
        self.declared = declared
        # malformed counts rows the file format cannot parse. They are counted and not
        # carried, because a row that does not parse never becomes a dict and modelling
        # it as one would make the parse failure indistinguishable from a type finding.
        self.malformed = malformed
        self.etag = etag(self.rows, declared)

    @property
    def rows_parsed(self):
        return len(self.rows) + self.malformed


class Stage:
    """A directory listing, ordered by path the way a COPY walks it."""

    def __init__(self):
        self._files = {}

    def put(self, staged):
        """Write an object to the stage, overwriting whatever was at that path.

        Overwriting is the case worth having. A supplier who fixes yesterday's file by
        replacing it leaves the path alone and changes the etag, and that is a different
        load metadata entry.
        """
        self._files[staged.path] = staged
        return staged

    def listing(self, prefix=""):
        return [self._files[p] for p in sorted(self._files) if p.startswith(prefix)]

    def remove(self, path):
        return self._files.pop(path, None)


class LoadMetadata:
    """What COPY INTO remembers per target table.

    A set of path and etag pairs. Keyed on both because that is what the service does,
    and because the two failure modes are different: a second path carrying the same
    rows loads, and a changed file at a known path loads too.
    """

    def __init__(self):
        self._seen = {}

    def loaded_already(self, table, staged):
        return (staged.path, staged.etag) in self._seen.get(table, set())

    def record(self, table, staged):
        self._seen.setdefault(table, set()).add((staged.path, staged.etag))

    def paths(self, table):
        return sorted({p for p, _ in self._seen.get(table, set())})


def copy_into(stage, metadata, table, prefix="", on_error="ABORT_STATEMENT", force=False):
    """Walk the stage and return what a COPY INTO would report, one row per file.

    force is FORCE = TRUE. It ignores load metadata, which is the documented way to
    re-load a file, and it is also the flag that turns an idempotent pipeline into one
    that duplicates on every retry.

    ABORT_STATEMENT loads nothing at all when any file holds an unparseable row, and
    that is the whole statement rather than the file. SKIP_FILE drops the file and keeps
    going. CONTINUE loads the rows that parsed. The three differ in what survives and
    all three return a result a caller can read as success.
    """
    if on_error not in ON_ERROR_MODES:
        raise ValueError("on_error must be one of {}".format(", ".join(ON_ERROR_MODES)))

    listing = stage.listing(prefix)
    candidates = []
    results = []
    for staged in listing:
        if not force and metadata.loaded_already(table, staged):
            results.append(
                {
                    "file": staged.path,
                    "status": "SKIPPED",
                    "rows_parsed": 0,
                    "rows_loaded": 0,
                    "errors_seen": 0,
                    "declared_rows": None,
                    "declared_total": None,
                }
            )
            continue
        candidates.append(staged)

    if on_error == "ABORT_STATEMENT" and any(s.malformed for s in candidates):
        for staged in candidates:
            results.append(
                {
                    "file": staged.path,
                    "status": "LOAD_FAILED",
                    "rows_parsed": staged.rows_parsed,
                    "rows_loaded": 0,
                    "errors_seen": staged.malformed,
                    "declared_rows": None,
                    "declared_total": None,
                }
            )
        return {"table": table, "on_error": on_error, "forced": force, "files": results, "rows": []}

    loaded_rows = []
    for staged in candidates:
        if staged.malformed and on_error == "SKIP_FILE":
            results.append(
                {
                    "file": staged.path,
                    "status": "LOAD_FAILED",
                    "rows_parsed": staged.rows_parsed,
                    "rows_loaded": 0,
                    "errors_seen": staged.malformed,
                    "declared_rows": None,
                    "declared_total": None,
                }
            )
            continue
        status = "PARTIALLY_LOADED" if staged.malformed else "LOADED"
        results.append(
            {
                "file": staged.path,
                "status": status,
                "rows_parsed": staged.rows_parsed,
                "rows_loaded": len(staged.rows),
                "errors_seen": staged.malformed,
                "declared_rows": None if staged.declared is None else staged.declared["rows"],
                "declared_total": None if staged.declared is None else staged.declared["total"],
            }
        )
        loaded_rows.extend(staged.rows)
        # The metadata entry goes in for a partially loaded file too. That is the
        # documented behaviour and it is the one that costs something: the rows the
        # format refused are gone and the file will not be read again, so a supplier
        # fixing them has to write a new path or somebody has to FORCE.
        metadata.record(table, staged)

    return {
        "table": table,
        "on_error": on_error,
        "forced": force,
        "files": results,
        "rows": loaded_rows,
    }


def reconcile_copy(doc, result, control_column):
    """Reconcile one COPY against the declarations of the files it actually read.

    Three numbers and they are three different questions.

    rows_loaded is what the target holds. rows_parsed is what the format could read.
    The declared total is the sum of the trailers of the files this COPY loaded, so a
    skipped file contributes nothing to either side and does not look like a shortfall.

    The verdict separates two cases that the row count alone cannot tell apart. A COPY
    that loaded nothing because every file was already in load metadata is a correct
    no_op. A COPY that loaded nothing with no file skipped is a break. Before the audit
    recorded files_skipped these were one row of zeroes.
    """
    files = result["files"]
    skipped = [f for f in files if f["status"] == "SKIPPED"]
    failed = [f for f in files if f["status"] == "LOAD_FAILED"]
    read = [f for f in files if f["status"] in ("LOADED", "PARTIALLY_LOADED")]

    rows_parsed = sum(f["rows_parsed"] for f in read)
    rows_loaded = sum(f["rows_loaded"] for f in read)

    undeclared = [f["file"] for f in read if f["declared_rows"] is None]
    if read and not undeclared:
        declared_rows = sum(f["declared_rows"] for f in read)
        declared_total = round(sum(f["declared_total"] for f in read), 6)
        basis = "declared"
    else:
        declared_rows = None
        declared_total = None
        basis = "none"

    arrived = checks.control_total(doc, result["rows"], control_column)
    if declared_total is None:
        variance = None
        row_variance = None
    else:
        variance = round(arrived["total"] - declared_total, 6)
        row_variance = rows_loaded - declared_rows

    if failed:
        verdict = "break"
    elif not read and skipped:
        verdict = "no_op"
    elif not read:
        verdict = "break"
    elif rows_loaded != rows_parsed:
        verdict = "break"
    elif declared_total is None:
        verdict = "break"
    elif abs(variance) > 0.005 or row_variance != 0:
        verdict = "break"
    else:
        verdict = "pass"

    return {
        "table": result["table"],
        "on_error": result["on_error"],
        "forced": result["forced"],
        "files_listed": len(files),
        "files_loaded": len(read),
        "files_skipped": len(skipped),
        "files_failed": len(failed),
        "rows_parsed": rows_parsed,
        "rows_loaded": rows_loaded,
        "rows_dropped_by_format": rows_parsed - rows_loaded,
        "declared_rows": declared_rows,
        "declared_total": declared_total,
        "arrived_total": arrived["total"],
        "variance": variance,
        "row_variance": row_variance,
        "control_basis": basis,
        "undeclared_files": undeclared,
        "verdict": verdict,
    }


def baselines_for(ctl, doc):
    """Read the trailing medians this contract's checks will ask for.

    Two mappings keyed on different things. The level baseline is the column carrying a
    baseline_band and the unit baseline is the column carrying a unit_column, and they
    are usually different columns. Returning one mapping would make the level check read
    a unit, which is why drift.grade_batch takes them apart.

    A contract declaring neither gets two empty mappings, and every drift check then has
    nothing to compare. That reports unbaselined rather than clean.
    """
    level = {}
    level_column = None
    for col in doc.get("columns") or []:
        if isinstance(col, dict) and col.get("baseline_band") and col.get("baseline_group"):
            level_column = col["name"]
            level = control.read_baseline(ctl, doc["source_id"], level_column)
            break

    unit = {}
    unit_column = None
    for col in drift.unit_bearing_columns(doc):
        unit_column = col["name"]
        unit = control.read_baseline(ctl, doc["source_id"], unit_column)
        break

    return {
        "level": level,
        "level_column": level_column,
        "unit": unit,
        "unit_column": unit_column,
    }


def land_batch(ctl, doc, rows, control_column, recon=None, extra_holds=None):
    """Route a graded batch, audit it, and move the watermark only over what landed.

    This is the caller control.write_baseline's docstring has named since 2026-12-06 and
    the module it routes through shipped the same day with nothing importing it. The
    route decided which findings can be answered by setting rows aside. This decides
    what the control table then records, and three of those decisions are the whole
    function.

    The watermark comes from the rows that landed and never from the batch. Taking the
    maximum over every row advances past a row that was set aside, so a quarantined
    newest row is skipped for good and a reviewer releasing it has nothing to replay
    against. The cost of the correct version is that a batch whose newest row is bad
    re-reads a window it has already partly loaded, and the duplicate key check is what
    catches that on the next poll.

    The baseline comes from the landed rows for the same reason. A row the route refused
    did not land, so letting its value into the trailing median moves the baseline
    toward the thing the check just rejected.

    A held batch writes no baseline, and the thing providing that is the landed list
    being empty rather than a check on the hold. There was a `not routed.held` condition
    here as well and a mutation pass could not kill it, which is how a guard that reads
    as the mechanism turns out to be decoration sitting next to the mechanism. It is
    gone. The emptiness is asserted instead, because that is the property the guarantee
    actually rests on.

    recon is the reconciliation from reconcile_copy when a COPY sat in front of this and
    None when nothing did. It decides the control columns in the audit row and nothing
    else, because a reconciliation is evidence about totals and the route is a decision
    about rows.

    extra_holds carries a reason from outside the contract checks. A total that does not
    reconcile is a property of the batch rather than of any row in it, so it holds the
    load by the same argument that a changed unit does. The caller passes it rather than
    the route inferring it, because the route reads findings and a variance is not one.
    """
    verdict = checks.grade_batch(doc, rows)
    reads = baselines_for(ctl, doc)
    findings = drift.grade_batch(doc, rows, reads["level"], reads["unit"])
    routed = quarantine.route(doc["source_id"], rows, verdict, findings)
    for reason in extra_holds or []:
        if reason not in routed.hold_reasons:
            routed.hold_reasons.append(reason)

    counts = dict(verdict.counts)
    counts["rows_flagged"] = len(routed.quarantined_indexes)
    counts["verdict"] = routed.counts["verdict"]

    landed = [rows[i] for i in routed.landed_indexes]
    watermark_column = doc["watermark_column"]
    high = max(
        (r[watermark_column] for r in landed if r.get(watermark_column) is not None),
        default=None,
    )

    load_id = control.record_load(
        ctl,
        doc["source_id"],
        counts,
        {
            "column": control_column,
            "source": None if recon is None else recon["declared_total"],
            "target": checks.control_total(doc, landed, control_column)["total"],
            "basis": "none" if recon is None else recon["control_basis"],
        },
        high_watermark=high,
        files=None
        if recon is None
        else {"loaded": recon["files_loaded"], "skipped": recon["files_skipped"]},
    )

    entries = quarantine.payloads(routed)
    if entries:
        control.quarantine_rows(ctl, doc["source_id"], load_id, entries)

    baselines_written = {}
    if landed:
        baselines_written = _write_baselines(ctl, doc, landed, reads)

    return {
        "load_id": load_id,
        "verdict": counts["verdict"],
        "rows_total": len(rows),
        "rows_landed": len(landed),
        "rows_quarantined": len(routed.quarantined_indexes),
        "held": routed.held,
        "hold_reasons": list(routed.hold_reasons),
        "advisories": [a["kind"] for a in routed.advisories],
        "findings_by_kind": verdict.counts["by_kind"],
        "drift_findings_by_kind": _by_kind(findings),
        "watermark_recorded": high,
        "watermark_after": control.get_watermark(ctl, doc["source_id"]),
        "baselines_written": baselines_written,
        "landed_rows": landed,
    }


def _write_baselines(ctl, doc, landed, reads):
    """Refresh the trailing medians from the rows that landed.

    The unit baseline carries the units each group sent alongside its median, because
    the unit check compares a group against the unit it used last time and a median
    cannot answer that.
    """
    written = {}
    if reads["level_column"]:
        name = reads["level_column"]
        written[name] = control.write_baseline(
            ctl,
            doc["source_id"],
            name,
            drift.group_medians(landed, name, _group_for(doc, name, "baseline_group")),
        )
    if reads["unit_column"]:
        name = reads["unit_column"]
        col = next(c for c in drift.unit_bearing_columns(doc) if c["name"] == name)
        # Keyed exactly the way the unit check keys it. unit_group is optional in a
        # contract, and the first version of this fell back to the level column's
        # baseline_group, which is a different column's grouping. The unit baseline
        # would then be written under keys the check that reads it never asks for, and
        # every group would report as unbaselined on a contract that declared no
        # unit_group. The fallback is the empty list, same as ingest/drift.py.
        group_by = col.get("unit_group") or []
        written[name] = control.write_baseline(
            ctl,
            doc["source_id"],
            name,
            drift.group_medians(landed, name, group_by),
            drift.group_units(landed, col["unit_column"], group_by),
        )
    return written


def _group_for(doc, name, key):
    for col in doc.get("columns") or []:
        if isinstance(col, dict) and col["name"] == name:
            return col.get(key) or []
    return []


def _by_kind(findings):
    out = {}
    for finding in findings:
        out[finding.kind] = out.get(finding.kind, 0) + 1
    return out


def reland_released(ctl, doc, control_column):
    """Replay the rows a reviewer released, through the same route that refused them.

    release_quarantined marked a decision and landed nothing, which left the only way
    out of quarantine a manual insert nobody wrote. This closes it and the shape matters
    more than the function. A released row goes back through land_batch rather than
    straight into the target, so a reviewer who released a row that is still wrong gets
    it quarantined again under the current reason instead of landing it on their say so.

    A release is therefore a decision to re-examine rather than a decision to accept.
    That is a weaker guarantee than it sounds and it is the honest one, because the
    reviewer saw one reason and the batch may break a second rule nobody looked at.

    Returns None when nothing is released, rather than an audit row over zero rows. An
    empty load is the no_op the stage reconciliation already names, and writing a second
    shape of it here would put two spellings of one thing in the table.
    """
    pending = control.released_awaiting_reland(ctl, doc["source_id"])
    if not pending:
        return None

    rows = [json.loads(entry["payload"]) for entry in pending]
    ids = [entry["quarantine_id"] for entry in pending]
    out = land_batch(ctl, doc, rows, control_column)
    control.mark_relanded(ctl, ids, out["load_id"])
    out["relanded_from"] = ids
    out["released_rows_offered"] = len(pending)
    return out


def load_stage_copy(ctl, doc, result, control_column, gate_on_reconciliation=True,
                    route=True):
    """Grade a COPY's rows, route them, and write one audit row for the load.

    route is left as a parameter rather than removed, because the two behaviours are the
    comparison this project ends on. route False is what this function did for five days:
    grade the batch, write an audit row saying break, and land every row anyway. The
    quarantine table was reachable from nothing. route True sends the batch through
    ingest/quarantine.py, so a per row finding costs its own row and a batch level
    finding costs the load.

    The reconciliation is the reason the old path was defensible at all. A variance is a
    strong signal and it was gated on, so a wrong total did stop the watermark. What it
    could not do is tell a supplier's three bad rows from a supplier's changed column,
    and those want different answers.
    """
    recon = reconcile_copy(doc, result, control_column)

    if recon["verdict"] == "no_op":
        # A no_op has nothing to grade, so a contract verdict over zero rows would
        # report pass and advance the watermark on a load that read nothing.
        verdict = checks.grade_batch(doc, result["rows"])
        counts = dict(verdict.counts)
        counts["verdict"] = "no_op"
        load_id = control.record_load(
            ctl,
            doc["source_id"],
            counts,
            {
                "column": control_column,
                "source": recon["declared_total"],
                "target": recon["arrived_total"],
                "basis": recon["control_basis"],
            },
            high_watermark=None,
            files={"loaded": recon["files_loaded"], "skipped": recon["files_skipped"]},
        )
        out = dict(recon)
        out.update(
            {
                "load_id": load_id,
                "rows_quarantined": 0,
                "rows_landed": 0,
                "findings_by_kind": verdict.counts["by_kind"],
                "audit_verdict": "no_op",
                "held": False,
                "hold_reasons": [],
                "watermark_recorded": None,
                "watermark_after": control.get_watermark(ctl, doc["source_id"]),
                "routed": route,
            }
        )
        return out

    if not route:
        return _load_stage_copy_unrouted(
            ctl, doc, result, control_column, recon, gate_on_reconciliation
        )

    holds = []
    if gate_on_reconciliation and recon["verdict"] != "pass":
        holds.append(
            "reconciliation_{}: declared {} against {} arrived".format(
                recon["verdict"], recon["declared_total"], recon["arrived_total"]
            )
        )

    landed = land_batch(
        ctl, doc, result["rows"], control_column, recon=recon, extra_holds=holds
    )

    out = dict(recon)
    out.update(
        {
            "load_id": landed["load_id"],
            "rows_quarantined": landed["rows_quarantined"],
            "rows_landed": landed["rows_landed"],
            "findings_by_kind": landed["findings_by_kind"],
            "drift_findings_by_kind": landed["drift_findings_by_kind"],
            "audit_verdict": landed["verdict"],
            "held": landed["held"],
            "hold_reasons": landed["hold_reasons"],
            "advisories": landed["advisories"],
            "watermark_recorded": landed["watermark_recorded"],
            "watermark_after": landed["watermark_after"],
            "baselines_written": landed["baselines_written"],
            "routed": True,
        }
    )
    return out


def _load_stage_copy_unrouted(ctl, doc, result, control_column, recon,
                              gate_on_reconciliation):
    """The behaviour before the route was wired, kept so the measurement has an arm.

    Every row lands. The audit row says break and the watermark does not move, which is
    the part people read as the quarantine working. Nothing is set aside and nothing
    reaches the quarantine table, so there is no record of which rows were the problem
    and no path for a reviewer.
    """
    verdict = checks.grade_batch(doc, result["rows"])
    counts = dict(verdict.counts)
    if gate_on_reconciliation and recon["verdict"] != "pass":
        counts["verdict"] = "break"
    watermark_column = doc["watermark_column"]
    high = max((r[watermark_column] for r in result["rows"]), default=None)

    load_id = control.record_load(
        ctl,
        doc["source_id"],
        counts,
        {
            "column": control_column,
            "source": recon["declared_total"],
            "target": recon["arrived_total"],
            "basis": recon["control_basis"],
        },
        high_watermark=high,
        files={"loaded": recon["files_loaded"], "skipped": recon["files_skipped"]},
    )

    out = dict(recon)
    out.update(
        {
            "load_id": load_id,
            "rows_quarantined": verdict.counts["rows_flagged"],
            # Every row lands on this path whatever was flagged, which is the finding.
            "rows_landed": len(result["rows"]),
            "findings_by_kind": verdict.counts["by_kind"],
            "audit_verdict": counts["verdict"],
            "held": False,
            "hold_reasons": [],
            "watermark_recorded": high,
            "watermark_after": control.get_watermark(ctl, doc["source_id"]),
            "routed": False,
        }
    )
    return out


def duplication_visibility(doc, control_column, rows, declared):
    """What each of the two mechanisms sees when one payload is loaded twice.

    Written as its own function because the result is a comparison and a comparison
    needs both arms computed the same way. Returns the reconciliation variance and the
    duplicate key count for a single load and for the same payload loaded under a second
    stage path.
    """
    one = StagedFile("stage/one.csv", rows, declared)
    two = StagedFile("stage/two.csv", rows, declared)

    def arm(files):
        stage = Stage()
        for f in files:
            stage.put(f)
        meta = LoadMetadata()
        result = copy_into(stage, meta, doc["target"]["table"])
        recon = reconcile_copy(doc, result, control_column)
        graded = checks.grade_batch(doc, result["rows"])
        return {
            "files_loaded": recon["files_loaded"],
            "rows_loaded": recon["rows_loaded"],
            "variance": recon["variance"],
            "row_variance": recon["row_variance"],
            "duplicate_keys": graded.counts["by_kind"].get("duplicate_key", 0),
            "reconciliation_verdict": recon["verdict"],
        }

    return {"single_path": arm([one]), "second_path_same_rows": arm([one, two])}

def replay_copies(ctl, doc, control_column, steps):
    """Run several COPYs in order against one control table and say what the audit missed.

    This is the function the day's measurement turned on and it was not the plan. The
    arms were built to show a duplication inside one COPY, where two files carrying the
    same rows land together and the variance reads zero while the key check flags every
    repeated key. That happens and it is in the arms.

    The worse case is the one that falls out of load metadata being keyed by a path. A
    payload that arrives again under a second name is a second file, and it lands on a
    later COPY rather than the same one. Every load then reconciles against its own
    file's trailer and every audit row is correct. There is no variance to find, because
    nothing is out by anything. The duplication only exists in the target table and only
    a question nobody is asking can see it.

    So this returns both sides. What the audit says, load by load, and what the table
    holds at the end. The gap between the two is the number worth publishing.

    steps is a list of callables, one per COPY, each returning the stage and the keyword
    arguments for that COPY. The load metadata is shared across the whole replay, which
    is the thing being modelled.
    """
    metadata = LoadMetadata()
    table = doc["target"]["table"]
    landed = []
    audited = []
    for step in steps:
        stage, kwargs = step()
        result = copy_into(stage, metadata, table, **kwargs)
        out = load_stage_copy(ctl, doc, result, control_column)
        landed.extend(result["rows"])
        audited.append(out)

    keys = [_row_key(doc, row) for row in landed]
    graded = checks.grade_batch(doc, landed)
    audited_rows = sum(a["rows_loaded"] for a in audited)
    audited_variance = sum(abs(a["variance"] or 0.0) for a in audited)
    return {
        "copies": len(audited),
        "per_copy": [
            {
                "load_id": a["load_id"],
                "files_loaded": a["files_loaded"],
                "files_skipped": a["files_skipped"],
                "rows_loaded": a["rows_loaded"],
                "variance": a["variance"],
                "verdict": a["verdict"],
            }
            for a in audited
        ],
        "audited_rows_loaded": audited_rows,
        "audited_absolute_variance": round(audited_variance, 6),
        "audit_rows_reporting_a_break": len([a for a in audited if a["verdict"] == "break"]),
        "rows_in_target": len(landed),
        "distinct_keys_in_target": len(set(keys)),
        "duplicated_rows_in_target": len(keys) - len(set(keys)),
        "duplicate_key_findings": graded.counts["by_kind"].get("duplicate_key", 0),
    }


def _row_key(doc, row):
    return tuple(row.get(k) for k in (doc.get("primary_key") or []))
