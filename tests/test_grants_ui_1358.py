"""#1358 PR 3 of 4: the dashboard's person-check effect points, with the verifier "unavailable".

While desktop-agent mode (`ui.agent_friendly`) is on, every button and write that needs a person check (design v4,
section 1b: spend, write mode, merge, accept, verify, undo, budget up, chat, a board or workbench reply, a memory yes)
is only shown to copy, and a direct call to its /api route is refused and recorded. Stop and handoff keep the two
clicks. A budget button may still lower the limit, never raise it (checked in the queue's own lock). Desktop-agent
mode can be turned on from the page, but only turned off from a terminal. With the switch off nothing changes.
"""
import contextlib
import json
import os
import platform
import re
import threading
from unittest import mock

import pytest

from ccx import cli, config, oslock, pagebuttons, personcheck, settings, ui
from ccx import queue as wq
from ccx.config import Paths
from test_ccx import Env
from test_ui import put_run
from test_ui_agent_mode_1356 import agent_words, server  # noqa: F401 - reuse the live HTTP fixture
from test_ui_board import post
from test_ui_conv import machine_six
from test_ui_runs import HeadlessBrowser, request

KINDS = {
    ("ccx", "verify", "r1", "--ok", "1"): "verify",
    ("ccx", "q", "done", "q1", "--ok", "1"): "accept",
    ("ccx", "q", "accept", "q1"): "merge",
    ("ccx", "undo", "r1"): "undo",
    ("ccx", "resume", "r1"): "spend",
    ("ccx", "run", "--to", "codex", "x"): "spend",
    ("ccx", "q", "--cwd", "/w", "resume"): "spend",
    ("ccx", "q", "--cwd", "/w", "run", "--retry", "q1"): "spend",
    ("ccx", "run", "--mode", "write", "--to", "codex", "x"): "write_mode",
    ("ccx", "run", "--to", "codex", "--mode=write", "x"): "write_mode",
    ("ccx", "stop", "r1"): None,
    ("ccx", "handoff", "--to", "codex"): None,
    ("ccx", "q", "budget", "{usd}", "--cwd", "/w"): None,     # lowering keeps two clicks; raising: see below
}


def events(p: Paths) -> list[dict]:
    try:
        lines = p.ledger.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return []
    rows = [json.loads(x) for x in lines if x.strip()]
    return [r for r in rows if r.get("type") == "person_check_refused"]


class TestPersonCheckStatus(Env):
    def test_unavailable_until_it_is_switched_on_with_a_reason(self):
        out = personcheck.status()
        self.assertIs(out["available"], False)
        self.assertIn(out["why"], ("not_windows", "old_windows", "off"))

    def test_reasons(self):
        self.assertEqual(personcheck.status(system="Darwin", build=None),
                         {"available": False, "why": "not_windows"})
        self.assertEqual(personcheck.status(system="Windows", build=19045),
                         {"available": False, "why": "old_windows"})
        self.assertEqual(personcheck.status(system="Windows", build=26300),
                         {"available": False, "why": "off"})

    def test_no_verifier_until_it_is_switched_on(self):
        self.assertIsNone(personcheck.verifier())

    def test_platform_is_read_when_not_given(self):
        with mock.patch.object(platform, "system", return_value="Linux"):
            self.assertEqual(personcheck.status()["why"], "not_windows")


class TestKinds(Env):
    def test_each_effect_point_has_its_kind(self):
        for argv, kind in KINDS.items():
            self.assertEqual(pagebuttons.person_kind(list(argv)), kind, argv)

    def test_kinds_are_the_guards_own(self):
        from ccx import grants
        for kind in {k for k in KINDS.values() if k}:
            self.assertEqual(grants.NEEDS[kind], "verified", kind)

    def test_buttons_carry_their_kind_on_and_off(self):
        self.assertEqual(pagebuttons._btn("b", ["ccx", "q", "accept", "q1"])["person"], "merge")
        self.assertIsNone(pagebuttons._btn("b", ["ccx", "stop", "r1"])["person"])


