"""A run's run.json is read one way, `ledger.read_record`: Windows refuses the open while the run replaces the file, and
a plain read took that moment for "there is no such run" without a word."""
import ast
import time
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest

from ccx import ability, ledger, learn, relay_lock, review, review_task, tokenflow, ui, ways, workspace
from ccx.commands import delegation
from ccx.config import Paths

CCX = Path(ledger.__file__).parent


@pytest.fixture
def p(tmp_path):
    p = Paths(hub=tmp_path / "hub")
    p.runs.mkdir(parents=True)
    return p


def _run(p, rid, **rec):
    d = p.runs / rid
    d.mkdir()
    ledger.write_record(d, {"run_id": rid, "ts": time.time(), "state": "finished", "attempts": [], **rec})


@pytest.fixture
def refused(monkeypatch):
    """Each run.json is refused twice before it opens, as Windows does while it is being replaced."""
    seen, real = {}, Path.read_text

    def read_text(self, *a, **k):
        if self.name == "run.json":
            seen[self] = seen.get(self, 0) + 1
            if seen[self] <= 2:
                raise PermissionError(13, "being replaced", str(self))
        return real(self, *a, **k)
    monkeypatch.setattr(Path, "read_text", read_text)
    return seen


def test_undo_sees_a_running_resume(p, refused):
    _run(p, "first")
    _run(p, "second", state="running", resumed_from="first")
    assert workspace.chain_running(p, "first") == "second"


def test_the_reviewer_gets_the_first_task(p, refused):
    _run(p, "first", user_task="add a retry to the uploader")
    (p.runs / "first" / "brief.md").write_text("add a retry", encoding="utf-8")
    _run(p, "second", resumed_from="first")
    req = SimpleNamespace(resume_run="second", review_round=1, continued=False, brief="fix the findings", user_task=None)
    assert review.task_for_review(p, req) == "add a retry"
    refused.clear()
    assert review_task.assigned_task(p, req, {})[0] == "add a retry to the uploader"


def test_the_one_time_backfill_leaves_no_run_out(p, refused, monkeypatch):
    _run(p, "r1", route={"b": 1.0}, mode="write", learned=True, attempts=[{"agent": "codex", "model": "m", "effort": "low"}])
    state = {"counts": {"codex:m:low": 1}}
    monkeypatch.setattr(learn, "module", lambda *_: SimpleNamespace(
        _Lock=lambda _p: nullcontext(), state_path=lambda: p.hub / "state.json",
        load_state=lambda: state, save_state=lambda st: None))
    assert learn.backfill_kinds(p)["runs"] == 1


def test_a_task_goes_on_from_its_last_run(p, refused):
    _run(p, "r1", task="t", step=1)
    assert [r["run_id"] for r in delegation._run_records(p)] == ["r1"]


def test_a_live_writer_is_known(p, refused, tmp_path, monkeypatch):
    monkeypatch.setattr(relay_lock, "paths", lambda: p)
    monkeypatch.setattr(relay_lock, "pid_alive", lambda pid: True)
    work = tmp_path / "work"
    (work / ".git").mkdir(parents=True)
    _run(p, "r1", state="running", cwd=str(work), ccx_pid=4242)
    got = relay_lock.known_writers(work)
    assert [w["run"] for w in got["known_live_writers"]] == ["r1"] and got["unreadable_records"] == 0


def test_pages_and_tables_keep_the_run(p, refused, monkeypatch):
    asked = {}
    _run(p, "r1", resumed_from="r0", mode="read")
    f = p.runs / "r1" / "run.json"
    assert ui._read_json(f)["run_id"] == "r1"
    refused.clear()
    assert ui.Reader(p).json_file(f)["run_id"] == "r1"
    refused.clear()
    assert [r["run_id"] for r in ways._records(p, 0)] == ["r1"]
    refused.clear()
    assert tokenflow.Flow(p).resumed_from({"run_id": "r1", "resume_chain": True}) == "r0"
    refused.clear()
    monkeypatch.setattr(ability, "infer_task", lambda brief, **k: asked.update(k) or {})
    try:
        ability._observation(p, {"run_id": "r1", "rungs": ["codex:m:low"]}, {}, {})
    except (KeyError, TypeError, AttributeError):
        pass                                        # what it makes of the answer is not looked at here
    assert asked["mode"] == "read"


def test_a_file_that_stays_refused_holds_a_page_up_only_briefly(p, monkeypatch):
    _run(p, "r1")
    slept = []
    monkeypatch.setattr(ledger.time, "sleep", slept.append)
    monkeypatch.setattr(Path, "read_text", lambda *a, **k: (_ for _ in ()).throw(PermissionError(13, "locked")))
    assert ui.Reader(p).json_file(p.runs / "r1" / "run.json") is None
    assert sum(slept) <= 0.25
    with pytest.raises(PermissionError):
        ledger.read_record(p.runs / "r1" / "run.json")


def test_nobody_reads_a_run_record_past_the_ledger():
    """`json.loads(<something>/"run.json" .read_text())`, or of a name that a line of the same function made from
    "run.json", outside `ledger.read_record`."""
    found = []
    for f in sorted(CCX.rglob("*.py")):
        for fn in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if not isinstance(fn, ast.FunctionDef) or fn.name == "read_record":
                continue
            names = {t.id for n in ast.walk(fn) if isinstance(n, (ast.Assign, ast.For)) and _says(n, "run.json")
                     for t in ast.walk(n.targets[0] if isinstance(n, ast.Assign) else n.target) if isinstance(t, ast.Name)}
            for n in ast.walk(fn):
                if (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "loads"
                        and any(isinstance(x, ast.Attribute) and x.attr in ("read_text", "read_bytes")
                                and (_says(x.value, "run.json") or isinstance(x.value, ast.Name) and x.value.id in names)
                                for x in ast.walk(n))):
                    found.append(f"{f.relative_to(CCX)}:{n.lineno} {fn.name}")
    assert not found, "use ledger.read_record: " + ", ".join(found)


def _says(node, text: str) -> bool:
    if isinstance(node, ast.For):
        node = node.iter
    elif isinstance(node, ast.Assign):
        node = node.value
    return any(isinstance(x, ast.Constant) and isinstance(x.value, str) and x.value.endswith(text) for x in ast.walk(node))
