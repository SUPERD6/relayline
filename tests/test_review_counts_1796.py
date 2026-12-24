"""One rule for "was it really reviewed" (#1796): a pass that `assessment.review_status` does not count is never shown
as a plain "pass", whoever reads it: the receipt, the MCP answer, the packet for the next AI, the page, the queue. The
two ways of working that write a review themselves (`ccx way`, a preset) mark one of the writer's own company. And a
reviewer the person wrote in [review] that cannot be asked is said, with why (#1791). Fakes only."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_pipeline_run_917 import _lineup, _record  # noqa: E402
from test_allowlist_enforce_1059 import Base  # noqa: E402
from test_review_who_can import LUNA, TestTheReceipt as _Receipt  # noqa: E402
from test_third_vendor import _path_with_only_python_and_git  # noqa: E402
from test_ui import put_run  # noqa: E402

from ccx import accept, assessment, autonomy, handoff_store, modeltable, pipeline, relaypack, review, stop, ui, ways  # noqa: E402
from ccx.agents import NAMES  # noqa: E402
from ccx.config import DEFAULT_TIERS, Paths, load_config, paths  # noqa: E402
from ccx.mcp_jobs import Jobs  # noqa: E402
from ccx.receipt import compact, recap  # noqa: E402

RID = "20260101-000000-aaaa"
STRINGS = json.loads((Path(ui.__file__).parent / "ui_static" / "strings.json").read_text(encoding="utf-8"))
SAME = "pass (not independent: counts as not reviewed)"
DOUBT = "pass (incomplete or in doubt: not counted as passed)"
# a review as recorded, what the pages show for it, what a line of text says
NOT_COUNTED = {
    "same vendor": ({"independent": False, "same_vendor": True, "note": "same vendor"}, "not-independent", SAME),
    "no note": ({"independent": False}, "not-independent", SAME),
    "lists problems": ({"issues": ["[must] a.py:1 - x - wrong"]}, "issues",
                       "pass (it lists problems: not counted as passed)"),
    "downgraded": ({"downgraded": True}, "unknown", DOUBT),
    "partial": ({"status": "partial"}, "unknown", DOUBT),
    "each other": ({"mutual": True, "independent": False}, "mutual", "reviewed by each other"),
}


def _rec(tmp_path, **review):
    return {"run_id": RID, "state": "finished", "ok": True, "kind": "ok", "agent": "claude", "to": "claude",
            "model": "opus", "tier": "T3", "effort": "high", "mode": "write", "cwd": str(tmp_path), "ts": 1.0,
            "attempts": [{"agent": "claude", "model": "opus", "effort": "high", "rung": "claude:opus:high", "kind": "ok"}],
            "result": {"status": "done", "summary": "x", "files_changed": ["a.py"]},
            "review": {"verdict": "pass", "by": "claude:haiku:low", **review}}


def _jobs(at):
    (project := at / "project").mkdir(parents=True)
    handoff_store.init(at / "state", "room", project, ["claude", "codex"])
    return Jobs(at / "state", "room", "claude")


def _lines(tmp_path, rec) -> dict[str, str]:
    """Every place that says it in a line of text."""
    jobs, pack = _jobs(tmp_path), relaypack.build(Paths(tmp_path / "hub"), rec, tmp_path)
    return {"recap": recap(rec, compact(rec)).split("review=")[1],
            "ccx_show": jobs._short(RID, rec, False)["review"],
            "ccx_show part=review": jobs._part(RID, rec, "review").split(f"{RID}: ")[1],
            "hand-over": relaypack.render(pack).split("Review by claude:haiku:low: ")[1],
            "stopped": stop.stopped_hint({**rec, "stop_requested": True}).split("the review said ")[1]}


def _pages(rec) -> dict[str, str]:
    """Every place on the pages, as the key its wording is looked up by."""
    rd = ui.Reader(Paths(Path(rec["cwd"]) / "hub"))
    return {"card": ui.piece_of_run(rd, rec, None, 2.0, "t")["review"]["verdict"],
            "history": next(h["k"] for h in ui.hist_of_run(rec, "t") if h["k"].startswith("h_review_"))[len("h_review_"):],
            "map": ui.receipt_row(rd, rd.p, rec, None, {})["review"],
            "run page": ui.full_run(rd, RID)["review"]["verdict"]}


def _seen(tmp_path, rec):
    put_run(tmp_path / "hub", RID, tmp_path, **{k: v for k, v in rec.items() if k not in ("run_id", "cwd")})
    return _lines(tmp_path, rec), _pages(rec)


@pytest.mark.parametrize("case", NOT_COUNTED)
def test_a_pass_that_does_not_count_is_nowhere_a_plain_pass(tmp_path, case):
    extra, shown, said = NOT_COUNTED[case]
    rec = _rec(tmp_path, **extra)
    lines, pages = _seen(tmp_path, rec)
    assert {k: v for k, v in lines.items() if not v.startswith(said)} == {}
    assert set(pages.values()) == {shown}, pages
    assert accept.evidence(rec) is None                      # `ccx q done` of several pieces: no evidence for this one
    if rec["review"].get("independent") is False:
        assert compact(rec)["review"]["independent"] is False
        card = ui.piece_of_run(ui.Reader(Paths(tmp_path / "hub")), rec, None, 2.0, "t")
        assert ui.STEP["review"] in card["skip"]             # drawn as a step that was not done


def test_no_automatic_merge_on_a_review_by_the_writers_own_company(tmp_path):
    said = assessment.assess(_rec(tmp_path, independent=False))
    assert [x for x in autonomy._assessed(said, {"check"}) if "same vendor" in x]


def test_a_real_pass_reads_as_before(tmp_path):
    rec = _rec(tmp_path, by="codex:gpt-6-luna:low")
    rec["review"]["by"] = "claude:haiku:low"                 # only the name _lines looks for
    lines, pages = _seen(tmp_path, rec)
    assert all(v.startswith("pass") and "count" not in v for v in lines.values()), lines
    assert set(pages.values()) == {"pass"}
    assert accept.evidence(rec) and "independent" not in compact(rec)["review"]


def test_the_page_has_words_in_both_languages_for_all_it_can_be_told():
    shown = {assessment.review_shown({"verdict": v, **extra}) for extra in ({}, *(x[0] for x in NOT_COUNTED.values()))
             for v in ("pass", "issues", "unknown")}
    assert shown == {"pass", "issues", "unknown", "not-independent", "mutual"}
    for lang in ("zh", "en"):
        assert [k for v in sorted(shown) for k in (f"rv_{v}", f"h_review_{v}", f"map_rv_{v}") if not STRINGS[lang].get(k)] == []


def _pipeline(tmp_path, reviewer, builder="codex"):
    def runner(**req):
        stage = req["pipeline"]["stage"]
        out = _record(stage, tmp_path)
        who = reviewer if stage == "review" else builder
        out.update(to=who, agent=who, attempts=[{**out["attempts"][0], "agent": who, "model": "m"}])
        if stage == "review":
            out["result"] = {"status": "done", "summary": "REVIEW: pass", "open_questions": []}
        return out
    lineup = _lineup(tmp_path)
    seats = tuple(s if s.kind != "review" else type(s)(**{**s.__dict__, "agent": reviewer}) for s in lineup.seats)
    lineup = type(lineup)(**{**lineup.__dict__, "seats": seats})
    return pipeline.run(Paths(tmp_path / "hub"), {}, lineup, "change x", runner=runner)


def test_a_preset_whose_reviewer_is_of_the_builders_company_says_so(tmp_path):
    out = _pipeline(tmp_path, "codex")
    row = next(s for s in out["stages"] if s["stage"] == "review")
    assert (row["verdict"], row["independent"]) == ("pass", False) and "same vendor" in row["note"]
    assert f"  review {SAME}, nothing executed" in "\n".join(pipeline.receipt_lines(out))
    out = _pipeline(tmp_path, "claude")
    assert "independent" not in next(s for s in out["stages"] if s["stage"] == "review")
    assert "  review pass, nothing executed" in "\n".join(pipeline.receipt_lines(out))


@pytest.mark.parametrize("ran, counts", [("codex", True), ("claude", False)])
def test_a_planner_that_accepts_its_own_companys_work_says_so(tmp_path, ran, counts):
    """The build may have moved to the planner's company on the way (out of quota, say)."""
    saved = []

    def runner(**kw):
        label = kw.get("label") or ""
        who = kw["to"] if label.endswith(":plan") or label.startswith("review:") else ran
        said = "REVIEW: pass" if label.startswith("review:") else "s"
        saved.append({"run_id": f"r{len(saved)}", "to": who, "agent": who, "cwd": str(tmp_path), "ok": True, "kind": "ok",
                      "attempts": [{"agent": who, "model": "m", "kind": "ok"}],
                      "result": {"status": "done", "summary": said, "open_questions": [] if said != "s" else ["[step] a"]}})
        return saved[-1]
    out = ways.run(Paths(tmp_path / "hub"), "change x",
                   {"way": "plan_build", "roles": {"planner": "claude", "builder": "codex"}}, cwd=tmp_path, runner=runner)
    assert out["acceptance"]["verdict"] == "pass"
    assert out["acceptance"].get("independent", True) is counts
    build = next(r for r in saved if "review" in r)
    assert (assessment.review_status(build) == "passed") is counts


