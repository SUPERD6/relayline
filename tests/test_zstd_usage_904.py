"""#904 step 2: `ccx report`, `ccx stats --summary`, the `ccx lead` list and `ccx trial report` count Codex's
compressed session files; nothing else decodes them; each file is decoded once (ccx/rolloutcache.py).

Most tests use a stand-in decoder (the "compressed" file holds plain JSON lines), so the wiring, the cache and the
switches are checked on every machine; one test runs the real commands with a real decoder and skips without one.
Everything is made up; the hub and the Codex folder are the temporary ones of tests/conftest.py."""
from __future__ import annotations

import io
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

from ccx import cli, context, jsonfile, ledger, report, rolloutcache, trial, usage, verdicts, zstdlines
from ccx.config import Paths

from test_zstd_rollouts_904 import _need_node, raw_zstd

ROOT = Path(__file__).resolve().parents[1]
UUID = "019a0000-0000-7000-8000-0000000000{:02d}"
SECRET = "made-up words that must not reach the cache"
FIELD = "codex_compressed_unread"


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat().replace("+00:00", "Z")


def tokens(t, inp, cached, out, used=None, **extra):
    info = {"total_token_usage": {"input_tokens": inp, "cached_input_tokens": cached, "output_tokens": out}}
    payload = {"type": "token_count", "info": info, **extra}
    if used is not None:
        payload["rate_limits"] = {"primary": {"used_percent": used, "window_minutes": 300, "resets_at": int(t) + 600}}
    return {"timestamp": iso(t), "type": "event_msg", "payload": payload}


def rollout(sid, ts=None, parent=None) -> list[dict]:
    """5000 input (4000 cached) and 300 output in all; the second token_count is a repeat."""
    ts = ts or time.time() - 60
    meta = {"id": sid, "cwd": "/made/up", **({"source": {"subagent": {"thread_spawn": {"parent_thread_id": parent}}}}
                                              if parent else {})}
    return [{"timestamp": iso(ts), "type": "session_meta", "payload": meta},
            {"timestamp": iso(ts), "type": "turn_context", "payload": {"model": "gpt-6.1-sol"}},
            {"timestamp": iso(ts), "type": "event_msg", "payload": {"type": "agent_message", "message": SECRET}},
            tokens(ts + 1, 5000, 4000, 300, used=42.0, note=SECRET),
            tokens(ts + 2, 5000, 4000, 300, used=42.0)]


def text(rows) -> str:
    return "".join(json.dumps(r, separators=(",", ":")) + "\n" for r in rows)


def sessions_dir() -> Path:
    return Path(os.environ["CODEX_HOME"]) / "sessions" / "2026" / "10" / "22"


def zst(n, rows=None, age_days=0.0) -> Path:
    """A "compressed" session file for the stand-in decoder: the lines themselves, under the .zst name."""
    f = sessions_dir() / f"rollout-2026-10-22T00-00-00-{UUID.format(n)}.jsonl.zst"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text(rollout(UUID.format(n)) if rows is None else rows), encoding="utf-8")
    if age_days:
        t = time.time() - age_days * 86400
        os.utime(f, (t, t))
    return f


def cache_dir() -> Path:
    return Path(os.environ["CCX_HUB"]) / "ccx" / "codex-zst-usage"


def cache_files() -> list[Path]:
    return sorted(cache_dir().glob("*.json"))


@pytest.fixture
def fake(monkeypatch):
    """A decoder that is "there": it records what it is asked for and plays `outcomes` {file name: (status, why)}."""
    class Fake:
        calls: list = []
        outcomes: dict = {}

        def decoded(self):
            return [n for call in self.calls for n in call]

        def iter(self, paths, needles, **kw):
            self.calls.append([p.name for p in paths])
            for p in paths:
                status, why = self.outcomes.get(p.name, ("ok", ""))
                lines = [] if status == "fail" else [
                    x for x in p.read_text(encoding="utf-8").splitlines() if any(n in x for n in needles)]
                yield zstdlines.RolloutResult(p, status, why, lines)
    f = Fake()
    f.calls, f.outcomes = [], {}
    monkeypatch.setattr(zstdlines, "decoder_available", lambda: "node")
    monkeypatch.setattr(zstdlines, "iter_rollouts", f.iter)
    rolloutcache.forget()
    yield f
    rolloutcache.forget()


def read(exclude=frozenset(), days=30, **kw):
    unread: list = []
    skipped: list = []
    events, quota = usage.codex_events(time.time() - days * 86400, set(exclude), unread=unread, skipped=skipped,
                                       compressed=True, **kw)
    return events, quota, unread, skipped


