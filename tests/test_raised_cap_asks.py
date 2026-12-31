"""A higher cap for a job, above what it had or above the usual one, is asked about in the Windows Hello window where that is
switched on, whichever command names it (ccx/onlyperson.py ask_cap). The window is made up: no case shows one."""
import json
import os
import shlex
import subprocess
import sys
from types import SimpleNamespace

import pytest

from ccx import cli, jobcost, onlyperson, personcheck
from ccx.agents import all_adapters
from ccx.commands import common
from ccx.commands.delegation import caps
from ccx.config import load_config, paths
from ccx.delegate import Request
from test_ccx import FAKES


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(personcheck, "_passed", [])
    f = paths().user_tiers
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("[run]\nmax_usd = 2\n", encoding="utf-8")
    return tmp_path


@pytest.fixture
def window(monkeypatch):
    """What it answers, and what it was asked."""
    seen, says = [], ["ok"]
    monkeypatch.setattr(personcheck, "check", lambda what, argv, folder, *more: seen.append(" ".join(argv)) or (says[0], "why not"))
    return seen, says


def saved_run(rid="r1", **fields):
    rec = {"run_id": rid, "state": "finished", "agent": "codex", "to": "codex", **fields}
    folder = paths().runs / rid
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "run.json").write_text(json.dumps(rec), encoding="utf-8")
    return rec


def before():
    return saved_run(caps_given=["max_usd"], caps_named=["max_usd"], max_usd_cap=2)


def begin(prev, usd, **more):
    jobcost.take_over(paths(), Request(to="codex", brief="x", resume_run=prev and "r1", max_usd=usd, caps_given=("max_usd",),
                                       caps_named=("max_usd",), **more), prev)


@pytest.fixture
def person(monkeypatch):
    """The person types: these tests may be run by an AI."""
    for var in ["CCX_LEAD", "CCX_ASKED_BY", *(k for ad in all_adapters() for k in ad.lead_env)]:
        monkeypatch.delenv(var, raising=False)


@pytest.mark.parametrize("answer", ["ok", "no", "unavailable", "off"])
@pytest.mark.parametrize("prev, more, line", [
    (None, {}, "run --max-usd 9"), (before, {}, "resume r1 --max-usd 9"), (before, {"handover": True}, "run --after r1 --max-usd 9")])
def test_a_raise_waits_for_the_person(root, window, person, answer, prev, more, line):
    seen, says = window
    says[0] = answer
    prev = prev and prev()
    if answer in ("ok", "off"):
        begin(prev, 9, **more)
    else:
        with pytest.raises(ValueError, match="nothing was started: .*why not"):
            begin(prev, 9, **more)
    assert seen == [line]


@pytest.mark.parametrize("had, typed, line", [
    (None, "3", "resume r1 --budget 3"), (None, "1.5", None), (5, "5", None), (5, "9", "resume r1 --budget 9")])
def test_so_does_one_for_its_own_sub_agents(root, window, monkeypatch, had, typed, line):
    """Without one it is `[subagents] max_usd`, 2 here."""
    a = cli.parse(["resume", "r1", "--budget", typed, "go on"])
    req = Request(to="codex", brief="x", resume_run="r1", **caps(a, load_config(paths())))
    prev = {**before(), **({"budget_usd": had} if had else {})}
    jobcost.take_over(paths(), req, prev)
    assert window[0] == ([line] if line else []) and jobcost.fields(req)["budget_usd"] == float(typed)
    window[1][0] = "off"
    monkeypatch.setenv("CCX_ASKED_BY", "claude")
    if line:
        with pytest.raises(onlyperson.NoAnswer):
            jobcost.take_over(paths(), req, prev)
    req.caps_agreed = True                                      # a one-time yes that named it
    jobcost.take_over(paths(), req, prev)


def test_one_that_is_not_named_again_is_kept(root, window):
    req = Request(to="codex", brief="x", resume_run="r1", **caps(cli.parse(["resume", "r1", "go on"]), load_config(paths())))
    jobcost.take_over(paths(), req, {**before(), "budget_usd": 0.5})
    assert (req.budget_usd, jobcost.fields(req)["budget_usd"], window[0]) == (0.5, 0.5, [])


def test_a_resume_from_when_only_held_to_recorded_the_budget(root, window):
    prev = {**before(), "held_to": {"budget_usd": 0.5}}
    req = Request(to="codex", brief="x", resume_run="r1")
    jobcost.take_over(paths(), req, prev)
    assert (req.budget_usd, window[0]) == (0.5, [])
    jobcost.look(paths(), prev, {"budget_usd": 1, "caps_named": ("budget_usd",)}, ask=True)
    assert window[0] == ["resume r1 --budget 1"]


