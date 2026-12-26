"""What waits for the person and is no run or piece (ccx/waiting.py): `ccx now`, both pages and the session-start count tell
the same list."""
import json
import os
import sqlite3
import subprocess
import threading
import time
from pathlib import Path

import pytest

from ccx import mcp_jobs, handoff_store, holds, needsyou, now, now_hook, onlyperson, putoff, ui, viewreader, waitcount, waiting, workbench
from ccx.config import paths

STATIC = Path(ui.__file__).resolve().parent / "ui_static"
NEEDS = {"job_level", "job_rules", "job_held", "job_again", "job_other", "held", "held_first", "held_unwritten", "issue",
         "queue_lines", "queue_moved", "queue_other", *(f"big_{x}" for x in (*onlyperson.WORDS, "other"))}


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "example"
    root.mkdir()
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    return root.resolve()


@pytest.fixture
def state(tmp_path, repo):
    """A connection's own database, as ccx/mcp_jobs.py makes it."""
    folder = tmp_path / "private"
    handoff_store.init(folder, "one", repo, ["claude", "codex"])
    with db(folder) as x:
        x.execute("CREATE TABLE jobs (run_id TEXT)")
        x.execute("CREATE TABLE waiting (room TEXT, run_id TEXT, refused TEXT, withdrawn INTEGER DEFAULT 0)")
        x.execute("CREATE TABLE states (room TEXT, run_id TEXT, state TEXT)")
    return folder


class db:
    def __init__(self, folder):
        self.x = sqlite3.connect(folder / "receipts.sqlite3")

    def __enter__(self):
        return self.x

    def __exit__(self, *_):
        self.x.commit()
        self.x.close()


LEVEL = {"why": "L1: edits wait for the person", "only_the_person": 'run: ccx autonomy set L2 --project "example"'}


def put_off(state, repo, rid="20261224-080000-ab12", refusal=None, title="Add a parser"):
    with db(state) as x:
        x.execute("INSERT INTO waiting (room, run_id) VALUES ('one', ?)", (rid,))
        x.execute("INSERT INTO states VALUES ('one', ?, 'needs the person')", (rid,))
    putoff.keep(paths(), state, "one", rid, repo, "codex", title, refusal or LEVEL)
    return rid


def hold(repo, kind="git", run_id="r1", **more):
    holds.hold(kind, repo, look_at=repo / ".git" / "config", names=["core.pager"], why="a run changed it", run_id=run_id, **more)


def issue(status="waiting"):
    f = paths().state / "intake.json"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({"issues": {"me/tasks#7": {
        "number": 7, "title": "Export", "url": "https://github.com/me/tasks/issues/7", "status": status,
        "question": "Which format?"}}}), encoding="utf-8")


def asks(root=None):
    return waiting.asks(paths(), root)[0]


def test_the_person_sees_the_commit_they_agree_to_and_no_password(repo, state):
    commit = "ab12" * 10
    put_off(state, repo, title=mcp_jobs._cut(f"revert {commit} on main", 70), refusal={**LEVEL, "why": "L1: " + "x" * 270 + ' --password "hunter2 correct horse battery" y'})
    card = now.collect(paths(), repo, offline=True)
    assert f"revert {commit} on main" in now.render(card)
    text = json.dumps(card, default=str)
    assert "x --password [redacted]" in text and "hunter2" not in text and "correct" not in text


def test_what_speaks_against_a_request_is_masked_before_it_is_cut(repo, state, monkeypatch):
    from ccx import onlyperson
    monkeypatch.setenv("CLAUDECODE", "1")                  # what the person typed is not kept for them
    p, secret = paths(), ' --password "hunter2 correct horse battery" y'
    assert onlyperson.leave(p, "merge", repo, ["q", "accept", "r1", "--into-protected"], ["r1"], ["x" * 135 + secret])
    row = onlyperson.waiting(p)[0][0]
    assert "hunter2" not in row["against"] and "[redacted]" in row["against"]
    onlyperson._keep(p, {**row, "against": "x" * 875 + secret}, "")                 # as another version may have written it
    shown = json.dumps(asks(), default=str)
    assert "x --password" in shown and "hunter2" not in shown and "correct" not in shown
    said, commit = "`check credentials: hunter2x`", "ab12" * 10
    assert onlyperson.leave(p, "merge", repo, ["q", "accept", "r1", "--into-protected"], ["r1"], [said, f"not {commit}"])
    kept = onlyperson.waiting(p)[0][0]["against"]
    assert "hunter2x" not in kept and commit in kept, kept
    onlyperson._keep(p, {**row, "against": said}, "")
    assert "hunter2x" not in json.dumps(asks(), default=str)


