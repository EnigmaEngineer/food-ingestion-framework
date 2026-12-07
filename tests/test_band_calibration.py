"""Checks that the band figures the documents publish come out of a measurement.

The band on unit_price is 0.7 to 1.4 and the contract comment says it was measured. For
one day that measurement existed only as five numbers in prose. A number a document
publishes about itself gets derived and never typed, and these are the checks that make
that true of these five.

Reproducing the five took four attempts, because two choices were never committed. The
seed base is the generator's own default of 23 rather than zero, and the percentile index
is the share times the count rather than times the count less one. Both are pinned in
scripts/measure.py now and both are asserted below, so a run that changes either one
fails here rather than quietly republishing a different number under the same sentence.
"""

import re

import pytest


@pytest.fixture(scope="module")
def band(manifest):
    return manifest["band_calibration"]


def test_the_five_figures_the_documents_publish_are_in_the_manifest(band):
    """The exact numbers that went into the README and the contract on 2026-12-06."""
    price = band["per_column"]["unit_price"]
    assert price["comparisons"] == 360
    assert price["min"] == 0.8606
    assert price["p05"] == 0.9101
    assert price["median"] == 1.0004
    assert price["p95"] == 1.1049
    assert price["max"] == 1.1855


def test_the_quantity_spread_is_the_one_that_rejected_a_band_there(band):
    quantity = band["per_column"]["quantity"]
    assert quantity["comparisons"] == 360
    assert quantity["min"] == 0.1957
    assert quantity["max"] == 5.0299


def test_the_seed_base_is_the_generator_default_and_not_zero(band):
    """The first uncommitted choice, and the one that moved the minimum.

    Sixty seeds from zero gives the published maximum and a minimum of 0.8652. Sixty
    from 23 gives 0.8606. Nothing in the repository said which, so the figure in the
    README was unreproducible by a reader who started where anybody would start.
    """
    from ingest import generate
    from tests.scripts_shim import measure

    assert band["seed_base"] == 23
    assert band["seeds"] == 60
    assert measure.BAND_SEED_BASE == 23
    # The same default the generator itself carries, which is why the calibration
    # started there.
    signature = generate.supplier_invoices.__defaults__
    assert 23 in signature


def test_the_percentile_index_is_the_share_times_the_count(band):
    """The second uncommitted choice, and the one that moved p05 by 0.0015.

    Both conventions are defensible and that is the problem. A figure published without
    its convention cannot be checked, and 0.9086 and 0.9101 are both correct answers to
    slightly different questions.
    """
    from tests.scripts_shim import measure

    values = [float(i) for i in range(360)]
    assert measure._percentile(values, 0.05) == 18.0
    assert values[int(0.05 * (len(values) - 1))] == 17.0


def test_a_band_on_the_quantity_would_fire_on_a_clean_load(band):
    """The number that makes the rejection a measurement rather than an argument.

    The band excludes nothing on the quantity and it refuses clean deliveries, so a
    check sitting there would hold loads nobody should hold and still miss the switch.
    """
    outside = band["clean_ratios_outside_the_band"]
    assert outside["unit_price"] == 0
    assert outside["quantity"] > 0
    assert band["band_is_available_for"] == ["unit_price"]
    assert band["band_is_unavailable_for"] == ["quantity"]


def test_the_band_excludes_both_factors_a_weight_confusion_produces(band):
    low, high = band["band"]
    for factor in band["unit_confusion_factors"].values():
        assert factor < low or factor > high


def test_the_contract_comment_quotes_the_figures_the_manifest_holds(root, band):
    """The gate on the other document that publishes these figures.

    The README is graded by its fences. The contract comments are prose in a YAML file
    and nothing read them, which is how five numbers ended up in two places with one
    source and no check.
    """
    text = (root / "contracts" / "supplier_invoices.yaml").read_text(encoding="utf-8")
    quoted = set(re.findall(r"\b\d\.\d{4}\b", text))
    price = band["per_column"]["unit_price"]
    quantity = band["per_column"]["quantity"]
    for figure in (price["min"], price["max"], quantity["min"], quantity["max"]):
        assert str(figure) in quoted, "{} is in the manifest and not in the contract".format(
            figure
        )
    assert str(band["per_column"]["unit_price"]["comparisons"]) in text
