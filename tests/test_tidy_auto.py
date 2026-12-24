"""`tidy.auto` (docs/tidy.md): old files are put away by the worker a session start sets off, once a day per project, more
carefully than by hand, and only when it was turned on."""
import json
import os
import subprocess
import sys
import time
from unittest import mock

import pytest

from ccx import archive_worker, guardrails, project, tidy
from ccx.config import Paths, load_config
from test_guardrails_1500 import _write_handoff
from test_tidy import DAY, REPO, printed, proj, report, text  # noqa: F401 (proj is a fixture)

ON = {"tidy": {"auto": True, "keep_handoffs": 2, "keep_days": 30, "max_output_mb": 500}}


def handoffs(root, n: int, by="codex", to="claude", start=0) -> list:
    out = [_write_handoff(root, by, to, f"## Next\n- {i}\n", start + i + 1) for i in range(n)]
    seen = root / ".ccx" / "handoff.seen.json"
    had = json.loads(text(seen)) if seen.exists() else {}
    seen.write_text(json.dumps({**had, to: [*had.get(to, []), *(f.name for f in out)]}), encoding="utf-8")
    return out


def test_off_by_default_and_only_a_plain_true_turns_it_on(proj):  # noqa: F811
    root, p = proj
    a = report(root, "a.log")
    assert load_config(p)["tidy"]["auto"] is False
    for cfg in (load_config(p), {}, {"tidy": None}, {"tidy": {"auto": "false"}}, {"tidy": {"auto": 1}}):
        assert guardrails.tidy_now(p, root, cfg) is None
    assert a.exists() and not tidy.folder(root).exists()


def test_once_a_day_and_never_the_worktrees(proj):  # noqa: F811
    root, p = proj
    hs, a = handoffs(root, 25), report(root, "a.log")
    d = printed(p, root, "r-1")
    with mock.patch.object(guardrails, "_prune_worktrees", side_effect=AssertionError("worktrees")):
        out = guardrails.tidy_now(p, root, ON)
    assert (out["state"], out["handoffs"], out["reports"], out["runs"]) == ("done", 23, 1, 1), out
    assert not a.exists() and not (d / "events.0.log").exists() and [f.exists() for f in hs[-3:]] == [False, True, True]
    assert tidy.auto_last(root) == out
    b = report(root, "b.log")
    assert guardrails.tidy_now(p, root, ON) is None and b.exists()
    for at in (time.time() - DAY - 1, time.time() + 9 * DAY):          # a day later; a date that is wrong
        tidy.note_auto(root, {})
        (tidy.folder(root) / "auto.json").write_text(json.dumps({"at": at}), encoding="utf-8")
        assert guardrails.tidy_now(p, root, ON)["state"] == "done"
    assert not b.exists()


def test_few_handoffs_wait_until_there_are_more(proj):  # noqa: F811
    root, p = proj
    hs, a = handoffs(root, 21), report(root, "a.log")
    out = guardrails.tidy_now(p, root, ON)
    assert out["handoffs"] == 0 and all(f.exists() for f in hs) and not a.exists()


def test_the_newest_of_each_two_tools_stays(proj):  # noqa: F811
    root, p = proj
    old_pair = handoffs(root, 1, by="claude", to="codex")
    handoffs(root, 25, start=5)
    out = guardrails.tidy_now(p, root, ON)
    assert out["handoffs"] == 23 and old_pair[0].exists()
    kept = {k["name"]: k["reason"] for k in guardrails.prune_project(root, p, auto=True, keep_handoffs=2)["handoffs"]["kept"]}
    assert kept[old_pair[0].name] == "newest_of_pair"


def test_what_is_in_git_stays_and_so_does_all_when_git_does_not_say(tmp_path):
    root, p = tmp_path / "proj", Paths(tmp_path / "hub")
    root.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    project.init(root)
    hs, a, b = handoffs(root, 25), report(root, "a.log"), report(root, "b.log")
    subprocess.run(["git", "add", "-f", str(hs[0]), str(a)], cwd=root, check=True)
    with mock.patch.object(guardrails, "_tracked", return_value=None):
        out = guardrails.tidy_now(p, root, ON)
    assert (out["handoffs"], out["reports"]) == (0, 0) and b.exists()
    (tidy.folder(root) / "auto.json").unlink()
    out = guardrails.tidy_now(p, root, ON)
    assert (out["handoffs"], out["reports"]) == (22, 1) and hs[0].exists() and a.exists() and not b.exists()
    assert subprocess.run(["git", "status", "--porcelain"], cwd=root, capture_output=True, text=True).stdout.count(" D ") == 0


def test_a_failure_is_noted_and_not_tried_again_at_each_start(proj):  # noqa: F811
    root, p = proj
    with mock.patch.object(guardrails, "prune_project", side_effect=OSError("disk full")) as run:
        assert guardrails.tidy_now(p, root, ON)["error"] == "disk full"
        assert guardrails.tidy_now(p, root, ON) is None
        assert run.call_count == 1
    bad = {"tidy": {**ON["tidy"], "keep_days": "soon"}}
    (tidy.folder(root) / "auto.json").unlink()
    assert guardrails.tidy_now(p, root, bad)["state"] == "failed"


def test_not_in_a_folder_that_is_no_project(tmp_path):
    assert guardrails.tidy_now(Paths(tmp_path / "hub"), tmp_path, ON) is None
    assert not list(tmp_path.glob("**/archives"))


@pytest.mark.parametrize("on", [True, False])
def test_the_worker_of_a_session_start_does_it_for_the_folder_it_started_in(proj, on):  # noqa: F811
    root, p = proj
    a = report(root, "a.log")
    if on:
        p.user_tiers.parent.mkdir(parents=True, exist_ok=True)
        p.user_tiers.write_text("[tidy]\nauto = true\n", encoding="utf-8")
    with mock.patch.object(archive_worker.subprocess, "Popen") as start, mock.patch.object(archive_worker.threading, "Thread"), \
            mock.patch.dict(os.environ), mock.patch.object(archive_worker.os, "getcwd", return_value=str(root / ".ccx")):
        os.environ.pop("CCX_NO_START_ARCHIVE", None)
        assert archive_worker.schedule(p)
    r = subprocess.run(start.call_args.args[0], cwd=start.call_args.kwargs["cwd"], capture_output=True, text=True)
    assert r.returncode == 0 and r.stdout == r.stderr == ""
    assert a.exists() is not on and (tidy.auto_last(root) is not None) is on
    r = subprocess.run([sys.executable, str(REPO / "ccx.py"), "project", "prune", "--cwd", str(root), "--no-worktrees"],
                       capture_output=True, text=True, encoding="utf-8", env={**os.environ, "CCX_HUB": str(p.hub)})
    auto = json.loads(r.stdout)["auto"]
    assert auto["on"] is on and (auto["last"]["reports"] == 1 if on else "last" not in auto)
