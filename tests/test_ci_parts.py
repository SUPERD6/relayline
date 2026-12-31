"""CI runs Windows (#1192) and macOS (#2023) in parts: every test file is in exactly one part, and the workflow runs every part."""
import importlib.util
import json
import re
import shutil
import subprocess
import sys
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


@pytest.mark.parametrize("n", [1, 2, 3, 4, 5])
def test_every_file_is_in_exactly_one_part(n):
    part = _script()
    dealt = Counter(f for i in range(1, n + 1) for f in part.files(f"{i}/{n}"))
    every = {f.relative_to(ROOT).as_posix() for f in (ROOT / "tests").rglob("*.py")
             if f.name.startswith("test_") or f.name.endswith("_test.py")}       # what pytest collects by default
    assert set(dealt) == every and set(dealt.values()) == {1}


def _tests(root: Path, took: dict[str, int], *untimed: str) -> None:
    (root / "tests" / "data").mkdir(parents=True)
    for name in [*took, *untimed]:
        (root / name).write_text("", encoding="utf-8")
    (root / "tests" / "data" / "file_seconds.json").write_text(json.dumps(took), encoding="utf-8")


def test_the_long_files_go_to_different_parts(tmp_path):
    """Dealt by name, a, c and e were one part: 2,700 seconds beside 60."""
    _tests(tmp_path, {"tests/test_a.py": 900, "tests/test_b.py": 20, "tests/test_c.py": 1000, "tests/test_d.py": 20,
                      "tests/test_e.py": 800, "tests/test_f.py": 20, "tests/test_gone.py": 5000})
    (tmp_path / "tests" / "test_gone.py").unlink()
    (tmp_path / "tests" / "test_new.py").write_text("", encoding="utf-8")       # counts as the median, 800
    part = _script()
    assert part.files("1/2", tmp_path) == ["tests/test_c.py", "tests/test_new.py"]
    assert part.files("2/2", tmp_path) == [f"tests/test_{x}.py" for x in "abdef"]


@pytest.mark.parametrize("n", [2, 5])
def test_the_parts_get_the_same_work_by_the_last_measured_times(n):
    part = _script()
    took = part.seconds()
    work = [sum(took.get(f, 0) for f in part.files(f"{i}/{n}")) for i in range(1, n + 1)]
    assert max(work) < 1.05 * min(work), work


def test_learn_takes_the_mean_of_the_logs_and_keeps_what_they_do_not_have(tmp_path):
    _tests(tmp_path, {"tests/test_a.py": 7, "tests/test_kept.py": 9, "tests/test_gone.py": 5}, "tests/test_never.py")
    (tmp_path / "tests" / "test_gone.py").unlink()
    (tmp_path / "1.txt").write_text(
        "2026-12-31T05:47:48.7Z ##[group]Run python scripts/test_part.py 1/5 --file-seconds\n"
        "2026-12-31T05:47:49.7Z test_part: part 1/5, 2 files\n"
        '2026-12-31T06:47:48.7Z file seconds: {"tests/test_a.py": 10.4, "tests/test_gone.py": 3.0}\n'
        '2026-12-31T06:49:48.7Z file seconds: {"tests/test_a.py": 9.6}\n', encoding="utf-8")
    job = 'test (windows)\ttest_part: part 1/5, 1 files\ntest (windows)\tfile seconds: {"tests/test_a.py": %s}\n'
    (tmp_path / "2.txt").write_text(job % 30.0 + job % 40.0, encoding="utf-8")       # two jobs in one file
    part = _script()
    assert part.learn([str(tmp_path / "1.txt"), str(tmp_path / "2.txt")], tmp_path) == part.seconds(tmp_path) == {
        "tests/test_a.py": 30, "tests/test_kept.py": 9}
    (tmp_path / "3.txt").write_text(job % 90.0 + "test_part: part 2/5, 1 files\ncut off\n", encoding="utf-8")
    for logs in ([], [str(tmp_path / "2.txt"), str(tmp_path / "3.txt")]):
        with pytest.raises(ValueError):
            part.learn(logs, tmp_path)
    assert part.seconds(tmp_path)["tests/test_a.py"] == 30


@pytest.mark.parametrize("workers", [[], ["-n", "2"]])
def test_file_seconds_prints_what_learn_reads(tmp_path, workers):
    if workers:
        pytest.importorskip("xdist")
    (tmp_path / "tests").mkdir()
    shutil.copy(ROOT / "tests" / "conftest.py", tmp_path / "tests")
    (tmp_path / "tests" / "test_slow.py").write_text(
        "import time, pytest\n@pytest.fixture\ndef f():\n    time.sleep(1)\ndef test_x(f):\n    time.sleep(1)\n",
        encoding="utf-8")
    run = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--rootdir", str(tmp_path),
                          "--file-seconds", *workers, "tests/test_slow.py"], cwd=tmp_path, capture_output=True,
                         encoding="utf-8", errors="replace", timeout=300)
    assert run.returncode == 0, run.stdout + run.stderr
    (tmp_path / "log.txt").write_text("test_part: part 1/1, 1 files\n" + run.stdout, encoding="utf-8")
    (tmp_path / "tests" / "data").mkdir()
    assert _script().learn([str(tmp_path / "log.txt")], tmp_path)["tests/test_slow.py"] >= 2     # set-up counts too


