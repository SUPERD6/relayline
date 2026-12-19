"""The parity harness (tests/parity) puts the same questions to two ccx executables and compares what can be seen from
outside: exit code, stdout, stderr, files written. These tests are about the harness itself: it must stay quiet when
both sides are the same program, and must notice each kind of difference, also when a volatile field is involved."""
from __future__ import annotations

import json
import subprocess
import sys
import time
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


# ---------------------------------------------------------------------------- found by the review of #1419
def _out(stdout="", files=None, code=0):
    return harness.Outcome(exit=code, stdout=stdout, stderr="", files=files or {})


def test_a_configured_number_of_seconds_is_not_a_measured_one():
    """Only what ccx measured may differ: where a duration stands counts, not just what the key is called."""
    for name in ("seconds", "startup_seconds", "check_seconds"):
        a, b = (_out(json.dumps({"timeout": {name: n}}) + "\n") for n in (5, 999))
        assert harness.diff(a, b), name
        a, b = (_out(files={"hub/ccx/settings.json": json.dumps({"timeout": {name: n}})}) for n in (5, 999))
        assert harness.diff(a, b), name


def test_a_generated_date_must_name_the_file_that_was_written():
    """The day may differ between the sides, but on each side the answer must point at the file that is there."""
    def o(day, said):
        return _out(json.dumps({"file": f"<x>/.ccx/inbox/{said}-message.md"}) + "\n",
                    {f"work/.ccx/inbox/{day}-message.md": "text\n"})
    assert harness.diff(o("2026-12-19", "2026-12-19"), o("2026-12-20", "2026-12-20")) == []
    assert harness.diff(o("2026-12-19", "2026-12-19"), o("2026-12-19", "2026-12-20"))

    def h(stamp, said):
        return _out(f".ccx/handoffs/{said}-claude-to-codex.md\n",
                    {f"work/.ccx/handoffs/{stamp}-claude-to-codex.md": "text\n"})
    assert harness.diff(h("2026-12-19T101112", "2026-12-19T101112"), h("2026-12-20T101112", "2026-12-20T101112")) == []
    assert harness.diff(h("2026-12-19T101112", "2026-12-19T101112"), h("2026-12-19T101112", "2026-12-19T101113"))


@pytest.mark.parametrize("name", [c.name for c in harness.CASES if c.safety] if harness else [])
def test_a_refusal_that_acted_anyway_is_wrong(tmp_path, name):
    """Saying no and doing it all the same: a new file in the project, or a changed one in the hub."""
    c = case(name)
    assert harness.check_expected(c, harness.run_case(CCX, c, tmp_path / "ok")) == []
    for n, body in enumerate(("Path('a.py').write_text('example')",
                              "[f.write_bytes(f.read_bytes() + b' ') for f in Path(os.environ['CCX_HUB']).rglob('*') "
                              "if f.is_file()] or Path(os.environ['CCX_HUB'], 'extra.json').write_text('{}')")):
        got = harness.run_case(changed(tmp_path, f"if {list(c.args)!r} == sys.argv[1:]: {body}"), c, tmp_path / str(n))
        assert harness.check_expected(c, got), body


def test_an_expected_value_is_compared_whole(tmp_path):
    """1.259 is not 1.25."""
    c = case("q-budget")
    good = harness.run_case(CCX, c, tmp_path / "a", raw=True)
    assert harness.check_expected(c, good) == []
    good.stdout = good.stdout.replace("1.25", "1.259")
    assert harness.check_expected(c, good)


def test_a_change_that_did_not_happen_is_seen(tmp_path):
    """Outcome.before holds the files as they were before the command under test. A command that changes a file, and on
    both sides only says so, is wrong: the case's own expectation must notice. Exceptions are named, with a reason."""
    def one(c):
        out = harness.run_case(CCX, c, tmp_path / c.name, raw=True)
        assert harness.check_expected(c, out) == [], c.name
        if out.files == out.before:
            return None
        out.files = out.before
        return None if harness.check_expected(c, out) else c.name
    with ThreadPoolExecutor(4) as ex:
        blind = {n for n in ex.map(one, harness.CASES) if n}
    assert blind == set(harness.STATE_NOT_CHECKED)
    assert all(why.strip() for why in harness.STATE_NOT_CHECKED.values()) and len(blind) <= 6


def _link(link: Path, target: Path) -> None:
    """A link to a folder that needs no rights: a junction on Windows."""
    if sys.platform == "win32":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)
    else:
        link.symlink_to(target, target_is_directory=True)


def test_links_are_compared_and_never_followed(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "private.txt").write_text("not for the report", encoding="utf-8")
    probe = tmp_path / "probe.py"
    probe.write_text("print('parity note')", encoding="utf-8")
    c = harness.Case("link", (), "", seed=lambda root: _link(root / "work" / "away", outside))
    got = harness.run_case([sys.executable, str(probe)], c, tmp_path / "a", raw=True)
    assert not any("private.txt" in k or (isinstance(v, str) and "not for the report" in v) for k, v in got.files.items())
    entry = next(v for k, v in got.files.items() if k.startswith("work/away"))
    f = harness.Case("file", (), "", seed=lambda root: (root / "work" / "away").write_text(str(entry), encoding="utf-8"))
    same_text = harness.run_case([sys.executable, str(probe)], f, tmp_path / "b", raw=True)
    assert harness.diff(got, same_text), "a file that holds the text of a link is not a link"


def test_a_folder_name_outside_ascii_makes_no_difference(tmp_path):
    for name in ("undo", "run"):
        a = harness.run_case(CCX, case(name), tmp_path / "\u4e2d\u6587 a" / name)
        b = harness.run_case(CCX, case(name), tmp_path / "b" / name)
        assert [str(d) for d in harness.diff(a, b)] == []


def test_a_timeout_ends_the_whole_tree(tmp_path, monkeypatch):
    """The child's own child holds the pipes and writes a file later: neither may outlive the timeout."""
    late = tmp_path / "late.txt"
    probe = tmp_path / "probe.py"
    inner = f"import time; time.sleep(8); open({str(late)!r}, 'w').write('x')"
    probe.write_text(f"import subprocess, sys, time\nsubprocess.Popen([sys.executable, '-c', {inner!r}])\ntime.sleep(60)",
                     encoding="utf-8")
    monkeypatch.setattr(harness, "TIMEOUT", 3)
    t = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        harness.run_case([sys.executable, str(probe)], case("mem-status"), tmp_path / "a")
    assert time.monotonic() - t < 8
    time.sleep(max(0, 11 - (time.monotonic() - t)))
    assert not late.exists()
