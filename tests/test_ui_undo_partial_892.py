"""#892: after a partial undo the page must not just say "undone". It reads what `undone.json` records as left
(`not_undone`, `not_moved`), names the files, and says so when the record cannot be read. Real git in a temp folder;
no model, no real CLI."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ccx import ui  # noqa: E402
from ccx.workspace import undo  # noqa: E402
from test_undo_shared_dir_833 import RID, end, env, start  # noqa: E402,F401  (env is a fixture)

pytestmark = pytest.mark.skipif(not shutil.which("git"), reason="the undo snapshot needs git")
STATIC = Path(ui.__file__).parent / "ui_static"


def piece(p, run_dir):
    rec = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    return ui.piece_of_run(ui.Reader(p), {**rec, "mode": "write"}, None, 2e9, "t")


def offers_undo(pc):
    return any(b["label"] == "b_undo" for b in pc["ctl"])


def finished(env, later=False):
    repo, p, run_dir = env
    start(repo, run_dir)
    (repo / "mine.py").write_text("by agent\n", encoding="utf-8")
    (repo / "other.txt").write_text("by agent\n", encoding="utf-8")
    end(repo, p, run_dir, ["mine.py", "other.txt"])
    if later:
        (repo / "mine.py").write_text("by agent\nmore, later\n", encoding="utf-8")
    return repo, p, run_dir


def test_a_partial_undo_is_said_to_be_partial_and_names_the_files(env):
    repo, p, run_dir = finished(env, later=True)
    out = undo(p, RID, apply=True)                                       # now it is all or nothing: the page says no "undone"
    assert out["applied"] is False and out["changed_since"] == ["mine.py"] and "undone" not in piece(p, run_dir)
    (run_dir / "undone.json").write_text(json.dumps({"ts": 5.0, "wrong": False, "not_undone": ["mine.py"]}),
                                         encoding="utf-8")               # what an earlier version of ccx wrote of a part
    pc = piece(p, run_dir)
    assert pc["undone"] and pc["undo_left"] == {"not_undone": ["mine.py"], "not_undone_n": 1}
    assert not offers_undo(pc) and "undo_unreadable" not in pc


def test_a_complete_undo_looks_as_before(env):
    repo, p, run_dir = finished(env)
    undo(p, RID, apply=True)
    pc = piece(p, run_dir)
    assert pc["undone"] and "undo_left" not in pc and "undo_unreadable" not in pc and not offers_undo(pc)


def test_not_moved_group_scope_and_long_lists(env):
    repo, p, run_dir = finished(env)
    names = [f"f{i}.py" for i in range(ui.UNDO_LIST_MAX + 5)]
    (run_dir / "undone.json").write_text(json.dumps(
        {"ts": 5.0, "wrong": False, "not_moved": names, "undone_with": "r0", "lists_scope": "group"}),
        encoding="utf-8")
    left = piece(p, run_dir)["undo_left"]
    assert left["not_moved"] == names[:ui.UNDO_LIST_MAX] and left["not_moved_n"] == len(names)
    assert left["group"] is True and "not_undone" not in left


@pytest.mark.parametrize("content", [
    "", "{", "null", "[]", '"x"', "{}", '{"ts": "soon"}', '{"ts": true}', '{"ts": NaN}', '{"ts": Infinity}',
    '{"ts": 5, "not_undone": "mine.py"}', '{"ts": 5, "not_moved": [1]}', "[" * 100000, b"\xff\xfe",
], ids=lambda c: str(c)[:30])
def test_a_damaged_record_is_neither_an_error_nor_a_complete_undo(env, content):
    repo, p, run_dir = finished(env)
    (run_dir / "undone.json").write_bytes(content if isinstance(content, bytes) else content.encode())
    pc = piece(p, run_dir)
    assert pc["undo_unreadable"] is True and "undone" not in pc and "undo_left" not in pc and not offers_undo(pc)


def test_a_record_that_is_a_folder_is_unreadable(env):
    repo, p, run_dir = finished(env)
    (run_dir / "undone.json").mkdir()
    assert piece(p, run_dir)["undo_unreadable"] is True


def test_a_lone_surrogate_in_a_name_can_still_be_sent(env):
    repo, p, run_dir = finished(env)
    (run_dir / "undone.json").write_text('{"ts": 5, "not_undone": ["\\ud800.py"]}', encoding="utf-8")
    json.dumps(piece(p, run_dir), ensure_ascii=False).encode("utf-8")


def test_the_words_exist_in_both_languages():
    s = json.loads((STATIC / "strings.json").read_text(encoding="utf-8"))
    for k in ("j_undone_part", "j_undo_left", "j_undo_unmoved", "j_undo_group", "j_undo_check", "j_undo_unreadable"):
        for lg in ("zh", "en"):
            assert k in s[lg], f"{lg}: {k}"


@pytest.mark.skipif(not shutil.which("node"), reason="runs the page's own functions in node")
def test_the_page_shows_partial_and_escapes_file_names(tmp_path):
    """The page's own esc / t / fileList / undoNote, on a name that is HTML."""
    js = (STATIC / "app.js").read_text(encoding="utf-8")

    def fn(name):
        start_ = js.index(f"\n  function {name}(")
        one_line = js[start_ + 1:js.index("\n", start_ + 1)]
        return one_line if one_line.rstrip().endswith("}") else js[start_:js.index("\n  }\n", start_) + 4]

    strings = (STATIC / "strings.json").read_text(encoding="utf-8")
    evil = '<img src=x onerror=a>&".py'
    cases = [{"undone": 5, "undo_left": {"not_undone": [evil], "not_undone_n": 9, "not_moved": [evil],
                                         "not_moved_n": 1, "not_restored": [evil], "not_restored_n": 2,
                                         "new_left": [evil], "new_left_n": 3, "group": True}, "run_id": "r<1>"},
             {"undone": 5}, {"undo_unreadable": True, "run_id": "r<1>"}, {}]
    script = tmp_path / "page_892.js"
    script.write_text("\n".join([
        f"const STR = {strings}; const LANG = 'en', JFILES = 40; const clock = () => 'NOON';",
        fn("esc"), fn("t"), fn("fileList"), fn("undoNote"),
        f"process.stdout.write(JSON.stringify({json.dumps(cases)}.map(undoNote)));"]), encoding="utf-8")
    out = subprocess.run([shutil.which("node"), str(script)], capture_output=True, text=True, encoding="utf-8",
                         check=True, stdin=subprocess.DEVNULL).stdout
    part, whole, bad, none = json.loads(out)
    assert "Partly undone NOON" in part and "(9)" in part and "<img" not in part and "&lt;img" in part
    assert "r<1>" not in part and "ccx undo r&lt;1&gt;" in part and "8 more" in part
    assert "Not put back" in part and "(2)" in part and "added to git after it ended" in part and "(3)" in part
    assert part.count("&lt;img") == 4
    assert "Undone NOON: the files this run changed were put back in the folder it worked in" in whole and "Partly" not in whole
    assert "undone.json" in bad and "r<1>" not in bad and "put back" not in bad
    assert none == ""


def test_a_done_undo_that_had_to_leave_something_is_no_failure(env, monkeypatch):
    import subprocess
    repo, p, run_dir = env

    def answers(said, code):
        monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, code, json.dumps(said), ""))
        return ui.execute(p, ["ccx", "undo", RID, "--apply"], False)
    got = answers({"applied": True, "cannot_undo": "no copy of .env", "left_ignored": ["x.log"]}, 2)
    assert got["ok"] and got["left"] == "no copy of .env x.log"
    assert not answers({"applied": False, "refused": "changed since", "left_ignored": ["x.log"]}, 2)["ok"]
    assert answers({"applied": True}, 0).get("left") is None
