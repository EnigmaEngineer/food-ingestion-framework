"""The market price client, and the basis field that is the whole reason it exists.

The client never touches the network in a check. Every test here reads the committed
capture under fixtures, which is what the opener argument is for.
"""

import json
from pathlib import Path

import pytest

from ingest import generate, market

CAPTURE = Path(__file__).resolve().parents[1] / "fixtures" / "bls-average-prices.json"


@pytest.fixture(scope="module")
def payload():
    return json.loads(CAPTURE.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def rows(payload):
    return market.parse(payload)


def test_every_generated_item_has_a_series():
    """An item with no series has no market price and nothing downstream can convert it."""
    codes = {code for code, _, _, _ in generate.ITEMS}
    declared = {s["item_code"] for s in market.SERIES}
    assert codes == declared


def test_every_series_declares_a_basis_and_a_reason():
    for s in market.SERIES:
        assert s["per_invoice_unit"] > 0
        assert s["basis_note"].strip()
        assert s["published_unit"]
        assert s["invoice_unit"]


def test_the_declared_basis_matches_the_series_title():
    """The factor against what BLS says the series is, read off the title.

    This is the check that would catch somebody adding a per dozen series with a
    factor of one. The title is the only place BLS states the unit, so the title is
    what the factor is checked against.
    """
    for s in market.SERIES:
        title = s["title"].lower()
        if s["published_unit"] == "doz":
            assert "per doz" in title
            assert s["per_invoice_unit"] == 12.0
        elif s["published_unit"] == "lb":
            assert "per lb" in title
            assert s["per_invoice_unit"] == 1.0
        else:
            pytest.fail("no title check for unit {}".format(s["published_unit"]))


def test_every_period_code_maps_to_its_own_month():
    """Pinned by value, because only M10 and M13 were reached before.

    A mutation pass moved M11 to 12 and M12 to 13 and nothing failed. The mapping is
    twelve constants and the only check that grades them is one that names them, so
    they are named. A row landing under the wrong month moves a monthly average into
    the wrong period and the price variance reads a month that was never published.
    """
    assert market.PERIOD_MONTHS == {
        "M01": 1, "M02": 2, "M03": 3, "M04": 4, "M05": 5, "M06": 6,
        "M07": 7, "M08": 8, "M09": 9, "M10": 10, "M11": 11, "M12": 12,
    }
    assert sorted(market.PERIOD_MONTHS.values()) == list(range(1, 13))


def test_parse_lands_a_november_and_a_december_under_their_own_month():
    """And the positive half, because a pinned dict does not prove parse reads it."""
    payload = {
        "status": "REQUEST_SUCCEEDED",
        "Results": {"series": [
            {"seriesID": "APU0000703112", "data": [
                {"year": "2025", "period": "M11", "value": "6.1"},
                {"year": "2025", "period": "M12", "value": "6.2"},
            ]},
        ]},
    }
    rows = market.parse(payload)
    assert {(r["month"], r["published_price"]) for r in rows} == {(11, 6.1), (12, 6.2)}


def test_a_basis_lookup_for_an_unknown_item_raises():
    """A default of one here is the defect this module is built around."""
    with pytest.raises(market.BasisMissing):
        market.basis_for("NO-SUCH-ITEM")


def test_parse_converts_into_the_invoice_unit(rows):
    eggs = [r for r in rows if r["item_code"] == "EG-LRGE-15"]
    assert eggs
    for row in eggs:
        assert row["published_unit"] == "doz"
        assert row["price_per_invoice_unit"] == pytest.approx(
            row["published_price"] / 12.0, abs=1e-6
        )
        assert row["price_per_invoice_unit"] < row["published_price"]


def test_parse_leaves_an_agreeing_basis_alone(rows):
    beef = [r for r in rows if r["item_code"] == "BF-GRND-81"]
    assert beef
    for row in beef:
        assert row["price_per_invoice_unit"] == pytest.approx(
            row["published_price"], abs=1e-6
        )


def test_parse_refuses_an_exhausted_quota_shape():
    """An empty series list with a succeeded status is what the quota returns.

    Landing nothing from that payload reads as a month in which nothing published, so
    the parse raises rather than returning an empty list.
    """
    with pytest.raises(ValueError):
        market.parse({"status": "REQUEST_SUCCEEDED", "Results": {"series": []}})
    with pytest.raises(ValueError):
        market.parse({"status": "REQUEST_NOT_PROCESSED", "Results": {"series": [1]}})


def test_parse_drops_a_series_with_no_declared_basis():
    """A series the catalogue does not name has no basis, so it cannot be landed."""
    payload = {
        "status": "REQUEST_SUCCEEDED",
        "Results": {"series": [
            {"seriesID": "APU0000703112",
             "data": [{"year": "2026", "period": "M10", "value": "6.755"}]},
            {"seriesID": "APU9999999999",
             "data": [{"year": "2026", "period": "M10", "value": "1.0"}]},
        ]},
    }
    rows = market.parse(payload)
    assert {r["series_id"] for r in rows} == {"APU0000703112"}


def test_parse_ignores_a_period_that_is_not_a_month():
    """Annual averages arrive as M13 and they are not a month."""
    payload = {
        "status": "REQUEST_SUCCEEDED",
        "Results": {"series": [
            {"seriesID": "APU0000703112", "data": [
                {"year": "2026", "period": "M13", "value": "6.8"},
                {"year": "2026", "period": "M10", "value": "6.755"},
            ]},
        ]},
    }
    rows = market.parse(payload)
    assert [r["month"] for r in rows] == [10]


def test_latest_price_reads_the_calendar(rows):
    """The newest row wins on year and month.

    The capture is refreshed by a script that can be run twice in one day, so two rows
    carrying the service's latest flag is a shape that happens.
    """
    candidates = [r for r in rows if r["item_code"] == "FL-APUR-50"]
    newest = market.latest_price(candidates, "FL-APUR-50")
    assert (newest["year"], newest["month"]) == max(
        (r["year"], r["month"]) for r in candidates
    )


def test_parse_does_not_land_the_service_latest_flag(rows):
    """It was landed and nothing read it, which a mutation pass is what noticed.

    Keeping the column meant an inverted comparison could not fail a check. The flag
    is still in the committed capture and it is not a column.
    """
    assert rows
    for row in rows:
        assert "latest" not in row


def test_latest_price_raises_for_an_item_with_no_rows(rows):
    with pytest.raises(market.BasisMissing):
        market.latest_price(rows, "NO-SUCH-ITEM")


def test_missing_items_names_a_partial_answer(rows):
    codes = [code for code, _, _, _ in generate.ITEMS]
    assert market.missing_items(rows, codes) == []
    thinned = [r for r in rows if r["item_code"] != "TO-ROMA-25"]
    assert market.missing_items(thinned, codes) == ["TO-ROMA-25"]


def test_the_request_body_carries_every_series(rows):
    body = json.loads(market.request_body(2026, 2026))
    assert body["seriesid"] == market.series_ids()
    assert body["startyear"] == "2026"
    assert body["endyear"] == "2026"


def test_fetch_reads_the_injected_opener():
    """Proof the opener is what the checks use, rather than the network."""
    seen = {}

    def opener(url, body, timeout):
        seen["url"] = url
        seen["body"] = body
        return json.dumps({"status": "ok"})

    assert market.fetch(2026, 2026, opener=opener) == {"status": "ok"}
    assert seen["url"] == market.TIMESERIES
    assert b"APU0000703112" in seen["body"]


def test_months_covered_is_sorted_and_distinct(rows):
    months = market.months_covered(rows)
    assert months == sorted(set(months))
    assert len(months) >= 1
