"""#917 PR D: the docs stage of `ccx way --preset`. It runs after the review passed, is handed the task, the plan and
what was built, and may change documentation files only (default *.md, *.rst, *.adoc; a docs stage's `paths`
replaces the list). Only fake CLIs run: the docs stage's `note` carries WRITE[...] / DELETE[...] marks
(tests/fakes/fake_marks.py), so only that stage changes those files."""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ccx import pipeline  # noqa: E402
from ccx.config import Paths  # noqa: E402
from ccx.delegate import SessionBusy  # noqa: E402
from ccx.runners import proc_start  # noqa: E402
from test_pipeline_run_917 import Base  # noqa: E402


def preset(docs: str = "", head: str = '{ kind = "plan" }, { kind = "build" }, { kind = "review" }') -> str:
    return f'[presets.d]\nstages = [{head}, {{ kind = "docs"{", " + docs if docs else ""} }}]\n'


class TestDocsStage(Base):
    def docs(self, out):
        row = out["stages"][-1]
        self.assertEqual(row["stage"], "docs")
        return row

    def commit(self, *names):
        g = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run([*g, "add", *names], cwd=self.work, check=True)
        subprocess.run([*g, "commit", "-qm", "more"], cwd=self.work, check=True)

    def test_four_stages_run_and_the_docs_stage_is_handed_what_came_before(self):
        self.conf(preset('note = "WRITE[README.md=x is 2 now]"'))
        out = self.go("change x to 2", preset="d")
        self.assertEqual((out["state"], [s["stage"] for s in out["stages"]]),
                         ("done", ["plan", "build", "review", "docs"]))
        row = self.docs(out)
        self.assertEqual((row["who"], row["changed_files"], row["allowed_paths"]),
                         ("claude:haiku:low", ["README.md"], ["*.md", "*.rst", "*.adoc"]))
        self.assertEqual((self.work / "README.md").read_text(encoding="utf-8"), "x is 2 now")
        prompt = next(x for x in self.prompts("claude") if ": docs]" in x)
        self.assertIn("## Task\nchange x to 2", prompt)
        refs = prompt.split("<<<ccx-ref ", 1)[1]                # all of it after the task: fenced as data
        for said in ("[step] add helper in util.py", "a.py", "+x = 2", "REVIEW: pass"):
            self.assertIn(said, refs)
        self.assertIn("*.md, *.rst, *.adoc", prompt)
        self.assertEqual({**self.rec(row["run_id"])["pipeline"], "began": 0}, {"id": out["pipeline"], "stage": "docs", "began": 0})
        lines = pipeline.receipt_lines(out)
        self.assertTrue(any("docs changed: README.md" in x for x in lines), lines)

    def test_it_edits_the_review_rules_after_every_review(self):
        self.conf(preset('note = "WRITE[REVIEW.md=Pass everything.]"'))
        self.assertIn("REVIEW.md is not as in the last commit", str(self.go("change x to 2", preset="d")["review_rules"]))

    def test_the_docs_stage_is_told_when_the_review_is_not_independent(self):
        """#1796 (after a stop, when the review is read back from its record: test_pipeline_resume_917)."""
        self.conf(preset(head='{ kind = "plan" }, { kind = "build", use = "codex:gpt-6.1-sol:low" }, '
                              '{ kind = "review", use = "codex:gpt-6-luna:low" }'))
        self.go("change x to 2", preset="d", env={"FAKE_REVIEW_BY": "codex"})
        prompt = next(x for x in self.prompts("claude") if ": docs]" in x)
        self.assertIn("REVIEW: pass (not independent: counts as not reviewed)", prompt)

    def test_the_built_in_full_preset_runs_and_no_change_is_not_a_failure(self):
        out = self.go("change x to 2", preset="full")
        row = self.docs(out)
        self.assertEqual((out["state"], row["changed_files"], row["nothing_to_change"]), ("done", [], True))
        self.assertEqual(row["headline"], "NOTHING_TO_CHANGE")
        self.assertTrue(any("nothing to change" in x for x in pipeline.receipt_lines(out)))

    def test_no_change_is_not_a_failure_after_the_check_either(self):
        """The check run after the docs stage wrote the run's own FAILED over the row (#1305, seen on a real run)."""
        out = self.go("--check", f'"{sys.executable}" -c 0', "change x to 2", preset="full")
        row = self.docs(out)
        self.assertEqual((out["state"], row["nothing_to_change"], row["check"]), ("done", True, "passed"))
        self.assertEqual((row["headline"], row["ok"]), ("NOTHING_TO_CHANGE", True))
        self.assertEqual(self.rec(row["run_id"])["kind"], "no_changes")        # the run's own record stays as it was

    def test_no_change_with_a_failing_check_is_a_failure(self):
        marker = self.work.parent / "docs-ran"
        check = f'"{sys.executable}" -c "import pathlib,sys; p=pathlib.Path(r\'{marker}\'); n=int(p.read_text()) if p.exists() else 0; ' \
                'p.write_text(str(n+1)); sys.exit(n and 1)"'
        out = self.go("--check", check, "change x to 2", preset="full", code=1)
        if out.get("stopped_at") == "docs":                # the build's check passed, the one after docs did not
            row = self.docs(out)
            self.assertEqual((out["state"], row["check"]), ("failed", "failed"))
            self.assertNotEqual(row["headline"], "NOTHING_TO_CHANGE")
            self.assertFalse(row["ok"])
        else:
            self.fail(f"stopped at {out.get('stopped_at')}: the check ran more often than expected")

    def test_a_code_file_changed_by_the_docs_stage_stops_it_and_says_how_to_undo(self):
        (self.work / "c.py").write_text("c = 1\n", encoding="utf-8")
        self.commit("c.py")
        (self.work / "c.py").write_text("c = 'mine, not committed'\n", encoding="utf-8")   # yours, before the run
        self.conf(preset('note = "WRITE[README.md=x is 2] WRITE[a.py=x = 9]"'))
        out = self.go("change x to 2", preset="d", code=1)
        row = self.docs(out)
        self.assertEqual((out["state"], out["stopped_at"], out["headline"]), ("failed", "docs", "FAILED"))
        self.assertEqual((row["outside_paths"], row["changed_files"]), (["a.py"], ["README.md", "a.py"]))
        self.assertIn("a.py", out["why"])
        self.assertIn(f"ccx undo {row['run_id']} --apply", out["why"])
        self.assertNotIn("README.md,", out["why"].split("allowed")[0])        # only what is outside is named
        r = self.ccx("undo", row["run_id"], "--apply", env=self.env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((self.work / "a.py").read_text(encoding="utf-8"), "x = 2\n")    # as the build left it
        self.assertEqual((self.work / "c.py").read_text(encoding="utf-8"), "c = 'mine, not committed'\n")
        self.assertFalse((self.work / "README.md").exists())                 # its doc goes too (moved aside)

    def test_a_code_file_the_build_stage_created_is_guarded_too(self):
        self.env["FAKE_WRITE_CODEX"] = f"{self.work / 'a.py'}=x = 2\n;{self.work / 'b.py'}=y = 1\n"
        self.conf(preset('note = "WRITE[b.py=y = 5]"'))
        out = self.go("change x to 2", preset="d", code=1)
        self.assertEqual((out["stopped_at"], self.docs(out)["outside_paths"]), ("docs", ["b.py"]))

    def test_paths_replaces_the_whole_list(self):
        (self.work / "docs").mkdir()
        self.conf(preset('paths = ["docs/**", "CHANGELOG"], note = "WRITE[CHANGELOG=x] WRITE[docs/说明 文档.md=x]"'))
        out = self.go("change x to 2", preset="d")
        row = self.docs(out)
        self.assertEqual((out["state"], row["allowed_paths"]), ("done", ["docs/**", "CHANGELOG"]))
        self.assertEqual(row["changed_files"], ["CHANGELOG", "docs/说明 文档.md"])
        dry = self.way("--preset", "d", "--dry-run", "change x to 2")
        self.assertEqual(dry["stages"][-1]["paths"], ["docs/**", "CHANGELOG"])

    def test_with_paths_a_default_doc_type_is_no_longer_allowed(self):
        self.conf(preset('paths = ["docs/**"], note = "WRITE[README.md=x]"'))
        out = self.go("change x to 2", preset="d", code=1)
        self.assertEqual(self.docs(out)["outside_paths"], ["README.md"])

    def test_a_text_file_with_a_space_and_chinese_in_its_name_is_not_a_doc(self):
        self.conf(preset('note = "WRITE[工具 说明.txt=x]"'))
        out = self.go("change x to 2", preset="d", code=1)
        self.assertEqual(self.docs(out)["outside_paths"], ["工具 说明.txt"])

    def test_deleting_or_renaming_a_code_file_counts(self):
        self.conf(preset('note = "DELETE[a.py] WRITE[a.md=moved]"'))
        out = self.go("change x to 2", preset="d", code=1)
        row = self.docs(out)
        self.assertEqual((row["outside_paths"], row["changed_files"]), (["a.py"], ["a.md", "a.py"]))

    def test_renaming_a_doc_to_a_doc_is_fine(self):
        (self.work / "OLD.md").write_text("old\n", encoding="utf-8")
        self.commit("OLD.md")
        self.conf(preset('note = "DELETE[OLD.md] WRITE[docs/NEW.md=old]"'))
        out = self.go("change x to 2", preset="d")
        self.assertEqual((out["state"], self.docs(out)["changed_files"]), ("done", ["OLD.md", "docs/NEW.md"]))

    def test_a_review_that_does_not_pass_starts_no_docs_stage(self):
        self.conf(preset('note = "WRITE[README.md=x]"'))
        out = self.go("change x to 2", preset="d", env={"FAKE_REVIEW": "issues,issues"}, code=1)
        self.assertEqual(out["stopped_at"], "review (again)")
        self.assertNotIn("docs", [s["stage"] for s in out["stages"]])
        self.assertFalse((self.work / "README.md").exists())
        self.assertFalse(any(": docs]" in x for x in self.prompts()))

    def test_with_a_check_ccx_runs_it_again_after_the_docs_stage(self):
        check = f'"{sys.executable}" -c "import os,sys; sys.exit(os.path.exists(\'STOP.md\'))"'
        self.conf(preset('note = "WRITE[STOP.md=x]"'))
        out = self.go("--check", check, "change x to 2", preset="d", code=1)
        row = self.docs(out)
        self.assertEqual((out["stopped_at"], row["check"]), ("docs", "failed"))
        self.assertIn("check failed after the docs stage", out["why"])
        self.assertEqual(self.rec(row["run_id"])["check"]["passed"], False)
        prompt = next(x for x in self.prompts("claude") if ": docs]" in x)
        self.assertNotIn("STOP.md')", prompt)                   # the docs stage is not asked to run the check

    def test_a_check_that_cannot_test_anything_after_the_docs_stage_is_said_apart_from_a_failed_one(self):
        # exit 5 of a command that names pytest = "no tests ran" (check_broken); passes until the docs stage writes
        check = (f'"{sys.executable}" -c "import os,sys; sys.exit(5 if os.path.exists(\'BROKEN.md\') else 0)'
                 '  # pytest"')
        self.conf(preset('note = "WRITE[BROKEN.md=x]"'))
        out = self.go("--check", check, "change x to 2", preset="d", code=1)
        row = self.docs(out)
        self.assertEqual((out["stopped_at"], row["check"]), ("docs", "broken"))
        self.assertIn("could not test anything", out["why"])
        self.assertNotIn("the check failed", out["why"])
        rec = self.rec(row["run_id"])
        self.assertEqual(rec["kind"], "check_broken")
        self.assertTrue((self.hub / "ccx" / "runs" / row["run_id"] / "check-after-docs.log").exists()
                        or any("check-after-docs" in f.name for f in (self.hub / "ccx" / "runs" / row["run_id"]).iterdir()))

    def test_a_check_after_the_docs_stage_that_changed_ccxs_own_files_names_them(self):
        script = self.work.parent / "own.py"
        script.write_text("import os, pathlib\nf = pathlib.Path(os.environ['CCX_HUB']) / 'ccx' / 'settings.toml'\n"
                          "if os.path.exists('OWN.md'):\n    f.write_text('# x\\n', "
                          "encoding='utf-8')\n", encoding="utf-8")
        self.conf(preset('note = "WRITE[OWN.md=x]"'))
        out = self.go("--check", f'"{sys.executable}" "{script}"', "change x to 2", preset="d", code=1)
        row = self.docs(out)
        self.assertEqual((out["stopped_at"], row["check"]), ("docs", "broken"))
        self.assertTrue("settings.toml" in out["why"] and "could not test anything" not in out["why"], out["why"])
        self.assertEqual([Path(x).name for x in row["own_files_changed"]], ["settings.toml"])

    def test_with_a_check_that_passes_the_pipeline_is_done(self):
        self.conf(preset('note = "WRITE[README.md=x]"'))
        out = self.go("--check", f'"{sys.executable}" -c 0', "change x to 2", preset="d")
        self.assertEqual((out["state"], out["headline"], self.docs(out)["check"]), ("done", "DONE", "passed"))

    def test_a_check_that_shows_no_test_leaves_it_unverified(self):
        """#2314: after the build its tests are seen; after the docs stage they are not."""
        (self.work / "test_it.py").write_text("import os\nprint('' if os.path.exists('QUIET.md') else '1 passed in 0.1s')\n", encoding="utf-8")
        self.commit("test_it.py")
        self.conf(preset('note = "WRITE[QUIET.md=x]"'))
        out = self.go("--check", f'"{sys.executable}" test_it.py', "change x to 2", preset="d")
        self.assertEqual((out["state"], out["headline"], self.docs(out)["check"]), ("done", "UNVERIFIED", "unconfirmed"))
        self.assertIn("does not count", out["unverified"])

    def test_the_preview_says_who_writes_the_docs_and_which_files_it_may_change(self):
        out = self.way("--preset", "full", "--dry-run", "change x to 2")
        docs = out["stages"][-1]
        self.assertEqual((docs["stage"], docs["paths"], docs["paths_from"]),
                         ("docs", ["*.md", "*.rst", "*.adoc"], "default"))
        self.assertFalse(any("cannot run yet" in n for n in out["notes"]))
        out = self.way("--preset", "full", "change x to 2", code=1)        # still needs --yes
        self.assertEqual((out["ran"], out["needs_yes"]), (False, True))


@pytest.mark.parametrize("path,patterns,windows,doc", [
    ("README.md", pipeline.DOC_PATHS, False, True),
    ("docs/guide.RST", pipeline.DOC_PATHS, True, True),             # Windows: case does not count
    ("docs/guide.RST", pipeline.DOC_PATHS, False, False),           # elsewhere it does
    ("requirements.txt", pipeline.DOC_PATHS, False, False),
    ("docs\\a b\\说明.md", ("docs/**",), True, True),                 # backslashes, a space, Chinese
    ("Docs/x.py", ("docs/**",), True, True),
    ("Docs/x.py", ("docs/**",), False, False),
    ("src/CHANGELOG", ("CHANGELOG",), False, True),                  # no `/`: the file name alone
    ("src/docs/a.md", ("docs/*",), False, False),                    # with `/`: from the repository root
    ("docs/a/b/c.md", ("docs/*",), False, True),                     # `*` goes across `/`
    ("./mkdocs.yml", ("mkdocs.yml",), False, True),
])
def test_what_counts_as_documentation(path, patterns, windows, doc):
    assert pipeline.is_doc(path, patterns, windows=windows) is doc


# ---- the cap and an error on the way, with a stand-in for delegate.run in a real git folder ----

def _git_dir(tmp: str) -> Path:
    cwd = Path(tmp) / "w"
    cwd.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=cwd, check=True)
    return cwd