class Server(Env):
    workbench = False

    def setUp(self):
        super().setUp()
        self.p = Paths(self.hub)
        (self.work / ".git").mkdir()
        put_run(self.hub, "r1", self.work)
        self.srv = ui.UI(self.p, idle_s=30, workbench=self.workbench, parse=cli.parse)
        self.t = threading.Thread(target=self.srv.serve, daemon=True)
        self.t.start()

    def tearDown(self):
        self.srv.stop()
        self.t.join(5)
        super().tearDown()

    def agent_mode(self, on: bool):
        settings.set_setting(self.p, "ui.agent_friendly", "on" if on else "off")

    def offer(self, argv):
        """find_button answers this one button, whatever the page asks for."""
        b = pagebuttons._btn("b_x", argv)
        return mock.patch.object(ui.UI, "find_button", lambda self, want: b)


WANT = {"project": "p", "task": "t", "piece": None, "btn": "a0"}
NEVER = mock.patch.object(ui, "execute", side_effect=AssertionError("must not run"))


class TestAgentModeButtons(Server):
    def test_every_person_kind_is_copy_only_and_recorded(self):
        self.agent_mode(True)
        with NEVER:
            for argv, kind in KINDS.items():
                if kind is None:
                    continue
                with self.offer(list(argv)):
                    code, out = post(self.srv, "/api/act/prepare", WANT)
                self.assertEqual(code, 403, argv)
                self.assertEqual(out["error"], "person_check_unavailable")
                self.assertEqual(out["kind"], kind)
                self.assertTrue(out["copy"].startswith("ccx "), out)
                self.assertNotIn("nonce", out)
        rows = events(self.p)
        self.assertEqual(len(rows), sum(1 for k in KINDS.values() if k))
        self.assertTrue(all(r["route"] == "/api/act/prepare" and r["why"] for r in rows))

    def test_a_nonce_from_before_the_switch_is_refused(self):
        with self.offer(["ccx", "verify", "r1", "--ok", "1"]):
            code, prep = post(self.srv, "/api/act/prepare", WANT)
        self.assertEqual(code, 200, prep)
        self.agent_mode(True)
        with NEVER:
            code, out = post(self.srv, "/api/act/run", {"nonce": prep["nonce"]})
        self.assertEqual((code, out["error"]), (403, "person_check_unavailable"))
        self.agent_mode(False)
        with NEVER:                                     # dropped, not kept for later
            self.assertEqual(post(self.srv, "/api/act/run", {"nonce": prep["nonce"]})[0], 409)
        self.assertEqual([r["route"] for r in events(self.p)], ["/api/act/run"])

    def test_stop_keeps_two_clicks(self):
        self.agent_mode(True)
        calls = []
        fake = lambda p, argv, background: calls.append(argv) or {"exit": 0, "ok": True, "out": "{}"}
        with self.offer(["ccx", "stop", "r1"]), mock.patch.object(ui, "execute", fake):
            code, prep = post(self.srv, "/api/act/prepare", WANT)
            self.assertEqual(code, 200, prep)
            self.assertEqual(post(self.srv, "/api/act/run", {"nonce": prep["nonce"]})[0], 200)
        self.assertEqual(calls, [["ccx", "stop", "r1"]])
        self.assertEqual(events(self.p), [])

    def test_off_changes_nothing(self):
        calls = []
        fake = lambda p, argv, background: calls.append(argv) or {"exit": 0, "ok": True, "out": "{}"}
        with self.offer(["ccx", "verify", "r1", "--ok", "1"]), mock.patch.object(ui, "execute", fake):
            code, prep = post(self.srv, "/api/act/prepare", WANT)
            self.assertEqual(code, 200, prep)
            self.assertEqual(post(self.srv, "/api/act/run", {"nonce": prep["nonce"]})[0], 200)
        self.assertEqual(calls, [["ccx", "verify", "r1", "--ok", "1"]])

    def test_budget_button_may_only_lower(self):
        self.agent_mode(True)
        calls = []
        fake = lambda p, argv, background: calls.append(argv) or {"exit": 0, "ok": True, "out": "{}"}
        argv = ["ccx", "q", "budget", "{usd}", "--cwd", str(self.work)]
        with self.offer(argv), mock.patch.object(ui, "execute", fake):
            code, prep = post(self.srv, "/api/act/prepare", {**WANT, "fill": {"usd": "5"}})
            self.assertEqual(code, 200, prep)
            self.assertIn("--lower-only", prep["cmd"])
            self.assertEqual(post(self.srv, "/api/act/run", {"nonce": prep["nonce"]})[0], 200)
        self.assertIn("--lower-only", calls[0])

    def test_budget_button_off_is_unchanged(self):
        argv = ["ccx", "q", "budget", "{usd}", "--cwd", str(self.work)]
        with self.offer(argv):
            code, prep = post(self.srv, "/api/act/prepare", {**WANT, "fill": {"usd": "5"}})
        self.assertEqual(code, 200, prep)
        self.assertNotIn("--lower-only", prep["cmd"])


