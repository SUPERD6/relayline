"""#2250. Local Git and a private hub. A preview never starts a check or an agent."""
import json
import shlex
import shutil
import subprocess
from pathlib import Path

import pytest

from ccx import cli, firstchange, holds, projects
from ccx.config import paths
from ccx.two_repos import preflight


def git(repo, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                           "-c", "maintenance.auto=false", "-c", "gc.auto=0", *args],
                          cwd=repo, check=True, capture_output=True, encoding="utf-8").stdout.strip()


def init(repo):
    repo.mkdir(parents=True)
    git(repo, "init", "-q", "-b", "main")
    (repo / "order.txt").write_text(repo.name, encoding="utf-8")
    git(repo, "add", "order.txt")
    git(repo, "commit", "-qm", "base")


@pytest.fixture
def repos(tmp_path):
    root = tmp_path.resolve() / "my projects"
    for name in ("api", "web", "other"):
        init(root / name)
    projects.save(paths(), projects.scan([str(root)]))
    return root


ARGS = ["projects", "pair", "Sync order field", "--repo", "api", "echo ran > api-check",
        "--repo", "web", "echo ran > web-check", "--budget", "2.5"]


def preview(capsys, *argv, code=0):
    assert cli.main(list(argv)) == code
    return json.loads(capsys.readouterr().out)


def test_pair_previews_two_checkouts_without_authorizing_either(repos, capsys, monkeypatch):
    (repos / "AGENTS.md").write_text("Ask for approval before changing files.", encoding="utf-8")
    (repos / "web" / "CLAUDE.md").write_text("Owner approval needed.", encoding="utf-8")
    (repos / "web" / ".ccx").mkdir()
    (repos / "web" / ".ccx" / "autonomy.toml").write_text('level = "L0"', encoding="utf-8")
    for name in ("api", "web"):
        firstchange.agree(repos / name)  # neither single-project permission covers the pair
    monkeypatch.setattr(cli, "_backup_first", lambda: pytest.fail("backed up the hub"))
    monkeypatch.setattr(cli, "_with_late_reviews", lambda *a: pytest.fail("started unrelated work"))

    def files():
        return {f: (f.stat().st_mtime_ns, f.read_bytes()) for base in (paths().hub, repos)
                for f in base.rglob("*") if f.is_file()}

    before = files()
    plan = preview(capsys, *ARGS)
    assert plan["delegated"] is False and plan["authorized"] is False
    assert plan["adapter_boundary"] == "unverified"
    assert plan["brief"] == "Sync order field" and plan["budget_usd"] == 2.5
    assert len(plan["plans"]) == 2 and plan["plan_id"]
    for name, level, side in zip(("api", "web"), ("L1", "L0"), plan["plans"]):
        assert side["project"] == name and Path(side["path"]) == repos / name
        assert side["branch"] == "main" and side["base_commit"] == git(repos / name, "rev-parse", "HEAD")
        assert side["check"] == f"echo ran > {name}-check" and side["check_result"] is None
        assert side["permission"]["level"] == level and side["permission"]["pair_approval"] == "required"
        assert side["worktree"] == "required"
    assert [len(s["approval_rules"]) for s in plan["plans"]] == [1, 2]
    assert preview(capsys, *ARGS, "--expect-plan", plan["plan_id"]) == plan
    assert files() == before


def test_recheck_binds_the_whole_request_and_both_versions(repos, capsys):
    plan = preview(capsys, *ARGS)
    expected = ["--expect-plan", plan["plan_id"]]
    for index, new in ((2, "Another task"), (5, "another check"), (7, "other"), (8, "new check"), (10, "3")):
        changed = ARGS.copy()
        changed[index] = new
        assert "--expect-plan" in preview(capsys, *changed, *expected, code=3)["error"]

    git(repos / "web", "branch", "-m", "renamed")  # same commit
    assert "--expect-plan" in preview(capsys, *ARGS, *expected, code=3)["error"]
    git(repos / "web", "branch", "-m", "main")
    git(repos / "api", "commit", "--allow-empty", "-qm", "new commit")  # same branch
    assert "--expect-plan" in preview(capsys, *ARGS, *expected, code=3)["error"]


def test_recheck_binds_rules_even_without_approval_keywords_and_the_project_level(repos, capsys):
    rules = repos / "web" / "AGENTS.md"
    rules.write_text("Only edit order.txt", encoding="utf-8")
    original = preview(capsys, *ARGS)
    rules.write_text("Only edit other.txt", encoding="utf-8")
    assert "--expect-plan" in preview(capsys, *ARGS, "--expect-plan", original["plan_id"], code=3)["error"]
    changed = preview(capsys, *ARGS)
    (repos / "api" / ".ccx").mkdir()
    (repos / "api" / ".ccx" / "autonomy.toml").write_text('level = "L0"', encoding="utf-8")
    assert "--expect-plan" in preview(capsys, *ARGS, "--expect-plan", changed["plan_id"], code=3)["error"]


