"""#1415 step 2: the Rust workspace under rs/ and what CI must check about it. Nothing in ccx uses it yet.

The tests that build need a working cargo and skip without one; CCX_TEST_REQUIRE_CARGO=1 (the `rust` CI job) turns the
skip into a failure. The other CI jobs skip them too: their runners carry whatever Rust is newest, and its new lints
must not turn the Python matrix red. They build into a temp folder, so a checkout stays clean."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
RS = ROOT / "rs"
WORKFLOW = (ROOT / ".github" / "workflows" / "test.yml").read_text(encoding="utf-8")


def _cargo() -> str | None:
    exe = shutil.which("cargo")
    if not exe:
        return None
    try:                                    # a rustup shim without a toolchain is there but does not work
        ok = subprocess.run([exe, "--version"], capture_output=True, timeout=60).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        ok = False
    return exe if ok else None


@pytest.fixture(scope="module")
def cargo(tmp_path_factory):
    required = os.environ.get("CCX_TEST_REQUIRE_CARGO") == "1"
    if os.environ.get("CI") and not required:
        pytest.skip("built in the `rust` job, with its pinned toolchain")
    exe = _cargo()
    if not exe:
        if required:
            pytest.fail("no working cargo, and this job must have one")
        pytest.skip("no working cargo")
    env = {**os.environ, "CARGO_TARGET_DIR": str(tmp_path_factory.mktemp("target")), "CARGO_TERM_COLOR": "never"}

    def run(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run([exe, *args], cwd=RS, env=env, capture_output=True, text=True, encoding="utf-8",
                              timeout=600)
    run.target = Path(env["CARGO_TARGET_DIR"])
    return run


def _job(name: str) -> str:
    """The text of one job in test.yml (from its key to the next key on the same level)."""
    m = re.search(rf"^  {re.escape(name)}:\n(.*?)(?=^  [\w-]+:\n|\Z)", WORKFLOW, re.M | re.S)
    assert m, f"no job {name} in test.yml"
    return m.group(1)


def test_workspace_rules():
    ws = tomllib.loads((RS / "Cargo.toml").read_text(encoding="utf-8"))["workspace"]
    assert ws["lints"]["rust"]["unsafe_code"] in ("deny", "forbid")
    assert (RS / "Cargo.lock").is_file() and (RS / "deny.toml").is_file()
    for member in ws["members"]:
        pkg = tomllib.loads((RS / member / "Cargo.toml").read_text(encoding="utf-8"))
        assert pkg["lints"] == {"workspace": True}, member
        assert pkg["package"]["publish"] is False, f"{member}: never published from here"
        assert pkg["package"].get("license") == "MIT" or pkg["package"]["license"] == {"workspace": True}


def test_ci_runs_every_check_on_three_systems():
    job = _job("rust")
    for os_name, python in (("ubuntu-latest", "3.14"), ("windows-latest", "3.11"), ("macos-latest", "3.13")):
        assert f'- {{os: {os_name}, python: "{python}"}}' in job
    for need in (r"rustup toolchain install 1\.100\.1 .*--component rustfmt,clippy .*--override",
                 r"cargo fmt --all --check", r"cargo clippy --workspace --all-targets --locked -- -D warnings",
                 r"cargo test --workspace --locked", r"cargo build --workspace --release --locked",
                 r"python -m pytest -q tests/test_rust_workspace_1415\.py tests/test_rust_fold_1415\.py"):
        assert re.search(rf"^      - run: {need}$", job, re.M), need
    assert 'CCX_TEST_REQUIRE_CARGO: "1"' in job
    assert re.search(r"uses: EmbarkStudios/cargo-deny-action@[0-9a-f]{40} ", job) and 'rust-version: "1.100.1"' in job
    assert "continue-on-error" not in job and "||" not in job, "a failed step fails the job"


# The two shell steps are run as they stand in the workflow, with the ${{ }} parts filled in and a stand-in `gh`.
def _bash() -> str:
    exe = shutil.which("bash")
    if os.name == "nt":                     # System32's bash is WSL: another system, maybe none
        git = shutil.which("git")
        near = [p / "bin" / "bash.exe" for p in Path(git).resolve().parents] if git else []
        exe = next((str(p) for p in near if p.is_file()), None)
    if not exe:
        assert not os.environ.get("CI"), "every CI runner has a bash"
        pytest.skip("no bash")
    return exe


def _step(job: str, values: dict[str, str]) -> str:
    """The job's only `run: |` script, as GitHub hands it to bash."""
    body = _job(job).split("run: |\n")
    assert len(body) == 2, job
    lines = []
    for x in body[1].splitlines():
        if x.strip() and not x.startswith(" " * 10):
            break
        lines.append(x[10:])
    return re.sub(r"\$\{\{ (.*?) \}\}", lambda m: values[m.group(1)], "\n".join(lines))


