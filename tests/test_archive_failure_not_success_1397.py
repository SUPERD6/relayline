"""Failed archive/restore operations remain retryable, including within one run (#1397)."""
import ctypes
import errno
import json
import os
import shutil
import sys
from contextlib import contextmanager, nullcontext
from pathlib import Path
from unittest import mock

from test_archive_after_run import ArchiveEnv
from ccx import archive, ledger, sessionguard
from ccx.config import Paths


class PosixFiles:
    """Exercise the POSIX move branch without changing pathlib's host platform."""
    name = "posix"

    def __getattr__(self, name):
        return getattr(os, name)


@contextmanager
def posix_writer(live):
    if os.name != "nt":
        with live.open("ab", buffering=0) as stream:
            yield stream.write
        return
    # A Windows open handle can prevent removal. Keep a writer's view of the same file via another name.
    writer = live.with_suffix(".writer")
    os.link(live, writer)

    def append(data):
        with writer.open("ab") as stream:
            stream.write(data)

    with mock.patch.object(archive, "os", PosixFiles()):
        yield append


@contextmanager
def across_volumes(saved):
    """The archive and the live directory are on different volumes. Local publication still works."""
    def cross_device(op):
        def move(src, dst, **kwargs):
            if Path(src) == saved:
                raise OSError(errno.EXDEV, "cross-device move")
            return op(src, dst, **kwargs)
        return move

    with (mock.patch.object(archive, "_posix_rename_new", cross_device(archive._posix_rename_new)),
          mock.patch.object(os, "rename", cross_device(os.rename)),
          mock.patch.object(os, "link", cross_device(os.link))):
        yield


@contextmanager
def no_hard_links(platform):
    """Use the host's exclusive rename on Linux/macOS. Emulate those libc calls on Windows."""
    with (mock.patch.object(archive, "os", PosixFiles()),
          mock.patch.object(os, "link", side_effect=OSError(errno.EOPNOTSUPP, "no links"))):
        if os.name != "nt":
            assert platform == sys.platform
            yield
            return

        def rename(*args):
            if platform == "darwin":
                src, dst, flag = args
                assert flag == 4  # RENAME_EXCL
            else:
                cwd1, src, cwd2, dst, flag = args
                assert cwd1 == cwd2 == -100 and flag == 1  # AT_FDCWD, RENAME_NOREPLACE
            try:
                os.rename(os.fsdecode(src), os.fsdecode(dst))  # already exclusive on Windows
            except OSError as e:
                ctypes.set_errno(e.errno)
                return -1
            return 0

        name = "renamex_np" if platform == "darwin" else "renameat2"
        libc = mock.Mock(spec=[name])
        getattr(libc, name).side_effect = rename
        with mock.patch.object(sys, "platform", platform), mock.patch.object(ctypes, "CDLL", return_value=libc):
            yield


@contextmanager
def interrupted_copy():
    def breaks_off(src, dst, **kwargs):
        Path(dst).write_bytes(Path(src).read_bytes()[:6])
        raise OSError("disk full")

    # A same-volume rename or hard link would bypass the interrupted copy.
    with (mock.patch.object(archive, "_posix_rename_new", side_effect=OSError(errno.EXDEV, "cross-device move")),
          mock.patch.object(os, "rename", side_effect=OSError("cross-device move")),
          mock.patch.object(os, "link", side_effect=OSError(errno.EXDEV, "cross-device move")),
          mock.patch.object(archive.shutil, "copyfile", breaks_off),
          mock.patch.object(archive.shutil, "copy2", breaks_off)):
        yield


