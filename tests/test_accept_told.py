"""A run judged right whose change is not in the project yet: every list keeps it and names the one command, until it is in,
merged by hand or left out. And each try to put it in is written down in its events.jsonl. Real git, a fake sub-agent."""
import json
import threading

from test_accept_lock_1212 import wait_for
from test_accept_run import Project, proj  # noqa: F401 (the fixture)
from test_demo import get, post

from ccx import events, ledger, notin, queue as wq, queuerules, ui
from ccx.config import Paths

TWO = "open('a.txt','w').write('two\\n')"


def page(e):
    f = e.work.parent / "page.html"
    r = e.ccx("ui", "--project", str(e.work), "--export", str(f))
    assert r.returncode == 0, r.stderr
    data = json.loads(f.read_text(encoding="utf-8").split('id="ccx-snapshot">', 1)[1].split("</script>", 1)[0])
    return [pc for pr in data["projects"] for t in pr["tasks"] for pc in t["pieces"]]


def waits(e):
    """What the page and `ccx now` say still waits, by the run's id; they must agree."""
    asked = {pc["run_id"]: [b["label"] for b in pc["act"]["buttons"]] for pc in page(e) if pc["act"]}
    now = e.ccx("now").stdout
    for run in asked:
        assert run in now or "queue q" in now, now
    if not asked:
        assert "No open work found" in now, now
    return asked


def verify(e, run, *args):
    r = e.ccx("verify", run, *args)
    assert r.returncode == 0, r.stdout + r.stderr
    return json.loads(r.stdout)


def accepts(e, run):
    return [r for r in events.read(e.runs / run)[0] if r["kind"] == "accept"]


def by_hand(e, rec):
    e.commit({}, cwd=rec["cwd"])
    e.git("merge", "-q", "--no-edit", f"ccx/{rec['run_id']}")


def test_a_yes_says_it_is_not_in_the_project_and_the_lists_keep_it_until_it_is(proj):  # noqa: F811
    run = proj.give(TWO, "change a")["run_id"]
    assert waits(proj)[run][0] == "b_q_merge"                    # the one button that accepts, before a verdict too
    said = verify(proj, run, "--ok", "1")
    assert f"ccx q accept {run}" in said["not_in_project"]["next"]
    assert (proj.work / "a.txt").read_text() == "one\n"
    assert waits(proj)[run][:2] == ["b_q_merge", "b_leave_out"]
    assert f"ccx q accept {run}" in proj.ccx("now").stdout
    assert proj.accept(run)["accepted"]
    assert not waits(proj) and "not_in_project" not in verify(proj, run, "--ok", "1")
    (line,) = accepts(proj, run)
    assert line["data"]["result"] == "merged" and line["data"]["head"] == proj.git("rev-parse", "HEAD")
    assert line["data"]["into"] == "work" and line["data"]["was"] == proj.git("rev-parse", "HEAD^1")


def test_a_conflict_stays_in_the_list_with_its_reason(proj):  # noqa: F811
    run = proj.give(TWO, "change a")["run_id"]
    verify(proj, run, "--ok", "1")
    proj.commit({"a.txt": "mine\n"})
    proj.accept(run, code=2)
    (line,) = accepts(proj, run)
    assert line["data"]["result"] == "conflict" and line["data"]["conflicts"] == ["a.txt"]
    (piece,) = [pc for pc in page(proj) if pc["act"]]
    assert piece["title"] == "change a"
    assert piece["act"]["why"][0] == "w_not_in_tried" and "a.txt" in piece["act"]["why"][1]["s"]
    assert "ccx q accept q1" in proj.ccx("now").stdout
    # left out after that: nothing waits, the yes stays, and it can still go in later, in the same row
    assert verify(proj, run, "--dismiss")["left_out"]
    assert not waits(proj)
    assert json.loads((proj.runs / run / "run.json").read_text(encoding="utf-8"))["verdict"]["ok"] is True
    proj.git("revert", "--no-edit", "HEAD")
    assert not proj.accept("--all-ready")["accepted"] and (proj.work / "a.txt").read_text() != "two\n"
    assert proj.accept(run)["accepted"] and (proj.work / "a.txt").read_text() == "two\n"
    assert len(proj.items()) == 1