def next_command():
    rolloutcache.forget()


# ------------------------------------------------------------------ reading
def test_a_compressed_session_is_counted_like_a_plain_one(fake):
    sid = UUID.format(1)
    zst(1)
    events, quota, unread, skipped = read()
    assert [(e["session"], e["role"], e["model"], e["usage"]["input_tokens"], e["usage"]["cached_input_tokens"],
             e["usage"]["output_tokens"]) for e in events] == [(sid, "lead", "gpt-6.1-sol", 1000, 4000, 300)]
    assert [(q["window"], q["used_percent"], q["window_minutes"]) for q in quota] == [("primary", 42.0, 300)] * 2
    assert unread == [] and skipped == []


def _tricky(now):
    """Two session_meta lines, a parent, inherited history older than the session, a repeat, a counter reset and a
    per-request-only line."""
    old = [tokens(now - 500, 100, 0, 10, used=5.0)]
    return [{"timestamp": iso(now - 400), "type": "session_meta",
             "payload": {"id": "forked", "timestamp": iso(now - 400),
                         "source": {"subagent": {"thread_spawn": {"parent_thread_id": "the-parent"}}}}},
            {"timestamp": iso(now - 400), "type": "turn_context", "payload": {"model": "m1"}},
            *old,
            tokens(now - 300, 400, 100, 40),
            tokens(now - 299, 400, 100, 40),
            {"timestamp": iso(now - 200), "type": "session_meta", "payload": {"id": "second"}},
            {"timestamp": iso(now - 200), "type": "turn_context", "payload": {"model": "m2"}},
            tokens(now - 100, 50, 0, 5),
            tokens(now - 90, 90, 10, 9, used=8.0),
            {"timestamp": iso(now - 80), "type": "event_msg", "payload": {"type": "token_count", "info": {
                "last_token_usage": {"input_tokens": 7, "output_tokens": 3}}}}]


@pytest.mark.parametrize("exclude", [set(), {"the-parent"}, {"second"}, {"forked"}])
def test_plain_and_compressed_fold_the_same_way(fake, exclude):
    now = time.time()
    rows = _tricky(now)
    body = text(rows) + "this line is not JSON\n"
    d = sessions_dir()
    d.mkdir(parents=True)
    plain = d / f"rollout-{UUID.format(1)}.jsonl"
    plain.write_text(body, encoding="utf-8")
    since = now - 350
    want = usage.codex_events(since, exclude)
    plain.rename(d / (plain.name + ".zst"))
    got = usage.codex_events(since, exclude, compressed=True)
    assert got == want
    assert fake.decoded() == [plain.name + ".zst"]
    if not exclude:
        assert [(e["session"], e["model"], e["usage"]["input_tokens"] + e["usage"]["cached_input_tokens"]) for e in got[0]] == [
            ("forked", "m1", 300), ("second", "m2", 50), ("second", "m2", 40), ("second", "m2", 7)]   # its first total is its own (#2327)


def test_a_compressed_file_named_after_an_excluded_session_is_left_out_whole(fake):
    """The one difference between the two kinds (docs/DESIGN.md): a plain file is filtered line by line, so a second
    session inside it stays; a compressed one is not opened when its name is an excluded id."""
    now = time.time()
    rows = rollout(UUID.format(1), ts=now - 100) + [
        {"timestamp": iso(now - 50), "type": "session_meta", "payload": {"id": "another"}},
        tokens(now - 40, 6000, 4000, 300)]
    d = sessions_dir()
    d.mkdir(parents=True)
    plain = d / f"rollout-2026-10-22T00-00-00-{UUID.format(1)}.jsonl"
    plain.write_text(text(rows), encoding="utf-8")
    assert [e["session"] for e in usage.codex_events(0, {UUID.format(1)}, compressed=True)[0]] == ["another"]
    plain.rename(d / (plain.name + ".zst"))
    assert usage.codex_events(0, {UUID.format(1)}, compressed=True)[0] == [] and fake.calls == []


def test_readers_that_do_not_ask_never_decode(fake):
    f = zst(1)
    unread: list = []
    assert usage.codex_events(0, set(), unread=unread) == ([], [])
    assert unread == [f.name] and fake.calls == [] and not cache_dir().exists()


@pytest.mark.parametrize("off", ["env", "no node"])
def test_without_a_decoder_nothing_changes(monkeypatch, off):
    from ccx import zstdlines
    monkeypatch.setattr(zstdlines, "_py_zstd", lambda: None)
    if off == "no node":
        monkeypatch.delenv("CCX_ZSTD_DECODER")
        monkeypatch.setattr(zstdlines, "_node", lambda: None)
    monkeypatch.setattr(zstdlines, "iter_rollouts", lambda *a, **k: pytest.fail("decoded"))
    rolloutcache.forget()
    f = zst(1)
    events, quota, unread, skipped = read()
    assert (events, quota, skipped) == ([], [], []) and unread == [f.name] and not cache_dir().exists()


