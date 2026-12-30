"""#1358 / roadmap 1.3, PR 2: the command line's yes becomes a one-use grant (ccx/grants.py).

`--approved` and a `--proposal` the person said yes to keep working as before, but each dispatch that passes the
autonomy gate on them now drafts, records and uses one `cli_dispatch` grant in the ledger. `--grant <id>` passes
with a grant issued elsewhere: only for the same project, executor and command, once, never falling back to
`--approved`. Real ccx in a subprocess, fake agents; no Windows Hello prompt, no credential (the verifier is a fake
with a fixed name)."""
import json
import sys
import time
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pytest  # noqa: E402
from test_ccx import read_fake_calls  # noqa: E402
from test_projects import run_ccx, run_env  # noqa: E402

from ccx import cli, grants, queue as wq  # noqa: E402
from ccx.commands.delegation import dispatch_op  # noqa: E402
from ccx.config import paths  # noqa: E402
from ccx.settings import set_setting  # noqa: E402

RUN = ("run", "--from", "claude", "--to", "codex", "--tier", "T1", "--review", "off", "--mode", "read")
TASK = "explain a.py"


class Verifier:
    name = "test:fake-person-check"

    def __call__(self, summary: str) -> str:
        return grants.VERIFIED


def calls(tmp_path):
    return read_fake_calls(tmp_path / "calls.jsonl")


def test_calls_retries_a_busy_log_but_reports_a_persistent_lock(tmp_path):
    (tmp_path / "calls.jsonl").touch()
    with patch.object(Path, "read_text", side_effect=[PermissionError, '{}\n']):
        assert calls(tmp_path) == [{}]
    with patch.object(Path, "read_text", side_effect=PermissionError), patch.object(time, "sleep"):
        with pytest.raises(PermissionError):
            calls(tmp_path)


def work(tmp_path):
    d = tmp_path / "work"
    d.mkdir()
    return d


def l0():
    set_setting(paths(), "autonomy.level", "L0")


def rows():
    path = grants.ledger_path(paths())
    return grants.read_rows(path) if path.exists() else {}


def dispatch_rows():
    return {k: v for k, v in rows().items() if v["op"]["kind"] == "cli_dispatch"}


def queue_one(env, d, title="rename foo"):
    code, out = run_ccx(env, "q", "add", title, "--brief", "rename foo to bar in a.py", "--to", "codex",
                        "--mode", "read", "--minutes", "5", "--cwd", str(d))
    assert code == 0, out


def run_approved(env, d, *extra, task=TASK):
    code, out = run_ccx(env, *RUN, "--approved", "--cwd", str(d), *extra, task)
    assert code == 0 and out.get("delegated") is not False, out
    return out


def op_of_run(tmp_path, env, d, task=TASK):
    """The op a plain `ccx run` writes for this command: taken from the ledger, never rebuilt by the test."""
    before = set(dispatch_rows())
    run_approved(env, d, task=task)
    new = [v for k, v in dispatch_rows().items() if k not in before]
    assert len(new) == 1, new
    return new[0]["op"]


def issue(op, strength="recorded", ttl_s=900, **change):
    g = grants.cli_guard(paths())
    o = {**op, **change}
    d = g.draft(kind=o["kind"], project=o["project"], executor=o["executor"], payload=o["payload"],
                strength=strength, ttl_s=ttl_s)
    if strength == "recorded":
        g.record(d["id"], "test:issued")
    else:
        g.approve(d["id"], Verifier())
    return d["id"]


def refused(out, code=None):
    assert out.get("delegated") is False and isinstance(out.get("grant"), dict), out
    assert isinstance(out["grant"].get("refused"), str) and out["grant"]["refused"], out
    if code is not None:
        assert out["grant"]["refused"] == code, out


# ---- --approved and --proposal: still pass, now each pass is one recorded grant ----

def test_approved_run_writes_one_recorded_grant_used_once(tmp_path):
    l0()
    env, d = run_env(tmp_path), work(tmp_path)
    run_approved(env, d)
    assert len(calls(tmp_path)) == 1
    got = list(dispatch_rows().values())
    assert len(got) == 1, got
    g = got[0]
    assert g["state"] == "done" and g["strength"] == "recorded", g
    assert g["source"] == "recorded:flag:--approved", g
    assert isinstance(g["op"]["project"], str) and g["op"]["project"], g
    assert "codex" in g["op"]["executor"], g
    left = g["until_wall"] - time.time()
    assert 600 < left <= 900, left                          # default 15 minutes, used at once


