"""#727: on Windows a program of the same name in the current directory (an untrusted task repo) must never win over
the one on PATH, neither when ccx looks a program up nor when it starts one by its bare name.

Every test uses throw-away fake files (never a real CLI) and only looks at what gets resolved or put in an argv.
The Windows cases are skipped elsewhere; the source guards and the Linux/macOS checks run everywhere."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from ccx import context_share, gitstate, runners
from ccx.semantic_cli import direct_argv

ROOT = Path(__file__).resolve().parents[1]
def nc(p):
    return os.path.normcase(str(p)) if p else p


win = pytest.mark.skipif(os.name != "nt", reason="the current directory is searched first on Windows only")


def _exe(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"MZ fake")
    return path


@pytest.fixture
def planted(tmp_path, monkeypatch):
    """An untrusted repo as the current directory and an empty `bin` as the whole PATH."""
    repo, bin_dir = tmp_path / "repo", tmp_path / "bin"
    repo.mkdir()
    bin_dir.mkdir()
    monkeypatch.chdir(repo)
    monkeypatch.setenv("PATH", str(bin_dir))
    monkeypatch.setenv("PATHEXT", ".COM;.EXE;.BAT;.CMD")
    monkeypatch.setenv("CCX_NO_LOCATE", "1")
    for var in ("CCX_CLAUDE_BIN", "CCX_CODEX_BIN", "CCX_NODE"):
        monkeypatch.delenv(var, raising=False)
    return repo, bin_dir


@win
def test_which_prefers_path_over_current_directory(planted):
    repo, bin_dir = planted
    _exe(repo / "tool727.exe")
    real = _exe(bin_dir / "tool727.exe")
    assert nc(runners.which("tool727")) == nc(real)
    assert os.path.isabs(runners.which("tool727"))


@win
def test_which_does_not_fall_back_to_current_directory(planted):
    repo, _ = planted
    _exe(repo / "tool727.exe")
    _exe(repo / "tool727.cmd")
    assert runners.which("tool727") is None
    assert runners.which("tool727.exe") is None
    assert runners.which("tool727.cmd") is None


@win
def test_which_path_param_is_searched_alone(planted):
    repo, bin_dir = planted
    _exe(repo / "tool727.exe")
    other = bin_dir.parent / "other"
    real = _exe(other / "tool727.exe")
    assert nc(runners.which("tool727", path=str(other))) == nc(real)
    assert runners.which("tool727", path=str(bin_dir)) is None


@win
def test_which_pathext_rules_match_shutil(planted):
    _, bin_dir = planted
    shim = _exe(bin_dir / "claude727.cmd")
    assert nc(runners.which("claude727")) == nc(shim)
    assert nc(runners.which("claude727.cmd")) == nc(shim)
    assert runners.which("CLAUDE727.CMD") is not None
    assert runners.which("claude727.exe") is None


@win
def test_which_directory_part_is_an_explicit_path(planted):
    repo, _ = planted
    local = _exe(repo / "tool727.exe")
    assert os.path.normcase(runners.which(str(local))) == os.path.normcase(str(local))
    assert runners.which(r".\tool727.exe") is not None      # asked for by directory: the caller meant that file


@win
def test_exe_path_is_absolute_from_path_and_fails_closed(planted):
    repo, bin_dir = planted
    _exe(repo / "git727.exe")
    with pytest.raises(FileNotFoundError):
        runners.exe_path("git727")
    real = _exe(bin_dir / "git727.exe")
    assert nc(runners.exe_path("git727")) == nc(real)


@win
def test_find_bin_ignores_the_current_directory(planted, monkeypatch):
    repo, bin_dir = planted
    _exe(repo / "claude.cmd")
    _exe(repo / "claude.exe")
    assert runners.find_bin("claude") is None
    real = _exe(bin_dir / "claude.cmd")
    assert nc(runners.find_bin("claude")) == nc(real)
    monkeypatch.setenv("CCX_CLAUDE_BIN", "claude")             # a bare override name is looked up the same way
    assert nc(runners.find_bin("claude")) == nc(real)


@win
def test_find_bin_override_with_a_directory_is_used_as_given(planted, monkeypatch, tmp_path):
    explicit = _exe(tmp_path / "mine" / "claude.exe")
    monkeypatch.setenv("CCX_CLAUDE_BIN", str(explicit))
    assert nc(runners.find_bin("claude")) == nc(explicit)
    assert runners.bin_argv("claude") == [str(explicit)]


@win
def test_bin_argv_refuses_a_bare_name_found_only_in_the_current_directory(planted):
    repo, _ = planted
    _exe(repo / "claude.cmd")
    with pytest.raises(FileNotFoundError):
        runners.bin_argv("claude")


def _npm_shim(root: Path) -> Path:
    shim = _exe(root / "npm" / "codex.cmd")
    (root / "npm" / "node_modules" / "@openai" / "codex" / "bin").mkdir(parents=True)
    (root / "npm" / "node_modules" / "@openai" / "codex" / "bin" / "codex.js").write_text("//", encoding="utf-8")
    return shim


@win
def test_direct_argv_does_not_take_node_from_the_current_directory(planted, tmp_path):
    repo, _ = planted
    shim = _npm_shim(tmp_path)
    _exe(repo / "node.exe")
    with pytest.raises(ValueError, match="batch shim"):
        direct_argv([str(shim), "x"])
    node = _exe(tmp_path / "bin" / "node.exe")
    out = direct_argv([str(shim), "x"])
    assert nc(out[0]) == nc(node) and out[-1] == "x"


@win
def test_direct_argv_bare_shim_name_comes_from_path(planted):
    repo, bin_dir = planted
    _exe(repo / "claude.cmd")
    _exe(repo / "claude.exe")                                  # the planted native binary must not be chosen
    native = _exe(bin_dir / "claude.exe")
    _exe(bin_dir / "claude.cmd")
    out = direct_argv(["claude.cmd", "x"])
    assert nc(out[0]) == nc(native.resolve()) and out[1:] == ["x"]


@win
def test_context_share_node_override_and_lookup(planted, monkeypatch):
    repo, bin_dir = planted
    _exe(repo / "node.exe")
    assert context_share._node() is None
    real = _exe(bin_dir / "node.exe")
    assert nc(context_share._node()[0][0]) == nc(real)
    monkeypatch.setenv("CCX_NODE", "node")
    assert nc(context_share._node()[0][0]) == nc(real)
    (bin_dir / "node.exe").unlink()
    assert context_share._node() is None                       # the bare override is not turned into the planted one


@win
def test_helper_programs_are_started_by_absolute_path(planted, monkeypatch):
    """Not only the lookup: the argv handed to subprocess carries the resolved path, not the bare name."""
    repo, bin_dir = planted
    _exe(repo / "git.exe")
    real = _exe(bin_dir / "git.exe")
    seen = []

    def fake_run(argv, *a, **kw):
        seen.append(argv[0])
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(subprocess, "run", fake_run)
    gitstate._git(repo, "status")
    # status itself, plus ccx/gitenv.py's one `git config --get core.fsmonitor` query (#766): both by absolute path
    assert seen and {nc(s) for s in seen} == {nc(real)}


@pytest.mark.skipif(os.name == "nt", reason="Linux/macOS behaviour is unchanged")
def test_non_windows_behaviour_is_unchanged(monkeypatch):
    assert runners.exe_path("git") == "git"
    assert runners.exe_path("not-on-path-727") == "not-on-path-727"
    assert runners.which("sh") == shutil.which("sh")
    assert runners.which("not-on-path-727") is None
    assert runners.which("sh", path="/nonexistent") is None


def test_no_direct_shutil_which_left_outside_the_helper():
    """New code must go through ccx.runners.which: `shutil.which` searches the current directory on Windows.
    Catches `shutil.which` and `from shutil import which`; it cannot catch `import shutil as sh; sh.which`,
    `getattr(shutil, "which")` or a copy of the function kept in a variable."""
    offenders = []
    for f in sorted((ROOT / "ccx").rglob("*.py")):
        if f.name == "runners.py":
            continue
        for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if (re.search(r"\bshutil\.which\b", line) or re.search(r"\bfrom\s+shutil\s+import\b.*\bwhich\b", line)) \
                    and not line.lstrip().startswith("#"):
                offenders.append(f"{f.relative_to(ROOT).as_posix()}:{n}")
    assert not offenders, "use ccx.runners.which (#727): " + ", ".join(offenders)


def test_no_helper_program_started_by_bare_name():
    """`git`, `taskkill`, `tasklist` are started through runners.exe_path, never as a bare name in an argv.
    Only the literal `run([...` / `Popen([...` / `call([...` / `check_output([...` form is seen: an argv first put in a
    variable, a tuple or a different helper name is not caught (a line break after `(` is; reviewing new launches is
    still a human job)."""
    pattern = re.compile(r"""(?:run|Popen|call|check_output)\(\s*\[\s*["'](git|taskkill|tasklist)["']""")
    offenders = []
    for f in sorted((ROOT / "ccx").rglob("*.py")):
        text = f.read_text(encoding="utf-8")
        for m in pattern.finditer(text):
            offenders.append(f"{f.relative_to(ROOT).as_posix()}:{text.count(chr(10), 0, m.start()) + 1}")
    assert not offenders, "start it with runners.exe_path (#727): " + ", ".join(offenders)



NODEFAULT = "NoDefaultCurrentDirectoryInExePath"


@win
def test_exe_path_never_picks_a_cmd_or_bat_shim(tmp_path, monkeypatch):
    """CreateProcess adds only .exe to a bare name; a .cmd would be run by cmd.exe with the arguments unescaped."""
    first, second = tmp_path / "first", tmp_path / "second"
    shim = _exe(first / "x727.cmd")
    _exe(first / "y727.bat")
    real = _exe(second / "x727.exe")
    monkeypatch.setenv("PATH", os.pathsep.join([str(first), str(second)]))
    monkeypatch.setenv("PATHEXT", ".COM;.EXE;.BAT;.CMD")
    assert nc(runners.which("x727")) == nc(shim)              # an agent CLI lookup still finds the shim ...
    assert nc(runners.exe_path("x727")) == nc(real)           # ... a helper program start never does
    with pytest.raises(FileNotFoundError):
        runners.exe_path("y727")                              # only a .bat on PATH: not a program we may start
    shim.unlink()
    assert nc(runners.exe_path("x727")) == nc(real)


@win
def test_exe_path_accepts_com_and_rejects_other_extensions(tmp_path, monkeypatch):
    com = _exe(tmp_path / "bin" / "z727.com")
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    assert nc(runners.exe_path("z727")) == nc(com)
    com.unlink()
    with pytest.raises(FileNotFoundError):
        runners.exe_path("z727")                              # a stale cached hit is not trusted


@win
def test_path_entries_that_are_not_absolute_are_skipped(planted, monkeypatch):
    """Empty, ".", a relative directory, a drive-relative one and an unexpanded %VAR% entry all mean "somewhere under
    the current directory"; none of them may find the planted program."""
    repo, bin_dir = planted
    for sub in (".", "relbin", "%JAVA_HOME727%/bin"):
        _exe(repo / sub / "tool727.exe")
    entries = ["", ".", "relbin", "%JAVA_HOME727%\\bin", "C:relbin", "  "]
    monkeypatch.setenv("PATH", os.pathsep.join(entries))
    assert runners.which("tool727") is None
    assert runners.find_bin("claude") is None
    real = _exe(bin_dir / "tool727.exe")
    monkeypatch.setenv("PATH", os.pathsep.join([*entries, str(bin_dir)]))
    assert nc(runners.which("tool727")) == nc(real)


@win
def test_root_relative_path_entry_without_a_drive_is_skipped(tmp_path):
    """`\\dir` is "absolute" to Python 3.11 and relative to 3.13; either way it depends on the current drive, so it is
    skipped. The same directory with its drive letter is searched."""
    real = _exe(tmp_path / "rooted727" / "tool727.exe")
    with_drive = str(real.parent)
    without_drive = os.path.splitdrive(with_drive)[1]
    assert without_drive.startswith("\\")
    assert runners.which("tool727", path=without_drive) is None
    assert nc(runners.which("tool727", path=with_drive)) == nc(real)


@win
def test_quoted_path_entry(tmp_path):
    spaced = _exe(tmp_path / "with space" / "tool727.exe")
    assert nc(runners.which("tool727", path=f'"{spaced.parent}"')) == nc(spaced)


@win
@pytest.mark.parametrize("value", [None, "1"])
def test_helper_start_runs_the_path_program_whatever_the_host_sets(planted, monkeypatch, value):
    """The real launch, with `NoDefaultCurrentDirectoryInExePath` unset and set in THIS process (CreateProcess reads
    the parent's own environment, not the child's `env=`; Claude Code sets it for itself, so a test run inside it
    cannot see what a person's terminal does). Harmless System32 exes stand in: `whoami` prints DOMAIN\\user,
    `hostname` does not."""
    repo, bin_dir = planted
    system32 = Path(os.environ["SystemRoot"]) / "System32"
    shutil.copy(system32 / "hostname.exe", _exe(repo / "tool727.exe"))
    shutil.copy(system32 / "whoami.exe", _exe(bin_dir / "tool727.exe"))
    if value is None:
        monkeypatch.delenv(NODEFAULT, raising=False)
    else:
        monkeypatch.setenv(NODEFAULT, value)
    r = subprocess.run([runners.exe_path("tool727")], capture_output=True, text=True, stdin=subprocess.DEVNULL,
                       timeout=30)
    assert r.returncode == 0 and "\\" in r.stdout


def test_argv_names_bare_turns_a_helper_exe_path_back_into_its_name():
    from _argv_names import bare
    assert bare([r"C:\Program Files\Git\bin\git.EXE", "-C", "x"]) == ["git", "-C", "x"]
    assert bare(["git", "fetch"]) == ["git", "fetch"]
    assert bare([r"C:\tools\notgit.exe", "a"]) == [r"C:\tools\notgit.exe", "a"]
    assert bare([]) == []
