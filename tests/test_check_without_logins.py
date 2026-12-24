"""An acceptance command runs what a sub-agent wrote, so ccx takes the AI logins out of its environment."""
import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ccx import childenv  # noqa: E402
from ccx.config import Paths  # noqa: E402
from ccx.workspace import run_check  # noqa: E402
from test_credential_isolation import (CALLER, CLAUDE_ROUTE, INBOX, LISTED, UNLISTED, add_user_config,  # noqa: E402
                                       box, native_run, record)  # noqa: F401

KEPT = {*CLAUDE_ROUTE, "OPENAI_BASE_URL", *UNLISTED}          # addresses and switches, and what is not on the list
SHOW = "import os, json; json.dump(sorted(k for k, v in os.environ.items() if v.startswith('fake-')), open('seen.json', 'w'))"


@pytest.fixture
def place(tmp_path, monkeypatch):
    monkeypatch.setenv("CCX_HUB", str(tmp_path / "hub"))
    for name, value in CALLER.items():
        monkeypatch.setenv(name, value)
    work = tmp_path / "work"
    work.mkdir()

    def go(code: str, settings: str = "", **kw) -> dict:
        user = Paths(tmp_path / "hub").user_tiers
        user.parent.mkdir(parents=True, exist_ok=True)
        user.write_text(settings, encoding="utf-8")
        (work / "check.py").write_text(code, encoding="utf-8")
        return run_check(f'"{sys.executable}" check.py', work, **kw)
    go.seen = lambda: set(json.loads((work / "seen.json").read_text(encoding="utf-8")))
    return go


def test_a_check_gets_no_login(place):
    out = place(SHOW)
    assert out["passed"] and place.seen() == KEPT
    assert "env_withheld" not in out                              # nothing to explain about a check that passed


def test_nor_when_it_is_given_an_environment(place):
    assert place(SHOW, env={**os.environ, "CCX_CHECK_BASE": "x"})["passed"] and place.seen() == KEPT


def test_env_pass_gives_one_back_but_never_the_inbox(place):
    place(SHOW, '[security]\nenv_pass = ["deepseek_api_key", "OPENAI_API_KEY", "CLAUDE_CODE_MESSAGING_TOKEN"]\n')
    assert place.seen() == KEPT | {"DEEPSEEK_API_KEY", "OPENAI_API_KEY"}


def test_the_switch_restores_the_old_way(place):
    place(SHOW, "[security]\nenv_scrub = false\n")
    assert place.seen() == set(CALLER)


@pytest.mark.skipif(os.name == "nt", reason="on Windows run_check already refused settings it cannot read")
def test_settings_that_cannot_be_read_let_no_login_through(place):
    place(SHOW, "[security\n")
    assert place.seen() == KEPT


def test_a_check_that_misses_its_key_says_so_and_how_to_pass_it(place):
    out = place("import os\nos.environ['DEEPSEEK_API_KEY']\n", '[security]\nenv_pass = ["GEMINI_API_KEY"]\n')
    assert out["passed"] is False
    assert "failed without DEEPSEEK_API_KEY:" in out["tail"] and "the code need not be at fault" in out["tail"]
    # how to pass it is for the person: the tail may go to the next sub-agent
    assert 'ccx config set security.env_pass "GEMINI_API_KEY;DEEPSEEK_API_KEY"' in out["login_hint"]
    assert "ccx config set" not in out["tail"]
    assert "DEEPSEEK_API_KEY" in out["env_withheld"] and not set(INBOX) & set(out["env_withheld"])
    assert "fake-" not in json.dumps(out)


def test_no_ready_command_that_hands_a_claude_or_openai_login_round(place):
    out = place("import os\nos.environ['OPENAI_API_KEY']\n")
    assert "failed without OPENAI_API_KEY:" in out["tail"] and "security.env_pass" in out["login_hint"]
    assert 'env_pass "' not in out["login_hint"]


def test_an_answer_about_a_login_without_its_name_is_only_a_maybe(place):
    tail = place("raise SystemExit('Error 401: Unauthorized')", tail_chars=4000)["tail"]
    assert "may have failed for want of" in tail and "DEEPSEEK_API_KEY" in tail


def test_an_ordinary_failure_says_nothing_about_logins(place):
    out = place("assert 1 == 2")
    assert out["passed"] is False and "logins" not in out["tail"] and "login_hint" not in out


def test_a_variable_that_was_not_set_is_not_blamed_on_ccx(place, monkeypatch):
    for name in LISTED + INBOX:
        monkeypatch.delenv(name)
    out = place("import os\nos.environ['DEEPSEEK_API_KEY']\n")
    assert out["passed"] is False and "env_withheld" not in out and "login_hint" not in out


def test_a_run_says_it_in_its_receipt(box):  # noqa: F811
    (box.work / "needs.py").write_text("import os\nos.environ['DEEPSEEK_API_KEY']\n", encoding="utf-8")
    r, out = native_run(box, "claude", "--mode", "write", "--check", f'"{sys.executable}" needs.py', "--no-escalate")
    assert "failed without DEEPSEEK_API_KEY" in out["check"]["login_hint"], r.stdout + r.stderr
    assert record(box, out["run_id"])["check"]["env_withheld"]


def test_the_hint_names_only_what_was_taken_out():
    assert childenv.check_hint([], "KeyError: 'OPENAI_API_KEY'", {}) == ("", "")
    assert childenv.check_hint(["ZAI_API_KEY"], "MY_ZAI_API_KEY_2 is odd", {})[0].startswith("ccx: this check may have")


def test_a_check_that_ran_out_of_time_names_what_it_did_not_get(place):
    out = place("import time\ntime.sleep(30)\n", timeout=1)
    assert out["passed"] is False and out["env_withheld"] and "login_hint" not in out