def _run(script: str, cwd: Path, **env) -> int:
    f = cwd / "step.sh"
    f.write_text(script, encoding="utf-8", newline="\n")
    return subprocess.run([_bash(), "--noprofile", "--norc", "-eo", "pipefail", f.name], cwd=cwd,
                          env={**os.environ, **env}, capture_output=True, timeout=60).returncode


def _plan(tmp_path, listing: list[str] | None, changed: int | None = None, event="pull_request",
          before="") -> dict[str, str]:
    """What the plan step decides for this answer of `gh api .../files` (None: the call fails)."""
    script = _step("plan", {"github.event_name": event, "github.repository": "o/r",
                            "github.event.pull_request.number": "1",
                            "github.event.pull_request.changed_files": str(len(listing or ()) if changed is None
                                                                           else changed)})
    assert "gh api " in script
    (tmp_path / "listing").write_text("".join(x + "\n" for x in listing or ()), encoding="utf-8", newline="\n")
    # the stand-in answers only the query that asks for both names, one file a line
    want = '.[] | [.filename, .previous_filename // ""] | @tsv'
    gh = (f"gh() {{ [ \"$*\" = 'api repos/o/r/pulls/1/files --paginate --jq {want}' ] || {{ echo wrong query; exit 9; }}; "
          + ("return 1" if listing is None else "cat listing") + "; }\n")
    (tmp_path / "out").write_text("", encoding="utf-8")
    assert _run(before + gh + script, tmp_path, GITHUB_OUTPUT="out") == 0
    return dict(x.split("=", 1) for x in (tmp_path / "out").read_text(encoding="utf-8").splitlines())


@pytest.mark.parametrize("listing, changed, rust, guard", [
    (["docs/x.md\t", "ccx/usage_notes.py\t"], None, "false", "false"),
    (["ccx/usage.py\t"], None, "true", "false"),                            # the rules the Rust reader repeats
    (["docs/x.md\t", "rs/Cargo.lock\t"], None, "true", "false"),
    (["old/lib.rs\trs/ccx-rollouts/src/lib.rs"], None, "true", "false"),      # moved away
    (["ccx/other.py\tccx/readguard.py"], None, "false", "true"),
    (["docs/rs/x.md\t", "ccx/rs/x.py\tdocs/y.md"], None, "false", "false"),
    ([".github/workflows/test.yml\t"], None, "true", "true"),
    (["docs/x.md\t"], 3001, "true", "true"),                                # cut off
    (["docs/a\\nb.md\t"], 2, "true", "true"),                                # an odd name does not make up for a lost one
    (["docs/x.md\t"], "", "true", "true"),                                  # no number to compare with
    ([], 4, "true", "true"),
    ([], 0, "true", "true"),
    (None, 4, "true", "true"),
])
def test_plan_runs_rust_whenever_it_might_be_touched(tmp_path, listing, changed, rust, guard):
    out = _plan(tmp_path, listing, changed)
    assert (out["rust"], out["readguard"]) == (rust, guard)


def test_plan_runs_rust_when_the_search_itself_fails(tmp_path):
    """grep answers 1 for "not there" and 2 for an error; only the first means the job is not needed."""
    broken = 'grep() { case "$*" in *-E*) return 2;; esac; command grep "$@"; }\n'
    assert _plan(tmp_path, ["docs/x.md\t"], before=broken)["rust"] == "true"


def test_plan_runs_rust_on_main(tmp_path):
    assert _plan(tmp_path, None, event="push")["rust"] == "true"


@pytest.mark.parametrize("event, asked, result, passes", [
    ("pull_request", "true", "success", True), ("pull_request", "true", "skipped", False),
    ("pull_request", "true", "failure", False), ("pull_request", "true", "cancelled", False),
    ("pull_request", "false", "skipped", True), ("pull_request", "false", "failure", False),
    ("pull_request", "", "skipped", False), ("push", "true", "success", True), ("push", "false", "skipped", False),
])
def test_ci_ok_needs_rust_when_it_was_asked_for(tmp_path, event, asked, result, passes):
    ok = _job("ci-ok")
    needs = re.search(r"needs: \[([^\]]*)\]", ok).group(1).split(", ")
    assert "rust" in needs and "if: always()" in ok
    values = {f"needs.{j}.result": "success" for j in needs}
    values |= {"needs.rust.result": result, "needs.plan.outputs.rust": asked, "github.event_name": event,
               "needs.plan.outputs.readguard": "true"}
    assert (_run(_step("ci-ok", values), tmp_path) == 0) is passes


