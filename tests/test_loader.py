"""The load, graded by what it does rather than by what a manifest says it did.

Every check builds a source, damages the copy in transit and asks what the two sides
report. The numbers come from the modules on each run, so an edit to the arithmetic
moves them here.
"""

import pytest

from ingest import checks, control, generate, loader, source_db, transport

KG_PER_LB = 2.2046226218487757


@pytest.fixture
def invoices():
    return generate.supplier_invoices()


@pytest.fixture
def doc(contracts):
    return contracts["supplier_invoices"]


def seeded(doc, rows, table=None):
    src = source_db.open_source(":memory:")
    source_db.seed_table(src, table or doc["target"]["table"], rows)
    ctl = control.open_control(":memory:")
    control.register_source(ctl, doc, "contracts/x.yaml")
    return src, ctl


def test_a_clean_load_reconciles_and_advances_the_watermark(doc, invoices):
    src, ctl = seeded(doc, invoices)
    out = loader.load_once(src, ctl, doc, "quantity")
    assert out["verdict"] == "pass"
    assert out["reconciled"] is True
    assert out["variance_on_arrival"] == 0.0
    assert out["rows_arrived"] == out["rows_landed"] == len(invoices)
    assert out["watermark_after"] == max(r["invoiced_at"] for r in invoices)


def test_the_source_total_is_not_the_loader_total(doc, invoices):
    """The two sides are two computations and the check says so by breaking one."""
    src, ctl = seeded(doc, invoices)
    out = loader.load_once(src, ctl, doc, "quantity", damage=lambda r: transport.lose_row(r, 0))
    assert out["source_total"] != out["arrived_total"]
    assert out["source_total"] == pytest.approx(sum(r["quantity"] for r in invoices))


def test_losing_a_row_moves_the_count_and_the_sum(doc, invoices):
    src, ctl = seeded(doc, invoices)
    out = loader.load_once(src, ctl, doc, "quantity", damage=lambda r: transport.lose_row(r, 7))
    assert out["row_count_variance"] == -1
    assert out["variance_on_arrival"] == pytest.approx(-invoices[7]["quantity"], abs=1e-6)
    assert out["verdict"] == "break"


def test_a_broken_load_leaves_the_watermark_alone(doc, invoices):
    src, ctl = seeded(doc, invoices)
    out = loader.load_once(src, ctl, doc, "quantity", damage=lambda r: transport.lose_row(r, 7))
    assert out["watermark_recorded"] is not None
    assert out["watermark_after"] is None


def test_a_repeated_row_is_quarantined_by_the_key_and_not_by_the_total(doc, invoices):
    src, ctl = seeded(doc, invoices)
    out = loader.load_once(
        src, ctl, doc, "quantity", damage=lambda r: transport.duplicate_row(r, 7)
    )
    assert out["findings_by_kind"] == {"duplicate_key": 1}
    assert out["variance_on_arrival"] == pytest.approx(invoices[7]["quantity"], abs=1e-6)
    assert out["variance_after_quarantine"] == 0.0


def test_a_substitution_leaves_the_row_count_exactly_right(doc, invoices):
    pair = transport.closest_pair(invoices, "quantity")
    src, ctl = seeded(doc, invoices)
    out = loader.load_once(
        src,
        ctl,
        doc,
        "quantity",
        damage=lambda r: transport.substitute_row(r, pair["lost_index"], pair["duplicated_index"]),
    )
    assert out["row_count_variance"] == 0
    assert out["rows_arrived"] == out["rows_in_source_window"]
    assert out["variance_on_arrival"] == pytest.approx(pair["gap"], abs=1e-6)


def test_the_substitution_variance_is_a_rounding_error_beside_the_total(doc, invoices):
    """The number that decides whether a tolerance can be worth anything."""
    pair = transport.closest_pair(invoices, "quantity")
    total = checks.control_total(doc, invoices, "quantity")["total"]
    assert pair["gap"] / total < 1e-4


