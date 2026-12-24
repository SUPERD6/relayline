"""The one interface (docs/api.md) from where it is called: the command line, the web page, and who may go past it."""
import ast
import http.client
import json
import os
import re
import subprocess
import sys
import threading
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
                           cwd=self.work, env={**self.env, **TERMINAL, **env}, capture_output=True, text=True, encoding="utf-8", input=stdin)
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        out = json.loads(r.stdout)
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
        waits = self.line("undo", asked, code=3)["done"]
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
    for me, why in rule["not_yet"].items():
        assert me in imports and "api" not in imports[me] and why, f"{me} uses the interface by now: move it to `front`"


def test_a_page_asks_nothing_else():
    rule = tomllib.loads((ROOT / "scripts" / "layers.toml").read_text(encoding="utf-8"))["one_way"]
    for name in rule["pages"]:
        text = (ROOT / "ccx" / "ui_static" / name).read_text(encoding="utf-8")
        assert set(re.findall(r"""["'`]/api/([a-z0-9]+)""", text)) <= {"v1", "alive"}, name
