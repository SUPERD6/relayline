"""Every test gets its own hub, tool homes and user config under its own temp folder, whether or not it sets them
itself (tests built on test_ccx.Env set their own on top). A test that forgot to would otherwise read or write the
real ~/.ccx hub, ~/.codex, ~/.claude or ~/.dsh of the machine it runs on, and tests would share state with each
other. No test finds a real agent CLI on its own either (e.g. a desktop app's bundled dsh from the registry):
CCX_NO_LOCATE is set before any test, so the ccx processes the tests start inherit it (CCX_NO_START_SUMMARY too).
Nor does a test write into the checkout's own .ccx/ (tests/_ccx_repo_outputs.py, issue #506)."""
import importlib.util
import json
import os
import runpy
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

# pytest --import-mode=importlib need not put tests/ on sys.path. Load only our sibling
# and let any failure inside it stop collection. Old eval checkouts get this file alone.
_guard = Path(__file__).with_name("_test_temp.py")
try:
    _guard.lstat()
except FileNotFoundError:
    _test_temp = None
else:
    _spec = importlib.util.spec_from_file_location("_test_temp", _guard)
    _test_temp = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(_test_temp)
    _test_temp.isolate_temp()  # before imports create folders, and before pytest chooses its tmp_path base

os.environ["CCX_NO_LOCATE"] = "1"
# #1689: no session start in a test leaves the start summary's detached process behind; the upkeep runs in the hook,
# as without it. Tests of the process switch it back on (tests/test_start_summary_1689.py pops this).
os.environ["CCX_NO_START_SUMMARY"] = "1"
# nor a self-check of the tools (routing.self_check, on as shipped); tests/test_selfcheck.py takes this away
os.environ["CCX_NO_SELF_CHECK"] = "1"
# and no test asks the real services whether this computer is online (ccx/netlook.py)
os.environ["CCX_NO_NET_LOOK"] = "1"
# nor registers anything with this computer, or keeps it awake (ccx/standby.py)
os.environ["CCX_NO_ALARM"] = "1"
# ccx.config reads the hub when it is imported (which modules are on), before any fixture runs: not this machine's
os.environ["CCX_HUB"] = os.path.join(tempfile.gettempdir(), "ccx-tests-no-hub")
os.environ["CCX_CONFIG"] = os.path.join(os.environ["CCX_HUB"], "no-user-config.toml")

# the login variables ccx/childenv.py lists (#907), the five built-in provider keys aside (the suffix loop below has
# them); spelled out because the eval scripts copy this file alone into a task's repo
LOGIN_VARS = (
    "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_CUSTOM_HEADERS", "ANTHROPIC_AWS_API_KEY",
    "ANTHROPIC_FOUNDRY_API_KEY", "ANTHROPIC_FOUNDRY_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN",
    "CLAUDE_CODE_OAUTH_REFRESH_TOKEN", "CLAUDE_CODE_OAUTH_SCOPES", "CLAUDE_CODE_SDK_HAS_HOST_AUTH_REFRESH",
    "USE_LOCAL_OAUTH", "USE_STAGING_OAUTH", "AWS_BEARER_TOKEN_BEDROCK",
    "ANTHROPIC_BASE_URL", "ANTHROPIC_BEDROCK_BASE_URL", "ANTHROPIC_BEDROCK_MANTLE_BASE_URL",
    "ANTHROPIC_AWS_BASE_URL", "ANTHROPIC_VERTEX_BASE_URL", "ANTHROPIC_FOUNDRY_BASE_URL",
    "ANTHROPIC_GOOGLE_CLOUD_BASE_URL", "ANTHROPIC_FOUNDRY_RESOURCE", "CLAUDE_CODE_USE_BEDROCK",
    "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY", "CLAUDE_CODE_USE_MANTLE", "CLAUDE_CODE_USE_ANTHROPIC_AWS",
    "CLAUDE_CODE_USE_ANTHROPIC_GOOGLE_CLOUD",
    "OPENAI_API_KEY", "CODEX_API_KEY", "CODEX_ACCESS_TOKEN", "OPENAI_BASE_URL", "GEMINI_API_KEY", "GOOGLE_API_KEY")

try:    # the eval scripts copy this file alone into a task's repo (scripts/eval/r5.py CONFTEST): it then runs without
    from _ccx_repo_outputs import _repo_ccx_to_tmp, pytest_sessionfinish, pytest_sessionstart  # noqa: F401
except ModuleNotFoundError as e:
    if e.name != "_ccx_repo_outputs":     # a broken helper must not switch the guard off unseen
        raise

