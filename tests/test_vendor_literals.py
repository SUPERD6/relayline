"""#1199: the core asks an adapter what a tool can do instead of spelling out tool names, so adding a tool is its
adapter file and one line in config.DELEGATE_AGENTS (tests/test_third_vendor.py). This check keeps it that way: in
ccx/ outside ccx/agents/, a line that compares with a tool's name (`agent == "codex"`, `"claude" != x`) or lists two
tool names side by side (`("claude", "codex")`, `in ["codex", "gemini"]`) must be in
tests/data/vendor_literals_allow.toml with a kind and a reason. Lines are matched by their text (stripped, comments
left out), not by number, so moving a line does not fail it.

A new such line fails with what to do; so does an allow-list entry whose line is gone from the code, so the list only
gets shorter. Kinds:
  list   - the old constant config.AGENTS, which a test below pins to the adapters. The one list of agents
           (config.DELEGATE_AGENTS) is not scanned at all: a new tool is added there with nothing to change here.
  own    - only that tool has this behaviour (its flags, output format, files, sandbox); it stays in the core.
  relay  - the quota relay, which works for Claude Code and Codex only (a decision of #1199); it stays.
  demo   - made-up data for `ccx ui --demo`.
  later  - should ask an adapter, but no step of #1199 has taken it yet; listed so it stays seen.
  step4  - reads a tool's own sessions or usage: moves to an adapter field in #1199 step 4, then leaves this list."""
from __future__ import annotations

import io
import re
import tokenize
import tomllib
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ALLOW = ROOT / "tests" / "data" / "vendor_literals_allow.toml"
KINDS = {"list", "own", "relay", "demo", "later", "step4"}
HOW = ("  ask the adapter instead (a field of ccx/agents/base.py: can_lead, quota_readable, lead_env, ...; see "
       "CONTRIBUTING.md, 'Adding an adapter'),\n  or, if only that tool behaves so, add the line to "
       "tests/data/vendor_literals_allow.toml as\n"
       "  [[allow]]\n  file = \"{file}\"\n  line = '''{line}'''\n"
       "  kind = \"own\"     # " + " | ".join(sorted(KINDS)) + " (the top of tests/test_vendor_literals.py says which)\n"
       "  why = \"<what only that tool does>\"")


def _names() -> tuple[str, ...]:
    from ccx.agents import NAMES
    return tuple(NAMES)


def _patterns(names) -> list[re.Pattern]:
    q = "|".join(map(re.escape, names))
    name = rf"""(["'])(?:{q})\1"""
    return [re.compile(rf"[=!]=\s*{name}"),                                   # x == "codex"
            re.compile(rf"{name}\s*[=!]="),                                   # "codex" == x
            re.compile(rf"""(["'])(?:{q})\1\s*,\s*(["'])(?:{q})\2""")]        # "claude", "codex" side by side


def _code_lines(text: str) -> list[str]:
    """Each line without its comment (tokenize knows a `#` inside a string is no comment)."""
    lines = text.splitlines()
    cut: dict[int, int] = {}
    try:
        for tok in tokenize.generate_tokens(io.StringIO(text).readline):
            if tok.type == tokenize.COMMENT:
                cut[tok.start[0]] = tok.start[1]
    except (tokenize.TokenError, IndentationError):
        pass
    return [line[:cut[i]] if i in cut else line for i, line in enumerate(lines, 1)]


def found() -> dict[tuple[str, str], list[int]]:
    """(file, stripped line) -> the line numbers it is on."""
    pats = _patterns(_names())
    out: dict[tuple[str, str], list[int]] = {}
    for f in sorted((ROOT / "ccx").rglob("*.py")):
        rel = f.relative_to(ROOT).as_posix()
        if rel.startswith("ccx/agents/"):
            continue
        for n, line in enumerate(_code_lines(f.read_text(encoding="utf-8")), 1):
            if rel == "ccx/config.py" and line.startswith("DELEGATE_AGENTS = "):
                continue        # the one list itself: a new tool is added there, with no entry here to change
            if any(p.search(line) for p in pats):
                out.setdefault((rel, line.strip()), []).append(n)
    return out


def allowed() -> list[dict]:
    return tomllib.loads(ALLOW.read_text(encoding="utf-8-sig")).get("allow", [])      # an editor's BOM is fine


def test_every_entry_has_a_file_a_line_a_kind_and_a_reason():
    seen = set()
    for i, e in enumerate(allowed()):
        where = f"tests/data/vendor_literals_allow.toml entry {i + 1} ({e.get('file')}: {e.get('line')!r})"
        assert set(e) <= {"file", "line", "kind", "why", "count"}, f"{where}: unknown keys {set(e)}"
        assert e.get("file") and e.get("line"), f"{where}: needs file and line"
        assert e.get("kind") in KINDS, f"{where}: kind must be one of {sorted(KINDS)}"
        assert str(e.get("why") or "").strip(), f"{where}: why is empty; say what only that tool does"
        assert (e["file"], e["line"]) not in seen, f"{where}: listed twice; use count = N for a line repeated N times"
        seen.add((e["file"], e["line"]))


def test_no_new_line_spells_out_a_tool_name():
    allow = {(e["file"], e["line"]): int(e.get("count", 1)) for e in allowed()}
    new = []
    for (file, line), at in found().items():
        if (file, line) not in allow:
            new.append(f"{file}:{at[0]}: {line}\n" + HOW.format(file=file, line=line))
        elif len(at) > allow[(file, line)]:
            new.append(f"{file}:{','.join(map(str, at))}: {line}\n  this line is there {len(at)} times, the allow list "
                       f"says count = {allow[(file, line)]}: ask the adapter in the new place, or raise count")
    assert not new, "a tool's name is spelled out in the core (#1199):\n\n" + "\n\n".join(new)


def test_every_allowed_line_is_still_there():
    """An entry whose line is gone (moved to an adapter field, or rewritten) is taken out: the list only shrinks."""
    have = found()
    gone = []
    for e in allowed():
        at = have.get((e["file"], e["line"]), [])
        if len(at) < int(e.get("count", 1)):
            gone.append(f"{e['file']}: {e['line']!r} ({e['kind']}): found {len(at)} time(s), count = "
                        f"{e.get('count', 1)}. If the line now asks the adapter, delete this entry; if it was only "
                        "reworded, put the new text in `line`")
    assert not gone, "tests/data/vendor_literals_allow.toml lists lines the code no longer has:\n" + "\n".join(gone)


def test_the_check_finds_what_it_is_for():
    """The patterns themselves, on lines made up here: a check that matches nothing would pass on anything."""
    pats = _patterns(("claude", "codex", "gemini"))
    hit = lambda s: any(p.search(s) for p in pats)          # noqa: E731
    for s in ('if agent == "codex":', "if 'claude' != who:", 'for a in ("claude", "codex"):',
              'x = ["codex", "gemini"]', 'if to in {"gemini", "claude"}:'):
        assert hit(s), s
    for s in ('if agent == "user":', 'name = "codex"', 'print("claude")', 'f(a, "codex")', 'd["claude"]'):
        assert not hit(s), s
    assert _code_lines('x = 1  # agent == "codex"\ns = "# == \'codex\'"\n') == ["x = 1  ", "s = \"# == 'codex'\""]


def test_the_lists_of_agents_are_one_and_the_quota_readers_are_the_old_constant():
    from ccx import agents, config
    assert config.DELEGATE_AGENTS is agents.NAMES
    assert config.AGENTS == tuple(a.name for a in agents.all_adapters() if a.quota_readable)
