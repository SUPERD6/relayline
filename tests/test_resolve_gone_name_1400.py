"""#1400: when the folder of the project named exactly is gone and another project has that name as an alias,
`resolve` refuses as `find` does (the person says which); it does not fall back to the fuzzy search and pick the
alias. Fake folders and the fake CLIs only."""
import json
import os

import pytest

from ccx import projects
from ccx.config import paths

from test_projects import git_repo, run_env, run_raw


def _catalog_with_gone_name(tmp_path):
    root = tmp_path / "ws"
    git_repo(root / "live-one", remote=None)
    cat = projects.scan([str(root)])
    cat["projects"][0]["aliases"].append("old-name")
    cat["projects"].append(dict(cat["projects"][0], name="old-name", aliases=["old-name"],
                                path=str(tmp_path / "gone" / "old-name")))
    return root, cat


def test_resolve_refuses_an_alias_for_a_gone_project_of_that_exact_name(tmp_path):
    root, cat = _catalog_with_gone_name(tmp_path)
    assert projects.find(cat, "old-name") is None                   # as before
    with pytest.raises(ValueError) as e:
        projects.resolve(cat, "old-name")
    msg = str(e.value)
    assert "old-name" in msg and "live-one" in msg                  # names both, the person says which
    assert projects.resolve(cat, "live-one")["path"] == str(root / "live-one")     # the live name still works


def test_run_project_with_that_name_starts_nothing(tmp_path):
    root, cat = _catalog_with_gone_name(tmp_path)
    projects.save(paths(), cat)
    env = run_env(tmp_path)
    r = run_raw(env, "run", "--from", "claude", "--to", "codex", "--tier", "T1", "--project", "old-name",
                "--approved", "--review", "off", "x")
    assert r.returncode != 0, r.stdout + r.stderr
    assert "old-name" in r.stdout
    assert not (tmp_path / "calls.jsonl").exists()                  # the fake CLI was never called


def test_a_sentence_with_that_name_is_refused_too(tmp_path):
    root, cat = _catalog_with_gone_name(tmp_path)
    for words in ("old-name please", "fix the OLD-NAME project"):
        with pytest.raises(ValueError) as e:
            projects.resolve(cat, words)
        assert "old-name" in str(e.value) and "live-one" in str(e.value), words
    assert projects.resolve(cat, "fix the live-one project")["path"] == str(root / "live-one")


def test_a_sentence_with_an_alias_nobody_lost_still_resolves(tmp_path):
    root, cat = _catalog_with_gone_name(tmp_path)
    cat["projects"][0]["aliases"].append("nickname")
    assert projects.resolve(cat, "fix the nickname project")["path"] == str(root / "live-one")


def test_the_refusal_gives_the_folder_that_is_gone(tmp_path):
    root, cat = _catalog_with_gone_name(tmp_path)
    with pytest.raises(ValueError) as e:
        projects.resolve(cat, "old-name")
    assert str(tmp_path / "gone" / "old-name") in str(e.value)
