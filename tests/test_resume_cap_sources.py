"""Cap provenance survives a command, its run.json, and a different way of continuing. No agent is run."""
import pytest

from ccx import apiread, apistart, cli, delegate, handoff_store, jobcost, lead, ledger, mcp_jobs, onlyperson, personcheck
from ccx.commands.delegation import caps
from ccx.config import load_config, paths
from ccx.request import Request


@pytest.fixture
def hub(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(personcheck, "check", lambda *args: ("off", ""))
    monkeypatch.setattr(onlyperson, "an_ai", lambda: "claude")
    p = paths()
    p.user_tiers.parent.mkdir(parents=True, exist_ok=True)
    return p


def setting(p, amount):
    p.user_tiers.write_text(f"[run]\nmax_usd = {amount}\n", encoding="utf-8")


def save(p, rid, *, agent="codex", **fields):
    folder = p.runs / rid
    folder.mkdir(parents=True, exist_ok=True)  # MCP reserves an empty folder before calling ccx.
    assert not any(folder.iterdir())
    ledger.write_record(folder, dict(run_id=rid, state="finished", mode="read", agent=agent, to=agent, **fields))
    return ledger.load_run(p, rid)


def start(p, rid, argv, *, agreed=False):
    a = cli.parse(argv)
    on = a.run_id if a.cmd == "resume" else a.after
    prev = ledger.load_run(p, on) if on else None
    req = Request(to=a.to if a.cmd == "run" else prev["agent"], brief="look", resume_run=on, handover=bool(on and a.cmd == "run"),
                  caps_agreed=agreed, **caps(a, load_config(p)))
    jobcost.take_over(p, req, prev)
    chain = prev.get("resume_chain", 0) + 1 if prev else 0
    by = {"asked_by": delegate._asked_by()} if delegate._asked_by() else {}
    return save(p, rid, agent=req.to, resumed_from=on, resume_chain=chain, **by, **jobcost.fields(req))


@pytest.mark.parametrize("first, second, want", [(2, 10, [2, 5]), (10, 2, [5, 2]), (2, 0, [2, 5])])
def test_an_unknown_limit_is_neither_lost_nor_made_explicit(hub, first, second, want):
    save(hub, "r1", max_usd_cap=5)
    setting(hub, first)
    a = start(hub, "r2", ["resume", "r1", "look"])
    setting(hub, second)
    b = start(hub, "r3", ["run", "--after", "r2", "--to", "codex", "look"])
    assert [a["max_usd_cap"], b["max_usd_cap"]] == want
    assert a["caps_given"] == b["caps_given"] == []
    with pytest.raises(onlyperson.NoAnswer):
        start(hub, "blocked", ["resume", "r3", "--max-usd", "9", "look"])
    start(hub, "r4", ["resume", "r3", "--max-usd", "0", "look"], agreed=True)
    setting(hub, 1)
    free = start(hub, "r5", ["resume", "r4", "look"])
    assert free["caps_given"] == ["max_usd"] and "max_usd_cap" not in free


def test_a_tighter_default_does_not_overwrite_the_old_limit_when_the_original_is_gone(hub):
    save(hub, "r1", max_usd_cap=5)
    setting(hub, 2)
    start(hub, "r2", ["resume", "r1", "look"])
    (hub.runs / "r1" / "run.json").unlink()
    setting(hub, 10)
    assert start(hub, "r3", ["resume", "r2", "look"])["max_usd_cap"] == 5


def test_a_fix_round_carries_the_original_ceiling_independently_of_the_default(hub):
    setting(hub, 2)
    req = Request(to="codex", brief="look", resume_run="r1")
    jobcost.take_over(hub, req, save(hub, "r1", max_usd_cap=5))
    fix = delegate.fix_request(req, {"run_id": "r2", "review": {"issues": ["check the sum"]}})
    save(hub, "r3", resumed_from="r2", resume_chain=2, **jobcost.fields(fix))
    setting(hub, 10)
    assert start(hub, "r4", ["resume", "r3", "look"])["max_usd_cap"] == 5


def connection(p, root, channel, entry=None, *, level="look"):
    project = root / "project"
    project.mkdir(parents=True)
    if channel != "mcp":
        return apistart.Plans(apiread.Reads(p)).jobs(project, apiread.Caller(channel))
    state = root / "state"
    handoff_store.init(state, "test", project, ["claude", "codex"])
    return mcp_jobs.Jobs(state, "test", "claude", level, max_usd=entry)


def connected_start(jobs, monkeypatch, rid, last=None):
    argv = jobs._argv({"to": "codex", "task": "look"}, "read", last)
    with monkeypatch.context() as m:
        m.setattr(lead, "_handed_on", jobs._behind())
        if jobs.program:
            m.setenv("CCX_ASKED_BY", jobs.actor)
        return start(jobs.p, rid, argv)


@pytest.mark.parametrize("spent", [1, 5])
def test_two_mcp_resumes_keep_the_old_ceiling_until_the_person_replaces_it(hub, tmp_path, monkeypatch, spent):
    """Both calls use the same MCP room and its own job records. Simulate the child process and its cost."""
    monkeypatch.setattr(mcp_jobs.nested, "inside_job", lambda *args, **kw: None)
    setting(hub, 2)
    jobs = connection(hub, tmp_path, "mcp", level="read")
    old = save(hub, "20260101-120000-aaaa", cwd=str(jobs.project), max_usd_cap=5)

    def child(*argv, rid):
        with monkeypatch.context() as m:
            m.setattr(lead, "_handed_on", jobs._behind())
            rec = start(hub, rid, argv)
        folder = hub.runs / rid
        ledger.write_record(folder, {**rec, "cwd": str(jobs.project), "attempts": [{"ae_usd": spent}]})
        (folder / "bg.log").touch()
        return {"run_id": rid}

    monkeypatch.setattr(jobs, "_ccx", child)

    def resume(previous):
        out = jobs.call("ccx_run", {"after": previous["run_id"], "task": "look", "mode": "read"})
        return ledger.load_run(hub, out["id"])

    first = resume(old)
    setting(hub, 10)
    if spent == 5:
        monkeypatch.setattr(jobs, "_ccx", lambda *args, **kw: pytest.fail("MCP started a child after the job spent $5"))
        with pytest.raises(handoff_store.Rejected, match=r"its cap is \$5\b"):
            resume(first)
        return
    second = resume(first)
    third = start(hub, "r4", ["resume", second["run_id"], "look"])
    assert [r["max_usd_cap"] for r in (first, second, third)] == [2, 5, 5]
    for rec in (first, second, third):
        assert rec["legacy_max_usd"] == 5 and rec["caps_given"] == [] and not rec.get("caps_named")
    unlimited = ["resume", "r4", "--max-usd", "0", "look"]
    with pytest.raises(onlyperson.NoAnswer):
        start(hub, "blocked", unlimited)
    start(hub, "r5", unlimited, agreed=True)
    free = start(hub, "r6", ["resume", "r5", "look"])
    assert free["caps_given"] == ["max_usd"] and "max_usd_cap" not in free and "legacy_max_usd" not in free


@pytest.mark.parametrize("channel", ["person", "line", "mcp"])
@pytest.mark.parametrize("old, current, expected", [(10, 2, 2), (2, 10, 10), (0, 1, 1), (0, 0, 2)])
def test_default_from_page_api_and_mcp_follows_settings_across_commands(hub, tmp_path, monkeypatch, channel, old, current, expected):
    setting(hub, old)
    jobs = connection(hub, tmp_path, channel)
    first = connected_start(jobs, monkeypatch, "r1")
    assert first["max_usd_cap"] == (old or 2)
    setting(hub, current)
    second = start(hub, "r2", ["resume", "r1", "look"])
    third = start(hub, "r3", ["run", "--after", "r2", "--to", "claude", "look"])
    assert second["max_usd_cap"] == third["max_usd_cap"] == expected
    for rec in (first, second, third):
        assert rec["caps_given"] == [] and not rec.get("caps_named")
    higher = ["run", "--after", "r1", "--to", "claude", "--max-usd", "9", "look"]
    assert onlyperson._over(cli.parse(higher)) == (expected < 9)
    if expected < 9:
        with pytest.raises(onlyperson.NoAnswer):
            start(hub, "blocked", higher)
    else:
        start(hub, "r4", higher)


def test_a_default_is_read_when_the_command_runs(hub, tmp_path, monkeypatch):
    setting(hub, 10)
    jobs = connection(hub, tmp_path, "mcp")
    argv = jobs._argv({"to": "codex", "task": "look"}, "read", None)
    setting(hub, 2)
    monkeypatch.setattr(lead, "_handed_on", jobs._behind())
    first = start(hub, "r1", argv)
    assert first["max_usd_cap"] == 2 and first["caps_given"] == []


@pytest.mark.parametrize("before", [None, 2])
def test_a_higher_cap_in_the_entry_counts_for_the_jobs_of_connections(hub, tmp_path, monkeypatch, before):
    """What ccx says when such a job has used up its cap: raise --max-usd of the connection. The person has, and it goes on."""
    setting(hub, 0)
    jobs = connection(hub, tmp_path, "mcp", entry=before)
    first = connected_start(jobs, monkeypatch, "r1")
    ledger.write_record(hub.runs / "r1", {**first, "attempts": [{"ae_usd": 2.0}]})
    first = ledger.load_run(hub, "r1")
    jobs._max_usd = 10
    monkeypatch.setattr(jobs, "_started_here", lambda rid: True)
    argv = jobs._argv({"to": "codex", "task": "look"}, "read", first)
    monkeypatch.setattr(lead, "_handed_on", jobs._behind())
    assert onlyperson.through(cli.parse(argv), argv, lambda a: 0) == 0
    assert start(hub, "r2", argv)["max_usd_cap"] == 10


@pytest.mark.parametrize("then", [["resume", "r1", "--usual-cap", "look"], ["resume", "r1", "look"]])
def test_it_counts_too_when_the_job_had_more_than_one_run(hub, tmp_path, monkeypatch, then):
    """The connection went on with it, or the person did in a terminal and named no cap."""
    setting(hub, 2)
    jobs = connection(hub, tmp_path, "mcp")
    connected_start(jobs, monkeypatch, "r1")
    if "--usual-cap" in then:
        monkeypatch.setattr(lead, "_handed_on", jobs._behind())
    assert start(hub, "r2", then)["max_usd_cap"] == 2
    monkeypatch.setattr(lead, "_handed_on", jobs._behind())
    jobs._max_usd = 10
    argv = jobs._argv({"to": "codex", "task": "look"}, "read", ledger.load_run(hub, "r2"))
    assert start(hub, "r3", argv)["max_usd_cap"] == 10


@pytest.mark.parametrize("fields", [dict(caps_given=[], max_usd_cap=2), dict(max_usd_cap=2),
                                    dict(caps_given=["max_usd"], caps_named=["max_usd"], max_usd_cap=2),
                                    dict(caps_given=["max_usd"], usual_cap=True, max_usd_cap=2, pipeline={"id": "w", "stage": "build"}),
                                    dict(caps_given=["max_usd"], caps_named=["max_usd"], usual_cap=True, max_usd_cap=2, label="q:q1",
                                         parent_run="q-1"),
                                    dict(caps_given=[], usual_cap=True, max_usd_cap=2, resumed_from="gone", resume_chain=1)])
def test_a_higher_cap_in_the_entry_does_not_count_for_other_jobs(hub, tmp_path, monkeypatch, fields):
    setting(hub, 2)
    first = save(hub, "r1", **fields)
    monkeypatch.setattr(lead, "_handed_on", connection(hub, tmp_path, "mcp")._behind())
    with pytest.raises(onlyperson.NoAnswer):
        start(hub, "blocked", ["resume", "r1", "--usual-cap", "--max-usd", "9", "look"])
    assert not jobcost.of_connection(*[jobcost.caps_now(hub, first)[i] for i in (0, 3)])


def test_the_way_on_that_a_refusal_names_is_one_that_works(hub, tmp_path, monkeypatch):
    monkeypatch.setattr(mcp_jobs.nested, "inside_job", lambda *args, **kw: None)
    setting(hub, 2)
    jobs = connection(hub, tmp_path, "mcp", level="read")
    spent = dict(cwd=str(jobs.project), max_usd_cap=2, attempts=[{"ae_usd": 2.0}])
    for rid, said, fields in (("20260101-120000-aaaa", "--max-usd of this connection", dict(usual_cap=True, caps_given=[])),
                              ("20260101-120000-bbbb", "ccx resume 20260101-120000-bbbb --max-usd N", dict(caps_given=[])),
                              ("20260101-120000-dddd", "ccx resume 20260101-120000-dddd --max-usd N", dict(
                                  usual_cap=True, caps_given=[], asked_by="page")),
                              ("20260101-120000-cccc", "ccx resume 20260101-120000-cccc --max-usd N", dict(
                                  usual_cap=True, caps_given=["max_usd"], caps_named=["max_usd"], label="q:q1", parent_run="q-1"))):
        save(hub, rid, **spent, **fields)
        with pytest.raises(handoff_store.Rejected, match=said):
            jobs.call("ccx_run", {"after": rid, "task": "look", "mode": "read"})


@pytest.mark.parametrize("lost", [False, True])
@pytest.mark.parametrize("channel", ["terminal", "person", "line"])
def test_a_job_from_elsewhere_stays_so_after_a_connection_went_on_with_it(hub, tmp_path, monkeypatch, channel, lost):
    """It began elsewhere, a connection took over with its default. A higher entry counts no more than before, also once the record of
    the first run is gone."""
    setting(hub, 2)
    if channel == "terminal":
        first = start(hub, "r1", ["run", "--to", "codex", "look"])
    else:
        first = connected_start(connection(hub, tmp_path / channel, channel), monkeypatch, "r1")
        assert first["asked_by"] == {"person": "page"}.get(channel, channel)
    assert first["max_usd_cap"] == 2 and bool(first.get("usual_cap")) is (channel != "terminal")
    jobs = connection(hub, tmp_path, "mcp")
    monkeypatch.setattr(lead, "_handed_on", jobs._behind())
    second = start(hub, "r2", ["resume", "r1", "--usual-cap", "look"])
    assert second["usual_cap"] and second["max_usd_cap"] == 2
    if lost:
        (hub.runs / "r1" / "run.json").unlink()
    for rid in ("r2",) if lost else ("r1", "r2"):
        with pytest.raises(onlyperson.NoAnswer):
            start(hub, "blocked", ["resume", rid, "--usual-cap", "--max-usd", "9", "look"])


def test_tightening_the_default_counts_the_cost_before_the_connection_stopped(hub, tmp_path, monkeypatch):
    setting(hub, 10)
    first = connected_start(connection(hub, tmp_path, "person"), monkeypatch, "r1")
    ledger.write_record(hub.runs / "r1", {**first, "attempts": [{"ae_usd": 2.2}]})
    setting(hub, 2)
    with pytest.raises(jobcost.JobSpent):
        start(hub, "blocked", ["run", "--after", "r1", "--to", "claude", "look"])


def test_an_entry_with_the_same_amount_as_the_default_keeps_its_own_cap(hub, tmp_path, monkeypatch):
    setting(hub, 10)
    jobs = connection(hub, tmp_path, "mcp", entry=10)
    connected_start(jobs, monkeypatch, "r1")
    setting(hub, 2)
    assert start(hub, "r2", ["resume", "r1", "look"])["max_usd_cap"] == 10
    with pytest.raises(onlyperson.NoAnswer):
        start(hub, "blocked", ["resume", "r2", "--max-usd", "11", "look"])


@pytest.mark.parametrize("here, expected", [(False, 1), (True, 10)])
def test_a_default_connection_keeps_a_lower_amount_from_elsewhere(hub, tmp_path, monkeypatch, here, expected):
    setting(hub, 10)
    first = save(hub, "r1", caps_given=["max_usd"], caps_named=["max_usd"], usual_cap=True, max_usd_cap=1)
    jobs = connection(hub, tmp_path, "mcp")
    monkeypatch.setattr(jobs, "_started_here", lambda rid: here)
    assert jobs._cap_for(first) == expected
    assert connected_start(jobs, monkeypatch, "r2", first)["max_usd_cap"] == expected


@pytest.mark.parametrize("typed, during, later", [("0", 2, None), ("1", 1, 1), ("8", 2, 8)])
def test_default_connection_does_not_replace_an_explicit_job_limit(hub, tmp_path, monkeypatch, typed, during, later):
    setting(hub, 2)
    first = start(hub, "r1", ["run", "--to", "codex", "--max-usd", typed, "look"], agreed=True)
    jobs = connection(hub, tmp_path, "mcp")
    assert connected_start(jobs, monkeypatch, "r2", first)["max_usd_cap"] == during
    setting(hub, 10)
    assert start(hub, "r3", ["resume", "r2", "look"]).get("max_usd_cap") == later
