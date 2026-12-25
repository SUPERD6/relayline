"""Three small ways a run was counted or remembered wrongly: sub-agents priced at the attempt's own model (#1650), one
model's limit taken for the whole tool's (#1665), a new agent with the session of the one before it (#1635). Fakes only."""
import copy
import json
import os
import re
import time
from pathlib import Path
from unittest import mock

import pytest

from ccx import available, delegate, learn, livecap, plan, quota, repofiles, subagents
from ccx.agents.claude import parse_claude
from ccx.cliparts import usage_dict
from ccx.config import Paths, load_config, paths
from ccx.runners import Outcome
from test_available import _no_process, claude_quota, installed, logged_in, ran, row  # noqa: F401 — the fixture is autouse
from test_ccx import Env

OWN = usage_dict(fresh=1000, write=2000, write_1h=2000, cached=50_000, out=900)
KID = {"input_tokens": 500, "cache_creation_input_tokens": 3000, "cache_read_input_tokens": 0, "output_tokens": 7000}


def result(*parts, cost=0.0123):
    """A `result` line of Claude Code: `modelUsage` has the whole session, `usage` its last request."""
    tot = {k: sum(p[k] for p in parts) for k in OWN}
    return json.dumps({"type": "result", "subtype": "success", "session_id": "s1", "total_cost_usd": cost,
                       "structured_output": {"status": "done", "summary": "ok"}, "result": "",
                       "usage": {"input_tokens": 1, "cache_creation_input_tokens": 10, "output_tokens": 5,
                                 "cache_creation": {"ephemeral_1h_input_tokens": 10}},
                       "modelUsage": {"all": {"inputTokens": tot["input_tokens"], "outputTokens": tot["output_tokens"],
                                              "cacheReadInputTokens": tot["cached_input_tokens"],
                                              "cacheCreationInputTokens": tot["cache_write_tokens"]}}})


def kid_file(home, cwd, session):
    slug = re.sub(r"[^A-Za-z0-9]", "-", str(Path(cwd).resolve()))
    return Path(home) / "projects" / slug / session / "subagents" / "agent-1.jsonl"


class TestSubAgentsPrice(Env):
    def run_claude(self, home, kid_model=None, kid=KID, ttl=None):
        """One sonnet attempt that ends by itself, with one request of a sub-agent of its own when `kid_model` is set."""
        from ccx.agents.claude import parse_claude

        def execute(agent, inv, timeout, env, stop_file=None, **_):
            if kid_model:
                f = kid_file(home, inv.cwd or self.work, "s1")
                f.parent.mkdir(parents=True, exist_ok=True)
                usage = {**kid, **({"cache_creation": {f"ephemeral_{ttl}_input_tokens": kid["cache_creation_input_tokens"]}}
                                   if ttl else {})}
                f.write_text(json.dumps({"type": "assistant", "timestamp": time.strftime(
                    "%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 5)), "message": {
                        "id": "k", "model": kid_model, "usage": usage}}) + "\n", encoding="utf-8")
            parts = [OWN, usage_dict(fresh=500, write=3000, cached=0, out=7000)] if kid_model else [OWN]
            text = result(*parts)
            return parse_claude(text, "", 0), text, ""
        self.p = Paths(self.hub)
        with mock.patch.dict(os.environ, {**self.env, "CLAUDE_CONFIG_DIR": str(home)}), \
                mock.patch.object(delegate, "execute", execute):
            rec = delegate.run(delegate.Request(to="claude", model="sonnet", effort="low", brief="look at a.py", mode="read",
                                                cwd=self.work, caller="user", review="off", share_context="off"), self.p)
        return rec["attempts"][0]

    def test_each_at_its_own_models_price(self):
        """As the cap counts it while it works, and `with_children` one that was cut."""
        price = lambda m, u: learn.price_usd(self.p, "claude", m, u)  # noqa: E731
        for ttl in ("5m", "1h"):
            with self.subTest(ttl):
                a = self.run_claude(self.work.parent / f"home-{ttl}", "claude-opus-5-5", ttl=ttl)
                kid = usage_dict(fresh=500, write=3000, write_1h=3000 if ttl == "1h" else 0, out=7000)
                self.assertEqual(a["usage"]["output_tokens"], 7900)
                self.assertAlmostEqual(a["ae_usd"], price("sonnet", OWN) + price("opus", kid), places=5)
                self.assertGreater(a["ae_usd"], price("sonnet", a["usage"]) * 1.2)

    def test_a_model_without_a_price_counts_at_the_attempts_own(self):
        a = self.run_claude(self.work.parent / "home", "claude-nobody-9", ttl="1h")
        self.assertAlmostEqual(a["ae_usd"], learn.price_usd(self.p, "claude", "sonnet", a["usage"]), places=5)

    def test_without_sub_agents_nothing_changes(self):
        a = self.run_claude(self.work.parent / "home")
        self.assertAlmostEqual(a["ae_usd"], learn.price_usd(self.p, "claude", "sonnet", OWN), places=6)

    def test_files_that_do_not_fit_the_total_leave_the_price_as_it_was(self):
        parts = [("claude-opus-5-5", usage_dict(out=10**9), None)]
        with mock.patch.object(livecap, "children", lambda *a, **k: parts):
            self.assertEqual(livecap.with_own_prices("claude", OWN, "s", self.work, 0, None, lambda part: 1.0, None, 0.5), 0.5)

    def test_a_one_hour_write_is_read_as_one(self):
        home = self.work.parent / "h"
        f = kid_file(home, self.work, "s")
        f.parent.mkdir(parents=True)
        f.write_text(json.dumps({"type": "assistant", "message": {"id": "k", "model": "claude-opus-5-5", "usage": {
            **KID, "cache_creation": {"ephemeral_1h_input_tokens": 3000}}}}) + "\n", encoding="utf-8")
        self.assertEqual(subagents.claude_children("s", self.work, home)[0]["usage"]["cache_write_1h_tokens"], 3000)