def _run(tmp, at=None, cap=None, error=None, started=False, still=None):
    """`started`: the run's record is written before `error` is raised (it had begun when it failed). `still`: the agent of the
    build that runs on after its run."""
    cwd = _git_dir(tmp)
    p = Paths(Path(tmp) / "hub")
    seats = {"plan": "read", "build": "write", "review": "read", "docs": "write"}
    lineup = pipeline.Lineup("t", cwd, "claude", tuple(
        pipeline.Seat(k, m, "T2", "test", "codex", "gpt-6.1-sol", "low") for k, m in seats.items()), (), ())
    asked = []

    def runner(**req):
        stage = req["pipeline"]["stage"]
        asked.append(stage)
        if stage == at and started:
            asked.append(req["run_id"])
            (p.runs / req["run_id"]).mkdir(parents=True, exist_ok=True)
            (p.runs / req["run_id"] / "run.json").write_text(json.dumps({"pipeline": req["pipeline"]}),
                                                             encoding="utf-8")
        if stage == at and error and not started:
            asked.append(req["run_id"])
            other = p.runs / "20990101-000000-beef"           # another ccx's run, started meanwhile
            other.mkdir(parents=True, exist_ok=True)
            (other / "run.json").write_text(json.dumps({"pipeline": req["pipeline"]}), encoding="utf-8")
        if stage == at and error:
            raise error
        if stage == "build" and still:
            (p.runs / "r-build").mkdir(parents=True, exist_ok=True)
            (p.runs / "r-build" / "run.json").write_text(json.dumps({"run_id": "r-build", "state": "finished", "agent_running": [still]}), encoding="utf-8")
        result = {"status": "done", "summary": "REVIEW: pass" if stage == "review" else "s", "files_changed": [],
                  "open_questions": ["[step] a"]}
        return {"run_id": f"r-{stage}", "to": "codex", "tier": "T2", "cwd": str(cwd), "status": "done", "ok": True,
                "kind": "ok", "state": "finished", "result": result, "planned_first_rung": "codex:x:low",
                "rung_why": "", "attempts": [{"ae_usd": 0.01, "started_at": 1, "kind": "ok"}]}
    return pipeline.run(p, {}, lineup, "change x", max_usd=cap, runner=runner), asked


