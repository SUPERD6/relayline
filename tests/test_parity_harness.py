"""The parity harness (tests/parity) puts the same questions to two ccx executables and compares what can be seen from
outside: exit code, stdout, stderr, files written. These tests are about the harness itself: it must stay quiet when
both sides are the same program, and must notice each kind of difference, also when a volatile field is involved."""
from __future__ import annotations

import dataclasses
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path, PurePosixPath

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


@pytest.fixture(scope="module")
def twice(tmp_path_factory):
    """Every case, run on two sides that are the same program."""
    top = tmp_path_factory.mktemp("cases")
    with ThreadPoolExecutor(4) as ex:
        return list(ex.map(lambda c: (c, *(harness.run_case(CCX, c, top / c.name / side) for side in "ab")), harness.CASES))


def test_same_program_shows_no_difference(twice):
    bad = [(c.name, [str(d) for d in harness.diff(a, b)], harness.check_expected(c, a)) for c, a, b in twice]
    assert [row for row in bad if row[1] or row[2]] == []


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


def test_a_change_that_did_not_happen_is_seen(twice):
    """Outcome.before holds the files as they were before the command under test. A command that changes a file, and on
    both sides only says so, is wrong: the case's own expectation must notice. Exceptions are named, with a reason."""
    blind = {c.name for c, a, _ in twice if a.files != a.before
             and not harness.check_expected(c, dataclasses.replace(a, files=a.before))}
    assert blind == set(harness.STATE_NOT_CHECKED)
    assert all(why.strip() for why in harness.STATE_NOT_CHECKED.values()) and len(blind) <= 6


def test_an_answer_that_names_the_wrong_file_is_wrong(twice):
    """The right file is there, but the answer points at another one."""
    inbox, handoff = (next((c, a) for c, a, _ in twice if c.name == n) for n in ("inbox-stdin", "handoff"))
    c, a = inbox
    other = ".ccx/inbox/other-message.md"
    said = json.loads(a.stdout) | {"saved": other}
    assert harness.check_expected(c, dataclasses.replace(a, stdout=json.dumps(said), files=a.files | {"work/" + other: ""}))
    c, a = handoff
    said = json.loads(a.stdout)
    for wrong in (said["latest"], said["handoff"].replace("<root>", "/wrong")):
        assert wrong != said["handoff"]
        assert harness.check_expected(c, dataclasses.replace(a, stdout=json.dumps(said | {"handoff": wrong})))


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


def test_a_path_written_wrongly_in_json_is_seen(tmp_path):
    """The folder is replaced in both answers, so an answer that forgot to escape it must not become a right one."""
    root = tmp_path / "back\\slash" if sys.platform != "win32" else tmp_path / "temp"
    probe = tmp_path / "probe.py"
    c = harness.Case("path", (), "")
    for n, (good, bad) in enumerate((("json.dumps({'at': p})", "'{\"at\": \"' + p + '\"}'"),
                                     ("json.dumps({'at': p})", "json.dumps({'at': json.dumps(p)[1:-1]})"),
                                     ("'at ' + p", "'at ' + json.dumps(p)[1:-1]"))):
        got = []
        for side, text in enumerate((good, good, bad)):
            probe.write_text(f"import json, os\np = os.path.dirname(os.environ['HOME'])\nprint({text})", encoding="utf-8")
            got.append(harness.run_case([sys.executable, "-X", "utf8", str(probe)], c, root / f"{n}{side}"))
        assert harness.diff(got[0], got[1]) == []
        assert "<root" in got[0].stdout and harness.diff(got[0], got[2]), text


def test_a_path_quoted_as_json_in_plain_text_is_the_same_in_any_folder():
    """One side in a folder with a name outside ASCII, the other not: only the spelling of those letters differs."""
    got = []
    for root in ("/tmp/\u4e2d\u6587", "/tmp/plain"):
        root = PurePosixPath(root)
        out = harness.Outcome(0, f"path={json.dumps(str(root))}\n", "", {})
        got.append(harness._normalise(out, root))
    assert "<root-" in got[0].stdout and got[0].stdout == got[1].stdout