def test_a_price_that_is_no_number_is_no_price(monkeypatch):
    """#1777: `nan` went into the record of a run that had no cost."""
    p = paths()
    good = learn._priors(p, learn.module(p, "routing"))
    for bad in (float("nan"), float("inf")):
        table = copy.deepcopy(good)
        table["prices"]["gpt-6-luna"] = {"input": bad, "cached": 1.0, "output": 1.0}
        monkeypatch.setattr(learn, "_priors", lambda p, tr, table=table: table)
        assert learn.price_usd(p, "codex", "gpt-6-luna", {"input_tokens": 5}) is None


def test_an_off_peak_factor_that_is_no_number_is_no_price(monkeypatch):
    p = paths()
    monkeypatch.setattr(learn.module(p, "routing"), "price_mult", lambda *a: float("nan"))
    assert learn.price_usd(p, "codex", "gpt-6-luna", {"input_tokens": 5}) is None


# ---------------------------------------------------------------- #1665: one model's own limit
OPUS = {"by": "rate_limit_event", "event": {"status": "rejected", "rateLimitType": "seven_day_opus"}}
SAID = {"by": "hint", "hint": "limit", "text": "You've hit your Opus limit · resets Oct 9, 5pm"}


def stopped(evidence, model="opus", reset=3600.0, agent="claude"):
    quota.log_stop(paths(), "r", {"agent": agent, "model": model, "retry_after": reset and time.time() + reset}, evidence)
    time.sleep(0.02)      # Windows: the clock moves in steps of about 16 ms


@pytest.fixture
def claude(monkeypatch):
    installed(monkeypatch, ("claude",))
    logged_in("claude")
    claude_quota(0.3)
    cfg = load_config(paths())
    return lambda model: available.row_for(paths(), cfg, "claude", model)


@pytest.mark.parametrize("evidence", [OPUS, SAID])
def test_one_models_limit_leaves_the_others(claude, evidence):
    stopped(evidence)
    whole = row("claude")
    assert whole["usable"] == "yes" and whole["models_stopped"] == ["opus"]
    assert claude("claude-opus-5-5")["usable"] == "no" and "quota" in claude("opus")["why"]
    assert (available.left(whole), available.left(claude("opus"))) == (70, 0)
    assert claude("sonnet")["usable"] == "yes" and "models_stopped" not in claude("sonnet")
    got = {"agents": [whole], "refreshed": {}, "requests": []}
    assert "at a limit of their own: opus" in available.text(got, {"agent": None, "why": "", "usable": "no"})


def test_it_ends_with_its_reset_or_when_that_model_works_not_with_another_ones_run(claude):
    stopped(OPUS)
    ran("claude", True, age_min=0, model="sonnet")
    claude_quota(0.31, age_min=0)                          # each run brings a reading of the windows of the whole tool
    assert claude("opus")["usable"] == "no"
    ran("claude", True, age_min=0, model="opus")
    assert claude("opus")["usable"] == "yes"
    stopped(OPUS, reset=-1)
    assert claude("opus")["usable"] == "yes"


def test_a_stop_of_the_whole_tool_still_counts_for_every_model(claude):
    stopped({"by": "rate_limit_event", "event": {"rateLimitType": "five_hour"}})
    stopped(OPUS)                                          # the newer one must not hide it
    assert claude("sonnet")["usable"] == "no" and row("claude")["usable"] == "no"
    stopped({"by": "hint", "text": "You've hit your weekly limit"}, agent="codex")
    assert not available.by_model(paths(), {}, "codex")