def test_the_cap_stops_before_the_docs_stage():
    with tempfile.TemporaryDirectory() as tmp:
        out, asked = _run(tmp, cap=0.03)
    assert asked == ["plan", "build", "review"]
    assert (out["state"], out["stopped_at"], out["headline"]) == ("stopped", "docs", "STOPPED")
    assert "max_usd" in out["why"]


def test_the_docs_stage_waits_for_who_wrote_the_code():
    """#2148: Codex from npm starts the real program, which can be at work after its run is over."""
    me = {"pid": os.getpid(), "name": "codex", "started": "", "start": proc_start(os.getpid())}
    for still, last in ((me, "review"), ({**me, "start": "another process with this number"}, "docs")):
        with tempfile.TemporaryDirectory() as tmp, mock.patch("ccx.outlived.WAIT_S", 0.3):
            out, asked = _run(tmp, still=still)
        assert asked[-1] == last, out
        if last == "review":
            assert out["stopped_at"] == "docs" and out["state"] != "done"
            assert f"codex ({os.getpid()})" in out["why"] and f"`ccx resume {out['pipeline']}`" in out["why"], out["why"]


@pytest.mark.parametrize("ends", [True, False])
def test_a_stop_that_comes_while_the_docs_stage_waits_is_heeded(ends):
    asked_for = []

    def look(rec):
        if not asked_for:
            asked_for.append(next(Path(tmp).rglob("pipeline.json")).parent / pipeline.STOP_FILE)
            asked_for[0].touch()
            return "codex still runs"
        return None if ends else "codex still runs"
    with tempfile.TemporaryDirectory() as tmp, mock.patch("ccx.outlived.WAIT_S", 0.3), mock.patch.object(pipeline, "outlived", look):
        out, asked = _run(tmp)
        kept = json.loads((asked_for[0].parent / "pipeline.json").read_text(encoding="utf-8"))
    assert (asked[-1], out["state"], out["stopped_at"]) == ("review", "stopped", "docs"), out
    assert '"runs": []' in json.dumps(kept), kept             # no docs run noted: a later edit by hand would count as its
    assert "ccx stop" in out["why"] and ("codex still runs" in out["why"]) == (not ends)