def test_the_same_three_on_the_card_both_pages_and_in_the_count(repo, state):
    rid = put_off(state, repo)
    hold(repo)
    issue()
    want = {("job", rid), ("held", "r1"), ("issue", "me/tasks#7")}
    card = now.collect(paths(), repo, offline=True)
    rows = [i for i in card["items"] if i["source"] == "ask"]
    assert {(r["status"], r["ask"]) for r in rows} == want and {r["group"] for r in rows} == {"waiting"}
    text = now.render(card)
    assert text.index("Waiting for you") < text.index(rid)
    assert 'ccx autonomy set L2 --project "example", then tell codex to send the job again' in text     # not cut
    assert f'`ccx held "{repo}" --kind git --ok`' in text and "https://github.com/me/tasks/issues/7" in text
    data = ui.collect(paths(), repo)
    assert {(x["kind"], x["id"]) for x in data["asks"]} == want
    index, _ = workbench.collect(viewreader.Reader(paths()), repo, 30)
    assert {(x["kind"], x["id"]) for x in index["asks"]} == want
    assert all(x["project"] in (None, index["projects"][0]["key"]) for x in index["asks"])
    assert needsyou.waiting(paths()) == 0
    assert waitcount.recount(paths())[0] == 3


def test_what_waits_in_a_temporary_folder_is_marked_and_not_counted(repo, state, monkeypatch):
    put_off(state, repo)
    monkeypatch.setattr("ccx.viewdata.scratch_roots", lambda p: [repo.parent])
    assert waiting.asks(paths(), None, [repo.parent])[0][0]["test"] is True
    assert waitcount.recount(paths())[0] == 0
    assert workbench.collect(viewreader.Reader(paths()), None, 30)[0]["asks"] == []


@pytest.mark.parametrize("settle", [
    "INSERT INTO jobs VALUES ('{}')", "UPDATE waiting SET withdrawn=1", "UPDATE waiting SET refused='{{}}'", "DELETE FROM waiting",
    "UPDATE states SET state='not started'"])                                    # the AI's connection saw the yes
def test_a_job_that_no_longer_waits_is_not_told_and_its_file_goes(repo, state, settle):
    rid = put_off(state, repo)
    assert [x["id"] for x in asks()] == [rid]
    with db(state) as x:
        x.execute(settle.format(rid))
    assert asks() == []
    put_off(state, repo, "20261224-090000-cd34")
    assert [f.stem for f in (paths().state / putoff.FOLDER).iterdir()] == ["20261224-090000-cd34"]


def test_a_database_that_is_gone_or_a_job_three_days_old_settles_it_and_one_that_cannot_be_read_does_not(repo, state, monkeypatch):
    put_off(state, repo)
    f = state / "receipts.sqlite3"
    whole = f.read_bytes()
    f.write_bytes(b"no database" * 100)
    assert len(asks()) == 1
    f.write_bytes(whole)
    late = time.time() + 4 * 86400
    with monkeypatch.context() as m:
        m.setattr(putoff.time, "time", lambda: late)
        assert asks() == []
    assert len(asks()) == 1
    f.unlink()
    assert asks() == []


def test_what_cannot_be_read_is_counted_and_hides_nothing_else(repo, state):
    rid = put_off(state, repo)
    folder = paths().state / putoff.FOLDER
    (folder / "bad.json").write_text("{", encoding="utf-8")
    (folder / "odd.json").write_text("[]", encoding="utf-8")
    issue()
    (paths().state / "intake.json").write_text("{", encoding="utf-8")
    rows, bad = waiting.asks(paths())
    assert ([x["id"] for x in rows], bad) == ([rid], 3)
    assert now.collect(paths(), repo, offline=True)["incomplete"] == 3


def test_only_what_is_about_the_project_is_on_its_card(repo, state, tmp_path):
    other = tmp_path / "other"
    subprocess.run(["git", "init", "-q", str(other)], check=True)
    put_off(state, repo)
    hold(repo)
    assert asks(other) == []
    inner = repo / "part"                                        # a project in a folder of the held repository
    inner.mkdir()
    assert [x["kind"] for x in asks(inner)] == ["held"]
    assert len(asks(repo)) == 2


