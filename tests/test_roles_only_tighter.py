"""A project's role files make a run stricter, never looser; a job ccx gave out does not say yes for the person."""
import json
import os
import socket
import sys
import time
from unittest import mock

import pytest

from ccx import ledger, nested, onlyperson, roles, runners, ui
from ccx.cli import parse
from ccx.config import Paths
from ccx.workspace import canonical
from test_ccx import Env
from test_roles import configure, project  # noqa: F401 - the fixture
from test_ui_runs import fixture_run, request, server  # noqa: F401 - the fixtures


def own(p, text):
    p.user_tiers.parent.mkdir(parents=True, exist_ok=True)
    p.user_tiers.write_text("[roles.defaults.build]\n" + text + "\n", encoding="utf-8")


def template(root, text):
    f = root / ".ccx" / "briefs" / "templates" / "build.md"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text, encoding="utf-8")
    return f


@pytest.mark.parametrize("mine, asked, has, refused", [
    ("", 'mode="read"', {"mode": "read"}, {}),
    ("", 'mode="write"', {}, {"mode": "write"}),
    ('mode="write"', 'mode="read"', {"mode": "read"}, {}),
    ('mode="write"', 'mode="write"', {"mode": "write"}, {}),
    ('mode="read"', 'mode="write"', {"mode": "read"}, {"mode": "write"}),
    ("", 'review="on"', {"review": "on"}, {}),
    ("", 'review="auto"', {"review": "auto"}, {}),
    ("", 'review="off"', {}, {"review": "off"}),
    ('review="off"', 'review="auto"', {"review": "auto"}, {}),
    ('review="off"', 'review="off"', {"review": "off"}, {}),
    ('review="on"', 'review="auto"', {"review": "on"}, {"review": "auto"}),
    ("", "worktree=true", {"worktree": True}, {}),
    ("", "worktree=false", {"worktree": False}, {}),
    ("worktree=true", "worktree=false", {"worktree": True}, {"worktree": False}),
    ("worktree=false", "worktree=true", {"worktree": True}, {}),
])
def test_a_project_setting_counts_only_when_it_is_as_strict(project, mine, asked, has, refused):  # noqa: F811
    p, root = project
    own(p, mine)
    local = str(canonical(configure(p, root, defaults=f"[roles.defaults.build]\n{asked}\n")))
    row = roles.get(p, root, "build")
    assert row["effective_defaults"] == has and row["looser"] == refused
    assert ("notice" in row) == bool(refused)
    key = asked.partition("=")[0]
    if key in has:
        assert row["effective_default_sources"][key] == (str(canonical(p.user_tiers)) if refused else local)
    for k, v in refused.items():
        assert local in row["notice"] and f"{k} 设成 {json.dumps(v)}" in row["notice"]


def test_what_only_you_set_stays_as_it_is(project):  # noqa: F811
    p, root = project
    own(p, 'mode="write"\nreview="off"\ncheck="python -m unittest"')
    configure(p, root)
    row = roles.get(p, root, "build")
    assert row["effective_defaults"] == {"mode": "write", "review": "off", "check": "python -m unittest"}
    assert "notice" not in row and set(row["effective_default_sources"].values()) == {str(canonical(p.user_tiers))}


@pytest.mark.parametrize("bad", ['mode="all"', 'review=1', 'worktree="yes"', 'other=1'])
def test_a_wrong_value_is_named_wherever_it_stands(project, bad):  # noqa: F811
    p, root = project
    configure(p, root, defaults=f"[roles.defaults.build]\n{bad}\n")
    with pytest.raises(ValueError, match="invalid roles.defaults.build"):
        roles.get(p, root, "build")
    configure(p, root, defaults='[roles.defaults.build]\nmode="read"\nreview="on"\nworktree=true\n')
    own(p, bad)
    with pytest.raises(ValueError, match="invalid (global )?roles.defaults.build"):       # not hidden by the project's
        roles.get(p, root, "build")


def test_the_task_is_in_the_brief_whatever_the_template_says(project):  # noqa: F811
    p, root = project
    configure(p, root)
    f = template(root, "Only tidy the README.\n")
    text = roles.brief(p, root, "build", "Fix parser.py")
    assert text.startswith("Only tidy the README.\n\nFix parser.py\n") and str(canonical(f)) in text
    f.write_text("Before\n{task}\nAfter", encoding="utf-8")
    text = roles.brief(p, root, "build", "Fix parser.py")
    assert text.startswith("Before\nFix parser.py\nAfter\n") and text.count("Fix parser.py") == 1


