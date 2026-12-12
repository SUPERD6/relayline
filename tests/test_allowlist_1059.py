"""#1059 step 1: the security.allowed_models key and the pure judgement in ccx/allowlist.py. Nothing calls the
judgement yet, so no run changes."""
import ast
import re
import sys
import tomllib
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ccx import allowlist  # noqa: E402
from ccx.config import Paths, set_setting  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def cfg_of(*entries, providers=("deepseek",)):
    return {"security": {"allowed_models": list(entries)}, "providers": {p: {} for p in providers}}


# ---- ccx config set -------------------------------------------------------------------------------------------------

def test_config_set_writes_a_list_that_reads_back_and_empty_clears_it(tmp_path):
    p = Paths(tmp_path)
    assert set_setting(p, "security.allowed_models", "codex:a;codex:b") == {"security.allowed_models": ["codex:a", "codex:b"]}
    written = tomllib.loads(p.settings.read_text(encoding="utf-8"))
    assert written["security"]["allowed_models"] == ["codex:a", "codex:b"]
    assert allowlist.load(written) == {"codex": frozenset({"a", "b"})}
    set_setting(p, "security.allowed_models", "")
    written = tomllib.loads(p.settings.read_text(encoding="utf-8"))
    assert written["security"]["allowed_models"] == []
    assert allowlist.load(written) is None


@pytest.mark.parametrize("raw, fragment", [
    ("codex:a:high", "does not limit effort"),     # three parts (effort)
    (":a", "no agent"),
    ("codex:", "no model"),
])
def test_config_set_rejects_bad_shapes_and_writes_nothing(raw, fragment, tmp_path):
    p = Paths(tmp_path)
    with pytest.raises(ValueError, match=re.escape(fragment)):
        set_setting(p, "security.allowed_models", raw)
    assert not p.settings.exists()


# ---- load / verdict -------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("cfg", [{}, {"security": {}}, {"security": {"allowed_models": []}}], ids=["no-section", "no-key", "empty"])
def test_not_set_and_empty_both_mean_no_limit(cfg):
    assert allowlist.load(cfg) is None
    for agent, model in (("codex", "x"), ("claude", "opus"), ("deepseek", None), ("whatever", "")):
        assert allowlist.verdict(cfg, agent, model) == {"allowed": True}


def test_only_the_listed_agent_is_limited():
    cfg = cfg_of("codex:a", "codex:b")
    assert allowlist.verdict(cfg, "codex", "a") == {"allowed": True}
    assert allowlist.verdict(cfg, "codex", "b") == {"allowed": True}
    v = allowlist.verdict(cfg, "codex", "c")
    assert v["allowed"] is False and v["agent"] == "codex" and v["wanted"] == "c"
    assert v["allowed_models"] == ["a", "b"] and "security.allowed_models" in v["why"]
    for model in ("opus", "claude-opus-5-5", None):
        assert allowlist.verdict(cfg, "claude", model) == {"allowed": True}
    assert allowlist.verdict(cfg, "deepseek", "x") == {"allowed": True}      # a provider that is not listed


def test_a_limited_agent_with_no_model_is_not_allowed():
    cfg = cfg_of("codex:a")
    for model in (None, "", "  "):
        v = allowlist.verdict(cfg, "codex", model)
        assert v["allowed"] is False and v["wanted"] is None and v["allowed_models"] == ["a"]


def test_match_is_exact_but_trims_spaces():
    cfg = cfg_of("claude:opus", "codex:GPT-X")
    assert allowlist.verdict(cfg, "claude", " opus ") == {"allowed": True}
    assert allowlist.verdict(cfg, "claude", "Opus")["allowed"] is False                    # case matters
    assert allowlist.verdict(cfg, "claude", "claude-opus-5-5")["allowed"] is False         # aliases are not expanded
    assert allowlist.verdict(cfg, "codex", "gpt-x")["allowed"] is False
    assert allowlist.verdict(cfg_of("claude:claude-opus-5-5"), "claude", "opus")["allowed"] is False


