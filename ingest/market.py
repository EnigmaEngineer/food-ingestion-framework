"""Client for the BLS average price series, which is the market price this project uses.

ingest/usda.py explains why the USDA Market News row endpoint is not the source here.
It carries the prices and it refuses an unauthenticated caller, and no scheduled run
in this program handles a credential. That was probed again on 2026-12-05 and still
answers 403.

So the market reference is the BLS average price data under publicAPI/v1, which needs
no key and publishes an actual dollar price per unit per month for each of the six
items this distributor buys. It answers in one POST carrying every series id.

The field that matters more than the price is the basis. BLS publishes eggs per dozen
and the invoice quantity_unit for eggs is each. Comparing those two numbers without
converting gives a price variance of about twelve hundred percent on an item whose
price is correct, and the variance arithmetic has no way to notice, because both sides
are numbers in dollars. Every series below therefore declares what one of its units is
in the invoice's unit, and basis_note says where that came from.

Two further things this source is not.

It is monthly, so there is no daily market price here for anything. A daily food cost
report compares against the most recently published month and the lag is a property of
the source rather than of the pipeline.

It is a retail average across US cities. A distributor's wholesale cost is a different
number and for two of these six it is a very different number. Treating the gap as a
supplier overcharging is wrong. What the comparison can honestly do is move, which is
the subject of ingest/cost.py.
"""

import json
import urllib.request

BASE = "https://api.bls.gov/publicAPI/v1"
TIMESERIES = BASE + "/timeseries/data/"

# Series ids and titles read from the BLS series report on 2026-12-05. per_invoice_unit
# converts one published unit into the unit the contract declares for that item, and a
# factor of 1.0 is a basis that already agrees rather than a basis nobody checked.
SERIES = (
    {
        "item_code": "BF-GRND-81",
        "series_id": "APU0000703112",
        "title": "Ground beef, 100% beef, per lb. (453.6 gm) in U.S. city average",
        "published_unit": "lb",
        "invoice_unit": "lb",
        "per_invoice_unit": 1.0,
        "basis_note": "both sides are a pound",
    },
    {
        "item_code": "CH-BRST-BL",
        "series_id": "APU0000FF1101",
        "title": "Chicken breast, boneless, per lb. (453.6 gm) in U.S. city average",
        "published_unit": "lb",
        "invoice_unit": "lb",
        "per_invoice_unit": 1.0,
        "basis_note": "both sides are a pound",
    },
    {
        "item_code": "PO-RUSS-50",
        "series_id": "APU0000712311",
        "title": "Potatoes, white, per lb. (453.6 gm) in U.S. city average",
        "published_unit": "lb",
        "invoice_unit": "lb",
        "per_invoice_unit": 1.0,
        "basis_note": "both sides are a pound, and the grade is not the same potato",
    },
    {
        "item_code": "TO-ROMA-25",
        "series_id": "APU0000712112",
        "title": "Tomatoes, field grown, per lb. (453.6 gm) in U.S. city average",
        "published_unit": "lb",
        "invoice_unit": "lb",
        "per_invoice_unit": 1.0,
        "basis_note": "both sides are a pound",
    },
    {
        "item_code": "FL-APUR-50",
        "series_id": "APU0000701111",
        "title": "Flour, white, all purpose, per lb. (453.6 gm) in U.S. city average",
        "published_unit": "lb",
        "invoice_unit": "lb",
        "per_invoice_unit": 1.0,
        "basis_note": "both sides are a pound",
    },
    {
        # The one that does not agree, and the reason this field exists at all.
        "item_code": "EG-LRGE-15",
        "series_id": "APU0000708111",
        "title": "Eggs, grade A, large, per doz. in U.S. city average",
        "published_unit": "doz",
        "invoice_unit": "each",
        "per_invoice_unit": 12.0,
        "basis_note": "a published dozen is twelve invoice units",
    },
)

