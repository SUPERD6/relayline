"""#1187: a test or script that points Codex at a temp CODEX_HOME must point CODEX_SQLITE_HOME there too. Codex keeps
its databases where CODEX_SQLITE_HOME says, apart from CODEX_HOME; on a machine that sets it for good, an isolation
that only moves CODEX_HOME leaves the process holding the real folder. No real CLI is started."""
import ast
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_ccx import Env  # noqa: E402


def test_conftest_moves_codex_sqlite_home_too(tmp_path):
    """A child pytest on a machine whose CODEX_SQLITE_HOME is its own: the autouse isolation must replace it."""
    own = tmp_path / "machines-own-sqlite"
    own.mkdir()
    env = {**os.environ, "CODEX_SQLITE_HOME": str(own)}
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                        str(ROOT / "tests" / "probe_sqlite_home_1187.py")],
                       cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stdout + r.stderr


class TestEnvBase(Env):
    def setUp(self):
        self._own = tempfile.TemporaryDirectory()       # the machine's own CODEX_SQLITE_HOME, as the test sees it
        self._saved = os.environ.get("CODEX_SQLITE_HOME")
        os.environ["CODEX_SQLITE_HOME"] = self._own.name
        try:
            super().setUp()
        except BaseException:
            self._restore()
            raise

    def _restore(self):
        if self._saved is None:
            os.environ.pop("CODEX_SQLITE_HOME", None)
        else:
            os.environ["CODEX_SQLITE_HOME"] = self._saved
        self._own.cleanup()

    def tearDown(self):
        super().tearDown()
        self._restore()

    def test_a_fake_codex_gets_the_isolated_folder(self):
        r = self.ccx("run", "--from", "claude", "--to", "codex", "--tier", "T1", "--no-subagents", "x")
        self.assertEqual(r.returncode, 0, r.stderr)
        home, sqlite_home = self.calls()[-1]["codex_homes"]
        self.assertEqual(home, str(self.home_codex))
        self.assertEqual(sqlite_home, str(self.home_codex))    # not self._own.name


# --- the guard: a child environment that names CODEX_HOME names CODEX_SQLITE_HOME in the same place ---------------

HOME, SQLITE = "CODEX_HOME", "CODEX_SQLITE_HOME"
# tests and scripts that set CODEX_HOME on purpose without the second variable. scripts/eval is left out of the scan:
# the eval scripts set both where a unit runs Codex (preflight.unit_env, daily_home, strength_runner), and
# r5.iso_env removes every CODEX* variable instead, which leaves nothing of the machine's own in a unit.
ALLOWED = {
    # env dicts handed to pure functions (path lists, audits), no process is started; os.environ already carries the
    # temp CODEX_SQLITE_HOME from conftest
    "tests/test_credential_guard.py", "tests/test_credential_guard_codex.py",
    "tests/test_credential_guard_review.py", "tests/test_strength_shared_homes.py",
    # CODEX_HOME read for its models_cache.json only; and a dict that merely labels which file to read
    "tests/test_task_routing.py", "tests/test_minimal_context.py",
}


def _is_key(node, name):
    return isinstance(node, ast.Constant) and node.value == name


def _mentions(scope, name):
    return any(isinstance(n, ast.Constant) and n.value == name for n in ast.walk(scope))


def _sets_home(node):
    """CODEX_HOME written into a mapping: {"CODEX_HOME": ...}, env["CODEX_HOME"] = ..., f(CODEX_HOME=...)."""
    if isinstance(node, ast.Dict):
        return any(_is_key(k, HOME) for k in node.keys if k is not None)
    if isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Store):
        return _is_key(node.slice, HOME)
    if isinstance(node, ast.keyword):
        return node.arg == HOME
    return False


def gaps(source: str) -> list[int]:
    """Lines where CODEX_HOME is set in a mapping and CODEX_SQLITE_HOME appears nowhere in the same function (or, for
    module-level code, the same module). Looks at what the code writes, not at its text, so wording or line breaks
    do not matter; a gap needs the second name to be absent altogether."""
    tree = ast.parse(source)
    out: list[int] = []

    def walk(scope, inner):
        for child in ast.iter_child_nodes(scope):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                walk(child, child)
                continue
            if _sets_home(child) and not _mentions(inner, SQLITE):
                out.append(child.lineno)
            walk(child, inner)

    walk(tree, tree)
    return sorted(out)


def test_the_guard_sees_a_gap_and_a_complete_pair():
    assert gaps('env = {"CODEX_HOME": "a"}\n') == [1]
    assert gaps('def f(m):\n    m["CODEX_HOME"] = "a"\n') == [2]
    assert gaps('def f():\n    return dict(CODEX_HOME="a")\n') == [2]
    assert gaps('env = {"CODEX_HOME": "a",\n  "CODEX_SQLITE_HOME": "a"}\n') == []
    assert gaps('def f(m):\n    m["CODEX_HOME"] = "a"\n    m["CODEX_SQLITE_HOME"] = "a"\n') == []
    assert gaps('def f(m):\n    return os.environ["CODEX_HOME"]\n') == []          # reading is not setting


def test_every_temp_codex_home_comes_with_codex_sqlite_home():
    found = []
    files = [*sorted((ROOT / "tests").glob("*.py")), *sorted((ROOT / "scripts").glob("*.py"))]
    for path in files:
        rel = path.relative_to(ROOT).as_posix()
        if rel in ALLOWED or path.name == Path(__file__).name:
            continue
        for line in gaps(path.read_text(encoding="utf-8")):
            found.append(f"{rel}:{line}")
    assert not found, (f"{HOME} is set without {SQLITE} next to it (#1187): {found}. Point both at the same temp "
                       f"folder, or add the file to ALLOWED with the reason.")


if __name__ == "__main__":
    unittest.main()