def test_each_approved_run_is_its_own_grant_with_the_same_op(tmp_path):
    l0()
    env, d = run_env(tmp_path), work(tmp_path)
    run_approved(env, d)
    run_approved(env, d)
    got = list(dispatch_rows().values())
    assert len(got) == 2 and got[0]["id"] != got[1]["id"], got
    assert all(g["state"] == "done" for g in got), got
    assert got[0]["op"] == got[1]["op"], got                # the same command reproduces the same op
    assert len(calls(tmp_path)) == 2


def test_the_op_binds_the_command(tmp_path):
    l0()
    env, d = run_env(tmp_path), work(tmp_path)
    a = op_of_run(tmp_path, env, d)
    b = op_of_run(tmp_path, env, d, task="explain b.py")
    other = tmp_path / "other"
    other.mkdir()
    c = op_of_run(tmp_path, env, other)
    assert a != b and a != c, (a, b, c)


def test_approved_q_run_writes_one_recorded_grant(tmp_path):
    l0()
    env, d = run_env(tmp_path), work(tmp_path)
    queue_one(env, d)
    code, out = run_ccx(env, "q", "run", "--max", "1", "--from", "claude", "--approved", "--cwd", str(d))
    assert code == 0 and out.get("delegated") is not False and len(calls(tmp_path)) == 1, out
    got = list(dispatch_rows().values())
    assert len(got) == 1 and got[0]["state"] == "done", got
    assert got[0]["source"] == "recorded:flag:--approved", got


def test_proposal_yes_writes_a_recorded_grant_naming_it(tmp_path):
    l0()
    env, d = run_env(tmp_path), work(tmp_path)
    code, prop = run_ccx(env, "propose", "--b", "4", "--kind", "code", "--to", "codex", "--lead", "claude:opus:high",
                         "--lead-ctx", "300000", "--cwd", str(d), "add a parser")
    assert code == 0 and prop["proposal"].startswith("p"), prop
    code, out = run_ccx(env, "run", "--from", "claude", "--to", "codex", "--b", "4", "--kind", "code",
                        "--review", "off", "--mode", "read", "--proposal", prop["proposal"], "--cwd", str(d),
                        "add a parser")
    assert code == 0 and out.get("delegated") is not False and len(calls(tmp_path)) == 1, out
    got = list(dispatch_rows().values())
    assert len(got) == 1 and got[0]["state"] == "done", got
    assert got[0]["source"] == f"recorded:proposal:{prop['proposal']}", got


def test_approved_writes_no_grant_where_no_gate_applies(tmp_path):
    env, d = run_env(tmp_path), work(tmp_path)              # default L1, read mode: no gate, as before
    run_approved(env, d)
    assert len(calls(tmp_path)) == 1 and not dispatch_rows()


# ---- --grant <id> ----

@pytest.mark.parametrize("strength", ["recorded", "verified"])
def test_grant_passes_the_gate_once(tmp_path, strength):
    l0()
    env, d = run_env(tmp_path), work(tmp_path)
    gid = issue(op_of_run(tmp_path, env, d), strength=strength)
    code, out = run_ccx(env, *RUN, "--grant", gid, "--cwd", str(d), TASK)
    assert code == 0 and out.get("delegated") is not False, out
    assert len(calls(tmp_path)) == 2 and rows()[gid]["state"] == "done"
    code, out = run_ccx(env, *RUN, "--grant", gid, "--cwd", str(d), TASK)
    assert code == 0
    refused(out, "used")
    assert len(calls(tmp_path)) == 2


def test_grant_is_used_even_where_no_gate_applies(tmp_path):
    l0()
    env, d = run_env(tmp_path), work(tmp_path)
    gid = issue(op_of_run(tmp_path, env, d))
    set_setting(paths(), "autonomy.level", "L1")             # read mode at L1: no gate; the flag is still checked
    code, out = run_ccx(env, *RUN, "--grant", gid, "--cwd", str(d), TASK)
    assert code == 0 and out.get("delegated") is not False and rows()[gid]["state"] == "done", out
    code, out = run_ccx(env, *RUN, "--grant", gid, "--cwd", str(d), TASK)
    refused(out, "used")
    assert len(calls(tmp_path)) == 2