@pytest.mark.parametrize("types", [("seven_day_opus", "five_hour"), ("five_hour", "seven_day_opus")])
def test_a_run_that_met_both_is_stopped_for_the_whole_tool(claude, types):
    at = {"seven_day_opus": int(time.time()) + 400_000, "five_hour": int(time.time()) + 3600}
    out = "\n".join(json.dumps({"type": "rate_limit_event", "rate_limit_info": {
        "status": "rejected", "rateLimitType": t, "resetsAt": at[t]}}) for t in types)
    oc = parse_claude(out, "", 1)
    got = quota.stop_evidence("claude", out, "", oc.error)
    assert (oc.retry_after, got["event"]["rateLimitType"]) == (at["five_hour"], "five_hour")
    quota.log_stop(paths(), "r", {"agent": "claude", "model": "sonnet", "retry_after": oc.retry_after}, got)
    assert claude("sonnet")["usable"] == "no"


def test_a_later_stop_without_a_time_keeps_the_one_known(claude):
    stopped(OPUS, reset=400_000)
    for beside in (None, 3600):             # known from its words, the time beside it is another window's
        stopped(SAID, reset=beside)
        assert list(available._model_stops(paths(), "claude", {}, time.time() + 7200, 3600)) == ["opus"]


def test_when_all_are_stopped_the_first_one_back_is_named(claude, monkeypatch):
    monkeypatch.setattr(available, "_clock", lambda ts: str(round((ts - time.time()) / 3600)))
    for model, hours in (("opus", 40), ("haiku", 3), ("sonnet", 90), ("fable", 80)):
        stopped({"by": "rate_limit_event", "event": {"rateLimitType": f"seven_day_{model}"}}, model, hours * 3600)
    whole = row("claude")
    assert whole["usable"] == "no" and "back 3" in whole["why"]


def test_a_lead_that_asks_over_mcp_is_told_which(claude, monkeypatch):
    stopped(OPUS)
    from ccx import mcp_jobs
    jobs, rows = mock.Mock(p=paths()), [row("claude")]
    monkeypatch.setattr(available, "rows", lambda *a, **kw: rows)
    [line] = mcp_jobs.Jobs._agents(jobs)["agents"]
    assert line.startswith("claude: yes (not now: opus).")


def test_who_goes_on_is_not_the_model_that_is_used_up(claude):
    cfg = load_config(paths())
    assert plan._own_quotas(paths(), cfg, ["claude"], None)[1] is None        # nothing is stopped: nothing is asked
    stopped(OPUS)
    can = plan._own_quotas(paths(), cfg, ["claude"], None)[1]
    assert (can("claude", "opus"), can("claude", "sonnet")) == (False, True)


# ---------------------------------------------------------------- #1635: the session belongs to the agent on the record
class TestSessionOfItsOwnAgent(Env):
    def run_codex(self, second):
        """Codex names session c1 and runs out of quota; Claude is to go on. -> the record; `second` runs in Claude's place."""
        def execute(agent, inv, timeout, env, stop_file=None, on_start=None, **_):
            if agent == "codex":
                return Outcome(ok=False, kind="quota", error="usage limit reached", session_id="c1"), "", ""
            on_start(os.getpid())
            return second()
        self.p = Paths(self.hub)
        with mock.patch.dict(os.environ, self.env), mock.patch.object(delegate, "execute", execute):
            return delegate.run(delegate.Request(to="codex", brief="look at a.py", mode="read", cwd=self.work, caller="user",
                                                 tier="T2", review="off", share_context="off"), self.p)

    def on_disk(self):
        f, = self.p.runs.glob("*/run.json")
        return json.loads(f.read_text(encoding="utf-8"))

    def test_a_new_agent_starts_without_the_session_before(self):
        seen = []

        def second():
            seen.append(self.on_disk())                    # what is left when ccx is killed here
            return Outcome(ok=True, kind="ok", result={"status": "done", "summary": "ok"}, session_id="a1"), "", ""
        rec = self.run_codex(second)
        self.assertEqual([(r["to"], r["session_id"]) for r in (*seen, rec)], [("claude", None), ("claude", "a1")])

    def test_one_that_is_not_started_leaves_the_record_with_the_agent_before(self):
        def why_not(cli, *a, **k):
            return repofiles.Stop("not started: its settings") if cli == "claude" else None
        with mock.patch.object(repofiles, "why_not", why_not):
            rec = self.run_codex(lambda: self.fail("started"))
        self.assertEqual((rec["to"], rec["session_id"], len(rec["attempts"])), ("codex", "c1", 1))
        self.assertEqual(rec["repo_settings_stop"]["agent"], "claude")