def test_only_files_in_the_window_and_not_of_ccx_runs_are_decoded(fake):
    zst(1)
    zst(2, age_days=40)
    zst(3)
    d = sessions_dir()
    (d / f"rollout-{UUID.format(4)}.jsonl").write_text(text(rollout(UUID.format(4))), encoding="utf-8")
    (d / f"rollout-{UUID.format(4)}.jsonl.zst").write_text(text(rollout(UUID.format(4))), encoding="utf-8")
    events, _, unread, _ = read(exclude={UUID.format(3)})
    assert [n[-46:-10] for n in fake.decoded()] == [UUID.format(1)]
    assert sorted(e["session"] for e in events) == [UUID.format(1), UUID.format(4)] and unread == []


@pytest.mark.parametrize("status,why,counted", [("partial", "truncated", 1), ("partial", "long_needle", 1),
                                                ("fail", "corrupt", 0), ("fail", "out_limit", 0),
                                                ("fail", "total_timeout", 0), ("fail", "no_decoder", 0)])
def test_a_file_not_read_in_full_is_still_said(fake, status, why, counted):
    f = zst(1)
    fake.outcomes[f.name] = (status, why)
    events, _, unread, skipped = read()
    assert len(events) == counted and unread == [f.name]
    # a decoder that never gave anything is as good as none: the file is counted, nothing else is said about it
    assert [(str(p), r) for p, r in skipped] == (
        [] if why == "no_decoder" else [(str(f), "compressed session file not read in full")])


def test_a_file_without_session_meta_or_with_a_strange_record_is_not_read(fake):
    a = zst(1, rows=rollout(UUID.format(1))[1:])
    b = zst(2, rows=rollout(UUID.format(2)) + [["token_count", "a list, not a record"]])
    c = zst(3, rows=[{"type": "session_meta", "payload": {"id": {"not": "an id"}}}, tokens(time.time(), 5, 0, 1)])
    zst(4)
    events, _, unread, _ = read()
    assert [e["session"] for e in events] == [UUID.format(4)]
    assert sorted(unread) == [a.name, b.name, c.name]
    whys = sorted(json.loads(x.read_text(encoding="utf-8"))["why"] for x in cache_files())
    assert whys == ["", "bad_record", "bad_record", "no_meta"]


# ------------------------------------------------------------------ the cache
def test_a_file_is_decoded_once(fake):
    zst(1)
    zst(2)
    first = read()
    next_command()
    assert read() == first and len(fake.calls) == 1 and len(cache_files()) == 2


def test_within_one_command_the_second_read_does_not_open_the_cache(fake, monkeypatch):
    zst(1)
    first = read()
    monkeypatch.setattr(rolloutcache, "_load", lambda *a: pytest.fail("read from disk"))
    assert read() == first and len(fake.calls) == 1


def test_the_cache_serves_every_window(fake):
    now = time.time()
    zst(1, rows=rollout(UUID.format(1), ts=now - 10 * 86400))
    assert read(days=7)[0] == [] and fake.decoded()            # in the window by its mtime, nothing that recent
    next_command()
    assert len(read(days=30)[0]) == 1 and len(fake.calls) == 1