@pytest.mark.parametrize("replaced", [False, True])
def test_the_settings_as_shipped_are_no_news_whoever_is_installed(replaced):
    if replaced:                                             # `ccx models use` rewrites [review] also, not the person
        modeltable.use(paths(), load_config(paths()), "gpt-6.3-astra", LUNA, "codex")
    cfg = load_config(paths())
    for writer in NAMES:
        for here in ({"codex"}, {"claude"}, {"gemini"}, set(NAMES)):
            told: dict = {}
            review.reviewers(cfg, writer, here.__contains__, paths(), unusable=told)
            assert told == {}, (writer, here)


def test_the_settings_file_names_who_can_be_written_there():
    text = DEFAULT_TIERS.read_text(encoding="utf-8")
    assert "、".join(NAMES) in text.split("\nby = {}\n")[0][-600:]


def test_the_ai_that_asked_through_mcp_is_told_who_was_not_asked(tmp_path):
    why = ["codx:x:low: ccx knows no tool named 'codx' that can review"]
    assert _jobs(tmp_path)._short(RID, _rec(tmp_path, passed_over=why), False)["passed_over"] == why
    assert "passed_over" not in _jobs(tmp_path / "2")._short(RID, _rec(tmp_path), False)


class TestAReviewerThatCannotBeAsked(Base):
    """#1791: through a whole `ccx run`, one test for each reason."""
    reviewed = _Receipt.reviewed

    def settings(self, text):
        with open(self.hub / "ccx" / "tiers.toml", "a", encoding="utf-8") as f:
            f.write(f"\n[review]\n{text}\n")

    def said(self, text, *who, **kw):
        """(the review as the receipt has it, the lines about the one that was written)."""
        (self.hub / "ccx").mkdir(exist_ok=True)
        self.settings(text)
        rv = self.reviewed(40, *who, **kw)["review"]
        return rv, rv.get("passed_over") or []

    def test_a_provider(self):
        rv, why = self.said('by = { claude = "deepseek:deepseek-flash:medium" }')
        self.assertEqual(rv["verdict"], "pass")                # the next one reviews: a wrong pin stops nothing
        self.assertEqual(len(why), 1)
        self.assertIn("deepseek:deepseek-flash:medium: deepseek is a provider: ccx can give it work, but it cannot "
                      "review yet", why[0])
        self.assertIn(", ".join(NAMES), why[0])

    def test_a_misspelt_name(self):
        rv, why = self.said('by = { claude = "codx:x:low" }')
        self.assertEqual((rv["verdict"], len(why)), ("pass", 1))
        self.assertIn("codx:x:low: ccx knows no tool named 'codx' that can review; these can: codex, claude", why[0])

    def test_one_that_is_not_written_out(self):
        rv, why = self.said('by = { claude = "codex" }')
        self.assertEqual((rv["verdict"], why), ("pass", ["codex: not written as agent:model:effort"]))

    def test_one_that_is_not_installed(self):
        self.env.pop("CCX_ANTIGRAVITY_BIN", None)
        rv, why = self.said('by = { claude = "antigravity:some-model:default" }', PATH=_path_with_only_python_and_git())
        self.assertEqual((rv["verdict"], why), ("pass", ["antigravity:some-model:default: antigravity is not installed here"]))

    def test_one_of_the_writers_own_company(self):
        rv, why = self.said('by = { claude = "claude:haiku:low" }')
        self.assertEqual((rv["verdict"], why), (
            "pass", ["claude:haiku:low: of the company that did the work, so not an independent reviewer"]))

    def test_it_is_not_called_passed_over_when_it_reviewed_after_all(self):
        """Nobody else could, so the fresh session of the writer's own company is the one that was written."""
        for name in ("CCX_GEMINI_BIN", "CCX_CODEX_BIN"):
            self.env.pop(name)
        rv, why = self.said('by = { claude = "claude:haiku:low" }', PATH=_path_with_only_python_and_git())
        self.assertEqual((rv["verdict"], rv["by"], rv["independent"], why), ("pass", "claude:haiku:low", False, []))

    def test_a_model_that_is_not_allowed_is_said_once(self):
        self.allow("codex:an-unpriced-model")
        rv, why = self.said(f'by = {{ claude = "codex:{LUNA}:high" }}')
        self.assertEqual((rv["by"].split(":")[0], why), (
            "gemini", [f"codex:{LUNA}:high: its model is not in security.allowed_models"]))

    def test_also_written_as_one_text(self):
        rv, why = self.said('also = "codex:gpt-6-luna:high"')
        self.assertEqual((rv["verdict"], len(why)), ("pass", 1))
        self.assertIn("[review] also takes a list", why[0])

    def test_a_wrong_pin_hides_no_other_reason_and_does_not_stop_reviewer(self):
        self.allow("codex:an-unpriced-model")
        rv, why = self.said('by = { claude = "codex" }')
        self.assertEqual((rv["verdict"], why[0]), ("pass", "codex: not written as agent:model:effort"))
        self.assertIn("security.allowed_models", why[1])
        cfg = {**load_config(paths()), "security": {}, "review": {"by": {"claude": "codex:luna"}}}
        self.assertEqual(review.named_reviewer(cfg, "codex", lambda a: True)[0], "codex")

    def test_a_wrong_one_in_also(self):
        rv, why = self.said(f'also = ["codx:x:low", "codex:{LUNA}:high"]')
        self.assertEqual((rv["verdict"], len(why)), ("pass", 1))
        self.assertIn("codx:x:low: ccx knows no tool named", why[0])

    def test_a_pin_that_works_and_one_for_another_writer_are_no_news(self):
        rv, why = self.said(f'by = {{ claude = "codex:{LUNA}:high", codex = "claude:haiku:low" }}')
        self.assertEqual((rv["verdict"], rv["by"], why), ("pass", f"codex:{LUNA}:high", []))


del _Receipt                      # imported for its helper: its own tests run in their own file
