"""What waits for the person and is no run or piece (ccx/waiting.py): `ccx now`, both pages and the session-start count tell
the same list."""
import json
import sqlite3
import subprocess
import time
from pathlib import Path

import pytest

from ccx import handoff_store, holds, needsyou, now, now_hook, putoff, ui, viewreader, waitcount, waiting, workbench
from ccx.config import paths

STATIC = Path(ui.__file__).resolve().parent / "ui_static"
NEEDS = {"job_level", "job_rules", "job_held", "job_other", "held", "held_unwritten", "issue"}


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


def test_a_database_that_is_gone_or_a_week_old_settles_it_and_one_that_cannot_be_read_does_not(repo, state, monkeypatch):
    put_off(state, repo)
    f = state / "receipts.sqlite3"
    whole = f.read_bytes()
    f.write_bytes(b"no database" * 100)
    assert len(asks()) == 1
    f.write_bytes(whole)
    late = time.time() + 8 * 86400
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
    rows = {x["need"]: x for x in asks()}
    assert set(rows) == set(said)
    assert rows["job_level"]["cmd"] == 'ccx autonomy set L2 --project "example"'
    assert "ccx held" in rows["job_held"]["do"] and "held:" not in rows["job_held"]["why"]
    assert "connect that project (inner) by itself" in rows["job_other"]["do"]


def test_a_stop_a_run_on_the_page_already_tells_is_told_once_there(repo):
    from test_ui import put_run
    put_run(paths().hub, "r1", repo, ok=False, kind="env", git_held=["core.pager"])
    hold(repo)
    hold(repo, "codex")
    data = ui.collect(paths(), repo)
    assert [x["of"] for x in data["asks"]] == ["codex"]
    assert len([x for x in asks(repo) if x["kind"] == "held"]) == 2


def test_an_open_or_answered_issue_waits_for_no_one(repo):
    for status in ("taken", "answered", "done"):
        issue(status)
        assert asks() == []


def test_the_sessions_card_says_it_is_for_the_person(repo, state):
    rid = put_off(state, repo)
    parts = []
    now_hook.append(parts, paths(), "claude", {"cwd": str(repo), "session_id": "s"}, start=True)
    assert f"waiting · job {rid} · Add a parser · the person: run: ccx autonomy set L2" in parts[0]


def test_reading_starts_no_program_and_writes_nothing(repo, state, monkeypatch):
    put_off(state, repo)
    hold(repo)
    issue()

    def seen():
        return {(str(f), f.stat().st_mtime_ns) for top in (paths().hub, state) for f in Path(top).rglob("*")}
    before = seen()
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: pytest.fail(f"started {a}"))
    assert len(asks(repo)) == 3
    assert seen() == before


def test_every_case_has_its_words_on_both_pages_in_both_languages():
    strings = json.loads((STATIC / "strings.json").read_text(encoding="utf-8"))
    for lang in ("zh", "en"):
        assert {f"ask_{n}" for n in NEEDS} | {f"ask_t_{k}" for k in ("job", "held", "issue")} <= set(strings[lang])
    script = (STATIC / "workbench.js").read_text(encoding="utf-8")
    assert all(f"{n}:t(" in script for n in NEEDS - {"job_other", "held_unwritten"})     # those two in ccx's own words


def test_a_hub_that_cannot_be_written_to_does_not_stop_the_answer(repo, state):
    paths().state.mkdir(parents=True, exist_ok=True)
    (paths().state / putoff.FOLDER).write_text("a file where the folder should be", encoding="utf-8")
    put_off(state, repo)
    assert asks() == []