class TestArchiveFailure(ArchiveEnv):
    def setUp(self):
        super().setUp()
        self.p = Paths(self.hub)
        fake = self.work / "codex.py"
        fake.write_text(
            "import json, os, sys\n"
            "with open(os.environ['FAKE_LOG'], 'a', encoding='utf-8') as f:\n"
            "    f.write(json.dumps({'argv': sys.argv[1:]}) + '\\n')\n"
            "if sys.argv[2] == os.environ.get('FAIL_SESSION'):\n"
            "    sys.exit(7)\n", encoding="utf-8")
        self.env["CCX_CODEX_BIN"] = str(fake)
        self.no_cli = {"CCX_CODEX_BIN": "", "PATH": str(self.home_codex), "CCX_NO_LOCATE": "1"}

    def candidate(self, rid, *sessions, agent="codex"):
        rec = {"run_id": rid, "state": "finished", "to": agent, "session_id": sessions[-1],
               "attempts": [{"agent": agent, "session_id": sid} for sid in sessions]}
        d = self.p.runs / rid
        d.mkdir(parents=True)
        ledger.write_record(d, rec)
        with self.p.ledger.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"run_id": rid, "ts": 1, "to": agent, "sessions": sessions, "usage4": {}}) + "\n")
        return rec

    def test_archive_retries_only_failed_sessions_including_shared_runs(self):
        self.candidate("mixed", "first", "retry")
        self.candidate("shared", "retry")
        self.candidate("done", "last")
        r = self.ccx("archive", "--apply", env={"FAIL_SESSION": "retry"})
        assert archive.archived_ids(self.p) == {"done"}
        assert r.returncode != 0
        assert {e["run_id"] for e in json.loads(r.stdout)["failed"]} == {"mixed", "shared"}
        assert self.codex_calls("archive") == ["first", "retry", "last"]
        self.go("archive", "--apply", code=0)
        assert self.codex_calls("archive")[3:] == ["retry"]
        assert archive.archived_ids(self.p) == {"mixed", "shared", "done"}
        self.go("archive", "--restore", "mixed", code=0)
        assert self.codex_calls("unarchive") == ["first", "retry"]

    def test_retry_by_id_does_not_repeat_an_already_archived_run(self):
        self.candidate("done", "first")
        self.candidate("other", "retry")
        args = ("archive", "done", "other", "--apply")
        assert self.ccx(*args, env={"FAIL_SESSION": "retry"}).returncode != 0
        self.go(*args, code=0)
        assert self.codex_calls("archive") == ["first", "retry", "retry"]
        assert [e["run_id"] for e in self.archived()].count("done") == 1

    def test_missing_cli_leaves_archive_and_restore_retryable(self):
        self.candidate("run", "sid")
        r = self.ccx("archive", "--apply", env=self.no_cli)
        assert not archive.archived_ids(self.p)
        assert r.returncode != 0 and "not found" in r.stdout
        assert self.calls() == []
        self.go("archive", "--apply", code=0)
        assert self.codex_calls("archive") == ["sid"]
        r = self.ccx("archive", "--restore", "run", env=self.no_cli)
        assert r.returncode != 0 and "not found" in r.stdout
        assert not any(e.get("restored") for e in self.archived())
        self.go("archive", "--restore", "run", code=0)
        assert self.codex_calls("unarchive") == ["sid"]

    def test_failed_rearchive_keeps_the_pending_restore(self):
        self.candidate("run", "sid")
        self.go("archive", "--apply", code=0)
        self.go("archive", "--restore", "run", env=self.no_cli, code=1)
        retry = self.go("archive", "run", "--apply", env=self.no_cli, code=1)
        assert not retry["archived"] and not archive.archived_ids(self.p)
        assert self.archived()[-1]["archive_failed"] == ["sid"]
        self.go("archive", "--restore", "run", code=0)
        assert self.codex_calls("unarchive") == ["sid"]
        assert not archive.archived_ids(self.p)

    def test_failed_rearchive_does_not_make_new_failures_restorable(self):
        self.candidate("run", "pending", "never-archived")
        self.go("archive", "--apply", env={"FAIL_SESSION": "never-archived"}, code=1)
        self.go("archive", "--restore", "run", env=self.no_cli, code=1)
        for _ in range(2):
            self.go("archive", "run", "--apply", env=self.no_cli, code=1)
        with mock.patch.dict(os.environ, self.env):
            assert archive.bring_back(self.p, "never-archived") is None
            result = archive.bring_back(self.p, "pending")
            assert result and result["restored"]
        assert self.codex_calls("unarchive") == ["pending"]

    def test_confirmed_rearchive_clears_the_failed_unarchive_for_shared_runs(self):
        self.candidate("a", "shared")
        self.candidate("b", "shared")
        self.go("archive", "--apply", code=0)
        self.go("archive", "--restore", "a", env=self.no_cli, code=1)
        self.go("archive", "b", "--apply", code=0)
        self.go("archive", "a", "--apply", code=0)
        assert self.codex_calls("archive") == ["shared", "shared"]

    def test_restore_retries_only_failed_sessions(self):
        self.candidate("run", "first", "retry")
        self.go("archive", "--apply", code=0)
        r = self.ccx("archive", "--restore", "run", env={"FAIL_SESSION": "retry"})
        assert not any(e.get("restored") for e in self.archived())
        assert r.returncode != 0
        result = json.loads(r.stdout)
        assert [e["session"] for e in result["restored"]] == ["first"]
        assert [e["session"] for e in result["failed"]] == ["retry"]
        assert self.codex_calls("unarchive") == ["first", "retry"]
        assert archive.archived_ids(self.p) == {"run"}
        with mock.patch.dict(os.environ, self.env):
            assert archive.bring_back(self.p, "first") is None
        self.go("archive", "--restore", "run", code=0)
        assert self.codex_calls("unarchive")[2:] == ["retry"]
        assert self.archived()[-1]["restored"] is True
        assert not archive.archived_ids(self.p)

    def test_linked_restore_retry_keeps_a_recoverable_original(self):
        live, saved = self.archived_transcript(b"original")
        identity = saved.stat()
        os.link(saved, live)  # a previous publication stopped before releasing its source
        incoming = live.with_suffix(".incoming")
        incoming.write_bytes(b"new session")
        unlink = os.unlink

        def publish_other_session(path, **kwargs):
            if Path(path).suffix == ".bak" and incoming.exists():
                os.replace(incoming, live)
            return unlink(path, **kwargs)

        with mock.patch.object(archive, "os", PosixFiles()), mock.patch.object(os, "unlink", publish_other_session):
            result = archive.restore(self.p, "run")
        if incoming.exists():  # retirement kept the backup instead of deleting it
            os.replace(incoming, live)
        [backup] = saved.parent.glob("*.bak")
        assert os.path.samestat(identity, backup.stat()) and backup.read_bytes() == b"original"
        assert live.read_bytes() == b"new session" and not saved.exists()
        assert str(backup) in result["restored"][0]["action"]

    def test_reusing_a_sibling_does_not_end_partial_restore_protection(self):
        mixed = self.candidate("mixed", "x", "y")
        mixed["attempts"][1]["agent"] = "claude"
        ledger.write_record(self.p.runs / "mixed", mixed)
        live = self.home_claude / "projects" / "project" / "y.jsonl"
        live.parent.mkdir(parents=True)
        live.write_bytes(b"content")
        saved = self.home_claude / "ccx-archive" / "project" / live.name
        with mock.patch.dict(os.environ, self.env):
            assert archive.archive(self.p, ["mixed"], apply=True)["archived"] == 1
            aside = saved.rename(saved.with_suffix(".away"))
            result = archive.restore(self.p, "mixed")
            assert [s["session"] for s in result["restored"]] == ["x"]
            assert [s["session"] for s in result["failed"]] == ["y"]
            aside.rename(saved)
            self.candidate("sibling", "y", agent="claude")
            assert archive.archive(self.p, ["sibling"], apply=True)["archived"] == 1
            self.candidate("other", "x")
            assert archive.auto(self.p) == 0
            assert self.codex_calls("archive") == ["x"]
            assert archive.restore(self.p, "mixed")["restored"]
            assert live.read_bytes() == b"content"
            assert archive.archive(self.p, ["other"], apply=True, startup=True)["archived"] == 1
            assert self.codex_calls("archive") == ["x", "x"]

    def test_restore_retry_excludes_a_session_archived_after_the_request(self):
        self.candidate("mixed", "x", "y", "w", "z")
        blocked = {"z"}

        def fake(verb, sid):
            return sid not in blocked, "busy"

        with mock.patch.dict(os.environ, self.env), mock.patch.object(archive, "_codex", side_effect=fake) as cli:
            assert archive.archive(self.p, ["mixed"], apply=True)["failed"]
            blocked = {"y", "w"}
            first = archive.restore(self.p, "mixed")
            assert [item["session"] for item in first["restored"]] == ["x"]
            assert [item["session"] for item in first["failed"]] == ["y", "w"]
            cli.reset_mock()
            assert archive.auto(self.p) == 0
            assert cli.call_args_list == [mock.call("archive", "z")]
            assert not archive.archived_ids(self.p)
            blocked = {"w"}
            cli.reset_mock()
            retry = archive.restore(self.p, "mixed")
            assert cli.call_args_list == [mock.call("unarchive", "y"), mock.call("unarchive", "w")]
            assert [row["session"] for row in retry["failed"]] == ["w"]
            blocked.clear()
            assert [row["session"] for row in archive.restore(self.p, "mixed")["restored"]] == ["w"]
            assert archive.bring_back(self.p, "x") is None
            assert archive.bring_back(self.p, "w") is None
            assert [row["session"] for row in archive.restore(self.p, "mixed")["restored"]] == ["z"]
            assert archive.bring_back(self.p, "z") is None

    def test_startup_retries_unrelated_sessions_but_waits_for_a_pending_restore(self):
        self.candidate("first", "x")
        self.candidate("shared", "x", "z")
        with mock.patch.dict(os.environ, self.env):
            assert archive.archive(self.p, ["first"], apply=True)["archived"] == 1
            with mock.patch.dict(os.environ, FAIL_SESSION="z"):
                assert archive.archive(self.p, ["shared"], apply=True)["failed"]
            with mock.patch.dict(os.environ, FAIL_SESSION="x"):
                assert archive.restore(self.p, "first")["failed"]
            assert archive.auto(self.p) == 0
            assert self.codex_calls("archive") == ["x", "z", "z"]
            assert "shared" not in archive.archived_ids(self.p)
            before = self.archived()
            assert archive.auto(self.p) == 0
            assert self.archived() == before
            assert archive.restore(self.p, "first")["restored"]
            assert archive.archive(self.p, ["shared"], apply=True, startup=True)["archived"] == 1
            assert self.codex_calls("archive") == ["x", "z", "z", "x"]
            assert "shared" in archive.archived_ids(self.p)

    def test_startup_does_not_rearchive_a_session_during_a_partial_restore(self):
        mixed = self.candidate("mixed", "x", "y")
        mixed["attempts"][1]["agent"] = "claude"
        ledger.write_record(self.p.runs / "mixed", mixed)
        self.candidate("shared", "x")
        live = self.home_claude / "projects" / "project" / "y.jsonl"
        live.parent.mkdir(parents=True)
        live.write_bytes(b"full")
        saved = self.home_claude / "ccx-archive" / "project" / live.name
        with mock.patch.dict(os.environ, self.env):
            assert archive.archive(self.p, ["mixed", "shared"], apply=True)["archived"] == 2
            aside = saved.rename(saved.with_suffix(".away"))
            result = archive.restore(self.p, "mixed")
            assert [s["session"] for s in result["restored"]] == ["x"]
            assert [s["session"] for s in result["failed"]] == ["y"]
            before = self.archived()
            self.candidate("other", "z")
            archive.auto(self.p)
            assert self.codex_calls("archive") == ["x", "z"]
            assert [e for e in self.archived() if e["run_id"] != "other"] == before
            aside.rename(saved)
            restored = archive.restore(self.p, "mixed")
        assert [s["session"] for s in restored["restored"]] == ["y"]
        assert self.codex_calls("unarchive") == ["x"] and live.read_bytes() == b"full"

    def test_startup_archives_a_continuation_with_an_archived_sibling(self):
        self.candidate("mixed", "x", "y")
        with mock.patch.dict(os.environ, self.env):
            assert archive.archive(self.p, ["mixed"], apply=True)["archived"] == 1
            sessionguard.start(self.p, {"session_id": "x", "to": "codex"}, lambda: self.candidate("next", "x"))
            assert self.codex_calls("unarchive") == ["x"]
            assert archive.auto(self.p) == 1
            assert archive.auto(self.p) == 0
            assert self.codex_calls("archive") == ["x", "y", "x"]
            assert archive.archived_ids(self.p) == {"mixed", "next"}
            assert [s["session"] for s in archive.restore(self.p, "mixed")["restored"]] == ["y"]
            assert archive.bring_back(self.p, "x")["run_id"] == "next"

    def test_startup_releases_only_completed_resume_retries(self):
        self.candidate("mixed", "x", "y", "z")
        with mock.patch.dict(os.environ, self.env):
            assert archive.archive(self.p, ["mixed"], apply=True)["archived"] == 1
            with mock.patch.dict(os.environ, self.no_cli):
                for sid in ("x", "y"):
                    assert archive.bring_back(self.p, sid)["failed"]
            self.candidate("next-x", "x")
            self.candidate("next-y", "y")
            assert archive.bring_back(self.p, "x")["restored"]
            assert archive.auto(self.p) == 1
            assert self.codex_calls("archive") == ["x", "y", "z", "x"]
            assert archive.bring_back(self.p, "y")["restored"]
            assert archive.auto(self.p) == 1
            assert self.codex_calls("archive") == ["x", "y", "z", "x", "y"]

    def test_pending_full_restore_still_protects_a_successful_single_retry(self):
        self.candidate("mixed", "x", "y")
        with mock.patch.dict(os.environ, self.env):
            assert archive.archive(self.p, ["mixed"], apply=True)["archived"] == 1
            with mock.patch.dict(os.environ, self.no_cli):
                assert len(archive.restore(self.p, "mixed")["failed"]) == 2
            self.candidate("next", "x")
            assert archive.bring_back(self.p, "x")["restored"]
            assert archive.auto(self.p) == 0
            assert self.codex_calls("archive") == ["x", "y"]
            assert archive.bring_back(self.p, "y")["restored"]
            assert archive.auto(self.p) == 2
            assert self.codex_calls("archive") == ["x", "y", "x", "y"]

    def test_rearchiving_a_shared_session_does_not_reopen_a_completed_restore(self):
        self.candidate("mixed", "x", "y")
        self.candidate("shared", "y")
        with mock.patch.dict(os.environ, self.env):
            assert archive.archive(self.p, ["mixed", "shared"], apply=True)["archived"] == 2
            with mock.patch.dict(os.environ, {"FAIL_SESSION": "y"}):
                assert archive.restore(self.p, "mixed")["failed"]
            assert archive.restore(self.p, "shared")["restored"]
            assert archive.archive(self.p, ["shared"], apply=True)["archived"] == 1
            self.candidate("next", "x")
            assert archive.auto(self.p) == 1
            assert self.codex_calls("archive") == ["x", "y", "y", "x"]

    def test_missing_archived_transcript_is_not_restored(self):
        self.candidate("run", "sid", agent="claude")
        original = self.home_claude / "projects" / "project" / "sid.jsonl"
        assert self.ccx("archive", "--apply").returncode != 0
        assert not archive.archived_ids(self.p)
        original.parent.mkdir(parents=True)
        original.write_text("{}\n", encoding="utf-8")
        self.go("archive", "--apply", code=0)
        saved = self.home_claude / "ccx-archive" / "project" / original.name
        aside = saved.rename(saved.with_suffix(".aside"))
        r = self.ccx("archive", "--restore", "run")
        assert not any(e.get("restored") for e in self.archived())
        assert r.returncode != 0 and "moved back" not in r.stdout
        assert not original.exists()
        aside.rename(saved)
        self.go("archive", "--restore", "run", code=0)
        assert original.read_text(encoding="utf-8") == "{}\n"
        assert self.archived()[-1]["restored"] is True

    def test_missing_shared_transcript_cannot_be_reused_or_lose_its_restore_owner(self):
        original, saved = self.archived_transcript(b"complete")
        self.candidate("other", "sid", agent="claude")
        aside = saved.rename(saved.with_suffix(".away"))
        self.go("archive", "--restore", "run", code=1)
        result = self.go("archive", "other", "--apply", code=1)
        assert not result["archived"] and result["failed"][0]["session"] == "sid"
        assert not archive.archived_ids(self.p)
        assert set(archive.finished_runs(self.p)) == {"run", "other"}
        self.go("archive", "--apply", code=1)
        assert not original.exists() and not saved.exists()
        aside.rename(saved)
        result = archive.bring_back(self.p, "sid")
        assert result["run_id"] == "run" and result["restored"]
        assert original.read_bytes() == b"complete"
        self.go("archive", "--apply", code=0)
        assert archive.archived_ids(self.p) == {"run", "other"}

    def test_missing_archive_with_a_new_live_file_is_not_already_archived(self):
        original, saved = self.archived_transcript(b"complete")
        aside = saved.rename(saved.with_suffix(".away"))
        original.write_bytes(b"new")
        result = archive.archive(self.p, ["run"], apply=True)
        assert result["failed"] and not result["archived"]
        assert original.read_bytes() == b"new" and not saved.exists()
        aside.rename(saved)
        assert archive.restore(self.p, "run")["failed"]
        assert original.read_bytes() == b"new" and saved.read_bytes() == b"complete"

    def test_shared_archive_cannot_hide_a_live_transcript_after_a_failed_restore(self):
        live, saved = self.archived_transcript(b"old")
        self.candidate("other", "sid", agent="claude")
        live.write_bytes(b"new")
        assert archive.restore(self.p, "run")["failed"]
        for ids in (["other"], ["run", "other"], ["other", "run"]):
            result = archive.archive(self.p, ids, apply=True)
            assert [r["run_id"] for r in result["failed"]] == ids
            assert not result["archived"] and not archive.archived_ids(self.p)
            assert set(archive.finished_runs(self.p)) == {"run", "other"}
            assert live.read_bytes() == b"new" and saved.read_bytes() == b"old"
        aside = live.rename(live.with_suffix(".aside"))
        assert archive.bring_back(self.p, "sid")["run_id"] == "run"
        assert live.read_bytes() == b"old" and aside.read_bytes() == b"new"
        self.go("archive", "--apply", code=0)
        assert archive.archived_ids(self.p) == {"run", "other"}

    def test_a_matching_live_copy_still_needs_an_explicit_restore_before_reuse(self):
        live, saved = self.archived_transcript(b"same")
        self.candidate("other", "sid", agent="claude")
        live.write_bytes(b"same")
        assert not archive.archived_ids(self.p)
        result = self.go("archive", "other", "--apply", code=1)
        assert result["failed"] and live.read_bytes() == saved.read_bytes() == b"same"
        assert archive.restore(self.p, "run")["restored"]
        [backup] = saved.parent.glob("*.bak")
        live.write_bytes(b"continued")
        self.go("archive", "--apply", code=0)
        assert saved.read_bytes() == b"continued" and backup.read_bytes() == b"same"

    @contextmanager
    def change_after_read(self, target, *, replace=False):
        """A handle can still read the original after the path changes. Close it before moving on Windows."""
        op = Path.open
        aside = target.with_suffix(".aside")

        @contextmanager
        def reading():
            with op(target, "rb", buffering=0) as stream:
                yield stream
            target.rename(aside)
            if replace:
                target.write_bytes(b"other")

        def opened(path, *args, **kwargs):
            if path == target and args == ("rb",) and not aside.exists():
                return reading()
            return op(path, *args, **kwargs)

        with mock.patch.object(Path, "open", opened):
            yield aside
        assert aside.read_bytes() == b"original"

    def test_check_archive_path_after_reading_the_first_move(self):
        for run in ("a", "b"):
            self.candidate(run, "sid", agent="claude")
        live = self.home_claude / "projects" / "project" / "sid.jsonl"
        saved = self.home_claude / "ccx-archive" / "project" / live.name
        live.parent.mkdir(parents=True)
        live.write_bytes(b"original")
        with self.change_after_read(saved) as aside:
            result = archive.archive(self.p, ["a", "b"], apply=True)
        assert result["archived"] == 0 and not archive.archived_ids(self.p)
        assert [row["run_id"] for row in result["failed"]] == ["a", "b"]
        assert not saved.exists()
        if live.exists():  # a link or copy can leave a backup to put back
            assert live.read_bytes() == b"original"
        else:
            aside.rename(live)
        assert archive.archive(self.p, ["a", "b"], apply=True)["archived"] == 2

    def test_recheck_reused_archive_path_after_reading(self):
        live, saved = self.archived_transcript(b"original")
        self.candidate("other", "sid", agent="claude")
        with self.change_after_read(saved) as aside:
            result = archive.archive(self.p, ["other"], apply=True)
        assert not result["archived"] and result["failed"] and not archive.archived_ids(self.p)
        aside.rename(saved)
        assert archive.archive(self.p, ["other"], apply=True)["archived"] == 1
        assert not live.exists()

    def test_replaced_shared_archive_cannot_settle_another_run_in_the_batch(self):
        live, saved = self.archived_transcript(b"original")
        for rid in ("second", "third"):
            self.candidate(rid, "sid", agent="claude")
        with self.change_after_read(saved, replace=True) as aside:
            result = archive.archive(self.p, ["second", "third"], apply=True)
        assert not result["archived"]
        assert [row["run_id"] for row in result["failed"]] == ["second", "third"]
        assert not archive.archived_ids(self.p)
        assert not live.exists() and saved.read_bytes() == b"other"
        other = saved.rename(saved.with_suffix(".other"))
        aside.rename(saved)
        assert archive.archive(self.p, ["third", "second"], apply=True)["archived"] == 2
        assert archive.restore(self.p, "third")["restored"]
        assert live.read_bytes() == b"original" and other.read_bytes() == b"other"

    def test_retry_and_restore_remember_the_original_after_a_failed_legacy_reuse(self):
        live, saved = self.archived_transcript(b"original")
        # A journal written before the file check only knows the location.
        entry = self.archived()[-1]
        old = {"run_id": entry["run_id"], "sessions": entry["sessions"]}
        archive._log(self.p).write_text(json.dumps(old) + "\n", encoding="utf-8")
        self.candidate("other", "sid", agent="claude")
        with self.change_after_read(saved, replace=True) as aside:
            assert archive.archive(self.p, ["other"], apply=True)["failed"]
        assert archive.archive(self.p, ["other"], apply=True)["failed"]
        assert archive.restore(self.p, "run")["failed"]
        assert not live.exists() and saved.read_bytes() == b"other"
        other = saved.rename(saved.with_suffix(".other"))
        aside.rename(saved)
        assert archive.restore(self.p, "run")["restored"]
        assert live.read_bytes() == b"original" and other.read_bytes() == b"other"

    def test_new_archive_checks_the_saved_file_across_calls_even_before_first_reuse(self):
        live, saved = self.archived_transcript(b"original")
        self.candidate("other", "sid", agent="claude")
        aside = saved.rename(saved.with_suffix(".aside"))
        saved.write_bytes(b"unrelated")
        assert archive.restore(self.p, "run")["failed"]
        assert archive.archive(self.p, ["other"], apply=True)["failed"]
        assert not live.exists() and not archive.archived_ids(self.p)
        other = saved.rename(saved.with_suffix(".other"))
        aside.rename(saved)
        with saved.open("ab") as stream:
            stream.write(b" late")
        assert archive.restore(self.p, "run")["restored"]
        assert live.read_bytes() == b"original late" and other.read_bytes() == b"unrelated"

    def legacy_transcript(self):
        live, saved = self.archived_transcript(b"original")
        entry = self.archived()[-1]
        old = {"run_id": entry["run_id"], "sessions": entry["sessions"]}
        archive._log(self.p).write_text(json.dumps(old) + "\n", encoding="utf-8")
        return live, saved

    def test_direct_restore_pins_an_old_archive_even_when_the_live_file_conflicts(self):
        live, saved = self.legacy_transcript()
        live.write_bytes(b"existing")
        assert archive.restore(self.p, "run")["failed"]
        conflict = live.rename(live.with_suffix(".conflict"))
        aside = saved.rename(saved.with_suffix(".aside"))
        saved.write_bytes(b"other")
        result = archive.bring_back(self.p, "sid", agent="claude")
        assert result["failed"] and not result["restored"]
        assert not live.exists() and conflict.read_bytes() == b"existing"
        other = saved.rename(saved.with_suffix(".other"))
        aside.rename(saved)
        assert archive.restore(self.p, "run")["restored"]
        assert live.read_bytes() == b"original" and other.read_bytes() == b"other"

    def test_bad_legacy_path_does_not_repeat_a_successful_restore(self):
        bad = ["claude", "bad", str(self.home_claude / "project" / "bad.jsonl") + chr(0)]
        archive._record(self.p, {"run_id": "old", "sessions": [["codex", "first", None], bad]})
        with mock.patch.object(archive, "_codex", return_value=(True, "")) as tool:
            first = archive.restore(self.p, "old")
            assert [r["session"] for r in first["restored"]] == ["first"]
            assert [r["session"] for r in first["failed"]] == ["bad"]
            assert self.archived()[-1]["sessions"] == [bad]
            retry = archive.restore(self.p, "old")
            assert [r["session"] for r in retry["failed"]] == ["bad"] and not retry["restored"]
            tool.assert_called_once_with("unarchive", "first")

    def test_observation_preserves_the_last_run_for_older_readers(self):
        self.legacy_transcript()
        row = self.archived()[-1]
        archive._record(self.p, {**row, "why": "after_run"})
        archive.archive(self.p, None, apply=True)
        # Pre-#1397 readers index every row by run_id and restore from the last active row.
        rows = self.archived()
        assert rows[-1].get("observed_file_ids")
        active = {r["run_id"]: r for r in rows if not r.get("restored")}
        assert list(active) == ["run"]
        assert active["run"]["sessions"] == row["sessions"] and active["run"]["why"] == "after_run"
        assert archive.archived_ids(self.p, after_run=False) == set()

    def test_after_run_keeps_the_first_failed_shared_check_in_an_old_journal(self):
        live, saved = self.legacy_transcript()
        new = self.candidate("new", "sid", agent="claude")
        with mock.patch.dict(os.environ, {**self.env, "CCX_NO_AUTO_ARCHIVE": "0"}):
            with self.change_after_read(saved, replace=True) as aside:
                assert not archive.after_run(self.p, {**new, "verdict": {"ok": True}})
        assert archive.restore(self.p, "run")["failed"]
        assert not live.exists() and saved.read_bytes() == b"other" and aside.read_bytes() == b"original"

    def test_startup_cannot_reuse_a_replacement_seen_while_selecting_archives(self):
        live, saved = self.legacy_transcript()
        self.candidate("new", "sid", agent="claude")
        with mock.patch.dict(os.environ, self.env), self.change_after_read(saved, replace=True):
            assert archive.auto(self.p) == 0
        assert not archive.archived_ids(self.p)
        assert not live.exists() and saved.read_bytes() == b"other"

    def test_apply_without_ids_preserves_the_first_shared_check_in_an_old_journal(self):
        from ccx.commands import records
        live, saved = self.legacy_transcript()
        self.candidate("new", "sid", agent="claude")
        args = mock.Mock(restore=None, apply=True, run_ids=[], older_than=0)
        with mock.patch.object(records, "paths", return_value=self.p), mock.patch.object(records, "_out") as result:
            with self.change_after_read(saved, replace=True):
                assert records.cmd_archive(args) == 1
        assert not result.call_args.args[0]["archived"]
        assert not live.exists() and saved.read_bytes() == b"other"

    def test_rechecking_an_older_run_pins_the_file_without_changing_restore_owner(self):
        live, saved = self.legacy_transcript()
        self.candidate("owner", "sid", agent="claude")
        archive._record(self.p, {"run_id": "owner", "sessions": self.archived()[-1]["sessions"]})
        before = self.archived()
        archive.archive(self.p, ["run"])
        assert archive.archived_ids(self.p) == {"owner", "run"} and self.archived() == before
        assert not archive.archive(self.p, ["run"], apply=True)["archived"]
        pinned = self.archived()
        assert not archive.archive(self.p, ["run"], apply=True)["archived"] and self.archived() == pinned
        aside = saved.rename(saved.with_suffix(".aside"))
        saved.write_bytes(b"other")
        result = archive.bring_back(self.p, "sid")
        assert result["run_id"] == "owner" and result["failed"]
        assert not live.exists() and saved.read_bytes() == b"other"
        other = saved.rename(saved.with_suffix(".other"))
        aside.rename(saved)
        assert archive.restore(self.p, "owner")["restored"]
        assert live.read_bytes() == b"original" and other.read_bytes() == b"other"

    def test_recheck_restored_path_after_reading_without_taking_the_replacement(self):
        live, saved = self.archived_transcript(b"original")
        with self.change_after_read(live, replace=True) as aside:
            result = archive.restore(self.p, "run")
        assert result["failed"] and not result["restored"] and self.archived()[-1]["restore_failed"]
        assert live.read_bytes() == b"other"
        other = live.rename(live.with_suffix(".other"))
        if saved.exists():
            assert saved.read_bytes() == b"original"
        else:
            aside.rename(saved)
        assert archive.restore(self.p, "run")["restored"]
        assert live.read_bytes() == b"original" and other.read_bytes() == b"other"

    def test_first_archive_checks_access_before_confirming_shared_runs(self):
        for run in ("a", "b"):
            self.candidate(run, "sid", agent="claude")
        live = self.home_claude / "projects" / "project" / "sid.jsonl"
        saved = self.home_claude / "ccx-archive" / "project" / live.name
        live.parent.mkdir(parents=True)
        live.write_bytes(b"original")
        op = Path.open
        denied = saved

        def open_except_target(path, *args, **kwargs):
            if path == denied:
                raise PermissionError("cannot open published file")
            return op(path, *args, **kwargs)

        with mock.patch.object(Path, "open", open_except_target):
            result = archive.archive(self.p, ["a", "b"], apply=True)
            assert result["archived"] == 0 and not archive.archived_ids(self.p)
            assert [row["run_id"] for row in result["failed"]] == ["a", "b"]
        assert live.read_bytes() == b"original"
        assert all(e["archive_failed"] == ["sid"] and not e["sessions"] for e in self.archived())
        assert archive.archive(self.p, ["a", "b"], apply=True)["archived"] == 2
        denied = live
        with mock.patch.object(Path, "open", open_except_target):
            result = archive.restore(self.p, "a")
            assert result["failed"] and not result["restored"]
        assert self.archived()[-1]["restore_failed"] and saved.read_bytes() == b"original"
        assert archive.restore(self.p, "a")["restored"] and live.read_bytes() == b"original"
        assert not archive.archived_ids(self.p)

    def test_unreadable_archive_or_live_path_is_not_reusable(self):
        live, saved = self.archived_transcript(b"saved")
        self.candidate("other", "sid", agent="claude")

        def deny(path, op):
            def blocked(self, *args, **kwargs):
                if self == path:
                    raise PermissionError("access denied")
                return op(self, *args, **kwargs)
            return mock.patch.object(Path, op.__name__, blocked)

        for block in (deny(saved, Path.open), deny(live, Path.lstat)):
            with block:
                assert not archive.archived_ids(self.p)
                assert archive.archive(self.p, ["other"], apply=True)["failed"]
        assert not live.exists() and saved.read_bytes() == b"saved"
        assert archive.archive(self.p, ["other"], apply=True)["archived"] == 1
        assert archive.archived_ids(self.p) == {"run", "other"}

    def test_startup_stops_retrying_but_the_command_still_does(self):
        self.candidate("run", "sid")
        with mock.patch.dict(os.environ, {**self.env, "CCX_NO_AUTO_ARCHIVE": "0", "FAIL_SESSION": "sid"}):
            for _ in range(archive.AUTO_TRIES + 2):
                assert archive.auto(self.p) == 0
        assert self.codex_calls("archive") == ["sid"] * archive.AUTO_TRIES
        self.go("archive", "--apply", code=0)
        assert archive.archived_ids(self.p) == {"run"}

    def test_dsh_failure_does_not_mark_success(self):
        self.candidate("run", "sid", agent="dsh")
        workspace = Path(self.env["DSH_HOME"]) / "storages" / "workspace.json"
        workspace.parent.mkdir(parents=True)
        workspace.write_text("{}", encoding="utf-8")
        r = self.ccx("archive", "--apply")
        assert r.returncode != 0 and not archive.archived_ids(self.p)
        workspace.write_text('{"global":{"archivedSessionIds":[]}}', encoding="utf-8")
        self.go("archive", "--apply", code=0)
        workspace.write_text("{}", encoding="utf-8")
        r = self.ccx("archive", "--restore", "run")
        assert r.returncode != 0 and not any(e.get("restored") for e in self.archived())

    def test_after_run_and_startup_do_not_count_a_failure_as_archived(self):
        rec = self.candidate("run", "sid")
        rec["verdict"] = {"ok": True}
        with mock.patch.dict(os.environ, {**self.env, "CCX_NO_AUTO_ARCHIVE": "0", "FAIL_SESSION": "sid"}):
            assert not archive.after_run(self.p, rec)
            assert archive.auto(self.p) == 0
        assert not archive.archived_ids(self.p)
        self.go("archive", "--apply", code=0)
        assert self.codex_calls("archive") == ["sid", "sid", "sid"]

    def continued(self, agent):
        with mock.patch.dict(os.environ, {**self.env, "CCX_NO_AUTO_ARCHIVE": "0"}):
            a = self.candidate("a", "shared", agent=agent)
            assert archive.after_run(self.p, {**a, "verdict": {"ok": True}})
            assert archive.bring_back(self.p, "shared")["restored"]
            b = self.candidate("b", "shared", agent=agent)
            assert archive.after_run(self.p, {**b, "verdict": {"ok": True}})

    def test_claude_cleanup_after_continuation_reuses_the_latest_archive(self):
        original = self.home_claude / "projects" / "project" / "shared.jsonl"
        original.parent.mkdir(parents=True)
        original.write_text("continued\n", encoding="utf-8")
        self.continued("claude")
        self.go("archive", "--apply", code=0)
        assert not any(e.get("archive_failed") for e in self.archived())
        self.go("archive", "--restore", "a", code=0)
        assert original.read_text(encoding="utf-8") == "continued\n"
        assert not archive.archived_ids(self.p)

    def test_codex_startup_after_continuation_does_not_archive_twice(self):
        self.continued("codex")
        with mock.patch.dict(os.environ, self.env):
            archive.auto(self.p)
        self.go("archive", "--apply", code=0)
        assert self.codex_calls("archive") == ["shared", "shared"]
        assert self.codex_calls("unarchive") == ["shared"]

    def shared_restore(self):
        self.candidate("a", "first", "shared")
        self.candidate("b", "shared")
        self.go("archive", "--apply", code=0)
        self.go("archive", "--restore", "b", code=0)
        self.candidate("c", "shared")

    def test_shared_restore_invalidates_other_runs_on_explicit_archive(self):
        self.shared_restore()
        self.go("archive", "a", "b", "c", "--apply", code=0)
        assert self.codex_calls("archive") == ["first", "shared", "shared"]
        assert archive.archived_ids(self.p) == {"a", "b", "c"}

    def test_shared_restore_invalidates_other_runs_on_batch_archive(self):
        self.shared_restore()
        assert not archive.archived_ids(self.p)
        self.go("archive", "--apply", code=0)
        assert self.codex_calls("archive") == ["first", "shared", "shared"]
        assert archive.archived_ids(self.p) == {"a", "b", "c"}

    def test_partial_restore_drops_only_restored_sessions_across_runs(self):
        self.candidate("a", "done", "retry")
        self.candidate("b", "done")
        self.candidate("c", "retry")
        self.go("archive", "--apply", code=0)
        r = self.ccx("archive", "--restore", "a", env={"FAIL_SESSION": "retry"})
        assert r.returncode != 0
        assert archive.archived_ids(self.p) == {"a", "c"}
        self.go("archive", "--restore", "c", code=0)
        assert not archive.archived_ids(self.p)
        with mock.patch.dict(os.environ, self.env):
            assert archive.bring_back(self.p, "retry") is None
        assert self.codex_calls("unarchive") == ["done", "retry", "retry"]

    def test_failed_restore_of_an_older_run_does_not_take_ownership_of_a_shared_session(self):
        self.candidate("a", "shared", "other")
        self.candidate("b", "shared")
        self.go("archive", "a", "b", "--apply", code=0)
        failed = self.go("archive", "--restore", "a", env=self.no_cli, code=1)
        assert len(failed["failed"]) == 2
        with mock.patch.dict(os.environ, self.env):
            result = archive.bring_back(self.p, "shared")
        assert result["run_id"] == "b"
        assert self.codex_calls("unarchive") == ["shared"]
        self.go("archive", "--restore", "a", code=0)
        assert self.codex_calls("unarchive") == ["shared", "other"]

    def test_bring_back_restores_only_the_requested_session_of_a_mixed_run(self):
        self.candidate("mixed", "first", "next", "last")
        self.go("archive", "--apply", code=0)
        with mock.patch.dict(os.environ, self.env):
            result = archive.bring_back(self.p, "next")
            assert [s["session"] for s in result["restored"]] == ["next"]
            assert archive.bring_back(self.p, "next") is None
        assert not self.archived()[-1].get("restore_failed")
        assert not self.archived()[-1].get("restored")  # the run still has two archived sessions
        self.go("archive", "--restore", "mixed", code=0)
        assert self.codex_calls("unarchive") == ["next", "first", "last"]

    def same_id_across_agents(self):
        self.candidate("a", "sid")
        self.candidate("b", "sid", agent="claude")
        self.candidate("c", "sid")
        live = self.home_claude / "projects" / "project" / "sid.jsonl"
        live.parent.mkdir(parents=True)
        live.write_bytes(b"Claude")
        assert archive.archive(self.p, ["a", "b", "c"], apply=True)["archived"] == 3
        return live

    def test_bring_back_without_an_agent_uses_the_latest_archive_of_that_id(self):
        with mock.patch.dict(os.environ, self.env):
            live = self.same_id_across_agents()
            assert archive.bring_back(self.p, "sid")["run_id"] == "c"
            assert self.codex_calls("unarchive") == ["sid"] and not live.exists()
            assert archive.bring_back(self.p, "sid")["run_id"] == "b"
            assert live.read_bytes() == b"Claude"

    def test_resume_uses_the_actual_agent_and_never_an_unrelated_same_id(self):
        with mock.patch.dict(os.environ, self.env):
            live = self.same_id_across_agents()
            published = []
            for agent, to in ((None, "dsh"), ("claude", "codex"), (None, "claude"), (None, "codex")):
                sessionguard.start(self.p, {"agent": agent, "to": to, "session_id": "sid"},
                                   lambda: published.append([e["run_id"] for e in self.archived() if e.get("restored")]))
        assert published == [[], ["b"], ["b"], ["b", "c"]]
        assert live.read_bytes() == b"Claude" and self.codex_calls("unarchive") == ["sid"]

    def test_bring_back_failure_does_not_make_a_sibling_need_rearchiving(self):
        self.candidate("mixed", "requested", "other")
        self.go("archive", "--apply", code=0)
        with mock.patch.dict(os.environ, {**self.env, **self.no_cli}):
            assert archive.bring_back(self.p, "requested")["failed"]
        self.go("archive", "mixed", "--apply", code=0)
        assert self.codex_calls("archive") == ["requested", "other", "requested"]

    def test_legacy_journal_keeps_old_successes_and_skips_unreadable_rows(self):
        self.candidate("a", "existing")
        self.candidate("b", "unknown", agent="claude")
        self.candidate("c", "other")
        log = self.p.state / "archived.jsonl"
        before = (b'{"run_id":"a","sessions":[["codex","existing",null]],"why":"after_run"}\n'
                  b'{"run_id":"b","sessions":[]}\nnot-json\nnull\n{"irrelevant":1}\n'
                  b'{"run_id":"c"}\n')
        log.write_bytes(before)
        self.go("archive", "--apply", code=0)
        assert archive.auto(self.p) == 0
        assert archive.archived_ids(self.p, after_run=False) == {"b", "c"}
        assert log.read_bytes() == before
        assert self.calls() == []

    def test_legacy_empty_retry_does_not_remove_an_unrestored_session(self):
        self.candidate("run", "sid")
        log = self.p.state / "archived.jsonl"
        empty = b'{"run_id":"run","sessions":[]}\n'
        log.write_bytes(b'{"run_id":"run","sessions":[["codex","sid",null]]}\n' + empty)
        with mock.patch.dict(os.environ, self.env):
            assert archive.bring_back(self.p, "sid")["restored"]
            with log.open("ab") as f:
                f.write(empty)
            assert archive.bring_back(self.p, "sid") is None
        assert self.codex_calls("unarchive") == ["sid"]

    def test_dsh_without_a_desktop_has_nothing_to_archive(self):
        self.candidate("run", "sid", agent="dsh")
        result = self.go("archive", "--apply", code=0)
        assert not result["failed"] and not result["archived"]
        assert "not applicable" in result["sessions"][0]["action"]
        assert [e["sessions"] for e in self.archived()] == [[]]      # settled: not listed again
        assert not self.go("archive", "--apply", code=0)["sessions"]

    def test_invalid_dsh_id_elements_leave_workspace_and_retry_intact(self):
        self.candidate("run", "sid", agent="dsh")
        workspace = Path(self.env["DSH_HOME"]) / "storages" / "workspace.json"
        workspace.parent.mkdir(parents=True)
        for invalid in (b'[{}]', b'["other",123]'):
            before = b'{"global":{"archivedSessionIds":' + invalid + b'}}'
            workspace.write_bytes(before)
            assert archive.archive(self.p, ["run"], apply=True)["failed"]
            assert workspace.read_bytes() == before and not archive.archived_ids(self.p)
        workspace.write_bytes(b'{"global":{"archivedSessionIds":["other"]}}')
        self.go("archive", "--apply", code=0)
        assert json.loads(workspace.read_bytes())["global"]["archivedSessionIds"] == ["other", "sid"]

    def test_missing_dsh_workspace_does_not_settle_a_failed_archive(self):
        self.candidate("run", "sid", agent="dsh")
        workspace = Path(self.env["DSH_HOME"]) / "storages" / "workspace.json"
        workspace.parent.mkdir(parents=True)
        workspace.write_bytes(b"broken")
        self.go("archive", "--apply", code=1)
        workspace.rename(workspace.with_suffix(".away"))
        assert archive.auto(self.p) == 0
        assert self.archived()[-1]["archive_failed"] == ["sid"]
        assert self.archived()[-1]["tries"] == 1
        result = self.go("archive", "--apply", code=1)
        assert "never opened" not in result["failed"][0]["action"]
        assert not archive.archived_ids(self.p) and not workspace.exists()
        workspace.write_bytes(b'{"global":{"archivedSessionIds":[]}}')
        self.go("archive", "--apply", code=0)
        assert json.loads(workspace.read_bytes())["global"]["archivedSessionIds"] == ["sid"]

    def test_shared_dsh_retry_with_the_failed_run_first(self):
        self.check_shared_dsh_retry(["a", "b"])

    def test_shared_dsh_retry_with_the_other_run_first(self):
        self.check_shared_dsh_retry(["b", "a"])

    def test_shared_dsh_retry_in_a_separate_batch(self):
        self.check_shared_dsh_retry(["b"])

    def check_shared_dsh_retry(self, ids):
        for rid in ("a", "b"):
            self.candidate(rid, "sid", agent="dsh")
        workspace = Path(self.env["DSH_HOME"]) / "storages" / "workspace.json"
        workspace.parent.mkdir(parents=True)
        workspace.write_bytes(b"broken")
        assert archive.archive(self.p, ["a"], apply=True)["failed"]
        workspace.rename(workspace.with_suffix(".broken"))
        result = archive.archive(self.p, ids, apply=True)
        assert [r["run_id"] for r in result["failed"]] == ids
        assert not archive.archived_ids(self.p) and not workspace.exists()
        assert all(e.get("archive_failed") == ["sid"] for e in self.archived())
        workspace.write_bytes(b'{"global":{"archivedSessionIds":["other"]}}')
        assert archive.archive(self.p, ["b"], apply=True)["archived"] == 1
        with mock.patch.object(archive, "dsh_mark", side_effect=AssertionError("already archived")):
            assert not archive.archive(self.p, ["a"], apply=True)["failed"]
        assert archive.archived_ids(self.p) == {"a", "b"}
        assert json.loads(workspace.read_bytes())["global"]["archivedSessionIds"] == ["other", "sid"]
        assert archive.restore(self.p, "a")["restored"]
        assert json.loads(workspace.read_bytes())["global"]["archivedSessionIds"] == ["other"]
        assert not archive.archived_ids(self.p)

    def test_shared_dsh_rechecks_a_missing_workspace_across_restore_and_rearchive(self):
        for rid in ("a", "b"):
            self.candidate(rid, "sid", agent="dsh")
        workspace = Path(self.env["DSH_HOME"]) / "storages" / "workspace.json"
        workspace.parent.mkdir(parents=True)
        workspace.write_bytes(b'{"global":{"archivedSessionIds":[]}}')
        assert archive.archive(self.p, ["a"], apply=True)["archived"]
        aside = workspace.rename(workspace.with_suffix(".away"))
        assert archive.restore(self.p, "a")["failed"]
        assert archive.archive(self.p, ["b"], apply=True)["failed"]
        assert not archive.archived_ids(self.p)
        aside.rename(workspace)
        assert archive.restore(self.p, "a")["restored"]
        workspace.rename(aside)
        assert archive.archive(self.p, ["a"], apply=True)["failed"]
        aside.rename(workspace)
        self.go("archive", "--apply", code=0)
        assert archive.archived_ids(self.p) == {"a", "b"}
        assert json.loads(workspace.read_bytes())["global"]["archivedSessionIds"] == ["sid"]

    def test_dsh_retry_uses_the_session_and_agent_in_legacy_failures(self):
        self.candidate("a", "shared", agent="dsh")
        self.candidate("b", "shared", agent="dsh")
        self.candidate("different", "distinct", agent="dsh")
        self.candidate("codex", "distinct")
        log = self.p.state / "archived.jsonl"
        log.write_bytes(b'{"run_id":"a","sessions":[],"archive_failed":["shared"]}\n'
                        b'{"run_id":"codex","sessions":[],"archive_failed":["distinct"]}\n')
        result = archive.archive(self.p, ["different", "b"], apply=True)
        assert [r["run_id"] for r in result["failed"]] == ["b"]
        assert archive.archived_ids(self.p) == {"different"}

    def test_dsh_retry_keeps_the_failed_agent_when_the_original_run_is_gone(self):
        self.candidate("a", "shared", agent="dsh")
        self.candidate("b", "shared", agent="dsh")
        self.candidate("codex", "distinct")
        self.candidate("different", "distinct", agent="dsh")
        workspace = Path(self.env["DSH_HOME"]) / "storages" / "workspace.json"
        workspace.parent.mkdir(parents=True)
        workspace.write_bytes(b"broken")
        with mock.patch.dict(os.environ, self.no_cli):
            assert len(archive.archive(self.p, ["a", "codex"], apply=True)["failed"]) == 2
        workspace.rename(workspace.with_suffix(".away"))
        for rid in ("a", "codex"):
            record = self.p.runs / rid / "run.json"
            record.rename(record.with_suffix(".away"))
        result = archive.archive(self.p, ["different", "b"], apply=True)
        assert [r["run_id"] for r in result["failed"]] == ["b"]
        assert archive.archived_ids(self.p) == {"different"}

    def test_unreadable_legacy_attempts_cannot_confirm_a_shared_dsh_success(self):
        self.candidate("a", "sid", agent="dsh")
        self.candidate("b", "sid", agent="dsh")
        (self.p.state / "archived.jsonl").write_bytes(b'{"run_id":"a","archive_failed":["sid"]}\n')
        (self.p.runs / "a" / "run.json").write_bytes(b'{"attempts":[null]}')
        assert archive.archive(self.p, ["b"], apply=True)["failed"]
        assert not archive.archived_ids(self.p)

    def test_shared_dsh_checks_the_queue_and_the_returned_workspace(self):
        for rid in ("a", "b"):
            self.candidate(rid, "sid", agent="dsh")
        workspace = Path(self.env["DSH_HOME"]) / "storages" / "workspace.json"
        workspace.parent.mkdir(parents=True)
        empty = b'{"global":{"archivedSessionIds":[]}}'
        workspace.write_bytes(empty)
        with mock.patch.dict(os.environ, {"CCX_DSH_DESKTOP": "open"}):
            assert archive.archive(self.p, ["a"], apply=True)["archived"]
            assert archive.archived_ids(self.p) == {"a"} and workspace.read_bytes() == empty
        with mock.patch.dict(os.environ, {"CCX_DSH_DESKTOP": "closed"}):
            assert archive.dsh_flush() == "ok"
        workspace.write_bytes(empty)  # a replacement workspace lacks the earlier change
        assert not archive.archived_ids(self.p)
        assert archive.archive(self.p, ["b"], apply=True)["archived"]
        assert json.loads(workspace.read_bytes())["global"]["archivedSessionIds"] == ["sid"]
        assert archive.archived_ids(self.p) == {"a", "b"}

    def test_restoring_a_different_session_does_not_forget_a_failed_dsh_archive(self):
        rec = self.candidate("mixed", "ok", "retry", agent="dsh")
        rec["attempts"][0]["agent"] = "codex"
        ledger.write_record(self.p.runs / "mixed", rec)
        workspace = Path(self.env["DSH_HOME"]) / "storages" / "workspace.json"
        workspace.parent.mkdir(parents=True)
        workspace.write_bytes(b"{}")
        self.go("archive", "--apply", code=1)
        self.go("archive", "--restore", "mixed", code=0)
        workspace.rename(workspace.with_suffix(".away"))
        result = self.go("archive", "--apply", code=1)
        assert [s["session"] for s in result["failed"]] == ["retry"]
        workspace.write_bytes(b'{"global":{"archivedSessionIds":[]}}')
        self.go("archive", "--apply", code=0)
        assert json.loads(workspace.read_bytes())["global"]["archivedSessionIds"] == ["retry"]
        assert self.codex_calls("archive") == ["ok", "ok"]

    def test_dsh_restore_waits_for_a_temporarily_missing_workspace(self):
        self.candidate("run", "sid", agent="dsh")
        workspace = Path(self.env["DSH_HOME"]) / "storages" / "workspace.json"
        workspace.parent.mkdir(parents=True)
        workspace.write_bytes(b'{"global":{"archivedSessionIds":["other"]}}')
        self.go("archive", "--apply", code=0)
        aside = workspace.rename(workspace.with_suffix(".away"))
        assert json.loads(aside.read_bytes())["global"]["archivedSessionIds"] == ["other", "sid"]
        result = self.go("archive", "--restore", "run", code=1)
        assert result["failed"] and not result["restored"]
        assert "never opened" not in result["failed"][0]["action"]
        assert self.archived()[-1]["restore_failed"]
        assert not workspace.exists()
        aside.rename(workspace)
        self.go("archive", "--restore", "run", code=0)
        assert json.loads(workspace.read_bytes())["global"]["archivedSessionIds"] == ["other"]
        assert self.archived()[-1]["restored"]

    def test_dsh_existing_unreadable_workspace_is_a_failure(self):
        self.candidate("run", "sid", agent="dsh")
        workspace = Path(self.env["DSH_HOME"]) / "storages" / "workspace.json"
        workspace.parent.mkdir(parents=True)
        workspace.write_text("broken", encoding="utf-8")
        r = self.ccx("archive", "--apply")
        assert r.returncode != 0 and not archive.archived_ids(self.p)
        assert "never opened" not in r.stdout
        assert workspace.read_text(encoding="utf-8") == "broken"
        workspace.write_text('{"global":{"archivedSessionIds":[]}}', encoding="utf-8")
        self.go("archive", "--apply", code=0)
        workspace.write_text("{}", encoding="utf-8")
        r = self.ccx("archive", "--restore", "run")
        assert r.returncode != 0 and not any(e.get("restored") for e in self.archived())

    def archived_transcript(self, data):
        self.candidate("run", "sid", agent="claude")
        original = self.home_claude / "projects" / "project" / "sid.jsonl"
        original.parent.mkdir(parents=True)
        original.write_bytes(data)
        assert archive.archive(self.p, ["run"], apply=True)["archived"] == 1
        saved = self.home_claude / "ccx-archive" / "project" / original.name
        return original, saved

    def test_restore_keeps_newer_transcript_when_both_copies_exist(self):
        original, saved = self.archived_transcript(b"old\n")
        original.write_bytes(b"continued\n")
        result = self.go("archive", "--restore", "run", code=1)
        assert not result["restored"] and "not overwritten" in result["failed"][0]["action"]
        assert original.read_bytes() == b"continued\n" and saved.read_bytes() == b"old\n"
        assert self.archived()[-1]["restore_failed"]
        aside = original.rename(original.with_suffix(".aside"))
        self.go("archive", "--restore", "run", code=0)
        assert original.read_bytes() == b"old\n" and aside.read_bytes() == b"continued\n"
        assert self.archived()[-1]["restored"]

    def test_legacy_fragment_cannot_replace_the_only_complete_copy_on_rearchive(self):
        data = b"the whole conversation\n"
        original, saved = self.archived_transcript(data)
        original.write_bytes(data[:6])  # an interrupted copy from an older ccx
        result = archive.restore(self.p, "run")
        archive.archive(self.p, ["run"], apply=True)
        assert saved.read_bytes() == data and original.read_bytes() == data[:6]
        assert result["failed"] and not any(e.get("restored") for e in self.archived())
        original.rename(original.with_suffix(".aside"))
        assert archive.bring_back(self.p, "sid")["restored"]
        assert original.read_bytes() == data

    def test_restore_checks_bytes_even_with_matching_size_and_mtime(self):
        original, saved = self.archived_transcript(b"abc")
        original.write_bytes(b"abd")
        shutil.copystat(saved, original)
        assert archive.restore(self.p, "run")["failed"]
        assert original.read_bytes() == b"abd" and saved.read_bytes() == b"abc"

    def test_missing_archive_cannot_verify_an_existing_live_file(self):
        original, saved = self.archived_transcript(b"old")
        aside = saved.rename(saved.with_suffix(".away"))
        original.write_bytes(b"new")
        assert archive.restore(self.p, "run")["failed"]
        assert original.read_bytes() == b"new" and aside.read_bytes() == b"old"
        assert self.archived()[-1]["restore_failed"]

    def test_same_volume_restore_does_not_replace_a_file_created_at_publication(self):
        original, saved = self.archived_transcript(b"old")

        def race(op):
            def publish(src, dst, **kwargs):
                if Path(dst) == original and not original.exists():
                    original.write_bytes(b"new")
                return op(src, dst, **kwargs)
            return publish

        with (mock.patch.object(archive, "_posix_rename_new", race(archive._posix_rename_new)),
              mock.patch.object(os, "rename", race(os.rename)),
              mock.patch.object(os, "link", race(os.link)),
              mock.patch.object(os, "replace", race(os.replace))):
            result = archive.restore(self.p, "run")
        assert original.read_bytes() == b"new" and saved.read_bytes() == b"old"
        assert result["failed"] and self.archived()[-1]["restore_failed"]

    def test_cross_volume_restore_does_not_replace_a_file_created_during_copy(self):
        original, saved = self.archived_transcript(b"old")
        copy = shutil.copy2

        def race(src, dst, **kwargs):
            result = copy(src, dst, **kwargs)
            original.write_bytes(b"new")
            return result

        with across_volumes(saved), mock.patch.object(shutil, "copy2", race):
            result = archive.restore(self.p, "run")
        assert original.read_bytes() == b"new" and saved.read_bytes() == b"old"
        assert result["failed"] and self.archived()[-1]["restore_failed"]
        original.rename(original.with_suffix(".aside"))
        with across_volumes(saved):
            assert archive.restore(self.p, "run")["restored"]
        assert original.read_bytes() == b"old" and not saved.exists()

    def test_restore_retries_only_the_failed_archive_retirement(self):
        original, saved = self.archived_transcript(b"complete")
        replace = os.replace

        def locked(src, dst):
            if Path(src) == saved:
                raise PermissionError("archive locked")
            return replace(src, dst)

        with across_volumes(saved), mock.patch.object(os, "replace", locked):
            assert archive.restore(self.p, "run")["failed"]
        assert original.read_bytes() == saved.read_bytes() == b"complete"
        assert self.archived()[-1]["restore_failed"]
        with mock.patch.object(shutil, "copy2", side_effect=AssertionError("already copied")):
            result = archive.restore(self.p, "run")
        assert result["restored"] and not result["failed"]
        assert self.archived()[-1]["restored"] and original.read_bytes() == b"complete"
        assert not saved.exists()
        [backup] = saved.parent.glob("*.bak")
        assert backup.read_bytes() == b"complete" and str(backup) in result["restored"][0]["action"]

    def test_live_replacement_after_a_byte_match_keeps_the_archive_retryable(self):
        original, saved = self.archived_transcript(b"complete")
        original.write_bytes(b"complete")
        new = original.with_suffix(".new")
        new.write_bytes(b"new live")
        shutil.copystat(original, new)  # same size and timestamp, different file
        compare = archive._same_transcript

        def race(src, dst):
            assert compare(src, dst)
            new.replace(original)
            return True

        with mock.patch.object(archive, "_same_transcript", race):
            result = archive.restore(self.p, "run")
        assert result["failed"] and self.archived()[-1]["restore_failed"]
        archive.archive(self.p, ["run"], apply=True)
        assert original.read_bytes() == b"new live" and saved.read_bytes() == b"complete"
        original.rename(original.with_suffix(".aside"))
        assert archive.restore(self.p, "run")["restored"]
        assert original.read_bytes() == b"complete"

    def test_live_replacement_after_copy_publication_keeps_the_only_archive(self):
        original, saved = self.archived_transcript(b"complete")
        copy = archive._copy_transcript

        def race(*args, **kwargs):
            result = copy(*args, **kwargs)
            new = original.with_suffix(".new")
            new.write_bytes(b"new live")
            new.replace(original)
            return result

        with across_volumes(saved), mock.patch.object(archive, "_copy_transcript", race):
            result = archive.restore(self.p, "run")
        assert result["failed"] and not result["restored"]
        assert original.read_bytes() == b"new live" and saved.read_bytes() == b"complete"
        original.rename(original.with_suffix(".aside"))
        assert archive.restore(self.p, "run")["restored"]

    def test_live_replacement_during_archive_removal_after_copy(self):
        self.check_replacement_at_removal(existing=False)

    def test_live_replacement_during_archive_removal_after_match(self):
        self.check_replacement_at_removal(existing=True)

    def test_rollback_keeps_the_backup_if_both_names_have_been_reused(self):
        live, saved = self.archived_transcript(b"complete")
        replace = os.replace

        def race(src, dst):
            replace(src, dst)
            if Path(src) == saved:
                saved.write_bytes(b"another archive")
                live.write_bytes(b"another live file")

        with across_volumes(saved), mock.patch.object(os, "replace", race):
            result = archive.restore(self.p, "run")
        [backup] = saved.parent.glob("*.bak")
        assert backup.read_bytes() == b"complete" and str(backup) in result["failed"][0]["action"]
        assert saved.read_bytes() == b"another archive" and live.read_bytes() == b"another live file"
        assert self.archived()[-1]["restore_failed"]
        saved.rename(saved.with_suffix(".aside"))
        live.rename(live.with_suffix(".aside"))
        backup.rename(saved)
        assert archive.restore(self.p, "run")["restored"] and live.read_bytes() == b"complete"

    def test_an_uncertain_backup_rename_never_discards_the_original(self):
        live, saved = self.archived_transcript(b"before")
        live.write_bytes(b"before")
        replace = os.replace

        def uncertain(src, dst):
            replace(src, dst)
            if Path(src) == saved:
                with Path(dst).open("ab") as stream:
                    stream.write(b"-late")
                raise OSError(errno.EIO, "rename result unknown")

        with mock.patch.object(os, "replace", uncertain):
            result = archive.restore(self.p, "run")
        assert result["failed"] and self.archived()[-1]["restore_failed"]
        [backup] = saved.parent.glob("*.bak")
        assert backup.read_bytes() == b"before-late" and live.read_bytes() == b"before"
        assert str(backup) in result["failed"][0]["action"]
        live.rename(live.with_suffix(".aside"))
        backup.rename(saved)
        assert archive.restore(self.p, "run")["restored"] and live.read_bytes() == b"before-late"

    def check_replacement_at_removal(self, existing):
        original, saved = self.archived_transcript(b"saved")
        replace, unlink = os.replace, os.unlink

        def swap(op):
            def raced(path, *args, **kwargs):
                if Path(path) == saved:
                    new = original.with_suffix(".new")
                    new.write_bytes(b"changed")
                    replace(new, original)
                return op(path, *args, **kwargs)
            return raced

        if existing:
            original.write_bytes(b"saved")
        with (across_volumes(saved), mock.patch.object(os, "unlink", swap(unlink)),
              mock.patch.object(os, "replace", swap(replace))):
            result = archive.restore(self.p, "run")
        assert result["failed"] and self.archived()[-1]["restore_failed"]
        assert original.read_bytes() == b"changed" and saved.read_bytes() == b"saved"
        original.rename(original.with_suffix(".aside"))
        assert archive.restore(self.p, "run")["restored"]
        assert original.read_bytes() == b"saved"

    def test_equal_live_copy_retains_a_distinct_backup_across_later_archives(self):
        self.check_later_archives(force_link=False)

    def test_equal_live_copy_keeps_prior_backups_during_link_only_restores(self):
        self.check_later_archives(force_link=True)

    def check_later_archives(self, force_link):
        original, saved = self.archived_transcript(b"first")
        backups = {}
        for data in (b"first", b"second"):
            original.write_bytes(data)
            result = archive.restore(self.p, "run")
            assert result["restored"] and not saved.exists()
            [backup] = set(saved.parent.iterdir()) - backups.keys()
            assert str(backup) in result["restored"][0]["action"]
            backups[backup] = data
            original.write_bytes(b"second")
            assert archive.archive(self.p, ["run"], apply=True)["archived"] == 1
        # Existing independent backups must survive. Each link-only restore also keeps its own link.
        exclusive = not force_link and self.exclusive_moves_here()
        for _ in range(2):
            with (mock.patch.object(archive, "os", PosixFiles()) if force_link else nullcontext(),
                  mock.patch.object(archive, "_posix_rename_new", side_effect=OSError(errno.ENOSYS, "unavailable"))
                  if force_link else nullcontext()):
                result = archive.restore(self.p, "run")
                assert result["restored"]
                if not exclusive:
                    [extra] = set(saved.parent.iterdir()) - backups.keys()
                    assert extra.samefile(original) and str(extra) in result["restored"][0]["action"]
                    backups[extra] = b"second"
                assert archive.archive(self.p, ["run"], apply=True)["archived"] == 1
        assert saved.read_bytes() == b"second"
        assert {p: p.read_bytes() for p in saved.parent.iterdir() if p != saved} == backups

    def test_half_copied_transcript_is_not_taken_for_a_restore(self):
        self.candidate("run", "sid", agent="claude")
        original = self.home_claude / "projects" / "project" / "sid.jsonl"
        original.parent.mkdir(parents=True)
        original.write_text("the whole conversation\n", encoding="utf-8")
        self.go("archive", "--apply", code=0)

        # Even an undeletable fragment must never become the live transcript.
        with interrupted_copy(), mock.patch.object(Path, "unlink", side_effect=PermissionError("locked")):
            assert archive.restore(self.p, "run")["failed"]
        assert not original.exists()
        assert not self.archived()[-1].get("restored")
        saved = self.home_claude / "ccx-archive" / "project" / original.name
        assert saved.read_text(encoding="utf-8") == "the whole conversation\n"
        self.go("archive", "--restore", "run", code=0)
        assert original.read_text(encoding="utf-8") == "the whole conversation\n"
        self.go("archive", "run", "--apply", code=0)
        assert saved.read_text(encoding="utf-8") == "the whole conversation\n"

    def test_short_copy_without_an_error_is_never_published_in_either_direction(self):
        live, saved = self.archived_transcript(b"complete")

        def short_copy(src, tmp):
            Path(tmp).write_bytes(b"compl")

        for src, dst in ((saved, live), (live, saved)):
            with across_volumes(src), mock.patch.object(shutil, "copy2", short_copy):
                result = (archive.restore(self.p, "run") if src == saved
                          else archive.archive(self.p, ["run"], apply=True))
            assert result["failed"] and src.read_bytes() == b"complete" and not dst.exists()
            if src == saved:
                assert archive.restore(self.p, "run")["restored"]
            else:
                assert archive.archive(self.p, ["run"], apply=True)["archived"] == 1

    def test_copy_changed_before_publication_leaves_the_live_name_free_for_retry(self):
        live, saved = self.archived_transcript(b"before")
        copy = shutil.copy2

        def append(src, tmp):
            copy(src, tmp)
            with Path(src).open("ab") as f:
                f.write(b"-after")

        with across_volumes(saved), mock.patch.object(shutil, "copy2", append):
            result = archive.restore(self.p, "run")
        assert result["failed"] and not live.exists() and saved.read_bytes() == b"before-after"
        assert archive.restore(self.p, "run")["restored"] and live.read_bytes() == b"before-after"

    def test_archive_refuses_a_different_copy_before_removing_the_live_file(self):
        self.candidate("run", "sid", agent="claude")
        original = self.home_claude / "projects" / "project" / "sid.jsonl"
        saved = self.home_claude / "ccx-archive" / "project" / original.name
        original.parent.mkdir(parents=True)
        saved.parent.mkdir(parents=True)
        original.write_bytes(b"continued")
        saved.write_bytes(b"previous")

        unlink = os.unlink

        def locked(path, **kwargs):
            if Path(path) == original:
                raise PermissionError("source locked")
            return unlink(path, **kwargs)

        with across_volumes(original), mock.patch.object(os, "unlink", locked):
            result = archive.archive(self.p, ["run"], apply=True)
        assert not archive.archived_ids(self.p)
        assert original.read_bytes() == b"continued" and saved.read_bytes() == b"previous"
        assert "--apply" in result["failed"][0]["action"]
        assert archive.archive(self.p, ["run"], apply=True)["failed"]  # also on the same volume
        assert original.read_bytes() == b"continued" and saved.read_bytes() == b"previous"
        aside = saved.rename(saved.with_suffix(".aside"))
        with interrupted_copy():
            assert archive.archive(self.p, ["run"], apply=True)["failed"]
        assert not saved.exists() and original.read_bytes() == b"continued"
        with across_volumes(original):
            assert archive.archive(self.p, ["run"], apply=True)["archived"] == 1
        assert not original.exists() and saved.read_bytes() == b"continued"
        assert aside.read_bytes() == b"previous"

    def test_archive_does_not_replace_a_file_created_during_copy(self):
        self.candidate("run", "sid", agent="claude")
        original = self.home_claude / "projects" / "project" / "sid.jsonl"
        saved = self.home_claude / "ccx-archive" / "project" / original.name
        original.parent.mkdir(parents=True)
        original.write_bytes(b"live")
        copy = shutil.copy2

        def race(src, dst, **kwargs):
            result = copy(src, dst, **kwargs)
            saved.write_bytes(b"separate archive")
            return result

        with across_volumes(original), mock.patch.object(shutil, "copy2", race):
            result = archive.archive(self.p, ["run"], apply=True)
        assert result["failed"] and not archive.archived_ids(self.p)
        assert original.read_bytes() == b"live" and saved.read_bytes() == b"separate archive"

    def exclusive_moves_here(self):
        # Windows runs the emulated libc calls above. On POSIX the mount and libc both matter.
        if os.name == "nt":
            return True
        probe = self.home_claude / "rename-probe"
        probe.touch()
        try:
            archive._posix_rename_new(probe, probe.with_suffix(".moved"))
        except OSError as exc:
            if exc.errno not in (errno.ENOSYS, errno.EOPNOTSUPP, errno.EINVAL):
                raise
            return False
        return True

    def test_posix_same_volume_keeps_the_open_writer_through_archive_and_restore(self):
        self.check_posix_same_volume(force_link=False)

    def test_posix_same_volume_without_exclusive_rename_retains_both_links(self):
        self.check_posix_same_volume(force_link=True)

    def check_posix_same_volume(self, force_link):
        self.candidate("run", "sid", agent="claude")
        live = self.home_claude / "projects" / "project" / "sid.jsonl"
        saved = self.home_claude / "ccx-archive" / "project" / live.name
        live.parent.mkdir(parents=True)
        live.write_bytes(b"before")
        original = live.stat()
        exclusive = not force_link and self.exclusive_moves_here()
        moves = no_hard_links("linux") if os.name == "nt" else nullcontext()
        if force_link:
            moves = mock.patch.object(archive, "_posix_rename_new", side_effect=OSError(errno.ENOSYS, "unavailable"))
        with posix_writer(live) as append, moves:
            assert archive.archive(self.p, ["run"], apply=True)["archived"] == 1
            append(b"-after")
            assert not live.exists() and saved.read_bytes() == b"before-after"
            assert os.path.samestat(original, saved.stat())
            assert archive.restore(self.p, "run")["restored"]
            append(b"-restored")
        assert live.read_bytes() == b"before-after-restored" and not saved.exists()
        backups = list(self.home_claude.rglob("*.bak"))
        assert len(backups) == (0 if exclusive else 2)
        assert all(os.path.samestat(original, backup.stat()) for backup in backups)

    def test_posix_cross_volume_keeps_the_writers_copy(self):
        self.check_posix_writer_backup(existing=False)

    def test_copy_restore_preserves_the_writers_file_after_the_last_check(self):
        live, saved = self.archived_transcript(b"before")
        link = os.link

        def deny_source(src, dst, **kwargs):
            if Path(src) == saved:
                raise PermissionError(errno.EPERM, "cannot link original")
            return link(src, dst, **kwargs)

        # Source link denied, private sibling link allowed, no native exclusive rename.
        with (posix_writer(saved) as append, mock.patch.object(os, "link", deny_source),
              mock.patch.object(ctypes, "CDLL", side_effect=OSError("no exclusive rename"))):
            result = archive.bring_back(self.p, "sid", agent="claude")
            assert result["restored"] and not saved.exists()
            append(b"-after")
        [backup] = saved.parent.glob("*.bak")
        assert backup.read_bytes() == b"before-after" and live.read_bytes() == b"before"
        assert str(backup) in result["restored"][0]["action"]
        assert archive.archive(self.p, ["run"], apply=True)["archived"] == 1
        assert backup.read_bytes() == b"before-after"

    def test_cross_volume_restore_keeps_the_archive_for_late_writes(self):
        live, saved = self.archived_transcript(b"before")
        original = saved.stat()
        with across_volumes(saved):
            result = archive.restore(self.p, "run")
        assert result["restored"] and not saved.exists() and live.read_bytes() == b"before"
        [backup] = saved.parent.glob("*.bak")
        assert os.path.samestat(original, backup.stat()) and str(backup) in result["restored"][0]["action"]

    def test_no_hard_links_same_volume_exclusive_move_in_both_directions(self):
        live, saved = self.archived_transcript(b"complete")
        first = saved.stat()
        for platform in (("linux", "darwin") if os.name == "nt" else (sys.platform,)):
            with self.subTest(platform=platform), no_hard_links(platform):
                if not self.exclusive_moves_here():
                    assert archive.restore(self.p, "run")["failed"]
                    assert os.path.samestat(first, saved.stat()) and not live.exists()
                    continue
                assert archive.restore(self.p, "run")["restored"]
                assert os.path.samestat(first, live.stat()) and not saved.exists()
                assert archive.archive(self.p, ["run"], apply=True)["archived"] == 1
                assert os.path.samestat(first, saved.stat()) and not live.exists()
                assert not list(self.home_claude.rglob("*.bak"))

    def test_no_hard_links_cross_volume_publishes_only_a_complete_copy_and_never_clobbers(self):
        live, saved = self.archived_transcript(b"complete")
        copy = shutil.copy2

        def race(src, tmp):
            copy(src, tmp)
            live.write_bytes(b"newer")

        with no_hard_links("linux" if os.name == "nt" else sys.platform), across_volumes(saved):
            with mock.patch.object(shutil, "copy2", race):
                assert archive.restore(self.p, "run")["failed"]
            assert live.read_bytes() == b"newer" and saved.read_bytes() == b"complete"
            live.rename(live.with_suffix(".aside"))
            if not self.exclusive_moves_here():
                assert archive.restore(self.p, "run")["failed"]
                assert saved.read_bytes() == b"complete" and not live.exists()
                return
            assert archive.restore(self.p, "run")["restored"]
        assert live.read_bytes() == b"complete" and not saved.exists()
        [backup] = saved.parent.glob("*.bak")
        assert backup.read_bytes() == b"complete"

    def test_no_exclusive_publication_leaves_the_source_retryable(self):
        live, saved = self.archived_transcript(b"complete")
        with (mock.patch.object(archive, "os", PosixFiles()),
              mock.patch.object(os, "link", side_effect=OSError(errno.EOPNOTSUPP, "no links")),
              mock.patch.object(ctypes, "CDLL", side_effect=OSError("no exclusive rename"))):
            result = archive.restore(self.p, "run")
        assert result["failed"] and not live.exists() and saved.read_bytes() == b"complete"
        assert "--restore" in result["failed"][0]["action"]
        assert archive.restore(self.p, "run")["restored"] and live.read_bytes() == b"complete"

    def test_posix_equal_but_independent_archive_keeps_the_writers_copy(self):
        self.check_posix_writer_backup(existing=True)

    def check_posix_writer_backup(self, existing):
        self.candidate("run", "sid", agent="claude")
        live = self.home_claude / "projects" / "project" / "sid.jsonl"
        saved = self.home_claude / "ccx-archive" / "project" / live.name
        live.parent.mkdir(parents=True)
        live.write_bytes(b"before")
        if existing:
            saved.parent.mkdir(parents=True)
            saved.write_bytes(b"before")
            previous = saved.stat()
        with posix_writer(live) as append, (nullcontext() if existing else across_volumes(live)):
            result = archive.archive(self.p, ["run"], apply=True)
            assert result["archived"] == 1 and not live.exists()
            append(b"-after")
        if existing:
            assert os.path.samestat(previous, saved.stat())
        [backup] = live.parent.glob("*.bak")
        assert str(backup) in result["sessions"][0]["action"]
        assert saved.read_bytes() == b"before" and backup.read_bytes() == b"before-after"

    def test_posix_link_can_be_finished_after_source_removal_fails(self):
        self.candidate("run", "sid", agent="claude")
        live = self.home_claude / "projects" / "project" / "sid.jsonl"
        saved = self.home_claude / "ccx-archive" / "project" / live.name
        live.parent.mkdir(parents=True)
        live.write_bytes(b"before")
        with (posix_writer(live) as append,
              mock.patch.object(archive, "_posix_rename_new", side_effect=OSError("no exclusive rename"))):
            with mock.patch.object(os, "replace", side_effect=PermissionError("locked")):
                assert archive.archive(self.p, ["run"], apply=True)["failed"]
            append(b"-after")
            assert not archive.archived_ids(self.p) and live.samefile(saved)
            assert archive.archive(self.p, ["run"], apply=True)["archived"] == 1
        assert not live.exists() and saved.read_bytes() == b"before-after"

    def test_backup_failure_during_linked_restore_is_retryable(self):
        live, saved = self.archived_transcript(b"complete")
        with (mock.patch.object(archive, "os", PosixFiles()),
              mock.patch.object(archive, "_posix_rename_new", side_effect=OSError("no exclusive rename"))):
            with mock.patch.object(os, "replace", side_effect=PermissionError("archive locked")):
                assert archive.restore(self.p, "run")["failed"]
            assert live.samefile(saved) and live.read_bytes() == b"complete"
            result = archive.restore(self.p, "run")
        assert live.read_bytes() == b"complete" and not saved.exists()
        [backup] = saved.parent.glob("*.bak")
        assert backup.samefile(live) and backup.read_bytes() == b"complete"
        assert str(backup) in result["restored"][0]["action"]

    def test_archive_retries_only_the_source_removal_when_the_copy_already_matches(self):
        self.candidate("run", "sid", agent="claude")
        original = self.home_claude / "projects" / "project" / "sid.jsonl"
        saved = self.home_claude / "ccx-archive" / "project" / original.name
        original.parent.mkdir(parents=True)
        original.write_bytes(b"complete")
        unlink = os.unlink

        def locked(path, **kwargs):
            if Path(path).parent == original.parent:
                raise PermissionError("source locked")
            return unlink(path, **kwargs)

        replace = os.replace

        def locked_move(src, dst):
            if Path(src) == original:
                raise PermissionError("source locked")
            return replace(src, dst)

        with (across_volumes(original), mock.patch.object(os, "unlink", locked),
              mock.patch.object(os, "replace", locked_move)):
            assert archive.archive(self.p, ["run"], apply=True)["failed"]
        assert not archive.archived_ids(self.p)
        assert original.read_bytes() == saved.read_bytes() == b"complete"
        with across_volumes(original), mock.patch.object(shutil, "copy2", side_effect=AssertionError("already copied")):
            assert archive.archive(self.p, ["run"], apply=True)["archived"] == 1
        assert not original.exists() and saved.read_bytes() == b"complete"

    def test_continued_after_a_failed_unarchive_is_archived_again(self):
        """unarchive also fails when the person already brought the session back in Codex."""
        with mock.patch.dict(os.environ, {**self.env, "CCX_NO_AUTO_ARCHIVE": "0"}):
            a = self.candidate("a", "shared")
            assert archive.after_run(self.p, {**a, "verdict": {"ok": True}})
            with mock.patch.dict(os.environ, {"FAIL_SESSION": "shared"}):
                assert archive.bring_back(self.p, "shared")["failed"]
            b = self.candidate("b", "shared")
            assert archive.after_run(self.p, {**b, "verdict": {"ok": True}})
        assert self.codex_calls("archive") == ["shared", "shared"]
        assert archive.archived_ids(self.p) == {"a", "b"}

    def test_only_startup_failures_spend_the_three_tries(self):
        rec = self.candidate("run", "sid")
        fail = {"FAIL_SESSION": "sid"}
        with mock.patch.dict(os.environ, {**self.env, **fail, "CCX_NO_AUTO_ARCHIVE": "0"}):
            assert not archive.after_run(self.p, {**rec, "verdict": {"ok": True}})
            assert archive.auto(self.p) == 0
            assert self.ccx("archive", "--apply", env=fail).returncode != 0
            for _ in range(3):
                assert archive.auto(self.p) == 0
        assert self.codex_calls("archive") == ["sid"] * 5  # after_run, manual and three starts
        assert self.archived()[-1]["tries"] == 3
