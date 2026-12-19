"""Failed archive/restore operations remain retryable, including within one run (#1397)."""
import json
import os
from pathlib import Path
from unittest import mock

from test_archive_after_run import ArchiveEnv
from ccx import archive, ledger
from ccx.config import Paths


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
        r = self.ccx("archive", "--apply")
        assert r.returncode != 0 and not archive.archived_ids(self.p)
        workspace = Path(self.env["DSH_HOME"]) / "storages" / "workspace.json"
        workspace.parent.mkdir(parents=True)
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
