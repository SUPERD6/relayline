"""#904 + #961: usage and handoff find Codex sessions that are compressed (rollout-*.jsonl.zst) or archived
(<CODEX_HOME>/archived_sessions/) through one finder (usage.codex_rollouts); a file that cannot be read is counted and
said, not taken as zero. Only made-up files under the test's own CODEX_HOME; most tests use the stand-in decoder of
test_zstd_usage_904 (the ".zst" holds plain lines), one uses a real one and skips without it."""
from __future__ import annotations

import os
import time
from pathlib import Path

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
    if age_days:
        t = time.time() - age_days * 86400
        os.utime(f, (t, t))
    return f


def events(**kw):
    unread: list = []
    ev, _ = usage.codex_events(time.time() - 30 * 86400, set(), unread=unread, **kw)
    return [e["session"] for e in ev], unread


# ------------------------------------------------------------------ the one finder
def test_one_file_per_session_plain_first_sessions_first():
    put("sessions", 1, packed=True)                         # only compressed
    put("sessions", 2, packed=False)
    put("sessions", 2, packed=True)                         # both, same folder
    put("archived", 3, packed=False)                        # archived, plain
    put("archived", 4, packed=True)                         # archived, compressed
    put("sessions", 5, packed=True)
    put("archived", 5, packed=False)                        # compressed active, plain archived: the plain one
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
def lines_for(folder: Path, sid: str, said: str) -> list[dict]:
    return [{"timestamp": "2026-10-22T00:00:00Z", "type": "session_meta",
             "payload": {"id": sid, "cwd": str(folder.resolve()), "originator": "codex_desktop"}},
            {"timestamp": "2026-10-22T00:00:01Z", "type": "event_msg",
             "payload": {"type": "user_message", "message": said}},
            {"timestamp": "2026-10-22T00:00:02Z", "type": "event_msg",
             "payload": {"type": "agent_message", "message": "made-up answer"}}]


def find(folder, **kw):
    unread: list = []
    f = transcript.find_session("codex", folder, set(), unread=unread, compressed=True, **kw)
    return f, unread


def test_handoff_finds_a_compressed_session_of_this_folder(fake, tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    put("sessions", 1, packed=False, rows=lines_for(tmp_path, UUID.format(1), "elsewhere"), age_days=2)
    put("sessions", 2, packed=True, rows=lines_for(tmp_path / "other", UUID.format(2), "not this folder"))
    mine = put("archived", 3, packed=True, rows=lines_for(work, UUID.format(3), "made-up goal"), age_days=1)
    f, unread = find(work)
    assert f == mine and unread == []
    d = transcript.read_codex(f)
    assert d["users"] == ["made-up goal"] and d["session"] == UUID.format(3) and "not_read_in_full" not in d
    # without asking for it (a hook), nothing compressed or archived is opened, as before
    fake.calls.clear()
    assert transcript.find_session("codex", work, set()) is None and fake.calls == []


def test_handoff_by_session_id_reads_an_archived_compressed_file(fake, tmp_path):
    f = put("archived", 4, packed=True, rows=lines_for(tmp_path, UUID.format(4), "made-up goal"))
    got, unread = find(tmp_path / "anywhere", session=UUID.format(4))
    assert got == f and unread == [] and fake.calls == []    # found by name: not opened to look
    assert transcript.read_codex(got)["users"] == ["made-up goal"]


def test_handoff_without_a_decoder_says_how_many_it_could_not_read(tmp_path):
    put("archived", 1, packed=True, rows=lines_for(tmp_path, UUID.format(1), "made-up goal"))
    f, unread = find(tmp_path)
    assert f is None and len(unread) == 1


def test_a_damaged_compressed_session_is_counted_not_taken_as_nothing(fake, tmp_path):
    bad = put("sessions", 1, packed=True, rows=lines_for(tmp_path, UUID.format(1), "made-up goal"))
    fake.outcomes = {bad.name: ("fail", "corrupt")}
    f, unread = find(tmp_path)
    assert f is None and unread == [bad.name]
    fake.outcomes = {bad.name: ("partial", "truncated")}
    f, unread = find(tmp_path)
    assert f == bad
    assert transcript.read_codex(f)["not_read_in_full"] == "truncated"


def test_handoff_command_reads_an_archived_compressed_session(fake, tmp_path, monkeypatch):
    from ccx.commands.memory import transcript_handoff
    from ccx.config import paths
    work = tmp_path / "proj"
    work.mkdir()
    put("archived", 1, packed=True, rows=lines_for(work, UUID.format(1), "made-up goal for the handoff"))
    unread: list = []
    src = transcript_handoff(paths(), work, "codex", None, None, use_model=False, where=work, unread=unread)
    assert src is not None and src[0].name.endswith(".zst") and unread == []
    assert "made-up goal for the handoff" in src[1]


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
