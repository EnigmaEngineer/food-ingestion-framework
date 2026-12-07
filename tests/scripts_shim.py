"""Import scripts/measure.py as a module, because scripts/ is not a package.

Two checks need a constant and a helper out of the measurement script rather than out of
its output. Adding an __init__.py to scripts/ would make it one, and the scripts there
are run as files rather than imported by anything that ships, so the shim is cheaper than
changing what the directory is.
"""

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load(name):
    under_test = "{}_under_test".format(name)
    spec = importlib.util.spec_from_file_location(
        under_test, ROOT / "scripts" / "{}.py".format(name)
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[under_test] = module
    spec.loader.exec_module(module)
    return module


measure = _load("measure")
probe = _load("probe_usda")
