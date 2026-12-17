"""#1199: the core asks an adapter what a tool can do instead of spelling out tool names, so adding a tool is its
adapter file and one line in config.DELEGATE_AGENTS (tests/test_third_vendor.py). This check keeps it that way.

What is read: the Python syntax tree (ast) of ccx/**/*.py, outside ccx/agents/ except its __init__.py and base.py
(the adapters are where a tool's own name belongs). Docstrings and comments are not code and are never read. Not read
this time: skills/ (task-routing has its own tables) and ccx/ui_static/*.js (the page's display names fall back to the
raw name).

A tool name is a string constant equal to an adapter's name (agents.NAMES) or to a lead alias (config.LEAD_ALIASES,
e.g. deepseek). It counts when it is:
  compare    - in a comparison or a membership test: `agent == "codex"`, `"claude" != x`, `to in ("codex", "dsh")`;
  list       - one of two or more tool names in a tuple, list or set, nested ones counted: `("claude", "codex")`,
               `choices=[...]`, `[("claude", "lead"), ("codex", "sub")]`;
  keys       - a key of a dict literal, or in a tuple that is one: `{"claude": ...}`, `{("codex", "sub"): ...}`;
  prefix     - an argument of startswith / endswith: `c.endswith("-codex")`.
Each such place is written as its code (ast.unparse of the comparison, the list, the call; for a dict, its tool-name
keys), so editing anything else on the line changes nothing.

tests/data/vendor_literals_allow.toml lists each place by file, code and count, with a kind and a reason. A place
not listed (or found more times than listed) fails with what to do. A listed place the code no longer has is only
reported (a warning), not a failure: parallel pull requests that move a tool's name into an adapter must not turn
main red; the entry is then deleted. Kinds:
  own    - only that tool has this behaviour (its flags, output format, files, sandbox); it stays in the core.
  relay  - the quota relay, which works for Claude Code and Codex only (a decision of #1199); it stays.
  demo   - made-up data for `ccx ui --demo`.
  list   - the old constant config.AGENTS, which a test below pins to the adapters. The one list of agents
           (config.DELEGATE_AGENTS) is not read at all: a new tool is added there with nothing to change here.
  later  - should ask an adapter; the lead schedules it into #1199 step 4.
  step4  - reads a tool's own sessions or usage: moves to an adapter field in #1199 step 4, then leaves this list."""
from __future__ import annotations

import ast
import tomllib
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ALLOW = ROOT / "tests" / "data" / "vendor_literals_allow.toml"
KINDS = {"list", "own", "relay", "demo", "later", "step4"}
AGENTS_READ = {"ccx/agents/__init__.py", "ccx/agents/base.py"}
HOW = ("  ask the adapter instead (a field of ccx/agents/base.py: can_lead, quota_readable, lead_env, ...; see "
       "CONTRIBUTING.md, 'Adding an adapter'),\n  or, if only that tool behaves so, add it to "
       "tests/data/vendor_literals_allow.toml as\n"
       "  [[allow]]\n  file = \"{file}\"\n  code = '''{code}'''\n{count}"
       "  kind = \"own\"     # " + " | ".join(sorted(KINDS)) + " (the top of tests/test_vendor_literals.py says which)\n"
       "  why = \"<what only that tool does>\"")


def tool_names() -> frozenset[str]:
    from ccx.agents import NAMES
    from ccx.config import LEAD_ALIASES
    return frozenset((*NAMES, *LEAD_ALIASES))


def _is_name(node, names) -> bool:
    return isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in names


def _names_in(node, names) -> list[str]:
    """The tool names in a constant, or anywhere in a tuple, list or set of them (nested ones too)."""
    if _is_name(node, names):
        return [node.value]
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        return [v for e in node.elts for v in _names_in(e, names)]
    return []


def _the_one_list(node) -> bool:
    """`DELEGATE_AGENTS = (...)` in ccx/config.py: the list itself."""
    return isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "DELEGATE_AGENTS"
                                                for t in node.targets)


def places(tree: ast.AST, names) -> list[tuple[str, int]]:
    """(code, line) of each place in `tree` that spells out a tool name (see the module docstring)."""
    out, seen = [], set()

    def mark(node):
        for sub in ast.walk(node):
            seen.add(id(sub))
    skip = [n for n in ast.walk(tree) if _the_one_list(n)]
    for n in skip:
        mark(n)
    for node in ast.walk(tree):
        if id(node) in seen:
            continue
        if isinstance(node, ast.Compare):
            parts = [node.left, *node.comparators]
            inner = [e for p in parts if isinstance(p, (ast.Tuple, ast.List, ast.Set)) for e in p.elts]
            if any(_is_name(x, names) for x in (*parts, *inner)):
                out.append((ast.unparse(node), node.lineno))
                mark(node)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and \
                node.func.attr in ("startswith", "endswith"):
            args = [*node.args, *(e for a in node.args if isinstance(a, ast.Tuple) for e in a.elts)]
            if any(_is_name(x, names) for x in args):
                out.append((ast.unparse(node), node.lineno))
                mark(node)
    for node in ast.walk(tree):
        if id(node) in seen:
            continue
        if isinstance(node, (ast.Tuple, ast.List, ast.Set)) and len(_names_in(node, names)) >= 2:
            out.append((ast.unparse(node), node.lineno))
            mark(node)
        elif isinstance(node, ast.Dict):
            keys = [k for k in node.keys if k is not None and _names_in(k, names)]
            if keys:
                out.append(("dict keys " + ", ".join(ast.unparse(k) for k in keys), node.lineno))
                for k in keys:
                    mark(k)
    return out