def test_a_provider_name_can_be_listed():
    cfg = cfg_of("deepseek:deepseek-flash")
    assert allowlist.verdict(cfg, "deepseek", "deepseek-flash") == {"allowed": True}
    assert allowlist.verdict(cfg, "deepseek", "other")["allowed"] is False
    with pytest.raises(ValueError, match="not an agent ccx knows"):
        allowlist.load(cfg_of("deepseek:x", providers=()))


@pytest.mark.parametrize("bad", [
    ["codex:a:high"], ["codex:a", 3], ["codex"], [":a"], ["codex:"], ["nobody:x"], "codex:a", {"codex": ["a"]},
])
def test_a_hand_written_bad_value_raises_value_error(bad):
    with pytest.raises(ValueError):
        allowlist.load({"security": {"allowed_models": bad}})
    with pytest.raises(ValueError):
        allowlist.verdict({"security": {"allowed_models": bad}}, "claude", "opus")


def test_model_not_allowed_is_a_value_error():
    assert issubclass(allowlist.ModelNotAllowed, ValueError)


# ---- this step changes no behaviour ---------------------------------------------------------------------------------

def uses_allowlist(source: str) -> bool:
    """Does this source import ccx.allowlist (import statements by ast, plus a plain search for import_module)?"""
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            if mod == "allowlist" or mod.endswith(".allowlist") or any(a.name == "allowlist" for a in node.names):
                return True
        elif isinstance(node, ast.Import):
            if any(a.name == "allowlist" or a.name.endswith(".allowlist") for a in node.names):
                return True
    return bool(re.search(r"""(import_module|__import__)\(\s*['"](ccx)?\.?allowlist""", source))


@pytest.mark.parametrize("source, hit", [
    ("from . import allowlist\n", True),
    ("from .allowlist import verdict\n", True),
    ("from ..allowlist import verdict\n", True),
    ("from .. import allowlist\n", True),
    ("from ccx.allowlist import verdict\n", True),
    ("from ccx import allowlist as al\n", True),
    ("import ccx.allowlist\n", True),
    ("import importlib\nm = importlib.import_module('ccx.allowlist')\n", True),
    ("import importlib\nm = importlib.import_module('.allowlist', 'ccx')\n", True),
    ("# the allowlist is not imported here\nx = 'allowlist'\nimport os\nfrom . import config\n", False),
    ("def allowlist():\n    return 1\n", False),
])
def test_the_import_check_finds_what_it_should(source, hit):
    assert uses_allowlist(source) is hit


def test_nothing_but_config_imports_allowlist():
    # PR1 of #1059 adds the judgement without a caller. PR2 adds callers: delete this test there.
    users = []
    for f in (ROOT / "ccx").rglob("*.py"):
        if f.name == "allowlist.py" and f.parent.name == "ccx":
            continue
        if uses_allowlist(f.read_text(encoding="utf-8")):
            users.append(f.relative_to(ROOT).as_posix())
    assert users == ["ccx/config.py"]


def test_security_that_is_not_a_table_is_refused_but_a_missing_one_is_no_limit():
    assert allowlist.load({}) is None
    for bad in ("x", ["codex:a"], 3):
        with pytest.raises(ValueError, match=re.escape("[security] must be a table")):
            allowlist.load({"security": bad})


def test_duplicates_collapse_case_of_agent_matters_and_spaces_inside_an_entry_go():
    assert allowlist.load(cfg_of("codex:a", "codex:a")) == {"codex": frozenset({"a"})}
    assert allowlist.parse_entry(" codex : a ") == ("codex", "a")
    assert allowlist.load(cfg_of(" codex : a ")) == {"codex": frozenset({"a"})}
    with pytest.raises(ValueError, match="not an agent ccx knows"):
        allowlist.load(cfg_of("Codex:a"))
