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


@pytest.mark.parametrize("who,hears", [("antigravity", False), ("claude", True), ("user", True)])
def test_a_list_in_the_background_promises_a_line_only_where_one_arrives(tmp_path, monkeypatch, who, hears):
    from types import SimpleNamespace
    from ccx.commands import common, workqueue
    said = []
    monkeypatch.setattr(common, "detach", lambda *a, **k: None)
    monkeypatch.setattr(workqueue, "_out", said.append)
    (tmp_path / ".ccx" / "queue").mkdir(parents=True)
    assert workqueue._background(SimpleNamespace(caller=who, _queue_line=["q", "run"]), tmp_path) == 0
    assert ("sends you one line" in said[0]["next"]) is hears and "ccx q ls: an item" in said[0]["next"]


def test_a_look_ccx_takes_by_itself_and_a_conversation_it_opens_are_not_of_it(typed, tmp_path):
    import subprocess
    from types import SimpleNamespace
    from ccx import latereview, owed
    from ccx.commands import memory
    for k, v in {**AGENT, **WAY_IN}.items():
        typed.setenv(k, v)
    typed.delenv("CCX_NO_LATE_REVIEW", raising=False)
    got = []

    def start(argv, *a, env=None, **k):
        got.append(set(env))
        return SimpleNamespace(returncode=0)
    p = paths()
    (p.state / owed.FOLDER).mkdir(parents=True)
    typed.setattr(latereview, "agent_around", lambda p: False)
    typed.setattr(owed, "on", lambda cfg: True)
    typed.setattr("ccx.config.no_hub", lambda p: False)
    typed.setattr(owed, "ids", lambda p: ["r"])
    typed.setattr(owed, "file_of", lambda p, rid: p.state)
    run = subprocess.run
    typed.setattr(subprocess, "run", start)
    assert latereview.kick(p) is True
    typed.setattr(subprocess, "run", run)
    (tmp_path / "w").mkdir()
    typed.chdir(tmp_path / "w")
    typed.setenv("CCX_CLAUDE_BIN", str(Path(__file__).resolve().parent / "fakes" / "fake_claude.py"))
    typed.setattr(memory, "transcript_handoff", lambda *a, **k: (tmp_path / "s.jsonl", "what it was about"))
    typed.setattr(memory, "_suggest_quietly", lambda *a: [])
    typed.setattr(memory, "_out", lambda out: None)
    typed.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: True))
    typed.setattr(subprocess, "call", lambda argv, cwd=None, env=None: got.append(set(env)) or 0)
    assert memory.cmd_fresh(SimpleNamespace(launch=True, as_="claude", session=None, max_chars=None, no_model=True, note=None,
                                            minutes=None, b=None, risk=None)) == 0
    assert len(got) == 2 and not {*AGENT, *WAY_IN} & (got[0] | got[1]) and "PATH" in got[1]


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
    """A command of Antigravity's agent is known as one in a real terminal too."""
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