def test_a_unit_switch_moves_the_total_and_nothing_else(doc, invoices):
    src, ctl = seeded(doc, invoices)
    out = loader.load_once(
        src,
        ctl,
        doc,
        "quantity",
        damage=lambda r: checks.relabel_unit(r, "quantity", 1.0 / KG_PER_LB),
    )
    assert out["row_count_variance"] == 0
    assert out["rows_quarantined"] == 0
    assert out["variance_on_arrival"] < -1000
    assert out["verdict"] == "break"


def test_the_gate_is_what_turns_a_variance_into_a_break(doc, invoices):
    src, ctl = seeded(doc, invoices)
    out = loader.load_once(
        src,
        ctl,
        doc,
        "quantity",
        damage=lambda r: checks.relabel_unit(r, "quantity", 1.0 / KG_PER_LB),
        gate_on_reconciliation=False,
    )
    assert out["reconciled"] is False
    assert out["verdict"] == "pass"
    assert out["watermark_after"] is not None


def test_an_unbounded_reconciliation_fails_a_load_for_being_on_time(doc, invoices):
    """A source still taking rows answers a different question a second later.

    The late row is inserted by the damage callable, which runs after the extract and
    before the reconciliation query. That is where a real race sits. With no ceiling the
    source counts a row the batch never saw and the load breaks for being punctual.
    """
    late = dict(invoices[0])
    late["invoice_no"] = "INV-LATE-9999"
    late["invoiced_at"] = "2026-12-24T06:30:00"

    def arrives_during_the_load(src):
        def damage(rows):
            source_db.seed_table(src, "supplier_invoices", [late])
            return transport.deliver(rows)

        return damage

    src, ctl = seeded(doc, invoices)
    unbounded = loader.load_once(
        src, ctl, doc, "quantity", damage=arrives_during_the_load(src), bound_high=False
    )
    assert unbounded["verdict"] == "break"
    assert unbounded["row_count_variance"] == -1
    assert unbounded["variance_on_arrival"] == pytest.approx(-late["quantity"], abs=1e-6)

    src2, ctl2 = seeded(doc, invoices)
    bounded = loader.load_once(
        src2, ctl2, doc, "quantity", damage=arrives_during_the_load(src2), bound_high=True
    )
    assert bounded["verdict"] == "pass"
    assert bounded["row_count_variance"] == 0
    assert bounded["variance_on_arrival"] == 0.0


def test_the_late_row_is_picked_up_by_the_next_load(doc, invoices):
    """The ceiling defers a row rather than dropping it, which is the whole argument."""
    late = dict(invoices[0])
    late["invoice_no"] = "INV-LATE-9999"
    late["invoiced_at"] = "2026-12-24T06:30:00"

    src, ctl = seeded(doc, invoices)

    def damage(rows):
        source_db.seed_table(src, "supplier_invoices", [late])
        return transport.deliver(rows)

    first = loader.load_once(src, ctl, doc, "quantity", damage=damage)
    second = loader.load_once(src, ctl, doc, "quantity")
    assert first["rows_landed"] == len(invoices)
    assert second["rows_landed"] == 1
    assert second["verdict"] == "pass"


def test_a_second_clean_load_reads_an_empty_window(doc, invoices):
    src, ctl = seeded(doc, invoices)
    loader.load_once(src, ctl, doc, "quantity")
    second = loader.load_once(src, ctl, doc, "quantity")
    assert second["rows_arrived"] == 0
    assert second["verdict"] == "pass"
    assert second["watermark_recorded"] is None


def test_the_watermark_source_decides_nothing_when_the_stamp_repeats(doc, invoices):
    """Six invoice lines share the newest stamp, so another row carries it forward."""
    drop_newest = lambda r: transport.lose_row(r, len(r) - 1)  # noqa: E731
    lost = {}
    for watermark_from in ("extract", "delivered"):
        src, ctl = seeded(doc, invoices)
        played = loader.replay(
            src,
            ctl,
            doc,
            "quantity",
            [drop_newest, None],
            watermark_from=watermark_from,
            gate_on_reconciliation=False,
        )
        lost[watermark_from] = played["rows_lost_for_good"]
    assert lost == {"extract": 1, "delivered": 1}


