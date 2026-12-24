"""[codex_subagent] write_reach: a write-mode Codex run writes in its own folder and has no network unless the person
opens it, whatever their config.toml opens for their own sessions. What each argument does was tried with codex-cli
0.180.0 and a stand-in model; here: which arguments a run gets."""
from __future__ import annotations

import json
import sys
import tomllib
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import b3_capture as B  # noqa: E402

from ccx.agents import codex  # noqa: E402
from ccx.config import codex_write_reach  # noqa: E402
from test_ccx import Env  # noqa: E402

NEVER, ROOTS = 'approval_policy="never"', "sandbox_workspace_write.writable_roots=[]"
OFF, ON = "sandbox_workspace_write.network_access=false", "sandbox_workspace_write.network_access=true"
OPEN = "[sandbox_workspace_write]\nnetwork_access = true\nwritable_roots = ['/x']\n"


def given(argv: list[str]) -> list[str]:
    """The `-c` settings, in their order."""
    return [b for a, b in zip(argv, argv[1:]) if a == "-c"]


def reach(value: str) -> str:
    return f'[codex_subagent]\nwrite_reach = "{value}"\n'


def test_a_write_run_stays_in_its_folder_without_network():
    got = B.capture("codex", "write")
    assert given(got["argv"])[-4:] == [NEVER, ROOTS, OFF, 'sandbox_mode="workspace-write"']
    assert got["record"]["codex_write_reach"] == "project"


def test_the_two_ways_to_open_it():
    got = B.capture("codex", "write", tiers_extra=reach("network"))
    assert [NEVER, ROOTS, ON] == given(got["argv"])[-4:-1] and got["record"]["codex_write_reach"] == "network"
    got = B.capture("codex", "write", tiers_extra=reach("config"))
    assert not {NEVER, ROOTS, ON, OFF} & set(got["argv"]) and got["record"]["codex_write_reach"] == "config"


@pytest.mark.parametrize("name", ["tiers.toml", "settings.toml", "config/tiers.toml", ".ccx/tiers.toml", ".ccx/settings.toml",
                                  ".ccx/config.toml", ".codex/config.toml"])
def test_no_file_of_the_project_opens_it(name):
    said = reach("network") + OPEN + "[permissions.codex]\nwrite = ['-c', 'sandbox_mode=\"danger-full-access\"']\n"
    got = B.capture("codex", "write", files={name: said})
    assert given(got["argv"])[-4:] == [NEVER, ROOTS, OFF, 'sandbox_mode="workspace-write"']
    assert got["record"]["codex_write_reach"] == "project"


@pytest.mark.parametrize("to, mode", [("codex", "read"), ("claude", "write")])
def test_other_runs_are_as_before(to, mode):
    got = B.capture(to, mode)
    assert not {ROOTS, ON, OFF} & set(got["argv"]) and "codex_write_reach" not in got["record"]


def test_what_the_person_wrote_in_permissions_comes_later_and_so_wins():
    own = "sandbox_workspace_write.network_access=true"
    got = B.capture("codex", "write", tiers_extra="[permissions.codex]\nwrite = ['-c', 'sandbox_mode=\"workspace-write\"', "
                                                  f"'-c', '{own}']\n")
    said = given(got["argv"])
    assert said.index(OFF) < said.index(own)


def test_every_attempt_of_a_run_gets_it():
    got = B.capture("codex", "write", req_kw={"escalate": True},
                    results=[{"status": "blocked", "summary": "stuck"}, {"status": "done", "summary": "ok"}])
    assert len(got["attempts_argv"]) == 2 and all({ROOTS, OFF} <= set(x) for x in got["attempts_argv"])


def test_ccx_knows_its_own_arguments():
    shipped = tomllib.loads((Path(codex.__file__).parents[2] / "config" / "tiers.toml").read_text(encoding="utf-8"))
    assert not codex.own_write_args(shipped) and not codex.own_write_args(shipped, ["-c", 'model_provider="x"'])
    assert not codex.own_write_args({"defaults": {}})
    for more in (["-c", "sandbox_workspace_write.network_access=true"], ["-s", "danger-full-access"], ["--add-dir", "/x"],
                 ["--full-auto"], ["-pwide"], ['--config=approval_policy="on-request"']):
        assert codex.own_write_args(shipped, more) == "the provider's args"


