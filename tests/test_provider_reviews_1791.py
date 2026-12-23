"""A pay-per-token provider (DeepSeek through Claude Code) as the reviewer the person wrote, its read-only start without
a shell, and routing.auto_paid. Fakes only: no real CLI, account, key or money."""
import json
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_allowlist_enforce_1059 import Base  # noqa: E402
from test_ccx import FAKES  # noqa: E402
from test_deepseek import DeepSeekEnv  # noqa: E402
from test_review_who_can import CODEX, TestTheReceipt as _Receipt  # noqa: E402
from vendor_combo import installed  # noqa: E402

from ccx import prompts, review  # noqa: E402
from ccx.agents.claude_start import no_shell  # noqa: E402
from ccx.commands.common import cash_ready  # noqa: E402
from ccx.config import load_config, paths  # noqa: E402
from ccx.request import Request  # noqa: E402

FLASH = "deepseek:deepseek-flash:high"
RUNG = ("deepseek", "deepseek-flash", "high")
KEY = {"DEEPSEEK_API_KEY": "sk-test"}


@pytest.fixture
def cfg(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
    return load_config(paths())


def spent(usd: float, hub: Path):
    led = hub / "ccx" / "ledger.jsonl"
    led.parent.mkdir(parents=True, exist_ok=True)
    led.write_text(json.dumps({"run_id": "old", "ts": time.time(), "to": "deepseek", "ae_by_agent": {"deepseek": usd}})
                   + "\n", encoding="utf-8")


def asked(cfg, writer="claude", here=("claude", "codex"), **kw):
    told: dict = {}
    return review.reviewers(cfg, writer, here.__contains__, paths(), unusable=told, **kw), told


def test_nobody_wrote_it_so_it_is_not_asked(cfg):
    for writer in ("claude", "codex", "gemini"):
        for weak in (True, False):
            assert "deepseek" not in [a for a, _, _ in asked(cfg, writer, cheapest=weak)[0]]


def test_written_in_by_it_is_first_and_in_also_last(cfg):
    cfg["review"] = {"by": {"claude": FLASH}}
    assert asked(cfg)[0][:2] == [RUNG, CODEX]
    cfg["review"] = {"also": [FLASH]}
    for weak in (True, False):                                   # the small daily review keeps it as the last one too
        got, told = asked(cfg, cheapest=weak)
        assert (got[0], got[-1], told) == (CODEX, RUNG, {})


def test_a_second_choice_moves_up_when_the_first_has_no_quota_left(cfg, monkeypatch):
    installed(monkeypatch, ["codex", "claude"])
    from test_available import codex_quota, logged_in
    logged_in("codex", "claude")
    codex_quota(100)
    assert review.with_room_first(paths(), cfg, [CODEX, RUNG])[0] == [RUNG, CODEX]


def test_it_reviews_claudes_work_as_another_company_and_not_its_own(cfg):
    cfg["review"] = {"by": {"claude": FLASH, "deepseek": FLASH}}
    assert RUNG in asked(cfg, "claude")[0]
    got, told = asked(cfg, "deepseek")
    assert RUNG not in got and "of the company that did the work" in told[FLASH]


def test_why_it_cannot_be_asked_now(cfg, monkeypatch):
    def why(**rv):
        cfg["review"] = {"by": {"claude": FLASH}, **rv}
        got, told = asked(cfg)
        assert got[0] == CODEX                                                   # the next one reviews
        return told[FLASH]
    assert '[review] mode = "tests"' in why(mode="tests")
    cfg["review"] = {"by": {"claude": FLASH}}
    assert asked(cfg, here=("codex",))[1] == {FLASH: "claude is not installed here"}      # the program it runs on
    spent(1.0, paths().hub)
    assert "today's budget is used up" in why()
    monkeypatch.delenv("DEEPSEEK_API_KEY")
    assert "DEEPSEEK_API_KEY" in why()


def test_a_model_without_a_price_is_not_asked(cfg):
    cfg["review"] = {"by": {"claude": "deepseek:deepseek-v9:high"}}
    assert "no price for model 'deepseek-v9'" in asked(cfg)[1]["deepseek:deepseek-v9:high"]


def test_named_for_one_run(cfg, monkeypatch):
    here = ("claude",).__contains__
    assert review.named_reviewer(cfg, "deepseek", here) == RUNG                      # the cheaper of its models
    assert review.named_reviewer(cfg, "deepseek:deepseek-v4-pro:max", here) == ("deepseek", "deepseek-v4-pro", "max")
    with pytest.raises(ValueError, match="write AGENT:MODEL:EFFORT"):
        review.named_reviewer(cfg, "deepseek:deepseek-flash:hihg", here)
    with pytest.raises(ValueError, match="claude is not installed here"):
        review.named_reviewer(cfg, "deepseek", lambda a: False)
    monkeypatch.delenv("DEEPSEEK_API_KEY")
    with pytest.raises(ValueError, match="DEEPSEEK_API_KEY"):
        review.named_reviewer(cfg, "deepseek", here)


def test_auto_paid_off_leaves_it_out_of_the_automatic_pick(cfg, monkeypatch):
    monkeypatch.setenv("CCX_CLAUDE_BIN", str(FAKES / "fake_claude.py"))
    assert "deepseek" in cash_ready(paths(), cfg, {})
    cfg["routing"] = {**cfg["routing"], "auto_paid": False}
    assert cash_ready(paths(), cfg, {}) == []


def test_no_shell_in_every_way_the_tools_can_be_written():
    for perm in (["--bare", "--tools", "Bash,Read,Grep"], ["--bare", "--tools=Read Bash,Grep"]):
        no_shell(perm)
        tools = perm[2] if perm[1] == "--tools" else perm[1].split("=", 1)[1]
        assert tools == "Read,Grep" and "Bash" in perm[-1].split()
    perm = ["--bare", "--disallowedTools", "Edit,Write"]
    no_shell(perm)
    assert perm == ["--bare", "--disallowedTools", "Edit,Write Bash"]


def test_the_prompt_asks_for_no_command():
    for line in (prompts.READ_PERMISSION, prompts.REVIEW_PERMISSION, prompts.REVIEW_PERMISSION_CLAUDE):
        sent = prompts.for_no_shell_read(f"Task\nPermission: {line}\n{prompts.READ_GIT_NOTE}\n")
        assert prompts.READ_NO_SHELL in sent and line not in sent and prompts.READ_GIT_NOTE not in sent


def shell_less(call) -> None:
    argv = call["argv"]
    assert "--bare" in argv and call["base_url"] == "https://api.deepseek.com/anthropic"
    assert "Bash" not in argv[argv.index("--tools") + 1].split(",")
    deny = next(argv[i + 1] for i, a in enumerate(argv) if a in ("--disallowedTools", "--disallowed-tools"))
    assert "Bash" in deny.replace(" ", ",").split(",")
    assert prompts.READ_NO_SHELL in call["prompt"]


class TestAReadRun(DeepSeekEnv):
    def test_it_has_no_shell_and_a_write_run_keeps_it(self):
        out = self.j("run", "--from", "codex", "--to", "deepseek", "--model", "deepseek-flash", "--mode", "read", "look",
                     env=KEY)
        shell_less(self.calls()[-1])
        rec = self.rec(out["run_id"])
        self.assertIn("the run has no shell", rec["read_guard"])
        self.assertNotIn("read_guard_warned", rec)
        self.j("run", "--from", "codex", "--to", "deepseek", "--model", "deepseek-flash", "write it", env=KEY)
        argv = self.calls()[-1]["argv"]
        self.assertIn("Bash", argv[argv.index("--tools") + 1])

    def test_claude_itself_keeps_its_shell_and_guard(self):
        self.j("run", "--from", "codex", "--to", "claude", "--tier", "T2", "--mode", "read", "look")
        c = self.calls()[-1]
        self.assertIn("Bash", c["argv"][c["argv"].index("--tools") + 1])
        self.assertNotIn(prompts.READ_NO_SHELL, c["prompt"])

    def test_switched_off_it_is_no_candidate_and_works_by_name(self):
        def candidates():
            return self.j("route", "--minutes", "10", "look", env=KEY)["quota_routing"]["eligible"]
        self.assertIn("deepseek", candidates())
        self.ccx("config", "set", "routing.auto_paid", "false")
        self.assertNotIn("deepseek", candidates())
        out = self.j("run", "--from", "user", "--to", "deepseek", "--model", "deepseek-flash", "look", env=KEY)
        self.assertEqual(out["agent"], "deepseek")


class TestAWholeReview(Base):
    reviewed = _Receipt.reviewed

    def of(self, text, *who, code=0, **env):
        (self.hub / "ccx").mkdir(exist_ok=True)
        with open(self.hub / "ccx" / "tiers.toml", "a", encoding="utf-8") as f:
            f.write(f"\n[review]\n{text}\n")
        return self.reviewed(40, *who, code=code, **{**KEY, **env})["review"]

    def asked(self):
        return [c for c in self.calls() if "[ccx review" in c.get("prompt", "")]

    def test_it_reviews_reading_only(self):
        rv = self.of(f'by = {{ claude = "{FLASH}" }}')
        self.assertEqual((rv["verdict"], rv["by"], rv.get("independent", True), rv.get("passed_over")),
                         ("pass", FLASH, True, None))
        [call] = self.asked()
        shell_less(call)

    def test_what_it_finds_reaches_the_receipt(self):
        rv = self.of(f'by = {{ claude = "{FLASH}" }}\nfix_rounds = 0', code=2, FAKE_REVIEW="issues")
        self.assertEqual((rv["verdict"], rv["by"]), ("issues", FLASH))
        self.assertIn("off by one", json.dumps(rv))

    def test_it_may_cost_what_is_left_of_the_day(self):
        spent(0.75, self.hub)
        self.of(f'by = {{ claude = "{FLASH}" }}')
        [rec] = [r for r in (json.loads(f.read_text(encoding="utf-8")) for f in (self.hub / "ccx" / "runs").glob("*/run.json"))
                 if r["to"] == "deepseek"]
        self.assertAlmostEqual(rec["max_usd_cap"], 0.25, places=3)

    def test_a_review_over_it_is_stopped_while_it_works_and_the_next_one_reviews(self):
        spent(0.9999, self.hub)
        rv = self.of(f'by = {{ codex = "{FLASH}" }}', "--to", "codex", "--tier", "T2", FAKE_STATUS_CLAUDE="hang",
                     FAKE_HANG_S="8", FAKE_TRANSCRIPT_OUT="900")             # left alone it would end well after that
        self.assertEqual((rv["verdict"], rv["by"].split(":")[0]), ("pass", "claude"))
        [rec] = [r for r in (json.loads(f.read_text(encoding="utf-8")) for f in (self.hub / "ccx" / "runs").glob("*/run.json"))
                 if r["to"] == "deepseek"]
        self.assertEqual((rec["kind"], len(rec["attempts"])), ("max_usd", 1))
        self.assertGreater(rec["attempts"][0]["ae_usd"], 0)

    def test_and_what_is_left_of_the_runs_own_cap(self):
        cfg = {"providers": {"deepseek": {"agent": "claude", "daily_usd": 1.0}}}
        cap = lambda agent, max_usd, usd: review._may_cost(  # noqa: E731
            paths(), cfg, agent, Request(to="claude", brief="x", max_usd=max_usd, chain_usd=0.05),
            {"attempts": [{"ae_usd": 0.1}]}, usd)
        self.assertAlmostEqual(cap("deepseek", 0.3, 0.02), 0.13)
        self.assertEqual((cap("deepseek", 0.1, 0), cap("deepseek", None, 0), cap("claude", 0.3, 0)), (0.0, 1.0, None))

    def test_without_its_key_the_next_one_reviews(self):
        rv = self.of(f'by = {{ claude = "{FLASH}" }}', DEEPSEEK_API_KEY="")
        self.assertEqual(rv["verdict"], "pass")
        self.assertNotIn("deepseek", rv["by"])
        self.assertIn("DEEPSEEK_API_KEY", rv["passed_over"][0])


del _Receipt