_restore_file = os.path.join(os.path.dirname(__file__), "_restore_env.py")
try:
    os.lstat(_restore_file)
except FileNotFoundError:
    def restore_env(env):   # old eval checkouts get this conftest alone, without the test helpers
        for var in os.environ.keys() - env.keys():
            os.environ.pop(var, None)
        os.environ.update({k: v for k, v in env.items() if os.environ.get(k) != v})
else:
    restore_env = runpy.run_path(_restore_file)["restore_env"]


# The temp folders of tests that passed go when the run ends. Before, a full run left hundreds from
# tempfile.mkdtemp(), and with a new --basetemp for each run (pytest clears its own place only) every tmp_path as
# well: thousands on a machine. Not after each test: pytest 9.1 would give a later test the same path, and ccx keeps
# things by path while it runs.
# Kept: what a test that failed made in its own setup or body. Not kept: what was made while a file was imported or for
# a whole class, and by a test cut short with Ctrl-C.
_made: list = []        # by mkdtemp since this file was loaded, and each tmp_path
_mkdtemp = tempfile.mkdtemp
_FAILED = pytest.StashKey[bool]()


def _noted_mkdtemp(*args, **kwargs):
    d = _mkdtemp(*args, **kwargs)
    _made.append(d)
    return d


tempfile.mkdtemp = _noted_mkdtemp       # here, not in a fixture: some files call it while they are imported


def _remove(folder):
    def again(call, path, _why):        # read-only: a file on Windows (git's objects are), its folder on POSIX
        if call in (os.unlink, os.rmdir):
            try:
                if os.fspath(path) != os.fspath(folder):       # never the place it is in, e.g. /tmp
                    os.chmod(os.path.dirname(path), 0o700)
                if not os.path.islink(path):
                    os.chmod(path, 0o700)
                call(path)
            except OSError:
                pass                    # in use: left there
    if os.path.lexists(folder):
        shutil.rmtree(folder, **{"onexc" if sys.version_info >= (3, 12) else "onerror": again})


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item):
    outcome = yield
    if outcome.get_result().failed:
        item.stash[_FAILED] = True


@pytest.fixture(autouse=True, scope="session")
def _remove_what_mkdtemp_made():
    yield
    for d in _made:
        _remove(d)


@pytest.fixture(autouse=True)
def _a_failed_test_keeps_its_folders(request, tmp_path):
    """Named to be set up before the other fixtures here, so it ends after them: nothing uses the folders any more. One
    that fails while its fixtures end is not known to have failed yet."""
    before = len(_made)
    _made.append(tmp_path)
    yield
    if request.node.stash.get(_FAILED, False):
        del _made[before:]


def pytest_addoption(parser):
    parser.addoption("--file-seconds", action="store_true",
                     help="print how long each test file took, for scripts/test_part.py --learn")


def pytest_terminal_summary(terminalreporter):
    if not terminalreporter.config.getoption("--file-seconds", default=False):
        return
    took = {}
    for report in (r for reports in terminalreporter.stats.values() for r in reports):
        if type(report) is pytest.TestReport:           # not a subtest's, whose time is in its test's already
            f = report.nodeid.partition("::")[0]
            took[f] = took.get(f, 0) + report.duration
    terminalreporter.write_line("file seconds: " + json.dumps({f: round(s, 1) for f, s in sorted(took.items())}))


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config):
    # TempPathFactory clears abspath(--basetemp). With link/.. that can be a different
    # folder from resolving the original path. PYTEST_DEBUG_TEMPROOT uses resolve alone.
    base = config.option.basetemp
    candidates = (os.path.abspath(base), base) if base is not None else (os.environ.get("PYTEST_DEBUG_TEMPROOT"),)
    for folder in candidates:
        if _test_temp and folder and _test_temp.in_project(folder):
            raise pytest.UsageError(f"Choose a pytest temp folder outside any checkout or ccx project: {folder}")
    config.addinivalue_line("markers", "CCX_UI_BROWSER(reason): needs a headless Chromium executable")
    config.addinivalue_line("markers", "serial: holds the code to a few seconds of real time, so it runs with no other "
                                       "test beside it (scripts/test_part.py --workers)")


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_setup(item):
    marker = item.get_closest_marker("CCX_UI_BROWSER")
    if marker and not os.environ.get("CCX_TEST_REQUIRE_UI_BROWSER") and not os.environ.get("CCX_UI_BROWSER"):
        # set but wrong is not skipped: the test runs and fails
        pytest.skip(marker.kwargs.get("reason", "set CCX_UI_BROWSER to a Chromium executable"))


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_call(item):
    # Fail in the call phase so pytest reports a failed test, not a fixture setup error.
    if os.environ.get("CCX_TEST_REQUIRE_UI_BROWSER") and item.get_closest_marker("CCX_UI_BROWSER"):
        browser = os.environ.get("CCX_UI_BROWSER")
        if not browser:
            pytest.fail("CCX_TEST_REQUIRE_UI_BROWSER is set but CCX_UI_BROWSER is missing")
        if not shutil.which(browser):                 # a path, or a command name on PATH
            pytest.fail(f"CCX_UI_BROWSER file is not there: {browser}")


