"""#904 + #961: usage and handoff find Codex sessions that are compressed (rollout-*.jsonl.zst) or archived
(<CODEX_HOME>/archived_sessions/) through one finder (usage.codex_rollouts); a file that cannot be read is counted and
said, not taken as zero. Only made-up files under the test's own CODEX_HOME. Usage tests use the stand-in decoder of
test_zstd_usage_904; handoff tests use `dec` below, which keeps to the limits it is given on a made-up clock (the
".zst" holds plain lines); one test uses a real decoder and skips without one."""
from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from ccx import rolloutcache, transcript, usage, zstdlines

from test_zstd_rollouts_904 import _need_node, raw_zstd
from test_zstd_usage_904 import UUID, fake, rollout, text  # noqa: F401  (fake is a fixture)


def home() -> Path:
    return Path(os.environ["CODEX_HOME"])


def put(where: str, n: int, *, packed: bool, rows=None, age_days: float = 0.0, raw: bytes | None = None) -> Path:
    """A session file of id UUID(n) in sessions/2026/10/22/ ("sessions") or archived_sessions/ ("archived")."""
    d = home() / "sessions" / "2026" / "10" / "22" if where == "sessions" else home() / "archived_sessions"
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"rollout-2026-10-22T00-00-00-{UUID.format(n)}.jsonl{'.zst' if packed else ''}"
    if raw is not None:
        f.write_bytes(raw)
    else:
        f.write_text(text(rollout(UUID.format(n)) if rows is None else rows), encoding="utf-8")
    t = time.time() - 3600 - age_days * 86400            # whole seconds apart: never "the same time" by accident
    os.utime(f, (int(t), int(t)))
    return f


def events(**kw):
    unread: list = []
    ev, _ = usage.codex_events(time.time() - 30 * 86400, set(), unread=unread, **kw)
    return [e["session"] for e in ev], unread


@pytest.fixture(autouse=True)
def _fresh_memory():
    """What transcript remembers in this process (decoded lines, first lines, the budget) starts empty."""
    def clear():
        for name in ("_lines", "_heads", "_until"):
            getattr(transcript, name, []).clear()
    clear()
    yield
    clear()


@pytest.fixture
def dec(monkeypatch):
    """A decoder that keeps to `limits` on a made-up clock: `cost` {file name: seconds it would take}, `outcome`
    {file name: (status, why)}; `calls` lists the files it decoded (or started to)."""
    class Dec:
        def __init__(self):
            self.cost, self.outcome, self.calls = {}, {}, []

        def iter(self, paths, needles, limits=None, **kw):
            limits, spent = limits or zstdlines.Limits(), 0.0
            for p in paths:
                p = Path(p)
                if spent >= limits.total_s:
                    yield zstdlines.RolloutResult(p, "fail", "total_timeout")
                    continue
                self.calls.append(p.name)
                c = self.cost.get(p.name, 0.1)
                if c > limits.file_s and limits.file_s < limits.total_s - spent:
                    spent += limits.file_s
                    yield zstdlines.RolloutResult(p, "fail", "file_timeout")
                    continue
                if spent + c > limits.total_s:
                    spent = limits.total_s
                    yield zstdlines.RolloutResult(p, "fail", "total_timeout")
                    continue
                spent += c
                status, why = self.outcome.get(p.name, ("ok", ""))
                lines = [] if status == "fail" else [
                    x for x in p.read_text(encoding="utf-8").splitlines() if any(n in x for n in needles)]
                yield zstdlines.RolloutResult(p, status, why, lines)
    d = Dec()
    monkeypatch.setattr(zstdlines, "decoder_available", lambda: "node")
    monkeypatch.setattr(zstdlines, "iter_rollouts", d.iter)
    return d


