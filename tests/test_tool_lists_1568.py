"""#1568: context sharing, the relay hint, notifications, the lead's model flag, the page's live view and the plugin
step of setup used to spell out which tools they know. They now ask the tool's adapter, or keep one named list where
the ability is really one of two programs. A made-up sixth tool is registered here: with readers it works in each
place with no edit to the core; without them the place says "not supported" where a person looks (a hook stays quiet).
The first table pins what the five real tools get: it passed before the change too.

That no new list of tool names is written in the core is tests/test_vendor_literals.py's check."""
from __future__ import annotations

import argparse
import dataclasses
import json
import time
from pathlib import Path

import pytest

SIXTH = "sixth"
FIVE = ("codex", "claude", "gemini", "dsh", "antigravity")


# ------------------------------------------------------------------ the five real tools: today's answers
def _packet(root: Path, source: str) -> None:
    folder = root / ".ccx" / "relay"
    folder.mkdir(parents=True, exist_ok=True)
    pid = "a" * 32
    (folder / f"{pid}.json").write_text(json.dumps(
        {"id": pid, "state": "quota_stopped", "source": source, "source_session": "s", "goal": "g",
         "captured_at": "2026-12-01T00:00:00Z", "workspace": str(root)}), encoding="utf-8")


def _hook_taken(who) -> bool:
    from ccx import notify
    events, _ = notify._hook(({}, {}), json.dumps({"who": who, "session": "s", "t": 1, "event": "Stop"}))
    return bool(events)


def _relay_choices() -> tuple[set, set]:
    from ccx.commands import relay
    top = argparse.ArgumentParser()
    relay.register(top.add_subparsers())
    sub = next(a for a in top._actions if isinstance(a, argparse._SubParsersAction)).choices["relay"]
    acts = next(a for a in sub._actions if isinstance(a, argparse._SubParsersAction)).choices
    pick = lambda name, opt: set(next(x for x in acts[name]._actions if opt in x.option_strings).choices)  # noqa: E731
    return pick("capture", "--source"), pick("continue", "--to")


@pytest.mark.parametrize("tool, read, hooks, relayed, flag, plugin", [
    ("codex", True, True, True, ["--model", "m"], True),
    ("claude", True, True, True, ["--model", "m"], True),
    ("gemini", False, False, False, [], False),
    ("dsh", True, False, False, [], False),
    ("antigravity", False, False, False, [], False),
])
def test_the_five_tools_get_what_they_got_before(tool, read, hooks, relayed, flag, plugin, tmp_path, monkeypatch,
                                                 capsys):
    from ccx import context_share, leadmodel, relay_hint, setup, sync
    from ccx.config import paths
    monkeypatch.setattr(context_share, "find", lambda *a, **k: None)
    _, meta = context_share.for_run(paths(), {}, tool, None, tmp_path)
    assert meta == {"source": None, "why": "the lead's session file was not found" if read else
                    f"lead is {tool}: no session file to read"}
    assert _hook_taken(tool) is hooks
    root = tmp_path.resolve()
    _packet(root, "codex" if tool == "claude" else "claude")
    assert (relay_hint.pending(root, tool) is not None) is relayed
    _packet(root, tool)
    assert (relay_hint.pending(root, "codex" if tool == "claude" else "claude") is not None) is relayed
    assert [tool in c for c in _relay_choices()] == [relayed, relayed]
    assert leadmodel.model_argv(tool, "m") == flag
    monkeypatch.setattr(sync, "plugin_tools", lambda: set())
    setup.install_plugins(setup.Wizard(False, False), [tool])
    assert ("Install the plugin with these commands?" in capsys.readouterr().out) is plugin


def _live(monkeypatch, tool: str, log: Path) -> dict:
    from ccx import ui
    from ccx.config import paths
    monkeypatch.setattr(ui, "_session_file", lambda rd, cli, sid: log)
    return ui.live(ui.Reader(paths()), {"run_id": "r1", "to": tool, "session_id": "s-1", "ts": time.time()})


@pytest.mark.parametrize("tool, tokens", [("codex", 1010), ("claude", 750), ("deepseek", 750), ("gemini", None),
                                          ("dsh", None), ("antigravity", None)])
