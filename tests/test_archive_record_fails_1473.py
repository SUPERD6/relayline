"""The archive moves a Claude transcript first and records that afterwards. A record that cannot be written (a full disk)
must not leave a transcript nobody can find again, nor call the run archived or restored (#1473). Synthetic files only."""
import argparse
import errno
import io
import json
import os
from contextlib import redirect_stdout
from unittest import mock

import pytest
from ccx import archive, ledger
from ccx.commands import records
from ccx.config import Paths
from test_archive_after_run import ArchiveEnv

TEXT = b'{"type":"user"}\n{"type":"assistant"}\n'
FULL = OSError(errno.ENOSPC, "No space left on device")


class Killed(BaseException):
    pass


class TestRecordFails(ArchiveEnv):
    def setUp(self):
        super().setUp()
        self.p = Paths(self.hub)
        self.projects = self.home_claude / "projects"
        self.aside = self.home_claude / "ccx-archive"

    def run_of(self, rid, *sids, agent="claude"):
        d = self.p.runs / rid
        d.mkdir(parents=True)
        ledger.write_record(d, {"run_id": rid, "state": "finished", "to": agent, "session_id": sids[-1],
                                "attempts": [{"agent": agent, "session_id": s} for s in sids]})

    def live(self, sid, data=TEXT, folder="project"):
        f = self.projects / folder / f"{sid}.jsonl"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(data)
        return f

    def files(self):
        return {f.relative_to(self.home_claude).as_posix(): f.read_bytes()
                for base in (self.projects, self.aside) for f in base.rglob("*") if f.is_file()}

    def broken(self, error=FULL):
        """The journal cannot be written."""
        return mock.patch.object(archive, "_record", side_effect=error)

    def apply(self, *rids):
        return archive.archive(self.p, list(rids), apply=True)

    def test_an_archive_that_is_not_recorded_is_put_back_and_can_be_retried(self):
        self.run_of("run", "sid")
        self.live("sid")
        before = self.files()
        with self.broken():
            out = self.apply("run")
        assert out["archived"] == 0 and "No space left" in out["failed"][0]["action"], out
        assert self.files() == before and archive.archived_ids(self.p) == set()
        assert self.apply("run")["archived"] == 1
        assert archive.restore(self.p, "run")["restored"] and self.files() == before

    def test_the_command_says_it_failed(self):
        self.run_of("run", "sid")
        self.live("sid")
        ask = argparse.Namespace(restore=None, run_ids=["run"], apply=True, older_than=0)
        with self.broken(), mock.patch.object(records, "paths", lambda: self.p), redirect_stdout(io.StringIO()) as out:
            assert records.cmd_archive(ask) == 1
        assert "could not be written" in out.getvalue()
        assert list(self.files()) == ["projects/project/sid.jsonl"]

    def test_a_shared_session_stays_with_the_run_whose_archive_was_recorded(self):
        self.run_of("a", "shared")
        self.run_of("b", "shared", "own")
        self.run_of("c", "third")
        for sid in ("shared", "own", "third", "unrelated"):
            self.live(sid, sid.encode())
        real, calls = archive._record, []

        def second_fails(p, entry):
            calls.append(entry["run_id"])
            if len(calls) == 2:
                raise FULL
            real(p, entry)
        with mock.patch.object(archive, "_record", second_fails):
            out = self.apply("a", "b", "c")
        assert calls == ["a", "b"] and out["archived"] == 1       # c would only fail the same way
        assert [r["session"] for r in out["failed"]] == ["own"]
        assert out["note"].startswith("stopped: ")
        assert self.files() == {"ccx-archive/project/shared.jsonl": b"shared", "projects/project/own.jsonl": b"own",
                                "projects/project/third.jsonl": b"third",
                                "projects/project/unrelated.jsonl": b"unrelated"}
        assert archive.archived_ids(self.p) == {"a"}
        assert not self.apply("b", "c")["failed"]
        assert archive.archived_ids(self.p) == {"a", "b", "c"}

    def cut_off(self, *rids):
        """Killed between the move and the record: nothing is put back."""
        with self.broken(Killed()), pytest.raises(Killed):
            self.apply(*rids)

    def test_a_move_cut_off_before_its_record_is_found_by_a_retry(self):
        self.run_of("run", "sid")
        f = self.live("sid")
        self.live("other")
        self.cut_off("run")
        assert not f.exists() and archive.archived_ids(self.p) == set()
        assert "not recorded until now" in archive.archive(self.p, ["run"])["sessions"][0]["action"]      # dry run
        assert not self.archived()
        assert self.apply("run")["archived"] == 1 and archive.archived_ids(self.p) == {"run"}
        assert archive.restore(self.p, "run")["restored"] and f.read_bytes() == TEXT

    def test_a_move_cut_off_before_its_record_is_undone_by_restore_and_by_a_resume(self):
        self.run_of("run", "sid")
        f = self.live("sid")
        for bring in (lambda: archive.restore(self.p, "run"), lambda: archive.bring_back(self.p, "sid", agent="claude"),
                      lambda: archive.bring_back(self.p, "sid")):
            self.cut_off("run")
            assert not f.exists()
            assert bring()["restored"] and f.read_bytes() == TEXT
            assert list(self.files()) == ["projects/project/sid.jsonl"]

    def test_a_different_file_is_never_replaced(self):
        self.run_of("run", "sid")
        self.live("sid")
        self.cut_off("run")
        self.live("sid", b"newer")
        for out in (self.apply("run"), archive.bring_back(self.p, "sid", agent="claude")):
            assert out is None or out["failed"], out
            assert self.files() == {"ccx-archive/project/sid.jsonl": TEXT, "projects/project/sid.jsonl": b"newer"}

    def test_two_left_files_are_not_guessed_between(self):
        self.run_of("run", "sid")
        for folder in ("one", "two"):
            self.live("sid", folder.encode(), folder)
            os.renames(self.projects / folder, self.aside / folder)
        before = self.files()
        for out in (self.apply("run"), archive.restore(self.p, "run")):
            assert "has 2 files" in out["failed"][0]["action"], out
            assert self.files() == before
        assert archive.archived_ids(self.p) == set()

    def test_a_restore_that_is_not_recorded_can_be_retried(self):
        self.run_of("run", "sid")
        f = self.live("sid")
        self.apply("run")
        with self.broken():
            out = archive.restore(self.p, "run")
        assert "Retry --restore" in out["failed"][0]["action"] and f.read_bytes() == TEXT
        f.write_bytes(TEXT + b"later\n")                                   # used again meanwhile
        out = archive.restore(self.p, "run")
        assert out["restored"] and not out["failed"], out
        assert f.read_bytes() == TEXT + b"later\n" and self.archived()[-1]["restored"]

    def test_a_restore_that_is_not_recorded_can_be_archived_again(self):
        self.run_of("run", "sid")
        f = self.live("sid")
        self.apply("run")
        with self.broken():
            archive.restore(self.p, "run")
        assert archive.archived_ids(self.p) == set()
        out = self.apply("run")
        assert not out["failed"] and not f.exists() and archive.archived_ids(self.p) == {"run"}, out
        assert archive.restore(self.p, "run")["restored"] and f.read_bytes() == TEXT

    def test_so_for_a_session_two_runs_share(self):
        self.run_of("a", "sid")
        self.run_of("b", "sid")
        self.live("sid")
        self.apply("a", "b")
        with self.broken():
            archive.restore(self.p, "a")
        for rid in ("a", "b"):
            ledger.append(self.p, ledger.read_record(self.p.runs / rid / "run.json"))
        out = archive.archive(self.p, None, apply=True)
        assert out["archived"] == 2 and not out["failed"], out
        assert archive.archived_ids(self.p) == {"a", "b"}

    def test_a_different_file_after_an_unrecorded_restore_is_a_conflict(self):
        self.run_of("run", "sid")
        f = self.live("sid")
        self.apply("run")
        with self.broken():
            archive.restore(self.p, "run")
        os.replace(f, f.with_suffix(".mine"))
        f.write_bytes(b"something else")
        out = archive.restore(self.p, "run")
        assert not out["restored"] and "is not the file ccx archived" in out["failed"][0]["action"], out
        assert f.read_bytes() == b"something else"

    def test_the_archive_of_other_tools_is_undone_too(self):
        self.run_of("run", "thread", agent="codex")
        with self.broken(), mock.patch.object(archive, "_codex", return_value=(True, "")) as codex:
            assert self.apply("run")["failed"]
        assert codex.call_args_list == [mock.call("archive", "thread"), mock.call("unarchive", "thread")]

    def test_half_a_row_is_taken_out_again(self):
        self.run_of("a", "one")
        self.run_of("b", "two")
        self.live("one"), self.live("two")
        self.apply("a")
        log = archive._log(self.p)
        before = log.read_bytes()
        real = type(log).open

        def torn(path, *a, **k):
            f = real(path, *a, **k)
            if path != log or a[:1] != ("ab",):
                return f

            class Torn:
                def __enter__(self):
                    return self

                def __exit__(self, *_):
                    f.close()

                def write(self, data):
                    f.write(data[:20])
                    raise FULL
            return Torn()
        with mock.patch.object(type(log), "open", torn):
            assert self.apply("b")["failed"]
        assert log.read_bytes() == before
        log.write_bytes(before + b'{"run_id": "b", "se')                    # left torn by a kill
        assert self.apply("b")["archived"] == 1
        assert archive.archived_ids(self.p) == {"a", "b"}
        assert json.loads(log.read_text(encoding="utf-8").splitlines()[-1])["run_id"] == "b"
