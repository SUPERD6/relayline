"""A command that Antigravity's agent runs is known to come from there (ccx/lead.py), and what ccx starts from it is not
taken for Antigravity nor given the way into its conversation. What it sets was read off agy 1.6.7. Fake CLIs only."""
import json
import os
import sys
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_ccx import Env  # noqa: E402

from ccx import agents, childenv, delegate, lead, onlyperson, relay, wake  # noqa: E402
from ccx.config import load_config, paths  # noqa: E402

AGENT = {"ANTIGRAVITY_AGENT": "1", "ANTIGRAVITY_CONVERSATION_ID": "c-1"}
WAY_IN = {"ANTIGRAVITY_LS_ADDRESS": "https://127.0.0.1:1", "ANTIGRAVITY_CSRF_TOKEN": "t"}
AROUND = {k for ad in agents.all_adapters() for k in (*ad.lead_env, *ad.session_env)}        # also of whoever runs the tests
CHILDREN = ("claude", "codex", "dsh", "gemini", "antigravity")


@pytest.fixture
def typed(monkeypatch):
    """Somebody types at a terminal: what is around them is all that says who."""
    for k in AROUND:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(lead, "_terminal", lambda stream: True)
    return monkeypatch


def test_a_terminal_with_nothing_around_it_is_the_person_s(typed):
    assert lead.lead_identity() == "user" and lead.a_person() and lead.caused_by() == "line"


@pytest.mark.parametrize("more", [{}, {"CLAUDECODE": "1"}, {"CODEX_THREAD_ID": "t"}, {"CCX_LEAD": "user"}])
@pytest.mark.parametrize("left", [*AGENT, None])
def test_either_word_of_it_is_enough(typed, left, more):
    for k, v in {**AGENT, **more}.items():
        if left in (k, None) or k in more:
            typed.setenv(k, v)
    assert not lead.a_person() and lead.caused_by() != "line" and onlyperson.who_types() == "antigravity"


def test_its_conversation_is_known_and_it_does_not_lead(typed):
    for k, v in {**AGENT, "CLAUDE_CODE_SESSION_ID": "an-outer-one"}.items():
        typed.setenv(k, v)
    assert lead.lead_session_id(lead.lead_identity()) == "c-1" and "antigravity" not in agents.leads()
    ad = agents.get("antigravity")
    assert (ad.lead_env, ad.session_env) == (childenv.FROM_AGY, childenv.FROM_AGY[1:])


@pytest.mark.parametrize("scrub", [True, False])
@pytest.mark.parametrize("to", CHILDREN)
def test_what_ccx_starts_is_somebody_else(typed, to, scrub):
    for k, v in {**AGENT, **WAY_IN, "ANTIGRAVITY_DISABLE_EMBEDDED_RIPGREP": "true"}.items():
        typed.setenv(k, v)
    cfg = load_config()
    cfg["security"] = {**cfg.get("security", {}), "env_scrub": scrub, "env_pass": list(WAY_IN)}
    envs = [delegate._child_env(to, "r-1", cfg=cfg)]
    if to in ("claude", "codex"):
        envs.append(relay._child_env(to, [], cfg)[0])
    for env in envs:
        assert not {*AGENT, *WAY_IN} & set(env) and env["ANTIGRAVITY_DISABLE_EMBEDDED_RIPGREP"] == "true"
        assert lead.lead_identity({**env, "CLAUDECODE": "1"}, cfg) == "claude"


def test_what_it_waits_for_is_not_shown_in_a_claude_code_conversation(tmp_path):
    with mock.patch.object(wake, "trial_hub", return_value=False):
        p = paths()
        (p.runs / "r-1").mkdir(parents=True)
        wake.notify(p, {}, "r-1", "done", "antigravity", None, str(tmp_path), env={})
    assert wake.take(p, "claude", "s", tmp_path) == []
    assert [wake._vendor(x) for x in ("claude", "deepseek", "kimi", "codex", "deepseek-codex", "dsh", "user", None)] == \
        ["claude", "claude", "claude", "codex", "codex", "deepseek", "user", ""]


class TestFromThere(Env):
    def test_the_record_says_who_gave_the_job_out_and_the_child_knows_nothing_of_it(self):
        r = self.ccx("run", "say hi", "--to", "claude", "--mode", "read", "--force",
                     env={k: f"fake-{k}" for k in (*AGENT, *WAY_IN, "GH_TOKEN")})
        out = json.loads(r.stdout)
        self.assertTrue(out["ok"], r.stdout + r.stderr)
        rec = json.loads((self.hub / "ccx" / "runs" / out["run_id"] / "run.json").read_text(encoding="utf-8"))
        self.assertEqual((rec["caller"], rec["lead_session"]), ("antigravity", "fake-ANTIGRAVITY_CONVERSATION_ID"))
        for call in map(json.loads, self.log.read_text(encoding="utf-8").splitlines()):
            if call["argv"] != ["--version"]:
                self.assertEqual(call["fake_vars"], ["GH_TOKEN"])

    def test_the_person_is_told_of_a_cap_it_changed(self):
        r = self.ccx("config", "set", "run.max_usd", "5", env=AGENT)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        done = (self.hub / "ccx" / onlyperson.FOLDER / "done.jsonl").read_text(encoding="utf-8")
        self.assertIn('"antigravity"', done)

    def test_it_writes_on_the_board_as_nobody_else(self):
        for who in ("user", "claude"):
            r = self.ccx("say", "--to", "all", "--from", who, "hello", env=AGENT)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("antigravity", r.stdout + r.stderr)


@pytest.mark.skipif(os.name == "nt", reason="a pseudo-terminal of the system's: not on Windows")
def test_a_real_terminal_of_its_is_not_the_person_s(tmp_path):
    """Antigravity gives each command a terminal. Without its words the same line is asked, so the refusal is theirs."""
    import pty
    import subprocess
    (tmp_path / "w").mkdir()
    for around, asked in (({}, True), (AGENT, False)):
        master, slave = pty.openpty()
        try:
            env = {k: v for k, v in os.environ.items() if k not in AROUND}
            env["PYTHONPATH"] = ""                                   # not the tests' standing yes (tests/agreed/)
            p = subprocess.Popen([sys.executable, str(Path(__file__).resolve().parents[1] / "ccx.py"), "held", str(tmp_path / "w"),
                                  "--kind", "first", "--ok"], stdin=slave, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                 env={**env, **around})
            os.write(master, b"y\n")
            said = p.communicate(timeout=60)[0].decode("utf-8", "replace")
        finally:
            os.close(master)
            os.close(slave)
        assert (p.returncode == 0) is asked and ("only the person can say yes" in said) is not asked, said