def test_the_live_tokens_of_the_five_tools_are_what_they_were(tool, tokens, tmp_path, monkeypatch):
    """One file with a line of each format: a tool counts its own lines only (the deepseek provider: Claude Code's)."""
    log = tmp_path / "s-1.jsonl"
    codex = {"type": "event_msg", "payload": {"type": "token_count", "info": {"total_token_usage": {
        "input_tokens": 1000, "output_tokens": 10}}}}
    claude = {"type": "assistant", "message": {"id": "m1", "model": "x", "usage": {"input_tokens": 700,
                                                                                   "output_tokens": 50}}}
    log.write_text("".join(json.dumps(x) + "\n" for x in (codex, claude, claude)), encoding="utf-8")  # one message twice
    assert _live(monkeypatch, tool, log)["tokens"] == tokens


def test_a_turn_looks_at_the_same_tools_in_the_same_order(tmp_path, monkeypatch):
    from ccx import context_share
    from ccx.config import paths
    seen = []
    monkeypatch.setattr(context_share, "find", lambda agent, *a, **k: seen.append(agent))
    assert context_share.turn_delta(paths(), tmp_path, "user") == ""
    assert seen == ["claude", "codex", "deepseek"]
    seen.clear()
    context_share.turn_delta(paths(), tmp_path, "dsh:s1")
    assert seen == ["claude", "codex"]


# ------------------------------------------------------------------ a made-up sixth tool
def _dir() -> Path:
    from ccx.config import paths
    return paths().hub / "sixth-sessions"


def _find(root, exclude, session=None, home=None, since_mtime=None, unread=None, compressed=False):
    for f in sorted(_dir().glob("*.log")):
        if (f.stem == session) if session else (f.stem not in exclude):
            return f
    return None


def _shown(path, skip_sub=True):
    """Its own format: a line is `ask TEXT`, `file PATH` or `spent TOKENS`."""
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        kind, _, text = line.partition(" ")
        if kind in ("ask", "file"):
            out.append({"ts": path.stat().st_mtime, "who": "person" if kind == "ask" else SIXTH, "kind": kind,
                        "text": text})
    return out


def _spent(state, line):
    return {**state, "tokens": state["tokens"] + int(line.split()[1])} if line.startswith("spent ") else state


def __getattr__(name):                 # made when an adapter is asked, so the first tests run without the new fields
    if name == "SESSIONS":
        from ccx.sessions import Sessions
        return Sessions(find=_find, read=lambda f: {}, events=lambda *a, **k: ([], []),
                        session_file=lambda sid, home=None: _find(None, set(), sid), live_tokens=_spent,
                        latest_user=lambda f: next(e["text"] for e in _shown(f) if e["kind"] == "ask"))
    if name == "CONTEXT":
        from ccx.context_share import Reader
        return Reader(events=_shown)
    raise AttributeError(name)


def _register(monkeypatch, **fields):
    """The two steps of CONTRIBUTING: its adapter (the template's, renamed) and its name at the end of the list."""
    from ccx import agents, config
    from ccx.agents import _template
    from ccx.commands import memory as memory_commands
    ad = dataclasses.replace(_template.ADAPTER, name=SIXTH, label="Sixth CLI", can_lead=True, home=_dir, **fields)
    real, names = agents.get, (*FIVE, SIXTH)
    monkeypatch.setattr(agents, "get", lambda n: ad if n == SIXTH else real(n))
    monkeypatch.setattr(agents, "NAMES", names)
    monkeypatch.setattr(config, "DELEGATE_AGENTS", names)
    monkeypatch.setattr(memory_commands, "DELEGATE_AGENTS", names)       # imported there by name: handoff --to


@pytest.fixture
def unread(monkeypatch):
    """The sixth tool, whose adapter names no reader and no hook."""
    _register(monkeypatch)


@pytest.fixture
def hooked(monkeypatch):
    """The sixth tool with a session-start hook, and no reader."""
    _register(monkeypatch, start_hook="its settings")


@pytest.fixture
def sixth(monkeypatch):
    """The sixth tool with a hook and readers for its own session format, and one conversation of it."""
    _dir().mkdir(parents=True)
    (_dir() / "s-1.log").write_text("ask please rename parse to parse_rows\nfile parse.py\nspent 40\nspent 2\n",
                                    encoding="utf-8")
    _register(monkeypatch, start_hook="its settings", sessions=f"{__name__}:SESSIONS", context=f"{__name__}:CONTEXT")


