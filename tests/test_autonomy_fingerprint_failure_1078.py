"""#1078: a content fingerprint that cannot be taken (no space for the throwaway index, a temp folder that cannot be
written) is a refusal like any other ("cannot tell whether the content changed"), not an exception out of
`ccx autonomy merge`. The same holds when the size of the change cannot be measured (`_numstat` fails): a refusal,
not an exception. Interrupts still get through. Fake CLIs only (none needed here), git in temp folders."""
import json
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_autonomy import L2, _git_identity, git, record_of, repo_with_run  # noqa: E402,F401

from ccx import automerge, autonomy, cli  # noqa: E402
from ccx.config import paths  # noqa: E402
import ccx.workspace as workspace  # noqa: E402


def stub_full_tree(monkeypatch, exc):
    calls = []

    def failing(cwd):
        calls.append(cwd)
        raise exc

    monkeypatch.setattr(workspace, "full_tree", failing)     # `_unverified` imports it from here at call time
    return calls


def test_a_fingerprint_that_cannot_be_taken_refuses_the_preview(tmp_path, monkeypatch):
    repo, run_id = repo_with_run(tmp_path)
    calls = stub_full_tree(monkeypatch, OSError("no space left on device"))
    out = automerge.merge(paths(), run_id, L2)
    assert calls, "the failure was not injected"
    assert out["can_merge"] is False and not out["merged"], out
    why = " ".join(out["why_not"])
    assert "cannot tell whether the content changed since the check" in why, out
    assert "no space left on device" in why, out            # says it was a read error, and which


def test_a_fingerprint_that_cannot_be_taken_does_not_commit_or_merge(tmp_path, monkeypatch):
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    before, tip = git(repo, "rev-parse", "HEAD"), git(wt, "rev-parse", "HEAD")
    stub_full_tree(monkeypatch, OSError("no space left on device"))
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert out["merged"] is False and out["can_merge"] is False and out["why_not"], out
    assert git(repo, "rev-parse", "HEAD") == before and git(wt, "rev-parse", "HEAD") == tip   # nothing committed
    assert "y2 = 2" not in (repo / "a.py").read_text(encoding="utf-8")


def test_the_second_look_before_the_commit_is_covered_too(tmp_path, monkeypatch):
    """The preview passes, the fingerprint fails only on the `--apply` re-check right before the commit."""
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    before, tip = git(repo, "rev-parse", "HEAD"), git(wt, "rev-parse", "HEAD")
    real, n = workspace.full_tree, []

    def second_fails(cwd):
        n.append(1)
        if len(n) > 1:
            raise OSError("temp folder is read-only")
        return real(cwd)

    monkeypatch.setattr(workspace, "full_tree", second_fails)
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert len(n) == 2, n
    assert not out["merged"] and not out["can_merge"] and "temp folder is read-only" in " ".join(out["why_not"]), out
    assert git(repo, "rev-parse", "HEAD") == before and git(wt, "rev-parse", "HEAD") == tip


@pytest.mark.parametrize("exc", [KeyboardInterrupt, SystemExit])
def test_interrupts_are_not_swallowed(tmp_path, monkeypatch, exc):
    repo, run_id = repo_with_run(tmp_path)
    stub_full_tree(monkeypatch, exc())
    with pytest.raises(exc):
        automerge.merge(paths(), run_id, L2)


def test_the_normal_path_is_unchanged(tmp_path):
    repo, run_id = repo_with_run(tmp_path)
    assert automerge.merge(paths(), run_id, L2)["can_merge"] is True
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert out["merged"] and "y2 = 2" in (repo / "a.py").read_text(encoding="utf-8")


def test_a_run_with_no_fingerprint_keeps_its_old_reason(tmp_path):
    repo, run_id = repo_with_run(tmp_path)
    rec = record_of(run_id)
    rec["checked_tree"] = None
    (paths().runs / run_id / "run.json").write_text(json.dumps(rec), encoding="utf-8")
    out = automerge.merge(paths(), run_id, L2)
    why = " ".join(out["why_not"])
    assert not out["can_merge"] and "cannot tell whether the content changed since the check" in why, out
    assert "read error" not in why


def unusable_temp(monkeypatch):
    """The temp folder cannot be made: what both `full_tree` (mkdtemp) and `_numstat` (TemporaryDirectory, which
    calls mkdtemp) really meet. Nothing of ccx is stubbed."""
    calls = []

    def broken(*a, **k):
        calls.append(1)
        raise OSError("temp folder is not writable")

    monkeypatch.setattr(tempfile, "mkdtemp", broken)
    return calls


@pytest.mark.parametrize("apply", [False, True])
def test_an_unusable_temp_folder_refuses_instead_of_raising(tmp_path, monkeypatch, apply):
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    before, tip = git(repo, "rev-parse", "HEAD"), git(wt, "rev-parse", "HEAD")
    calls = unusable_temp(monkeypatch)
    out = automerge.merge(paths(), run_id, L2, apply=apply)
    assert calls, "the failure was not injected"
    why = " ".join(out["why_not"])
    assert out["can_merge"] is False and out["merged"] is False, out
    assert "cannot tell whether the content changed" in why and "cannot measure the change" in why, out
    assert "nothing changed" not in why, out              # not the misleading reason
    assert out["lines"] == 0 and out["files"] == [], out   # nothing measured: the keys stay, empty
    assert git(repo, "rev-parse", "HEAD") == before and git(wt, "rev-parse", "HEAD") == tip


@pytest.mark.parametrize("apply", [False, True])
def test_a_change_that_cannot_be_measured_is_refused_even_when_the_fingerprint_is_fine(tmp_path, monkeypatch, apply):
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    before, tip = git(repo, "rev-parse", "HEAD"), git(wt, "rev-parse", "HEAD")

    def broken(w, base):
        raise OSError("no space left on device")

    monkeypatch.setattr(autonomy, "_numstat", broken)
    out = automerge.merge(paths(), run_id, L2, apply=apply)
    why = " ".join(out["why_not"])
    assert out["can_merge"] is False and out["merged"] is False, out
    assert "cannot measure the change" in why and "no space left on device" in why, out
    assert "cannot tell whether the content changed" not in why and "nothing changed" not in why, out
    assert git(repo, "rev-parse", "HEAD") == before and git(wt, "rev-parse", "HEAD") == tip


def test_an_interrupt_while_measuring_is_not_swallowed(tmp_path, monkeypatch):
    repo, run_id = repo_with_run(tmp_path)

    def interrupted(w, base):
        raise KeyboardInterrupt

    monkeypatch.setattr(autonomy, "_numstat", interrupted)
    with pytest.raises(KeyboardInterrupt):
        automerge.merge(paths(), run_id, L2)


def test_the_command_line_refuses_with_the_usual_exit_code_and_no_traceback(tmp_path, monkeypatch, capsys):
    repo, run_id = repo_with_run(tmp_path)
    monkeypatch.setattr(autonomy, "level_for", lambda *a, **k: L2)
    stub_full_tree(monkeypatch, OSError("no space left on device"))
    for extra in ([], ["--apply"]):
        code = cli.main(["autonomy", "merge", run_id, *extra])
        cap = capsys.readouterr()
        assert code == 2, (code, cap)                        # the code any other refusal has
        assert "Traceback" not in cap.err and "Traceback" not in cap.out, cap
        shown = json.loads(cap.out)
        assert shown["can_merge"] is False and shown["merged"] is False and shown["why_not"], shown
        assert "no space left on device" in " ".join(shown["why_not"]), shown