@pytest.mark.parametrize("own", ["sandbox_workspace_write.network_access=true", "x=1"])
def test_a_line_in_permissions_is_recorded_and_not_talked_over(capsys, own):
    more = {"files": {"../codex-home/config.toml": OPEN}}
    got = B.capture("codex", "write", **more, tiers_extra="[permissions.codex]\nwrite = ['-c', "
                    f"'sandbox_mode=\"workspace-write\"', '-c', '{own}']\n")
    assert got["record"]["codex_write_reach"] == "project, then [permissions.codex] write"
    assert "does not get that" not in capsys.readouterr().err
    B.capture("codex", "write", **more)
    assert "does not get that" in capsys.readouterr().err


@pytest.mark.parametrize("to", ["codex", "claude"])                 # a run on Claude can go on with Codex
def test_a_wrong_value_stops_the_run_before_anything_is_made(monkeypatch, to):
    made, clean = [], B.shutil.rmtree

    def rmtree(d, *a, **kw):                                        # what capture leaves behind, before it goes
        made.extend(x for x in Path(d).rglob("*") if x.name == "run.json" or x.parent.name == "worktrees")
        clean(d, *a, **kw)
    monkeypatch.setattr(B.shutil, "rmtree", rmtree)
    kw = {"git_init": True, "req_kw": {"worktree": True}}
    with pytest.raises(ValueError, match="write_reach must be one of"):
        B.capture(to, "write", tiers_extra=reach("projects"), **kw)
    assert made == []
    B.capture(to, "write", **kw)
    assert len({x.name for x in made}) == 2
    B.capture(to, "read", tiers_extra=reach("projects"))            # nothing to do with it


def test_a_value_that_is_none_of_them_is_refused():
    for bad in ("all", "", True, ["network"]):
        with pytest.raises(ValueError, match="write_reach must be one of"):
            codex_write_reach({"codex_subagent": {"write_reach": bad}})
    assert codex_write_reach({}) == "project"


@pytest.mark.parametrize("config, value, words", [
    (OPEN, "project", "opens the network and other folders;"), (OPEN, "network", "opens other folders;"),
    (OPEN, "config", None),
    ("[sandbox_workspace_write]\nnetwork_access = true\n", "project", "opens the network;"),
    ("[sandbox_workspace_write]\nnetwork_access = true\n", "network", None),
    ("sandbox_workspace_write = 3\n", "project", None), ("model = 'x'\n", "project", None), ("a = = 1", "project", None),
    (None, "project", None)])
def test_somebody_whose_config_opens_more_is_told(tmp_path, monkeypatch, config, value, words):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    monkeypatch.setenv("CODEX_SQLITE_HOME", str(tmp_path))
    if config is not None:
        (tmp_path / "config.toml").write_text(config, encoding="utf-8")
    note = codex.reach_note(value)
    assert (words in note and "write_reach" in note) if words else note == ""


class TestThroughTheCommandLine(Env):
    def tiers(self, text):
        (self.hub / "ccx").mkdir(parents=True, exist_ok=True)
        (self.hub / "ccx" / "tiers.toml").write_text(text, encoding="utf-8")

    def test_a_reading_run_goes_on_whatever_the_setting_says(self):
        go = ["run", "--from", "claude", "--to", "codex", "--review", "off", "--new", "--force", "--mode"]
        read, write = (json.loads(self.ccx(*go, mode, "look at a.py").stdout)["run_id"] for mode in ("read", "write"))
        self.tiers(reach("projects"))
        self.assertTrue(json.loads(self.ccx("resume", read, "and that one").stdout)["ok"])
        r = self.ccx("resume", write, "and that one")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("write_reach must be one of", r.stdout + r.stderr)

    def test_doctor_names_what_outranks_the_setting(self):
        self.tiers("[permissions.codex]\nwrite = ['-c', 'sandbox_mode=\"danger-full-access\"']\n")
        (self.home_codex / "config.toml").write_text(OPEN, encoding="utf-8")
        said = self.ccx("doctor", "-v").stdout
        self.assertIn("your own [permissions.codex] write", said)
        self.assertNotIn("does not get that", said)
        self.tiers("")
        self.assertIn("does not get that", self.ccx("doctor", "-v").stdout)
