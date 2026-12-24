"""#1358 / roadmap 1.3: one grant runs one action, once (ccx/grants.py).

Every case counts how many times the fake executor ran. Nothing here shows a real Windows Hello prompt or registers a
credential: the verifier is a fake with a fixed name, the executor only counts. Two cases start real separate
processes (python -c), released together through a start file."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest

from ccx import grants
from ccx.grants import VERIFIED, Clock, Guard, Kind, Refused

REPO = Path(__file__).resolve().parents[1]
OP = dict(kind="merge", project="/repo/demo", executor="codex:run-7", payload={"argv": ["ccx", "q", "accept", "7"]})
KINDS = ("merge", "spend", "budget_up", "cli_dispatch", "say")


def reader(state_file: Path):
    def read(op: dict) -> dict:
        return json.loads(state_file.read_text(encoding="utf-8")).get(op["kind"], {})
    return read


def hello(answer):
    """A fake verifier with a fixed name. The guard records that name as the source; nothing in the module
    stops in-process code from passing another verifier (outside the threat model, see docs/grants.md)."""
    def ask(summary):
        return answer(summary) if callable(answer) else answer
    ask.name = "hello:uvc(fake)"
    return ask


class FakeClock:
    def __init__(self):
        self.w, self.m = 1_000_000.0, 50.0

    def clock(self) -> Clock:
        return Clock(wall=lambda: self.w, mono=lambda: self.m)


class World:
    def __init__(self, tmp: Path):
        self.dir = tmp
        self.ledger = tmp / "grants.jsonl"
        self.state = tmp / "state.json"
        self.set_target(merge={"head": "abc123", "card_rev": 2}, budget_up={"current": 10},
                        cli_dispatch={"head": "abc123"}, spend={"head": "abc123"}, say={"thread": 4})
        self.fc = FakeClock()
        self.runs = 0
        self.execute = self.run_once
        self.g = self.guard(self.fc.clock())

    def guard(self, clock=None, **kw) -> Guard:
        kinds = {k: Kind(read_target=reader(self.state), execute=lambda payload: self.execute(payload)) for k in KINDS}
        return Guard(self.ledger, kinds, clock, **kw)

    def set_target(self, **kinds):
        cur = json.loads(self.state.read_text(encoding="utf-8")) if self.state.exists() else {}
        cur.update(kinds)
        self.state.write_text(json.dumps(cur), encoding="utf-8")

    def run_once(self, payload):
        self.runs += 1
        return {"run_id": f"r{self.runs}", "argv": payload.get("argv")}

    def drafted(self, strength="verified", g=None, **over):
        return (g or self.g).draft(**{**OP, **over}, strength=strength)["id"]

    def approved(self, g=None, **over):
        gid = self.drafted(g=g, **over)
        (g or self.g).approve(gid, hello(VERIFIED))
        return gid

    def rows(self) -> dict:
        return grants.read_rows(self.ledger)


@pytest.fixture
def w(tmp_path):
    return World(tmp_path)


def refused(code, fn, *a, **kw):
    with pytest.raises(Refused) as e:
        fn(*a, **kw)
    assert e.value.code == code, (e.value.code, e.value.info)
    return e.value


CHILD = textwrap.dedent("""
    import json, os, sys, time
    from pathlib import Path
    sys.path.insert(0, sys.argv[1])
    from ccx.grants import Guard, Kind, Refused
    ledger, state, gid, count, ready, go, out = sys.argv[2:9]

    def read(op):
        return json.loads(Path(state).read_text(encoding="utf-8")).get(op["kind"], {})

    def execute(payload):
        with open(count, "a", encoding="utf-8") as f:
            f.write("ran\\n")
        time.sleep(0.05)
        return {"pid": os.getpid()}

    g = Guard(Path(ledger), {"merge": Kind(read_target=read, execute=execute)})
    Path(ready).write_text("ready", encoding="utf-8")
    end = time.monotonic() + 30
    while not os.path.exists(go) and time.monotonic() < end:
        time.sleep(0.005)
    try:
        g.consume(gid)
        res = "done"
    except Refused as e:
        res = e.code
    Path(out).write_text(res, encoding="utf-8")
