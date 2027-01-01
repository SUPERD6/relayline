"""The one interface (docs/api.md) from where it is called: the command line, the web page, and who may go past it."""
import ast
import http.client
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
import tomllib
import unittest
from pathlib import Path
from unittest import mock

from ccx import api, apispec, ui, viewdata
from ccx.config import Paths
from _api_answers import answer_faults
from test_api_starts import Calls, recorded
from test_api_writes import writes

ROOT = Path(__file__).resolve().parent.parent
SPEC = apispec.load()
TERMINAL = {"CCX_LEAD": "user"}


class TestTheCommandLine(Calls):
    def line(self, name, args="{}", *, stdin=None, code=0, trial=True, **env):
        def once():
            nonlocal r
            r = subprocess.run([sys.executable, str(ROOT / "ccx.py"), "api", "v1", name, *([args] if args is not None else []), *["--trial"] * trial],
                               cwd=self.work, env={**self.env, **TERMINAL, **env}, capture_output=True, input=stdin if stdin is None else stdin.encode("utf-8", "surrogatepass"))
            self.assertEqual(r.stdout.strip()[:1], b"{", r.stdout + r.stderr)
            return json.loads(r.stdout.decode("utf-8"))
        r = None
        out = recorded(once)
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        if name in SPEC["calls"]:
            self.assertEqual(answer_faults(SPEC, name, out), [])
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


    @unittest.skipIf(os.name == "nt", "no Ctrl+C can be sent to one process there")
    def test_who_gives_up_waiting_gets_no_error_text(self):
        def start(args):
            return subprocess.Popen([sys.executable, str(ROOT / "ccx.py"), "api", "v1", "changes", json.dumps(args), "--trial"], cwd=self.work,
                                    env={**self.env, "CCX_LEAD": "user"}, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                    preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL))      # in the background a shell has it ignored
        upto = json.loads(start({"since": "x.0"}).communicate()[0])["data"]["upto"]
        waits = start({"since": upto, "wait": 30})
        time.sleep(4)
        waits.send_signal(signal.SIGINT)
        self.assertEqual((*waits.communicate(), waits.returncode), ("", "", 130))


class TestTheWebPage(Calls):
    def setUp(self):
        super().setUp()
        from ccx.commands.ui import _interface
        self.inside = None
        self.srv = ui.UI(self.p, api=lambda: _interface(self.p, self.inside))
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
        self.assertEqual((answer_faults(SPEC, "look", out), out["ok"], out["stage"]), ([], True, "trial"))
        plan = self.post("plan", {"wish": {"task": "add x " + "长" * 20000, "to": {"agent": "codex"}, "mode": "write"}, "project": self.pid})["data"]["plan"]
        with writes("a.py=x = 1"):
            jid = recorded(lambda: self.post("start", {"plan": plan["id"], "request_id": "1"}))["data"]["done"]["job"]["id"]
        row = self.ended(jid)
        self.assertEqual(self.post("accept", {"job": jid, "seen": row["rev"], "ok": True, "request_id": "2"})["data"]["done"]["job"]["taken"], "yes")
        self.assertEqual(self.post("nothing", {})["error"]["code"], "bad_request")

    def test_a_page_that_a_sub_agent_opened_is_not_the_person(self):
        with writes("a.py=x = 1"):
            row = self.ended(self.ask("start", plan=self.ask("plan", wish={"task": "x", "to": {"agent": "codex"}, "mode": "write"})["plan"]["id"], request_id="s")["done"]["job"]["id"])
        self.inside = "this AI is doing a job ccx gave it"
        with mock.patch.dict(os.environ, {"CCX_DEPTH": "1"}):
            took = self.post("accept", {"job": row["id"], "seen": row["rev"], "ok": True, "request_id": "a"})
            undo = self.post("undo", {"job": row["id"], "seen": row["rev"], "request_id": "u"})
        self.assertNotIn("Taken", json.dumps(took))
        self.assertFalse(undo["ok"], undo)
        self.assertIsNone(self.ask("job", id=row["id"])["job"].get("taken"))
        with mock.patch.dict(os.environ, {"CCX_DEPTH": "1"}):          # and where the command itself is turned down, that is the answer
            self.assertIn("only the person", self.no("cannot", "accept", job=row["id"], seen=row["rev"], ok=True, request_id="b"))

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
        self.assertLess(time.monotonic() - began, 6)
        self.assertTrue(waits.is_alive())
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
                self.assertEqual((out["error"]["code"], answer_faults(SPEC, name, out)), ("not_allowed", []))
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
        tree = ast.parse(f.read_text(encoding="utf-8"))
        names = {a.asname or a.name for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names
                 if a.name in ("ccx.api", "api")}          # what ccx/api.py is called there
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                found |= {a.name.removeprefix("ccx.") for a in n.names}
            elif isinstance(n, ast.ImportFrom):
                parts = f.relative_to(ROOT / "ccx").parts
                at = [*parts[:len(parts) - n.level], *(n.module or "").split(".")] if n.level else (n.module or "").split(".")[1:]
                mod = ".".join(x for x in at if x) if n.level or (n.module or "").split(".")[0] == "ccx" else n.module
                found |= {mod} | {f"{mod}.{a.name}".lstrip(".") for a in n.names}
            elif isinstance(n, ast.Constant) and isinstance(n.value, str) and re.fullmatch(r"(ccx)?\.+\w+", n.value):
                found |= {n.value.removeprefix("ccx").lstrip("."), "a module by its name"}                    # importlib.import_module("ccx.x")
            elif isinstance(n, ast.Attribute) and ast.unparse(n.value) in names:
                found.add(f"api.{n.attr}")
    return out


