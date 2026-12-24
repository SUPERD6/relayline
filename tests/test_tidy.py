"""`ccx project prune` puts old files into packs and gives them back (ccx/tidy.py, docs/tidy.md): one pack for what goes
from the project, one in the folder of each run for its raw output, and nothing else reads differently afterwards."""
import hashlib
import json
import os
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path

import pytest

from ccx import guardrails, handoff_receipt, ledger, oslock, packs, project, tidy, viewdata, workspace
from ccx import workbench_stream as ws
from ccx.config import Paths
from ccx.viewreader import Reader
from test_ccx import Env
from test_guardrails_1500 import _write_handoff
from test_undo_chain_gap_890 import FIRST, env, put, run, text  # noqa: F401 (env is a fixture)

DAY = 86400.0
REPO = Path(guardrails.__file__).resolve().parent.parent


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
    assert [(x["name"], x["files"]) for x in listed] == [(out["pack"]["name"], 2)]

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
    assert text(a) == "only copy\n" and tidy.packs_of(root, 9)["packs_total"] == 1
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
    assert "error" in tidy.packs_of(root, 9)["packs"][0]


def forged(path: Path, names: dict[str, bytes], about: dict | None = None) -> Path:
    """A pack that reads as one of ccx, made by someone else."""
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = [{"name": n, "size": len(b), "sha256": hashlib.sha256(b).hexdigest(), "mtime_ns": 0, "mode": 0o4755}
            for n, b in names.items()]
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for n, b in names.items():
            z.writestr("files/" + n, b)
        z.writestr("ccx-pack.json", json.dumps({"schema": "ccx.pack.v1", "made_at": "x", "about": about or {}, "files": rows}))
    return path


def test_a_pack_from_someone_elses_repository_writes_nothing_but_what_ccx_packs(proj):
    root, p = proj
    git = forged(tidy.folder(root) / "tidy-0.zip", {".ccx/reports/.git/config": b"[core]\nfsmonitor = touch /tmp/x\n"})
    with pytest.raises(packs.BadPack):
        tidy.bring_back(root, p.runs, git.name)
    assert not (root / ".ccx" / "reports" / ".git").exists()
    git.unlink()
    bad = forged(tidy.folder(root) / "tidy-1.zip", {".ccx/reports/a.log": b"a", "src/setup.py": b"x"})
    assert "never packs" in tidy.packs_of(root, 9)["packs"][0]["error"]
    with pytest.raises(packs.BadPack, match="src/setup.py"):
        tidy.bring_back(root, p.runs, bad.name)
    assert not (root / "src").exists() and not (root / ".ccx" / "reports" / "a.log").exists()
    d = p.runs / "r-1"
    forged(d / "raw-output.zip", {"events.0.log": b"x", "undone.json": b"{}"})
    with pytest.raises(packs.BadPack, match="undone.json"):
        tidy.bring_back(root, p.runs, "r-1")
    assert [f.name for f in d.iterdir() if f.suffix == ".json"] == []
    forged(tidy.folder(root) / "tidy-2.zip", {".ccx/reports/run.sh": b"#!/bin/sh\n"})
    tidy.bring_back(root, p.runs, "tidy-2")
    if os.name != "nt":
        assert (root / ".ccx" / "reports" / "run.sh").stat().st_mode & 0o7111 == 0           # nothing out of it runs


def test_a_handoff_brought_back_is_not_shown_as_a_new_one(proj):
    root, p = proj
    old = [_write_handoff(root, "codex", "claude", f"## Next\n- old {i}\n", i + 1) for i in range(3)]
    assert "old 2" in project.pending_handoff(root, "claude")
    out = prune(root, p, keep_handoffs=1)
    assert out["pack"]["files"] == 4 and "shown" not in out["handoffs"]
    _write_handoff(root, "codex", "claude", "## Next\n- new\n", 30)
    assert "- new" in project.pending_handoff(root, "claude")          # the list forgets the names of files that are gone
    got = tidy.bring_back(root, p.runs, out["pack"]["name"])
    assert len(got["restored"]) == 4 and old[0].exists()
    assert project.pending_handoff(root, "claude") == "" == project.pending_handoff(root, "codex")
    kept = {r["name"]: r["reason"] for r in prune(root, p, keep_handoffs=1)["handoffs"]["kept"]}
    assert kept[old[0].name] == "brought_back"