@pytest.mark.parametrize("change", ["mtime", "size", "damaged", "wrong shape", "layout", "limits"])
def test_a_changed_file_or_a_bad_cache_is_decoded_again(fake, monkeypatch, change):
    f = zst(1)
    first = read()
    [c] = cache_files()
    st = f.stat()
    if change == "mtime":
        os.utime(f, ns=(st.st_atime_ns, st.st_mtime_ns - 10_000_000_000))
    elif change == "size":
        f.write_text(f.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        os.utime(f, ns=(st.st_atime_ns, st.st_mtime_ns))
    elif change == "damaged":
        c.write_text('{"v": 1,', encoding="utf-8")
    elif change == "wrong shape":
        d = json.loads(c.read_text(encoding="utf-8"))
        d["events"] = [["soon", 1]]
        c.write_text(json.dumps(d), encoding="utf-8")
    else:
        name = "FOLD_VERSION" if change == "layout" else "LIMITS_VERSION"
        monkeypatch.setattr(rolloutcache, name, getattr(rolloutcache, name) + 1)
    next_command()
    assert read()[:3] == first[:3] and len(fake.calls) == 2
    next_command()
    read()
    assert len(fake.calls) == 2                                  # and the new result was kept


@pytest.mark.parametrize("trouble", ["not a folder", "held by a reader"])
def test_a_hub_that_cannot_be_written_only_costs_the_cache(fake, monkeypatch, trouble):
    if trouble == "not a folder":
        cache_dir().parent.mkdir(parents=True)
        cache_dir().write_text("in the way", encoding="utf-8")
    else:
        def refuse(tmp, dst):
            raise PermissionError(13, "held", str(dst))
        monkeypatch.setattr(jsonfile, "replace", refuse)
    zst(1)
    assert len(read()[0]) == 1
    next_command()
    assert len(read()[0]) == 1 and len(fake.calls) == 2
    if trouble == "held by a reader":
        assert list(cache_dir().iterdir()) == []                 # no temporary file left behind


def test_old_temporary_files_are_removed(fake):
    cache_dir().mkdir(parents=True)
    old, new = cache_dir() / "a.1.tmp", cache_dir() / "b.2.tmp"
    old.write_text("x", encoding="utf-8")
    new.write_text("x", encoding="utf-8")
    os.utime(old, (time.time() - 2 * 86400,) * 2)
    zst(1)
    read()
    assert not old.exists() and new.exists()


@pytest.mark.parametrize("why", ["file_timeout", "crash"])
def test_a_timeout_or_crash_is_not_remembered_for_long(fake, why):
    f = zst(1)
    fake.outcomes[f.name] = ("fail", why)
    for n in (1, 2, 3):                                          # tried again by each of the next commands
        assert read()[2] == [f.name]
        next_command()
        assert len(fake.calls) == n
    assert read()[2] == [f.name] and len(fake.calls) == 3        # three in a row: left alone for a day
    [c] = cache_files()
    d = json.loads(c.read_text(encoding="utf-8"))
    assert d["tries"] == 3
    c.write_text(json.dumps(d | {"last_ts": time.time() - 90000}), encoding="utf-8")
    del fake.outcomes[f.name]
    next_command()
    events, _, unread, _ = read()
    assert len(events) == 1 and unread == [] and len(fake.calls) == 4
    assert json.loads(c.read_text(encoding="utf-8"))["status"] == "ok"


def test_within_one_command_a_failed_file_is_tried_once(fake):
    f = zst(1)
    fake.outcomes[f.name] = ("fail", "file_timeout")
    read()
    assert read()[2] == [f.name] and len(fake.calls) == 1


@pytest.mark.parametrize("why", ["total_timeout", "no_decoder", "unreadable"])
def test_trouble_that_is_not_the_file_is_not_written(fake, why):
    f = zst(1)
    fake.outcomes[f.name] = ("fail", why)
    read()
    assert cache_files() == []
    del fake.outcomes[f.name]
    next_command()
    assert len(read()[0]) == 1


def test_a_failure_never_replaces_a_better_result(tmp_path):
    file, key = tmp_path / "c.json", ["a/b.jsonl.zst", 1, 2]
    rows = {"events": [], "quota": []}

    def kept():
        return rolloutcache._load(file, key)["status"]
    for status, why, want in (("fail", "corrupt", "fail"), ("partial", "truncated", "partial"),
                              ("fail", "file_timeout", "partial"), ("ok", "", "ok"), ("fail", "crash", "ok"),
                              ("partial", "truncated", "ok")):
        rolloutcache._save(file, key, {"status": status, "why": why, **rows})
        assert (status, why, kept()) == (status, why, want)
    rolloutcache._save(file, ["a/b.jsonl.zst", 3, 2], {"status": "fail", "why": "corrupt", **rows})   # a new file
    assert rolloutcache._load(file, ["a/b.jsonl.zst", 3, 2])["status"] == "fail"


def test_the_cache_holds_numbers_ids_and_names_only(fake):
    zst(1, rows=rollout(UUID.format(1), parent="the-parent"))
    read()
    [c] = cache_files()
    body = c.read_text(encoding="utf-8")
    assert SECRET not in body and "/made/up" not in body and "cwd" not in body
    for p in (os.environ["CODEX_HOME"], os.environ["CCX_HUB"]):
        assert p not in body and json.dumps(p)[1:-1] not in body and Path(p).as_posix() not in body
    d = json.loads(body)
    assert sorted(d) == ["events", "limits", "mtime_ns", "quota", "rel", "size", "status", "v", "why"]
    assert d["rel"] == f"2026/10/22/rollout-2026-10-22T00-00-00-{UUID.format(1)}.jsonl.zst"
    assert d["events"][0][1:] == [UUID.format(1), "the-parent", "gpt-6.1-sol", 1000, 4000, 300]


def test_many_files_are_announced_on_stderr(fake, monkeypatch, capsys):
    zst(1)
    read()
    assert capsys.readouterr() == ("", "")                       # a few files: silent
    monkeypatch.setattr(rolloutcache, "NOTICE_FILES", 0)
    zst(2)
    next_command()
    read()
    out = capsys.readouterr()
    assert out.out == "" and "reading 1 compressed Codex session file(s)" in out.err


# ------------------------------------------------------------------ the commands
def run(capsys, *argv) -> dict:
    next_command()
    assert cli.main(list(argv)) in (0, None)
    return json.loads(capsys.readouterr().out)


def summary(p: Paths) -> dict:
    return json.loads((p.state / "report" / "summary.json").read_text(encoding="utf-8"))


def lead_stream(s: dict) -> tuple:
    [x] = [x for x in s["streams"] if x["agent"] == "codex" and x["role"] == "lead"]
    return x["events"], x["input_tokens"], x["cached_input_tokens"], x["output_tokens"]


def test_report_stats_and_lead_count_compressed_sessions(fake, capsys):
    p = Paths(Path(os.environ["CCX_HUB"]))
    zst(1)
    out = run(capsys, "report")
    assert FIELD not in out and lead_stream(summary(p)) == (1, 1000, 4000, 300)
    assert summary(p)["quota"][0]["used_percent"] == 42.0
    assert "compressed Codex" not in (p.state / "report" / "index.html").read_text(encoding="utf-8")
    st = run(capsys, "stats", "--summary")
    assert FIELD not in st and st["totals"]["lead_ae"] > 0 and st["quota"][0]["used_percent"] == 42.0
    lead = run(capsys, "lead")
    assert FIELD not in lead and [(s["session"], s["turns"], s["last_turn_tokens"]) for s in lead["sessions"]] == [
        (UUID.format(1), 1, 5000)]
    assert len(fake.calls) == 1                                  # one decode served all three commands


def test_the_commands_say_what_they_could_not_read(fake, capsys):
    p = Paths(Path(os.environ["CCX_HUB"]))
    zst(1)
    bad = zst(2)
    fake.outcomes[bad.name] = ("fail", "corrupt")
    assert run(capsys, "report")[FIELD] == 1 and summary(p)[FIELD] == 1
    html = (p.state / "report" / "index.html").read_text(encoding="utf-8")
    assert "1 compressed Codex session file(s) (.jsonl.zst) in this window could not be read in full" in html
    assert run(capsys, "stats", "--summary")[FIELD] == 1 and run(capsys, "lead")[FIELD] == 1


def test_without_a_decoder_the_commands_say_what_they_said_before(capsys):
    p = Paths(Path(os.environ["CCX_HUB"]))
    rolloutcache.forget()
    zst(1)
    assert run(capsys, "report")[FIELD] == 1
    html = (p.state / "report" / "index.html").read_text(encoding="utf-8")
    assert "1 compressed Codex session file(s) (.jsonl.zst) in this window were not read" in html
    assert run(capsys, "stats", "--summary")[FIELD] == 1 and run(capsys, "lead")[FIELD] == 1
    assert run(capsys, "lead")["sessions"] == [] and not cache_dir().exists()


def delegated(p, t, run_id, lead, ago=120):
    ledger.append_event(p, {"run_id": run_id, "ts": time.time() - ago, "seconds": 60, "caller": "codex",
                            "to": "claude", "lead_session": lead, "trial": t["id"], "bucket": "code:b4",
                            "ae_usd": 0.01, "status": "done", "sessions": [f"sub-{run_id}"],
                            "usage4": {"input_tokens": 100, "output_tokens": 10}})


def trial_with_compressed_leads(fake):
    """Runs of three Codex leads whose files are compressed: one read, one read but idle in the window, one cut."""
    p = Paths(Path(os.environ["CCX_HUB"]))
    t = trial.start(p, 7)
    now = time.time()
    zst(1, rows=rollout(UUID.format(1), ts=now - 100))
    zst(2, rows=rollout(UUID.format(2), ts=now - 100000))
    cut = zst(3, rows=rollout(UUID.format(3), ts=now - 100))
    fake.outcomes[cut.name] = ("partial", "truncated")
    for n in (1, 2, 3):
        delegated(p, t, f"r{n}", UUID.format(n))
    return p


def test_trial_report_counts_compressed_lead_sessions(fake, capsys, monkeypatch):
    trial_with_compressed_leads(fake)
    s = run(capsys, "trial", "report")
    arm = s["arms"]["delegated"]
    assert (arm["n"], arm["unmeasured"], arm["lead_tokens_mean"]) == (2, 1, 2650.0)   # (5300 + 0) / 2
    assert [u["run_id"] for u in s["unmeasured"]] == ["r3"]
    assert "compressed session file not read in full" in s["unmeasured"][0]["why"]
    cli.main(["trial", "report", "--markdown"])
    assert "Unmeasured, left out: delegated r3" in capsys.readouterr().out
    monkeypatch.setattr(zstdlines, "decoder_available", lambda: "none")         # as before: none of them measured
    s = run(capsys, "trial", "report")
    assert s["arms"]["delegated"]["n"] == 0 and s["arms"]["delegated"]["unmeasured"] == 3
    assert all("no session file" in u["why"] for u in s["unmeasured"])


def trial_without_lead_session(fake, runs=2):
    """Delegated runs that name no lead session, and a helper's compressed file that is cut off."""
    p = Paths(Path(os.environ["CCX_HUB"]))
    t = trial.start(p, 7)
    zst(1, rows=rollout(UUID.format(1), ts=time.time() - 100))
    cut = zst(2, rows=rollout(UUID.format(2), ts=time.time() - 100))
    fake.outcomes[cut.name] = ("partial", "truncated")
    for n in range(runs):
        delegated(p, t, f"r{n}", None, 120 - 40 * n)      # the lead's turn is before the second: whose it is, is known
    return p


def test_trial_report_counts_compressed_files_not_read_in_full(fake, capsys):
    trial_without_lead_session(fake)
    s = run(capsys, "trial", "report")
    assert s["arms"]["delegated"]["n"] == 2 and s["unmeasured"] == []      # nothing here is unmeasured ...
    assert s[FIELD] == 1                                                  # ... yet one file is, once for two runs
    assert "unread_files" not in json.dumps(s) and "rollout-" not in json.dumps(s)    # names stay inside
    cli.main(["trial", "report", "--markdown"])
    out = capsys.readouterr().out
    assert "1 compressed Codex session file(s) (.jsonl.zst) changed since the delegated runs started could not be read in full" in out
    assert "rollout-" not in out and SECRET not in out and ".zst" not in out.replace("(.jsonl.zst)", "")


def test_trial_report_says_nothing_extra_when_every_file_was_read(fake, capsys):
    p = trial_without_lead_session(fake)
    fake.outcomes.clear()
    s = run(capsys, "trial", "report")
    assert FIELD not in s and s["arms"]["delegated"]["n"] == 2
    cli.main(["trial", "report", "--markdown"])
    assert "compressed Codex" not in capsys.readouterr().out
    assert trial.summarize(p, compressed=True).get(FIELD) is None


def test_trial_report_without_a_decoder_counts_the_files_it_did_not_read(fake, capsys, monkeypatch):
    trial_without_lead_session(fake)
    monkeypatch.setattr(zstdlines, "decoder_available", lambda: "none")
    assert run(capsys, "trial", "report")[FIELD] == 2
    cli.main(["trial", "report", "--markdown"])
    assert "2 compressed Codex session file(s) (.jsonl.zst) changed since the delegated runs started were not read" in \
        capsys.readouterr().out


def test_nothing_else_decodes(fake, capsys, monkeypatch):
    """Hooks, routing, A/B and relay accounting, verdicts and the UI's background summary keep their old reading."""
    p = trial_with_compressed_leads(fake)
    sid = UUID.format(1)
    monkeypatch.setenv("CODEX_THREAD_ID", sid)
    assert context.lead_now("codex", sid) is None
    assert usage.window_usage("codex", time.time() - 3600, None, set(), sid)["messages"] == 0
    verdicts.verify_builtin(p, "codex:gpt-6.1-sol:medium", 4, True, agent_id=sid)
    report.summarize(p, report.collect(p, 7, include_lead=False))                # ccx ui's "this month"
    report.collect(p, 7)
    context.sessions(p, 24)
    assert trial.summarize(p)["arms"]["delegated"]["n"] == 0
    for argv in (["lead", "--hint", "--as", "codex"], ["turn", "--as", "codex"], ["send", "--to", "codex", "--list"],
                 ["route", "--lead", "codex", "implement a parser"]):
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"session_id": sid, "cwd": os.getcwd()})))
        try:
            cli.main(argv)
        except SystemExit as e:
            assert e.code in (0, None), argv
    capsys.readouterr()
    assert fake.calls == [] and not cache_dir().exists()


