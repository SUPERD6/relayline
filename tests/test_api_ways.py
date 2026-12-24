"""The one interface (docs/api.md) from where it is called: the command line, the web page, and who may go past it."""
import ast
import http.client
import json
import os
import re
import subprocess
import sys
import threading
import time
import tomllib
from pathlib import Path
from unittest import mock

from ccx import api, apispec, ui, viewdata
from ccx.config import Paths
from test_api_starts import Calls
from test_api_writes import writes

ROOT = Path(__file__).resolve().parent.parent
SPEC = apispec.load()
TERMINAL = {"CCX_LEAD": "user"}


class TestTheCommandLine(Calls):
    def line(self, name, args="{}", *, stdin=None, code=0, trial=True, **env):
        r = subprocess.run([sys.executable, str(ROOT / "ccx.py"), "api", "v1", name, *([args] if args is not None else []), *["--trial"] * trial],
                           cwd=self.work, env={**self.env, **TERMINAL, **env}, capture_output=True, input=stdin if stdin is None else stdin.encode("utf-8", "surrogatepass"))
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        out = json.loads(r.stdout.decode("utf-8"))
        if name in SPEC["calls"]:
            self.assertEqual(apispec.answer_faults(SPEC, name, out), [])
        return out.get("data") or out["error"]

    def test_from_a_wish_to_a_result_and_back(self):
        """Every step a person takes, each a program of its own: nothing is kept but what is on the disk."""
        plan = self.line("plan", json.dumps({"wish": {"task": "add x to a.py", "to": {"agent": "codex"}, "mode": "write"}, "project": self.pid}))["plan"]
        jid = self.line("start", json.dumps({"plan": plan["id"], "request_id": "1"}), FAKE_WRITE="a.py=x = 1")["done"]["job"]["id"]
        row = self.ended(jid)
        self.assertEqual([r["id"] for r in self.line("look", None)["jobs"]], [jid])
        self.assertIn("a.py", json.dumps(self.line("job", "-", stdin=json.dumps({"id": jid}))))
        asked = json.dumps({"job": jid, "seen": row["rev"], "request_id": "2"})
        waits = self.line("undo", asked, code=4)["done"]
        self.assertTrue((self.work / "a.py").exists())
        done = self.line("confirm", json.dumps({"token": waits["confirm"]["token"]}))["done"]
        self.assertEqual((waits["did"], done["did"], (self.work / "a.py").exists()), (False, True, False))
        self.assertTrue(self.line("undo", asked)["done"]["did"])               # the same request once more: how it stands
        self.assertEqual(self.steps(jid), {("undone", "line")})

    def steps(self, jid):
        return {(s["what"], s["who"]) for s in self.ask("job", id=jid)["steps"] if s["what"] == "undone"}

    def test_what_is_turned_down(self):
        for args, stdin in (("{", None), ("[1]", None), ("-", '"x"'), ('{"nope": 1}', None), ("[" * 100000, None)):
            self.assertEqual(self.line("look", *([args] if len(args) < 9999 else ["-"]), stdin=stdin or args, code=1)["code"], "bad_request")
        self.assertEqual(self.line("nothing", code=1)["code"], "bad_request")
        self.assertIn("--trial", self.line("look", code=1, trial=False)["say"])

    def test_what_comes_from_standard_input(self):
        """Always UTF-8, whatever this computer writes itself in; with the mark Windows puts first."""
        env = {"PYTHONIOENCODING": "cp1252", "PYTHONUTF8": "0"}
        args = {"wish": {"task": "把标题改成「早」", "to": {"agent": "codex"}, "mode": "write"}, "project": self.pid}
        self.assertEqual(self.line("plan", "-", stdin="\ufeff" + json.dumps(args, ensure_ascii=False), **env)["wish"]["task"], args["wish"]["task"])
        said = self.line("look", "-", stdin='{"lang": ', code=1, **env)
        self.assertEqual((said["code"], "not JSON" in said["say"]), ("bad_request", True))
        for odd in ('{"lang": "\ud800"}', '{"project": "\\ud800"}', "\ud800"):
            self.assertIn(self.line("look", "-", stdin=odd, code=1, **env)["code"], ("bad_request", "not_found"))

    def test_an_ai_that_types_is_an_ai(self):
        for env in ({"CCX_LEAD": "claude"}, {"CCX_ROLE": "subagent"}, {"CCX_DEPTH": "1"}):
            self.assertEqual(self.line("undo", '{"job": "x", "seen": "r", "request_id": "1"}', code=1, **env)["code"], "not_allowed")
            self.assertEqual([x["id"] for x in self.line("look", **env)["projects"]], [self.pid])        # its own folder's