# ------------------------------------------------------------------ the one finder
def test_one_file_per_session_sessions_first_and_plain_at_the_same_time():
    put("sessions", 1, packed=True)                         # only compressed
    put("sessions", 2, packed=False)
    put("sessions", 2, packed=True)                         # both, same folder, same time: the plain one
    put("archived", 3, packed=False)                        # archived, plain
    put("archived", 4, packed=True)                         # archived, compressed
    put("sessions", 5, packed=True)
    put("archived", 5, packed=False)                        # compressed active, plain archived, same time: plain
    put("sessions", 6, packed=False)
    put("archived", 6, packed=False)                        # in both folders: the active one
    packed: list = []
    plain = usage.codex_rollouts(home(), compressed=packed)
    assert sorted((f.parent.name, f.name[-11:]) for f in plain) == [
        ("22", UUID.format(2)[-5:] + ".jsonl"), ("22", UUID.format(6)[-5:] + ".jsonl"),
        ("archived_sessions", UUID.format(3)[-5:] + ".jsonl"), ("archived_sessions", UUID.format(5)[-5:] + ".jsonl")]
    assert sorted(n[-15:] for n, _, _ in packed) == [UUID.format(1)[-5:] + ".jsonl.zst",
                                                      UUID.format(4)[-5:] + ".jsonl.zst"]
    assert usage.codex_rollouts(home(), archived=False) == [p for p in plain if "archived" not in str(p)]


def test_of_a_plain_and_a_compressed_copy_the_newer_one_is_used():
    put("sessions", 1, packed=False, age_days=2)            # plain, older: the compressed one has more
    put("sessions", 1, packed=True, age_days=1)
    put("sessions", 2, packed=False, age_days=1)            # plain, newer
    put("archived", 2, packed=True, age_days=2)
    packed: list = []
    plain = usage.codex_rollouts(home(), compressed=packed)
    assert [f.name[-11:] for f in plain] == [UUID.format(2)[-5:] + ".jsonl"]
    assert [n[-15:] for n, _, _ in packed] == [UUID.format(1)[-5:] + ".jsonl.zst"]
    assert len(usage.codex_rollouts(home())) == 2           # a caller that reads no compressed file: plain as before


def test_a_newer_compressed_copy_is_counted_once_and_not_read_without_a_decoder():
    put("sessions", 1, packed=False, age_days=2)
    put("sessions", 1, packed=True, age_days=1)
    seen, unread = events(compressed=True)
    assert seen == [] and len(unread) == 1                   # not the older plain one, said as not read


# ------------------------------------------------------------------ usage
def test_archived_sessions_count_plain_and_compressed(fake):
    put("archived", 1, packed=False)
    put("archived", 2, packed=True)
    put("sessions", 3, packed=True)
    seen, unread = events(compressed=True)
    assert sorted(seen) == [UUID.format(n) for n in (1, 2, 3)] and unread == []
    assert sorted(fake.decoded()) == sorted(f"rollout-2026-10-22T00-00-00-{UUID.format(n)}.jsonl.zst" for n in (2, 3))
    rolloutcache.forget()                                   # the next command: from the cache, archived one too
    fake.calls.clear()
    assert sorted(events(compressed=True)[0]) == [UUID.format(n) for n in (1, 2, 3)] and fake.decoded() == []


def test_a_session_in_both_folders_is_counted_once(fake):
    put("sessions", 1, packed=True)
    put("archived", 1, packed=True)
    put("sessions", 2, packed=False)
    put("archived", 2, packed=True)
    seen, unread = events(compressed=True)
    assert sorted(seen) == [UUID.format(1), UUID.format(2)] and unread == []


def test_without_a_decoder_archived_compressed_files_are_counted_as_not_read():
    put("archived", 1, packed=True)
    put("archived", 2, packed=True, age_days=40)            # outside the window
    put("archived", 3, packed=False)
    seen, unread = events(compressed=True)
    assert seen == [UUID.format(3)] and len(unread) == 1 and UUID.format(1) in unread[0]