def test_what_the_person_does_in_each_case(repo, state):
    said = {"job_rules": {"rules": ["x"], "why": "w", "only_the_person": "add --rules-ok to this connection and restart it"},
            "job_other": {"rules": ["x"], "why": "w", "only_the_person": "connect that project (inner) by itself"},
            "job_held": {"why": "held: a run changed it; type `x`", "only_the_person": "look at the file it names"},
            "job_level": LEVEL}
    for n, refusal in enumerate(said.values()):
        put_off(state, repo, f"20261224-08000{n}-ab12", refusal)
    hold(repo)
    rows = {x["need"]: x for x in asks() if x["kind"] == "job"}
    assert set(rows) == set(said)
    assert rows["job_level"]["cmd"] == 'ccx autonomy set L2 --project "example"'
    assert "ccx held" in rows["job_held"]["do"] and "held:" not in rows["job_held"]["why"]
    assert "connect that project (inner) by itself" in rows["job_other"]["do"]
    for h in holds.holds():
        h["file"].unlink()                                       # `ccx held --ok`: the entry it named is gone
    [again] = [x for x in asks() if x["need"] == "job_again"]
    assert (again["do"], again["title"]) == ("tell codex to send the job again", rows["job_held"]["title"])


def test_a_stop_a_run_on_the_page_already_tells_is_told_once_there(repo):
    from test_ui import put_run
    put_run(paths().hub, "r1", repo, ok=False, kind="env", git_held=["core.pager"])
    hold(repo)
    assert waitcount.recount(paths())[0] == 1
    hold(repo, "codex")
    assert [x["of"] for x in ui.collect(paths(), repo)["asks"]] == ["codex"]
    assert waitcount.recount(paths())[0] == 2
    index, _ = workbench.collect(viewreader.Reader(paths()), repo, 30)
    assert {x["of"]: x["told"] for x in index["asks"]} == {"git": True, "codex": False}
    rows = now.collect(paths(), repo, offline=True)["items"]                # here the stop is what says what to do
    assert sorted((i["source"], i.get("told", False)) for i in rows) == [("ask", False)] * 2 + [("run", True)]
    text = now.render(now.collect(paths(), repo, offline=True), True)
    assert "- run r1" not in text and text.count("- held r1") == 2


def test_a_stop_of_a_run_nobody_shows_is_still_told(repo, monkeypatch):
    from test_ui import put_run
    put_run(paths().hub, "r1", repo, ok=False, kind="env", git_held=["core.pager"], label="eval:one")
    hold(repo)
    monkeypatch.setattr("ccx.ui.is_test", lambda *a, **k: True)
    assert [x["of"] for x in ui.collect(paths(), repo)["asks"]] == ["git"]


def test_a_stop_in_a_folder_of_the_repository_is_its_projects(repo, state):
    inner = repo / "packages" / "app"
    inner.mkdir(parents=True)
    hold(inner, "codex")
    put_off(state, inner)
    index, _ = workbench.collect(viewreader.Reader(paths()), repo, 30)
    hold(repo, run_id="r2")
    [top] = {x["project"] for x in workbench.collect(viewreader.Reader(paths()), repo, 30)[0]["asks"]}
    assert len(index["asks"]) == 2 and {x["project"] for x in index["asks"]} == {top}
    assert {x["project"] for x in ui.collect(paths(), repo)["asks"]} == {repo.name}


def test_odd_names_and_values_stop_no_page_and_hide_nothing(repo, state):
    odd = "half \ud800 \u202e turned\nline"
    rid = put_off(state, repo, title=odd)
    for n in range(4):
        put_off(state, repo, f"20261224-08100{n}-ab12")
    folder = paths().state / putoff.FOLDER
    for f, change in zip(sorted(folder.glob("20261224-08100*")), (
            {"project": "nul\0name"}, {"at": 10 ** 400}, {"at": "today"}, {"state": "nul\0name"})):
        f.write_text(json.dumps({**json.loads(f.read_text(encoding="utf-8")), **change}), encoding="utf-8")
    hold(repo / "no\udcffname", "codex")
    f = paths().state / "intake.json"
    f.write_text(json.dumps({"issues": {"me/t#1": 5, "me/t#2": {"status": "waiting", "question": odd}}}), encoding="utf-8")
    rows, bad = waiting.asks(paths())
    assert {(x["kind"], x["id"]) for x in rows} == {("job", rid), ("held", "r1"), ("issue", "me/t#2")} and bad == 4
    json.dumps(workbench.collect(viewreader.Reader(paths()), None, 30)[0])
    json.dumps(ui.collect(paths(), None), ensure_ascii=False).encode("utf-8")         # as /api/data sends it
    assert all(c.isprintable() for x in rows for k in ("title", "why", "do") for c in x[k])
    now.render(now.collect(paths(), repo, offline=True), True).encode("utf-8")
    assert waitcount.recount(paths())[0] == 3


