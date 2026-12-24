"""A run's record says which ccx and which version of the tool did it, and in what format it is. A record of a newer
format is read and never written; a ledger row that lacks something does not take the whole table with it."""
import json
import os
import subprocess
import time

import pytest

from ccx import __version__, doctor, ledger, recordfmt, recover
from ccx.commands import install
from ccx.config import Paths
from test_ccx import Env
from test_untracked_edit_1558 import make_repo


class TestRun(Env):
    def delegate(self, *args, mode="read", **env):
        r = self.ccx("run", "--mode", mode, "--review", "off", "--no-fallback", *args, "look at a.py", env=env)
        rid = json.loads(r.stdout)["run_id"]
        return rid, json.loads((Paths(self.hub).runs / rid / "run.json").read_text(encoding="utf-8"))

    def row(self, rid):
        return next(r for r in ledger.rows(Paths(self.hub)) if r.get("run_id") == rid and not r.get("type"))

    def test_the_record_and_its_ledger_row_say_which_versions_ran(self):
        rid, rec = self.delegate("--to", "codex", FAKE_CODEX_VERSION="codex-cli 0.190.1")
        self.assertEqual((rec["fmt"], rec["ccx"]), (recordfmt.FMT, recordfmt.this_ccx()))
        self.assertTrue(rec["ccx"].startswith(__version__))
        self.assertEqual([a["cli_version"] for a in rec["attempts"]], ["0.190.1"])
        self.assertEqual((self.row(rid)["ccx"], self.row(rid)["cli_versions"]), (rec["ccx"], ["0.190.1"]))
        _, again = self.delegate("--to", "codex", FAKE_CODEX_VERSION="codex-cli 9.9.9")         # the same program
        self.assertEqual(again["attempts"][0]["cli_version"], "0.190.1", "asked once for a program, not once a run")

    def test_what_the_tool_says_in_the_run_comes_first(self):
        _, rec = self.delegate("--to", "claude", FAKE_SAID_VERSION="2.1.358", FAKE_CLAUDE_VERSION="2.0.0")
        self.assertEqual(rec["attempts"][0]["cli_version"], "2.1.358")

    def test_one_that_does_not_say_is_left_out(self):
        rid, rec = self.delegate("--to", "codex", FAKE_CODEX_VERSION="no idea")
        self.assertNotIn("cli_version", rec["attempts"][0])
        self.assertNotIn("cli_versions", self.row(rid))

    def test_a_record_of_a_newer_ccx_is_read_and_never_written(self):
        make_repo(self.work)
        rid, rec = self.delegate("--to", "codex", mode="write", FAKE_WRITE_CODEX=f"{self.work}{os.sep}a.py=x = 1")
        p = Paths(self.hub)
        f, book, made = p.runs / rid / "run.json", p.ledger, self.work / "a.py"
        rec.update(fmt=recordfmt.FMT + 1, ccx="9.1.0", steps=[{"kind": "started"}])
        for state in ("finished", "running"):           # running: its ccx is gone, and nobody has closed it
            if state == "running":
                (f.parent / "final.lock").unlink()
            f.write_text(json.dumps({**rec, "state": state}), encoding="utf-8")
            old = time.time() - 2 * recover.STALE_SEC
            for x in (*f.parent.iterdir(), f.parent):
                os.utime(x, (old, old))
            before = f.read_bytes(), book.read_bytes(), made.read_bytes(), sorted(x.name for x in p.runs.iterdir())
            for args in (["show", rid], ["show", rid, "--full"], ["stats"], ["stats", "--summary"], ["repair", "--apply"],
                         ["verify", "--sweep"]):
                r = self.ccx(*args)
                self.assertEqual(r.returncode, 0, (state, args, r.stdout, r.stderr))
                if args == ["show", rid]:
                    self.assertIn("newer ccx (9.1.0, record format 2", r.stdout)
                    self.assertIn("Upgrade this ccx", r.stdout)
            for args in (["verify", rid, "--ok", "1"], ["verify", rid, "--dismiss"], ["undo", rid, "--apply"],
                         ["resume", rid], ["stop", rid], ["stop", rid, "--abandon"]):
                r = self.ccx(*args)
                said = r.stdout + r.stderr
                self.assertNotIn("Traceback", said, args)
                if args[0] != "stop" or state == "running":
                    self.assertIn("newer ccx (9.1.0", said, (state, args))
                    self.assertIn("nothing was written", said, (state, args))
            after = f.read_bytes(), book.read_bytes(), made.read_bytes(), sorted(x.name for x in p.runs.iterdir())
            self.assertEqual(before, after, state)
            self.assertEqual([x.name for x in f.parent.glob("final.lock*")], ["final.lock"] if state == "finished" else [])


@pytest.mark.parametrize("fmt, known", [(None, True), (0, True), (recordfmt.FMT, True), (recordfmt.FMT + 1, False),
                                        ("1", False), (True, False), (1.0, False), ([], False)])
