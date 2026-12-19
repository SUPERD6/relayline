"""#1400: when the folder of the project named exactly is gone and another project has that name as an alias,
`resolve` refuses as `find` does (the person says which); it does not fall back to the fuzzy search and pick the
alias. Fake folders and the fake CLIs only."""
import json
import os

import pytest

from ccx import projects
from ccx.config import paths

from test_projects import git_repo, run_env, run_raw


def _catalog_with_gone_name(tmp_path, gone="old-name", live="live-one"):
    root = tmp_path / "ws"
    git_repo(root / live, remote=None)
    cat = projects.scan([str(root)])
    cat["projects"][0]["aliases"].append(gone)
    cat["projects"].append(dict(cat["projects"][0], name=gone, aliases=[gone],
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


@pytest.mark.parametrize("gone, words", [
    ("Old Widget", "fix the old  widget please"),       # a name of two words
    ("Old Widget", "改一下old widget项目"),               # Chinese right beside it
    ("old-name", "改old-name项目"),
    ("开发板", "开发板的问题"),                            # its first character is also a verb
    ("项目管理", "改一下项目管理"),                        # a filler word is part of the name
    ("桌宠v2", "改一下桌宠v2"),                           # both scripts in one name
    ("caf\u00e9", "fix the caf\u00e9 project"),
    ("X", "fix X project in live-one"),                 # too short for the search, still a name
    ("C++", "fix C++ in live-one"),
    ("old-name", "fix owner/old-name#42 in live-one"),
    ("猫", "请修复『猫』项目，参考 live-one"),            # one Chinese character can be a name
    ("v", "fix owner/v#42 using live-one as a reference"),
    ("猫", "修复猫#42，参考 live-one"),
    ("猫", "修猫项目，参考 live-one"),
    ("改", "fix 改 in live-one"),
    ("old-name", "fix src/old-name/index.py in live-one"),          # may be the folder that is gone
    ("old-name", "fix old-name in live-one"),           # both names are said: the person says which, on purpose
])
def test_the_name_is_seen_however_the_sentence_is_written(tmp_path, gone, words):
    root, cat = _catalog_with_gone_name(tmp_path, gone)
    assert projects.where(cat, words)["pick"] == "live-one"         # else it would be refused for another reason
    with pytest.raises(ValueError, match="is gone"):
        projects.resolve(cat, words)


@pytest.mark.parametrize("gone, live, words", [
    ("app", "live-app", "fix live-app"),                # only part of the live project's own name
    ("桌宠", "桌宠猫", "改一下桌宠猫"),
    ("old-name", "live-one", "fix old-name.md in live-one"),        # a file, not the project
    ("开发板", "live-one", "fix 开发板.py in live-one"),
    ("old-name", "live-one", "fix old-name.\u00e9t\u00e9 in live-one"),
    ("C", "live-one", "fix C++ in live-one"),
    ("C", "live-one", "fix C# in live-one"),
    ("C", "live-one", "fix C:\\src\\main.py in live-one"),
    ("改", "live-one", "改一下 live-one"),
    ("old", "live-one", "fix the old live-one"),        # a word the search leaves out
])
def test_part_of_another_word_is_not_the_name(tmp_path, gone, live, words):
    root, cat = _catalog_with_gone_name(tmp_path, gone, live)
    assert projects.resolve(cat, words)["path"] == str(root / live)


def test_a_name_inside_a_longer_one_counts_only_where_it_stands_alone(tmp_path):
    root, cat = _catalog_with_gone_name(tmp_path, "Widget", "Old Widget")
    assert projects.resolve(cat, "fix Old Widget")["path"] == str(root / "Old Widget")
    with pytest.raises(ValueError, match="is gone"):
        projects.resolve(cat, "fix Old Widget and Widget")


def test_the_refusal_names_every_project_that_has_the_alias(tmp_path):
    root = tmp_path / "ws"
    for n in ("live-one", "live-two"):
        git_repo(root / n, remote=None)
    cat = projects.scan([str(root)])
    for e in cat["projects"]:
        e["aliases"].append("old-name")
    cat["projects"].append(dict(cat["projects"][0], name="old-name", aliases=[], path=str(tmp_path / "gone" / "x")))
    with pytest.raises(ValueError, match="live-one.*live-two|live-two.*live-one"):
        projects.resolve(cat, "old-name")