def test_a_name_no_folder_can_have_is_not_listed(repo, state, monkeypatch):
    put_off(state, repo)
    f = next((paths().state / putoff.FOLDER).glob("*.json"))
    f.write_text(json.dumps({**json.loads(f.read_text(encoding="utf-8")), "project": "nul\0name"}), encoding="utf-8")
    real = Path.resolve
    monkeypatch.setattr(Path, "resolve", lambda self, *a, **k: self if "\0" in str(self) else real(self, *a, **k))
    assert waiting.asks(paths()) == ([], 1)                      # Python 3.13 on Windows takes the name as it is


def test_a_folder_that_points_at_itself_hides_nothing(repo, state, monkeypatch):
    from test_ui import put_run
    hold(repo / "loop", "codex")
    put_run(paths().hub, "r5", repo / "loop")
    rid = put_off(state, repo)
    real = Path.resolve

    def resolve(self, *a, **k):
        if self.name == "loop":
            raise RuntimeError("Symlink loop")                   # as Python 3.11 and 3.12 say it
        return real(self, *a, **k)
    monkeypatch.setattr(Path, "resolve", resolve)
    rows, bad = waiting.asks(paths())
    assert ({x["id"] for x in rows}, bad) == ({"r1", rid}, 0)
    assert len(ui.collect(paths(), None)["asks"]) == 2
    assert len(workbench.collect(viewreader.Reader(paths()), None, 30)[0]["asks"]) == 2
    assert waitcount.recount(paths())[0] == 3                    # the run waits for a verdict too


def test_a_job_that_goes_on_in_a_repository_inside_waits_for_that_ones_stop(repo, state):
    inner = repo / "vendor" / "inner"
    inner.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(inner)], check=True)
    hold(inner)
    put_off(state, repo)
    putoff.keep(paths(), state, "one", "20261224-080000-ab12", repo, "codex", "Go on",
                {"why": "held: a run changed it", "only_the_person": "look"}, inner)
    assert {x["need"] for x in asks() if x["kind"] == "job"} == {"job_held"}
    index, _ = workbench.collect(viewreader.Reader(paths()), repo, 30)            # one project shown: both are its
    assert len(index["asks"]) == 2 and {x["project"] for x in index["asks"]} == {index["projects"][0]["key"]}
    for h in holds.holds():
        h["file"].unlink()
    assert {x["need"] for x in asks()} == {"job_again"}


def test_a_job_that_goes_on_in_a_removed_worktree_waits_for_its_repositorys_stop(repo, state):
    inner = repo / "vendor" / "inner"
    inner.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(inner)], check=True)
    hold(inner)
    put_off(state, repo)
    putoff.keep(paths(), state, "one", "20261224-080000-ab12", repo, "codex", "Go on",
                {"why": "held: a run changed it", "only_the_person": "look"}, inner.parent / ".ccx-worktrees" / "inner" / "r1")
    assert {x["need"] for x in asks() if x["kind"] == "job"} == {"job_held"}


def test_an_entry_too_long_for_the_card_is_still_named(repo, state):
    rid = put_off(state, repo, refusal={"why": "w", "only_the_person": "run: ccx autonomy set L2 --project " + "x" * 2000})
    text = now.render(now.collect(paths(), repo, offline=True))
    assert f"Waiting for you\n- job {rid} · too long for this card\n1 in all · ccx now --all" in text and len(text) < 1000


def test_a_long_command_is_never_cut(repo, state):
    level = {"why": "w", "only_the_person": "run: ccx autonomy set L2 --project " + "x" * 700 + " --end"}
    put_off(state, repo, refusal=level)
    card = now.collect(paths(), repo, offline=True)
    assert "--end, then tell codex" in now.render(card, True)
    rows = [i for i in card["items"] if i["source"] == "ask"]
    turn = now_hook._render(card, rows, [], False, False)
    assert "`ccx now --all` says what to do" in turn and "autonomy" not in turn and len(turn) <= 300


def test_the_count_is_taken_again_when_something_comes_or_goes(repo, state):
    assert waitcount.waiting_count(paths())[0] == 0
    put_off(state, repo)
    assert waitcount.waiting_count(paths())[0] == 1
    hold(repo)
    assert waitcount.waiting_count(paths())[0] == 2
    issue()
    assert waitcount.waiting_count(paths())[0] == 3


def test_a_disk_that_is_away_does_not_lose_the_job(repo, state):
    rid = put_off(state, repo)
    state.rename(state.with_name("away"))
    assert asks() == []
    putoff.keep(paths(), state, "one", "20261224-090000-cd34", repo, "codex", "Another", LEVEL)
    state.with_name("away").rename(state)
    assert rid in [x["id"] for x in asks()]