@pytest.mark.parametrize("amount", ["nan", "inf", "-1"])
def test_what_is_no_amount_is_refused(root, window, amount):
    with pytest.raises(ValueError, match="--budget"):
        caps(cli.parse(["resume", "r1", f"--budget={amount}", "go on"]), load_config(paths()))


def test_a_look_goes_by_the_yes_it_came_with(root, window):
    jobcost.look(paths(), before(), {"max_usd": 9, "caps_named": ("max_usd",), "caps_agreed": True}, ask=True)
    assert window[0] == []


@pytest.mark.parametrize("argv", [["resume", "r1", "--budget", "9", "go on"], ["resume", "r1", "--max-usd=9", "--brief-file", "more.md"],
                                  ["run", "--carry-on", "claude", "--max-usd", "1.5", "--brief-file=more.md"]])
def test_what_waited_is_gone_once_the_person_did_it(root, window, person, monkeypatch, argv):
    """The line can be typed as it stands, from another folder too."""
    (root / "more.md").write_text("go on", encoding="utf-8")
    window[1][0] = "off"
    monkeypatch.setenv("CCX_ASKED_BY", "claude")
    with pytest.raises(onlyperson.NoAnswer):
        onlyperson.through(cli.parse(argv), argv, lambda a: onlyperson.ask_cap("ccx resume r1 --max-usd 9", "--max-usd 9", True))
    [row], _ = onlyperson.waiting(paths())
    monkeypatch.delenv("CCX_ASKED_BY")
    monkeypatch.chdir(root.parent)
    typed = shlex.split(row["line"])[1:]
    assert onlyperson.through(cli.parse(typed), typed, lambda a: 0) == 0 and onlyperson.waiting(paths()) == ([], 0)


def test_the_line_that_waited_does_it(root, window, person, monkeypatch, capsys):
    """Typed as it stands, in another folder: for a real job, whose command fills in more than was typed."""
    monkeypatch.setenv("CCX_CODEX_BIN", str(FAKES / "fake_codex.py"))
    work = root / "my work"
    work.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=work, check=True)
    (work / "more of it.md").write_text("look at it", encoding="utf-8")
    monkeypatch.chdir(work)
    window[1][0] = "off"
    plain = ["--to", "codex", "--mode", "read", "--review", "off", "--force"]
    assert cli.main(["run", *plain, "--max-usd", "1", "look"]) == 0
    first = json.loads(capsys.readouterr().out)["run_id"]
    monkeypatch.setenv("CCX_ASKED_BY", "claude")
    assert cli.main(["run", "--after", first, *plain, "--max-usd", "2", "--brief-file=more of it.md"]) != 0
    [row], _ = onlyperson.waiting(paths())
    monkeypatch.delenv("CCX_ASKED_BY")
    monkeypatch.chdir(root)
    assert cli.main(shlex.split(row["line"])[1:]) == 0 and onlyperson.waiting(paths()) == ([], 0)


def test_the_line_for_a_job_in_a_named_project_names_no_folder_too(root):
    argv = ["run", "--project", "demo", "--carry-on", "claude", "--max-usd", "9", "--brief-file", "C:\\my notes\\more.md"]
    line = onlyperson._request(cli.parse(argv), argv, "cap")["line"]
    assert line == 'ccx run --project demo --carry-on claude --max-usd 9 --brief-file "C:\\my notes\\more.md"'
    assert onlyperson._whole(line)


@pytest.mark.parametrize("name, given", [("C:\\my notes\\more.md", True), ("C:\\my notes\\", False),
    ("\\\\pc\\my notes\\more.md", False), ("C:\\笔记 (1)\\it's.md", True), ("C:\\a%.md", False), ("C:\\a%", False), ("C:\\a;", False), ("C:\\a & b.md", False),
    ("C:\\a\u00a0b.md", False), ("C:\\a;b.md", False), ("C:\\a$b.md", False)])
def test_a_line_is_given_only_when_every_shell_reads_it_the_same(root, name, given):
    argv = ["run", "--project", "demo", "--carry-on", "claude", "--max-usd", "9", "--brief-file", name, "--user-task-file", "C:\\b c.md"]
    line = onlyperson._request(cli.parse(argv), argv, "cap")["line"]
    assert (line is not None) is given and (not given or shlex.split(line)[1:] == argv)


@pytest.mark.parametrize("name, given", [("my notes", True), ("a\u00a0b", False), pytest.param(
    "a\\\\b", False, marks=pytest.mark.skipif(os.name == "nt", reason="two folders there"))])
