"""Run a named subset of the checks. One entry point for a mutation pass.

tests/run_all.py runs everything, which is right for a gate and wrong for an oracle. A
mutation pass runs the suite once per mutant, so the pass only fits in a call if the
oracle is the checks that actually cover the module under mutation.

    python3 tests/run_module.py test_stage_load test_control test_drift
    MUTATE_TEST_MODULES="test_stage_load test_control" python3 tests/run_module.py

The environment form exists because the mutation harness invokes a runner with no
arguments. It passes its own environment through, so the names travel that way.

The whole suite reached about 38 seconds on this machine, which left room for roughly one
mutant per call against a two minute limit. Pointing the harness at the four files that
cover a module brings the oracle under four seconds and the pass back to a dozen mutants
a call.

The risk is the one this trades for speed. A mutant killed by a check in a file nobody
named is reported as a survivor, so a pass run this way overstates the survivors rather
than understating them. That is the safe direction and it is still a different number
from a whole suite pass, so a figure taken this way says which files it ran.
"""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


def main(argv=None):
    import pytest

    names = list(argv if argv is not None else sys.argv[1:])
    if not names:
        names = os.environ.get("MUTATE_TEST_MODULES", "").split()
    if not names:
        print("name at least one test module, without the .py", file=sys.stderr)
        return 2
    paths = []
    for name in names:
        stem = name[:-3] if name.endswith(".py") else name
        path = os.path.join(ROOT, "tests", stem + ".py")
        if not os.path.exists(path):
            print("no such test module: {}".format(path), file=sys.stderr)
            return 2
        paths.append(path)
    return pytest.main(["-q", "-p", "no:cacheprovider"] + paths)


if __name__ == "__main__":
    raise SystemExit(main())
