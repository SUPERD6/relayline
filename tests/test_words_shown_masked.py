"""What a person or an AI wrote is shown with secrets masked, wherever ccx lists it; the records keep it as it was written."""
import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

from ccx import apiread, board, closing, decisions, ledger, needsyou, queue, ui, viewdata, workbench
from ccx.config import paths
from test_now import project  # noqa: F401 (a fixture)
from test_workbench import _run


def _waiting(page):
    """The pieces of the page that wait for an answer."""
    if isinstance(page, dict) and "held" in (page.get("act") or {}):
        yield [page["title"], page["act"]["held"]]
    for x in page.values() if isinstance(page, dict) else page if isinstance(page, list) else ():
        yield from _waiting(x)


def _ccx(project, *args, code=0):  # noqa: F811
    r = subprocess.run([sys.executable, str(Path(__file__).resolve().parents[1] / "ccx.py"), *args], cwd=project, capture_output=True, encoding="utf-8", timeout=60)
    assert r.returncode == code, r.stdout + r.stderr
    return r.stdout + r.stderr


def test_no_list_shows_a_password(project):  # noqa: F811
    p, put = paths(), {}

    def words(where):
        put[f"hunter{100 + len(put)}"] = where
        return f'{where} --password "hunter{99 + len(put)} and more" right?'
    queue.add(project, words("title"), words("brief"))
    decisions.hold(project, "q1", words("question"), "yes," + words("option"))
    queue.add(project, words("title 2"), words("brief 2"))
    queue.update(project, "q2", status="failed", why=words("why"))
    board.post(project, "codex", "claude", words("message"), "one")
    board.post(project, "codex", "all", "@person " + words("message to the person"), "two")
    _run(p, project, "done", label="d", result={"status": "done", "summary": words("summary"), "next_step": words("next"), "verification": words("verification")},
         check={"cmd": "x " + words("check"), "passed": True, "exit": 0, "tail": words("output")},
         review={"by": "codex", "verdict": "issues", "issues": [words("finding")]})
    _run(p, project, "failed", label="f", ok=False, result={"status": "failed", "summary": "x" * 170 + " " + words("cut")})
    _run(p, project, "error", label="e", ok=False, error=words("error"), result=None)
    _run(p, project, "env", label="n", ok=False, kind="env", env_error=words("environment"), result=None)
    for rid, more in {"found": {"kind": "review_failed"}, "late": {"fix_round_not_started": "why"}}.items():
        _run(p, project, rid, label="r", result={"status": "done", "summary": words("summary 2")}, **more,
             review={"by": "codex", "verdict": "issues", "late": rid == "late", "issues": ["y" * 255 + " " + words("finding at the cut")]})
    _run(p, project, "fails", label="c", ok=False, kind="check_failed", check={"cmd": words("failed check"), "passed": False, "exit": 1})
    _run(p, project, "broken", label="b", ok=False, kind="check_broken", check={"cmd": words("broken check"), "broken": words("what broke"), "exit": 1})
    _run(p, project, "own", label="o", ok=False, kind="check_broken", check={"cmd": words("own check"), "broken": "b", "exit": 0, "own_files_changed": ["a.py"]})
    _run(p, project, "asks", label="q", ok=False, result={"status": "blocked", "summary": "", "open_questions": [words("open question")]})
    asks = [needsyou._asks(ledger.load_run(p, r), None, time.time(), None) for r in ("failed", "error", "env", "found", "late", "fails", "broken", "own", "asks")]
    assert [x["what"] for x in asks][3:] == ["a_review_failed", "a_late_issues", "a_check_failed", "a_check_broken", "a_own_files", "a_asks"]
    desk = workbench.Desk(p, project, 7)
    rows = desk.snapshot()["tasks"]
    shown = {"now": _ccx(project, "now", "--all"), "now --json": _ccx(project, "now", "--json"), "q ls": _ccx(project, "q", "ls"), "q tree": _ccx(project, "q", "tree"),
             "left open": json.dumps(closing._pieces(project, p)[0]),
             "changes": _ccx(project, "ui", "--changes", "--limit", "0"), "changes for a reader": _ccx(project, "ui", "--changes", "--reader", "bob", "--limit", "0"),
             "workbench": json.dumps(rows), "its details": json.dumps([desk.detail(r["key"]) for r in rows]),
             "what to do": json.dumps(asks),
             "the page": json.dumps(list(_waiting(ui.collect(p, project, 7))))}
    assert {k: [w for secret, w in put.items() if secret in said] for k, said in shown.items()} == dict.fromkeys(shown, [])
    for k, said in {"now --json": "question", "q ls": "question", "changes": "message to the person", "its details": "summary", "what to do": "error", "the page": "option"}.items():
        assert said in shown[k], k                     # the words around it stay
    assert "hunter102" in queue.open_question(queue.load(project)["items"]["q1"])["question"]


