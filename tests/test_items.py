"""The experimental item book, through the CLI outside the checkout."""
import json
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from datetime import date
from pathlib import Path

import pytest

from ccx import progress, queue
from ccx.config import paths
from test_now import now, snapshot, task
from test_workbench import _linked, _run

CLI = [sys.executable, str(Path(__file__).resolve().parents[1] / "ccx.py")]


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.delenv("CHECKPOINT_ROOT", raising=False)
    root = tmp_path / "sample"
    (root / ".git").mkdir(parents=True)
    (root / "src").mkdir()
    return root


def cli(root, *args, refused=False):
    proc = subprocess.run([*CLI, *args], cwd=root, capture_output=True, encoding="utf-8", timeout=15)
    if refused:
        assert proc.returncode and "not recorded" in proc.stdout + proc.stderr, proc
    else:
        assert proc.returncode == 0, (proc.stdout, proc.stderr)
    return proc.stdout


def dump(root):
    return [json.loads(line) for line in cli(root, "progress", "dump").splitlines()]


def book_rows(root):
    return [i for i in now(root, "--json")["items"] if i["source"] == "item"]


def test_round_trip(repo, monkeypatch):
    monkeypatch.setenv("CCX_LEAD", "codex")
    assert "i1" in cli(repo / "src", "item", "add", "Export", "--done-when", "Reviewed", "--expect", "0")
    tree = _linked(repo, "feature")
    (tree / "src").mkdir()
    cli(tree, "item", "next", "i1", "Inspect sample", "--expect", "1", "--by", "editor")
    cli(repo, "item", "status", "i1", "waiting", "--waiting-for", "Supplier")
    queue.add(repo, "Publish", "brief")
    task(repo, "move", "done", "todo")
    _run(paths(), repo, "other", label="Export")
    _run(paths(), repo, "sent", label="Different", check={"passed": True})
    for kind, ref in [("queue", "q1"), ("task", "move"), ("run", "sent"), ("session", "s1"), ("pr", "9")]:
        cli(repo, "item", "link", "i1", "--" + kind, ref)
    assert "version 8" in cli(repo, "item", "list")
    shown = cli(tree, "item", "show", "i1")
    assert all(s in shown for s in ("Reviewed", "version 8", "s1", "pr 9"))
    row, = book_rows(tree)
    assert (row["item_id"], row["status"], row["next"], row["waiting_for"], row["version"]) == (
        "i1", "waiting", "Inspect sample", "Supplier", 8)
    facts = {e["ref"]: e["facts"] for e in row["evidence"]}
    assert set(facts) == {"q1", "move", "sent"}
    assert facts["move"]["step"] == 2 and facts["sent"]["check"] == "passed"
    card = now(repo)
    assert all(s in card for s in ("Waiting externally", "Supplier", "Inspect sample", "sent"))
    cli(repo, "item", "unlink", "i1", "--run", "sent")
    cli(repo, "item", "status", "i1", "waiting-for-you")
    row, = book_rows(repo)
    assert row["group"] == "waiting" and not row["waiting_for"]
    assert all(e["ref"] != "sent" for e in row["evidence"])
    data = dump(repo)
    assert data == dump(repo)
    assert len([r for r in data if r["table"] == "projects"]) == 1
    assert len([r for r in data if r["table"] == "project_paths"]) == 2
    changes = [r for r in data if r["table"] == "changes"]
    assert len(changes) == 10 and [r["who"] for r in changes[:2]] == ["codex", "editor"]