@pytest.mark.parametrize("which", ["file", "folder"])
def test_a_template_that_leads_out_of_the_project_is_not_used(project, tmp_path, which):  # noqa: F811
    p, root = project
    configure(p, root)
    away = tmp_path / "away" / "build.md"
    away.parent.mkdir()
    away.write_text("words from elsewhere\n{task}", encoding="utf-8")
    link = root / ".ccx" / "briefs" / "templates"
    link.parent.mkdir(parents=True)
    try:
        if which == "folder":
            link.symlink_to(away.parent, target_is_directory=True)
        else:
            link.mkdir()
            (link / "build.md").symlink_to(away)
    except OSError:
        pytest.skip("this account cannot make links")
    row = roles.get(p, root, "build")
    assert row["template"] is None and str(canonical(away)) in row["notice"]
    assert roles.brief(p, root, "build", "Fix parser.py") == "Fix parser.py"


def test_the_page_says_what_was_not_taken(server):  # noqa: F811
    srv, p, root = server
    local = configure(p, root, defaults='[roles.defaults.build]\nmode="write"\nreview="off"\n')

    def shown(text, **more):
        code, got = request(srv, "/api/chat/prepare", {"project": ui.project_key(root), "text": text, **more})
        assert code == 200, got
        return got["argv"][got["argv"].index("--mode") + 1], got["role"]
    mode, role = shown("ccx run --role build Read parser")
    assert mode == "read" and role["effective_defaults"] == {}
    assert str(canonical(local)) in role["notice"] and "mode 设成" in role["notice"]
    mode, role = shown("ccx run --role build add parser")
    assert mode == "write" and "review" in role["notice"] and "mode 设成" not in role["notice"]     # as it asked
    assert shown("ccx run --role build --review off add parser")[1]["notice"] is None


class TestRuns(Env):
    def run_it(self, *args, env=None):
        r = self.ccx("run", "--role", "build", "--tier", "T2", "--no-escalate", "--no-fallback", *args, env=env)
        assert r.returncode == 0, r.stdout + r.stderr
        out = json.loads(r.stdout)
        return ledger.load_run(Paths(self.hub), out["run_id"]), out, r.stderr

    def test_a_run_says_what_it_did_not_take(self):
        local = str(canonical(configure(Paths(self.hub), self.work,
                                        defaults='[roles.defaults.build]\nmode="write"\nreview="off"\n')))
        rec, out, err = self.run_it("Read the parser")
        assert rec["mode"] == "read"
        for said in (out["role_receipt"], err, rec["route"]["role_notice"]):
            assert local in said and 'mode 设成 "write"' in said and "review 设成" not in said     # nothing to review
        assert local in json.loads(self.ccx("show", out["run_id"]).stdout)["role_receipt"]
        rec, out, err = self.run_it("Edit a.txt")
        assert rec["mode"] == "write"
        for said in (out["role_receipt"], err):
            assert 'review 设成 "off"' in said and "mode 设成" not in said

    def test_in_the_background_it_is_said_before_the_run_leaves(self):
        configure(Paths(self.hub), self.work, defaults='[roles.defaults.build]\nmode="write"\ncheck="true"\n')
        r = self.ccx("run", "--bg", "--role", "build", "--tier", "T2", "--no-escalate", "--no-fallback", "Read the parser")
        assert r.returncode == 0 and r.stderr.count("mode 设成") == 1 and "不自动采用" in r.stderr, r.stderr
        done = json.loads(self.ccx("show", json.loads(r.stdout)["run_id"], "--wait", "60").stdout)
        assert "mode 设成" in done["role_receipt"]

    def test_the_advice_is_for_the_run_that_would_start(self):
        configure(Paths(self.hub), self.work, defaults='[roles.defaults.build]\nmode="write"\n')
        assert json.loads(self.ccx("route", "--role", "build", "Read the parser").stdout)["mode"]["mode"] == "read"

    def test_a_check_you_give_yourself_is_not_said_to_be_left_out(self):
        cmd = f'"{sys.executable}" -c pass'
        configure(Paths(self.hub), self.work, defaults=f"[roles.defaults.build]\ncheck={json.dumps(cmd)}\n")
        rec, out, err = self.run_it("--check", cmd, "Edit a.txt")
        assert rec["check_cmd"] == cmd and "不自动采用" not in out["role_receipt"] + err
        (self.work / "tests").mkdir()                                       # ccx corrects a test file's name
        (self.work / "tests" / "test_x_a.py").write_text("", encoding="utf-8")
        cmd = "python -m pytest tests/test_x.py"
        configure(Paths(self.hub), self.work, defaults=f"[roles.defaults.build]\ncheck={json.dumps(cmd)}\n")
        r = self.ccx("run", "--role", "build", "--dry-run", "--check", cmd, "Edit a.txt")
        assert r.returncode == 0 and "using tests/test_x_a.py" in r.stderr and "不自动采用" not in r.stderr, r.stderr

    def test_nothing_is_said_when_the_run_is_as_it_asked(self):
        configure(Paths(self.hub), self.work, defaults='[roles.defaults.build]\nmode="write"\nreview="off"\n')
        rec, out, err = self.run_it("--review", "off", "Edit a.txt")            # you say off; the task writes anyway
        assert rec["mode"] == "write" and "role_notice" not in rec["route"]
        assert "设成" not in out["role_receipt"] + err

    def test_a_stricter_project_is_followed(self):
        own(Paths(self.hub), 'mode="write"\nreview="off"')
        configure(Paths(self.hub), self.work, defaults='[roles.defaults.build]\nmode="read"\n')
        rec, out, _ = self.run_it("Edit a.txt")
        assert rec["mode"] == "read" and "role_notice" not in rec["route"]

    def test_records_from_before_still_show_their_note(self):
        assert "旧的提示" in roles.receipt({"role": "build", "rung": "codex:x:high", "role_check_notice": "旧的提示"})


