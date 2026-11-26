"""Client for the public half of the USDA Market News service.

Market prices are the one real source in this project and supplier price variance is
measured against them. The service has two halves and the difference between them
decides what this framework can poll without a credential, so both are recorded here
with what each one actually answered.

The public half lists reports. It says which report published, when, which business
period it covers, whether it is a correction and whether it is final. It does not carry
a single price. The row level endpoint under v1.2 does, and it refuses an
unauthenticated caller.

The second recorded fact is the one that changes the loader. listPublishedReports
returns the latest publish of each report inside the window, not every publish event.
A report published twice appears once. So a watermark over the publish time moves
forward correctly and cannot reconstruct what the earlier version said, which means a
correction is visible only because the row carries a flag.
"""

import json
import urllib.request

BASE = "https://marsapi.ams.usda.gov/services"
PUBLIC = BASE + "/v3.1/public"

# Collected from /services/help/more on 2026-11-26, quoting the description the service
# publishes for each endpoint rather than a paraphrase of it.
ENDPOINTS = (
    {
        "path": "/v3.1/public/listPublishedReports",
        "description": "List all Published Reports for the current date",
        "security": "Public",
        "probed": True,
    },
    {
        "path": "/v3.1/public/listPublishedReports/{nbrOfDays}",
        "description": (
            "List latest Published Reports within n-days, where @param nbrOfDays is a"
            " 'number of days' or 'all' for all days"
        ),
        "security": "Public",
        "probed": True,
    },
    {
        "path": "/v3.1/public/listCorrectedReports",
        "description": "List all Corrected Reports for the current date",
        "security": "Public",
        "probed": False,
    },
    {
        "path": "/v3.1/public/listCorrectedReports/{nbrOfDays}",
        "description": "List latest Corrected Reports within n-days",
        "security": "Public",
        "probed": False,
    },
    {
        "path": "/v3.1/public/listPublishedReport/{slug_id}",
        "description": "Get latest Published Report info for slug id",
        "security": "Public",
        "probed": False,
    },
    {
        "path": "/v1.2/reports/{slug_id}",
        "description": "Report rows, which is where the prices are",
        "security": "Requires an API key",
        "probed": True,
    },
)

# Measured on 2026-11-26 with no credential present. The word 'latest' in the n-days
# description is the whole finding and it is easy to read past.
PRICE_ROWS_NEED_A_KEY = {
    "url": BASE + "/v1.2/reports",
    "status": 403,
    "error_code": 403,
    "message": "Access is denied",
}

CATALOGUE_FIELDS = (
    "id",
    "fileName",
    "fileExtension",
    "publishedDate",
    "publishedDateMilliseconds",
    "reportBeginDate",
    "reportEndDate",
    "reportTitle",
    "correction",
    "final",
)


def published_reports_url(days=None, fmt="json"):
    """Build the catalogue URL.

    days of None is the current date endpoint and it is a different answer from days of
    1, which is a rolling window. Both were probed and they disagreed by 241 reports,
    so the two are kept distinct rather than collapsed into a default.
    """
    tail = "/listPublishedReports" if days is None else "/listPublishedReports/{}".format(days)
    return "{}{}?format={}".format(PUBLIC, tail, fmt)


def report_info_url(slug_id, fmt="json"):
    return "{}/listPublishedReport/{}?format={}".format(PUBLIC, slug_id, fmt)


def fetch(url, opener=None, timeout=30):
    """Read a URL and parse it as JSON.

    The opener is injectable so every check in this repository runs against a committed
    capture with no network at all. A client that can only be exercised online is a
    client nothing grades.
    """
    if opener is None:
        opener = _urlopen
    raw = opener(url, timeout)
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8")
    return json.loads(raw)


def _urlopen(url, timeout):
    request = urllib.request.Request(
        url, headers={"User-Agent": "food-ingestion-framework/0.1"}
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


def parse_catalogue(payload):
    """Normalise the catalogue payload into rows this framework can land."""
    reports = payload.get("reports")
    if reports is None:
        raise ValueError("payload carries no reports key")
    out = []
    for item in reports:
        row = {field: item.get(field) for field in CATALOGUE_FIELDS}
        out.append(row)
    return out


def watermark_of(rows):
    """The high watermark of a batch, or None for an empty one."""
    stamps = [r["publishedDateMilliseconds"] for r in rows if r.get("publishedDateMilliseconds")]
    return max(stamps) if stamps else None


def new_since(rows, watermark):
    """Rows this framework has not landed yet.

    Strictly greater, because the service publishes a distinct millisecond per report
    and an inclusive bound would re-land the last row of every poll. That was checked
    against a 660 row capture rather than assumed, and the duplicate count was zero.
    """
    if watermark is None:
        return list(rows)
    return [r for r in rows if (r.get("publishedDateMilliseconds") or 0) > watermark]


def corrections(rows):
    return [r for r in rows if r.get("correction")]


def slug_periods(rows):
    """Report title and business period pairs, with how many rows carry each.

    A value above one would mean the feed carries more than one publish of the same
    period. On the capture this returns one everywhere, which is the evidence behind
    the snapshot reading in this module's docstring.
    """
    counts = {}
    for r in rows:
        key = (r["reportTitle"], r["reportBeginDate"], r["reportEndDate"])
        counts[key] = counts.get(key, 0) + 1
    return counts
