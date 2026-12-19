"""#1358 PR 3 of 4: the dashboard's person-check effect points, with the verifier "unavailable".

While desktop-agent mode (`ui.agent_friendly`) is on, every button and write that needs a person check (design v4,
section 1b: spend, write mode, merge, accept, verify, undo, budget up, chat, a board or workbench reply, a memory yes)
is only shown to copy, and a direct call to its /api route is refused and recorded. Stop and handoff keep the two
clicks. A budget button may still lower the limit, never raise it (checked in the queue's own lock). Desktop-agent
mode can be turned on from the page, but only turned off from a terminal. With the switch off nothing changes.
"""
import json
import platform
import threading
from unittest import mock

from ccx import config, personcheck, ui
from ccx import queue as wq
from ccx.config import Paths
from test_ccx import Env
from test_ui import put_run
from test_ui_board import post

KINDS = {
    ("ccx", "verify", "r1", "--ok", "1"): "verify",
    ("ccx", "q", "done", "q1", "--ok", "1"): "accept",
    ("ccx", "q", "accept", "q1"): "merge",
    ("ccx", "undo", "r1"): "undo",
    ("ccx", "resume", "r1"): "spend",
    ("ccx", "run", "--to", "codex", "x"): "spend",
    ("ccx", "q", "--cwd", "/w", "resume"): "spend",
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
    def test_unavailable_in_this_version_with_a_reason(self):
        out = personcheck.status()
        self.assertIs(out["available"], False)
        self.assertIn(out["why"], ("not_windows", "old_windows", "not_built"))

    def test_reasons(self):
        self.assertEqual(personcheck.status(system="Darwin", build=None),
                         {"available": False, "why": "not_windows"})
        self.assertEqual(personcheck.status(system="Windows", build=19045),
                         {"available": False, "why": "old_windows"})
        self.assertEqual(personcheck.status(system="Windows", build=26300),
                         {"available": False, "why": "not_built"})

    def test_no_verifier_exists_yet(self):
        self.assertIsNone(personcheck.verifier())

    def test_platform_is_read_when_not_given(self):
        with mock.patch.object(platform, "system", return_value="Linux"):
            self.assertEqual(personcheck.status()["why"], "not_windows")


class TestKinds(Env):
    def test_each_effect_point_has_its_kind(self):
        for argv, kind in KINDS.items():
            self.assertEqual(ui.person_kind(list(argv)), kind, argv)

    def test_kinds_are_the_guards_own(self):
        from ccx import grants
        for kind in {k for k in KINDS.values() if k}:
            self.assertEqual(grants.NEEDS[kind], "verified", kind)

    def test_buttons_carry_their_kind_on_and_off(self):
        self.assertEqual(ui._btn("b", ["ccx", "q", "accept", "q1"])["person"], "merge")
        self.assertIsNone(ui._btn("b", ["ccx", "stop", "r1"])["person"])


class Server(Env):
    workbench = False

    def setUp(self):
        super().setUp()
        self.p = Paths(self.hub)
        (self.work / ".git").mkdir()
        put_run(self.hub, "r1", self.work)
        self.srv = ui.UI(self.p, idle_s=30, workbench=self.workbench)
        self.t = threading.Thread(target=self.srv.serve, daemon=True)
        self.t.start()

    def tearDown(self):
        self.srv.stop()
        self.t.join(5)
        super().tearDown()

    def agent_mode(self, on: bool):
        config.set_setting(self.p, "ui.agent_friendly", "on" if on else "off")

    def offer(self, argv):
        """find_button answers this one button, whatever the page asks for."""
        b = ui._btn("b_x", argv)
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
        self.assertIn(body["why"], ("not_windows", "old_windows", "not_built"))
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
