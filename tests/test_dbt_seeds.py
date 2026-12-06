"""The dbt seeds against the module that holds the same numbers.

The recipe and the standard costs live in ingest/generate.py and in two CSV files that
dbt loads. That is one set of figures in two places, which the 2026-11-25 decision says
needs a gate rather than somebody remembering. scripts/build_seeds.py writes them and
this is the gate.
"""

import subprocess
import sys
from pathlib import Path

from ingest import generate

ROOT = Path(__file__).resolve().parents[1]
SEEDS = ROOT / "dbt" / "seeds"
sys.path.insert(0, str(ROOT / "scripts"))

import build_seeds  # noqa: E402


def test_the_standard_cost_seed_matches_the_generator():
    assert (SEEDS / "item_standard_costs.csv").read_text(encoding="utf-8") == \
        build_seeds.standard_costs_csv()


def test_the_recipe_seed_matches_the_generator():
    assert (SEEDS / "recipe_lines.csv").read_text(encoding="utf-8") == \
        build_seeds.recipe_lines_csv()


def test_the_check_mode_writes_nothing_and_reports_drift(tmp_path, monkeypatch):
    """A gate that writes the file it is grading cannot fail.

    This is the 2026-11-19 shape, a test that regenerates the artifact it grades. The
    check mode exists so the suite reads the committed CSV rather than rebuilding it.
    """
    target = tmp_path / "item_standard_costs.csv"
    target.write_text("item_code,item_name,quantity_unit,standard_unit_cost\n",
                      encoding="utf-8")
    (tmp_path / "recipe_lines.csv").write_text(
        build_seeds.recipe_lines_csv(), encoding="utf-8"
    )
    monkeypatch.setattr(build_seeds, "SEEDS", tmp_path)
    assert build_seeds.main(["--check"]) == 1
    assert target.read_text(encoding="utf-8").count("\n") == 1


def test_the_writer_and_the_checker_agree(tmp_path, monkeypatch):
    monkeypatch.setattr(build_seeds, "SEEDS", tmp_path)
    assert build_seeds.main([]) == 0
    assert build_seeds.main(["--check"]) == 0


def test_every_seeded_item_is_a_generated_item():
    rows = build_seeds.standard_costs_csv().strip().split("\n")[1:]
    codes = [r.split(",")[0] for r in rows]
    assert codes == [code for code, _, _, _ in generate.ITEMS]


def test_the_seed_carries_four_decimal_places():
    """The generator draws a unit price to four, so a two place seed rounds the standard
    cost and the rounding lands in the price variance."""
    for row in build_seeds.standard_costs_csv().strip().split("\n")[1:]:
        assert len(row.split(",")[-1].split(".")[1]) == 4


def test_the_script_runs_as_a_script():
    """A function nothing but an entry point calls is a function a mutation pass hides."""
    out = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "build_seeds.py"), "--check"],
        cwd=str(ROOT), capture_output=True, text=True, check=False,
    )
    assert out.returncode == 0, out.stdout + out.stderr
    assert "matches the generator" in out.stdout
