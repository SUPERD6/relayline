"""Who reviews when security.allowed_models leaves a vendor without its T1 model, and when a reviewer is short of quota.
Fakes only: no real CLI, account or model."""
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_allowlist_enforce_1059 import Base  # noqa: E402
from test_available import claude_quota, codex_quota, logged_in  # noqa: E402
from test_third_vendor import _path_with_only_python_and_git  # noqa: E402
from vendor_combo import installed  # noqa: E402

from ccx import review  # noqa: E402
from ccx.config import load_config, paths  # noqa: E402

ASTRA, LUNA = "gpt-6.3-astra", "gpt-6-luna"
CODEX, GEMINI, CLAUDE = ("codex", LUNA, "low"), ("gemini", "flash-lite", "default"), ("claude", "haiku", "low")


def settings(*listed, **rv):
    cfg = load_config(paths())
    cfg["security"], cfg["review"] = {"allowed_models": list(listed)}, {**cfg["review"], "also": [], **rv}
    return cfg


def test_a_vendor_whose_t1_model_is_not_listed_reviews_with_one_that_is():
    for weak in (True, False):                 # the small daily review too, which asks only for each vendor's cheapest
        left: list = []
        got = review.reviewers(settings(f"codex:{ASTRA}"), "claude", lambda a: a in ("codex", "claude"), paths(),
                               cheapest=weak, unlisted=left)
        assert got == [("codex", ASTRA, "xhigh")]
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


def test_a_reviewer_short_of_quota_goes_behind_the_others(monkeypatch):
    installed(monkeypatch, ["codex", "claude", "gemini"])
    logged_in("codex", "claude")
    p = paths()
    codex_quota(40)
    assert review.with_room_first(p, settings(), [CODEX, GEMINI]) == ([CODEX, GEMINI], [])
    codex_quota(90)                                            # over quota.avoid_above
    got, why = review.with_room_first(p, settings(), [CODEX, GEMINI])
    assert (got, why) == ([GEMINI, CODEX], ["codex: close to a quota limit (90% of seven_day used)"])
    assert review.with_room_first(p, settings(), [GEMINI, CODEX]) == ([GEMINI, CODEX], [])        # nothing moved
    pro, sol = ("gemini", "pro", "default"), ("codex", "gpt-6.1-sol", "medium")
    got, _ = review.with_room_first(p, settings(), [CODEX, GEMINI, sol, pro])
    assert got == [GEMINI, CODEX, pro, sol]                    # two are asked at most: codex stays the second
    assert review.with_room_first(p, settings(), [CODEX]) == ([CODEX], [])      # nobody else: still that one
    named = settings(by={"claude": ":".join(CODEX)})
    assert review.with_room_first(p, named, [CODEX, GEMINI]) == ([CODEX, GEMINI], [])     # the person chose it
    codex_quota(100)                                           # used up: last, named or not, behind a tight one too
    claude_quota(0.95)
    got, why = review.with_room_first(p, named, [CODEX, CLAUDE, GEMINI])
    assert got == [GEMINI, CLAUDE, CODEX] and [w.split(":")[0] for w in why] == ["codex", "claude"]


def test_the_reason_is_the_quota_also_when_the_login_is_unknown(monkeypatch):
    installed(monkeypatch, ["codex", "gemini"])
    codex_quota(90)
    assert "90% of seven_day" in review.with_room_first(paths(), settings(), [CODEX, GEMINI])[1][0]


def test_a_reading_that_fails_leaves_the_order_alone(monkeypatch):
    installed(monkeypatch, ["codex", "gemini"])
    cfg = {**settings(), "quota": {"avoid_above": "80%"}}
    codex_quota(90)
    assert review.with_room_first(paths(), cfg, [CODEX, GEMINI]) == ([CODEX, GEMINI], [])


def test_a_model_the_tiers_do_not_name_is_judged_by_its_quota_not_by_the_tiers(monkeypatch):
    installed(monkeypatch, ["codex", "gemini"])
    logged_in("codex")
    codex_quota(40)
    listed = ("codex", ASTRA, "xhigh")
    assert review.with_room_first(paths(), settings(f"codex:{ASTRA}"), [listed, GEMINI]) == ([listed, GEMINI], [])


class TestTheReceipt(Base):
    def reviewed(self, used, **env):
        """The receipt of a run by claude, reviewed, with this much of Codex's week used."""
        g = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run(["git", "init", "-q"], cwd=self.work, check=True)
        (self.work / "a.py").write_text("x = 1\n", encoding="utf-8")
        subprocess.run([*g, "add", "a.py"], cwd=self.work, check=True)
        subprocess.run([*g, "commit", "-qm", "init"], cwd=self.work, check=True)
        codex_quota(used)
        r = self.ccx("run", "--from", "user", "--to", "claude", "--tier", "T2", "--mode", "write", "--review", "on",
                     "change x in a.py", env={"FAKE_WRITE": f"{self.work / 'a.py'}=x = 2\n",
                                                 "FAKE_REVIEW_BY": "codex", **env})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return json.loads(r.stdout)

    def reviews(self):
        return [c["agent"] for c in self.calls() if "[ccx review" in c.get("prompt", "")]

    def test_codex_with_only_its_listed_model_reviews_claudes_work(self):
        self.allow(f"codex:{ASTRA}")
        rv = self.reviewed(40)["review"]
        self.assertEqual((rv["verdict"], rv["by"]), ("pass", f"codex:{ASTRA}:xhigh"))
        self.assertNotIn("passed_over", rv)
        self.assertEqual(self.reviews(), ["codex"])

    def test_another_vendor_reviews_while_codex_is_out_of_quota_and_the_receipt_says_why(self):
        rv = self.reviewed(100)["review"]
        self.assertEqual((rv["verdict"], rv["by"].split(":")[0]), ("pass", "gemini"))
        self.assertIn("codex: weekly quota used up", rv["passed_over"][0])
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
        rv = self.reviewed(40)["review"]
        self.assertEqual(rv["verdict"], "unknown")
        self.assertIn("security.allowed_models", rv["unknown_reasons"][0])

    def test_nobody_else_and_no_quota_is_not_reviewed_and_not_done(self):
        self.env.pop("CCX_GEMINI_BIN")
        out = self.reviewed(100, FAKE_STATUS_CODEX="quota", PATH=_path_with_only_python_and_git())
        self.assertEqual(out["review"]["verdict"], "not-run")
        self.assertIn("usage limit", out["review"]["error"])
        self.assertIn("review not run (", out["recap"])
