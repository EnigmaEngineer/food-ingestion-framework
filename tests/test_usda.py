"""The market news client, graded against the committed capture with no network.

The capture is 660 rows of real service output and it is the evidence for the claim that
this feed is a snapshot keyed by report rather than a log of publishes. The checks that
matter read that property out of the capture rather than restating it.
"""

import json

import pytest

from ingest import config, usda


def fake_opener(payload):
    def opener(url, timeout):
        return json.dumps(payload)

    return opener


def test_the_current_date_endpoint_and_the_one_day_window_are_different_urls():
    assert usda.published_reports_url() != usda.published_reports_url(1)
    assert usda.published_reports_url(1).endswith("listPublishedReports/1?format=json")
    assert usda.published_reports_url().endswith("listPublishedReports?format=json")


def test_the_format_is_carried_into_the_url():
    assert "format=txt" in usda.published_reports_url(7, fmt="txt")


def test_fetch_parses_through_an_injected_opener_and_never_touches_the_network():
    payload = {"reports": [], "numberOfReports": 0}
    assert usda.fetch("https://example.invalid", opener=fake_opener(payload)) == payload


def test_fetch_accepts_bytes_as_well_as_text():
    def opener(url, timeout):
        return b'{"reports": []}'

    assert usda.fetch("https://example.invalid", opener=opener) == {"reports": []}


def test_a_payload_with_no_reports_key_raises_rather_than_returning_nothing():
    with pytest.raises(ValueError):
        usda.parse_catalogue({"numberOfReports": 4})


def test_every_catalogue_field_survives_parsing(capture):
    rows = usda.parse_catalogue(capture)
    assert len(rows) == capture["numberOfReports"]
    for field in usda.CATALOGUE_FIELDS:
        assert field in rows[0]


def test_a_missing_field_comes_back_as_none_rather_than_absent():
    rows = usda.parse_catalogue({"reports": [{"id": 1}]})
    assert rows[0]["reportTitle"] is None


def test_the_capture_carries_one_row_per_report_and_period(capture):
    rows = usda.parse_catalogue(capture)
    periods = usda.slug_periods(rows)
    assert max(periods.values()) == 1
    assert len(periods) == len(rows)


def test_the_publish_stamp_is_unique_across_the_capture(capture):
    rows = usda.parse_catalogue(capture)
    stamps = [r["publishedDateMilliseconds"] for r in rows]
    assert len(stamps) == len(set(stamps))


def test_the_watermark_is_strictly_greater_so_a_poll_relands_nothing(capture):
    rows = usda.parse_catalogue(capture)
    high = usda.watermark_of(rows)
    assert usda.new_since(rows, high) == []
    assert len(usda.new_since(rows, high - 1)) == 1
    assert len(usda.new_since(rows, None)) == len(rows)


def test_an_empty_batch_has_no_watermark():
    assert usda.watermark_of([]) is None
    assert usda.new_since([], None) == []


def test_corrections_are_a_flag_on_the_row_and_the_capture_carries_some(capture):
    rows = usda.parse_catalogue(capture)
    flagged = usda.corrections(rows)
    assert 0 < len(flagged) < len(rows)
    assert all(r["correction"] for r in flagged)


def test_every_documented_endpoint_carries_a_description_and_a_security_note():
    for entry in usda.ENDPOINTS:
        assert entry["description"]
        assert entry["security"] in ("Public", "Requires an API key")


def test_the_price_row_endpoint_is_recorded_as_refusing_an_unauthenticated_caller():
    assert usda.PRICE_ROWS_NEED_A_KEY["status"] == 403


def test_nothing_in_the_repository_needs_a_market_key_today(monkeypatch):
    monkeypatch.delenv(config.MARKET_API_KEY_VAR, raising=False)
    assert config.market_api_key() is None
    assert config.have_market_api_key() is False


def test_an_empty_environment_variable_reads_as_absent(monkeypatch):
    monkeypatch.setenv(config.MARKET_API_KEY_VAR, "")
    assert config.market_api_key() is None


def test_the_recorded_refusal_carries_the_same_code_in_both_of_its_fields():
    """One of the two 403s in that record was graded by nothing."""
    record = usda.PRICE_ROWS_NEED_A_KEY
    assert record["status"] == 403
    assert record["error_code"] == 403
    assert record["message"] == "Access is denied"
    assert record["url"].endswith("/v1.2/reports")


def test_the_fetch_timeout_default_is_the_one_the_module_documents():
    import inspect

    default = inspect.signature(usda.fetch).parameters["timeout"].default
    assert default == 30


def test_the_timeout_reaches_the_opener():
    seen = {}

    def opener(url, timeout):
        seen["timeout"] = timeout
        return "{}"

    usda.fetch("https://example.invalid", opener=opener)
    assert seen["timeout"] == 30
    usda.fetch("https://example.invalid", opener=opener, timeout=5)
    assert seen["timeout"] == 5


def test_a_row_with_no_publish_stamp_is_never_new_against_an_empty_feed():
    rows = [{"id": 1, "publishedDateMilliseconds": None}, {"id": 2}]
    assert usda.new_since(rows, 0) == []
    assert usda.watermark_of(rows) is None
    assert len(usda.new_since(rows, None)) == 2


def test_the_capture_is_not_replaced_without_a_flag(tmp_path):
    """The guard the capture went eleven days without.

    scripts/measure.py has refused to overwrite a dated manifest since 2026-11-26. The
    capture had no such guard and it is the stronger case, because a manifest holds
    counts that re-derive from committed inputs and the capture is the committed input.
    Every catalogue figure in the README reads it and the service publishes
    continuously, so a second probe on any day moved those figures with nothing decided.
    """
    from tests.scripts_shim import probe

    absent = tmp_path / "nothing.json"
    assert probe.capture_refusal(absent, False) is None

    present = tmp_path / "usda-published-7.json"
    present.write_text("{}", encoding="utf-8")
    refusal = probe.capture_refusal(present, False)
    assert refusal is not None
    assert "--replace-capture" in refusal
    assert "--windows-only" in refusal


def test_a_replacement_still_refuses_an_untracked_or_dirty_capture(tmp_path, monkeypatch):
    """The flag says the figures may move. It does not say the old answer is disposable.

    An untracked capture is the only copy of a reading nobody can take again. The dated
    figure manifest is guarded for the same reason and the case is stronger here, because
    a capture cannot be recomputed at all. A dirty one means somebody is partway through
    something.
    """
    from tests.scripts_shim import probe

    present = tmp_path / "usda-published-7.json"
    present.write_text("{}", encoding="utf-8")

    monkeypatch.setattr(probe, "_git_status", lambda path: "?? x\n")
    untracked = probe.capture_refusal(present, True)
    assert untracked is not None and "untracked" in untracked

    monkeypatch.setattr(probe, "_git_status", lambda path: " M x\n")
    dirty = probe.capture_refusal(present, True)
    assert dirty is not None and "uncommitted" in dirty

    monkeypatch.setattr(probe, "_git_status", lambda path: "")
    assert probe.capture_refusal(present, True) is None