@pytest.mark.parametrize("extra", [("--approved",), ()])
def test_an_unknown_grant_never_falls_back_to_approved(tmp_path, extra):    # case 31, `run`
    l0()
    env, d = run_env(tmp_path), work(tmp_path)
    code, out = run_ccx(env, *RUN, "--grant", "no-such-grant", *extra, "--cwd", str(d), TASK)
    assert code == 0
    refused(out, "no_such_grant")
    assert not calls(tmp_path) and not dispatch_rows()


def test_a_used_grant_never_falls_back_to_a_proposal(tmp_path):           # case 31, `--proposal`
    l0()
    env, d = run_env(tmp_path), work(tmp_path)
    gid = issue(op_of_run(tmp_path, env, d))
    run_ccx(env, *RUN, "--grant", gid, "--cwd", str(d), TASK)
    code, prop = run_ccx(env, "propose", "--b", "4", "--kind", "code", "--to", "codex", "--lead", "claude:opus:high",
                         "--lead-ctx", "300000", "--cwd", str(d), TASK)
    assert code == 0, prop
    before = len(dispatch_rows())
    code, out = run_ccx(env, *RUN, "--grant", gid, "--proposal", prop["proposal"], "--cwd", str(d), TASK)
    refused(out, "used")
    assert len(calls(tmp_path)) == 2 and len(dispatch_rows()) == before


@pytest.mark.parametrize("cmd", ["run", "resume"])
def test_an_unknown_grant_never_falls_back_to_approved_in_the_queue(tmp_path, cmd):   # case 31, `q run/resume`
    l0()
    env, d = run_env(tmp_path), work(tmp_path)
    queue_one(env, d)
    code, out = run_ccx(env, "q", cmd, "--max", "1", "--from", "claude", "--grant", "no-such-grant", "--approved",
                        "--cwd", str(d))
    assert code == 0
    refused(out, "no_such_grant")
    assert not calls(tmp_path) and not dispatch_rows()


@pytest.mark.parametrize("change", [
    {"project": "/somewhere/else"},
    {"executor": "claude"},
    {"payload": {"other": "command"}},
])
def test_a_grant_for_another_project_executor_or_command_is_refused(tmp_path, change):   # case 33
    l0()
    env, d = run_env(tmp_path), work(tmp_path)
    gid = issue(op_of_run(tmp_path, env, d), **change)
    code, out = run_ccx(env, *RUN, "--grant", gid, "--cwd", str(d), TASK)
    assert code == 0
    refused(out, "mismatch")
    assert len(calls(tmp_path)) == 1
    assert rows()[gid]["state"] == "approved"               # not this command's grant: left for its own command


def test_a_grant_for_another_task_text_is_refused(tmp_path):              # case 33, same folder, other brief
    l0()
    env, d = run_env(tmp_path), work(tmp_path)
    gid = issue(op_of_run(tmp_path, env, d))
    code, out = run_ccx(env, *RUN, "--grant", gid, "--cwd", str(d), "explain b.py and then delete it")
    refused(out, "mismatch")
    assert len(calls(tmp_path)) == 1


def test_a_run_grant_does_not_pass_a_queue_run(tmp_path):                # case 33, another command
    l0()
    env, d = run_env(tmp_path), work(tmp_path)
    gid = issue(op_of_run(tmp_path, env, d))
    queue_one(env, d)
    code, out = run_ccx(env, "q", "run", "--max", "1", "--from", "claude", "--grant", gid, "--cwd", str(d))
    refused(out, "mismatch")
    assert len(calls(tmp_path)) == 1 and rows()[gid]["state"] == "approved"


@pytest.mark.parametrize("amount", [[], ["--max-usd", "2"]])
def test_a_queue_grant_is_for_the_amount_it_was_given_for(tmp_path, amount):
    l0()
    env, d = run_env(tmp_path), work(tmp_path)
    queue_one(env, d)
    line = ["q", "run", "--max", "1", "--from", "claude"]
    a = cli.parse([*line, *amount, "--cwd", str(d)])
    gid = issue(dispatch_op(a, d))
    code, out = run_ccx(env, *line, "--max-usd", "900", "--grant", gid, "--cwd", str(d))
    refused(out, "mismatch")
    assert calls(tmp_path) == [] and rows()[gid]["state"] == "approved"
    code, out = run_ccx(env, *line, *amount, "--grant", gid, "--cwd", str(d))
    assert len(calls(tmp_path)) == 1, out