class TestAgentModeWrites(Server):
    def test_chat_say_and_memory_yes_are_refused_before_anything_else(self):
        self.agent_mode(True)
        cases = [("/api/chat/prepare", {"project": "nowhere", "text": "hi"}, "spend"),
                 ("/api/chat/run", {"nonce": "x"}, "spend"),
                 ("/api/say/prepare", {"project": "nowhere", "thread": "t", "text": "hi"}, "say"),
                 ("/api/say/run", {"nonce": "x"}, "say"),
                 ("/api/suggestion", {"id": 1, "accept": True}, "memory")]
        with NEVER, mock.patch.object(ui.UI, "run_say", side_effect=AssertionError("must not write")), \
                mock.patch.object(ui.UI, "run_chat", side_effect=AssertionError("must not run")):
            for path, body, kind in cases:
                code, out = post(self.srv, path, body)
                self.assertEqual((code, out.get("error"), out.get("kind")), (403, "person_check_unavailable", kind),
                                 path)
        self.assertEqual([r["route"] for r in events(self.p)], [c[0] for c in cases])

    def test_memory_no_is_still_allowed(self):
        self.agent_mode(True)
        code, out = post(self.srv, "/api/suggestion", {"id": 1, "accept": False})
        self.assertNotEqual(out.get("error"), "person_check_unavailable")

    def test_off_from_the_page_is_refused_on_is_allowed(self):
        path = "/api/agent-friendly"
        self.assertEqual(post(self.srv, path, {"enabled": True})[0], 200)
        code, out = post(self.srv, path, {"enabled": False})
        self.assertEqual(code, 403)
        self.assertEqual(out["error"], "off_from_terminal")
        self.assertEqual(out["copy"], "ccx config set ui.agent_friendly off")
        self.assertIs(self.srv.agent_settings()["enabled"], True)

    def test_person_check_route(self):
        from test_ui_runs import request
        status, body = request(self.srv, "/api/person-check")
        self.assertEqual(status, 200)
        self.assertIs(body["available"], False)
        self.assertIn(body["why"], ("not_windows", "old_windows", "off"))
        self.assertEqual(request(self.srv, "/api/person-check", token=False)[0], 403)


class TestWorkbench(Server):
    workbench = True

    def test_workbench_writes_are_refused(self):
        self.agent_mode(True)
        boom = mock.Mock(side_effect=AssertionError("must not reach the clerk"))
        with mock.patch.object(self.srv.clerk, "prepare", boom), mock.patch.object(self.srv.clerk, "confirm", boom):
            for path in ("/api/workbench/prepare", "/api/workbench/confirm"):
                code, out = post(self.srv, path, {"nonce": "x"})
                self.assertEqual((code, out.get("error")), (403, "person_check_unavailable"), path)
        self.assertEqual(len(events(self.p)), 2)