def test_the_folder_in_the_line_is_read_the_same_too(root, name, given):
    a = SimpleNamespace(cmd="q", cwd=str(root / name))
    assert (onlyperson._request(a, ["q", "budget", "5"], "cap")["line"] is not None) is given


@pytest.mark.parametrize("line, whole", [
    ('ccx q run --max-usd 9 --cwd "D:\\\\"', True), ('ccx q run --max-usd 9 --cwd "D:\\"', False), ('ccx q run --max-usd 9 --cwd "D:\\a%"', True),
    ('ccx run --brief-file "D:\\a%" --cwd "D:\\b%"', False), ('ccx q run --max-usd 9 --cwd "D:\\a&b"', False)])
def test_what_is_read_back_is_one_command_in_every_shell(line, whole):
    assert onlyperson._whole(line) is whole


def test_a_name_that_begins_with_a_tilde_is_a_file_in_this_folder(root):
    argv = ["run", "--carry-on", "claude", "--max-usd", "9", "--brief-file=~notes.md"]
    assert os.path.realpath("~notes.md") in shlex.split(onlyperson._request(cli.parse(argv), argv, "cap")["line"])


def test_what_is_no_raise_is_not_asked_about(root, window):
    prev = before()
    begin(prev, 1.5), begin(prev, 2), begin(None, 2), begin(None, 80, usual_cap=True)
    assert window[0] == []


@pytest.mark.parametrize("command", [["resume", "r1"], ["run", "--after", "r1"]])
@pytest.mark.parametrize("key, old, current, typed, held", [
    ("max_usd", 10, 2, 9, True), ("max_usd", 2, 10, 9, False),
    ("max_tokens", 10, 2, 9, True), ("max_tokens", 2, 10, 9, False),
    ("max_usd", 0, 2, 0, True), ("max_tokens", 2, 0, 0, False),
])
def test_a_raise_for_an_inherited_cap_is_measured_against_settings_now(root, window, monkeypatch, command, key, old, current, typed, held):
    prev = saved_run(caps_given=[], attempts=[{"ae_usd": 2.2}], **({key + "_cap": old} if old else {}))
    paths().user_tiers.write_text(f"[run]\n{key} = {current}\n", encoding="utf-8")
    window[1][0] = "off"
    monkeypatch.setenv("CCX_ASKED_BY", "claude")
    a = cli.parse([*command, "--" + key.replace("_", "-"), str(typed), "go on"])
    options = caps(a, load_config(paths()))
    req = Request(to="codex", brief="x", resume_run="r1", handover=a.cmd == "run", **options)
    if held:
        with pytest.raises(onlyperson.NoAnswer):
            jobcost.take_over(paths(), req, prev)
        with pytest.raises(onlyperson.NoAnswer):
            jobcost.look(paths(), prev, options, ask=True, after=req.handover)
    else:
        jobcost.take_over(paths(), req, prev)
        jobcost.look(paths(), prev, options, ask=True, after=req.handover)
        assert window[0] == []
    assert onlyperson.asked(a) == (("cap", False) if held else None)


def test_an_older_run_uses_the_last_named_cap_for_each_unit(root, window):
    prev = saved_run(caps_given=[], max_usd_cap=10, max_tokens_cap=2)
    saved_run("r2", resumed_from="r1", resume_chain=1, caps_named=["max_usd"], caps_given=["max_usd"], max_usd_cap=3)
    saved_run("r3", resumed_from="r2", resume_chain=2, caps_named=["max_tokens"], caps_given=["max_usd", "max_tokens"], max_usd_cap=3)
    paths().user_tiers.write_text("[run]\nmax_usd = 1\nmax_tokens = 1\n", encoding="utf-8")
    for flag, n, held in (("--max-usd", "3", False), ("--max-usd", "4", True), ("--max-tokens", "9", False)):
        a = cli.parse(["resume", "r1", flag, n, "go on"])
        assert onlyperson.asked(a) == (("cap", False) if held else None)
    req = Request(to="codex", brief="x", resume_run="r1", **caps(cli.parse(["resume", "r1", "go on"]), load_config(paths())))
    jobcost.take_over(paths(), req, prev)
    assert (req.max_usd, req.max_tokens, req.caps_given) == (3, None, ("max_usd", "max_tokens"))


def test_a_setting_tightened_after_parsing_holds_even_without_a_flag(root, window):
    prev = saved_run(caps_given=[], max_usd_cap=10, max_tokens_cap=100)
    req = Request(to="codex", brief="x", resume_run="r1", max_usd=10, max_tokens=100)
    paths().user_tiers.write_text("[run]\nmax_usd = 2\nmax_tokens = 20\n", encoding="utf-8")
    jobcost.take_over(paths(), req, prev)
    assert (req.max_usd, req.max_tokens, req.caps_given, window[0]) == (2, 20, (), [])


