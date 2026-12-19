"""The parity harness (tests/parity) puts the same questions to two ccx executables and compares what can be seen from
outside: exit code, stdout, stderr, files written. These tests are about the harness itself: it must stay quiet when
both sides are the same program, and must notice each kind of difference, also when a volatile field is involved."""
from __future__ import annotations

import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PARITY = ROOT / "tests" / "parity"
CCX = [sys.executable, "-X", "utf8", str(ROOT / "ccx.py")]

sys.path.insert(0, str(ROOT / "tests"))
harness = pytest.importorskip("parity.harness") if PARITY.exists() else None

WRAPPER = '''
import os, re, subprocess, sys
from pathlib import Path
r = subprocess.run({ccx!r} + sys.argv[1:], stdin=sys.stdin.buffer, capture_output=True)
out, err, code = r.stdout, r.stderr, r.returncode
{body}
sys.stdout.buffer.write(out); sys.stderr.buffer.write(err); sys.stdout.flush(); sys.exit(code)
'''


def changed(tmp_path: Path, body: str) -> list[str]:
    """A ccx that behaves like the real one except for what `body` does to out / err / code."""
    f = tmp_path / "changed_ccx.py"
    f.write_text(WRAPPER.format(ccx=CCX, body=body), encoding="utf-8")
    return [sys.executable, "-X", "utf8", str(f)]


def case(name: str):
    return next(c for c in harness.CASES if c.name == name)


def sections(tmp_path: Path, name: str, body: str) -> set[str]:
    a = harness.run_case(CCX, case(name), tmp_path / "a")
    b = harness.run_case(changed(tmp_path, body), case(name), tmp_path / "b")
    return {d.section for d in harness.diff(a, b)}


def test_harness_exists():
    assert (PARITY / "harness.py").is_file() and (PARITY / "coverage.json").is_file()


def test_every_command_is_classified():
    """coverage.json names every command path of the parser, no more and no fewer; each says how it can be compared."""
    from test_cli_surface import _surface
    cov = json.loads((PARITY / "coverage.json").read_text(encoding="utf-8"))
    paths = {p for p in _surface() if p}
    assert set(cov) == paths
    names = {c.name for c in harness.CASES}
    for path, row in cov.items():
        assert row["class"] in ("blackbox", "mixed", "internal"), path
        assert set(row["cases"]) <= names, path
        assert row["cases"] or row["why"].strip(), f"{path}: no case and no reason"
    used = {n for row in cov.values() for n in row["cases"]}
    assert used == names, "every case belongs to at least one command"


def test_same_program_shows_no_difference(tmp_path):
    def one(c):
        a = harness.run_case(CCX, c, tmp_path / c.name / "a")
        b = harness.run_case(CCX, c, tmp_path / c.name / "b")
        return c.name, [str(d) for d in harness.diff(a, b)], harness.check_expected(c, a)
    with ThreadPoolExecutor(4) as ex:
        bad = [(n, d, e) for n, d, e in ex.map(one, harness.CASES) if d or e]
    assert bad == []


@pytest.mark.parametrize("body, section", [
    ("code = 7", "exit"),
    ("out += b'one more line\\n'", "stdout"),
    ("err += b'a new warning\\n'", "stderr"),
    ("Path(os.environ['CCX_HUB'], 'extra.txt').write_text('x')", "files"),
    ("Path(os.environ['CODEX_HOME'], 'extra.txt').write_text('x')", "files"),
    ("Path('extra-in-cwd.txt').write_text('x')", "files"),
])
def test_each_kind_of_difference_is_seen(tmp_path, body, section):
    assert sections(tmp_path, "mem-add", body) == {section}


def test_changed_memory_text_is_seen(tmp_path):
    """A state file that exists on both sides but says something else."""
    body = ("for f in Path(os.environ['CCX_HUB']).rglob('*'):\n"
            "    if f.is_file() and b'parity note' in f.read_bytes():\n"
            "        f.write_bytes(f.read_bytes().replace(b'parity note', b'parity nope'))")
    assert sections(tmp_path, "mem-add", body) == {"files"}


def test_a_volatile_field_may_change_its_value_only():
    """Times and ids are allowed to differ; being absent, or of another kind, is a difference."""
    def o(text):
        return harness.Outcome(exit=0, stdout=text, stderr="", files={})
    a = o('{"run_id": "20261219-130000-ab12", "ts": 1797685978.5, "status": "done"}\n')
    assert harness.diff(a, o('{"run_id": "20261219-130107-9f3c", "ts": 1797686012.1, "status": "done"}\n')) == []
    for other in ('{"run_id": "20261219-130107-9f3c", "status": "done"}\n',
                  '{"run_id": "20261219-130107-9f3c", "ts": null, "status": "done"}\n',
                  '{"run_id": "", "ts": 1797686012.1, "status": "done"}\n',
                  '{"run_id": "20261219-130107-9f3c", "ts": 1797686012.1, "status": "failed"}\n'):
        assert [d.section for d in harness.diff(a, o(other))] == ["stdout"], other


def test_the_same_wrong_answer_on_both_sides_is_still_wrong(tmp_path):
    """Safety rules and exit codes are checked against what is right, not only against the other side."""
    c = next(c for c in harness.CASES if c.safety)
    broken = changed(tmp_path, "code = 0; err = b''; out = b'{}\\n'")
    a = harness.run_case(broken, c, tmp_path / "a")
    b = harness.run_case(broken, c, tmp_path / "b")
    assert harness.diff(a, b) == [] and harness.check_expected(c, a)


def test_the_real_homes_are_never_used(tmp_path, monkeypatch):
    """Whatever the caller's environment says, a case runs in its own homes and without logins."""
    real = tmp_path / "real"
    for var in ("CCX_HUB", "CODEX_HOME", "CODEX_SQLITE_HOME", "CLAUDE_CONFIG_DIR", "DSH_HOME"):
        (real / var).mkdir(parents=True)
        monkeypatch.setenv(var, str(real / var))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "not-a-key")
    probe = tmp_path / "probe.py"
    probe.write_text("import json, os\nfrom pathlib import Path\n"
                     "print(json.dumps({k: v for k, v in os.environ.items()}))\nprint(Path.home())", encoding="utf-8")
    got = harness.run_case([sys.executable, "-X", "utf8", str(probe)], case("mem-add"), tmp_path / "a", raw=True)
    env = json.loads(got.stdout.splitlines()[0])
    assert "ANTHROPIC_API_KEY" not in env
    work = str((tmp_path / "a").resolve()).lower()
    for var in ("CCX_HUB", "CODEX_HOME", "CODEX_SQLITE_HOME", "CLAUDE_CONFIG_DIR", "DSH_HOME"):
        assert str(Path(env[var]).resolve()).lower().startswith(work), var
    assert str(Path(got.stdout.splitlines()[1]).resolve()).lower().startswith(work)
    assert not [p for p in real.rglob("*") if p.is_file()]


def test_command_line(tmp_path):
    """`python tests/parity/run.py --a EXE --b EXE [--case NAME]`: 0 when alike, 1 with the section named when not."""
    def go(b):
        return subprocess.run([sys.executable, "-X", "utf8", str(PARITY / "run.py"), "--a", json.dumps(CCX),
                               "--b", json.dumps(b), "--case", "mem-add"], capture_output=True, text=True,
                              encoding="utf-8", timeout=120)
    ok = go(CCX)
    assert ok.returncode == 0, ok.stdout + ok.stderr
    bad = go(changed(tmp_path, "code = 7"))
    assert bad.returncode == 1 and "mem-add" in bad.stdout and "exit" in bad.stdout
