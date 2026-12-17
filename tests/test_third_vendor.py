"""#1199 step 3: a made-up third tool is added the way CONTRIBUTING says (its adapter file, its name at the end of
config.DELEGATE_AGENTS, its columns in the tiers table) and nothing else: no line of the core changes. It then takes
work and reports its usage, reviews Codex's work when only the two are installed, is listed by `ccx agents` with
what it cannot do, and is used when a role names it.

The tool is ccx/agents/_template.py (name "example") on tests/fakes/fake_template.py. Each ccx runs in its own
process, started through BOOT: that is where the "one line" is added, before any ccx module reads the list. PATH holds
only python and git, so a real CLI on this machine is never found (CCX_NO_LOCATE is set by conftest)."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
FAKES = ROOT / "tests" / "fakes"

# The two steps of CONTRIBUTING that touch ccx itself, done from outside: the file (the template, registered under its
# NAME as `ccx/agents/example.py` would be) and the line (its name at the end of DELEGATE_AGENTS).
BOOT = """
import importlib.abc, importlib.util, os, sys
root = sys.argv.pop(1)
sys.path.insert(0, root)
class File(importlib.abc.MetaPathFinder):          # `import ccx.agents.example` loads the template's file
    def find_spec(self, name, path=None, target=None):
        if name == "ccx.agents.example":
            return importlib.util.spec_from_file_location(name, os.path.join(root, "ccx", "agents", "_template.py"))