def test_copied_checkout_at_same_path_is_not_the_one_previewed(repos, capsys):
    original = preview(capsys, *ARGS)
    old = repos / "old"
    (repos / "web").rename(old)
    shutil.copytree(old, repos / "web")
    assert "--expect-plan" in preview(capsys, *ARGS, "--expect-plan", original["plan_id"], code=3)["error"]


def test_no_guessing_or_falling_back_to_the_other_project(repos, capsys):
    catalog = projects.load(paths())
    web = next(e for e in catalog["projects"] if e["name"] == "web")
    web["aliases"] = ["client"]
    projects.save(paths(), catalog)
    for name in ("api", "API", "client", "fix web", str(repos / "other"), "unknown"):
        assert preview(capsys, *ARGS[:7], name, *ARGS[8:], code=3)["ok"] is False
    for changes in ({"path": str(repos / "other")}, {"path": "web"}, {"git": False},
                    {"rules": [str(repos / "other" / "CLAUDE.md")]}):
        projects.save(paths(), {**catalog, "projects": [{**e, **changes} if e is web else e
                                                        for e in catalog["projects"]]})
        assert preview(capsys, *ARGS, code=3)["ok"] is False
    projects.save(paths(), {**catalog, "projects": [*catalog["projects"], web]})
    assert preview(capsys, *ARGS, code=3)["ok"] is False
    projects.save(paths(), catalog)
    (repos / "web").rename(repos / "api" / "web")
    assert preview(capsys, *ARGS, code=3)["ok"] is False
    web["path"] = str(repos / "api" / "web")
    projects.save(paths(), catalog)
    assert "non-nested" in preview(capsys, *ARGS, code=3)["error"]


def test_reject_git_file_unborn_branch_detached_head_and_holds(repos, capsys):
    web = repos / "web"
    git(web, "checkout", "-q", "--detach")
    assert preview(capsys, *ARGS, code=3)["ok"] is False
    git(web, "symbolic-ref", "HEAD", "refs/heads/unborn")
    assert preview(capsys, *ARGS, code=3)["ok"] is False
    git(web, "symbolic-ref", "HEAD", "refs/heads/main")
    holds.hold("git", web, look_at=web / ".git" / "config", names=["config"], why="inspect settings")
    assert "inspect settings" in preview(capsys, *ARGS, code=3)["error"]
    (web / ".git").rename(web / "saved")
    (web / ".git").write_text(f"gitdir: {repos / 'api' / '.git'}\n", encoding="utf-8")
    assert "main checkout" in preview(capsys, *ARGS, code=3)["error"]


def test_remote_changes_and_two_clones_of_one_remote_are_refused(repos, capsys):
    git(repos / "web", "remote", "add", "origin", "https://example.invalid/api.git")
    assert "remote changed" in preview(capsys, *ARGS, code=3)["error"]
    git(repos / "api", "remote", "add", "origin", "git@example.invalid:api.git")
    projects.save(paths(), projects.scan([str(repos)]))
    assert "same remote" in preview(capsys, *ARGS, code=3)["error"]


@pytest.mark.parametrize("extra", ["origin", "another.remote"])
def test_fetch_only_remote_invalidates_a_single_remote_plan(repos, capsys, extra):
    web = repos / "web"
    git(web, "remote", "add", "upstream", "../tool.git")
    git(web, "config", "remote.pushDefault", "upstream")  # not a second remote
    projects.save(paths(), projects.scan([str(repos)]))
    plan = preview(capsys, *ARGS)

    git(web, "config", f"remote.{extra}.fetch", f"+refs/heads/*:refs/remotes/{extra}/*")
    assert set(git(web, "remote").splitlines()) == {"upstream", extra}
    assert "fetch URL" in preview(capsys, *ARGS, "--expect-plan", plan["plan_id"], code=3)["error"]
    projects.save(paths(), projects.scan([str(repos)]))
    assert "fetch URL" in preview(capsys, *ARGS, code=3)["error"]


