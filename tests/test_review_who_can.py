"""Who reviews when security.allowed_models leaves a vendor without its T1 model, and when a reviewer is short of quota.
Fakes only: no real CLI, account or model."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_allowlist_enforce_1059 import Base  # noqa: E402
from test_available import claude_quota, codex_quota, logged_in  # noqa: E402
from test_third_vendor import _path_with_only_python_and_git  # noqa: E402
from vendor_combo import installed  # noqa: E402

from ccx import agents, available as availability, joblimits, latereview, modeltable, paidreview, review, review_tests  # noqa: E402
from ccx.config import load_config, paths  # noqa: E402
from ccx.request import Request  # noqa: E402

ASTRA, LUNA = "gpt-6.3-astra", "gpt-6-luna"
CODEX, GEMINI, CLAUDE = ("codex", LUNA, "low"), ("gemini", "flash-lite", "default"), ("claude", "haiku", "low")


def settings(*listed, **rv):
    cfg = load_config(paths())
    cfg["security"], cfg["review"] = {"allowed_models": list(listed)}, {**cfg["review"], "also": [], **rv}
    return cfg


def full(cfg, cands):
    return review.at_full_effort(paths(), cfg, cands)


def test_a_vendor_whose_t1_model_is_not_listed_reviews_with_one_that_is():
    for weak in (True, False):                 # the small daily review too, which asks only for each vendor's cheapest
        left: list = []
        cfg = settings(f"codex:{ASTRA}")
        got = review.reviewers(cfg, "claude", lambda a: a in ("codex", "claude"), paths(), cheapest=weak, unlisted=left)
        assert full(cfg, got) == [("codex", ASTRA, "xhigh")]
    got = review.reviewers(settings(f"codex:{ASTRA}", "codex:gpt-6.1-sol"), "claude", lambda a: a == "codex", paths())
    assert [m for _, m, _ in got] == ["gpt-6.1-sol"]                       # the cheaper of two listed ones
    pinned = settings(f"codex:{ASTRA}", by={"claude": f"codex:{ASTRA}:max"})
    assert review.reviewers(pinned, "claude", lambda a: a == "codex", paths())[0] == ("codex", ASTRA, "max")


def test_without_a_listed_model_that_routing_knows_the_vendor_stays_out():
    left: list = []
    cfg = settings("codex:an-unpriced-model")
    assert review.reviewers(cfg, "claude", lambda a: a == "codex", paths(), unlisted=left) == []
    assert set(left) == {f"codex:{LUNA}"}


def test_no_list_or_a_listed_t1_model_changes_nothing():
    both = lambda a: a in ("codex", "claude")  # noqa: E731
    for cfg in (settings(), settings(f"codex:{LUNA}")):
        assert review.reviewers(cfg, "claude", both, paths(), cheapest=True) == [CODEX]
        assert review.reviewers(cfg, "claude", both, paths())[0] == CODEX


def test_a_listed_t1_model_at_a_guessed_effort_is_asked_once():
    for effort in ("low", "xhigh"):
        cfg = settings(f"codex:{ASTRA}")
        cfg["tiers"] = {**cfg["tiers"], "T1": {**cfg["tiers"]["T1"], "codex": {"model": ASTRA, "effort": effort}}}
        got = review.reviewers(cfg, "claude", lambda a: a == "codex", paths())
        assert full(cfg, got) == [("codex", ASTRA, "xhigh")]
    cfg["tiers"]["T1"]["codex"]["effort"] = "low"
    cfg["review"]["by"] = {"claude": f"codex:{ASTRA}:low"}                    # written in the settings: kept
    got = review.reviewers(cfg, "claude", lambda a: a == "codex", paths(), cheapest=True)
    assert full(cfg, got) == [("codex", ASTRA, "low")]


def test_the_same_vendor_fallback_uses_a_listed_model_too():
    only = lambda a: a == "codex"  # noqa: E731
    cfg = settings(f"codex:{ASTRA}")
    assert full(cfg, review.same_vendor_reviewers(cfg, "codex", only, p=paths())) == [("codex", ASTRA, "xhigh")]
    assert review.same_vendor_reviewers(settings(), "codex", only, p=paths()) == [CODEX]
    left: list = []
    assert review.same_vendor_reviewers(settings("codex:an-unpriced-model"), "codex", only, left, p=paths()) == []
    assert left == [f"codex:{LUNA}"]


def test_a_reviewer_named_without_a_model_or_effort_gets_the_same_ones():
    yes = lambda a: True  # noqa: E731
    cfg = settings(f"codex:{ASTRA}")
    assert review.named_reviewer(cfg, "codex", yes) == ("codex", ASTRA, "xhigh")
    assert review.named_reviewer(cfg, f"codex:{ASTRA}", yes) == ("codex", ASTRA, "xhigh")
    assert review.named_reviewer(cfg, f"codex:{ASTRA}:low", yes)[2] == "low"             # said for this run
    by = settings(f"codex:{ASTRA}", by={"claude": f"codex:{ASTRA}:medium"})
    assert review.named_reviewer(by, "codex", yes)[2] == "medium"                        # said in the settings


def test_late_review_cannot_use_a_saved_name_that_the_job_excludes(monkeypatch):
    monkeypatch.setattr(agents, "find_bin", lambda a: a in ("claude", "gemini"))
    rec = {"run_id": "change", "attempts": [{"agent": "codex"}], "reviewer": "claude:opus:high",
           "job_limits": {"not_these": ["claude"]}}
    with pytest.raises(latereview.NotNow, match="claude is to take no part") as refused:
        latereview._plan(paths(), settings(), rec)
    assert not refused.value.waiting and refused.value.by_hand


@pytest.mark.parametrize("named", [True, False])
def test_a_late_review_does_not_take_the_page_s_own_pick_for_a_name(monkeypatch, named):
    """With exclusions, read review notes whom the page picked as `reviewer`. Only a name the person gave overrides tests_model."""
    monkeypatch.setattr(agents, "find_bin", lambda a: a in ("claude", "antigravity"))
    monkeypatch.setattr(availability, "why_not_paid", lambda *a, **kw: "")
    limits = {"not_these": ["gemini"], **({"reviewer": {"agent": "claude", "model": "haiku", "effort": "low"}} if named else {})}
    rec = {"run_id": "change", "to": "codex", "attempts": [{"agent": "codex"}], "reviewer": "claude:haiku:low", "job_limits": limits}
    tests, read = settings(mode="tests", tests_model="claude:opus:high"), settings()
    assert joblimits.reviewer_of(tests, rec) == ("claude:haiku:low" if named else None)
    assert joblimits.reviewer_of(read, rec) == "claude:haiku:low"
    for nobody_out in (None, {}, {"check": "npm test"}):              # then the page picks none: it was named at a terminal
        assert joblimits.reviewer_of(tests, {**rec, "job_limits": nobody_out}) == "claude:haiku:low"
    # the one named there may not judge its own work, so the page picked another
    assert joblimits.reviewer_of(tests, {**rec, "job_limits": {**limits, "reviewer": {"agent": "codex"}}}) is None
    looked = []
    monkeypatch.setattr(review, "named_reviewer", lambda cfg, spec, installed: looked.append(spec) or CLAUDE)
    assert latereview._plan(paths(), tests, rec) == (None, [], "")
    assert looked == (["claude:haiku:low"] if named else [])


@pytest.mark.parametrize("named", [True, False])
def test_the_fix_after_a_late_review_does_not_take_it_for_a_name_either(tmp_path, monkeypatch, named):
    limits = {"not_these": ["gemini"], **({"reviewer": {"agent": "claude"}} if named else {})}
    rec = {"run_id": "change", "to": "codex", "cwd": str(tmp_path), "reviewer": "claude:haiku:low", "job_limits": limits}
    asked = []
    monkeypatch.setattr(latereview, "_why_no_fix", lambda *a: "")
    monkeypatch.setattr(latereview, "_change", lambda *a, **kw: None)
    monkeypatch.setattr(latereview, "_capped", lambda *a: asked.append(a[0].reviewer) or True)
    monkeypatch.setattr(latereview.jobcost, "later", lambda *a: None)
    latereview._fix(paths(), settings(mode="tests", tests_model="claude:opus:high"), {**rec, "max_usd": {"cap": 1}}, {"cwd": str(tmp_path), "again": {}})
    assert asked == (["claude:haiku:low"] if named else [None])


def test_the_page_s_own_pick_does_not_become_a_name_when_the_job_goes_on(tmp_path):
    p, prev = paths(), {"run_id": "change", "to": "codex", "job_limits": {"not_these": ["gemini"]}}
    for kept in (True, False):
        req = Request(to="codex", brief="more", cwd=tmp_path, reviewer="claude:haiku:low", reviewer_kept=kept)
        joblimits.go_on(p, req, prev)
        assert ("reviewer" in req.job_limits) is not kept


@pytest.mark.parametrize("left", [0, 1], ids=["spent", "no-authorization"])
def test_excluded_reviewer_does_not_become_a_temporary_wait(tmp_path, monkeypatch, left):
    monkeypatch.setattr(agents, "find_bin", lambda a: a == "claude")
    monkeypatch.setattr(paidreview.daymoney, "left", lambda *a: (left, "daily limit"))
    monkeypatch.setattr(paidreview, "not_payable", lambda *a: "missing authorization" if left else "daily limit")
    cfg = settings(late=True)
    cfg["providers"] = {"deepseek": {"agent": "claude", "daily_usd": 1}}
    rec = {"run_id": "change", "attempts": [{"agent": "codex"}], "reviewer": "deepseek:deepseek-flash:high",
           "job_limits": {"not_these": ["deepseek"]}}
    with pytest.raises(latereview.NotNow, match="deepseek is to take no part") as refused:
        latereview._plan(paths(), cfg, rec)
    assert not refused.value.waiting and "look at the change yourself" in refused.value.by_hand
    req = Request(to="codex", brief="change x", cwd=tmp_path, review="on", reviewer=rec["reviewer"])
    review.review_run(req, paths(), joblimits.within(cfg, rec["job_limits"]), rec, tmp_path, tmp_path,
                      saved=review.Saved({}, (["a.py"], "+x = 2")), run_agent=lambda req, p: pytest.fail(req.to))
    assert rec["review"]["verdict"] == "not-run" and not rec["review"].get("owed")


def test_rechecking_read_only_access_does_not_wait_for_excluded_agents(monkeypatch):
    monkeypatch.setattr(agents, "others", lambda *a, **kw: ["claude", "gemini"])
    monkeypatch.setattr(agents, "unsafe_to_read", lambda *a: "read-only check failed")
    waiting = paidreview.not_today(paths(), settings(takes_no_part=["claude"]), {}, ())
    assert [row["who"] for row in waiting] == ["gemini"]


@pytest.mark.parametrize("provider,model", [("deepseek", "deepseek-flash"), ("custom", "other:tag")])
def test_provider_pin_is_never_a_model_of_the_first_test_reviewer(tmp_path, provider, model):
    cfg = settings(mode="tests", tests_model=f"{provider}:{model}:high")
    cfg["providers"]["custom"] = {"agent": "claude"}
    rec = {"run_id": "change", "attempts": [{"agent": "codex"}]}
    review_tests.run_review(Request(to="codex", brief="change x"), paths(), cfg, rec, tmp_path, tmp_path,
                            [CLAUDE], "asked", run_agent=lambda req, p: pytest.fail(f"asked {req.to} for {req.model}"))
    rv = rec["review"]
    assert rv["verdict"] == "unknown" and rv["independent"] is False and rv["reviewer_calls"] == []
    assert provider in rv["unknown_reasons"][0] and not (tmp_path / "review-tests").exists()


@pytest.mark.parametrize("pin,available,reason", [
    ("claude:opus:high", ("claude", "gemini"), "claude is to take no part"),
    ("claude:opus:high", ("claude",), "take no part in this job: claude"),
    ("gemini:pro:high", ("claude", "gemini"), "security.allowed_models"),
    ("antigravity:custom:high", ("claude", "gemini"), "not an eligible test reviewer"),
])
def test_saved_change_checks_the_final_test_reviewer_before_starting(tmp_path, monkeypatch, pin, available, reason):
    monkeypatch.setattr(agents, "find_bin", lambda a: a in available)
    rec = {"run_id": "change", "attempts": [{"agent": "codex"}], "job_limits": {"not_these": ["claude"]}}
    cfg = joblimits.within(settings("gemini:flash-lite", mode="tests", tests_model=pin), rec["job_limits"])
    req = Request(to="codex", brief="change x", cwd=tmp_path, review="on")
    saved = review.Saved({}, (["a.py"], "+x = 2"))
    review.review_run(req, paths(), cfg, rec, tmp_path, tmp_path, saved=saved,
                      run_agent=lambda req, p: pytest.fail(f"asked {req.to}"))
    rv = rec["review"]
    assert rv["verdict"] == "unknown" and rv["independent"] is False and rv["reviewer_calls"] == []
    assert any(reason in line for line in rv["unknown_reasons"])
    assert not (tmp_path / "review-tests").exists()


def test_pin_can_pick_another_eligible_agent_and_model(tmp_path, monkeypatch):
    monkeypatch.setattr(agents, "find_bin", lambda a: a in ("claude", "gemini"))
    cfg = settings("claude:opus", "claude:haiku", mode="tests", tests_model="claude:opus:high")
    rec = {"run_id": "change", "attempts": [{"agent": "codex"}]}
    asked = []

    def answer(req, p):
        asked.append((req.to, req.model, req.effort, req.fallback))
        return {"ok": False, "agent": req.to, "error": "unavailable"}

    review_tests.run_review(Request(to="codex", brief="change x"), paths(), cfg, rec, tmp_path, tmp_path,
                            [GEMINI, CLAUDE], "asked", run_agent=answer)
    assert asked == [("claude", "opus", "high", False)]
    assert rec["review"]["verdict"] == "unknown"


@pytest.mark.parametrize("available", [("claude", "antigravity"), ("antigravity",)])
@pytest.mark.parametrize("stop", ["", "read-only", "budget", "unlisted"])
def test_explicit_test_model_without_an_automatic_tier(tmp_path, monkeypatch, stop, available):
    monkeypatch.setattr(agents, "find_bin", lambda a: a in available)
    cfg = settings("antigravity:other" if stop == "unlisted" else "antigravity:custom",
                   mode="tests", tests_model="antigravity:custom:high")
    assert "antigravity" not in cfg["tiers"]["T1"]
    if stop == "read-only":
        monkeypatch.setattr(agents, "unsafe_to_read", lambda p, cfg, agent: "read-only check failed" if agent == "antigravity" else "")
    if stop == "budget":
        monkeypatch.setattr(paidreview, "not_payable", lambda cfg, agent, model, p: "budget spent" if model == "custom" else "")
    # What is left of its plan is no matter here: without this, ccx asks the program that find_bin only pretends to have.
    monkeypatch.setattr(availability, "why_not_paid", lambda *a, **kw: "")
    rec = {"run_id": "change", "attempts": [{"agent": "codex"}]}
    asked = []

    def answer(req, p):
        asked.append((req.to, req.model, req.effort, req.pinned))
        return {"ok": False, "agent": req.to, "error": "unavailable"}

    req = Request(to="codex", brief="change x", cwd=tmp_path, review="on")
    review.review_run(req, paths(), cfg, rec, tmp_path, tmp_path, saved=review.Saved({}, (["a.py"], "+x = 2")), run_agent=answer)
    if stop:
        assert not asked and rec["review"]["independent"] is False
        reason = "security.allowed_models" if stop == "unlisted" else stop
        assert reason in rec["review"]["unknown_reasons"][0]
    else:
        assert asked == [("antigravity", "custom", "high", False)]


@pytest.mark.parametrize("candidates", [[CLAUDE], []])
def test_test_model_does_not_opt_in_a_new_paid_reviewer(tmp_path, monkeypatch, candidates):
    monkeypatch.setattr(agents, "find_bin", lambda a: a in ("claude", "dsh"))
    monkeypatch.setattr(agents, "unsafe_to_read", lambda *a: "")
    monkeypatch.setattr(paidreview, "not_payable", lambda *a: "")
    cfg = settings(mode="tests", tests_model="dsh:deepseek-flash:high")
    rec = {"run_id": "change", "attempts": [{"agent": "codex"}]}
    review_tests.run_review(Request(to="codex", brief="change x"), paths(), cfg, rec, tmp_path, tmp_path,
                            candidates, "asked", run_agent=lambda req, p: pytest.fail(req.to))
    assert rec["review"]["verdict"] == "unknown" and not rec["review"]["reviewer_calls"]
    assert "billed per token" in rec["review"]["unknown_reasons"][0]


@pytest.mark.parametrize("pin,prior,reason", [
    ("llama3:8b", [], "no reviewer from another vendor installed"),
    ("deepseek:deepseek-flash:high", [], "can only review by reading"),
    ("codex:custom:high", [], "same vendor"),
    ("antigravity:custom:high", ["gemini"], "same vendor"),
    ("claude:custom:high", [], "not installed here"),
])
def test_an_empty_candidate_list_still_requires_a_qualified_test_reviewer(tmp_path, monkeypatch, pin, prior, reason):
    monkeypatch.setattr(agents, "find_bin", lambda a: a in ("codex", "antigravity"))
    rec = {"run_id": "change", "attempts": [{"agent": "codex"}], "prior_writers": prior}
    review_tests.run_review(Request(to="codex", brief="change x"), paths(), settings(mode="tests", tests_model=pin),
                            rec, tmp_path, tmp_path, [], "asked", run_agent=lambda req, p: pytest.fail(req.to))
    rv = rec["review"]
    assert rv["verdict"] == "unknown" and not rv["reviewer_calls"]
    assert reason in rv["unknown_reasons"][0]


def test_a_reviewer_short_of_quota_goes_behind_the_others(monkeypatch):
    installed(monkeypatch, ["codex", "claude", "gemini"])
    logged_in("codex", "claude")
    p = paths()
    codex_quota(40)
    assert review.with_room_first(p, settings(), [CODEX, GEMINI]) == ([CODEX, GEMINI], [])
    codex_quota(90)                                            # over quota.avoid_above
    got, why = review.with_room_first(p, settings(), [CODEX, GEMINI])
    assert got == [GEMINI, CODEX]
    assert len(why) == 1 and why[0].startswith(f"codex:{LUNA}: weekly quota 10% left")
    assert review.with_room_first(p, settings(), [GEMINI, CODEX]) == ([GEMINI, CODEX], [])        # nothing moved
    pro, sol = ("gemini", "pro", "default"), ("codex", "gpt-6.1-sol", "medium")
    got, _ = review.with_room_first(p, settings(), [CODEX, GEMINI, sol, pro])
    assert got == [GEMINI, CODEX, pro, sol]                    # two are asked at most: codex stays the second
    assert review.with_room_first(p, settings(), [CODEX]) == ([CODEX], [])      # nobody else: still that one
    named = settings(by={"claude": ":".join(CODEX)})
    assert review.with_room_first(p, named, [CODEX, GEMINI]) == ([CODEX, GEMINI], [])     # the person chose it
    off = {**settings(), "quota": {"routing": "off"}}
    assert review.with_room_first(p, off, [CODEX, GEMINI]) == ([CODEX, GEMINI], [])
    codex_quota(100)                                           # used up: last, named or not, behind a tight one too
    claude_quota(0.95)
    got, why = review.with_room_first(p, named, [CODEX, CLAUDE, GEMINI])
    assert got == [GEMINI, CLAUDE, CODEX] and [w.split(":")[0] for w in why] == ["codex"]      # claude stays second


def test_one_the_person_named_keeps_its_place_at_the_effort_it_is_raised_to(monkeypatch):
    installed(monkeypatch, ["codex", "gemini"])
    logged_in("codex")
    codex_quota(90)
    modeltable.use(paths(), load_config(paths()), ASTRA, LUNA, "codex")
    cfg = {**settings(), "review": {**load_config(paths())["review"], "by": {"claude": f"codex:{ASTRA}:low"}}}
    cands = full(cfg, [("codex", ASTRA, "low"), GEMINI])                    # `low` was written for the old model
    assert cands[0] == ("codex", ASTRA, "xhigh")
    assert review.with_room_first(paths(), cfg, cands) == (cands, [])


def test_one_logged_out_goes_last(monkeypatch):
    installed(monkeypatch, ["codex", "gemini"])
    codex_quota(40)
    agents.cache_login(paths(), "codex", False)
    got, why = review.with_room_first(paths(), settings(), [CODEX, GEMINI])
    assert got == [GEMINI, CODEX] and len(why) == 1


def test_the_reason_is_the_quota_also_when_the_login_is_unknown(monkeypatch):
    installed(monkeypatch, ["codex", "gemini"])
    codex_quota(90)
    assert "weekly quota 10% left" in review.with_room_first(paths(), settings(), [CODEX, GEMINI])[1][0]


def test_the_reason_is_the_window_that_runs_out(monkeypatch):
    installed(monkeypatch, ["claude", "gemini"])
    logged_in("claude")
    claude_quota(0.7)                                          # the fuller window, with room
    for used, age in ((0.2, 600), (0.5, 1)):
        claude_quota(used, age_min=age, resets_in_h=100, window="seven_day", minutes=10080)
    why = review.with_room_first(paths(), settings(), [CLAUDE, GEMINI])[1]
    assert len(why) == 1 and why[0].startswith("claude:haiku: weekly quota 50% left, too fast to last until")


def test_two_tools_of_one_vendor_do_not_take_both_tries(monkeypatch):
    installed(monkeypatch, ["codex", "gemini", "antigravity"])
    logged_in("codex")
    codex_quota(90)
    other = ("antigravity", "gemini-flash", "default")
    assert review.with_room_first(paths(), settings(), [CODEX, GEMINI, other])[0] == [GEMINI, CODEX, other]


def test_no_reason_when_the_two_to_ask_stay_the_same(monkeypatch):
    installed(monkeypatch, ["codex", "claude"])
    logged_in("codex", "claude")
    codex_quota(20)
    claude_quota(0.9)
    five = [CODEX, CLAUDE, ("codex", "gpt-6.1-sol", "medium"), ("claude", "sonnet", "medium")]
    got, why = review.with_room_first(paths(), settings(), five)
    assert (got[:2], why) == (five[:2], [])


def test_a_reading_that_fails_leaves_the_order_alone(monkeypatch):
    installed(monkeypatch, ["codex", "gemini"])
    monkeypatch.setattr("ccx.quota.is_tight", lambda *a: float("80%"))
    codex_quota(90)
    assert review.with_room_first(paths(), settings(), [CODEX, GEMINI]) == ([CODEX, GEMINI], [])


def test_a_model_the_tiers_do_not_name_is_judged_by_its_quota_not_by_the_tiers(monkeypatch):
    installed(monkeypatch, ["codex", "gemini"])
    logged_in("codex")
    codex_quota(40)
    listed = ("codex", ASTRA, "xhigh")
    assert review.with_room_first(paths(), settings(f"codex:{ASTRA}"), [listed, GEMINI]) == ([listed, GEMINI], [])


class TestTheReceipt(Base):
    def reviewed(self, used, *who, how="on", code=0, **env):
        """The receipt of a run (by claude, or `who`), reviewed, with this much of Codex's week used."""
        g = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run(["git", "init", "-q"], cwd=self.work, check=True)
        (self.work / "a.py").write_text("x = 1\n", encoding="utf-8")
        subprocess.run([*g, "add", "a.py"], cwd=self.work, check=True)
        subprocess.run([*g, "commit", "-qm", "init"], cwd=self.work, check=True)
        codex_quota(used)
        who = who or ("--to", "claude", "--tier", "T2")
        r = self.ccx("run", "--from", "user", *who, "--mode", "write", "--review", how, "change x in a.py",
                     env={"FAKE_WRITE": f"{self.work / 'a.py'}=x = 2\n", "FAKE_REVIEW_BY": "codex", **env})
        self.assertIn(r.returncode, (0, 2) if code is None else (code,), r.stdout + r.stderr)
        return json.loads(r.stdout)

    def reviews(self):
        return [c["agent"] for c in self.calls() if "[ccx review" in c.get("prompt", "")]

    def test_codex_with_only_its_listed_model_reviews_claudes_work(self):
        self.allow(f"codex:{ASTRA}")
        rv = self.reviewed(40)["review"]
        self.assertEqual((rv["verdict"], rv["by"]), ("pass", f"codex:{ASTRA}:xhigh"))
        self.assertNotIn("passed_over", rv)
        self.assertEqual(self.reviews(), ["codex"])

    def test_the_small_review_ccx_starts_itself_finds_the_listed_model_too(self):
        self.allow(f"codex:{ASTRA}")
        rv = self.reviewed(40, how="auto", FAKE_CLAUDE_CHANGED="a.py")["review"]
        self.assertEqual((rv["verdict"], rv["by"], rv["reason"]), ("pass", f"codex:{ASTRA}:xhigh", "no acceptance command"))

    def test_a_confirming_review_is_not_the_same_reviewer_at_the_effort_it_is_raised_to(self):
        self.allow(f"codex:{ASTRA}")
        with open(self.hub / "ccx" / "tiers.toml", "a", encoding="utf-8") as f:
            f.write('\n[review]\nmust_needs_repro = "confirm"\n')
        self.j("models", "use", ASTRA, "--for", LUNA, "--agent", "codex")      # [review] also has LUNA at high
        py = sys.executable.replace("\\", "/")
        rv = self.reviewed(40, "--to", "claude", "--tier", "T2", "--check", f'"{py}" -c "import a; assert a.x == 2"',
                           FAKE_REVIEW="issues,pass", FAKE_REVIEW_MUST="[must] a.py:1 - x - wrong")["review"]
        self.assertEqual((rv["by"], self.reviews()), (f"codex:{ASTRA}:xhigh", ["codex"]))

    def test_another_vendor_reviews_while_codex_is_out_of_quota_and_the_receipt_says_why(self):
        rv = self.reviewed(100)["review"]
        self.assertEqual((rv["verdict"], rv["by"].split(":")[0]), ("pass", "gemini"))
        self.assertIn(f"codex:{LUNA}: weekly quota used up", rv["passed_over"][0])
        self.assertEqual(self.reviews(), ["gemini"])

    def test_one_close_to_its_limit_still_reviews_when_the_other_cannot(self):
        rv = self.reviewed(90, FAKE_STATUS_GEMINI="quota")["review"]
        self.assertEqual((rv["verdict"], rv["by"]), ("pass", f"codex:{LUNA}:low"))

    def test_a_vendor_without_a_listed_model_is_named_though_another_one_reviewed(self):
        self.allow("codex:an-unpriced-model")
        rv = self.reviewed(40)["review"]
        self.assertEqual((rv["verdict"], rv["by"].split(":")[0]), ("pass", "gemini"))
        self.assertEqual(len(rv["passed_over"]), 1)
        self.assertRegex(rv["passed_over"][0], r"^codex: .*security\.allowed_models.*\[review\] by")

    def test_a_test_review_says_that_the_list_left_nobody(self):
        self.allow("codex:an-unpriced-model", "gemini:an-unpriced-model")
        self.j("config", "set", "review.mode", "tests")
        out = self.reviewed(40)
        rv = out["review"]
        self.assertEqual((rv["verdict"], out["assessment"]["review"]), ("unknown", "unknown"))
        self.assertIn("security.allowed_models", rv["unknown_reasons"][0])

    def test_a_named_test_reviewer_is_asked_whatever_its_quota(self):
        self.j("config", "set", "review.mode", "tests")
        self.j("config", "set", "review.tests_model", LUNA)
        rv = self.reviewed(100)["review"]
        self.assertNotIn("passed_over", rv)
        self.assertEqual({c["agent"] for c in self.calls()}, {"claude", "codex"})

    def only_codex(self, model):
        for name in ("CCX_GEMINI_BIN", "CCX_CLAUDE_BIN"):
            self.env.pop(name)
        self.allow(f"codex:{model}")
        return self.reviewed(40, "--to", "codex", "--model", model, "--effort", "low",
                             PATH=_path_with_only_python_and_git())["review"]

    def test_with_only_codex_its_listed_model_reviews_and_is_not_called_independent(self):
        rv = self.only_codex(ASTRA)
        self.assertEqual((rv["verdict"], rv["by"], rv["independent"]), ("pass", f"codex:{ASTRA}:xhigh", False))

    def test_with_only_codex_and_no_model_to_pick_the_receipt_names_the_list(self):
        rv = self.only_codex("an-unpriced-model")
        self.assertEqual((rv["verdict"], rv["error"]), ("not-run", "no reviewer from another vendor installed"))
        self.assertRegex(rv["passed_over"][0], r"^codex: .*security\.allowed_models.*--reviewer")

    def test_nobody_else_and_no_quota_is_not_reviewed_and_not_done(self):
        self.env.pop("CCX_GEMINI_BIN")
        out = self.reviewed(100, FAKE_STATUS_CODEX="quota", PATH=_path_with_only_python_and_git())
        self.assertEqual(out["review"]["verdict"], "not-run")
        self.assertIn("usage limit", out["review"]["error"])
        self.assertIn("review not run (", out["recap"])