def test_there_is_one_way_in():
    """What is behind the interface is used by the interface alone, and what is in front of it uses nothing else of ccx."""
    rule = tomllib.loads((ROOT / "scripts" / "layers.toml").read_text(encoding="utf-8"))["one_way"]
    imports = _imports()
    for me, found in imports.items():
        if me != "api" and me not in rule["behind"]:
            assert found & set(rule["behind"]) == set(), f"{me} goes past ccx/api.py"
        else:
            assert not found & {"ui", "workbench"}, f"{me} gets an answer from a page"
    for me, also in rule["front"].items():
        past = {x for x in imports[me] if (x in imports or " " in x) and x not in ("", "commands")} - {"api", *also}
        assert "api" in imports[me] and not past, f"{me} goes past ccx/api.py: {past}"
    known = {"api", *rule["behind"], *rule["front"], *rule["hands_over"]}
    assert {me for me, found in imports.items() if "api" in found} <= known, "a new module that uses the interface goes into `front`"
    offered = {"Api", "At", "Caller", "broke"}
    for me in (*rule["front"], *rule["hands_over"]):
        used = {x.partition(".")[2] for x in imports[me] if x.startswith("api.")}
        assert used <= offered, f"{me} takes from ccx/api.py what it does not offer: {used - offered}"
    makes = {me for me, found in imports.items() if "commands.ui._interface" in found}
    assert not makes, f"{makes}: the page gets the interface handed over, nobody else takes it from there"
    for me, why in rule["not_yet"].items():
        assert me in imports and "api" not in imports[me] and why, f"{me} uses the interface by now: move it to `front`"


def test_a_page_asks_nothing_else():
    rule = tomllib.loads((ROOT / "scripts" / "layers.toml").read_text(encoding="utf-8"))["one_way"]
    there = {f.relative_to(ROOT / "ccx" / "ui_static").as_posix() for f in (ROOT / "ccx" / "ui_static").rglob("*") if f.is_file()}
    there = {f for f in there if not f.startswith("panels/")}
    assert there == {*rule["pages"], *rule["old_pages"]}, "a new page goes into `pages`; `old_pages` only gets shorter"
    for name in rule["pages"]:
        if name.endswith(".ico"):
            continue
        assert past((ROOT / "ccx" / "ui_static" / name).read_text(encoding="utf-8")) <= {f'"/{own}"' for own in rule["pages"]}, name


def test_a_page_leads_nowhere_else():
    rule = tomllib.loads((ROOT / "scripts" / "layers.toml").read_text(encoding="utf-8"))["one_way"]
    assert rule["leads_to"] == ["/overview?k="]
    own = {f"/{name}" for name in rule["pages"]}
    for name in rule["pages"]:
        if not name.endswith(".ico"):
            assert leads((ROOT / "ccx" / "ui_static" / name).read_text(encoding="utf-8")) <= own | {*rule["leads_to"]}, name


