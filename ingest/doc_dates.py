"""Who decides a date this repository publishes, and whether anything compares the copies.

Three artifacts carry the date the USDA capture was taken. `fixtures/usda-published-7.json`
states it in `createdDate` and the service wrote that field. `measurements/usda-probe.json`
records it in `captured_on`. The README prints it in prose.

Measured before this module existed, by moving each of the three four months forward and
running the whole suite against the result. All three moved independently and 275 checks
passed every time. The probe field was the worst of them, because it came from a required
`--measured-on` argument, so the date attributed to a capture was whatever the operator
typed on the day.

The capture is the authority. It is the only one of the three written by a machine outside
this repository, and the other two are derived from it or compared against it.

The general rule this follows was recorded elsewhere in the program on 2026-11-25: a figure
a document and a manifest share needs a gate rather than somebody remembering. The addition
here is that the gate is worth nothing until one of the copies is named as the authority.
Three fields compared in a ring agree whenever they were all edited together.
"""

import re

# Tolerant of the wrap rather than run against a collapsed copy of the document. The
# date lands on its own line in the README and a defect has to edit the real text, so a
# pattern that only matches a collapsed copy cannot be used to write one.
PROSE_DATE = re.compile(
    r"committed capture of [\d,]+\s+reports\s+taken\s+on\s+(\d{4}-\d{2}-\d{2})"
)

DATE_IN_STAMP = re.compile(r"^(\d{4}-\d{2}-\d{2})\b")

SOURCES = (
    ("fixtures/usda-published-7.json", "createdDate", "the service"),
    ("measurements/usda-probe.json", "captured_on", "derived from the capture"),
    ("README.md", "the capture date in prose", "typed, and compared against the capture"),
)


def capture_date(payload):
    """The date part of the capture's own createdDate.

    Raises rather than returning None. A capture with no createdDate is not a capture
    this repository can date, and a probe manifest that silently recorded the absence
    would publish a null where a reader expects evidence.
    """
    stamp = payload.get("createdDate")
    if not stamp:
        raise ValueError("the capture carries no createdDate, so nothing here can date it")
    match = DATE_IN_STAMP.match(str(stamp).strip())
    if match is None:
        raise ValueError("createdDate {!r} does not start with a date".format(stamp))
    return match.group(1)


def cross_check(captured_on, supplied):
    """Why a supplied date should stop a probe, or None when it should not.

    Lives here rather than inside the probe script because a branch reachable only by a
    script that talks to the network is a branch nothing grades. The probe calls this and
    prints what comes back.
    """
    if supplied is None or supplied == captured_on:
        return None
    return "the capture says {} and --measured-on says {}".format(captured_on, supplied)


def prose_date(readme_text):
    """The capture date the README prints, or None when the sentence has changed shape."""
    match = PROSE_DATE.search(readme_text)
    return None if match is None else match.group(1)


def disagreements(readme_text, probe_manifest, capture_payload):
    """Every copy of the capture date that does not match the capture itself.

    Reads three collections and each of them is edited by its own planted defect. A
    single edit that moved the capture and one of the copies together would be refused
    for one reason and would grade neither.
    """
    authority = capture_date(capture_payload)
    out = []

    recorded = probe_manifest.get("captured_on")
    if recorded != authority:
        out.append(
            "the probe manifest records captured_on {} and the capture says {}".format(
                recorded, authority
            )
        )

    printed = prose_date(readme_text)
    if printed is None:
        out.append("the README no longer prints a capture date in the sentence that named it")
    elif printed != authority:
        out.append(
            "the README prints a capture date of {} and the capture says {}".format(
                printed, authority
            )
        )
    return out


def _probe_moves(readme_text, probe_manifest, capture_payload):
    moved = dict(probe_manifest)
    moved["captured_on"] = "2026-03-14"
    return readme_text, moved, capture_payload


def _prose_moves(readme_text, probe_manifest, capture_payload):
    """Moves the date inside the sentence the rule reads and nothing else in the file.

    An earlier version replaced the first occurrence of the date string anywhere in the
    document. A mutation pass turned the count argument from one to two and nothing could
    tell, because this README prints that date once. The count was never the point. The
    sentence is, so the edit is made on the match itself and there is no count to get
    wrong.
    """
    match = PROSE_DATE.search(readme_text)
    if match is None:
        return readme_text, probe_manifest, capture_payload
    start, end = match.span(1)
    return readme_text[:start] + "2026-03-14" + readme_text[end:], probe_manifest, capture_payload


def _the_capture_moves(readme_text, probe_manifest, capture_payload):
    """Moves the authority and leaves both copies alone.

    This arm runs the rule backwards. The two derived fields are now wrong about a
    capture that changed under them, which is what a refreshed capture committed without
    re-running the probe looks like, and it is the direction a ring of three mutual
    comparisons cannot see.
    """
    moved = dict(capture_payload)
    moved["createdDate"] = "2026-03-14 13:54:06 MST"
    return readme_text, probe_manifest, moved


DATE_DEFECTS = (
    ("the probe manifest", _probe_moves, "the probe manifest records captured_on 2026-03-14"),
    ("the README prose", _prose_moves, "the README prints a capture date of 2026-03-14"),
    ("the capture", _the_capture_moves, "the capture says 2026-03-14"),
)


def grade(readme_text, probe_manifest, capture_payload):
    """Apply each defect on its own and record whether the rule refused it."""
    rows = []
    for collection, apply, expected in DATE_DEFECTS:
        readme, probe, capture = apply(readme_text, probe_manifest, capture_payload)
        planted = (
            readme != readme_text
            or probe != probe_manifest
            or capture != capture_payload
        )
        found = disagreements(readme, probe, capture)
        rows.append(
            {
                "collection": collection,
                "defect": apply.__name__.strip("_"),
                "planted": planted,
                "refused": bool(found),
                "expected": expected,
                "expected_detail_found": any(expected in d for d in found),
                "findings": len(found),
            }
        )
    return rows
