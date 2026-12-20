"""Try a failed integration and a repair. Run from a trusted checkout with Python 3.11+ and Git.

    python -I -S -B scripts/demo/joint_check.py

The two worker receipts are fixtures. Git, checks, queue commands, decisions and rollback are real.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
PYTHON = [sys.executable, "-I", "-S", "-B"]
CHECK = f'"{sys.executable}" -I -S -B check.py'
CONTRACT = """from pathlib import Path

currency = Path("currency.txt")
price = Path("price.txt")
if not (currency.exists() or price.exists()):
    raise SystemExit("missing output")
if currency.exists() and currency.read_text(encoding="utf-8").strip() != "USD":
    raise SystemExit("expected USD")
if price.exists():
    value, unit = price.read_text(encoding="utf-8").split()
    if value != "5" or unit not in ("USD", "EUR"):
        raise SystemExit("invalid price")
    if currency.exists() and unit != currency.read_text(encoding="utf-8").strip():
        raise SystemExit("expected USD, got EUR")
"""


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def isolate(base):
    # Only this script's process and its children. Even an inherited GIT_DIR would select the wrong repo.
    safe = {k: v for k, v in os.environ.items() if k.upper() in
            {"PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "COMSPEC", "LANG", "LC_ALL", "LC_CTYPE"}}
    os.environ.clear()
    os.environ.update(safe, HOME=str(base), USERPROFILE=str(base), TEMP=str(base), TMP=str(base), TMPDIR=str(base),
                      APPDATA=str(base / "app"), LOCALAPPDATA=str(base / "local"),
                      GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0",
                      GIT_CEILING_DIRECTORIES=str(base), NoDefaultCurrentDirectoryInExePath="1",
                      GIT_AUTHOR_NAME="Demo", GIT_AUTHOR_EMAIL="demo@example.invalid",
                      GIT_COMMITTER_NAME="Demo", GIT_COMMITTER_EMAIL="demo@example.invalid",
                      CCX_HUB=str(base / "hub"), CCX_CONFIG=str(base / "config.toml"),
                      CODEX_HOME=str(base / "codex"), CODEX_SQLITE_HOME=str(base / "codex"),
                      CLAUDE_CONFIG_DIR=str(base / "claude"), DSH_HOME=str(base / "dsh"),
                      CCX_NO_AUTO_ARCHIVE="1", CCX_NO_BENCH_REFRESH="1", CCX_NO_QUOTA_PROBE="1")
    sys.path.insert(0, str(ROOT))


def run(cwd, *argv, code=0):
    r = subprocess.run(argv, cwd=cwd, stdin=subprocess.DEVNULL, text=True, encoding="utf-8",
                       capture_output=True, timeout=60)
    if r.returncode != code:
        raise RuntimeError(f"expected exit {code}, got {r.returncode}: {(r.stderr or r.stdout)[-450:]}")
    return r.stdout.strip()


def git(folder, *args):
    return run(folder, "git", *args)


def cli(project, *args, code=0):
    return json.loads(run(project, *PYTHON, str(ROOT / "ccx.py"), "q", *args, code=code))


def publish(hub, project, worktree, item, filename, value, *, retry=False):
    """Script the writer and its run receipt. Never supply a verdict or a merge receipt."""
    from ccx import queue

    (worktree / filename).write_text(value + "\n", encoding="utf-8")
    run(worktree, *PYTHON, "check.py")
    git(worktree, "add", "--", filename)
    git(worktree, "commit", "-qm", f"scripted worker {item}: {value}")
    rid = worktree.name + ("-repair" if retry else "")
    branch = git(worktree, "branch", "--show-current")
    base = git(project, "merge-base", "HEAD", branch)
    record = {"run_id": rid, "label": f"q:{item}", "mode": "write", "cwd": str(worktree),
              "ok": True, "state": "finished", "result": {"status": "done", "summary": "Scripted worker"},
              "check": {"cmd": CHECK, "passed": True}, "to": "sample"}
    if retry:
        record["resumed_from"] = worktree.name
    folder = hub.runs / rid
    folder.mkdir(parents=True)
    (folder / "run.json").write_text(json.dumps(record), encoding="utf-8")
    (folder / "undo.json").write_text(json.dumps({"head": base, "base": base, "untracked": []}), encoding="utf-8")
    queue.update(project, item, status="done", run=rid, worktree=str(worktree), branch=branch)
    return rid


def checked_items(rows, expected):
    """Validate cardinality before indexing, since duplicate rows would hide one another."""
    require(isinstance(rows, list) and len(rows) == len(expected)
            and all(isinstance(r, dict) and r.get("id") in expected for r in rows)
            and {r["id"]: r.get("run") for r in rows} == expected, "unexpected queue items or runs")
    return {r["id"]: r for r in rows}


def passed(check):
    return check.get("passed") is True and type(check.get("exit", 0)) is int and check.get("exit", 0) == 0


def verify_failure(row):
    failed = row.get("check") or {}
    require(failed.get("passed", False) is False and not row.get("rollback_error")
            and type(failed.get("exit")) is int and failed["exit"] == 1
            and (failed.get("tail") or "").strip() == "expected USD, got EUR", "unexpected cause of rollback")


def verify_acceptance(reply, accepted, head, rolled_back=None):
    """The CLI omits empty lists. No other piece or failure belongs in this sample."""
    applied = reply.get("accepted") or []
    undone = reply.get("rolled_back", [])
    failures = ("refused", "failed", "conflict", "rollback_failed", "dirty_after")
    require(all(reply.get(key, []) == [] for key in failures)
            and [(r["id"], r["run"]) for r in applied] == [accepted]
            and applied[0]["head"] == head and passed(applied[0]["check"])
            and [(r["id"], r["run"]) for r in undone] == ([rolled_back] if rolled_back else []),
            "unexpected acceptance result")
    if rolled_back:
        verify_failure(undone[0])


def verify_rollback(rows, a, b, tip):
    """A startup error or any other failing check is not the intended demonstration."""
    require([(r["id"], r["result"]) for r in rows] == [(a, "merged"), (b, "rolled_back")]
            and passed(rows[0]["check"]) and rows[0]["head"] == tip, "unexpected merge receipts")
    verify_failure(rows[1])


def verify_shop(root):
    require(git(root, "show", "HEAD:currency.txt") == "USD" and not (root / "price.txt").exists()
            and not git(root, "status", "--porcelain"), "the rollback left the wrong files or a dirty working tree")


def verify_final(hub, root, parts, fixed, tip, rows):
    from ccx import ledger

    (a, ra, _), (b, rb, _) = parts
    final = checked_items(cli(root, "ls", "--long")["items"], {a: ra, b: fixed})
    events = [r for r in ledger.rows(hub) if r.get("type") == "q_accept"]
    head = git(root, "rev-parse", "HEAD")
    require(len(events) == 3 and events[:2] == rows and events[-1]["id"] == b and events[-1]["result"] == "merged"
            and events[-1]["head"] == head and passed(events[-1]["check"])
            and [e["run_id"] for e in events] == [ra, rb, fixed]
            and final[a]["merged"] == tip and final[b]["merged"] == head
            and all(row.get("verdict") is True and row["status"] == "done" for row in final.values())
            and git(root, "rev-parse", "HEAD^1") == tip and ledger.load_run(hub, fixed)["resumed_from"] == rb
            and all(ledger.load_run(hub, r)["verdict"]["ok"] is True for r in (ra, fixed))
            and ledger.load_run(hub, rb).get("verdict") is None, "decision history does not match Git")
    require(git(root, "show", "HEAD:price.txt") == "5 USD" and git(root, "show", "HEAD:currency.txt") == "USD"
            and not git(root, "status", "--porcelain"),
            "the final price or working tree is wrong")
    run(root, *PYTHON, "check.py")


def demo(base):
    from ccx import config, ledger, project, queue, workspace

    root = base / "shop"
    root.mkdir()
    git(root, "init", "-q", "--template=", "-b", "sample")
    (root / ".ccx").mkdir()
    (root / ".ccx" / "context.md").write_text("Offline demo\n", encoding="utf-8")
    (root / ".gitignore").write_text(".ccx/\n", encoding="utf-8")
    (root / "check.py").write_text(CONTRACT, encoding="utf-8")
    git(root, "add", "--", ".gitignore", "check.py")
    git(root, "commit", "-qm", "check the shop currency and price")
    hub = config.paths()
    require(hub.hub.resolve() == base / "hub" and project.find_root(root) == root, "unexpected project or hub")
    print("Two scripted workers | real Git and ccx | no model calls")
    parts = []
    for title, value in (("currency", "USD"), ("price", "5 EUR")):
        qid = queue.add(root, title, title)["id"]
        work = workspace.make_worktree(root, f"sample-{qid}", base="head")
        require(work.resolve().is_relative_to(base), "unexpected worktree location")
        rid = publish(hub, root, work, qid, title + ".txt", value)
        parts.append((qid, rid, work))
        print(f"CHECK     {qid}   {title} = {value} passed check.py in its own worktree")
    (a, ra, first_work), (b, rb, second_work) = parts
    require(first_work != second_work
            and git(first_work, "rev-parse", "HEAD^") == git(second_work, "rev-parse", "HEAD^"),
            "the workers must start from the same commit in different worktrees")
    first = cli(root, "accept", a, b, "--check", CHECK, code=2)
    tip = git(root, "rev-parse", "HEAD")
    verify_acceptance(first, (a, ra), tip, (b, rb))
    verify_shop(root)
    print(f"MERGE     {a}   currency kept at Git commit {tip[:8]}")
    rows = [r for r in ledger.rows(hub) if r.get("type") == "q_accept"]
    verify_rollback(rows, a, b, tip)
    print(f"ROLLBACK  {b}   joint check in ccx: {rows[-1]['check']['tail'].strip()}")
    items = checked_items(cli(root, "ls", "--long")["items"], {a: ra, b: rb})
    require(items[a]["merged"] == tip and items[a].get("verdict") is True
            and Path(items[b]["worktree"]) == second_work and not items[b].get("merged")
            and items[b].get("verdict") is None and ledger.load_run(hub, rb).get("verdict") is None,
            "the reopened queue does not match the rollback")
    print(f"REOPEN    {b}   still waiting in ccx q ls")
    fixed = publish(hub, root, second_work, b, "price.txt", "5 USD", retry=True)
    retry = cli(root, "accept", b, "--check", CHECK)
    verify_acceptance(retry, (b, fixed), git(root, "rev-parse", "HEAD"))
    print(f"RETRY     {b}   price = 5 USD, joint check passed on ccx q accept")
    verify_final(hub, root, parts, fixed, tip, rows)


if __name__ == "__main__":
    try:
        with tempfile.TemporaryDirectory(prefix="ccx-") as tmp:
            path = Path(tmp).resolve()
            isolate(path)
            if not shutil.which("git"):
                sys.exit("Git is required. No demo was run.")
            demo(path)
    except (OSError, RuntimeError, ValueError, KeyError, subprocess.TimeoutExpired) as exc:
        sys.exit(f"STOP  {exc}")
    print("PASS      2 accepted, one rollback. The first merge stayed in place.")
