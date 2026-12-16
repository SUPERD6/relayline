"""CI runs Windows in parts (#1192): every test file is in exactly one part, and the workflow runs every part."""
import importlib.util
import json
import re
from collections import Counter
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "test.yml"


def _script():
    spec = importlib.util.spec_from_file_location("ccx_ci_test_part", ROOT / "scripts" / "test_part.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _matrices() -> list[dict]:
    """The two test matrices the `plan` job prints: the pull request's, then the full one."""
    found = re.findall(r"echo 'test=(\{.*\})'", WORKFLOW.read_text(encoding="utf-8"))
    assert len(found) == 2
    return [json.loads(m) for m in found]


def _cells(matrix: dict) -> list[tuple]:
    """(os, python, part) of every job: the product, plus `include` entries (here each is a job of its own)."""
    product = [(o, py, part) for o in matrix.get("os", []) for py in matrix.get("python", [])
               for part in matrix.get("part", [])]
    return product + [(c["os"], c["python"], c["part"]) for c in matrix.get("include", [])]


@pytest.mark.parametrize("n", [1, 2, 3])
def test_every_file_is_in_exactly_one_part(n):
    part = _script()
    dealt = Counter(f for i in range(1, n + 1) for f in part.files(f"{i}/{n}"))
    every = {f.relative_to(ROOT).as_posix() for f in (ROOT / "tests").rglob("*.py")
             if f.name.startswith("test_") or f.name.endswith("_test.py")}       # what pytest collects by default
    assert set(dealt) == every and set(dealt.values()) == {1}


@pytest.mark.parametrize("bad", ["", "0/2", "3/2", "2", "1/0", "a/b", "1/2/3"])
def test_a_wrong_part_is_refused(bad):
    with pytest.raises(ValueError):
        _script().files(bad)


def test_an_empty_part_does_not_pass(tmp_path):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_one.py").write_text("", encoding="utf-8")
    with pytest.raises(ValueError):
        _script().files("2/2", tmp_path)


def test_the_workflow_runs_every_part_of_every_cell():
    pull, full = (_cells(m) for m in _matrices())
    for cells in (pull, full):
        assert len(cells) == len(set(cells))
        parts: dict[tuple, set] = {}
        for system, python, part in cells:
            parts.setdefault((system, python), set()).add(part)
        for cell, got in parts.items():
            n = int(next(iter(got)).split("/")[1])
            assert got == {f"{i}/{n}" for i in range(1, n + 1)}, cell
            # Windows whole is what ran into the job's time limit (#1192); the others run it whole
            assert n >= 2 if cell[0] == "windows-latest" else n == 1, cell
    assert {c[:2] for c in pull} == {("windows-latest", "3.11"), ("ubuntu-latest", "3.13")}
    assert {c[:2] for c in full} == {(o, py) for o in ("ubuntu-latest", "windows-latest", "macos-latest")
                                     for py in ("3.11", "3.12", "3.13")}
    assert "scripts/test_part.py ${{ matrix.part }}" in WORKFLOW.read_text(encoding="utf-8")