@pytest.mark.parametrize("rest", ["", "\turl = ../secondary.git\n"], ids=["only", "first"])
def test_catalog_and_pair_use_the_url_on_the_section_line(repos, capsys, rest):
    web = repos / "web"
    url = "https://example.invalid/acme/tool.git"
    with (web / ".git" / "config").open("a", encoding="utf-8", newline="") as config:
        config.write(f'[remote "origin"] url = {url}\n{rest}')
    assert git(web, "remote", "get-url", "origin") == url
    git(repos / "other", "remote", "add", "origin", "git@example.invalid:acme/tool.git")
    catalog = projects.scan([str(repos)])
    entry = next(e for e in catalog["projects"] if e["name"] == "web")
    assert entry["remote"] == "example.invalid/acme/tool" and "tool" in entry["aliases"]
    projects.save(paths(), catalog)
    plan = preview(capsys, *ARGS)
    assert preview(capsys, *ARGS, "--expect-plan", plan["plan_id"]) == plan

    del entry["remote"]  # old catalogs need the same lookup for clone hints
    matches = {e["name"]: e for e in projects.where(catalog, "tool")["candidates"]}
    assert matches["web"]["same_repo_as"] == [str(repos / "other")]


def test_pair_binds_the_whole_local_path_after_a_space(repos, capsys):
    web = repos / "web"
    git(web, "remote", "add", "origin", "../shared repos/tool.git")
    projects.save(paths(), projects.scan([str(repos)]))
    plan = preview(capsys, *ARGS)
    assert preview(capsys, *ARGS, "--expect-plan", plan["plan_id"]) == plan

    git(web, "remote", "set-url", "origin", "../shared repos/other.git")
    assert "remote changed" in preview(capsys, *ARGS, "--expect-plan", plan["plan_id"], code=3)["error"]
    projects.save(paths(), projects.scan([str(repos)]))
    assert "--expect-plan" in preview(capsys, *ARGS, "--expect-plan", plan["plan_id"], code=3)["error"]


def test_catalog_reads_literal_local_urls_like_git(repos, capsys):
    web = repos / "web"
    config = web / ".git" / "config"
    initial = config.read_text(encoding="utf-8") + '[remote "origin"]\n\turl = '
    for value, target in (
        ("../shared   repos/tool.git  \t", "../shared   repos/tool.git"),
        ("../shared repos/tool.git  # note", "../shared repos/tool.git"),
        ("../shared repos/tool.git;note", "../shared repos/tool.git"),
        ('"../shared #1;repos/tool.git" ; note', "../shared #1;repos/tool.git"),
        (r"D:\\shared repos\\tool.git", r"D:\shared repos\tool.git"),
    ):
        config.write_text(initial + value + "\n", encoding="utf-8", newline="")
        assert git(web, "remote", "get-url", "origin") == target
        catalog = projects.scan([str(repos)])
        entry = next(e for e in catalog["projects"] if e["name"] == "web")
        assert "tool" in entry["aliases"]
        assert entry["remote"] == target.replace("\\", "/").lower().removesuffix(".git")
        projects.save(paths(), catalog)
        preview(capsys, *ARGS)

    # Git joins pieces of a value. The catalog must not guess at a partial address.
    config.write_text(initial + '../sha"re#d" repos/tool.git\n', encoding="utf-8", newline="")
    assert git(web, "remote", "get-url", "origin") == "../share#d repos/tool.git"
    catalog = projects.scan([str(repos)])
    assert not next(e for e in catalog["projects"] if e["name"] == "web")["remote"]
    projects.save(paths(), catalog)
    assert "remote changed" in preview(capsys, *ARGS, code=3)["error"]


def test_pair_binds_the_fetch_url_even_after_a_pushurl(repos, capsys):
    config = repos / "web" / ".git" / "config"
    initial = config.read_text(encoding="utf-8")

    def set_fetch(to):
        config.write_text(initial + '[remote "origin"]\n\tpushurl = ../push.git\n'
                          f'\turl = ../{to}.git\n\tURL = ../secondary.git\n', encoding="utf-8")

    set_fetch("first")
    projects.save(paths(), projects.scan([str(repos)]))
    plan = preview(capsys, *ARGS)
    set_fetch("second")
    assert preview(capsys, *ARGS, "--expect-plan", plan["plan_id"], code=3)["ok"] is False
    # Even after a rescan the previous plan cannot describe this new target.
    projects.save(paths(), projects.scan([str(repos)]))
    assert "--expect-plan" in preview(capsys, *ARGS, "--expect-plan", plan["plan_id"], code=3)["error"]
    initial += "# " + "x" * 21000 + "\n"  # beyond the ordinary summary reader's 20k characters
    set_fetch("SECOND")                  # same display key, different raw path
    projects.save(paths(), projects.scan([str(repos)]))
    long_plan = preview(capsys, *ARGS)
    set_fetch("second")
    assert "--expect-plan" in preview(capsys, *ARGS, "--expect-plan", long_plan["plan_id"], code=3)["error"]