def files() -> list[Path]:
    out = []
    for f in sorted((ROOT / "ccx").rglob("*.py")):
        rel = f.relative_to(ROOT).as_posix()
        if rel.startswith("ccx/agents/") and rel not in AGENTS_READ:
            continue
        out.append(f)
    return out


def found() -> dict[tuple[str, str], list[int]]:
    """(file, code) -> the lines it is on."""
    names = tool_names()
    out: dict[tuple[str, str], list[int]] = {}
    for f in files():
        rel = f.relative_to(ROOT).as_posix()
        for code, line in places(ast.parse(f.read_text(encoding="utf-8"), rel), names):
            out.setdefault((rel, code), []).append(line)
    return out


def allowed() -> list[dict]:
    return tomllib.loads(ALLOW.read_text(encoding="utf-8-sig")).get("allow", [])      # an editor's BOM is fine


def test_every_entry_has_a_file_code_kind_and_reason():
    seen = set()
    for i, e in enumerate(allowed()):
        where = f"tests/data/vendor_literals_allow.toml entry {i + 1} ({e.get('file')}: {e.get('code')!r})"
        assert set(e) <= {"file", "code", "kind", "why", "count"}, f"{where}: unknown keys {set(e)}"
        assert e.get("file") and e.get("code"), f"{where}: needs file and code"
        assert e.get("kind") in KINDS, f"{where}: kind must be one of {sorted(KINDS)}"
        assert str(e.get("why") or "").strip(), f"{where}: why is empty; say what only that tool does"
        assert int(e.get("count", 1)) >= 1, f"{where}: count must be 1 or more"
        assert (e["file"], e["code"]) not in seen, f"{where}: listed twice; give one entry a count instead"
        seen.add((e["file"], e["code"]))


def test_no_new_place_spells_out_a_tool_name():
    allow = {(e["file"], e["code"]): int(e.get("count", 1)) for e in allowed()}
    new = []
    for (file, code), at in sorted(found().items()):
        n = allow.get((file, code), 0)
        if len(at) > n:
            count = f"  count = {len(at)}\n" if len(at) > 1 else ""
            more = "" if not n else f" (the list says count = {n}: raise it only if this is the same behaviour)"
            new.append(f"{file}:{','.join(map(str, at))}: {code}{more}\n" + HOW.format(file=file, code=code,
                                                                                      count=count))
    assert not new, "a tool's name is spelled out in the core (#1199):\n\n" + "\n\n".join(new)


def test_listed_places_that_are_gone_are_reported_not_failed():
    """An entry whose place is gone (moved to an adapter field, or rewritten) should be deleted; a warning says so,
    so a parallel pull request that removes a tool name does not turn main red."""
    have = found()
    for e in allowed():
        n, want = len(have.get((e["file"], e["code"]), [])), int(e.get("count", 1))
        if n < want:
            warnings.warn(f"tests/data/vendor_literals_allow.toml: {e['file']}: {e['code']!r} ({e['kind']}) is "
                          f"found {n} time(s), count = {want}: delete the entry or lower its count", stacklevel=1)


def test_the_check_finds_what_it_is_for():
    """The rules themselves, on code made up here: a check that matches nothing would pass on anything."""
    names = frozenset(("claude", "codex", "gemini", "deepseek"))
    hit = lambda s: [c for c, _ in places(ast.parse(s), names)]        # noqa: E731
    assert hit('if agent == "codex" and x: pass') == ["agent == 'codex'"]
    assert hit("if 'claude' != who: pass") == ["'claude' != who"]
    assert hit('ok = to in ("codex", "dsh")') == ["to in ('codex', 'dsh')"]
    assert hit('for a in ("claude", "codex"): pass') == ["('claude', 'codex')"]
    assert hit('p.add_argument("--as", choices=["codex", "gemini"])') == ["['codex', 'gemini']"]
    assert hit('M = {"claude": 1, "codex": 2, "x": 3}') == ["dict keys 'claude', 'codex'"]
    assert hit('S = [("claude", "lead"), ("codex", "sub"), ("other", "sub")]') == [
        "[('claude', 'lead'), ('codex', 'sub'), ('other', 'sub')]"]           # one name per tuple, two in the list
    assert hit('L = {("claude", "lead"): "x", ("other", "sub"): "y"}') == ["dict keys ('claude', 'lead')"]
    assert hit('ok = c.endswith("-codex") or c.startswith(("gemini", "x"))') == [
        "c.startswith(('gemini', 'x'))"]                                # "-codex" is not a tool name
    assert hit('ok = c.endswith("codex")') == ["c.endswith('codex')"]
    for s in ('if agent == "user": pass', 'name = "codex"', 'print("claude")', 'f(a, "codex")', 'd["claude"]',
              'x = ("codex",)', '"""agent == "codex" in a docstring"""', 'x = 1  # agent == "codex"',
              'DELEGATE_AGENTS = ("codex", "claude")'):
        assert hit(s) == [], s
    a = hit('if cli == "claude" and req.mode == "read": pass')
    b = hit('if cli == "claude" and req.mode == "write" and other: pass')
    assert a == b                            # editing the rest of the line keeps the place the same


def test_the_lists_of_agents_are_one_and_the_quota_readers_are_the_old_constant():
    from ccx import agents, config
    assert config.DELEGATE_AGENTS is agents.NAMES
    assert config.AGENTS == tuple(a.name for a in agents.all_adapters() if a.quota_readable)