# ------------------------------------------------------------------ a decoder that turns out unusable (an old Node)
def everything_said(p, capsys) -> list:
    """What the four commands print and write, without the times they were made at."""
    seen = []
    for argv in (["report"], ["stats", "--summary"], ["lead"], ["trial", "report"], ["trial", "report", "--markdown"]):
        next_command()
        assert cli.main(argv) in (0, None)
        got = capsys.readouterr()
        seen.append((argv, got.out, got.err))
    for name in ("summary.json", "index.html"):
        text_ = (p.state / "report" / name).read_text(encoding="utf-8")
        seen.append((name, re.sub(r"\d{4}-\d\d-\d\d[ T]\d\d:\d\d(:\d\d)?", "<when>", text_)))
    return seen


def test_a_decoder_that_turns_out_unusable_changes_nothing_the_commands_say(fake, capsys, monkeypatch):
    p = trial_with_compressed_leads(fake)
    for f in sessions_dir().glob("*.zst"):
        fake.outcomes[f.name] = ("fail", "no_decoder")
    monkeypatch.setattr(rolloutcache, "NOTICE_FILES", 0)         # any real decoding would be announced
    old_node = everything_said(p, capsys)
    assert len(fake.calls) == 5                                  # one try a command, then none in the same process
    assert not cache_dir().exists()
    monkeypatch.setattr(zstdlines, "decoder_available", lambda: "none")
    assert everything_said(p, capsys) == old_node
    assert all(err == "" for _, _, err in old_node[:5])
    assert "no session file" in old_node[3][1] and "not read in full" not in old_node[3][1]