def test_a_connection_cannot_treat_a_jobs_inherited_limit_as_its_own(root, window, monkeypatch):
    prev = saved_run(caps_given=[], max_usd_cap=10)
    monkeypatch.setenv("CCX_ASKED_BY", "claude")
    window[1][0] = "off"
    a = cli.parse(["resume", "r1", "--max-usd", "9", "--usual-cap", "go on"])
    req = Request(to="codex", brief="x", resume_run="r1", **caps(a, load_config(paths())))
    with pytest.raises(onlyperson.NoAnswer):
        jobcost.take_over(paths(), req, prev)


@pytest.mark.parametrize("old, typed", [(10, 9), (1, 1.5)])
def test_a_cap_of_unknown_origin_keeps_the_tighter_limit(root, window, monkeypatch, old, typed):
    prev = saved_run(max_usd_cap=old)       # before records said which caps were named
    monkeypatch.setenv("CCX_ASKED_BY", "claude")
    window[1][0] = "off"
    with pytest.raises(onlyperson.NoAnswer):
        begin(prev, typed)


def test_a_yes_can_lift_an_inherited_cap_but_cannot_erase_spending(root, window, monkeypatch):
    prev = saved_run(caps_given=[], max_usd_cap=10, attempts=[{"ae_usd": 2.2}])
    monkeypatch.setenv("CCX_ASKED_BY", "claude")
    begin(prev, 9)                        # the person agrees in the window
    assert window[0] == ["resume r1 --max-usd 9"]
    window[1][0] = "off"
    begin(prev, 9, caps_agreed=True)      # an exact grant
    with pytest.raises(jobcost.JobSpent):
        begin(prev, 2.1, caps_agreed=True)
    assert len(window[0]) == 1


@pytest.mark.parametrize("answer", ["ok", "off"])
def test_a_background_carry_on_needs_a_yes_when_it_turns_out_to_continue_a_job(root, window, monkeypatch, answer):
    prev = saved_run(caps_given=[], max_usd_cap=10)
    monkeypatch.setenv("CCX_ASKED_BY", "claude")
    window[1][0] = answer
    options = {"max_usd": 9, "caps_given": ("max_usd",), "caps_named": ("max_usd",)}
    jobcost.look(paths(), None, options, ask=True, after=True)  # the conversation's run is found in the detached half
    monkeypatch.setenv(onlyperson.CAP_BG, personcheck.hand_on(paths(), [onlyperson.CAP_BG]))
    req = Request(to="codex", brief="x", **options)
    if answer == "off":
        with pytest.raises(onlyperson.NoAnswer):
            jobcost.take_over(paths(), req, prev)
    else:
        jobcost.take_over(paths(), req, prev)
        assert len(window[0]) == 1


@pytest.mark.parametrize("answer", ["no", "ok"])
def test_the_command_for_a_way_of_working_asks_too(root, window, monkeypatch, answer):
    """`ccx way --preset` counts its cap over all its stages: none of them would ask."""
    window[1][0] = answer
    for name in ("codex", "claude"):
        monkeypatch.setenv(f"CCX_{name.upper()}_BIN", str(FAKES / f"fake_{name}.py"))
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "--allow-empty", "-m", "x"], cwd=root, check=True)
    began = []

    def far_enough(*a, **k):
        began.append("after the window")
        raise ValueError("far enough")
    monkeypatch.setattr("ccx.pipeline.run", far_enough)
    code = cli.main(["way", "--preset", "code", "--yes", "--max-usd", "9", "--from", "claude", "add a line to a.py"])
    assert code != 0 and [x.split("--")[-1] for x in window[0]] == ["max-usd 9.0"]
    assert began == ([] if answer == "no" else ["after the window"])


# -- `--bg`: the half the person sees asks, and the other one goes by that

def test_a_look_asks_only_where_it_is_the_last_one(root, window):
    prev = before()
    caps = {"max_usd": 9, "caps_given": ("max_usd",), "caps_named": ("max_usd",)}
    jobcost.look(paths(), prev, caps)
    assert window[0] == []
    jobcost.look(paths(), prev, caps, ask=True)
    jobcost.look(paths(), None, caps, ask=True)
    jobcost.look(paths(), prev, caps, ask=True, after=True)
    assert window[0] == ["resume r1 --max-usd 9", "run --max-usd 9", "run --after r1 --max-usd 9"]