class TestTheWebPage(Calls):
    def setUp(self):
        super().setUp()
        from ccx.commands.ui import _interface
        self.srv = ui.UI(self.p, api=lambda: _interface(self.p))
        threading.Thread(target=self.srv.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.httpd.server_close)
        self.addCleanup(self.srv.httpd.shutdown)

    def post(self, name, body, code=200, **headers):
        at = f"127.0.0.1:{self.srv.httpd.server_address[1]}"
        body = body if isinstance(body, str) else json.dumps({"trial": True, **body})
        c = http.client.HTTPConnection(at, timeout=60)
        c.request("POST", "/api/v1/" + name, body.encode(), {"X-CCX-Token": self.srv.token, "Origin": "http://" + at, "Content-Type": "application/json", **headers})
        r = c.getresponse()
        text = r.read()
        self.assertEqual(r.status, code, text)
        return json.loads(text)

    def test_what_it_asks_and_does(self):
        out = self.post("look", {})
        self.assertEqual((apispec.answer_faults(SPEC, "look", out), out["ok"], out["stage"]), ([], True, "trial"))
        plan = self.post("plan", {"wish": {"task": "add x " + "长" * 20000, "to": {"agent": "codex"}, "mode": "write"}, "project": self.pid})["data"]["plan"]
        with writes("a.py=x = 1"):
            jid = self.post("start", {"plan": plan["id"], "request_id": "1"})["data"]["done"]["job"]["id"]
        row = self.ended(jid)
        self.assertEqual(self.post("accept", {"job": jid, "seen": row["rev"], "ok": True, "request_id": "2"})["data"]["done"]["job"]["taken"], "yes")
        self.assertEqual(self.post("nothing", {})["error"]["code"], "bad_request")

    def test_a_page_that_asks_is_open(self):
        with mock.patch.object(self.srv, "beat", wraps=self.srv.beat) as beat:
            self.post("look", {})
        self.assertTrue(beat.called)

    def test_a_page_that_waits_holds_up_no_other(self):
        upto = self.post("look", {})["data"]["upto"]
        waits = threading.Thread(target=self.post, args=("changes", {"since": upto, "wait": 6}))
        waits.start()
        began = time.monotonic()
        self.post("look", {})
        self.assertTrue(waits.is_alive() or time.monotonic() - began > 6)
        waits.join()

    def test_only_from_the_page_itself(self):
        self.post("look", {}, 403, **{"X-CCX-Token": "x"})
        self.post("look", {}, 403, Origin="http://evil.example")
        self.post("look", {}, 415, **{"Content-Type": "text/plain"})
        self.post("look", "[]", 400)
        self.post("look", "[" * 100000, 400)

    def test_where_the_computer_checks_who_it_is(self):
        """With that setting on, the page does nothing a yes is needed for, as with its other buttons."""
        with mock.patch.object(ui.UI, "_read_agent_mode", return_value=True):
            self.assertTrue(self.post("look", {})["ok"])
            for name in ("start", "go_on", "accept", "undo", "answer", "confirm"):
                out = self.post(name, {})
                self.assertEqual((out["error"]["code"], apispec.answer_faults(SPEC, name, out)), ("not_allowed", []))
            self.assertEqual(self.post("stop", {})["error"]["code"], "bad_request")               # stopping is never held up