def test_an_expired_grant_is_refused(tmp_path):
    l0()
    env, d = run_env(tmp_path), work(tmp_path)
    gid = issue(op_of_run(tmp_path, env, d), ttl_s=1)
    time.sleep(1.5)
    code, out = run_ccx(env, *RUN, "--grant", gid, "--cwd", str(d), TASK)
    refused(out, "expired")
    assert len(calls(tmp_path)) == 1


def test_dry_run_does_not_use_a_grant(tmp_path):
    l0()
    env, d = run_env(tmp_path), work(tmp_path)
    gid = issue(op_of_run(tmp_path, env, d))
    code, out = run_ccx(env, *RUN, "--grant", gid, "--dry-run", "--cwd", str(d), TASK)
    assert code == 0 and rows()[gid]["state"] == "approved", out
    assert len(calls(tmp_path)) == 1


# ---- the background child, the lock, a damaged ledger ----

def test_bg_run_uses_exactly_one_grant(tmp_path):
    l0()
    env, d = run_env(tmp_path), work(tmp_path)
    code, out = run_ccx(env, *RUN, "--approved", "--bg", "--wait", "120", "--cwd", str(d), TASK)
    assert code == 0 and out.get("delegated") is not False, out
    got = list(dispatch_rows().values())
    assert len(got) == 1 and got[0]["state"] == "done", got
    assert len(calls(tmp_path)) == 1


def test_bg_run_with_a_grant_uses_it_once(tmp_path):
    l0()
    env, d = run_env(tmp_path), work(tmp_path)
    gid = issue(op_of_run(tmp_path, env, d))
    code, out = run_ccx(env, *RUN, "--grant", gid, "--bg", "--wait", "120", "--cwd", str(d), TASK)
    assert code == 0 and out.get("delegated") is not False, out
    assert rows()[gid]["state"] == "done" and len(calls(tmp_path)) == 2
    code, out = run_ccx(env, *RUN, "--grant", gid, "--bg", "--wait", "120", "--cwd", str(d), TASK)
    refused(out, "used")                                    # refused in the foreground, nothing started
    assert len(calls(tmp_path)) == 2


def test_a_held_ledger_lock_refuses_approved(tmp_path):
    l0()
    env, d = run_env(tmp_path), work(tmp_path)
    path = grants.ledger_path(paths())
    path.parent.mkdir(parents=True, exist_ok=True)
    with grants.ledger_lock(path):
        code, out = run_ccx(env, *RUN, "--approved", "--cwd", str(d), TASK)
    refused(out, "lock")
    assert not calls(tmp_path)


def test_a_damaged_ledger_refuses_approved(tmp_path):
    l0()
    env, d = run_env(tmp_path), work(tmp_path)
    path = grants.ledger_path(paths())
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"id": "x", "state": "done"}\nnot json\n', encoding="utf-8", newline="")
    code, out = run_ccx(env, *RUN, "--approved", "--cwd", str(d), TASK)
    refused(out)
    assert not calls(tmp_path)


def test_help_names_grant(tmp_path):
    env = run_env(tmp_path)
    import subprocess
    repo = Path(__file__).resolve().parents[1]
    for args in (("run", "-h"), ("q", "run", "-h"), ("q", "resume", "-h")):
        r = subprocess.run([sys.executable, str(repo / "ccx.py"), *args], capture_output=True, text=True,
                           encoding="utf-8", env=env)
        assert r.returncode == 0 and "--grant" in r.stdout, (args, r.stdout[-400:])


# ---- review of #1378 ----

def refusal_events():
    from ccx import ledger
    return [r for r in ledger.rows(paths()) if r.get("type") == "grant_refused"]


def test_a_refusal_is_written_down_as_an_event(tmp_path):            # design section 6: the reason in a ledger
    l0()
    env, d = run_env(tmp_path), work(tmp_path)
    gid = issue(op_of_run(tmp_path, env, d), project="/somewhere/else")
    code, out = run_ccx(env, *RUN, "--grant", gid, "--cwd", str(d), TASK)
    refused(out, "mismatch")
    code, out = run_ccx(env, *RUN, "--grant", "no-such-grant", "--approved", "--cwd", str(d), TASK)
    refused(out, "no_such_grant")
    got = [(e.get("grant"), e.get("refused")) for e in refusal_events()]
    assert (gid, "mismatch") in got and ("no-such-grant", "no_such_grant") in got, got
    assert all(isinstance(e.get("ts"), (int, float)) for e in refusal_events())