sys.meta_path.insert(0, File())
import ccx.config as config
assert "ccx.agents" not in sys.modules, "the list was read before the new name was added"
config.DELEGATE_AGENTS = (*config.DELEGATE_AGENTS, "example")
from ccx.cli import main
sys.exit(main(sys.argv[1:]))
"""

# What config/tiers.toml would get (step 3): a model per tier and the read/write flags. In the person's own config
# here, so the shipped table is left as it is.
TIERS = "".join(f'[tiers.{t}]\nexample = {{ model = "ex-{t.lower()}", effort = "default" }}\n'
                for t in ("T1", "T2", "T3", "T4")) + \
    '[permissions.example]\nread = ["--read-only"]\nwrite = ["--write"]\n'


def _path_with_only_python_and_git() -> str:
    dirs = [str(Path(sys.executable).parent)]
    git = shutil.which("git")
    if git:
        dirs.append(str(Path(git).parent))
    return os.pathsep.join(dict.fromkeys(dirs))


@pytest.fixture
def box(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=work, check=True)
    subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "init"],
                   cwd=work, check=True)
    from ccx.config import paths
    tiers = paths().user_tiers                   # the hub's own tiers.toml, over the shipped one
    tiers.parent.mkdir(parents=True, exist_ok=True)
    tiers.write_text(TIERS, encoding="utf-8")
    env = {k: v for k, v in os.environ.items()
           if not (k.startswith("CCX_") and k.endswith("_BIN")) and not k.startswith(("CLAUDE_CODE", "CLAUDECODE"))
           and not (k.startswith("CODEX_") and k not in ("CODEX_HOME", "CODEX_SQLITE_HOME"))}
    env.update({"PATH": _path_with_only_python_and_git(), "FAKE_WRITE_CODEX": "a.py=x = 1\n", "CCX_AB_RATE": "0", "CCX_NO_QUOTA_PROBE": "1", "CCX_NO_BENCH_REFRESH": "1", "PYTHONUTF8": "1",
                "FAKE_LOG": str(tmp_path / "calls.jsonl")})

    class Box:
        root, log = tmp_path, tmp_path / "calls.jsonl"

        def ccx(self, *args, have=("example",), extra=None):
            fake = {"example": "fake_template.py"}
            e = {**env, **{f"CCX_{a.upper()}_BIN": str(FAKES / fake.get(a, f"fake_{a}.py")) for a in have},
                 **(extra or {})}
            r = subprocess.run([sys.executable, "-c", BOOT, str(ROOT), *args], cwd=work, env=e, capture_output=True,
                               text=True, encoding="utf-8", stdin=subprocess.DEVNULL, timeout=300)
            return r

        def json(self, *args, **kw):
            r = self.ccx(*args, **kw)
            try:
                return json.loads(r.stdout)
            except ValueError:
                raise AssertionError(f"rc={r.returncode}\nstdout:\n{r.stdout}\nstderr:\n{r.stderr}") from None

        def calls(self):
            if not self.log.exists():
                return []
            return [json.loads(x) for x in self.log.read_text(encoding="utf-8").splitlines() if x.strip()]
    return Box()


def test_it_takes_work_and_its_usage_is_on_the_receipt(box):
    out = box.json("run", "--to", "example", "--tier", "T2", "--review", "off", "--check", "python -c pass",
                   "add a line to notes.txt")
    calls = box.calls()
    assert [c["agent"] for c in calls] == ["example"], out
    assert "ex-t2" in calls[0]["argv"] and "--write" in calls[0]["argv"], calls       # its tier row, its write flags
    assert (out["agent"], out["status"]) == ("example", "done"), out
    assert (out["tokens"]["input"], out["tokens"]["cached"], out["tokens"]["output"]) == (1200, 800, 150), out


def test_it_reviews_codex_when_only_the_two_are_installed(box):
    out = box.json("run", "--from", "user", "--to", "codex", "--tier", "T2", "--review", "on", "--check",
                   "python -c pass", "add a line to notes.txt", have=("codex", "example"))
    calls = box.calls()
    assert [c["agent"] for c in calls] == ["codex", "example"], out
    assert "[ccx review" in calls[1]["prompt"] and "ex-t1" in calls[1]["argv"], calls[1]["argv"]   # its T1 reviews
    assert "example" in json.dumps(out.get("review")), out.get("review")


def test_agents_lists_it_and_what_it_cannot_do(box):
    rows = {r["agent"]: r for r in box.json("agents")["agents"]}
    ex = rows["example"]
    assert ex["installed"] is True and ex["support"] == "community" and ex["vendor"] == "example-vendor"
    assert ex["unavailable"] == ["lead", "quota"]


def test_auto_picks_it_only_when_no_tool_whose_quota_ccx_reads_is_installed(box):
    """The rule #1199 set for Gemini CLI holds for any new tool: `--to auto` uses it by itself only when Codex and
    Claude Code are both absent; next to Codex it is named with --to (or a role)."""
    alone = box.json("route", "implement parser")
    assert alone["quota_routing"]["candidates"] == ["example"], alone["quota_routing"]
    assert "only example installed" in alone["auto_note"]
    beside = box.json("route", "implement parser", have=("codex", "example"))
    assert beside["quota_routing"]["candidates"] == ["codex"], beside["quota_routing"]
    assert "--to example" in json.dumps(beside), beside.get("auto_note")


def test_doctor_does_not_fail_for_the_official_tools_it_does_not_need(box):
    r = box.ccx("doctor", have=("example",))
    rows = [x for x in r.stdout.splitlines() if " CLI" in x.split("  ")[0]]
    assert any(x.startswith("example CLI (optional)") and "example 1.4.0" in x for x in rows), r.stdout
    for official in ("claude", "codex"):
        row = [x for x in rows if x.startswith(f"{official} CLI")]
        assert row and "FAIL" not in row[0] and "not needed while example can take the work" in row[0], r.stdout
    assert "install the" not in r.stdout


def test_a_role_that_names_it_is_used(box):
    r = box.ccx("roles", "set", "build", "example:ex-t3:default")
    assert r.returncode == 0, r.stdout + r.stderr
    out = box.json("run", "--role", "build", "--review", "off", "--check", "python -c pass",
                   "add a line to notes.txt", have=("codex", "example"))
    calls = box.calls()
    assert [c["agent"] for c in calls] == ["example"], out
    assert "ex-t3" in calls[0]["argv"], calls