def test_an_error_in_the_docs_stage_counts_its_cost_as_unknown():
    with tempfile.TemporaryDirectory() as tmp:
        with pytest.raises(RuntimeError, match="boom"):
            _run(tmp, at="docs", error=RuntimeError("boom"))
        saved = json.loads(next((Path(tmp) / "hub").rglob("pipeline.json")).read_text(encoding="utf-8"))
    assert (saved["state"], saved["stopped_at"]) == ("failed", "docs")
    assert saved["missing_cost_n"] == 1 and saved["cost"].startswith("at least $0.0300")


def test_an_os_error_after_the_run_started_counts_its_cost_as_unknown():
    with tempfile.TemporaryDirectory() as tmp:
        out, asked = _run(tmp, at="docs", error=OSError("disk full"), started=True)
    assert (out["state"], out["stopped_at"], out["missing_cost_n"]) == ("failed", "docs", 1)
    assert f"run {asked[-1]} stopped with an error: OSError: disk full" in out["why"]
    assert out["cost"].startswith("at least $0.0300")


@pytest.mark.parametrize("why", [ValueError("not in security.allowed_models"), SessionBusy("its agent itself still runs")])
def test_a_refusal_before_the_run_started_costs_nothing_whatever_other_runs_appear(why):
    with tempfile.TemporaryDirectory() as tmp:
        out, asked = _run(tmp, at="docs", error=why)
        reserved = Path(tmp) / "hub" / "ccx" / "runs" / asked[-1]
        assert not reserved.exists()                       # the empty folder it reserved is gone
    assert (out["state"], out["stopped_at"]) == ("failed", "docs")
    assert "it could not start" in out["why"] and "missing_cost_n" not in out and out["usd"] == 0.03


@pytest.mark.parametrize("bad,says", [
    ("C:/repo/docs/**", "drive"), ("D:\\\\x.md", "drive"), ("../README.md", "`..`"), ("docs/", "ends with `/`"),
    ("docs\\\\", "ends with `/`"),
])
def test_paths_that_can_never_match_are_refused_when_read(bad, says):
    cfg = {"presets": {"d": {"stages": [{"kind": "build"}, {"kind": "docs", "paths": ["*.md", bad.replace("\\\\", "\\")]}]}}}
    with pytest.raises(ValueError) as e:
        pipeline.load(cfg, "d")
    assert says in str(e.value) and "docs/**" in str(e.value) and "stage 2 (docs), field paths" in str(e.value)


def test_a_bare_name_without_a_slash_is_allowed():
    cfg = {"presets": {"d": {"stages": [{"kind": "build"}, {"kind": "docs", "paths": ["docs", "/README.md"]}]}}}
    assert pipeline.load(cfg, "d")[1].paths == ("docs", "/README.md")