def test_left_out_before_any_try(proj):  # noqa: F811
    run = proj.give(TWO, "change a")["run_id"]
    verify(proj, run, "--ok", "1")
    assert verify(proj, run, "--dismiss", "--note", "not now")["left_out"]
    assert not waits(proj) and not proj.rows()
    f = proj.runs / run / "run.json"
    rec = json.loads(f.read_text(encoding="utf-8"))
    f.write_text(json.dumps({**rec, "fix_round_not_started": "x", "review": {"verdict": "issues", "late": True, "at": 9e9}}),
                 encoding="utf-8")
    assert "later review found issues" in json.dumps(proj.accept(run, code=2))       # left out or not: nobody said yes to those
    f.write_text(json.dumps(rec), encoding="utf-8")
    assert proj.accept(run)["accepted"]
    queuerules.late_cost(rec, 1.0)                               # a review that comes later: not the cost of this row
    assert not any(it.get("cost_usd") for it in proj.items().values())


def test_merged_by_hand_is_seen_by_the_verdict_and_by_accept(proj):  # noqa: F811
    one = proj.give("open('one.txt','w').write('1')", "first job")
    two = proj.give("open('two.txt','w').write('2')", "second job")
    verify(proj, two["run_id"], "--ok", "1")
    for rec in (one, two):
        by_hand(proj, rec)
    assert "already" in verify(proj, one["run_id"], "--ok", "1")["in_project"]
    assert list(waits(proj)) == [two["run_id"]]                  # no git is asked while a list is drawn
    before = proj.git("rev-parse", "HEAD")
    assert proj.accept(two["run_id"])["accepted"]                # its check runs, and it is on record; nothing to merge
    assert not waits(proj) and proj.git("rev-parse", "HEAD") == before
    assert [accepts(proj, r["run_id"])[0]["data"]["result"] for r in (one, two)] == ["by_hand", "merged"]


def test_a_look_writes_nothing_for_one_merged_by_hand(proj):  # noqa: F811
    rec = proj.give(TWO, "change a")
    verify(proj, rec["run_id"], "--ok", "1")
    by_hand(proj, rec)
    proj.accept(rec["run_id"], "--dry-run")
    assert not (proj.runs / rec["run_id"] / "merge.json").exists() and not accepts(proj, rec["run_id"])


def test_a_later_run_in_the_same_copy_speaks_for_both(proj):  # noqa: F811
    a = proj.give(TWO, "change a")
    verify(proj, a["run_id"], "--ok", "1")
    b = proj.give("open('b.txt','w').write('b')", "and b", after=a["run_id"])
    verify(proj, b["run_id"], "--ok", "1")
    assert list(waits(proj)) == [b["run_id"]]
    assert proj.accept(b["run_id"])["accepted"] and (proj.work / "a.txt").read_text() == "two\n"
    assert not waits(proj)


def test_one_of_an_older_ccx_is_not_brought_up_again(proj):  # noqa: F811
    run = proj.give(TWO, "change a")["run_id"]
    (proj.runs / run / events.NAME).unlink()
    rec = ledger.read_record(proj.runs / run / "run.json")
    del rec["started_by"]["who"]                                    # it did not write down who either
    ledger.write_record(proj.runs / run, rec)
    verify(proj, run, "--ok", "1")
    assert not waits(proj)
    assert proj.accept(run)["accepted"]


def test_what_is_done_in_the_project_itself_and_what_is_wrong_do_not_wait(proj):  # noqa: F811
    here, _ = proj.run_it("open('b.txt','w').write('b')", "run", "--to", "codex", "--mode", "write", "--review", "off", "b")
    assert "not_in_project" not in verify(proj, here["run_id"], "--ok", "1")
    proj.git("add", "b.txt"), proj.git("commit", "-qm", "b")
    wrong = proj.give(TWO, "change a")["run_id"]
    assert "not_in_project" not in verify(proj, wrong, "--ok", "0", "--reason", "wrong")
    assert not waits(proj)