class TestLowerOnly(Env):
    def test_raise_is_refused_in_the_queue_lock(self):
        wq.set_budget(self.work, 3.0)
        with self.assertRaises(wq.BudgetRaise):
            wq.set_budget(self.work, 5.0, lower_only=True)
        self.assertEqual(wq.load(self.work)["budget_usd"], 3.0)
        wq.set_budget(self.work, 2.0, lower_only=True)
        self.assertEqual(wq.load(self.work)["budget_usd"], 2.0)

    def test_from_no_limit_any_limit_is_lower(self):
        wq.set_budget(self.work, 4.0, lower_only=True)
        self.assertEqual(wq.load(self.work)["budget_usd"], 4.0)

    def test_cli(self):
        self.assertEqual(self.ccx("q", "--cwd", str(self.work), "budget", "3").returncode, 0)
        r = self.ccx("q", "--cwd", str(self.work), "budget", "5", "--lower-only")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(json.loads(r.stdout)["refused"], "raise")
        self.assertEqual(wq.load(self.work)["budget_usd"], 3.0)
        self.assertEqual(self.ccx("q", "--cwd", str(self.work), "budget", "1", "--lower-only").returncode, 0)


def test_page_strings_and_script():
    words = json.loads(ui._static("agent-strings.json"))
    assert "这不能证明是你本人" in words["zh"]["af_not_you"]
    assert "cannot prove" in words["en"]["af_not_you"]
    js = ui._static("agent.js").decode()
    assert "/api/person-check" in js and "af_not_you" in js and "person_check_unavailable" in js


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
@pytest.mark.parametrize("lang", ["zh", "en"])
def test_copy_only_in_browser(server, tmp_path, lang, monkeypatch):
    root = tmp_path / "project"
    (root / ".git").mkdir(parents=True)
    put_run(server.p.hub, "one", root)
    (server.p.runs / "one" / "undo.json").write_text("{}", encoding="utf-8")
    put_run(server.p.hub, "write", root, kind="needs_write")
    put_run(server.p.hub, "retry", root, kind="timeout")
    put_run(server.p.hub, "queued", root)
    wq.add(root, "Queue", "task")
    wq.update(root, "q1", status="unverified", run="queued", worktree=str(tmp_path / "wt"))
    wq.set_budget(root, 10)
    machine_six(root)
    settings.set_setting(server.p, "ui.lang", lang)
    settings.set_setting(server.p, "ui.agent_friendly", "on")
    table = agent_words()[lang]
    # Keep the real gate, handler, preview and nonce. Record every attempt to cross the process boundary.
    execute = mock.Mock(return_value={"ok": True, "exit": 0})
    chat = mock.Mock(side_effect=AssertionError("must not launch chat"))
    monkeypatch.setattr(ui, "execute", execute)
    monkeypatch.setattr(ui, "execute_chat", chat)
    status, data = request(server, "/api/data")
    assert status == 200
    protected = []
    for project in data["projects"]:
        for task in project["tasks"]:
            for item in [task, *ui._walk(task["pieces"])]:
                actions = (item.get("act") or {}).get("buttons", [])
                protected.extend(b for b in actions + item["ctl"] if b.get("person"))
    assert {b["person"] for b in protected} == {kind for kind in KINDS.values() if kind}

    browser = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path / "profile")
    try:
        browser.call("Page.navigate", {"url": server.url})
        browser.wait_for("!!document.querySelector('#progress p') && !!document.querySelector('#tasks button')")
        evaluate = browser.evaluate
        assert evaluate("document.documentElement.lang") == lang
        # Each copy-only command carries its own warning. Only the budget still has a preview button.
        copies = evaluate("""[...document.querySelectorAll('#decisions code, #tasks code')].map(el =>
            [el.textContent, el.previousElementSibling.textContent])""")
        for b in protected:
            assert [b["cmd"], table["af_not_you"]] in copies
        assert evaluate("document.querySelector('#preview button, #decisions button, #compose button') === null")
        assert evaluate("document.querySelectorAll('#tasks button').length") == 1
        for selector, commands in (("#draft", ["ccx run --to codex", "ccx run --to claude"]),
                                   ("#decisions textarea", ["ccx reply"])):
            evaluate(f"window.field = document.querySelector('{selector}'); true")
            for text in ("Read the file", "$(unsafe)"):
                evaluate(f"field.value = {json.dumps(text)}; field.dispatchEvent(new Event('input', {{bubbles:true}}))")
                scope = "field.closest('article, #compose')"
                assert evaluate(f"{scope}.querySelector('button') === null")
                assert table["af_not_you"] in evaluate(f"{scope}.innerText")
                browser.wait_for(f"{scope}.querySelector(':scope > div > :is(p,pre)') !== null")
                drafts = evaluate(f"[...{scope}.querySelectorAll('pre')].map(el => el.textContent)")
                if text == "$(unsafe)":
                    assert not drafts and table["af_manual"] in evaluate(f"{scope}.innerText")
                else:
                    assert len(drafts) == len(commands)
                    for cmd in commands:
                        # The project folder is written with forward slashes (every shell keeps them, ccx accepts them)
                        assert any(s.startswith(cmd) and str(root).replace("\\", "/") in s and text in s for s in drafts)
                        assert all("\\" not in s for s in drafts)
        execute.assert_not_called()
        chat.assert_not_called()
        evaluate("document.querySelector('#tasks input').value = '5'; document.querySelector('#tasks button').click()")
        browser.wait_for("!!document.querySelector('#preview button') && !refresh.disabled")
        assert evaluate("preview.querySelector('pre').textContent").endswith("--lower-only")
        assert evaluate("preview.querySelector('button').textContent") == table["af_confirm"]
        execute.assert_not_called()
        evaluate("preview.querySelector('button').click()")
        browser.wait_for("!refresh.disabled")
        assert table["af_ran"] in evaluate("receipt.textContent")
        evaluate("document.querySelector('#mode button').click()")
        browser.wait_for("!refresh.disabled")
        assert table["af_off_terminal"] in evaluate("receipt.textContent")
        assert "ccx config set ui.agent_friendly off" in evaluate("receipt.textContent")
        assert server.agent_settings()["enabled"] is True
        assert evaluate("preview.querySelector('button') === null")
        execute.assert_called_once_with(server.p, ["ccx", "q", "budget", "5.00", "--cwd", str(root), "--lower-only"],
                                        background=False)
        chat.assert_not_called()
    finally:
        browser.close()