def leads(text):
    """Where a page sends the person or reaches by itself: links, forms, pictures, the address bar. (`src: f.view` is the picture of a file just chosen.)"""
    to = r"""\s*["'`]?([^"'`\s;,>)]*)"""
    return {x for way in (r"\b(?:href|src|action|formaction)\s*(?:[+|&?]*=|:)(?!=)", r"""["'](?:href|src|action|formaction)["']\s*[,:\]]\s*=?""", r"(?<![\w.$])open\s*\((?!\))", r"(?i)http-equiv=.refresh.[^>]*url=",
                          r"\blocation\s*=(?!=)", r"\blocation\.(?:assign|replace)\s*\(") for x in re.findall(way + to, text)} - {"f.view"}


def test_the_guard_sees_a_link_that_leads_elsewhere():
    assert leads('a.href = "/overview?k=" + key; if (location.hash) x(location.pathname)') == {"/overview?k="}
    for text in ('<a href="/settings">', "<form action='/settings'>", 'a.href = "/settings"', 'h("a", {href: "/settings"})', 'h("a", {"href": "/settings"})',
                 'a.setAttribute("href", "/settings")', 'a["href"] = "/settings"', 'location = "/settings"', 'location.href = "/settings"', 'location.assign("/settings")', "location.replace(`/settings`)",
                 'img.src = "/settings"', '<img src="/settings">', 'open("/settings")', '<meta http-equiv="refresh" content="0;url=/settings">', 'a.href += "/settings"', 'a.href ||= "/settings"'):
        assert leads(text) == {"/settings"}, text


def past(text):
    """What a page asks beside the interface: it may ask with a text that begins with one of these three, and in no other way.
    `attach` only hands a file to the page's server and tells nothing of ccx (ccx/chatdesk_files.py)."""
    asks = re.findall(r"(?:\bfetch|\bEventSource|\bWebSocket|\bsendBeacon|\.open)\s*\(\s*([^)]*)", text)
    return {x for x in asks if not re.match(r"""["'`]/api/(v1/|alive\b|attach\?)""", x)} | set(re.findall(r"XMLHttpRequest|\.\./", text))


def test_the_guard_sees_a_page_that_goes_past():
    assert past('fetch("/api/v1/look"); fetch(`/api/alive?hidden=1`)') == set()
    for text in ('fetch("/api/overview")', 'fetch("api/overview")', 'fetch("/api" + "/overview")', 'fetch("/api/v1/../overview")', 'fetch(at + "x")',
                 'fetch("/api/v1" + "/../runs")', 'fetch("/settings")', 'new EventSource("/events")', 'fetch("https://example.invalid")'):
        assert past(text), text


def test_the_guard_sees_every_way_to_write_it(tmp_path, monkeypatch):
    (tmp_path / "ccx" / "commands").mkdir(parents=True)
    ways = ("from ..apiread import Reads", "from .. import apiread", "import ccx.apiread", "from ccx import apiread", 'import_module("ccx.apiread")')
    for n, line in enumerate(ways):
        (tmp_path / "ccx" / "commands" / f"x{n}.py").write_text(line + "\n", encoding="utf-8")
    (tmp_path / "ccx" / "commands" / "y.py").write_text("from .api import cmd_api\nfrom .. import api\napi.apiread\n", encoding="utf-8")
    for n, line in enumerate(("from .. import api as it\nit.Reads", "import ccx.api as it\nit.Reads", "import ccx.api\nccx.api.Reads")):
        (tmp_path / "ccx" / "commands" / f"z{n}.py").write_text(line + "\n", encoding="utf-8")
    monkeypatch.setitem(globals(), "ROOT", tmp_path)
    found = _imports()
    assert all("apiread" in found[f"commands.x{n}"] for n in range(len(ways))), found
    assert {"commands.api", "api", "api.apiread"} <= found["commands.y"]
    assert all("api.Reads" in found[f"commands.z{n}"] for n in range(3)), found