def test_pair_rejects_indirect_or_reset_fetch_addresses(repos, capsys):
    config = repos / "web" / ".git" / "config"
    initial = config.read_text(encoding="utf-8") + '[remote "origin"]\n\turl = ../local.git\n'
    for extra in ('\turl =\n', '[include]\n\tpath = another-config\n',
                  '[url "../elsewhere/"]\n\tinsteadOf = ../local\n'):
        config.write_text(initial + extra, encoding="utf-8")
        projects.save(paths(), projects.scan([str(repos)]))
        assert preview(capsys, *ARGS, code=3)["ok"] is False


def test_a_broken_checkout_never_probes_the_repository_above(repos, capsys, monkeypatch):
    git(repos, "init", "-q", "-b", "parent")
    git(repos, "commit", "--allow-empty", "-qm", "parent")
    head = repos / "web" / ".git" / "HEAD"
    head.rename(head.with_name("saved-head"))
    run, discovered = subprocess.run, []

    def record(argv, *args, **kwargs):
        # Also try losing HEAD after validation, just as Git starts.
        if "rev-parse" in argv and str(repos / "web") in argv and head.exists():
            head.rename(head.with_name("saved-head"))
        result = run(argv, *args, **kwargs)
        if "rev-parse" in argv and "--show-toplevel" in argv and result.returncode == 0:
            discovered.append(Path(result.stdout.decode("utf-8").splitlines()[0]))
        return result

    monkeypatch.setattr(subprocess, "run", record)
    assert preview(capsys, *ARGS, code=3)["ok"] is False
    assert repos not in discovered
    head.with_name("saved-head").rename(head)
    assert preview(capsys, *ARGS, code=3)["ok"] is False
    assert not head.exists() and repos not in discovered


def test_git_environment_cannot_redirect_the_preview_or_write_a_trace(repos, capsys, monkeypatch):
    original = preview(capsys, *ARGS)
    monkeypatch.setenv("GIT_DIR", str(repos / "other" / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(repos / "other"))
    monkeypatch.setenv("GIT_TRACE", str(repos / "trace"))
    assert preview(capsys, *ARGS) == original
    assert not (repos / "trace").exists()


def test_wrong_project_is_rejected_before_reading_its_settings(repos, capsys, monkeypatch):
    # Same folder name outside the scanned tree. It must not be visited even to compare its remote.
    outside = repos.parent / "web"
    (repos / "other").rename(outside)
    cat = projects.load(paths())
    next(e for e in cat["projects"] if e["name"] == "web")["path"] = str(outside)
    projects.save(paths(), cat)
    read = projects.local_fetch_identity

    def checked(root, env):
        assert root != outside
        return read(root, env)

    monkeypatch.setattr(projects, "local_fetch_identity", checked)
    assert "scan roots" in preview(capsys, *ARGS, code=3)["error"]


def test_invalid_pair_input_is_rejected_before_lookup(monkeypatch):
    def unexpected(*args):
        pytest.fail("invalid input reached catalog lookup")
    monkeypatch.setattr(projects, "look", unexpected)
    sides = [("api", "pytest"), ("web", "npm test")]
    for bad in ([], sides[:1], [*sides, sides[0]], ["ab", "cd"], [sides[0], ("web",)],
                [("", "x"), sides[1]], [sides[0], ("web", "  ")], [sides[0], ("web", "a\nb")],
                [sides[0], ("web", "\0")], [sides[0], ("web", "# skip")]):
        with pytest.raises(ValueError):
            preflight(paths(), bad, brief="sync", budget_usd=1)
    for bad in (None, True, "2", 0, -1, 10**400, float("inf"), float("nan")):
        with pytest.raises(ValueError):
            preflight(paths(), sides, brief="sync", budget_usd=bad)
    with pytest.raises(ValueError):
        preflight(paths(), sides, brief="  ", budget_usd=1)


def test_pair_never_accepts_a_single_run_grant_or_duplicate_options(capsys):
    for arg in (["--approved"], ["--grant", "id"], ["--rules-ok"], ["--apply"]):
        with pytest.raises(SystemExit) as refusal:
            cli.parse([*ARGS, *arg])
        assert refusal.value.code == 2
    for arg in (["--budget", "3"], ["--expect-plan", "first", "--expect-plan", "last"]):
        assert preview(capsys, *ARGS, *arg, code=3)["ok"] is False


def test_documented_pair_commands(repos, capsys):
    docs = Path(__file__).resolve().parents[1] / "docs"
    for name in ("install.md", "install.zh.md"):
        lines = (docs / name).read_text(encoding="utf-8").splitlines()
        example = next(line for line in lines if line.startswith("ccx projects pair "))
        plan = preview(capsys, *shlex.split(example)[1:])
        assert plan["budget_usd"] == 2.5
        assert [(s["project"], s["check"]) for s in plan["plans"]] == [
            ("api", "python -m pytest"), ("web", "npm test")]