def not_utf8(folder: Path) -> bool:
    """A file whose name is no text; False where the system does not allow one (Windows, macOS)."""
    try:
        with open(os.path.join(os.fsencode(folder), b"2026-12-20T090000-codex-to-claude\xff.md"), "wb") as f:
            f.write(b"# Handoff\n")
        return True
    except (OSError, ValueError):
        return False


def test_a_name_no_pack_can_hold_does_not_hold_up_the_rest(proj):
    root, p = proj
    d = root / ".ccx" / "reports"
    a, old = report(root, "a.log"), report(root, "ancient.log")
    if os.name != "nt":
        os.utime(old, (-5, -5))
    report(root, "README.md")
    twins = not (d / "readme.md").exists()                      # one file where capitals make no difference
    report(root, "readme.md")
    odd = not_utf8(d)
    for f in d.iterdir():
        if f.name.startswith("2026"):
            os.utime(f, (0, 0))
    out = prune(root, p)
    assert out["pack"]["files"] == 3 and not a.exists() and not old.exists()
    assert sorted(e["error"] for e in out["reports"]["errors"]) == ["odd_name"] * odd + ["same_name"] * twins
    assert not tidy.bring_back(root, p.runs, out["pack"]["name"])["kept"]


def test_an_odd_name_is_printed_and_holds_up_no_handoff(proj):
    root, p = proj
    hs = [_write_handoff(root, "codex", "claude", f"## Next\n- {i}\n", i + 1) for i in range(3)]
    odd = os.fsencode(hs[0].parent) + b"/2026-12-20T090000\xff-codex-to-claude.md"
    try:
        with open(odd, "wb") as f:
            f.write(hs[0].read_bytes())
    except (OSError, ValueError):
        pytest.skip("this system has no such names")
    (root / ".ccx" / "handoff.seen.json").write_text(json.dumps({"claude": [f.name for f in hs] + [os.fsdecode(odd).rsplit("/", 1)[1]]}),
                                                     encoding="utf-8")
    r = subprocess.run([sys.executable, "-X", "utf8", str(REPO / "ccx.py"), "project", "prune", "--cwd", str(root), "--apply",
                        "--no-worktrees", "--keep-handoffs", "1"], capture_output=True, text=True, encoding="utf-8",
                       env={**os.environ, "CCX_HUB": str(p.hub)})
    assert r.returncode == 0, r.stdout + r.stderr
    out = json.loads(r.stdout)
    assert out["pack"]["files"] == 4 and [e["error"] for e in out["handoffs"]["errors"]] == ["odd_name"]
    assert os.path.exists(odd) and not hs[0].exists()


def test_the_pack_stays_when_the_originals_went_meanwhile(proj, monkeypatch):
    root, p = proj
    a = report(root, "a.log", "only here now\n")
    real = packs.pack

    def then_gone(*args, **kw):
        out = real(*args, **kw)
        a.unlink()                                                      # another program moved it away
        return out
    monkeypatch.setattr(packs, "pack", then_gone)
    name = prune(root, p)["pack"]["name"]
    tidy.bring_back(root, p.runs, name)
    assert text(a) == "only here now\n"


def test_a_gitignore_that_lets_packs_in_is_mended(proj):
    root, p = proj
    d = tidy.folder(root)
    d.mkdir(parents=True)
    (d / ".gitignore").write_text("*\n!tidy-*", encoding="utf-8")
    report(root, "a.log")
    assert prune(root, p)["pack"]
    assert text(d / ".gitignore") == "*\n!tidy-*\n*\n"
    if os.name != "nt":
        (d / ".gitignore").unlink()
        (d / ".gitignore").symlink_to(root.parent / "elsewhere")
        a = report(root, "b.log")
        assert prune(root, p)["reports"]["errors"] and a.exists() and not (root.parent / "elsewhere").exists()