def test_the_watermark_source_decides_everything_when_the_stamp_is_unique(contracts):
    doc = contracts["pos_sales"]
    rows = generate.pos_sales()
    stamps = [r["sold_at"] for r in rows]
    assert stamps.count(max(stamps)) == 1, "this arm needs a unique newest stamp"
    drop_newest = lambda r: transport.lose_row(r, len(r) - 1)  # noqa: E731
    lost = {}
    for watermark_from in ("extract", "delivered"):
        src, ctl = seeded(doc, rows, table="pos_sales")
        played = loader.replay(
            src,
            ctl,
            doc,
            "quantity_sold",
            [drop_newest, None],
            watermark_from=watermark_from,
            gate_on_reconciliation=False,
        )
        lost[watermark_from] = played["rows_lost_for_good"]
    assert lost == {"extract": 1, "delivered": 0}


def test_the_gate_recovers_the_row_on_both_sources(contracts):
    drop_newest = lambda r: transport.lose_row(r, len(r) - 1)  # noqa: E731
    for source_id, column, rows in (
        ("supplier_invoices", "quantity", generate.supplier_invoices()),
        ("pos_sales", "quantity_sold", generate.pos_sales()),
    ):
        doc = contracts[source_id]
        src, ctl = seeded(doc, rows, table=source_id)
        played = loader.replay(
            src,
            ctl,
            doc,
            column,
            [drop_newest, None],
            watermark_from="extract",
            gate_on_reconciliation=True,
        )
        assert played["rows_lost_for_good"] == 0
        assert [r["verdict"] for r in played["per_run"]] == ["break", "pass"]


def test_a_replay_counts_distinct_rows_and_not_deliveries(doc, invoices):
    src, ctl = seeded(doc, invoices)
    played = loader.replay(
        src,
        ctl,
        doc,
        "quantity",
        [None, lambda r: transport.duplicate_row(r, 0) if r else r],
    )
    assert played["distinct_rows_ever_landed"] == len(invoices)
    assert played["rows_lost_for_good"] == 0


def test_the_closed_window_gap_sees_a_loss_the_pipeline_already_accepted(doc, invoices):
    src, ctl = seeded(doc, invoices)
    loader.load_once(
        src,
        ctl,
        doc,
        "quantity",
        damage=lambda r: transport.lose_row(r, 7),
        gate_on_reconciliation=False,
    )
    gap = loader.closed_window_gap(src, ctl, doc, "quantity")
    assert gap["gap_rows"] == -1
    assert gap["gap_total"] == pytest.approx(-invoices[7]["quantity"], abs=1e-6)


def test_the_closed_window_gap_is_zero_after_a_clean_load(doc, invoices):
    src, ctl = seeded(doc, invoices)
    loader.load_once(src, ctl, doc, "quantity")
    gap = loader.closed_window_gap(src, ctl, doc, "quantity")
    assert gap["gap_rows"] == 0
    assert gap["gap_total"] == 0.0


def test_the_closed_window_gap_ignores_a_load_that_broke(doc, invoices):
    src, ctl = seeded(doc, invoices)
    loader.load_once(src, ctl, doc, "quantity", damage=lambda r: transport.lose_row(r, 7))
    gap = loader.closed_window_gap(src, ctl, doc, "quantity")
    assert gap["watermark_closed_at"] is None
    assert gap["audited_rows_loaded"] == 0


def test_the_tolerance_is_not_doing_the_work_on_this_corpus(doc, invoices):
    """Recorded rather than relied on. The two sides agreed to the float here."""
    src, _ = seeded(doc, invoices)
    sql = source_db.control_total(src, "supplier_invoices", "quantity")
    mine = checks.control_total(doc, invoices, "quantity")
    assert sql["total"] == mine["total"]
    assert loader.TOLERANCE > 0