@pytest.mark.parametrize("bad", ["", "0/2", "3/2", "2", "1/0", "a/b", "1/2/3"])
def test_a_wrong_part_is_refused(bad):
    with pytest.raises(ValueError):
        _script().files(bad)


def test_an_empty_part_does_not_pass(tmp_path):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_one.py").write_text("", encoding="utf-8")
    with pytest.raises(ValueError):
        _script().files("2/2", tmp_path)


SUITE = """\
import os, pytest
WORKER = os.environ.get("PYTEST_XDIST_WORKER", "none")
def test_plain():
    assert WORKER != "none"
@pytest.mark.serial
def test_alone():
    assert WORKER == "none" and {ok}
"""


def _run_parts(monkeypatch, root: Path, tests: dict[str, str], *argv: str) -> int:
    (root / "tests").mkdir()
    (root / "tests" / "conftest.py").write_text(
        "def pytest_configure(config):\n    config.addinivalue_line('markers', 'serial')\n", encoding="utf-8")
    for name, body in tests.items():
        (root / "tests" / name).write_text(body, encoding="utf-8")
    part = _script()
    monkeypatch.setattr(part, "ROOT", root)
    monkeypatch.setattr(part.files, "__defaults__", (root,))
    monkeypatch.delenv("PYTEST_XDIST_WORKER", raising=False)
    return part.main(["1/1", *argv])


def test_with_workers_every_test_is_in_exactly_one_run():
    part = _script()
    side, alone = part.runs(["tests/test_a.py"], "auto", ["-q"])
    assert side == ["-q", "-n", "auto", "--dist", "loadfile", "-m", "not serial", "tests/test_a.py"]
    assert alone == ["-q", "-m", "serial", "tests/test_a.py"]
    assert part.runs(["tests/test_a.py"], None, ["-q"]) == [["-q", "tests/test_a.py"]]


@pytest.mark.parametrize("tests, code", [
    ({"test_a.py": SUITE.format(ok=True)}, 0),
    ({"test_a.py": SUITE.format(ok=False)}, 1),                                            # only the serial run fails
    ({"test_a.py": SUITE.format(ok=True), "test_b.py": "def test_b():\n    assert 0\n"}, 1),    # only the first one
    ({"test_a.py": "def test_a():\n    pass\n"}, 0),                                       # nothing marked serial
    ({"test_a.py": "x = 1\n"}, 5),                                                         # nothing at all
])
def test_a_part_passes_only_when_both_runs_do(monkeypatch, tmp_path, tests, code):
    pytest.importorskip("xdist")
    assert _run_parts(monkeypatch, tmp_path, tests, "--workers", "2", "-q", "-p", "no:cacheprovider") == code


@pytest.mark.parametrize("argv", [["--workers"], ["--workers", "0"], ["--workers", "x"],
                                  ["--workers", "2", "-m", "a"], ["--workers", "2", "-ma"]])
def test_wrong_workers_are_refused(argv):
    assert _script().main(["1/1", *argv]) == 2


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
            # Windows whole ran into the job's time limit (#1192), then so did a half (#2012); a third and then a
            # quarter came near it;
            # macOS whole came near it (#2023); Linux runs it whole
            assert n >= {"windows-latest": 5, "macos-latest": 2}.get(cell[0], 1), cell
            assert n == 1 or cell[0] != "ubuntu-latest", cell
    assert {c[:2] for c in pull} == {("windows-latest", "3.11"), ("ubuntu-latest", "3.13")}
    assert {c[:2] for c in full} == {(o, py) for o in ("ubuntu-latest", "windows-latest", "macos-latest")
                                     for py in ("3.11", "3.12", "3.13")}
    assert "scripts/test_part.py ${{ matrix.part }} --workers auto -q -rs --file-seconds " in WORKFLOW.read_text(
        encoding="utf-8")


def test_main_has_one_full_run_at_a_time_and_a_started_one_is_not_cancelled():
    block = WORKFLOW.read_text(encoding="utf-8").split("\nconcurrency:\n", 1)[1].split("\njobs:", 1)[0]
    settings = [line.partition("#")[0].rstrip() for line in block.splitlines()]
    # a push to main: the same group for every merge; a run by hand on main: a group per commit; the rest: per ref
    assert ("  group: tests-${{ github.ref == 'refs/heads/main' && github.event_name != 'push' && github.sha"
            " || github.ref }}") in settings
    assert "  cancel-in-progress: ${{ github.ref != 'refs/heads/main' }}" in settings


def test_a_merge_waits_for_every_job_and_the_time_limit_of_the_tests_stays():
    """ci-ok is the one required check: a job it does not wait for may be red (test_rust_workspace_1415 runs its script
    with each of those it does wait for failed). The limit is there for a test that hangs; more tests: more parts."""
    jobs = re.split(r"(?m)^  (?=[\w-]+:\s*(?:#.*)?$)", WORKFLOW.read_text(encoding="utf-8").split("\njobs:\n", 1)[1])
    jobs = {job.split(":", 1)[0]: job for job in jobs if job.strip()}
    needs = re.search(r"(?m)^    needs: \[(.*)\]", jobs["ci-ok"])[1].split(", ")
    assert "test" in jobs and set(needs) == set(jobs) - {"ci-ok"}
    assert re.findall(r"(?m)^    timeout-minutes: *(.*?) *(?:#.*)?$", jobs["test"]) == ["120"]
    assert not [name for name, job in jobs.items() if "continue-on-error" in job]       # it would pass red