# ---- review round 1 of #1389


class TestReviewRound1(Server):
    def test_every_runnable_button_is_classified(self):
        self.assertEqual(set(pagebuttons.PERSON_KINDS), set(pagebuttons.RUNS))
        for key, kind in pagebuttons.PERSON_KINDS.items():
            self.assertTrue(kind is None or kind in ("verify", "accept", "merge", "undo", "spend"), key)
        self.assertEqual({k for k, v in pagebuttons.PERSON_KINDS.items() if v is None},
                         {("stop",), ("handoff",), ("q", "budget")})

    def test_an_unclassified_runnable_button_needs_a_person(self):
        with mock.patch.dict(pagebuttons.RUNS, {("brandnew",): "record"}):
            self.assertEqual(pagebuttons.person_kind(["ccx", "brandnew", "x"]), "spend")

    def test_budget_nonce_from_before_the_switch_runs_lower_only(self):
        calls = []
        fake = lambda p, argv, background: calls.append(argv) or {"exit": 0, "ok": True, "out": "{}"}
        with self.offer(["ccx", "q", "budget", "{usd}", "--cwd", str(self.work)]), mock.patch.object(ui, "execute", fake):
            code, prep = post(self.srv, "/api/act/prepare", {**WANT, "fill": {"usd": "5"}})
            self.assertEqual(code, 200, prep)
            self.assertNotIn("--lower-only", prep["cmd"])
            self.agent_mode(True)
            self.assertEqual(post(self.srv, "/api/act/run", {"nonce": prep["nonce"]})[0], 200)
        self.assertEqual(calls[0][-1], "--lower-only")

    def test_a_failed_refusal_record_still_refuses(self):
        self.agent_mode(True)
        with NEVER, self.offer(["ccx", "q", "accept", "q1"]), \
                mock.patch.object(ui.ledger, "append_event", side_effect=OSError("disk full")):
            code, out = post(self.srv, "/api/act/prepare", WANT)
        self.assertEqual((code, out["error"]), (403, "person_check_unavailable"))

    def test_a_broken_config_refuses_person_kinds(self):
        """The gate fails closed: a settings file it cannot read counts as desktop-agent mode on."""
        self.p.settings.parent.mkdir(parents=True, exist_ok=True)
        self.p.settings.write_text("[ui\nagent_friendly = = on\n", encoding="utf-8")
        with NEVER, self.offer(["ccx", "verify", "r1", "--ok", "1"]):
            code, out = post(self.srv, "/api/act/prepare", WANT)
        self.assertEqual((code, out["error"]), (403, "person_check_unavailable"))
        calls = []
        fake = lambda p, argv, background: calls.append(argv) or {"exit": 0, "ok": True, "out": "{}"}
        with self.offer(["ccx", "stop", "r1"]), mock.patch.object(ui, "execute", fake):
            code, prep = post(self.srv, "/api/act/prepare", WANT)
            self.assertEqual(code, 200, prep)                         # stop is never gated

    def test_turning_on_when_on_writes_nothing(self):
        self.agent_mode(True)
        with mock.patch.object(settings, "set_setting", side_effect=AssertionError("no rewrite")):
            self.assertEqual(post(self.srv, "/api/agent-friendly", {"enabled": True})[0], 200)