def test_context_sharing_reads_the_sixth_tool_through_its_adapter(sixth, tmp_path):
    from ccx import context_share
    from ccx.config import paths
    text, meta = context_share.for_run(paths(), {}, SIXTH, "s-1", tmp_path)
    assert "please rename parse to parse_rows" in text and meta["source"].endswith("s-1.log")
    out = context_share.peek(paths(), SIXTH, tmp_path)
    assert out["ok"] and out["session"] == "s-1" and "parse_rows" in out["text"]
    line = context_share.turn_delta(paths(), tmp_path, "claude:me")
    assert "- sixth (" in line and "parse_rows" in line and "parse.py" in line
    assert context_share.turn_delta(paths(), tmp_path, "claude:me") == ""             # told once
    assert context_share.turn_delta(paths(), tmp_path, "sixth:me") == ""              # not its own


def test_the_persons_words_do_not_need_a_context_reader(sixth, monkeypatch, tmp_path):
    from ccx import agents, user_words
    from ccx.config import paths
    from ccx.delegate import Request
    ad = agents.get(SIXTH)
    real = agents.get
    monkeypatch.setattr(agents, "get", lambda n: dataclasses.replace(ad, context="") if n == SIXTH else real(n))
    req = Request(to="codex", brief="x", caller=SIXTH, lead_session="s-1", cwd=tmp_path)
    text, _ = user_words.capture(req, {"delegate": {"user_words": True}}, paths(), tmp_path, None)
    assert "please rename parse to parse_rows" in text


def test_the_lines_about_peek_name_the_tools_that_can_be_peeked_at(unread):
    """The sixth tool can lead and has no `context`: it writes on the board, and `ccx peek sixth` has nothing to show."""
    from ccx import board, sync
    rules = board.rules()
    assert "--to claude|codex|deepseek|sixth|all" in rules and "ccx peek claude|codex|deepseek`" in rules
    assert "ccx peek claude|codex|deepseek`" in sync.shared_line()


def test_context_sharing_says_it_cannot_read_a_tool_without_a_reader(unread, tmp_path):
    from ccx import context_share
    from ccx.config import paths
    text, meta = context_share.for_run(paths(), {}, SIXTH, "s-1", tmp_path)
    assert text == "" and meta["source"] is None and "sixth" in meta["why"]
    assert context_share.turn_delta(paths(), tmp_path, "claude:me") == ""             # a hook: quiet
    assert context_share.find(SIXTH, tmp_path) is None
    out = context_share.peek(paths(), SIXTH, tmp_path)
    assert out["ok"] is False and "not supported" in out["why"] and "Sixth CLI" in out["why"]


@pytest.mark.parametrize("tool, name", [("gemini", "Gemini CLI"), ("antigravity", "Antigravity")])
def test_peek_on_the_command_line_says_which_tool_is_not_supported(tool, name, tmp_path, capsys):
    from ccx import cli
    assert cli.main(["peek", tool, "--cwd", str(tmp_path)]) == 1
    why = json.loads(capsys.readouterr().out)["why"]
    assert "not supported" in why and name in why


def test_the_live_view_counts_the_sixth_tools_tokens(sixth):
    from ccx import ui
    from ccx.config import paths
    rec = {"run_id": "r1", "to": SIXTH, "session_id": "s-1", "ts": time.time(), "state": "running"}
    assert ui._lead_of_session(ui.Reader(paths()), "s-1", SIXTH)["agent"] == SIXTH
    piece = ui.piece_of_run(ui.Reader(paths()), rec, None, time.time(), "t")
    assert piece["tokens"] == 42 and "no_live_tokens" not in piece


@pytest.mark.parametrize("tool, name", [(SIXTH, "Sixth CLI"), ("gemini", "Gemini CLI"), ("claude", None),
                                        ("codex", None)])
def test_the_page_says_when_live_tokens_are_not_supported(unread, tool, name):
    from ccx import ui
    from ccx.config import paths
    rec = {"run_id": "r1", "to": tool, "ts": time.time(), "state": "running"}
    assert ui.piece_of_run(ui.Reader(paths()), rec, None, time.time(), "t").get("no_live_tokens") == name
    rec["state"] = "finished"
    assert "no_live_tokens" not in ui.piece_of_run(ui.Reader(paths()), rec, None, time.time(), "t")


def test_the_page_has_the_words_and_uses_them():
    from ccx import ui
    static = Path(ui.__file__).parent / "ui_static"
    words = json.loads((static / "strings.json").read_text(encoding="utf-8"))
    assert "not supported" in words["en"]["no_live_tokens"] and "不支持" in words["zh"]["no_live_tokens"]
    assert 't("no_live_tokens"' in (static / "app.js").read_text(encoding="utf-8")