def test_many_files_that_stay_are_not_all_listed(proj, monkeypatch):
    root, p = proj
    for i in range(30):
        report(root, f"clone/.git/{i}")
    out = prune(root, p)["reports"]["errors"]
    assert len(out) == 21 and out[-1]["rel"] == "... and 10 more"


def test_a_pack_in_a_runs_folder_that_ccx_did_not_write_removes_nothing(proj):
    root, p = proj
    d = printed(p, root, "r-1")
    rec = (d / "run.json").read_bytes()
    forged(d / "raw-output.zip", {"run.json": rec, "events.0.log": (d / "events.0.log").read_bytes()})
    prune(root, p, run_output=True)
    assert (d / "run.json").read_bytes() == rec and (d / "raw-output-2.zip").exists()


@pytest.mark.skipif(os.name == "nt", reason="a POSIX script")
def test_prune_starts_no_program_a_git_setting_names(tmp_path):
    root, mark, hook = tmp_path / "proj", tmp_path / "ran", tmp_path / "hook"
    (root / ".ccx" / "reports").mkdir(parents=True)
    report(root, "a.log")
    hook.write_text(f"#!/bin/sh\ntouch '{mark}'\nexit 1\n", encoding="utf-8")
    hook.chmod(0o755)
    for args in (("init", "-q"), ("add", "."), ("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x"),
                 ("config", "core.fsmonitor", str(hook)), ("update-index", "--fsmonitor"), ("status",)):
        subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)
    if not mark.exists():
        pytest.skip("this git does not start it")
    mark.unlink()
    assert guardrails._git(root, "status", "--porcelain").returncode == 0
    guardrails.prune_project(root, Paths(tmp_path / "hub"), apply=True)
    assert not mark.exists()


@pytest.mark.parametrize("what", ["unlink", "open"])
def test_a_handoff_stays_with_items_that_cannot_go(proj, monkeypatch, what):
    root, p = proj
    hs = [_write_handoff(root, "codex", "claude", f"## Next\n- {i}\n", i + 1) for i in range(3)]
    project.pending_handoff(root, "claude")
    items = hs[0].with_name(hs[0].stem + ".items.json")
    real = getattr(Path, what)

    def held(self, *args, **kw):
        if self.name == items.name:
            raise PermissionError(13, "in use")
        return real(self, *args, **kw)
    monkeypatch.setattr(Path, what, held)
    out = prune(root, p, keep_handoffs=1)
    assert hs[0].exists() and items.exists() and not hs[1].exists()
    assert [r["name"] for r in out["handoffs"]["archived"]] == [hs[1].name]
    assert {"name": hs[0].name, "error": "items_in_use"} in out["handoffs"]["errors"]


def test_a_damaged_or_forged_pack_marks_nothing_as_read(proj):
    root, p = proj
    seen = root / ".ccx" / "handoff.seen.json"
    seen.write_text(json.dumps({"claude": ["x.md"], "said": {"claude": ["x.md"]}, "codex": 5}), encoding="utf-8")
    before = json.loads(text(seen))
    f = forged(tidy.folder(root) / "tidy-1.zip", {".ccx/handoffs/y.md": b"y" * 5000},
               {"shown": {"said": ["y.md"], "counted": ["y.md"], "codex": ["y.md"], "claude": "y.md"}})
    good = f.read_bytes()
    f.write_bytes(good.replace(b"files/.ccx/handoffs/y.md" + good.split(b"files/.ccx/handoffs/y.md", 1)[1][:8],
                               b"files/.ccx/handoffs/y.md" + b"\0" * 8, 1))
    with pytest.raises(packs.BadPack):
        tidy.bring_back(root, p.runs, f.name)
    assert json.loads(text(seen)) == before
    f.write_bytes(good)
    assert tidy.bring_back(root, p.runs, f.name)["restored"]
    assert json.loads(text(seen)) == before


def test_what_was_left_half_written_goes_and_an_unreadable_list_is_not_lost(proj, monkeypatch):
    root, p = proj
    a = report(root, "deep/a.log")
    name = prune(root, p)["pack"]["name"]
    a.parent.mkdir(exist_ok=True)
    left = a.parent / f".{'0' * 32}.ccxtmp"
    left.write_text("half", encoding="utf-8")
    os.utime(left, (0, 0))

    def held(path):
        raise PermissionError(13, "in use")
    with monkeypatch.context() as m:
        m.setattr(tidy.tailread, "read_json", held)
        with pytest.raises(PermissionError):
            tidy.bring_back(root, p.runs, name)
    assert not a.exists() and not left.exists()