class TestAtomicSettings(Env):
    def test_settings_are_replaced_never_truncated(self):
        import os
        from pathlib import Path
        p = Paths(self.hub)
        settings.set_setting(p, "ui.agent_friendly", "on")
        seen = []
        real = os.replace
        def spy(src, dst):
            seen.append(Path(dst).read_text(encoding="utf-8"))      # the old file is whole until the swap
            return real(src, dst)
        with mock.patch.object(settings.os, "replace", side_effect=spy):
            settings.set_setting(p, "ui.lang", "zh")
        self.assertEqual(len(seen), 1)
        self.assertIn("agent_friendly = true", seen[0])
        cfg = config.load_config(p)
        self.assertIs(cfg["ui"]["agent_friendly"], True)
        self.assertEqual(cfg["ui"]["lang"], "zh")
        self.assertEqual([x.name for x in p.settings.parent.iterdir() if x.name.startswith(p.settings.name + ".")], [])


class TestWorkbenchKinds(Server):
    workbench = True

    def test_reply_is_say_and_a_bad_body_is_refused_too(self):
        self.agent_mode(True)
        boom = mock.Mock(side_effect=AssertionError("must not reach the clerk"))
        with mock.patch.object(self.srv.clerk, "prepare", boom), mock.patch.object(self.srv.clerk, "confirm", boom):
            code, out = post(self.srv, "/api/workbench/prepare", {"action": "reply", "text": "hi"})
            self.assertEqual((code, out.get("kind")), (403, "say"))
            code, out = post(self.srv, "/api/workbench/prepare", [1, 2])
            self.assertEqual((code, out.get("error")), (403, "person_check_unavailable"))


def test_copy_draft_refuses_invisible_and_backslash_characters():
    js = ui._static("agent.js").decode()
    rule, = (line for line in js.splitlines() if "[cwd, text].some(" in line)
    assert "\\p{Cc}" in rule
    assert "\\p{Cf}" in rule and "\\\\" in rule and "\\\\$" not in rule


# ---- review round 2 of #1389