@pytest.fixture(autouse=True)
def _env_put_back():
    """What a test left in os.environ must not reach the next one: with workers, which test that is differs from run to
    run. First by name, so it is set up before (and undone after) every fixture that uses monkeypatch."""
    env = dict(os.environ)
    yield
    restore_env(env)


@pytest.fixture(autouse=True)
def _own_hub(tmp_path, monkeypatch):
    for var, sub in (("CCX_HUB", "hub"), ("CODEX_HOME", "codex-home"), ("CLAUDE_CONFIG_DIR", "claude-home"),
                     ("DSH_HOME", "dsh-home"), ("CCX_AGY_HOME", "gemini-home")):
        d = tmp_path / sub
        d.mkdir()
        monkeypatch.setenv(var, str(d))
    # Codex keeps its databases where CODEX_SQLITE_HOME says, apart from CODEX_HOME: on a machine that sets it for good
    # the test process would still carry the real folder (#1187). The same temp folder, as ccx/demo.py does.
    monkeypatch.setenv("CODEX_SQLITE_HOME", os.environ["CODEX_HOME"])
    monkeypatch.setenv("CCX_CONFIG", str(tmp_path / "user-config.toml"))
    # sessions.archive = after_run would end most runs with a `codex archive` call; the tests that are about it
    # switch it back on (tests/test_archive_after_run.py)
    monkeypatch.setenv("CCX_NO_AUTO_ARCHIVE", "1")
    monkeypatch.setenv("CCX_DSH_DESKTOP", "closed")     # whether this machine's dsh desktop app is open is no input
    # whether this machine can read zstd (Node, Python 3.14) is no input either (#904); the tests about it set it back
    monkeypatch.setenv("CCX_ZSTD_DECODER", "none")
    # a slow CI machine must not turn a hook test's output into nothing (L4); tests/test_hooks_skills.py sets its own
    monkeypatch.setenv("CCX_HOOK_TIMEOUT_S", "0")
    # the first command on a hub packs its data (ccx/backup.py): in a test every command would be the first one;
    # tests/test_backup.py switches it back on
    monkeypatch.setenv("CCX_UNHEARD", "1")
    # the person has agreed that AIs change the projects a test makes: here, and in the processes it starts (tests/agreed/);
    # tests/test_first_change.py is about that question. Not where the eval scripts copied this file alone
    if os.path.isdir(agreed := os.path.join(os.path.dirname(os.path.abspath(__file__)), "agreed")):
        from ccx import firstchange
        monkeypatch.setattr(firstchange, "needed", lambda cwd: False)
        monkeypatch.setenv("PYTHONPATH", os.pathsep.join(x for x in (agreed, os.environ.get("PYTHONPATH")) if x))
    for var in ("CCX_DEPTH", "CCX_ROLE", "CCX_RUN_ID", "CCX_PARENT_RUN"):     # never inherit a live ccx run
        monkeypatch.delenv(var, raising=False)
    for var in LOGIN_VARS:                             # nor its logins and the addresses they go to
        monkeypatch.delenv(var, raising=False)
    for var in ("CCX_LEAD", "DSH_SESSION_ID", "CLAUDE_CODE_SIMPLE",   # nor a lead's identity
                "ANTIGRAVITY_AGENT", "ANTIGRAVITY_CONVERSATION_ID", "ANTIGRAVITY_LS_ADDRESS", "ANTIGRAVITY_CSRF_TOKEN",
                "CLAUDE_CODE_MESSAGING_SOCKET", "CLAUDE_CODE_MESSAGING_TOKEN"):   # nor its inbox (ccx/wake.py)
        monkeypatch.delenv(var, raising=False)
    for var in [k for k in os.environ if k.endswith(("_API_KEY", "_AUTH_TOKEN"))]:
        # the machine's own provider keys (DEEPSEEK_API_KEY ...): a test sets the fake one it needs, and a key
        # that happens to be set must not change what a test sees ("missing key" passed only where none was set)
        monkeypatch.delenv(var, raising=False)
    yield
