"""`ccx project prune` puts old files into packs and gives them back (ccx/tidy.py, docs/tidy.md): one pack for what goes
from the project, one in the folder of each run for its raw output, and nothing else reads differently afterwards."""
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from ccx import guardrails, ledger, oslock, packs, project, tidy, viewdata, workspace
from ccx import workbench_stream as ws
from ccx.config import Paths
from ccx.viewreader import Reader
from test_ccx import Env
from test_guardrails_1500 import _write_handoff
from test_undo_chain_gap_890 import FIRST, env, put, run, text  # noqa: F401 (env is a fixture)

DAY = 86400.0


@pytest.fixture
def proj(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    project.init(root)
    return root, Paths(tmp_path / "hub")


def report(root: Path, rel: str, data: str = "old\n", days: float = 60) -> Path:
    f = root / ".ccx" / "reports" / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(data, encoding="utf-8", newline="")
    os.utime(f, (time.time() - days * DAY,) * 2)
    return f


def prune(root: Path, p: Paths, **kw) -> dict:
    return guardrails.prune_project(root, p, apply=True, prune_worktrees=False, **kw)


def printed(p: Paths, root: Path, rid: str, *, days: float = 40, kb: int = 100, **rec) -> Path:
    d = p.runs / rid
    d.mkdir(parents=True, exist_ok=True)
    line = json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "the words of " + rid}}) + "\n"
    (d / "events.0.log").write_text(line * (kb * 1024 // len(line) + 1), encoding="utf-8", newline="")
    (d / "stderr.0.log").write_text("warned\n", encoding="utf-8", newline="")
    for f in d.glob("*.log"):
        os.utime(f, (time.time() - days * DAY,) * 2)
    ledger.write_record(d, {"run_id": rid, "to": "codex", "ts": time.time() - days * DAY, "state": "finished",
                            "cwd": str(root), "attempts": [], "result": {"status": "done", "summary": "all done"}, **rec})
    return d


def test_put_away_and_brought_back_then_left_alone(proj):
    root, p = proj
    a, b = report(root, "a.log", "a\n"), report(root, "deep/b.log", "b\n")
    before = a.stat().st_mtime_ns
    out = prune(root, p)
    assert not a.exists() and not b.exists() and out["pack"]["files"] == 2
    listed = guardrails.prune_project(root, p, prune_worktrees=False)["packs"]
    assert [(x["name"], x["files"], x["about"]["reports"]) for x in listed] == [(out["pack"]["name"], 2, 2)]

    got = tidy.bring_back(root, p.runs, out["pack"]["name"].removesuffix(".zip"))
    assert sorted(got["restored"]) == [".ccx/reports/a.log", ".ccx/reports/deep/b.log"] and not got["kept"]
    assert (text(a), text(b), a.stat().st_mtime_ns) == ("a\n", "b\n", before)
    again = prune(root, p)
    assert a.exists() and b.exists() and "pack" not in again and len(again["packs"]) == 1       # not put away at once

    f = tidy.folder(root) / "restored.json"
    f.write_text(json.dumps({n: ts - 31 * DAY for n, ts in json.loads(text(f)).items()}), encoding="utf-8")
    assert prune(root, p)["pack"]["files"] == 2


def test_handoffs_come_back_with_their_items_and_are_named_as_kept(proj):
    root, p = proj
    d = root / ".ccx" / "handoffs"
    names = [_write_handoff(root, "codex", "claude", "## Next\n- go on\n", i + 1).name for i in range(3)]
    (root / ".ccx" / "handoff.seen.json").write_text(json.dumps({"claude": names}), encoding="utf-8")
    out = prune(root, p, keep_handoffs=1)
    gone = [r["name"] for r in out["handoffs"]["archived"]]
    assert gone == names[:2] and out["pack"]["files"] == 4
    tidy.bring_back(root, p.runs, out["pack"]["name"])
    assert (d / names[0]).exists() and (d / names[0].replace(".md", ".items.json")).exists()
    kept = {r["name"]: r["reason"] for r in prune(root, p, keep_handoffs=1)["handoffs"]["kept"]}
    assert kept[names[0]] == kept[names[1]] == "brought_back"


def test_a_file_that_is_there_is_never_written_over(proj):
    root, p = proj
    a = report(root, "a.log")
    name = prune(root, p)["pack"]["name"]
    a.write_text("a new one\n", encoding="utf-8")
    got = tidy.bring_back(root, p.runs, name)
    assert got["kept"] == [{"name": ".ccx/reports/a.log", "why": "different"}] and text(a) == "a new one\n"


def test_packs_are_the_owners_and_stay_out_of_git(tmp_path, monkeypatch):
    root = tmp_path / "proj"
    root.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    (root / ".ccx" / "reports").mkdir(parents=True)          # no `ccx project init`: nothing in .gitignore names .ccx
    report(root, "secret.log", "a key\n")
    out = prune(root, Paths(tmp_path / "hub"))
    pack = Path(out["pack"]["path"])
    if os.name != "nt":
        assert pack.stat().st_mode & 0o077 == 0 and pack.parent.stat().st_mode & 0o077 == 0
    subprocess.run(["git", "add", "."], cwd=root, check=True)
    shown = subprocess.run(["git", "ls-files"], cwd=root, capture_output=True, text=True, check=True).stdout
    assert "archives" not in shown


def test_one_file_that_cannot_be_read_does_not_hold_up_the_rest(proj, monkeypatch):
    root, p = proj
    a, b = report(root, "a.log"), report(root, "b.log")
    real = Path.open

    def busy(self, *args, **kw):
        if self.name == "a.log":
            raise PermissionError(13, "in use")
        return real(self, *args, **kw)
    monkeypatch.setattr(Path, "open", busy)
    out = prune(root, p)
    assert a.exists() and not b.exists() and out["pack"]["files"] == 1
    assert out["reports"]["errors"] == [{"rel": "a.log", "error": "in_use"}]


def test_no_pack_is_left_when_nothing_could_be_removed(proj, monkeypatch):
    root, p = proj
    a = report(root, "a.log")
    real = Path.unlink

    def held(self, *args, **kw):
        if self.name == "a.log":
            raise PermissionError(13, "in use")
        return real(self, *args, **kw)
    monkeypatch.setattr(Path, "unlink", held)
    for _ in range(2):
        out = prune(root, p)
        assert a.exists() and "pack" not in out and not out["packs"] and out["reports"]["errors"]


def test_a_full_disk_removes_nothing(proj, monkeypatch):
    root, p = proj
    a = report(root, "a.log")

    def full(*args, **kw):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(packs, "check", full)
    out = prune(root, p)
    assert a.exists() and "pack" not in out and "No space" in out["reports"]["errors"][0]["error"]
    assert not [f for f in tidy.folder(root).iterdir() if f.suffix in (".zip", ".ccxtmp")]


def test_killed_between_the_pack_and_the_removal_loses_nothing(proj):
    root, p = proj
    a = report(root, "a.log", "only copy\n")
    code = ("import os, sys; from pathlib import Path; from ccx import guardrails, packs; from ccx.config import Paths\n"
            "packs.drop_packed = lambda *a: os._exit(9)\n"
            "guardrails.prune_project(Path(sys.argv[1]), Paths(Path(sys.argv[2])), apply=True, prune_worktrees=False)\n")
    r = subprocess.run([sys.executable, "-c", code, str(root), str(p.hub)], cwd=Path(guardrails.__file__).parent.parent,
                       capture_output=True, text=True)
    assert r.returncode == 9, r.stderr
    assert text(a) == "only copy\n" and len(tidy.packs_of(root)) == 1
    out = prune(root, p)
    assert not a.exists() and out["pack"]["files"] == 1
    assert text(a) if tidy.bring_back(root, p.runs, out["pack"]["name"])["restored"] else False


def test_a_second_one_at_the_same_time_leaves_it_to_the_first(proj):
    root, p = proj
    a = report(root, "a.log")
    held, done = threading.Event(), threading.Event()

    def first():
        with tidy._lock(tidy._ready(root)):
            held.set()
            done.wait(20)
    t = threading.Thread(target=first)
    t.start()
    held.wait(20)
    try:
        out = prune(root, p)
        assert a.exists() and "busy" in out["reports"]["errors"][0]["error"]
        with pytest.raises(oslock.Busy):
            tidy.put_away(root, [".ccx/reports/a.log"], {})
    finally:
        done.set()
        t.join()
    assert prune(root, p)["pack"]["files"] == 1


def test_what_is_no_pack_here_is_refused(proj):
    root, p = proj
    report(root, "a.log")
    name = prune(root, p)["pack"]["name"]
    for bad in ("nope", "../" + name, "tidy-1/../" + name, str(tidy.folder(root) / name), "..", ""):
        with pytest.raises(ValueError, match="no pack"):
            tidy.bring_back(root, p.runs, bad)
    pack = tidy.folder(root) / name
    pack.write_bytes(pack.read_bytes()[:-30])
    with pytest.raises(packs.BadPack):
        tidy.bring_back(root, p.runs, name)
    assert "error" in tidy.packs_of(root)[0]


# ------------------------------------------------------------------ what a run's tools printed
def test_only_finished_old_output_is_put_away_and_only_when_asked(proj):
    root, p = proj
    old, new = printed(p, root, "r-old"), printed(p, root, "r-new", days=3)
    for rid, rec in (("r-on", {"state": "running"}), ("r-odd", {"state": None}), ("r-other", {"cwd": str(root.parent)})):
        printed(p, root, rid, **rec)
    printed(p, root, "r-small", kb=1)
    printed(p, root, "r-left", state="abandoned", ccx_pid=os.getpid())
    (p.runs / "r-start").mkdir()
    (p.runs / "r-start" / "events.0.log").write_bytes(b"x" * 100_000)
    out = prune(root, p)
    assert [r["run_id"] for r in out["run_output"]["candidates"]] == ["r-old"] and not out["run_output"]["packed"]
    assert (old / "events.0.log").exists()

    (old / "bg.log").write_text("ccx: started\n", encoding="utf-8")
    out = prune(root, p, run_output=True)["run_output"]
    assert [r["run_id"] for r in out["packed"]] == ["r-old"] and not out["errors"]
    assert out["packed"][0]["pack_bytes"] < out["packed"][0]["bytes"] / 10
    assert sorted(f.name for f in old.iterdir()) == ["bg.log", "raw-output.zip", "run.json", "tidy.os.lock"]
    for rid in ("r-new", "r-on", "r-odd", "r-other", "r-small", "r-left", "r-start"):
        assert (p.runs / rid / "events.0.log").exists(), rid
    out = prune(root, p, run_output=True, max_output_mb=0)["run_output"]
    assert [(r["run_id"], r["why"]) for r in out["candidates"]] == [("r-new", "over_size")] and not (new / "events.0.log").exists()


def test_the_largest_project_gives_up_the_oldest_first_and_never_the_last_two_days():
    rows = [{"run_id": str(d), "bytes": 100, "quiet_since": 1000 * DAY - d * DAY} for d in (1, 5, 40, 9)]
    pick = [(r["run_id"], r["why"]) for r in tidy.old_output(rows, keep_days=30, max_bytes=250, now_ts=1000 * DAY)]
    assert pick == [("40", "old"), ("9", "over_size")]
    pick = [r["run_id"] for r in tidy.old_output(rows, keep_days=30, max_bytes=0, now_ts=1000 * DAY)]
    assert pick == ["40", "9", "5"]


def test_the_page_says_it_was_put_away_and_shows_it_again_when_brought_back(proj):
    root, p = proj
    d = printed(p, root, "r-1")
    before = ws.read_stream(p, "r-1")["chunks"]
    activity = viewdata.run_activity(Reader(p), d, ledger.read_record(d / "run.json"))["events"]
    assert "put_away" not in ws.read_stream(p, "r-1") and activity
    prune(root, p, run_output=True)
    cmd = {"bring_back": "ccx project prune --restore r-1"}
    after = ws.read_stream(p, "r-1")
    assert after["put_away"] == cmd and [c["text"] for c in after["chunks"]] == ["all done"]
    got = viewdata.run_activity(Reader(p), d, ledger.read_record(d / "run.json"))
    assert got["put_away"] == cmd and got["events"] == []

    assert sorted(tidy.bring_back(root, p.runs, "r-1")["restored"]) == ["events.0.log", "stderr.0.log"]
    assert ws.read_stream(p, "r-1")["chunks"] == before and "put_away" not in ws.read_stream(p, "r-1")
    assert not prune(root, p, run_output=True)["run_output"]["candidates"]          # dated now: left alone 30 days
    for f in d.glob("*.log"):
        os.utime(f, (time.time() - 40 * DAY,) * 2)
    assert len(prune(root, p, run_output=True)["run_output"]["packed"]) == 1
    assert [f.name for f in d.glob("*.zip")] == ["raw-output.zip"] and not list(d.glob("*.log"))      # the same pack


def test_undo_is_the_same_after_its_output_was_put_away(env):  # noqa: F811
    repo, p = env
    run(repo, p, FIRST, lambda: (put(repo / "mine.py", "the agent's\n"), put(repo / "new.py", "new\n")))
    d = p.runs / FIRST
    rec = ledger.read_record(d / "run.json")
    printed(p, repo, FIRST, **{k: v for k, v in rec.items() if k not in ("run_id", "ts", "cwd")})
    before = workspace.undo(p, FIRST)
    out = prune(repo, p, run_output=True)["run_output"]
    assert [r["run_id"] for r in out["packed"]] == [FIRST]
    assert workspace.undo(p, FIRST) == before
    assert workspace.undo(p, FIRST, apply=True)["applied"]
    assert text(repo / "mine.py") == "orig\n" and not (repo / "new.py").exists()


class TestNumbersStay(Env):
    def test_what_ccx_counts_and_picks_is_the_same_after_packing(self):
        project.init(self.work)
        r = self.ccx("run", "--from", "claude", "--to", "codex", "--mode", "read", "--tier", "T1", "--review", "off",
                     "--no-escalate", "--no-fallback", "read the parser")
        self.assertEqual(r.returncode, 0, r.stderr)
        p = Paths(self.hub)
        d, = p.runs.iterdir()
        log = d / "events.0.log"
        log.write_bytes(log.read_bytes() + b"\n" * 100_000)
        for f in tidy.raw_files(d):
            os.utime(f, (time.time() - 40 * DAY,) * 2)

        def numbers():
            out = {}
            for args in (("stats",), ("stats", "--summary"), ("show", d.name), ("report",),
                         ("run", "--from", "claude", "--to", "auto", "--mode", "read", "--dry-run", "read the parser")):
                got = self.ccx(*args)
                out[args] = (got.returncode, got.stdout)
            return out
        before = numbers()
        self.assertEqual({v[0] for v in before.values()}, {0}, before)
        r = self.ccx("project", "prune", "--apply", "--run-output", "--no-worktrees")
        self.assertEqual(len(json.loads(r.stdout)["run_output"]["packed"]), 1, r.stdout)
        self.assertFalse(log.exists())
        self.assertEqual(numbers(), before)
        r = self.ccx("project", "prune", "--restore", d.name)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(log.exists())