@pytest.mark.parametrize("event, asked, result, passes", [
    ("pull_request", "true", "success", True), ("pull_request", "true", "skipped", False),
    ("pull_request", "false", "skipped", True), ("pull_request", "false", "success", True),
    ("pull_request", "false", "failure", False), ("pull_request", "false", "cancelled", False),
    ("pull_request", "", "skipped", False), ("pull_request", "unknown", "skipped", False),
    ("push", "false", "skipped", True), ("workflow_dispatch", "false", "skipped", True),
])
def test_ci_ok_requires_an_explicit_plan_to_skip_readguard(tmp_path, event, asked, result, passes):
    needs = re.search(r"needs: \[([^\]]*)\]", _job("ci-ok")).group(1).split(", ")
    assert "readguard-exec" in needs
    values = {f"needs.{j}.result": "success" for j in needs}
    values |= {"needs.readguard-exec.result": result, "needs.plan.outputs.readguard": asked,
               "needs.plan.outputs.rust": "true", "github.event_name": event}
    assert (_run(_step("ci-ok", values), tmp_path) == 0) is passes


def test_ci_ok_still_needs_every_other_job(tmp_path):
    needs = re.search(r"needs: \[([^\]]*)\]", _job("ci-ok")).group(1).split(", ")
    for bad in set(needs) - {"rust"}:
        values = {f"needs.{j}.result": "success" for j in needs}
        values |= {f"needs.{bad}.result": "failure", "needs.plan.outputs.rust": "true",
                   "needs.plan.outputs.readguard": "true", "github.event_name": "pull_request"}
        assert _run(_step("ci-ok", values), tmp_path) != 0, bad


def test_agents_file_names_the_rust_part():
    text = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert "`rs/`" in text and "cargo build" in text


def test_the_wheel_does_not_change():
    """Step 2 adds no Rust to the Python package: that is step 3, behind its own checks."""
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert project["build-system"]["build-backend"] == "setuptools.build_meta"
    said = json.dumps([project["build-system"], project["tool"]["setuptools"]])
    assert not re.search(r"rust|maturin|cargo|\brs\b|ccx-rollouts", said), said
    manifest = ROOT / "MANIFEST.in"
    assert not manifest.exists() or not re.search(r"\brs\b", manifest.read_text(encoding="utf-8"))


def test_it_builds_and_is_clean(cargo):
    for args in (("fmt", "--all", "--check"),
                 ("clippy", "--workspace", "--all-targets", "--locked", "--", "-D", "warnings"),
                 ("test", "--workspace", "--locked"), ("build", "--workspace", "--locked")):
        r = cargo(*args)
        assert r.returncode == 0, f"cargo {' '.join(args)}\n{r.stdout[-3000:]}\n{r.stderr[-3000:]}"


def test_program_answers_about_itself(cargo, tmp_path):
    """`ccx-rollouts --about` prints one JSON line: name, version, protocol. Anything it does not know is an error on
    stderr with exit code 2 and nothing on stdout. It writes nothing."""
    assert cargo("build", "--workspace", "--locked").returncode == 0
    exe = next(p for p in (cargo.target / "debug").iterdir() if p.stem == "ccx-rollouts" and p.suffix in ("", ".exe"))

    work = tmp_path / "work"                # tmp_path itself holds the homes conftest makes
    work.mkdir()

    def go(*args):
        return subprocess.run([str(exe), *args], cwd=work, capture_output=True, timeout=30, stdin=subprocess.DEVNULL)
    r = go("--about")
    assert r.returncode == 0 and r.stderr == b"" and r.stdout.count(b"\n") == 1 and b"\r" not in r.stdout
    about = json.loads(r.stdout)
    assert about["name"] == "ccx-rollouts" and isinstance(about["protocol"], int) and re.match(r"\d+\.\d+", about["version"])
    for args in ((), ("--nonsense",), ("--about", "extra")):
        r = go(*args)
        assert r.returncode == 2 and r.stdout == b"" and r.stderr.strip(), args
    assert list(work.iterdir()) == []