def test_an_old_lead_file_is_not_taken_as_read_when_the_decoder_is_unusable(fake, capsys):
    """Nothing in the run's window to decode, so only asking for the lead's own file finds the decoder out."""
    p = Paths(Path(os.environ["CCX_HUB"]))
    t = trial.start(p, 7)
    f = zst(1, age_days=2)
    delegated(p, t, "r1", UUID.format(1))
    fake.outcomes[f.name] = ("fail", "no_decoder")
    [u] = run(capsys, "trial", "report")["unmeasured"]
    assert u["why"].startswith("no lead turns found and no session file for it")
    del fake.outcomes[f.name]                                    # a decoder that works: read, a real zero
    s = run(capsys, "trial", "report")
    assert s["arms"]["delegated"]["n"] == 1 and s["unmeasured"] == []


@pytest.fixture
def node_layer(monkeypatch):
    """The real decoder layer, with the fake Node of the protocol tests as its Node."""
    monkeypatch.setenv("CCX_ZSTD_DECODER", "auto")
    monkeypatch.setattr(zstdlines, "_py_zstd", lambda: None)
    argv = [sys.executable, str(ROOT / "tests" / "fakes" / "fake_node.py")]
    monkeypatch.setattr(zstdlines, "_node", lambda: (argv, {}))
    monkeypatch.setattr(zstdlines, "_BAD_NODES", {})
    rolloutcache.forget()
    yield
    rolloutcache.forget()