def test_nothing_starts_on_made_up_data(tmp_path):
    p = Paths(tmp_path)
    with mock.patch.object(viewdata, "is_demo", return_value=True):
        it = api.Api(p)
        assert it.call("look", {"trial": True}, api.Caller("person"))["made_up"] is True
        for name, args in (("start", {"plan": "x"}), ("stop", {"all": True}), ("confirm", {"token": "x"})):
            args |= {} if name == "confirm" else {"request_id": "1"}
            assert it.call(name, {**args, "trial": True}, api.Caller("person"))["error"]["code"] == "cannot"


def _imports():
    """{module: the ccx modules it imports, anywhere in it}"""
    out = {}
    for f in (ROOT / "ccx").rglob("*.py"):
        me = f.relative_to(ROOT).with_suffix("").as_posix().replace("/", ".")
        found = out.setdefault(me.removeprefix("ccx.").removesuffix(".__init__"), set())
        for n in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if isinstance(n, ast.Import):
                found |= {a.name.removeprefix("ccx.") for a in n.names}
            elif isinstance(n, ast.ImportFrom):
                mod = (n.module or "").removeprefix("ccx").lstrip(".")
                found |= {mod} | {f"{mod}.{a.name}".lstrip(".") for a in n.names}
    return out


def test_there_is_one_way_in():
    """What is behind the interface is used by the interface alone, and what is in front of it uses nothing else of ccx."""
    rule = tomllib.loads((ROOT / "scripts" / "layers.toml").read_text(encoding="utf-8"))["one_way"]
    imports = _imports()
    for me, found in imports.items():
        if me != "api" and me not in rule["behind"]:
            assert found & set(rule["behind"]) == set(), f"{me} goes past ccx/api.py"
    for me, also in rule["front"].items():
        past = {x for x in imports[me] if x in imports and x not in ("", "commands")} - {"api", *also}
        assert "api" in imports[me] and not past, f"{me} goes past ccx/api.py: {past}"
    known = {"api", *rule["behind"], *rule["front"], *rule["hands_over"]}
    assert {me for me, found in imports.items() if "api" in found} <= known, "a new module that uses the interface goes into `front`"
    offered = {"Api", "At", "Caller", "broke"}
    for me in (*rule["front"], *rule["hands_over"]):
        used = {x.partition(".")[2] for x in imports[me] if x.startswith("api.")}
        assert used <= offered, f"{me} takes from ccx/api.py what it does not offer: {used - offered}"
    for me, why in rule["not_yet"].items():
        assert me in imports and "api" not in imports[me] and why, f"{me} uses the interface by now: move it to `front`"


def test_a_page_asks_nothing_else():
    rule = tomllib.loads((ROOT / "scripts" / "layers.toml").read_text(encoding="utf-8"))["one_way"]
    there = {f.relative_to(ROOT / "ccx" / "ui_static").as_posix() for f in (ROOT / "ccx" / "ui_static").rglob("*") if f.is_file()}
    there = {f for f in there if not f.startswith("panels/")}
    assert there == {*rule["pages"], *rule["old_pages"]}, "a new page goes into `pages`; `old_pages` only gets shorter"
    for name in rule["pages"]:
        assert not past((ROOT / "ccx" / "ui_static" / name).read_text(encoding="utf-8")), name


def past(text):
    """What a page asks of its server beside the interface."""
    return set(re.findall(r"/api/([a-z0-9_-]*)", text)) - {"v1", "alive"}


def test_the_guard_sees_a_page_that_goes_past():
    assert past('fetch("/api/v1/look"); fetch(`/api/alive?hidden=1`)') == set()
    assert past('fetch("/api/overview"); get(base + "/api/" + name)') == {"overview", ""}