""")


def processes(w: World, gid: str, n: int):
    count, go = w.dir / "count.txt", w.dir / "go"
    ps = [subprocess.Popen([sys.executable, "-c", CHILD, str(REPO), str(w.ledger), str(w.state), gid, str(count),
                            str(w.dir / f"ready{i}"), str(go), str(w.dir / f"out{i}")]) for i in range(n)]
    end = time.monotonic() + 60
    while not all((w.dir / f"ready{i}").exists() for i in range(n)) and time.monotonic() < end:
        time.sleep(0.01)
    go.write_text("go", encoding="utf-8")
    codes = [p.wait(60) for p in ps]
    assert codes == [0] * n
    results = [(w.dir / f"out{i}").read_text(encoding="utf-8") for i in range(n)]
    ran = count.read_text(encoding="utf-8").count("ran") if count.exists() else 0
    return results, ran


# ---------------------------------------------------------------------- exactly once
def test_confirm_once_runs_once(w):
    gid = w.approved()
    out = w.g.consume(gid)
    assert out["receipt"]["argv"] == OP["payload"]["argv"]            # the frozen payload
    refused("used", w.g.consume, gid)
    assert w.runs == 1


def test_source_is_written_by_the_guard(w):
    gid = w.approved()
    assert w.rows()[gid]["source"] == "hello:uvc(fake)"
    gid2 = w.drafted(strength="recorded", kind="cli_dispatch")
    w.g.record(gid2, "flag:--approved")
    assert w.rows()[gid2]["source"] == "recorded:flag:--approved"


def test_summary_names_kind_project_executor_payload_and_target(w):
    d = w.g.draft(**OP, strength="verified")
    for part in ("merge", "/repo/demo", "codex:run-7", "accept", "abc123"):
        assert part in d["summary"]


def test_twenty_parallel_clicks_run_once(w):
    gid = w.approved()
    codes = []

    def slow(payload):
        time.sleep(0.05)
        return w.run_once(payload)

    w.execute = slow

    def click():
        try:
            w.g.consume(gid)
            codes.append("done")
        except Refused as e:
            codes.append(e.code)

    ts = [threading.Thread(target=click) for _ in range(20)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert w.runs == 1
    assert codes.count("done") == 1
    assert codes.count("used") + codes.count("lock") == 19


def test_four_separate_processes_run_once(w):
    gid = w.approved(g=w.guard())                    # other processes use the real clocks
    results, ran = processes(w, gid, 4)
    assert ran == 1
    assert results.count("done") == 1
    assert all(r in ("done", "used", "lock") for r in results), results


def test_draft_in_one_process_consume_in_another(w):
    gid = w.approved(g=w.guard())
    assert processes(w, gid, 1) == (["done"], 1)


# ---------------------------------------------------------------------- no or bad confirmation
def test_no_grant(w):
    refused("no_such_grant", w.g.consume, "made-up-id")
    assert w.runs == 0


def test_drafted_but_not_verified(w):
    gid = w.drafted()
    refused("not_approved", w.g.consume, gid)
    assert w.runs == 0


@pytest.mark.parametrize("answer", ["canceled", "retries_exhausted", "device_not_present", "not_configured_for_user",
                                    "disabled_by_policy", "device_busy", "", None, "Verified ", "VERIFIED"])
def test_verifier_answers_other_than_verified(w, answer):
    gid = w.drafted()
    refused("not_verified", w.g.approve, gid, hello(answer))
    refused("not_approved", w.g.consume, gid)
    assert w.runs == 0


def test_verifier_crash_refuses(w):
    gid = w.drafted()

    def boom(_):
        raise OSError("verifier missing")

    refused("not_verified", w.g.approve, gid, hello(boom))
    assert w.runs == 0


def test_second_approve_and_approve_while_verifying(w):
    gid = w.approved()
    refused("wrong_state", w.g.approve, gid, hello(VERIFIED))
    gid2 = w.drafted()

    def nested(_):              # a second approve arrives while the first prompt is still open
        refused("wrong_state", w.g.approve, gid2, hello(VERIFIED))
        return VERIFIED

    w.g.approve(gid2, hello(nested))


def test_recorded_grant_cannot_pass_a_verified_kind(w):
    gid = w.drafted(strength="recorded")
    refused("wrong_strength", w.g.approve, gid, hello(VERIFIED))     # cannot be upgraded
    w.g.record(gid, "flag:--approved")
    refused("too_weak", w.g.consume, gid)
    assert w.runs == 0


def test_recorded_grant_passes_cli_dispatch_once(w):
    gid = w.drafted(strength="recorded", kind="cli_dispatch")
    w.g.record(gid, "proposal:p-12")
    w.g.consume(gid)
    refused("used", w.g.consume, gid)
    assert w.runs == 1


def test_needs_table_marks_effect_kinds_verified():
    for k in ("spend", "write_mode", "merge", "accept", "verify", "undo", "budget_up", "say", "memory"):
        assert grants.NEEDS[k] == "verified"
    assert grants.NEEDS["cli_dispatch"] == "recorded"


# ---------------------------------------------------------------------- time
def test_expired_before_use(w):
    gid = w.approved()
    w.fc.w += grants.DEFAULT_TTL_S + 1
    w.fc.m += grants.DEFAULT_TTL_S + 1
    refused("expired", w.g.consume, gid)
    assert w.runs == 0


def test_expires_while_reading_the_target(w):
    gid = w.approved()
    plain = w.g.kinds["merge"].read_target

    def read_then_late(op):
        out = plain(op)
        w.fc.w += grants.DEFAULT_TTL_S + 1
        w.fc.m += grants.DEFAULT_TTL_S + 1
        return out

    w.g.kinds["merge"] = Kind(read_target=read_then_late, execute=w.g.kinds["merge"].execute)
    refused("expired", w.g.consume, gid)
    assert w.runs == 0


def test_late_verifier_answer(w):
    gid = w.drafted()

    def slow(_):
        w.fc.w += 200
        w.fc.m += 200
        return VERIFIED

    refused("expired", w.g.approve, gid, hello(slow))
    refused("not_approved", w.g.consume, gid)
    assert w.runs == 0


def test_expiry_takes_priority_over_a_failed_preview_recheck(w):
    gid = w.drafted()

    def unavailable():
        w.fc.w += grants.DEFAULT_TTL_S
        w.fc.m += grants.DEFAULT_TTL_S
        raise RuntimeError()

    refused("expired", w.g.approve, gid, hello(VERIFIED), still_current=unavailable)
    row = w.rows()[gid]
    assert (row["state"], row["why"]) == ("refused", "expired")
    refused("wrong_state", w.g.approve, gid, hello(VERIFIED))
    refused("not_approved", w.g.consume, gid)
    assert w.runs == 0


def test_clock_jump_refuses(w):
    # only the two clocks disagreeing is simulated; a real sleep/resume is not tested here
    gid = w.approved()
    w.fc.w -= 3600
    refused("clock_jump", w.g.consume, gid)
    assert w.runs == 0


# ---------------------------------------------------------------------- the target changed after the preview
@pytest.mark.parametrize("change", [{"head": "def456", "card_rev": 2}, {"head": "abc123", "card_rev": 3}])
def test_target_moved(w, change):
    gid = w.approved()
    w.set_target(merge=change)
    refused("changed", w.g.consume, gid)
    assert w.runs == 0


def test_budget_lowered_by_someone_else_after_preview(w):
    gid = w.approved(kind="budget_up", payload={"to": 8})       # previewed against current = 10
    w.set_target(budget_up={"current": 5})                        # now "to 8" would be a raise
    refused("changed", w.g.consume, gid)
    assert w.runs == 0


def test_refused_grant_stays_refused(w):
    gid = w.approved()
    w.set_target(merge={"head": "zzz", "card_rev": 2})
    refused("changed", w.g.consume, gid)
    w.set_target(merge={"head": "abc123", "card_rev": 2})          # back to the old target
    refused("not_approved", w.g.consume, gid)
    assert w.runs == 0


# ---------------------------------------------------------------------- failures, locks and the ledger
def test_executor_raises_is_unknown_never_retried(w):
    gid = w.approved()

    def half(payload):
        w.runs += 1
        raise RuntimeError("network dropped after the push")

    w.execute = half
    refused("outcome_unknown", w.g.consume, gid)
    e = refused("used", w.g.consume, gid)
    assert e.info["state"] == "unknown"
    assert w.runs == 1


def test_died_mid_effect_stays_used(w):
    gid = w.approved()
    grants.append_row(w.ledger, {"id": gid, "state": "consuming", "pid": 999999})   # the owner died mid-effect
    e = refused("used", w.guard(w.fc.clock()).consume, gid)
    assert e.info["state"] == "consuming"
    assert w.runs == 0


def test_done_survives_a_new_guard(w):
    gid = w.approved()
    w.g.consume(gid)
    e = refused("used", w.guard(w.fc.clock()).consume, gid)
    assert e.info["receipt"]["run_id"] == "r1"
    assert w.runs == 1


def test_lock_busy_refuses(w):
    gid = w.approved()
    g = w.guard(w.fc.clock(), lock_wait=0.1)
    with grants.ledger_lock(w.ledger, wait=1.0):                    # someone else holds it
        refused("lock", g.consume, gid)
    assert w.runs == 0
    g.consume(gid)                                                   # free again: still usable once
    assert w.runs == 1


def test_unlockable_refuses(w, monkeypatch):
    gid = w.approved()

    def cannot(*a, **kw):
        raise grants.oslock.Unlockable("file system refuses locks")

    monkeypatch.setattr(grants.oslock, "take", cannot)
    refused("lock", w.g.consume, gid)
    assert w.runs == 0


@pytest.mark.parametrize("bad", [b'{"id": "half-writ', b'{"id": "x", "state": "approved"}',
                                 b'{"id": 5, "state": "drafted"}', b'{"id": "y", "state": "drafted"}',
                                 b'{"id": "z", "state": "weird"}'])
def test_damaged_or_foreign_lines_refuse_everything(w, bad):
    gid = w.approved()
    with open(w.ledger, "ab") as f:
        f.write(bad + b"\n")
    refused("ledger_damaged", w.g.consume, gid)
    refused("ledger_damaged", w.g.draft, **OP, strength="verified")
    assert w.runs == 0


def cut_off(w, line: bytes) -> bytes:
    """What the ledger held before `line` was half written at its end."""
    before = w.ledger.read_bytes()
    w.ledger.write_bytes(before + line)
    return before


def test_a_last_line_without_its_newline_never_happened(w, capsys):
    other, gid = w.approved(), w.approved()
    whole = w.ledger.read_bytes()
    w.ledger.write_bytes(whole.rstrip(b"\n"))                     # whole JSON, but the write never finished
    refused("not_approved", w.g.consume, gid)                     # the grant it was about has to be asked for again
    assert "was cut off" in capsys.readouterr().err
    assert (w.dir / "grants-cut-off.jsonl").read_bytes() == whole.splitlines(keepends=True)[-1]
    assert w.g.consume(other)["state"] == "done" and w.runs == 1  # the grants before it still count
    assert w.g.consume(w.approved())["state"] == "done"           # and new ones work
    assert capsys.readouterr().err == "" and not list(w.dir.glob("*.tmp"))


@pytest.mark.parametrize("half", ['{"id": "%s", "pid": 12, "st', '{"id": "%s"', '{"id": "%.6s',
                                  '{"at": 100.5, "id": "%s", "state'])
def test_only_the_grant_a_cut_off_line_names_is_lost(w, half):
    other, gid = w.approved(), w.approved()
    cut_off(w, (half % gid).encode())
    refused("not_approved", w.g.consume, gid)
    assert w.rows()[gid]["why"] == "ledger_cut_off"
    assert w.g.consume(other)["state"] == "done"


@pytest.mark.parametrize("half", [b'{"i', b'{"id": "g', b"\x00\x00\x00", b'{"hash": "ab', b'{"id": "%s\x00\x00',
                                  b'{"id": "%s\x00", "op": {"id": "other"', b"\xe4\xb8"])
def test_a_cut_off_line_that_names_no_grant_refuses_every_open_one(w, half):
    used, open_ = w.approved(), w.approved()
    w.g.consume(used)
    cut_off(w, half.replace(b"%s", open_[:9].encode()))
    refused("not_approved", w.g.consume, open_)
    assert refused("used", w.g.consume, used).info["state"] == "done"      # a used one stays used
    assert w.g.consume(w.approved())["state"] == "done"


def test_a_cut_off_draft_of_a_new_grant_takes_none_with_it(w):
    gid = w.approved()
    row = {"hash": "0" * 64, "id": "gNEW", "op": {"payload": {"brief": '"id": "' + gid}}}
    before = cut_off(w, json.dumps(row)[:-9].encode())
    assert w.g.consume(gid)["state"] == "done"
    assert w.ledger.read_bytes().startswith(before)


def test_a_cut_off_last_line_after_a_damaged_one_refuses_everything(w):
    gid = w.approved()
    cut_off(w, b'{"id": "x"}\n{"id": "' + gid.encode())
    held = w.ledger.read_bytes()
    assert refused("ledger_damaged", w.g.consume, gid).info["line"] == 4
    assert w.ledger.read_bytes() == held and not (w.dir / "grants-cut-off.jsonl").exists()


def test_a_cut_off_line_that_cannot_be_set_aside_changes_nothing(w, monkeypatch):
    gid = w.approved()
    cut_off(w, b'{"id": "' + gid.encode())
    held = w.ledger.read_bytes()
    real = grants._add

    def no_room(path, data):
        if path.name.endswith(".tmp"):
            raise OSError(28, "No space left on device")
        real(path, data)
    with monkeypatch.context() as m:
        m.setattr(grants, "_add", no_room)
        with pytest.raises(OSError):
            w.g.consume(gid)
    assert w.ledger.read_bytes() == held and not (w.dir / "grants-cut-off.jsonl").exists()

    def full(tmp, dst):
        raise OSError(28, "No space left on device")
    with monkeypatch.context() as m:
        m.setattr(grants.logfile, "replace", full)
        with pytest.raises(OSError):
            w.g.consume(gid)
    assert w.ledger.read_bytes() == held and w.runs == 0 and not list(w.dir.glob("*.tmp"))
    refused("not_approved", w.g.consume, gid)


def test_doctor_names_a_damaged_line_and_what_was_set_aside(w):
    class P:
        state = w.dir
    assert grants.problem(P) == "" and not (w.dir / "grants.lock").exists()      # nothing made just by looking
    w.approved()
    assert grants.problem(P) == ""
    held = cut_off(w, b'{"id')
    assert grants.problem(P) == "" and w.ledger.read_bytes() == held + b'{"id'     # doctor only looks
    w.drafted()
    assert "grants-cut-off.jsonl" in grants.problem(P)
    cut_off(w, b"nonsense\n")
    assert "line 6 of" in grants.problem(P) and "every grant is refused" in grants.problem(P)


def test_same_id_drafted_twice_is_damage(w):
    gid = w.approved()
    first = next(line for line in w.ledger.read_text(encoding="utf-8").splitlines() if '"drafted"' in line)
    with open(w.ledger, "a", encoding="utf-8", newline="") as f:
        f.write(first + "\n")
    refused("ledger_damaged", w.g.consume, gid)
    assert w.runs == 0


def test_ledger_write_failure_before_effect_runs_nothing(w, monkeypatch):
    gid = w.approved()
    real = grants.append_row

    def fail_on_consuming(path, row):
        if row.get("state") == "consuming":
            raise OSError("disk full")
        real(path, row)

    monkeypatch.setattr(grants, "append_row", fail_on_consuming)
    with pytest.raises((OSError, Refused)):
        w.g.consume(gid)
    assert w.runs == 0


def test_ledger_write_failure_after_effect_stays_used(w, monkeypatch):
    gid = w.approved()
    real = grants.append_row

    def fail_on_done(path, row):
        if row.get("state") == "done":
            raise OSError("disk full")
        real(path, row)

    monkeypatch.setattr(grants, "append_row", fail_on_done)
    assert w.g.consume(gid)["state"] == "done_unrecorded"
    monkeypatch.setattr(grants, "append_row", real)
    refused("used", w.g.consume, gid)
    assert w.runs == 1


def test_two_identical_requests_need_two_grants(w):
    a, b = w.approved(), w.approved()
    w.g.consume(a)
    w.g.consume(b)
    refused("used", w.g.consume, a)
    assert w.runs == 2


def test_unknown_kind_refused_at_draft(w):
    refused("unknown_kind", w.g.draft, **{**OP, "kind": "pay"}, strength="verified")


def test_ids_are_long_and_random(w):
    ids = {w.drafted() for _ in range(50)}
    assert len(ids) == 50
    assert all(len(i) >= 20 for i in ids)


def test_ledger_path_is_in_the_hub_state(tmp_path):
    from ccx.config import Paths
    p = Paths(tmp_path / "hub")
    assert grants.ledger_path(p) == p.state / "grants.jsonl"


def test_module_uses_the_standard_library_only():
    src = (REPO / "ccx" / "grants.py").read_text(encoding="utf-8")
    allowed = {"__future__", "hashlib", "json", "os", "secrets", "time", "contextlib", "dataclasses", "pathlib",
               "typing", "threading", "errno", "re", "sys", "uuid"}
    import ast
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.Import):
            names = [a.name.split(".")[0] for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            names = [(node.module or "").split(".")[0]]
        else:
            continue
        assert all(n in allowed for n in names), names


def _drafted_row(w) -> dict:
    gid = w.drafted()
    return w.rows()[gid]


def _line(row: dict) -> bytes:
    return json.dumps(row).encode("utf-8")


@pytest.mark.parametrize("make", [
    lambda w: _line({"id": w.approved(), "state": "consuming", "hash": "forged"}),       # a later line changes a frozen field
    lambda w: _line({"id": w.drafted(), "state": "approved", "source": "x"}),             # verified skips verifying
    lambda w: _line({"id": w.drafted(strength="recorded"), "state": "approved"}),         # approved without a source
    lambda w: _line({**_drafted_row(w), "id": "inf", "until_wall": float("inf")}),        # a deadline that never ends
])
def test_lines_breaking_the_structure_rules_refuse_everything(w, make):
    line = make(w)
    with open(w.ledger, "ab") as f:
        f.write(line + b"\n")
    refused("ledger_damaged", w.g.draft, **OP, strength="verified")
    assert w.runs == 0


@pytest.mark.parametrize("ttl", [0, -1, grants.MAX_TTL_S + 1, 1.5, True])
def test_a_lifetime_outside_the_cap_is_refused(w, ttl):
    refused("bad_ttl", w.g.draft, **OP, strength="verified", ttl_s=ttl)
    assert not w.ledger.exists() or not w.rows()
