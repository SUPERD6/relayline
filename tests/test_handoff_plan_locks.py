"""Two writers of handoff.seen.json, or of the task-split learned state, at the same moment: neither update is lost."""
import importlib.util
import json
import threading
from pathlib import Path

import pytest

from ccx import project

SPLIT = Path(__file__).resolve().parent.parent / "skills" / "task-split" / "scripts" / "split_plan.py"


def _meet(barrier: threading.Barrier) -> None:
    try:
        barrier.wait(1)             # both have read: without a lock both get here and one write is lost
    except threading.BrokenBarrierError:
        pass                        # with the lock the second reader is still waiting for it


def _both(*calls) -> None:
    failed = []

    def run(call):
        try:
            call()
        except BaseException as e:  # noqa: BLE001 — shown by the assert below
            failed.append(e)

    threads = [threading.Thread(target=run, args=(c,)) for c in calls]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert not failed and not any(t.is_alive() for t in threads), failed


@pytest.mark.parametrize("second", ["_mark_seen", "_mark_said"])
def test_two_sessions_marking_handoffs_shown_keep_both(tmp_path, monkeypatch, second):
    hdir = tmp_path / ".ccx" / "handoffs"
    hdir.mkdir(parents=True)
    todo = {}
    for me in ("claude", "codex"):
        f = hdir / f"2026-01-01T000000-x-to-{me}.md"
        f.write_text("x", encoding="utf-8")
        todo[me] = [(f, None, "")]
    real, barrier = project._seen, threading.Barrier(2)

    def slow(root, strict=False):
        seen = real(root, strict)
        _meet(barrier)
        return seen

    monkeypatch.setattr(project, "_seen", slow)
    _both(lambda: project._mark_seen(tmp_path, "claude", todo["claude"]),
          lambda: getattr(project, second)(tmp_path, "codex", todo["codex"]))
    seen, name = real(tmp_path), todo["codex"][0][0].name
    assert seen["claude"] == [todo["claude"][0][0].name]
    assert (seen["codex"] if second == "_mark_seen" else seen["said"]["codex"]) == [name]


def test_two_split_records_keep_both(tmp_path, monkeypatch):
    monkeypatch.setenv("TASK_SPLIT_HOME", str(tmp_path))
    barrier, mods = threading.Barrier(2), []
    for i in range(2):              # one module each, as two processes would have their own STATE
        spec = importlib.util.spec_from_file_location(f"split_lock_{i}", SPLIT)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        def slow(real=mod.load_state):
            state = real()
            _meet(barrier)
            return state

        mod.load_state = slow
        mods.append(mod)
    rungs = list(mods[0].CFG["h50_minutes"])[:2]
    _both(*(lambda m=m, r=r: m.main(["record", "--rung", r, "--minutes", "30", "--ok", "1"])
            for m, r in zip(mods, rungs)))
    state = json.loads((tmp_path / "state.json").read_text(encoding="utf-8"))
    assert state["n"] == {r: 1 for r in rungs}