def test_the_tolerance_is_inclusive_at_its_own_boundary(doc, invoices):
    """A variance of exactly the tolerance reconciles. The boundary needed building.

    Nothing the generator produces lands on it, so this arm is a two row source and a
    transport that moves one quantity by exactly the tolerance. Without it the
    comparison could be strict or not and no check would know.
    """
    two = [dict(invoices[0]), dict(invoices[1])]
    two[0]["quantity"] = 100.0
    two[1]["quantity"] = 200.0
    src, ctl = seeded(doc, two)

    def nudge(batch):
        out = [dict(b) for b in batch]
        out[0]["quantity"] = out[0]["quantity"] + loader.TOLERANCE
        return out

    got = loader.load_once(src, ctl, doc, "quantity", damage=nudge)
    assert got["variance_on_arrival"] == loader.TOLERANCE
    assert got["reconciled"] is True
    assert got["verdict"] == "pass"


def test_a_variance_just_past_the_tolerance_does_not_reconcile(doc, invoices):
    two = [dict(invoices[0]), dict(invoices[1])]
    two[0]["quantity"] = 100.0
    two[1]["quantity"] = 200.0
    src, ctl = seeded(doc, two)

    def nudge(batch):
        out = [dict(b) for b in batch]
        out[0]["quantity"] = out[0]["quantity"] + 0.01
        return out

    got = loader.load_once(src, ctl, doc, "quantity", damage=nudge)
    assert got["reconciled"] is False
    assert got["verdict"] == "break"


def test_both_variances_are_reported_to_six_decimal_places(doc, invoices):
    """The precision contract on the two published variances.

    A source sending more decimal places than the generator does is the only input that
    reaches this, and a source can. The quantities below carry nine.
    """
    rows = [dict(invoices[0]), dict(invoices[1])]
    rows[0]["quantity"] = 10.123456789
    rows[1]["quantity"] = 20.987654321
    src, ctl = seeded(doc, rows)
    got = loader.load_once(
        src, ctl, doc, "quantity", damage=lambda r: transport.lose_row(r, 0)
    )
    raw = -rows[0]["quantity"]
    assert got["variance_on_arrival"] == round(raw, 6)
    assert got["variance_on_arrival"] != round(raw, 7)
    assert got["variance_after_quarantine"] == round(raw, 6)
    assert got["variance_after_quarantine"] != round(raw, 7)


def test_the_closed_window_gap_is_reported_to_six_decimal_places(doc, invoices):
    rows = [dict(invoices[0]), dict(invoices[1])]
    rows[0]["quantity"] = 10.123456789
    rows[1]["quantity"] = 20.987654321
    src, ctl = seeded(doc, rows)
    loader.load_once(
        src,
        ctl,
        doc,
        "quantity",
        damage=lambda r: transport.lose_row(r, 0),
        gate_on_reconciliation=False,
    )
    gap = loader.closed_window_gap(src, ctl, doc, "quantity")
    landed = rows[1]["quantity"]
    both = rows[0]["quantity"] + rows[1]["quantity"]
    assert gap["audited_target_total"] == round(round(landed, 6), 6)
    assert gap["gap_total"] == round(round(landed, 6) - both, 6)
    assert gap["gap_total"] != round(round(landed, 6) - both, 7)


def test_the_audited_total_is_rounded_where_the_stored_value_is_not(doc, invoices):
    """The guard that rounds the accumulation, graded on a value that can reach it.

    The check above this one asserts the audited total on a stored value the loader had
    already rounded to six places, so rounding the sum to six and rounding it to seven
    give the same answer and a mutation pass found that out. The audit table stores
    whatever a caller writes. A control table in a warehouse, or a later loader that
    does not round on the way in, both put a value here with more decimals than six.

    The accumulation itself reaches the guard too and only at a scale this repository is
    nowhere near. Summing invoice sized values already rounded to six places, the float
    sum starts carrying a seventh decimal between one thousand and five thousand rows.
    This corpus audits two loads, so the arithmetic is graded here rather than by volume.
    """
    src, ctl = seeded(doc, invoices)
    stored = 1234.56789012
    control.record_load(
        ctl,
        doc["source_id"],
        {"rows_total": 2, "rows_flagged": 0, "verdict": "pass"},
        {"column": "quantity", "source": stored, "target": stored},
        high_watermark=max(r["invoiced_at"] for r in invoices),
    )
    gap = loader.closed_window_gap(src, ctl, doc, "quantity")
    assert gap["audited_target_total"] == round(stored, 6)
    assert gap["audited_target_total"] != round(stored, 7)