@pytest.mark.parametrize("argv", [("run", "--dry-run", "--max-usd", "90", "x"), ("way", "--dry-run", "--max-usd", "90", "x")])
def test_a_look_at_what_would_run_raises_nothing(root, argv):
    assert not onlyperson.asked(cli.parse(list(argv)))


@pytest.mark.parametrize("usd, asked", [(9, 0), (90, 1)])
def test_the_half_that_works_does_not_ask_again_for_the_same_amount(root, window, monkeypatch, usd, asked):
    prev = before()
    jobcost.look(paths(), prev, {"max_usd": 9, "caps_given": ("max_usd",), "caps_named": ("max_usd",)}, ask=True)
    word = personcheck.hand_on(paths(), [onlyperson.CAP_BG])
    assert len(word) == 32
    window[0].clear()
    monkeypatch.setenv(onlyperson.CAP_BG, word)
    begin(prev, usd)
    assert len(window[0]) == asked


@pytest.mark.parametrize("word", ["", "1", "0" * 32, "../x"])
def test_a_made_up_word_is_none(root, window, monkeypatch, word):
    monkeypatch.setenv(onlyperson.CAP_BG, word)
    begin(before(), 9)
    assert window[0] == ["resume r1 --max-usd 9"]


def test_the_word_goes_to_the_detached_half_alone_and_only_after_a_yes(root, window, monkeypatch):
    from ccx.commands import delegation
    given = []
    monkeypatch.setattr(common, "detach", lambda argv, log, env, **_: given.append(env) or subprocess.Popen([sys.executable, "-c", ""]))
    delegation._background(["run", "--bg", "x"], paths())
    jobcost.look(paths(), None, {"max_usd": 9, "caps_given": ("max_usd",), "caps_named": ("max_usd",)}, ask=True)
    delegation._background(["run", "--bg", "x"], paths())
    assert [onlyperson.CAP_BG in e for e in given] == [False, True]


# -- it waits for the person where they were not there

@pytest.mark.parametrize("answer, waits", [("unavailable", 1), ("no", 0), ("ok", 0), ("off", 0)])
@pytest.mark.parametrize("argv", [["run", "--max-usd", "9", "--cwd", ".", "look at it"], ["resume", "r1", "--max-usd", "9", "go on"],
                                  ["config", "set", "run.max_usd", "9"], ["run", "--carry-on", "claude", "--max-usd", "9"]])
def test_what_an_ai_asked_for_and_nobody_answered_is_listed(root, window, monkeypatch, argv, answer, waits):
    before()
    window[1][0] = answer
    monkeypatch.setenv("CCX_LEAD", "claude")
    a = cli.parse(argv)
    goes_on = argv[:2] != ["run", "--max-usd"]
    waits = waits or int(answer == "off" and goes_on)                     # no window: then it is for the person's own hand

    def run(_):
        onlyperson.raised_cap(paths(), "ccx resume r1 --max-usd 9", "--max-usd 9", goes_on)
        return 0
    try:
        onlyperson.through(a, argv, run)
    except ValueError:
        assert answer != "ok" and (answer != "off" or goes_on)
    rows = onlyperson.waiting(paths())[0]
    assert [(x["what"], x["who"], x["line"].startswith(f"ccx {argv[0]}")) for x in rows] == [("cap", "claude", True)] * waits
    monkeypatch.setenv("CCX_LEAD", "user")
    window[1][0] = "ok"
    onlyperson.through(a, argv, lambda _: 0)                              # the person does it themselves
    assert onlyperson.waiting(paths())[0] == []


@pytest.mark.parametrize("argv, over", [
    (["run", "--max-usd", "9", "x"], True), (["run", "--max-usd", "0", "x"], True), (["run", "--max-usd", "2", "x"], False), (["run", "x"], False),
    (["resume", "r1", "--max-usd", "9", "x"], True), (["resume", "r1", "--max-usd", "1", "x"], False), (["resume", "r1", "x"], False),
    (["run", "--after", "r1", "--max-usd", "9", "x"], True), (["resume", "gone", "--max-usd", "9", "x"], False),
    (["way", "--preset", "code", "--max-usd", "9", "x"], True), (["way", "--preset", "code", "x"], False)])
def test_a_sub_agent_that_asks_for_more_leaves_it_to_the_person(root, window, monkeypatch, capsys, argv, over):
    before()
    monkeypatch.setattr("ccx.nested.inside_job", lambda *a, **k: "this runs inside ccx job r1")
    ran = []
    assert onlyperson.through(cli.parse(argv), argv, lambda a: ran.append(1) or 0) == (2 if over else 0)
    assert (len(onlyperson.waiting(paths())[0]), len(ran), window[0]) == ((1, 0, []) if over else (0, 1, []))