class TestSettingsWriteEdges(Env):
    def setUp(self):
        super().setUp()
        self.p = Paths(self.hub)
        settings.set_setting(self.p, "ui.agent_friendly", "on")
        self.before = self.p.settings.read_text(encoding="utf-8")

    def leftovers(self):
        return [x.name for x in self.p.settings.parent.iterdir() if x.name.startswith(self.p.settings.name + ".")]

    def test_a_failed_replace_leaves_the_old_file_and_no_temp(self):
        with mock.patch.object(settings.os, "replace", side_effect=OSError("no")):
            with self.assertRaises(OSError):
                settings.set_setting(self.p, "ui.lang", "zh")
        self.assertEqual(self.p.settings.read_text(encoding="utf-8"), self.before)
        self.assertEqual(self.leftovers(), [])

    def test_windows_retries_a_busy_file_then_gives_up(self):
        import os
        def unlocked(*_):                    # the name alone gives this machine no Windows lock (#1401)
            return contextlib.nullcontext()
        real, tries = os.replace, []
        def busy_twice(src, dst):
            tries.append(1)
            if len(tries) <= 2:
                raise PermissionError("in use")
            return real(src, dst)
        with mock.patch.object(oslock, "hold", unlocked), mock.patch.object(settings.os, "name", "nt"), \
                mock.patch.object(settings.time, "sleep"), mock.patch.object(settings.os, "replace", side_effect=busy_twice):
            settings.set_setting(self.p, "ui.lang", "zh")
        self.assertEqual(len(tries), 3)
        self.assertEqual(config.load_config(self.p)["ui"]["lang"], "zh")
        with mock.patch.object(oslock, "hold", unlocked), mock.patch.object(settings.os, "name", "nt"), \
                mock.patch.object(settings.time, "sleep"), mock.patch.object(settings.os, "replace", side_effect=PermissionError("in use")):
            with self.assertRaises(PermissionError):
                settings.set_setting(self.p, "ui.lang", "en")
        self.assertEqual(config.load_config(self.p)["ui"]["lang"], "zh")
        self.assertEqual(self.leftovers(), [])

    @pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")
    def test_the_file_mode_is_kept(self):
        os.chmod(self.p.settings, 0o644)
        settings.set_setting(self.p, "ui.lang", "zh")
        self.assertEqual(os.stat(self.p.settings).st_mode & 0o777, 0o644)

    @pytest.mark.skipif(os.name == "nt", reason="file symlinks need privileges on Windows")
    def test_a_linked_settings_file_stays_a_link(self):
        real = self.p.settings.parent / "elsewhere.toml"
        os.replace(self.p.settings, real)
        os.symlink(real, self.p.settings)
        settings.set_setting(self.p, "ui.lang", "zh")
        self.assertTrue(self.p.settings.is_symlink())
        self.assertIn('lang = "zh"', real.read_text(encoding="utf-8"))


# ---- review round 3 of #1389: which folders get forward slashes, and which are left for the person to write out

FOLDERS = {"D:\\work\\p": "D:/work/p", "D:/work/p": "D:/work/p", "\\\\srv\\share\\p": "//srv/share/p",
           "/tmp/p": "/tmp/p", "/tmp/a\\b": None, "a\\b": None, "/tmp/$(x)": None, "/tmp/a&b": None, "/tmp/a & b": "/tmp/a & b"}


def test_only_windows_shaped_folders_are_converted():
    js = ui._static("agent.js").decode()
    windows = re.compile(re.search(r"const cwd = /(.+)/\.test\(path\)", js)[1])
    converted = {f for f in FOLDERS if windows.search(f)}
    assert converted == {"D:\\work\\p", "D:/work/p", "\\\\srv\\share\\p"}


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
def test_copy_draft_folders_in_browser(server, tmp_path):
    js = ui._static("agent.js").decode().replace("\r\n", "\n")
    source = re.search(r"\n  function copyDraft\(.*?\n  }\n", js, re.S)[0]
    browser = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path / "profile")
    try:
        browser.call("Page.navigate", {"url": server.url})
        browser.wait_for("document.readyState === 'complete'")
        for folder, shown in FOLDERS.items():
            got = browser.evaluate("""(() => {
                const t = key => key;
                const add = (parent, tag, text = "") => {
                    const el = parent.appendChild(document.createElement(tag)); el.textContent = text; return el; };
                %s
                const box = document.createElement("div");
                copyDraft(box, %s, "hi", cwd => ["ccx run" + cwd]);
                return [...box.children].map(el => el.textContent);
            })()""" % (source, json.dumps(folder)))
            assert got == (["af_manual"] if shown is None else [f'ccx run --cwd "{shown}" -- "hi"']), folder
    finally:
        browser.close()
