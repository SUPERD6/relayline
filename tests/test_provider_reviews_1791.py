"""A pay-per-token provider (DeepSeek through Claude Code) as the reviewer the person wrote, its read-only start without
a shell, and routing.auto_paid. Fakes only: no real CLI, account, key or money."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_allowlist_enforce_1059 import Base  # noqa: E402
from test_ccx import FAKES  # noqa: E402
from test_deepseek import DeepSeekEnv  # noqa: E402
from test_review_who_can import CODEX, TestTheReceipt as _Receipt  # noqa: E402
from test_third_vendor import _path_with_only_python_and_git  # noqa: E402
from vendor_combo import installed  # noqa: E402

from ccx import learn, paidreview, prompts, readsearch, review, writers  # noqa: E402
from ccx.agents.claude_start import no_shell  # noqa: E402
from ccx.cli import parse  # noqa: E402
from ccx.commands.common import cash_ready  # noqa: E402
from ccx.commands.delegation import _route  # noqa: E402
from ccx.config import Paths, load_config, paths  # noqa: E402
from ccx.paidreview import limits  # noqa: E402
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
    codex_quota(90)                                              # little left, but it can: no money is spent for that
    assert review.with_room_first(paths(), cfg, [CODEX, RUNG]) == ([CODEX, RUNG], [])
    got, why = review.with_room_first(paths(), cfg, [RUNG, CODEX])
    assert got == [CODEX, RUNG] and "billed per token" in why[0]
    cfg["review"] = {"by": {"claude": FLASH}}                    # there the person put it first
    assert review.with_room_first(paths(), cfg, [RUNG, CODEX])[0] == [RUNG, CODEX]


def test_a_model_that_only_the_reviewer_line_names_is_no_reason_to_put_it_last(cfg, monkeypatch):
    """[providers.openrouter] ships without models; and security.allowed_models may list just the one written."""
    installed(monkeypatch, ["codex", "claude"])
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    cfg["providers"]["openrouter"]["prices"] = {"some/model": {"input": 1, "cached": 0.1, "output": 2}}
    cfg["security"] = {"allowed_models": ["deepseek:deepseek-v4-pro"]}
    for agent, model in (("openrouter", "some/model"), ("deepseek", "deepseek-v4-pro")):
        cfg["review"] = {"by": {"claude": f"{agent}:{model}:high"}}
        assert review.with_room_first(paths(), cfg, [(agent, model, "high"), CODEX])[0][0][0] == agent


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


@pytest.mark.parametrize("total", [False, "", [], {}, True, "2"])
def test_invalid_total_is_reported_even_without_a_reviewers_own_limit(total):
    cfg = {"run": {"paid_daily_usd": total}, "providers": {"own": {"agent": "claude"}}}
    why = paidreview.not_payable(cfg, "own", "m", None)
    assert "[run] paid_daily_usd" in why and "is not a limit for a day" in why
    assert "no daily_usd is set" not in why
    assert paidreview.not_payable(cfg, "claude", "m", None) == ""


@pytest.mark.parametrize("total", [0, 0.0])
def test_zero_total_does_not_authorize_paid_reviews(total):
    cfg = {"run": {"paid_daily_usd": total}, "providers": {"own": {"agent": "claude"}}}
    assert "no daily_usd is set" in paidreview.not_payable(cfg, "own", "m", None)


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


def test_only_auto_paid_puts_it_in_the_automatic_pick(cfg, monkeypatch):
    monkeypatch.setenv("CCX_CLAUDE_BIN", str(FAKES / "fake_claude.py"))
    assert cash_ready(paths(), cfg, {}) == []
    cfg["routing"] = {**cfg["routing"], "auto_paid": True}
    assert "deepseek" in cash_ready(paths(), cfg, {})


def test_no_shell_in_every_way_the_tools_can_be_written(tmp_path):
    for perm in (["--bare", "--tools", "Bash,Read,Grep"], ["--bare", "--tools=Read Bash,Grep"]):
        no_shell(perm, tmp_path, tmp_path)
        tools = perm[2] if perm[1] == "--tools" else perm[1].split("=", 1)[1]
        assert tools == "Read,Grep" and "Bash" in perm[perm.index("--disallowed-tools") + 1].split()
        assert perm[perm.index("--allowed-tools") + 1].split() == readsearch.names()
    perm = ["--bare", "--disallowedTools", "Edit,Write", "--allowedTools=Read Bash(git log:*)"]
    no_shell(perm, tmp_path, tmp_path)
    assert perm[:3] == ["--bare", "--disallowedTools", "Edit,Write Bash"]
    assert perm[3].endswith("Bash(git log:*) " + " ".join(readsearch.names()))


def served(folder: Path, *calls, kept_out=()) -> list:
    """What the search answers when started the way Claude Code starts it."""
    server = json.loads(readsearch.write_config(folder.parent, folder, kept_out).read_text(encoding="utf-8"))["mcpServers"]["ccx_read"]
    asks = [{"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"}, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}]
    asks += [{"jsonrpc": "2.0", "id": i, "method": "tools/call", "params": {"name": n, "arguments": a}}
             for i, (n, a) in enumerate(calls, 2)]
    r = subprocess.run([server["command"], *server["args"]], input="".join(json.dumps(a) + "\n" for a in asks),
                       capture_output=True, text=True, timeout=60, encoding="utf-8")
    got = [json.loads(x)["result"] for x in r.stdout.splitlines()]
    assert [t["name"] for t in got[1]["tools"]] == ["search", "files"]
    return [(g["content"][0]["text"], g["isError"]) for g in got[2:]]


def test_the_search_finds_text_and_files_and_stays_in_the_project(tmp_path):
    root = tmp_path / "项目"
    (root / "src").mkdir(parents=True)
    (root / ".git").mkdir()
    (root / "src" / "a.py").write_text("x = 1\ndef 找(): pass\n", encoding="utf-8")
    (root / "b.txt").write_text("def nothing\n", encoding="utf-8")
    (root / "pic.bin").write_bytes(b"\0def ")
    (root / ".git" / "config").write_text("def hidden\n", encoding="utf-8")
    (tmp_path / "secret.txt").write_text("def secret\n", encoding="utf-8")
    if os.name == "nt":                        # a junction needs no rights and is no symlink to Python
        for name, to in (("out", tmp_path), ("back", root)):
            subprocess.run(["cmd", "/c", "mklink", "/J", str(root / name), str(to)], check=True, capture_output=True)
    else:
        (root / "link.txt").symlink_to(tmp_path / "secret.txt")
        (root / "out").symlink_to(tmp_path)
        (root / "back").symlink_to(root)
        (root / "loop").symlink_to("loop")
        (root / "two\nc.py:1: lines.txt").write_text("nothing", encoding="utf-8")
    before = os.listdir(tmp_path)
    seen = "b.txt\npic.bin\nsrc/a.py" if os.name == "nt" else "b.txt\npic.bin\ntwo?c.py:1: lines.txt\nsrc/a.py"
    left = "\n[1 file(s) not searched: not UTF-8 text, over 2 MB or unreadable]"
    got = served(root, ("search", {"pattern": r"^def "}), ("search", {"pattern": "DEF", "ignore_case": True, "glob": "*.py"}),
                 ("files", {}), ("files", {"glob": "**/*.py"}), ("files", {"glob": "*.rs"}), ("search", {"pattern": "secret"}),
                 ("search", {"pattern": "def", "path": ".."}), ("files", {"path": str(tmp_path)}), ("search", {"pattern": "("}),
                 ("search", {}), ("write", {"path": "x"}))
    assert got[0] == ("b.txt:1: def nothing\nsrc/a.py:2: def 找(): pass" + left, False)
    assert got[1] == ("src/a.py:2: def 找(): pass", False)
    assert got[2] == (seen, False)
    assert [g[0] for g in got[3:6]] == ["src/a.py", "no file matches", "nothing found" + left]
    assert all("outside the project" in text and bad for text, bad in got[6:8])
    assert all(bad for _, bad in got[8:])
    assert set(os.listdir(tmp_path)) - set(before) == {"ccx-search.json"}


def test_no_pattern_or_path_ends_the_search_or_leaves_the_project(tmp_path):
    root = tmp_path / "p"
    root.mkdir()
    (root / "min.js").write_text("x" * 900_000 + "\nneedle\n", encoding="utf-8")
    t0 = time.monotonic()
    got = served(root, ("search", {"pattern": "a{99999999999}"}), ("search", {"pattern": "(" * 5000 + "a" + ")" * 5000}),
                 ("search", {"pattern": ".*y.*needle"}), ("search", {"pattern": "a", "path": "\\\\server\\share"}),
                 ("search", {"pattern": "a", "path": "//server/share"}), ("search", {"pattern": "a", "path": "C:\\x"}),
                 ("search", {"pattern": "a", "path": "~"}), ("search", {"pattern": "needle", "path": str(root / "min.js")}))
    assert time.monotonic() - t0 < 30
    assert [bad for _, bad in got] == [True, True, False, True, True, True, True, False]
    assert all("outside the project" in text for text, _ in got[3:7])
    assert got[2][0].startswith("nothing found\n[1 long line(s)") and got[7][0].startswith("min.js:2: needle")


def test_a_pattern_that_never_ends_is_ended(tmp_path):
    (tmp_path / "a.txt").write_text("a" * 60 + "!", encoding="utf-8")
    call = {"id": 1, "method": "tools/call", "params": {"name": "search", "arguments": {"pattern": "(a+)+$"}}}
    code = ("import sys; sys.path.insert(0, sys.argv[1]); from ccx import readsearch as r; r.GRACE = 1 - r.SECONDS\n"
            f"r.answer(r.Project(sys.argv[2]), {call!r})")
    done = subprocess.run([sys.executable, "-c", code, str(Path(readsearch.__file__).parents[1]), str(tmp_path)],
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 1 and "Timeout" in done.stderr


def test_lines_as_windows_writes_them_and_the_project_by_its_full_path(tmp_path):
    root = tmp_path / "p[1]"
    root.mkdir()
    (root / "a.py").write_bytes(b"\xef\xbb\xbfx = 1\r\n\r\nreturn None\r\n")
    (root / "b.txt").write_text("全角\u3000空格\u202eabc", encoding="utf-8")
    (root / "key-1").write_text("x = 1", encoding="utf-8")
    got = served(root, ("search", {"pattern": "^x = 1$"}), ("search", {"pattern": "None$"}), ("search", {"pattern": "^$"}),
                 ("search", {"pattern": "全角"}), ("files", {"path": str(root)}), kept_out=[f"{root.as_posix()}/key*"])
    assert [g[0] for g in got] == ["a.py:1: x = 1", "a.py:3: return None", "a.py:2: ",
                                   "b.txt:1: 全角\u3000空格?abc", "a.py\nb.txt"]


def test_a_walk_that_takes_too_long_gives_what_it_has(tmp_path):
    (tmp_path / "a.txt").write_text("needle", encoding="utf-8")
    p = readsearch.Project(tmp_path)
    with mock.patch.object(readsearch, "SECONDS", -1):
        assert readsearch.files(p, {}) == "[stopped after -1 s; narrow it with path]"
        assert readsearch.search(p, {"pattern": "needle"}).startswith("nothing found\n[stopped after -1 s")
    assert readsearch.files(p, {}) == "a.txt"


def test_what_the_login_file_guard_names_is_not_searched(tmp_path):
    root = tmp_path / "p"
    for name in ("secrets/a.txt", ".ccx/eval-codex-home/auth.json", "ok.txt", "auth-1.json"):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text("token", encoding="utf-8")
    out = [("files", {}), ("search", {"pattern": "token", "path": "secrets"}), ("search", {"pattern": "token", "path": "secrets/a.txt"}),
           ("search", {"pattern": "token", "path": ".ccx/eval-codex-home/auth.json"})]
    got = served(root, *out, kept_out=[f"{root.as_posix()}/secrets", f"{root.as_posix()}/auth*"])
    assert got[0] == ("ok.txt", False) and all(bad for _, bad in got[1:])
    assert served(root, out[0])[0][0] == "auth-1.json\nok.txt\nsecrets/a.txt"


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
    allow = next(argv[i + 1] for i, a in enumerate(argv) if a in ("--allowedTools", "--allowed-tools"))
    assert set(readsearch.names()) <= set(allow.split())
    assert "--strict-mcp-config" in argv and [readsearch.is_own(a) for a in argv if a.startswith("--mcp-config")] == [True]
    assert prompts.READ_NO_SHELL in call["prompt"]


class TestAReadRun(DeepSeekEnv):
    def test_it_has_no_shell_and_a_write_run_keeps_it(self):
        out = self.j("run", "--from", "codex", "--to", "deepseek", "--model", "deepseek-flash", "--mode", "read", "look",
                     env=KEY)
        shell_less(self.calls()[-1])
        rec = self.rec(out["run_id"])
        self.assertIn("the run has no shell", rec["read_guard"])
        self.assertNotIn("read_guard_warned", rec)
        self.assertEqual(rec["read_mcp_tools"], "only ccx's own search, which reads")
        self.j("run", "--from", "codex", "--to", "deepseek", "--model", "deepseek-flash", "write it", env=KEY)
        argv = self.calls()[-1]["argv"]
        self.assertIn("Bash", argv[argv.index("--tools") + 1])

    def test_a_provider_without_a_daily_limit_reviews_nothing(self):
        cfg = {"providers": {"own": {"agent": "claude", "env": {"ANTHROPIC_API_KEY": "k"}}}}
        self.assertIn("no daily_usd is set", paidreview.not_payable(cfg, "own", "m", None))
        self.assertIn("no daily_usd is set", paidreview.limits(None, cfg, "own", "m", None, {}, 0)[1])
        self.assertEqual(paidreview.not_payable({**cfg, "run": {"paid_daily_usd": 2}}, "own", "m", None), "")      # the person's own total
        with mock.patch("ccx.daymoney.left", return_value=(-1, "today's budget is used up")):      # what is refused tomorrow too is not waited for
            for more, who in (({}, []), ({"run": {"paid_daily_usd": 2}}, ["own"])):
                later = paidreview.done_for_today(None, {**cfg, **more}, {"own:m": "x"}, (writers.Writer("codex", "openai"),))
                self.assertEqual([x["who"] for x in later], who)
        for odd in ("1 USD", [1]):                    # says so and the next one reviews; it does not end the review
            cfg["providers"]["own"]["daily_usd"] = odd
            self.assertIn("own: ", paidreview.limits(None, cfg, "own", "m", None, {}, 0)[1])
        self.assertEqual(paidreview.limits(None, cfg, "claude", "haiku", None, {}, 0), ({}, ""))

    def test_the_login_file_guard_holds_its_search_too(self):
        (self.hub / "ccx").mkdir(exist_ok=True)
        with open(self.hub / "ccx" / "tiers.toml", "a", encoding="utf-8") as f:
            f.write('\n[security]\ncredential_guard = true\ncredential_dirs = ["secrets"]\n')
        self.j("run", "--from", "codex", "--to", "deepseek", "--model", "deepseek-flash", "--mode", "read", "look", env=KEY)
        argv = self.calls()[-1]["argv"]
        [conf] = [a.partition("=")[2] for a in argv if a.startswith("--mcp-config")]
        args = json.loads(Path(conf).read_text(encoding="utf-8"))["mcpServers"]["ccx_read"]["args"]
        self.assertTrue([a for a in args[5:] if a.endswith("/secrets")], args)

    def test_claude_itself_keeps_its_shell_and_guard(self):
        self.j("run", "--from", "codex", "--to", "claude", "--tier", "T2", "--mode", "read", "look")
        c = self.calls()[-1]
        self.assertIn("Bash", c["argv"][c["argv"].index("--tools") + 1])
        self.assertNotIn(prompts.READ_NO_SHELL, c["prompt"])

    def test_as_shipped_it_is_no_candidate_and_works_by_name(self):
        def candidates():
            return self.j("route", "--minutes", "10", "look", env=KEY)["quota_routing"]["eligible"]
        def advised():                            # who the lead is told about before it hands work on
            args = parse(["route", "--quota", "claude=0.5", "--quota", "codex=0.5", "--lead", "claude:opus:high",
                          "--b", "5", "look"])
            with mock.patch.dict(os.environ, {**self.env, **KEY}), \
                    mock.patch.object(learn, "three_way", return_value=None) as seen:
                _route(args)
            return "deepseek" in seen.call_args.args[3]
        self.assertNotIn("deepseek", candidates())
        self.assertFalse(advised())
        self.ccx("config", "set", "routing.auto_paid", "true")
        self.assertIn("deepseek", candidates())
        self.assertTrue(advised())
        self.ccx("config", "set", "routing.auto_paid", "false")
        out = self.j("run", "--from", "user", "--to", "deepseek", "--model", "deepseek-flash", "look", env=KEY)
        self.assertEqual(out["agent"], "deepseek")


class TestAWholeReview(Base):
    reviewed = _Receipt.reviewed

    def spent_today(self, usd):
        # All three checks below assume one budget day, even if the host crosses midnight
        # while the fake is working. POSIX TZ offsets count hours west of UTC. Put the CLI
        # near local noon without changing the ledger timestamp or the test process's clock.
        self.env["TZ"] = f"UTC{time.gmtime().tm_hour - 12:+d}"
        spent(usd, self.hub)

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
        self.spent_today(0.5)                                   # of $1, a quarter of which is kept
        self.of(f'by = {{ claude = "{FLASH}" }}')
        [rec] = [r for r in (json.loads(f.read_text(encoding="utf-8")) for f in (self.hub / "ccx" / "runs").glob("*/run.json"))
                 if r["to"] == "deepseek"]
        self.assertAlmostEqual(rec["max_usd_cap"], 0.25, places=3)

    def test_a_review_over_it_is_stopped_while_it_works_and_the_next_one_reviews(self):
        self.spent_today(0.7499)
        rv = self.of(f'by = {{ codex = "{FLASH}" }}', "--to", "codex", "--tier", "T2", FAKE_STATUS_CLAUDE="hang",
                     FAKE_HANG_S="8", FAKE_TRANSCRIPT_OUT="900")             # left alone it would end well after that
        self.assertEqual((rv["verdict"], rv["by"].split(":")[0]), ("pass", "claude"))
        [rec] = [r for r in (json.loads(f.read_text(encoding="utf-8")) for f in (self.hub / "ccx" / "runs").glob("*/run.json"))
                 if r["to"] == "deepseek"]
        self.assertEqual((rec["kind"], len(rec["attempts"])), ("max_usd", 1))
        from ccx import archive, ledger
        p = Paths(self.hub)
        [row] = [r for r in ledger.rows(p) if r.get("run_id") == rec["run_id"]]
        self.assertTrue(row["session_kept"])                    # the record says its session was kept
        self.assertIn(rec["run_id"], archive.finished_runs(p))
        self.assertGreater(rec["attempts"][0]["ae_usd"], 0)

    def test_the_second_model_is_not_started_on_an_empty_budget_and_what_the_first_cost_stays(self):
        """Both of the one company: the first review uses the day up while it works (#1791 review)."""
        self.spent_today(0.7499)
        for name in ("CCX_GEMINI_BIN", "CCX_CODEX_BIN"):
            self.env.pop(name, None)
        rv = self.of(f'by = {{ claude = "{FLASH}" }}\nalso = ["deepseek:deepseek-v4-pro:high"]', code=None,
                     PATH=_path_with_only_python_and_git(), FAKE_REVIEW_HANG="1", FAKE_HANG_S="8", FAKE_TRANSCRIPT_OUT="900")
        self.assertEqual((rv["verdict"], rv["by"]), ("not-run", FLASH))
        self.assertGreater(rv["usd"], 0)
        self.assertIn("could still cost", rv["error"])
        self.assertIn("today's budget is used up", " ".join(rv["passed_over"]))
        self.assertEqual(len(self.asked()), 1)

    def test_nothing_left_of_the_runs_own_cap_starts_nobody(self):
        cfg = load_config(paths())
        rec = {"attempts": [{"ae_usd": 0.1, "agent": "claude"}, {"ae_usd": 0.02, "agent": "deepseek"}]}

        def left(agent, max_usd, usd=0.0):
            within, why = limits(paths(), cfg, agent, "deepseek-flash",
                                 Request(to="claude", brief="x", max_usd=max_usd, chain_usd=0.05), rec, usd)
            return within.get("max_usd"), why
        with mock.patch.dict(os.environ, KEY):
            self.assertAlmostEqual(left("deepseek", 0.3, 0.02)[0], 0.11)
            self.assertAlmostEqual(left("deepseek", None)[0], 0.73)              # what this run gave it is counted too
            self.assertEqual(left("deepseek", 0.1)[0], None)
            self.assertIn("nothing is left of --max-usd 0.1", left("deepseek", 0.1)[1])
            self.assertEqual(left("claude", 0.1), (None, ""))                      # a subscription: as before

    def test_without_its_key_the_next_one_reviews(self):
        rv = self.of(f'by = {{ claude = "{FLASH}" }}', DEEPSEEK_API_KEY="")
        self.assertEqual(rv["verdict"], "pass")
        self.assertNotIn("deepseek", rv["by"])
        self.assertIn("DEEPSEEK_API_KEY", rv["passed_over"][0])


del _Receipt