def test_what_counts_as_known(tmp_path, fmt, known):
    rec = {"run_id": "r", "fmt": fmt} if fmt is not None else {"run_id": "r"}
    assert recordfmt.newer(rec) is not known and (recordfmt.note(rec) is None) is known
    if known:
        ledger.write_record(tmp_path, rec)
        assert json.loads((tmp_path / "run.json").read_text(encoding="utf-8")).get("fmt") == fmt       # nor is it raised
    else:
        with pytest.raises(recordfmt.NewerRecord, match="nothing was written"):
            ledger.write_record(tmp_path, rec)
        assert not list(tmp_path.glob("run.json*"))


WHOLE = {"run_id": "20261224-000000-aaaa", "label": "x", "to": "codex", "caller": "claude", "tier": "T2", "start_tier": "T2",
         "ok": True, "status": "done", "rungs": ["codex:m:high"], "sessions": ["s"], "attempts": 1, "seconds": 3.0,
         "usage": {"input": 10, "cached": 5, "output": 2}, "usage4": {"input_tokens": 10, "output_tokens": 2},
         "ae_usd": 0.1, "ae_by_agent": {"codex": 0.1}, "quota_by_agent": {"codex": 1.0}, "quota_units": 1.0, "cost_usd": None}


@pytest.mark.parametrize("gone", [[k] for k in WHOLE] + [["usage", "usage4"], list(WHOLE)], ids=lambda g: "+".join(g)[:30])
def test_a_ledger_row_that_lacks_something_does_not_break_the_tables(tmp_path, monkeypatch, capsys, gone):
    from ccx import cli
    monkeypatch.setenv("CCX_HUB", str(tmp_path))
    p = Paths(tmp_path)
    p.ledger.parent.mkdir(parents=True, exist_ok=True)
    whole = {**WHOLE, "ts": time.time()}
    for bad in ({k: v for k, v in whole.items() if k not in gone}, {**whole, **dict.fromkeys(gone)}):
        p.ledger.write_text(json.dumps(whole) + "\n" + json.dumps(bad) + "\n", encoding="utf-8")
        assert cli.main(["stats"]) == 0
        assert "codex" in capsys.readouterr().out
        assert cli.main(["stats", "--summary"]) == 0
        assert json.loads(capsys.readouterr().out)["totals"]["runs"] >= 1
        assert sum(r["runs"] for r in ledger.stats(p)) == 2
        assert sum(r["usage_unread_runs"] for r in ledger.stats(p)) == {"usage", "usage4"}.issubset(gone)


@pytest.mark.parametrize("found, says", [(3, "from a newer ccx (this one knows 2)"), ("x", "cannot be read"), (None, "cannot be read")])
def test_init_leaves_a_hub_format_it_does_not_know(tmp_path, found, says):
    p = Paths(tmp_path)
    p.state.mkdir(parents=True)
    f = p.state / "version.json"
    f.write_text("{" if found is None else json.dumps({"hub_format": found, "ccx": "9.1.0"}), encoding="utf-8")
    before = f.read_bytes()
    assert says in install._migrate_hub(p)[0] and f.read_bytes() == before
    assert says in doctor.hub_format_note(found)


def test_an_older_hub_is_still_brought_up(tmp_path):
    p = Paths(tmp_path)
    p.state.mkdir(parents=True)
    f = p.state / "version.json"
    f.write_text('{"ccx": "0.1"}', encoding="utf-8")
    assert install._migrate_hub(p)[0].startswith("1->2")
    assert json.loads(f.read_text(encoding="utf-8"))["hub_format"] == doctor.HUB_FORMAT and install._migrate_hub(p) == []


def test_the_commit_is_that_of_ccx_not_of_the_project_it_is_installed_in(tmp_path):
    make_repo(tmp_path)
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=tmp_path, capture_output=True, text=True).stdout.strip()
    inside = tmp_path / "venv" / "lib" / "ccx"
    inside.mkdir(parents=True)
    assert recordfmt._commit(inside) == "" and len(head) == 40
    assert recordfmt._commit(tmp_path / "ccx") == head


def test_the_commit_pip_wrote_down(tmp_path, monkeypatch):
    from importlib import metadata

    class Dist:
        text = json.dumps({"url": "https://example.invalid/x.git", "vcs_info": {"vcs": "git", "commit_id": "a" * 40}})

        def locate_file(self, name):
            return tmp_path / name

        def read_text(self, name):
            return self.text if name == "direct_url.json" else None
    monkeypatch.setattr(metadata, "distribution", lambda name: Dist())
    assert recordfmt._commit(tmp_path / "ccx") == "a" * 40
    assert recordfmt._commit(tmp_path / "other" / "ccx") == ""        # another copy than the installed one
    monkeypatch.setattr(Dist, "text", None)                             # from an index
    assert recordfmt._commit(tmp_path / "ccx") == ""