def test_project_numbers_and_refusals(repo, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    cli(repo, "item", "add", "Wrong", "--expect", "1", refused=True)
    assert "i1" in cli(repo, "item", "add", "One")
    assert "i2" in cli(repo, "item", "add", "Two")
    assert "i1" in cli(other, "item", "add", "Other")
    assert "Other" not in cli(repo, "item", "list")
    for args in [("next", "i1", "discard"), ("status", "i1", "done"), ("link", "i1", "--pr", "1"),
                 ("unlink", "i1", "--pr", "1")]:
        cli(repo, "item", *args, "--expect", "0", refused=True)
    cli(repo, "item", "next", "i9", "missing", refused=True)
    assert len([r for r in dump(repo) if r["table"] == "changes" and not r["accepted"]]) == 6
    cli(repo, "item", "status", "i1", "active", "--expect", "1")
    cli(repo, "item", "status", "i2", "cancelled")
    assert "Two" not in cli(repo, "item", "list")
    assert "Two" in cli(repo, "item", "list", "--all")
    assert [r["group"] for r in book_rows(repo)] == ["running", "closed"]


def test_same_version_race(repo):
    cli(repo, "item", "add", "Work")
    procs = [subprocess.Popen([*CLI, "item", "next", "i1", name, "--expect", "1", "--by", name],
                              cwd=repo, stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8")
             for name in ("alpha", "beta")]
    results = [p.communicate(timeout=20) for p in procs]
    winner, = [i for i, p in enumerate(procs) if p.returncode == 0]
    assert "not recorded" in "".join(results[1 - winner])
    data = dump(repo)
    item, = [r for r in data if r["table"] == "items"]
    first, second = [r for r in data if r["table"] == "changes" and r["action"] == "next"]
    assert first["accepted"] and first["version_read"] == 1
    assert not second["accepted"] and second["expected"] == 1 and second["version_read"] == 2
    assert "version" in second["reason"]
    assert item["version"] == 2 and item["next"] == first["who"] != second["who"]


def test_killed_writer(repo):
    cli(repo, "item", "add", "Original")
    db = paths().state / "progress.sqlite3"
    script = repo / "hold.py"
    script.write_text(
        "import sqlite3, sys\n"
        "db = sqlite3.connect(sys.argv[1])\n"
        "db.execute('BEGIN IMMEDIATE')\n"
        "db.execute(\"UPDATE items SET title='uncommitted', version=99\")\n"
        "print('ready', flush=True)\n"
        "sys.stdin.read()\n", encoding="utf-8", newline="")
    with subprocess.Popen([sys.executable, str(script), str(db)], cwd=repo,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        try:
            assert proc.stdout.readline().strip() == b"ready"
        finally:
            proc.kill()
            proc.wait(timeout=10)
    row, = book_rows(repo)
    assert (row["version"], row["title"]) == (1, "Original")
    cli(repo, "item", "next", "i1", "retry", "--expect", "1")
    with closing(sqlite3.connect(db)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)


def test_locked_book(repo):
    cli(repo, "item", "add", "Work")
    queue.add(repo, "Other source", "brief")
    with closing(sqlite3.connect(paths().state / "progress.sqlite3")) as db:
        assert db.execute("PRAGMA journal_mode").fetchone() == ("delete",)
        db.execute("BEGIN EXCLUSIVE")
        cli(repo, "item", "next", "i1", "discard", refused=True)
        text = now(repo)
        assert "item book unreadable" in text and "Other source" in text
        assert now(repo, "--json")["incomplete"] == 1
    assert book_rows(repo)[0]["version"] == 1


def test_unwritable_hub(repo):
    # A regular file blocks directory creation even as root and on Windows.
    paths().state.write_text("occupied", encoding="utf-8")
    cli(repo, "item", "add", "Work", refused=True)
    assert "ccx now" in now(repo)
    assert paths().state.read_text(encoding="utf-8") == "occupied"


def test_unreadable_book(repo):
    paths().state.mkdir()
    db = paths().state / "progress.sqlite3"
    db.write_bytes(b"not a database")
    assert "item book unreadable" in now(repo)
    cli(repo, "item", "add", "Work", refused=True)
    assert db.read_bytes() == b"not a database"


def test_now_does_not_create_wal_side_files(repo):
    cli(repo, "item", "add", "Original")
    state = paths().state
    with closing(sqlite3.connect(state / "progress.sqlite3")) as db:
        assert db.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
    before = snapshot(state)
    assert "item book unreadable" in now(repo)
    assert snapshot(state) == before


def test_old_schema_is_untouched_by_now_and_saved_before_upgrade(repo):
    cli(repo, "item", "add", "Original")
    state = paths().state
    with closing(sqlite3.connect(state / "progress.sqlite3")) as db:
        db.execute("UPDATE metadata SET schema_version=0")
        db.commit()
    before = snapshot(state)
    assert "item book unreadable" in now(repo)
    assert snapshot(state) == before
    # No upgrade from an unknown version is supported in the first release.
    cli(repo, "item", "next", "i1", "discard", refused=True)
    saved, = (state / "backups").glob("progress-before-*.sqlite3")
    with closing(sqlite3.connect(saved)) as db:
        assert db.execute("SELECT schema_version FROM metadata").fetchone() == (0,)
        assert db.execute("SELECT title, version FROM items").fetchone() == ("Original", 1)


def test_backups_restore_before_first_change(repo, monkeypatch, tmp_path):
    p = paths()
    folder = p.state / "backups"
    for day in range(1, 10):
        monkeypatch.setattr(progress, "date", type("Day", (), {"today": lambda: date(2026, 1, day)}))
        before = list(progress.dump(p))
        progress.change(p, repo, "add", None, {"title": str(day), "done_when": ""}, who="lead")
        backup = folder / f"progress-202601{day:02}.sqlite3"
        snapshot = backup.read_bytes()
        progress.change(p, repo, "next", "i1", {"next": str(day)}, who="lead")
        assert backup.read_bytes() == snapshot
    assert sorted(f.name for f in folder.iterdir()) == [f"progress-202601{n:02}.sqlite3" for n in range(3, 10)]
    restored = tmp_path / "restored"
    (restored / "ccx").mkdir(parents=True)
    shutil.copyfile(backup, restored / "ccx" / "progress.sqlite3")
    monkeypatch.setenv("CCX_HUB", str(restored))
    assert dump(repo) == before


def test_done_needs_both_on_one_explicit_run(repo):
    p = paths()
    _run(p, repo, "check", check={"passed": True})
    _run(p, repo, "review", review={"verdict": "pass"})
    _run(p, repo, "both", check={"passed": True}, review={"verdict": "pass"}, label="Work")
    cli(repo, "item", "add", "Work")
    cli(repo, "item", "link", "i1", "--run", "check")
    cli(repo, "item", "link", "i1", "--run", "review")
    cli(repo, "item", "status", "i1", "done")
    assert "item i1" not in now(repo)
    assert "claimed done, no evidence" in now(repo, "--all")
    assert book_rows(repo)[0]["warning"] == "claimed done, no evidence"
    cli(repo, "item", "link", "i1", "--run", "both")
    assert "claimed done, no evidence" not in now(repo, "--all")
    assert "warning" not in book_rows(repo)[0]
    with closing(sqlite3.connect(p.state / "progress.sqlite3")) as db:
        db.execute("UPDATE links SET confirmed=0 WHERE ref='both'")
        db.commit()
    assert book_rows(repo)[0]["warning"] == "claimed done, no evidence"


def test_run_item_fake_cli(repo, monkeypatch, tmp_path):
    fakes = Path(__file__).resolve().parent / "fakes"
    log = tmp_path / "calls.jsonl"
    for key, value in {"CCX_CODEX_BIN": fakes / "fake_codex.py", "CCX_CLAUDE_BIN": fakes / "fake_claude.py",
                       "FAKE_LOG": log, "CCX_NO_QUOTA_PROBE": "1", "CCX_NO_BENCH_REFRESH": "1",
                       "CCX_AB_RATE": "0"}.items():
        monkeypatch.setenv(key, str(value))
    cli(repo, "item", "add", "Report")
    args = ("run", "--from", "claude", "--to", "codex", "--tier", "T1", "--mode", "read", "--new",
            "--review", "off", "--item", "i1", "--by", "runner", "--expect", "1", "inspect files")
    cli(repo, *args, "--dry-run")
    assert not log.exists() and book_rows(repo)[0]["version"] == 1
    rid = json.loads(cli(repo, *args))["run_id"]
    assert json.loads((paths().runs / rid / "run.json").read_text(encoding="utf-8"))["item"] == "i1"
    calls = log.read_bytes()
    cli(repo, *args, refused=True)
    assert log.read_bytes() == calls
    row, = book_rows(repo)
    assert row["links"] == [{"kind": "run", "ref": rid, "confirmed": True}]
    assert row["evidence"][0]["facts"]["delivery"] == "done"
    assert row["version"] == 2
    last = dump(repo)[-1]
    assert last["who"] == "runner" and not last["accepted"]