def test_a_damaged_file_is_said_and_the_numbers_called_low(fake):
    bad = put("archived", 1, packed=True)
    put("sessions", 2, packed=True)
    fake.outcomes = {bad.name: ("fail", "corrupt")}
    seen, unread = events(compressed=True)
    assert seen == [UUID.format(2)] and unread == [bad.name]
    note = usage.unread_note(len(unread))
    assert note.startswith("1 Codex session file(s) could not be read") and "low" in note
    assert usage.unread_note(0) == ""


# ------------------------------------------------------------------ handoff
def lines_for(folder: Path, sid: str, said: str | None) -> list[dict]:
    rows = [{"timestamp": "2026-10-22T00:00:00Z", "type": "session_meta",
             "payload": {"id": sid, "cwd": str(folder.resolve()), "originator": "codex_desktop"}}]
    if said:
        rows += [{"timestamp": "2026-10-22T00:00:01Z", "type": "event_msg",
                  "payload": {"type": "user_message", "message": said}},
                 {"timestamp": "2026-10-22T00:00:02Z", "type": "event_msg",
                  "payload": {"type": "agent_message", "message": "made-up answer"}}]
    return rows


def find(folder, **kw):
    unread: list = []
    f = transcript.find_session("codex", folder, set(), unread=unread, compressed=True, **kw)
    return f, unread


def handoff(work, unread=None, **kw):
    from ccx.commands.memory import transcript_handoff
    from ccx.config import paths
    unread = [] if unread is None else unread
    kw.setdefault("use_model", False)
    return transcript_handoff(paths(), work, "codex", kw.pop("session", None), None, where=kw.pop("where", work),
                              unread=unread, **kw), unread