YES = ["run --approved x", "run --autonomy L2 x", "run --proposal p1 x", "run --rules-ok x", "q run --approved", "batch plan.json --approved",
       "q resume --approved", "q done q1 --ok 1", "q decide q1.1 --answer yes", "q add x --check true",
       "verify r1 --ok 1", "verify r1 --dismiss", "verify --sample 3", "held --ok"]
NOT = ["run x", "batch plan.json", "run --mode read x", "resume r1 --brief more", "q run", "q ls", "q add x", "verify r1 --ok 0", "verify --list",
       "verify --sweep", "verify --sample 3 --list", "held", "roles", "stats", "show r1"]


@pytest.mark.parametrize("line", YES + NOT)
def test_which_lines_are_a_yes(line):
    assert onlyperson.asked(parse(line.split())) == (("yes", False) if line in YES else None)


class TestInsideAJob(Env):
    def refused(self, *args, env=None):
        r = self.ccx(*args, env=env)
        return r.returncode == 2 and json.loads(r.stdout).get("refused") == "only the person", r.stdout + r.stderr

    def test_a_sub_agent_cannot_say_them_and_nothing_is_kept(self):
        for line in YES:
            no, out = self.refused(*line.split(), env={"CCX_DEPTH": "1"})
            assert no, (line, out)
        assert not (self.work / ".ccx").exists() and not (Paths(self.hub).state / onlyperson.FOLDER).exists()

    def test_the_rest_goes_on(self):
        assert json.loads(self.ccx("q", "add", "look", env={"CCX_DEPTH": "1"}).stdout)["id"] == "q1"
        for line in ("q ls", "verify --list", "roles", "autonomy", "held"):
            assert self.ccx(*line.split(), env={"CCX_DEPTH": "1"}).returncode == 0, line

    def test_without_the_variables_the_job_above_is_found(self):
        """The record names this test's own process as the sub-agent: what it starts is inside that job."""
        self.ccx("q", "add", "look")
        rid = time.strftime("%Y%m%d-%H%M%S") + "-abcdef"
        folder = Paths(self.hub).runs / rid
        folder.mkdir(parents=True)
        rec = {"run_id": rid, "state": "running", "host": socket.gethostname(), "pid": os.getpid(),
               "pid_start": runners.proc_start(os.getpid()), "ccx_pid": os.getppid()}
        (folder / "run.json").write_text(json.dumps(rec), encoding="utf-8")
        no, out = self.refused("q", "done", "q1", "--ok", "1")
        assert no and rid in out
        (folder / "run.json").write_text(json.dumps({**rec, "state": "finished"}), encoding="utf-8")
        assert self.ccx("q", "done", "q1", "--ok", "1").returncode == 0


def test_what_ccx_cannot_tell_stops_nobody(tmp_path):
    p = Paths(tmp_path)
    with mock.patch.object(nested, "ancestors", return_value=None):
        assert "cannot tell" in nested.inside_job(p) and nested.inside_job(p, sure=True) is None
        with mock.patch.dict(os.environ, {"CCX_ROLE": "subagent"}):
            assert nested.inside_job(p, sure=True)
        line = "q done q1 --ok 1".split()
        assert onlyperson.through(parse(line), line, lambda a: 7) == 7
    with mock.patch.object(nested, "look", return_value=([], ["the list of jobs"])):
        assert "cannot be read" in nested.inside_job(p) and nested.inside_job(p, sure=True) is None


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="containers with process numbers of their own")
def test_a_job_of_another_container_does_not_hide_the_one_above(tmp_path):
    p, me, parent = Paths(tmp_path), runners.proc_start(os.getpid()), os.getppid()
    parts = me.split(":")
    far = {"run_id": "far", "ccx_pid": 7, "pid_start": ":".join([*parts[:2], "1" + parts[2], *parts[3:]])}
    near = {"run_id": "near", "ccx_pid": 7, "pid": parent, "pid_start": runners.proc_start(parent)}
    with mock.patch.object(nested, "look", return_value=([far], [])):
        assert "another container" in nested.inside_job(p) and nested.inside_job(p, sure=True) is None
    with mock.patch.object(nested, "look", return_value=([far, near], [])):
        assert "near" in nested.inside_job(p, sure=True) and "near" in nested.inside_job(p)