def test_a_node_without_zstd_leaves_the_command_as_it_was(node_layer, capsys, monkeypatch):
    monkeypatch.setenv("FAKE_NODE_MODE", "nozstd")                # the fake says it has no zstd
    monkeypatch.setattr(rolloutcache, "NOTICE_FILES", 0)
    zst(1)
    assert cli.main(["lead"]) in (0, None)
    got = capsys.readouterr()
    assert got.err == "" and json.loads(got.out)[FIELD] == 1 and not cache_dir().exists()
    assert zstdlines.decoder_available() == "none"               # the layer really started it and was told


def for_the_fake_node(n, rows) -> Path:
    """A session file as the fake Node reads it: what to send for it."""
    f = zst(n)
    f.write_text(json.dumps({"lines": text(rows).splitlines()}), encoding="utf-8")
    return f


def files_by_name(monkeypatch):
    """Compressed files in name order: folder listing order differs between file systems, and for a test in which the
    decoder is lost part way, which files come after that depends on it."""
    real = usage._in_window
    monkeypatch.setattr(usage, "_in_window", lambda *a: sorted(real(*a)))


def goes_bad_after_the_first_batch(monkeypatch):
    """One file a batch, files by name, and the Node of the second batch on fails its own check."""
    real_iter = zstdlines.iter_rollouts

    def iter_(paths, needles, **kw):
        for res in real_iter(paths, needles, limits=zstdlines.Limits(batch=1)):
            monkeypatch.setenv("FAKE_NODE_MODE", "nozstd")       # read by the next batch's Node when it starts
            yield res
    monkeypatch.setattr(zstdlines, "iter_rollouts", iter_)
    files_by_name(monkeypatch)


