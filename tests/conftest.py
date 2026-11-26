import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ingest import contract  # noqa: E402


@pytest.fixture(scope="session")
def root():
    return ROOT


@pytest.fixture(scope="session")
def contracts():
    out = {}
    for path in sorted((ROOT / "contracts").glob("*.yaml")):
        doc = contract.load(path)
        out[doc["source_id"]] = doc
    return out


@pytest.fixture(scope="session")
def manifest():
    return json.loads((ROOT / "measurements" / "latest.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="session")
def capture():
    return json.loads((ROOT / "fixtures" / "usda-published-7.json").read_text(encoding="utf-8"))


def pytest_collection_modifyitems(session, config, items):
    # The README publishes a check count and the only honest source for it is the
    # collection this run actually made. Stored on the config so a fixture can read it.
    config._collected_count = len(items)


@pytest.fixture(scope="session")
def collected_count(request):
    return getattr(request.config, "_collected_count", None)


def pytest_runtest_logreport(report):
    # The README claims none skipped and that is a second number, so it gets counted
    # rather than assumed. A gate reading only the collected count cannot describe a run
    # that reports three figures.
    if report.when == "setup" and report.skipped:
        report.config._skipped_count = getattr(report.config, "_skipped_count", 0) + 1


@pytest.fixture(scope="session")
def skipped_count(request):
    return getattr(request.config, "_skipped_count", 0)
