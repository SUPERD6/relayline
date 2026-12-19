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
    for os_name in ("ubuntu-latest", "windows-latest", "macos-latest"):
        assert os_name in job or os_name in WORKFLOW.split("  rust:")[0], os_name
    for need in (r"cargo fmt .*--check", r"cargo clippy .*-D warnings", r"cargo test .*--locked|cargo test --locked",
                 r"cargo-deny|cargo deny"):
        assert re.search(need, job), need


def test_ci_ok_waits_for_rust():
    """The one required check must fail when the Rust job fails, and pass when it did not have to run."""
    ok = _job("ci-ok")
    assert re.search(r"needs: \[[^\]]*\brust\b[^\]]*\]", ok)
    assert '"${{ needs.rust.result }}" = success ] || [ "${{ needs.rust.result }}" = skipped ]' in ok


def test_agents_file_names_the_rust_part():
    text = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert "`rs/`" in text and "cargo build" in text


def test_the_wheel_does_not_change():
    """Step 2 adds no Rust to the Python package: that is step 3, behind its own checks."""
    build = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["build-system"]
    assert build["build-backend"] == "setuptools.build_meta"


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