def test_a_queue_that_cannot_be_read_does_not_stop_the_verdict(proj):  # noqa: F811
    run = proj.give(TWO, "change a")["run_id"]
    wq._file(proj.work).parent.mkdir(parents=True, exist_ok=True)
    wq._file(proj.work).write_text('{"ev": "add", "id"\n{"ev": "nothing"}\n', encoding="utf-8")
    assert verify(proj, run, "--ok", "1")["not_in_project"]


def test_who_did_it(proj, monkeypatch):  # noqa: F811
    """The page's button, and an AI's own command: each in the words of events.jsonl."""
    runs = [proj.give(f"open('{i}.txt','w').write('x')", f"job {i}")["run_id"] for i in (1, 2)]
    for k, v in proj.env.items():
        monkeypatch.setenv(k, v)
    out = ui.execute(Paths(proj.hub), ["ccx", "q", "accept", runs[0], "--cwd", str(proj.work)], False)
    assert out["exit"] == 0, out
    assert accepts(proj, runs[0])[0]["who"] == "page"
    proj.env["CLAUDECODE"] = "1"
    proj.accept(runs[1])
    (line,) = accepts(proj, runs[1])
    assert line["who"] == "ai" and line["data"]["by"] == "claude"


def test_what_a_page_command_starts_was_not_clicked(monkeypatch):
    import importlib
    import os

    from ccx import lead
    monkeypatch.setenv(lead.BEHIND, "page")
    try:
        importlib.reload(lead)
        assert lead.caused_by() == "page" and lead.BEHIND not in os.environ
    finally:
        importlib.reload(lead)


def test_a_broken_record_is_nothing_to_wait_for(tmp_path):
    yes = {"mode": "write", "verdict": {"ok": True}}
    for rec in ({}, {**yes, "cwd": None}, {**yes, "cwd": 3}, {**yes, "cwd": str(tmp_path / "worktrees" / "x")}):
        assert notin.waits(tmp_path, rec) is None
    (tmp_path / events.NAME).write_text("not json\n", encoding="utf-8")
    assert notin.last_try(tmp_path) == {}


def test_the_pages_button_lands_it_in_the_background(proj, monkeypatch):  # noqa: F811
    run = proj.give(TWO, "change a")["run_id"]
    for k, v in proj.env.items():
        monkeypatch.setenv(k, v)
    (piece,) = page(proj)
    labels = [b["label"] for b in piece["act"]["buttons"]]
    assert labels[:3] == ["b_q_merge", "b_bad", "b_ok"] and piece["act"]["buttons"][0]["bg"]
    srv = ui.UI(Paths(proj.hub), proj.work, idle_s=60)
    t = threading.Thread(target=srv.serve, daemon=True)
    t.start()
    try:
        data = json.loads(get(srv, "/api/data")[2])
        pr = next(x for x in data["projects"] if x["tasks"])
        where = {"project": pr["id"], "task": pr["tasks"][0]["id"], "piece": piece["id"], "btn": "a0"}
        before = proj.state()
        code, ready = post(srv, "/api/act/prepare", where)
        assert code == 200 and run in ready["cmd"] and not ready["spends"] and proj.state() == before, ready
        code, went = post(srv, "/api/act/run", {"nonce": ready["nonce"]})
        assert code == 200 and went["started"], went
        assert wait_for(lambda: accepts(proj, run))
    finally:
        srv.stop()
        t.join(5)
    assert (proj.work / "a.txt").read_text() == "two\n" and accepts(proj, run)[0]["who"] == "page"
    assert not waits(proj)


def test_a_change_nobody_reviewed_yet_goes_in_only_after_a_yes(proj):  # noqa: F811
    run = proj.give(TWO, "change a")["run_id"]
    f = proj.runs / run / "run.json"
    f.write_text(json.dumps({**json.loads(f.read_text(encoding="utf-8")), "review": {
        "verdict": "not-run", "owed": True, "error": "not reviewed yet: nobody can now"}}), encoding="utf-8")
    assert waits(proj)[run][0] == "b_ok" and "b_q_merge" not in waits(proj)[run]
    assert verify(proj, run, "--ok", "1")["not_in_project"]
    assert waits(proj)[run][0] == "b_q_merge"
    assert proj.accept(run)["accepted"]