def test_the_op_of_a_registered_project_does_not_depend_on_its_level(tmp_path):
    from test_projects import catalog
    from ccx import autonomy
    set_setting(paths(), "autonomy.level", "L2")
    catalog(tmp_path)
    d = tmp_path / "ws" / "group" / "desk-pet"
    autonomy.set_level(paths(), "L0", "desk-pet")
    env = run_env(tmp_path)
    op = op_of_run(tmp_path, env, d)                         # at L0: a gate, a recorded grant
    autonomy.set_level(paths(), "L2", "desk-pet")            # no gate now; the same command
    gid = issue(op)
    code, out = run_ccx(env, *RUN, "--grant", gid, "--cwd", str(d), TASK)
    assert code == 0 and out.get("delegated") is not False and rows()[gid]["state"] == "done", out


def test_a_grant_is_not_used_by_a_command_refused_before_it_starts(tmp_path):   # --fork from the wrong side
    import subprocess
    l0()
    env, d = run_env(tmp_path), work(tmp_path)
    op = op_of_run(tmp_path, env, d)
    gid = issue(op, payload={**op["payload"], "fork": True})
    repo = Path(__file__).resolve().parents[1]
    r = subprocess.run([sys.executable, str(repo / "ccx.py"), *RUN, "--fork", "--grant", gid, "--cwd", str(d), TASK],
                       capture_output=True, text=True, encoding="utf-8", env=env)
    assert "--fork" in r.stdout + r.stderr, r.stdout + r.stderr
    assert rows()[gid]["state"] == "approved" and len(calls(tmp_path)) == 1


def batch_ended_since(d, t):
    """The queue's last batch ended after time t: `q run` writes last-run.json once it has released the runner."""
    try:
        return json.loads((wq.qdir(d) / "last-run.json").read_text(encoding="utf-8"))["ended"] >= t
    except (OSError, ValueError, KeyError):
        return False


def bg_log_tail(d):
    logs = sorted(wq.qdir(d).glob("run-bg-*.log"))
    return logs[-1].read_text(encoding="utf-8", errors="replace")[-2000:] if logs else "no background log"


def wait_for(cond, seconds=90):
    end = time.time() + seconds
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.5)
    return cond()


def test_q_run_bg_with_approved_uses_one_grant(tmp_path):
    l0()
    env, d = run_env(tmp_path), work(tmp_path)
    queue_one(env, d)
    code, out = run_ccx(env, "q", "run", "--max", "1", "--from", "claude", "--approved", "--bg", "--cwd", str(d))
    assert code == 0, out
    assert wait_for(lambda: len(calls(tmp_path)) == 1 and any(g["state"] == "done" for g in dispatch_rows().values()))
    time.sleep(2)                                            # a second grant, if any, would show by now
    got = list(dispatch_rows().values())
    assert len(got) == 1 and got[0]["state"] == "done" and len(calls(tmp_path)) == 1, got


def test_q_run_bg_with_a_grant_uses_it_once(tmp_path):
    l0()
    env, d = run_env(tmp_path), work(tmp_path)
    queue_one(env, d)
    code, out = run_ccx(env, "q", "run", "--max", "1", "--from", "claude", "--approved", "--cwd", str(d))
    assert code == 0 and len(calls(tmp_path)) == 1, out
    op = list(dispatch_rows().values())[0]["op"]
    gid = issue(op)
    queue_one(env, d, title="rename baz")
    started = time.time()
    code, out = run_ccx(env, "q", "run", "--max", "1", "--from", "claude", "--grant", gid, "--bg", "--cwd", str(d))
    assert code == 0, out
    assert wait_for(lambda: rows()[gid]["state"] == "done" and len(calls(tmp_path)) == 2)
    # #1506: a batch runs every ready piece until none is left, so a piece queued while it still runs joins it
    # (a recorded grant binds the command, not the pieces). Queue the next one only after that batch has ended.
    assert wait_for(lambda: batch_ended_since(d, started)), bg_log_tail(d)
    queue_one(env, d, title="rename qux")
    code, out = run_ccx(env, "q", "run", "--max", "1", "--from", "claude", "--grant", gid, "--bg", "--cwd", str(d))
    refused(out, "used")                                     # refused in the foreground, nothing started
    time.sleep(2)
    assert len(calls(tmp_path)) == 2