def test_the_list_of_packs_is_short_and_says_how_many_there_are(proj):
    root, _ = proj
    for i in range(5):
        forged(tidy.folder(root) / f"tidy-{i}.zip", {".ccx/reports/a.log": b"a"})
    got = tidy.packs_of(root, 2)
    assert [x["name"] for x in got["packs"]] == ["tidy-4.zip", "tidy-3.zip"] and got["packs_total"] == 5


def test_what_changed_while_the_pack_was_written_stays(proj, monkeypatch):
    root, p = proj
    hs = [_write_handoff(root, "codex", "claude", f"## Next\n- {i}\n", i + 1) for i in range(3)]
    project.pending_handoff(root, "claude")
    a, b = report(root, "a.log"), report(root, "b.log")
    real = packs.pack

    def slow(*args, **kw):
        os.utime(a)                                                     # written anew, before it is read
        out = real(*args, **kw)
        handoff_receipt.acknowledge(root, p, {}, handoff_id=hs[0].stem, by="claude", state="blocked", reason="no key")
        return out
    monkeypatch.setattr(packs, "pack", slow)
    out = prune(root, p, keep_handoffs=1)
    assert a.exists() and hs[0].exists() and not b.exists() and not hs[1].exists()
    assert {"rel": "a.log", "error": "changed"} in out["reports"]["errors"]
    assert {"name": hs[0].name, "error": "changed"} in out["handoffs"]["errors"]


# ------------------------------------------------------------------ what a run's tools printed
def test_a_damaged_pack_does_not_hide_the_next_one(proj):
    root, p = proj
    d = printed(p, root, "r-1")
    prune(root, p, run_output=True)
    tidy.bring_back(root, p.runs, "r-1")
    (d / "raw-output.zip").write_bytes(b"damaged")
    for f in d.glob("*.log"):
        os.utime(f, (time.time() - 40 * DAY,) * 2)
    assert prune(root, p, run_output=True)["run_output"]["packed"]
    assert sorted(f.name for f in d.glob("*.zip")) == ["raw-output-2.zip", "raw-output.zip"]
    assert tidy.away(d)
    got = tidy.bring_back(None, p.runs, "r-1")
    assert (d / "events.0.log").exists() and [e["name"] for e in got["errors"]] == ["raw-output.zip"]


def test_output_touched_since_it_was_listed_stays(proj, monkeypatch):
    root, p = proj
    d = printed(p, root, "r-1")
    real = tidy.old_output

    def then_touched(*args, **kw):
        out = real(*args, **kw)
        os.utime(d / "events.0.log")                        # another ccx just brought it back
        return out
    monkeypatch.setattr(tidy, "old_output", then_touched)
    assert not prune(root, p, run_output=True)["run_output"]["packed"] and (d / "events.0.log").exists()


def test_only_finished_old_output_is_put_away_and_only_when_asked(proj):
    root, p = proj
    old, new = printed(p, root, "r-old"), printed(p, root, "r-new", days=3)
    for rid, rec in (("r-on", {"state": "running"}), ("r-far", {"state": "abandoned", "host": "another machine"}), ("r-odd", {"state": None}), ("r-other", {"cwd": str(root.parent)})):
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
    for rid in ("r-new", "r-on", "r-far", "r-odd", "r-other", "r-small", "r-left", "r-start"):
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
    (d / "stderr.0.log").write_text("warned\n", encoding="utf-8", newline="")          # one of them is there: said too
    assert tidy.away(d) == cmd
    (d / "stderr.0.log").unlink()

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
        self.assertEqual(self.ccx("project", "prune", "--apply", "--restore", "").returncode, 3)
        away = self.work.parent / "elsewhere"               # the command the page shows, typed in any folder
        away.mkdir()
        r = self.ccx("project", "prune", "--cwd", str(away), "--restore", d.name)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(log.exists())