def _asked(root, *options):
    """A piece that waits for one of `options`; it is its first question."""
    queue.add(root, "Name it", "Name it.")
    return decisions.hold(root, "q1", "Which one?", ",".join(options))["id"]


def test_an_option_is_answered_as_it_is_shown(project):  # noqa: F811
    """The list and the commands show it masked: that text is taken, the record keeps the option as it was given."""
    qid = _asked(project, "use token=abcdef123456", "use none")
    use = decisions.shown(queue.open_question(queue.load(project)["items"]["q1"]))["options"][0]
    assert "abcdef123456" not in use
    said = _ccx(project, "q", "decide", qid, "--answer", "neither", code=3)
    assert use in said and "abcdef123456" not in said
    said = _ccx(project, "q", "decide", qid, "--answer", use)
    assert json.loads(said)["answer"] == use and "abcdef123456" not in said
    assert queue.load(project)["items"]["q1"]["questions"][0]["answer"] == "use token=abcdef123456"
    assert decisions.decide(project, qid, use)["already_answered"]


def test_the_number_of_a_commit_stays(project):  # noqa: F811
    commit = "0123456789abcdef" * 2 + "01234567"
    _asked(project, f"take {commit}", "none")
    queue.update(project, "q1", title=f"Look at {commit}")
    said = _ccx(project, "q", "run")
    assert f"Look at {commit}" in said and f"take {commit}" in said


def test_two_options_shown_alike_are_not_guessed(project):  # noqa: F811
    qid = _asked(project, "token=abcdef123456", "token=fedcba654321")
    shown = decisions.shown(queue.open_question(queue.load(project)["items"]["q1"]))["options"]
    assert shown[0] == shown[1]
    with pytest.raises(ValueError, match="several are shown as that"):
        decisions.decide(project, qid, shown[0])
    assert decisions.decide(project, qid, "token=fedcba654321")["answer"] == "token=fedcba654321"


def test_the_interface_shows_and_takes_the_masked_option(project):  # noqa: F811
    _asked(project, "use token=abcdef123456", "use none")
    _run(paths(), project, "known", label="k", result={"status": "done", "summary": "s"})
    need = next(n for n in apiread.Reads(paths())._now(None)["needs"] if n["kind"] == "question")
    assert "abcdef123456" not in json.dumps(need)
    assert decisions.decide(project, "q1.1", need["options"][0]["key"])["answer"] == "use token=abcdef123456"


def test_what_a_run_of_the_list_says(project):  # noqa: F811
    _asked(project, "use token=abcdef123456", "use none")
    queue.update(project, "q1", title="Name token=abcdef123456")
    said = _ccx(project, "q", "run")
    assert "q1 todo" in said and "use none" in said and "abcdef123456" not in said


def test_the_end_of_a_long_check_is_cut_after_masking(project):  # noqa: F811
    key = "sk-" + "a1B2c3D4" * 5
    _run(paths(), project, "long", label="l", ok=False, result={"status": "done", "summary": "s"},
         check={"cmd": "x", "passed": False, "exit": 1, "tail": f"z {key} " + "." * (viewdata.TAIL_MAX - 20)})
    desk = workbench.Desk(paths(), project, 7)
    assert key[-12:] not in json.dumps([desk.detail(r["key"]) for r in desk.snapshot()["tasks"]])