def test_handoff_finds_a_compressed_session_of_this_folder(dec, tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    put("sessions", 1, packed=False, rows=lines_for(tmp_path, UUID.format(1), "elsewhere"), age_days=2)
    put("sessions", 2, packed=True, rows=lines_for(tmp_path / "other", UUID.format(2), "not this folder"))
    mine = put("archived", 3, packed=True, rows=lines_for(work, UUID.format(3), "made-up goal"), age_days=1)
    f, unread = find(work)
    assert f == mine and unread == []
    d = transcript.read_codex(f)
    assert d["users"] == ["made-up goal"] and d["session"] == UUID.format(3) and "not_read_in_full" not in d
    assert dec.calls == [f"rollout-2026-10-22T00-00-00-{UUID.format(2)}.jsonl.zst", mine.name]   # once each
    # without asking for it (a hook), nothing compressed or archived is opened, as before
    dec.calls.clear()
    assert transcript.find_session("codex", work, set()) is None and dec.calls == []


def test_one_handoff_decodes_each_file_once_also_from_a_worktree_and_with_the_notes_after_it(dec, tmp_path):
    root, wt = tmp_path / "main", tmp_path / "main" / "wt"
    wt.mkdir(parents=True)
    put("sessions", 1, packed=True, rows=lines_for(tmp_path / "x", UUID.format(1), "someone else"))
    put("archived", 2, packed=True, rows=lines_for(root, UUID.format(2), "made-up goal"), age_days=1)
    (src, _), unread = handoff(root, where=wt)              # the worktree is searched first, then the main checkout
    assert src.name.endswith(UUID.format(2) + ".jsonl.zst") and unread == []
    from ccx.commands.memory import _suggest_quietly
    _suggest_quietly("codex", src)
    assert len(dec.calls) == len(set(dec.calls)) == 2       # two files, each decoded once in all
    transcript._lines.clear()
    dec.calls.clear()
    assert _suggest_quietly("codex", src) == 0 and dec.calls == []      # no decoded lines: skipped, not decoded again


def test_at_most_twenty_files_are_looked_at(dec, tmp_path):
    for n in range(1, 25):                                  # 24 newer sessions of another folder
        put("archived", n, packed=True, rows=lines_for(tmp_path / "other", UUID.format(n), "x"), age_days=n / 1000)
    put("archived", 30, packed=True, rows=lines_for(tmp_path, UUID.format(30), "mine"), age_days=1)
    f, unread = find(tmp_path)
    assert f is None and len(dec.calls) == transcript.HEAD_TRIES
    assert len(unread) == 25 - transcript.HEAD_TRIES       # the ones not looked at, mine among them


def test_one_budget_for_the_whole_handoff_and_one_file_cannot_use_it_up(dec, tmp_path):
    big = put("archived", 1, packed=True, rows=lines_for(tmp_path / "other", UUID.format(1), "x"))
    slow = [put("archived", n, packed=True, rows=lines_for(tmp_path / "other", UUID.format(n), "x"),
                age_days=n / 1000) for n in (2, 3)]
    mine = put("archived", 9, packed=True, rows=lines_for(tmp_path, UUID.format(9), "mine"), age_days=1)
    dec.cost = {big.name: 1000.0, **{s.name: 9.0 for s in slow}}
    transcript.begin_decoding()
    f, unread = find(tmp_path)                              # big: stopped at FILE_S; 2 x 9 s; mine fits in the rest
    assert f == mine and unread == [big.name]
    dec.calls.clear()
    dec.cost[mine.name] = 5.0
    transcript._lines.clear()                               # as the next command: nothing in memory
    transcript._heads.clear()
    transcript.begin_decoding(transcript.FILE_S + 1)
    f, unread = find(tmp_path)                              # big uses FILE_S, nothing left for the others
    assert f is None and unread[0] == big.name and len(unread) == 4


def test_a_handoff_from_a_compressed_file_never_goes_to_a_model(dec, tmp_path, monkeypatch):
    from ccx.commands import memory
    called = []
    monkeypatch.setattr(memory, "_handoff_by_model", lambda *a: called.append(a))
    put("archived", 1, packed=True, rows=lines_for(tmp_path, UUID.format(1), None))     # nothing but its first line
    (src, text_), unread = handoff(tmp_path, use_model=True)
    assert called == [] and src.name.endswith(".zst") and unread == []
    assert "zstd-compressed: decompress a copy elsewhere first" in text_


def test_not_read_in_full_is_counted_and_said(dec, tmp_path):
    f = put("archived", 1, packed=True, rows=lines_for(tmp_path, UUID.format(1), "made-up goal"))
    dec.outcome = {f.name: ("partial", "truncated")}
    (src, text_), unread = handoff(tmp_path)
    assert src == f and unread == [f.name] and "## Not read in full" in text_ and "truncated" in text_
    assert not transcript._lines and not transcript._heads and not transcript._until    # nothing kept after it
    dec.outcome = {f.name: ("fail", "out_limit")}
    with pytest.raises(ValueError) as e:                    # named: picked unopened, then nothing could be read
        handoff(tmp_path, session=UUID.format(1))
    msg = str(e.value)                                      # no handoff that looks whole but is empty; says which file
    assert f.name in msg and "too large" in msg and "zstd -dc" in msg and "no codex session file found" not in msg
    assert not transcript._lines                            # a failure is not kept for a later try


def test_the_warnings_survive_the_one_page_cut(tmp_path):
    d = {"agent": "codex", "users": ["x" * 20000] * 6, "final": "y" * 5000, "plan": [], "files": [], "failed": [],
         "texts": [], "not_read_in_full": "truncated"}
    text_ = transcript.build(d, tmp_path, tmp_path / "rollout-x.jsonl.zst", max_chars=1500)
    assert len(text_) <= 1500 and "## Not read in full" in text_ and "zstd-compressed" in text_


def test_a_caller_with_no_deadline_set_still_decodes(dec, tmp_path):
    f = put("archived", 1, packed=True, rows=lines_for(tmp_path, UUID.format(1), "made-up goal"))
    handoff(tmp_path)                                       # a handoff sets its deadline and then drops it
    assert not transcript._until                            # a stale one would leave a later caller no time
    assert transcript.read_codex(f)["users"] == ["made-up goal"]


def test_handoff_by_session_id_reads_an_archived_compressed_file(dec, tmp_path):
    f = put("archived", 4, packed=True, rows=lines_for(tmp_path, UUID.format(4), "made-up goal"))
    got, unread = find(tmp_path / "anywhere", session=UUID.format(4))
    assert got == f and unread == [] and dec.calls == []    # found by name: not opened to look
    assert transcript.read_codex(got)["users"] == ["made-up goal"]


def test_short_selector_cannot_handoff_an_archived_image_session_missing_metadata(dec, tmp_path):
    from ccx.config import paths
    sid = UUID.format(4)
    f = put("archived", 4, packed=True, rows=lines_for(tmp_path, sid, "made-up goal")[1:])
    ledger = paths().ledger
    ledger.parent.mkdir(parents=True, exist_ok=True)
    ledger.write_text(text([{"run_id": "example", "to": "codex", "session_id": sid, "image_count": 1}]),
                      encoding="utf-8")
    with pytest.raises(ValueError, match="--image"):
        handoff(tmp_path, session=sid[:12])
    assert dec.calls == [f.name]


def test_handoff_without_a_decoder_says_how_many_it_could_not_read(tmp_path):
    put("archived", 1, packed=True, rows=lines_for(tmp_path, UUID.format(1), "made-up goal"))
    f, unread = find(tmp_path)
    assert f is None and len(unread) == 1


def test_a_damaged_compressed_session_is_counted_not_taken_as_nothing(dec, tmp_path):
    bad = put("sessions", 1, packed=True, rows=lines_for(tmp_path, UUID.format(1), "made-up goal"))
    dec.outcome = {bad.name: ("fail", "corrupt")}
    f, unread = find(tmp_path)
    assert f is None and unread == [bad.name]


def test_print_keeps_the_before_this_session_line_for_a_compressed_file(tmp_path, monkeypatch):
    from ccx import takeover
    from ccx.commands import memory
    seen = []
    monkeypatch.setattr(takeover, "took_over_from", lambda p, agent, sid: seen.append(sid) or {
        "from": "claude", "session": "11111111-2222-4333-8444-555555555555"})
    monkeypatch.setattr(takeover, "known", lambda x: True)
    # real zstd bytes, not plain lines: the id can only come from the name, as with a real compressed file
    f = put("archived", 7, packed=True, raw=raw_zstd(text(lines_for(tmp_path, UUID.format(7), "x")).encode()))
    assert not f.read_bytes().startswith(b"{")
    out = memory._printed("body", "codex", f)
    assert seen == [UUID.format(7)] and "## Before this session" in out


def test_a_real_decoder_reads_a_real_compressed_archived_session(tmp_path, monkeypatch):
    if zstdlines._py_zstd() is None:
        _need_node()
    monkeypatch.setenv("CCX_ZSTD_DECODER", "auto")
    rolloutcache.forget()
    work = tmp_path / "w"
    work.mkdir()
    put("archived", 1, packed=True, raw=raw_zstd(text(lines_for(work, UUID.format(1), "made-up goal")).encode()))
    bad = put("archived", 2, packed=True, raw=b"\x28\xb5\x2f\xfd not really zstd", age_days=1)
    f, unread = find(work)
    assert f is not None and f.name.endswith(UUID.format(1) + ".jsonl.zst") and unread == []
    assert transcript.read_codex(f)["users"] == ["made-up goal"]
    put("sessions", 3, packed=True, raw=raw_zstd(text(rollout(UUID.format(3))).encode()))
    seen, unread = events(compressed=True)
    assert seen == [UUID.format(3)]                          # the archived good one has no usage lines
    assert unread == [bad.name]                              # the damaged one is said, not taken as zero
    rolloutcache.forget()


def test_nothing_is_written_beside_the_session_files(fake, tmp_path):
    put("archived", 1, packed=True, rows=lines_for(tmp_path, UUID.format(1), "x"))
    put("sessions", 2, packed=True)
    before = sorted(p.relative_to(home()) for p in home().rglob("*"))
    events(compressed=True)
    find(tmp_path)
    assert sorted(p.relative_to(home()) for p in home().rglob("*")) == before
