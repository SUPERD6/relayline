"""The short run `ccx demo` begins with (ccx/demo_story.py), and the README's picture of it."""
import os
import re
import shutil
import subprocess
import sys
import tempfile
from html import escape
from pathlib import Path
from types import SimpleNamespace

import pytest

from ccx import demo, demo_story
from ccx.commands import ui

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(not shutil.which("git"), reason="needs git")


def play(folder, **env):
    return subprocess.run([sys.executable, str(ROOT / "ccx" / "demo_story.py"), str(folder)], capture_output=True, text=True,
                          encoding="utf-8", stdin=subprocess.DEVNULL, timeout=120, cwd=folder.parent, env=os.environ | env)


def test_one_stops_half_way_the_other_finishes_and_the_check_passes(tmp_path):
    mine = {k: str(tmp_path / "mine" / k) for k in ("HOME", "USERPROFILE", "CCX_HUB", "CLAUDE_CONFIG_DIR", "CODEX_HOME")}
    r = play(tmp_path / "s", LC_ALL="en_US.UTF-8", **mine)
    assert r.returncode == 0, r.stderr
    assert not (tmp_path / "mine").exists()                              # nothing of the person's was made or changed
    said = [re.split(r"\s{2,}", x.strip(), maxsplit=1) for x in r.stdout.splitlines() if x.startswith("  ")]
    assert said == [
        ["you", "let Codex do this: Write slugify() in slug.py, with a test"],
        ["Codex", "wrote slug.py"], ["Codex", 'stops: "usage limit reached, try again at 18:00"'],
        ["ccx", "gives the job to Claude Code, with the task and what is there already"],
        ["Claude Code", "wrote test_slug.py"],
        ["ccx", "runs the check itself: python -m unittest -q test_slug: passed"]]
    assert "pretend AIs" in r.stdout and "the conversation you have open does not" in r.stdout
    # the check is a real one: it fails on what the first AI left
    project = tmp_path / "s" / "project"
    (project / "test_slug.py").unlink()
    assert subprocess.run([sys.executable, "-m", "unittest", "-q", "test_slug"], cwd=project, capture_output=True).returncode


def test_in_a_chinese_terminal_it_speaks_chinese(tmp_path):
    r = play(tmp_path / "s", LC_ALL="zh_CN.UTF-8")
    assert "把活交给 Claude Code" in r.stdout and "两家 AI 是假的" in r.stdout


def test_the_readmes_picture_shows_what_the_story_says():
    rec = {"quota_fallback": {"from": "codex", "to": "claude"}, "check": {"passed": True},
           "result": {"files_changed": ["test_slug.py"]}, "quota_stop": {"text": "usage limit reached, try again at 18:00 {"}}
    for lang, words in demo_story.WORDS.items():
        svg = (ROOT / "docs" / "assets" / ("takeover.svg" if lang == "en" else f"takeover-{lang}.svg")).read_text(encoding="utf-8")
        for _, what in demo_story.lines(rec, ["slug.py"], words):
            assert f">{escape(what, quote=False)}<" in svg, "run scripts/make_demo.py"


@pytest.mark.parametrize("how, plays", [({}, True), ({"page_only": True}, False), ({"export": "x.html"}, False)])
def test_ccx_demo_plays_it_before_the_page_and_leaves_no_folder(how, plays, monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    monkeypatch.setattr(demo, "build", lambda base: None)
    monkeypatch.setattr(ui, "_serve", lambda *a: 0)
    monkeypatch.setattr(os, "environ", os.environ.copy())
    assert ui.cmd_demo(SimpleNamespace(**{"export": None, "page_only": False, "dir": str(tmp_path / "d")} | how)) == 0
    err = capsys.readouterr().err
    assert (demo_story.CHECK in err, "broke off" in err) == (plays, False)
    assert not list(tmp_path.glob("ccx-story-*"))


def test_ctrl_c_ends_it_without_a_page_or_a_traceback(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    monkeypatch.setattr(ui, "_serve", lambda *a: pytest.fail("no page after Ctrl+C"))
    real = subprocess.Popen

    def pressed(argv, **kw):
        if started:                                                      # what ends it (taskkill on Windows) is the real one
            return real(argv, **kw)
        play = real([sys.executable, "-c", "import time; print('a', flush=True); time.sleep(60)"], **kw)

        def lines():
            yield "a\n"
            raise KeyboardInterrupt
        started.append(play)
        play.stdout.close()
        play.stdout = lines()
        return play
    started = []
    monkeypatch.setattr(subprocess, "Popen", pressed)
    assert ui.cmd_demo(SimpleNamespace(export=None, page_only=False, dir=None)) == 0
    assert "ccx demo: ended" in capsys.readouterr().err and started[0].poll() is not None
    assert not list(tmp_path.glob("ccx-*"))


def test_without_git_only_the_page_comes(monkeypatch, capsys):
    from ccx import runners
    monkeypatch.setattr(runners, "which", lambda name: None)
    assert ui._story() and "no git here" in capsys.readouterr().err