def test_a_node_that_goes_bad_in_a_later_batch_says_what_it_left_out(node_layer, monkeypatch):
    files = [for_the_fake_node(n, rollout(UUID.format(n))) for n in (1, 2, 3)]
    goes_bad_after_the_first_batch(monkeypatch)
    events, _, unread, skipped = read()
    assert [e["session"] for e in events] == [UUID.format(1)]
    assert unread == [f.name for f in files[1:]] == [f.name for f, _ in skipped]
    assert zstdlines.decoder_available() == "none"


def test_trial_leaves_out_a_run_whose_lead_file_a_bad_batch_missed(node_layer, capsys, monkeypatch):
    """The helper's file is read, the lead's own is not: counting the run would leave out the lead's usage."""
    p = Paths(Path(os.environ["CCX_HUB"]))
    t = trial.start(p, 7)
    lead = UUID.format(2)
    for_the_fake_node(1, rollout(UUID.format(1), parent=lead))
    for_the_fake_node(2, rollout(lead))
    delegated(p, t, "r1", lead)
    goes_bad_after_the_first_batch(monkeypatch)
    s = run(capsys, "trial", "report")
    assert s["arms"]["delegated"]["n"] == 0
    assert "compressed session file not read in full" in s["unmeasured"][0]["why"]


def test_what_an_earlier_decoder_cached_counts_as_having_worked(fake):
    """The cache holds one file, the decoder now gives nothing for a new one: the numbers are partial, say so."""
    zst(1)
    read()
    next_command()
    new = zst(2)
    fake.outcomes[new.name] = ("fail", "no_decoder")
    events, _, unread, skipped = read()
    assert len(events) == 1 and unread == [new.name] and [f.name for f, _ in skipped] == [new.name]


def test_a_decoder_that_has_worked_is_not_asked_again_about_an_old_file(fake):
    zst(1)
    old = zst(2, age_days=2)
    read(days=1)
    assert usage.has_codex_session(UUID.format(2), True)
    assert old.name not in fake.decoded()


def test_a_decoder_lost_after_it_had_worked_still_says_what_it_left_out(fake, monkeypatch):
    files_by_name(monkeypatch)                      # a lost decoder gives nothing after the files it did read
    zst(1)
    late = zst(2)
    fake.outcomes[late.name] = ("fail", "no_decoder")
    _, _, unread, skipped = read()
    assert unread == [late.name] and [f.name for f, _ in skipped] == [late.name]


@pytest.mark.parametrize("broken", ["one missing", "out of order", "one too many"])
def test_a_result_list_that_does_not_match_never_loses_a_file(fake, monkeypatch, broken):
    files = [zst(1), zst(2), zst(3)]

    def iter_(paths, needles, **kw):
        got = list(fake.iter(paths, needles))
        yield from {"one missing": got[:2], "out of order": [got[0], got[2], got[1]],
                    "one too many": [*got, got[0]]}[broken]
    monkeypatch.setattr(zstdlines, "iter_rollouts", iter_)
    events, _, unread, skipped = read()
    assert len(events) + len(unread) == len(files) and len(skipped) == len(unread)
    assert len(unread) == {"one missing": 1, "out of order": 2, "one too many": 0}[broken]


# ------------------------------------------------------------------ with a real decoder
def test_the_real_command_reads_a_real_compressed_session(tmp_path):
    if zstdlines._py_zstd() is None:
        _need_node()
    f = sessions_dir() / f"rollout-2026-10-22T00-00-00-{UUID.format(1)}.jsonl.zst"
    f.parent.mkdir(parents=True)
    f.write_bytes(raw_zstd(text(rollout(UUID.format(1))).encode("utf-8")))
    env = {**os.environ, "CCX_ZSTD_DECODER": "auto", "CCX_NO_QUOTA_PROBE": "1", "CCX_NO_BENCH_REFRESH": "1",
           "PYTHONUTF8": "1"}

    def lead():
        r = subprocess.run([sys.executable, str(ROOT / "ccx.py"), "lead"], cwd=tmp_path, env=env, timeout=300,
                           capture_output=True, text=True, encoding="utf-8", stdin=subprocess.DEVNULL)
        assert r.returncode == 0, r.stdout + r.stderr
        return json.loads(r.stdout)
    out = lead()
    assert FIELD not in out, out
    assert [(s["session"], s["last_turn_tokens"]) for s in out["sessions"]] == [(UUID.format(1), 5000)]
    [c] = cache_files()
    assert json.loads(c.read_text(encoding="utf-8"))["status"] == "ok"
    assert lead()["sessions"] == out["sessions"]