def test_a_path_written_with_escapes_outside_a_string_is_another_path():
    """Plain text and links: there \\u4e2d is six characters, not a letter."""
    root = PurePosixPath("/tmp/\u4e2d\u6587")
    for text in ("at {}/a.txt\n", 'the "name" of {}\n'):
        right, wrong = (harness._normalise(harness.Outcome(0, text.format(p), "", {"work/l": harness.Link(1, p)}), root)
                        for p in (str(root), json.dumps(str(root))[1:-1]))
        assert "<root-text>" in right.stdout and right.files["work/l"].target == "<root-text>"
        assert {d.section for d in harness.diff(right, wrong)} == {"stdout", "files"}


@pytest.mark.parametrize("body", ["os.mkdir('empty')", "os.chmod('a.txt', 0o444)", pytest.param(
    "os.chmod('..', 0o700)", marks=pytest.mark.skipif(sys.platform == "win32", reason="no such permissions"))])
def test_folders_and_permissions_count(tmp_path, body):
    probe = tmp_path / "probe.py"
    c = harness.Case("refusal", (), "", safety=True, seed=lambda root: (root / "work" / "a.txt").write_text("x"))
    got = []
    for side, text in enumerate(("pass", "pass", body)):
        probe.write_text(f"import os\n{text}", encoding="utf-8")
        got.append(harness.run_case([sys.executable, str(probe)], c, tmp_path / str(side)))
        assert "." in got[-1].tree              # the case folder itself
        (tmp_path / str(side) / "work" / "a.txt").chmod(0o666)                  # so that it can be deleted
    assert harness.diff(got[0], got[1]) == [] and harness.check_expected(c, got[0]) == []
    assert harness.diff(got[0], got[2]) and harness.check_expected(c, got[2])


@pytest.mark.parametrize("own_session, ps", [(False, True), (True, True), (False, False), pytest.param(
    True, False, marks=pytest.mark.skipif(sys.platform == "darwin", reason="found through ps there"))])
def test_a_timeout_ends_the_whole_tree(tmp_path, monkeypatch, own_session, ps):
    """The child's own child holds the pipes and keeps writing, in a session of its own as ccx starts its agents."""
    beat = tmp_path / "beat.txt"
    probe = tmp_path / "probe.py"
    inner = f"import time\nwhile True: open({str(beat)!r}, 'a').write('x'); time.sleep(0.1)"
    probe.write_text(f"import subprocess, sys, time\nsubprocess.Popen([sys.executable, '-c', {inner!r}], "
                     f"start_new_session={own_session})\ntime.sleep(600)", encoding="utf-8")
    monkeypatch.setattr(harness, "TIMEOUT", 5)
    if not ps:                              # Windows has its job and Linux /proc; elsewhere the process group is left
        monkeypatch.setattr(harness, "PS", ["no-such-program"])
    with pytest.raises(subprocess.TimeoutExpired):
        harness.run_case([sys.executable, str(probe)], case("mem-status"), tmp_path / "a")
    size = beat.stat().st_size              # it had started
    time.sleep(1)
    assert beat.stat().st_size == size


def test_no_usable_ps_is_not_an_error(monkeypatch):
    monkeypatch.setattr(harness, "PS", ["no-such-program"])
    assert harness._descendants(-5) == []


def test_a_child_that_never_reads_its_input_is_ended_in_time(tmp_path, monkeypatch):
    probe = tmp_path / "probe.py"
    probe.write_text("import time; time.sleep(600)", encoding="utf-8")
    monkeypatch.setattr(harness, "TIMEOUT", 1)
    t = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        harness.run_case([sys.executable, str(probe)], harness.Case("big", (), "", stdin="x" * (4 << 20)), tmp_path / "a")
    assert time.monotonic() - t < 30