def test_hook_rows_of_a_tool_with_hooks_are_taken(hooked):
    assert _hook_taken(SIXTH) is True


def test_hook_rows_of_a_tool_without_hooks_or_of_no_tool_are_left(unread):
    assert [_hook_taken(w) for w in (SIXTH, "nobody", None, ["claude"], {})] == [False] * 5


def test_the_relay_refuses_the_sixth_tool_and_its_hook_line_stays_quiet(hooked, tmp_path, capsys):
    """The relay starts a tool with flags written for two: any other is refused, and the help says so."""
    from ccx import cli, relay_hint
    root = tmp_path.resolve()
    _packet(root, "claude")
    assert relay_hint.pending(root, SIXTH) is None
    with pytest.raises(SystemExit):
        cli.main(["relay", "continue", "x", "--to", SIXTH, "--budget-seconds", "1"])
    assert "invalid choice: 'sixth'" in capsys.readouterr().err
    for action in ("capture", "continue"):
        with pytest.raises(SystemExit):
            cli.main(["relay", action, "--help"])
        assert "no other tool is supported" in " ".join(capsys.readouterr().out.split())


def test_a_model_the_sixth_tool_cannot_be_started_on_is_said(unread, tmp_path, monkeypatch, capsys):
    from ccx import cli
    from ccx.commands import memory as memory_commands
    from ccx.config import paths
    paths().user_tiers.parent.mkdir(parents=True, exist_ok=True)
    paths().user_tiers.write_text('[lead]\nmodel_by_task = true\nsixth = "big"\n[lead_by_task.easy]\n'
                                  'sixth = "small"\n', encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    def start(difficulty: str) -> str:
        cli.main(["handoff", f"text {difficulty}", "--to", SIXTH, "--by", "codex", "--difficulty", difficulty])
        return json.loads(capsys.readouterr().out)["start"]
    said = start("1")
    assert "not supported" in said and "Sixth CLI" in said and "small" in said
    assert "not supported" not in start("9")             # a hard task keeps the model it normally runs on: no flag

    monkeypatch.setattr(memory_commands, "transcript_handoff", lambda *a, **k: (tmp_path / "s-1.log", "what was done"))
    monkeypatch.setattr(memory_commands, "_suggest_quietly", lambda *a: [])
    monkeypatch.setattr("ccx.runners.bin_argv", lambda agent: [agent])
    cli.main(["fresh", "--as", SIXTH, "--b", "1", "--no-model"])
    assert "choose small in it yourself" in json.loads(capsys.readouterr().out)["next"]


def test_setup_says_the_plugin_is_not_for_the_sixth_tool(unread, monkeypatch, capsys):
    from ccx import setup, sync
    monkeypatch.setattr(sync, "plugin_tools", lambda: set())
    setup.install_plugins(setup.Wizard(False, False), [SIXTH])
    out = capsys.readouterr().out
    assert "Sixth CLI" in out and "not supported" in out and "Install the plugin" not in out


# ------------------------------------------------------------------ the lists that stay
def test_the_list_of_wired_tools_is_what_the_adapters_say():
    """config.py cannot ask the adapters (they import it): the list stays there and this holds the two together."""
    from ccx import agents, config
    assert config.AGENTS == tuple(a.name for a in agents.all_adapters() if a.start_hook)


def test_the_guard_no_longer_allows_the_lists_taken_out():
    """tests/test_vendor_literals.py fails on a new list of tool names; the places converted here are no longer
    among the ones it lets through."""
    import test_vendor_literals as guard
    listed = {(e["file"], e["code"]) for e in guard.allowed()}
    gone = {("ccx/context_share.py", "agent in ('claude', 'codex')"),
            ("ccx/context_share.py", "caller not in ('claude', 'codex', 'deepseek')"),
            ("ccx/context_share.py", "('claude', 'codex', 'deepseek')"), ("ccx/context_share.py", "dict keys 'dsh'"),
            ("ccx/relay_hint.py", "me not in ('claude', 'codex')"),
            ("ccx/relay_hint.py", "packet.get('source') not in ('claude', 'codex')"),
            ("ccx/commands/relay.py", "('claude', 'codex')"), ("ccx/commands/relay.py", "('codex', 'claude')"),
            ("ccx/notify.py", "who not in ('claude', 'codex')"), ("ccx/setup.py", "('claude', 'codex')")}
    assert not listed & gone