def test_an_open_or_answered_issue_waits_for_no_one(repo):
    for status in ("taken", "answered", "done"):
        issue(status)
        assert asks() == []


def test_the_sessions_card_says_it_is_for_the_person(repo, state):
    rid = put_off(state, repo)
    parts = []
    now_hook.append(parts, paths(), "claude", {"cwd": str(repo), "session_id": "s"}, start=True)
    assert f"waiting · job {rid} · Add a parser · the person: if you have not yet, run: ccx autonomy set L2" in parts[0]


def test_reading_starts_no_program_and_writes_nothing(repo, state, monkeypatch):
    put_off(state, repo)
    hold(repo)
    issue()

    def seen():
        return {(str(f), f.stat().st_mtime_ns) for top in (paths().hub, state) for f in Path(top).rglob("*")}
    before = seen()
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: pytest.fail(f"started {a}"))
    assert len(asks(repo)) == 3
    ui.collect(paths(), repo)
    workbench.collect(viewreader.Reader(paths()), repo, 30)
    now.collect(paths(), repo, offline=True)
    assert seen() == before


def test_every_case_has_its_words_on_both_pages_in_both_languages():
    strings = json.loads((STATIC / "strings.json").read_text(encoding="utf-8"))
    for lang in ("zh", "en"):
        assert {f"ask_{n}" for n in NEEDS} | {f"ask_t_{k}" for k in ("job", "big", "held", "issue", "queue")} <= set(strings[lang])
    script = (STATIC / "workbench.js").read_text(encoding="utf-8")
    assert all(f"{n}:t(" in script for n in NEEDS - {"job_other", "held_unwritten"})     # those two in ccx's own words


def test_a_hub_that_cannot_be_written_to_does_not_stop_the_answer(repo, state):
    paths().state.mkdir(parents=True, exist_ok=True)
    (paths().state / putoff.FOLDER).write_text("a file where the folder should be", encoding="utf-8")
    put_off(state, repo)
    assert asks() == []


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
@pytest.mark.parametrize("lang", ["zh", "en"])
def test_both_pages_draw_and_count_them(repo, state, tmp_path, monkeypatch, lang):
    from ccx import settings
    from test_ui import put_run
    from test_ui_runs import HeadlessBrowser
    monkeypatch.setattr("ccx.viewdata.scratch_roots", lambda p: [])
    settings.set_setting(paths(), "ui.lang", lang)
    put_off(state, repo, title="<b>Add</b> a parser")
    hold(repo)
    issue()
    onlyperson._keep(paths(), {"id": "0123456789ab", "what": "cap", "line": "ccx q budget 50", "said": "ccx q budget 50",
                               "folder": str(repo), "at": time.time(), "against": "a <i>stop</i> was requested"}, "")
    other = tmp_path / "other"                                   # a stop that a run in the list tells already
    subprocess.run(["git", "init", "-q", str(other)], check=True)
    put_run(paths().hub, "r9", other, ok=False, kind="env", git_held=["core.pager"])
    hold(other, run_id="r9")
    words = json.loads((STATIC / "strings.json").read_text(encoding="utf-8"))[lang]
    for page in (False, True):
        srv = ui.UI(paths(), workbench=page)
        thread = threading.Thread(target=srv.serve)
        thread.start()
        browser = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path / f"profile{page}")
        try:
            browser.call("Page.navigate", {"url": srv.url})
            row = ".task.ask" if page else ".askrow"
            if not page:
                browser.wait_for("!!document.querySelector('a[href=\"#/all\"]')")
                browser.evaluate("location.hash = '#/all'")
            browser.wait_for(f"document.querySelectorAll('{row}').length === 4")
            text = browser.evaluate(f"[...document.querySelectorAll('{row}')].map(x => x.innerText).join('\\n')")
            assert "<b>Add</b> a parser" in text and 'ccx autonomy set L2 --project "example"' in text
            assert "--kind git --ok" in text and "Which format?" in text and words["ask_job_level"] in text
            assert all(words[k] in text for k in ("ask_t_big", "ask_big_cap", "ask_leave")) and "ccx q budget 50" in text
            assert words["ask_against"].format(what="a <i>stop</i> was requested") in text
            count = "#filters button:nth-child(2) strong" if page else "#nav .badge"
            assert browser.evaluate(f"document.querySelector('{count}').textContent") == "5"
            if page:                                             # the project list says that something waits there
                sides = browser.evaluate("[...document.querySelectorAll('.projectInfo')].map(x => x.innerText).join('|')")
                assert ("3 待处理" if lang == "zh" else "3 waiting") in sides, sides
        finally:
            browser.close()
            srv.stop()
            thread.join()