PERIOD_MONTHS = {
    "M01": 1, "M02": 2, "M03": 3, "M04": 4, "M05": 5, "M06": 6,
    "M07": 7, "M08": 8, "M09": 9, "M10": 10, "M11": 11, "M12": 12,
}


class BasisMissing(KeyError):
    """Raised when a price is asked for an item with no declared basis.

    A default of 1.0 here is the whole defect this module is built around, so the
    lookup refuses instead. An item nobody wrote a basis for has no market price.
    """


def series_ids():
    return [s["series_id"] for s in SERIES]


def basis_for(item_code):
    for s in SERIES:
        if s["item_code"] == item_code:
            return s
    raise BasisMissing(item_code)


def request_body(startyear, endyear):
    return json.dumps(
        {"seriesid": series_ids(), "startyear": str(startyear), "endyear": str(endyear)}
    ).encode("utf-8")


def fetch(startyear, endyear, opener=None, timeout=40):
    """POST the series list and parse the answer.

    The opener is injectable for the same reason it is in ingest/usda.py. Every check
    in this repository reads the committed capture and never the network.
    """
    if opener is None:
        opener = _urlopen
    raw = opener(TIMESERIES, request_body(startyear, endyear), timeout)
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8")
    return json.loads(raw)


def _urlopen(url, body, timeout):
    request = urllib.request.Request(
        url,
        data=body,
        headers={
            "Content-Type": "application/json",
            "User-Agent": "food-ingestion-framework/0.1",
        },
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


def parse(payload):
    """Normalise the payload into one row per series per month.

    A REQUEST_SUCCEEDED with an empty series list is the shape the unregistered quota
    returns once it is exhausted, so the status is checked and an empty result raises
    rather than landing nothing and reading as a quiet month.
    """
    status = payload.get("status")
    if status != "REQUEST_SUCCEEDED":
        raise ValueError("bls answered status {!r}".format(status))
    results = payload.get("Results") or {}
    series = results.get("series")
    if not series:
        raise ValueError("bls answered no series")
    by_id = {s["series_id"]: s for s in SERIES}
    rows = []
    for entry in series:
        sid = entry.get("seriesID")
        meta = by_id.get(sid)
        if meta is None:
            # A series the catalogue above does not declare has no basis, so landing it
            # would put a price in the table that nothing can convert.
            continue
        for point in entry.get("data") or []:
            period = point.get("period")
            if period not in PERIOD_MONTHS:
                continue
            rows.append(
                {
                    "item_code": meta["item_code"],
                    "series_id": sid,
                    "year": int(point["year"]),
                    "month": PERIOD_MONTHS[period],
                    "published_price": float(point["value"]),
                    "published_unit": meta["published_unit"],
                    "invoice_unit": meta["invoice_unit"],
                    "per_invoice_unit": meta["per_invoice_unit"],
                    "price_per_invoice_unit": round(
                        float(point["value"]) / meta["per_invoice_unit"], 6
                    ),
                }
            )
    return rows


def missing_items(rows, item_codes):
    """Item codes with no price row, which is what a partial answer looks like."""
    have = {r["item_code"] for r in rows}
    return sorted(set(item_codes) - have)


def latest_price(rows, item_code):
    """The newest month's price per invoice unit for one item.

    Newest by year and month and not by the service's latest flag, because the flag is
    set per series and a capture assembled from two calls can carry two of them.

    The flag used to be landed as a column here and it is not any more. Nothing read
    it, by this function's own design, and a mutation pass inverting the comparison
    that produced it survived because no check could notice. A field that cannot be
    wrong in a way anybody sees is not evidence. The raw flag is in the committed
    capture for anyone who wants it.
    """
    candidates = [r for r in rows if r["item_code"] == item_code]
    if not candidates:
        raise BasisMissing(item_code)
    newest = max(candidates, key=lambda r: (r["year"], r["month"]))
    return newest


def months_covered(rows):
    return sorted({(r["year"], r["month"]) for r in rows})
