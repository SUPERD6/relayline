"""#1686: `ccx --version` imports no command module, a command line registers only the module that defines its
command, and none of the four hooks (mem delta, turn, lead --hint, the StopFailure relay hook) imports the web UI
(ccx/ui.py with http.server, email and ssl). Help texts and parsers stay the same."""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ccx import cli, commands  # noqa: E402

# runs one ccx command line in this fresh process (through cli.main, as the hooks do) and reports what it imported
PROBE = """
import io, json, sys
sys.path.insert(0, sys.argv[1])
sys.stdin = io.TextIOWrapper(io.BytesIO(sys.argv[2].encode("utf-8")), encoding="utf-8")
from ccx import cli
try:
    rc = cli.main(sys.argv[3:])
except SystemExit as e:
    rc = e.code
mods = sorted(m for m in sys.modules if m.startswith("ccx") or m in ("http.server", "email", "ssl"))
masks = [m for v in vars(sys.modules.get("ccx.transcript") or object).values() for m in (v if isinstance(v, tuple) else (v,))
         if type(m).__name__ == "_Later"]
print("\\n@@" + json.dumps({"rc": rc, "modules": mods, "masks": len(masks), "ready": sum("_made" in vars(m) for m in masks)}))
"""


def _subs(ap):
    return next(a for a in ap._actions if isinstance(a, argparse._SubParsersAction))


def _helps(parser, path=()):
    """Every help text of a parser and of its subparsers, by command path."""
    out = {path: parser.format_help()}
    sub = next((a for a in parser._actions if isinstance(a, argparse._SubParsersAction)), None)
    for name, child in (sub.choices.items() if sub else ()):
        out.update(_helps(child, path + (name,)))
    return out


class TestCommandTable(unittest.TestCase):
    def test_the_table_is_what_each_module_registers(self):
        for name in commands.NAMES:
            with self.subTest(module=name):
                ap = argparse.ArgumentParser()
                sub = ap.add_subparsers(dest="cmd")
                commands.module(name).register(sub)
                self.assertEqual(tuple(sorted(sub.choices)), tuple(sorted(commands.BY_MODULE[name])))

    def test_each_command_parses_and_helps_the_same_alone(self):
        whole = _subs(cli.build_parser()).choices
        for cmd, mod in commands.COMMANDS.items():
            with self.subTest(command=cmd):
                alone = _subs(cli.build_parser(only=(mod,))).choices
                self.assertEqual(_helps(alone[cmd], (cmd,)), _helps(whole[cmd], (cmd,)))

    def test_lines_that_need_the_whole_parser_get_it(self):
        for argv in ([], ["-h"], ["advanced"], ["dev"], ["bogus"], ["--all", "-h"], ["--vers"]):
            self.assertIsNone(cli._modules_for(argv), argv)
        self.assertEqual(cli._modules_for(["--version"]), ())
        self.assertEqual(cli._modules_for(["mem", "delta"]), ("memory",))
        self.assertEqual(cli._modules_for(["relay", "capture", "--hook"]), ("relay",))

    def test_the_old_names_still_work(self):
        self.assertEqual(len(commands.MODULES), len(commands.NAMES))
        from ccx.commands import memory
        self.assertIs(commands.memory, memory)
        from ccx import ui, waitcount
        self.assertIs(ui.waiting_hint, waitcount.waiting_hint)
        self.assertEqual(ui.WAITING_TTL_S, waitcount.WAITING_TTL_S)


class TestHooksSkipTheUI(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        t = Path(tmp.name)
        self.hub, self.work = t / "hub", t / "work"
        self.work.mkdir()
        self.env = {k: v for k, v in os.environ.items()
                    if not k.startswith(("CCX_", "CLAUDE", "CODEX_", "DSH_")) and k not in ("PYTHONPATH", "CHECKPOINT_ROOT")}
        self.env.update(CCX_HUB=str(self.hub), CCX_CONFIG=str(t / "user-config.toml"), CLAUDE_CONFIG_DIR=str(t / "claude"),
                        CODEX_HOME=str(t / "codex"), CODEX_SQLITE_HOME=str(t / "codex"), DSH_HOME=str(t / "dsh"),
                        CCX_NO_BENCH_REFRESH="1", CCX_NO_QUOTA_PROBE="1", CCX_NO_START_ARCHIVE="1",
                        CCX_NO_START_SUMMARY="1",      # no detached process left behind (#1689)
                        CCX_HOOK_TIMEOUT_S="60")
        subprocess.run(["git", "init", "-q"], cwd=self.work, check=True)
        state = self.hub / "ccx"
        state.mkdir(parents=True)
        # the usual start: the waiting count and the history-wide upkeep were done a moment ago (#1520, #1288)
        (state / "waiting-count.json").write_text(json.dumps({"n": 0, "at": time.time(), "ledger": None}),
                                                  encoding="utf-8")
        (state / "startup-upkeep.stamp").write_text(str(int(time.time())), encoding="utf-8")
        r = subprocess.run([sys.executable, str(ROOT / "ccx.py"), "config", "set", "relay.enabled", "true"],
                           cwd=self.work, env=self.env, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stderr)

    def probe(self, *argv, stdin="{}"):
        r = subprocess.run([sys.executable, "-c", PROBE, str(ROOT), stdin, *argv], cwd=self.work, env=self.env,
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr[-800:])
        return json.loads(r.stdout.rsplit("\n@@", 1)[1])

    def test_no_hook_imports_the_ui(self):
        for argv in (["mem", "delta", "--as", "claude"], ["mem", "delta", "--as", "codex", "--peek"],
                     ["turn", "--as", "claude"], ["lead", "--hint", "--as", "claude"],
                     ["relay", "capture", "--hook"]):
            with self.subTest(hook=" ".join(argv)):
                got = self.probe(*argv)
                self.assertEqual(got["rc"], 0)
                for heavy in ("ccx.ui", "http.server", "ssl", "ccx.console"):
                    self.assertNotIn(heavy, got["modules"])

    def test_a_turn_does_not_load_what_only_sending_needs(self):
        """#1379: the check for `ccx stop` brings the queue and its rules with it; only `ccx say` needs it."""
        (self.work / ".ccx").mkdir()
        turn = json.dumps({"session_id": "s1", "prompt": "hi", "cwd": str(self.work)})
        got = self.probe("turn", "--as", "claude", stdin=turn)
        self.assertTrue(got["masks"] > 20 and not got["ready"], got)      # what masks passwords waits for words to mask (0.3 s)
        got = got["modules"]
        self.assertIn("ccx.context_share", got)              # the turn did its work
        for unused in ("ccx.stop", "ccx.queue", "ccx.queuerules", "ccx.workspace"):
            self.assertNotIn(unused, got)
        self.env["CCX_DEPTH"] = "1"
        got = self.probe("turn", "--as", "claude", stdin=turn)
        self.assertEqual(got["rc"], 0)
        self.assertNotIn("ccx.context_share", got["modules"])     # a sub-agent's turn has nothing to show

    def test_every_mask_that_waits_can_be_used(self):
        from ccx import transcript
        waiting = [m for v in vars(transcript).values() for m in (v if isinstance(v, tuple) else (v,))
                   if isinstance(m, transcript._Later)]
        for m in waiting:
            self.assertIsInstance(m.pattern, str)            # compiled here: a mistake in one is not found only when it is needed
        self.assertGreater(len(waiting), 20)
        self.assertNotIn("hunter22", transcript.redact_words("password=hunter22 x"))

    def test_words_that_name_no_password_wait_for_no_long_mask(self):
        """Each long pattern alone takes 40 ms to compile, all of them 0.3 s, and every `ccx run` masks its task."""
        ask = ("import json, sys; sys.path.insert(0, sys.argv[1]); from ccx import transcript as t; "
               "long = [m for m in t._WORD_SECRETS if m._begins]; out = []\n"
               "for x in json.loads(sys.argv[2]): out.append([t.redact_words(x), sum('_made' in vars(m) for m in long)])\n"
               "print(json.dumps([len(long), out]))")
        plain = ["Look at the tests and mend the one that fails; 4096 tokens at most, please.", "看一下测试，修好红的那条。"]
        r = subprocess.run([sys.executable, "-X", "utf8", "-c", ask, str(ROOT), json.dumps([*plain, "-u me:hunter22 x"])],
                           env=self.env, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stderr)
        n, got = json.loads(r.stdout)
        self.assertEqual(n, 10)
        self.assertEqual(got[:2], [[x, 0] for x in plain])
        self.assertEqual(got[2], ["-u me:[redacted] x", 2])

    def test_a_long_mask_finds_the_same_when_it_was_not_compiled_before(self):
        from ccx import transcript as t
        said = ["DB_PASSWORD=hunter22", "a\\npassword\uff1dhunter22", "X_KEY=hunter22", "pa\u017f\u017fword=hunter22", "to\u212aen=hunter22",
                "x --password hunter22", "x --password\thunter22", "\\u4e00--secret=hunter22", "-token hunter22", "--key\uff1dhunter22", "\u7528mysql -u me -p hunter22",
                "docker  login -p hunter22", "authorization : Basic hunter22", "**Authorization**: hunter22", "-u me:hunter22", "-u 'me:hunter 22'",
                "--proxy-user me:hunter22", "curl -s x -U me:hunter22", "curl -U \"me:hunter 22\"", "api key: hunter22", "`token`: hunter22",
                "secret\uff1ahunter22", "db_pass: hunter22", "\u5bc6\u7801 password: \u6d4b\u8bd5123"]
        long = {id(m): m for v in (t._WORD_SECRETS, t._BUT_COMMITS, t._AGREED_TO) for m in v if m._begins}.values()
        used = set()
        for x in said:
            for m in long:
                new = t._Later(m._how[0][len(m._begins):], m._how[1], m._begins)
                self.assertEqual(list(t._found(new, x)), list(t._found(re.compile(*m._how), x)), (x, m._begins))
                if "_made" in vars(new):
                    used.add(m._begins)
            hidden = t.redact_words(x)
            self.assertIn("redacted", hidden, x)
            self.assertNotIn("22", hidden, x)
        self.assertEqual(used, {m._begins for m in long})         # every one of them had words that begin as it does

    def test_the_relay_hook_that_captures_still_skips_the_ui(self):
        """`{}` stops at "not a quota signal"; a StopFailure for a rate limit goes on to write a relay packet."""
        event = {"hook_event_name": "StopFailure", "error": "rate_limit", "session_id": "session-1",
                 "cwd": str(self.work), "transcript_path": "deliberately-unreadable"}
        got = self.probe("relay", "capture", "--hook", stdin=json.dumps(event))
        self.assertEqual(got["rc"], 0)
        self.assertIn("ccx.relay_state", got["modules"])
        self.assertTrue(list((self.work / ".ccx" / "relay").glob("*.json")), "no relay packet written")
        for heavy in ("ccx.ui", "http.server", "ssl", "ccx.console"):
            self.assertNotIn(heavy, got["modules"])

    def test_version_imports_no_command_module(self):
        got = self.probe("--version")
        self.assertEqual(got["rc"], 0)
        self.assertEqual([m for m in got["modules"] if m.startswith("ccx.commands.")], [])
        r = subprocess.run([sys.executable, str(ROOT / "ccx.py"), "--version"], cwd=self.work, env=self.env,
                           capture_output=True, text=True, encoding="utf-8")
        from ccx import __version__
        self.assertEqual((r.returncode, r.stdout.strip()), (0, f"ccx {__version__}"))

    def test_a_count_due_again_still_counts(self):
        (self.hub / "ccx" / "waiting-count.json").unlink()
        got = self.probe("mem", "delta", "--as", "claude", "--peek")
        self.assertEqual(got["rc"], 0)
        self.assertIn("ccx.needsyou", got["modules"])    # counting the waiting runs is needsyou.py, imported then
        self.assertNotIn("ccx.ui", got["modules"])       # and it needs no web page
        self.assertTrue((self.hub / "ccx" / "waiting-count.json").exists())


if __name__ == "__main__":
    unittest.main()


# the sizes of ccx's module-level tables once the parser for these command modules is built (ALL: the whole parser)
TABLES = """
import json, sys, types
sys.path.insert(0, sys.argv[1])
from ccx import cli
cli.build_parser(only=None if sys.argv[2] == "ALL" else tuple(sys.argv[2].split(",")))
out = {}
for name, m in list(sys.modules.items()):
    if name.startswith("ccx") and isinstance(m, types.ModuleType):
        for k, v in vars(m).items():
            if isinstance(v, (dict, list, set)) and not k.startswith("__"):
                out[name + "." + k] = len(v)
print(json.dumps(out))
"""


OF_HOLDS = {"ccx.holds.fingerprints", "ccx.holds.now_there"}


class TestEachCommandAloneMissesNothing(unittest.TestCase):
    """A table another module fills when it is imported (holds.fingerprints from repofiles) is as full with only the
    command's own module as with every one: a command run alone does not quietly do a step less (#1760)."""

    def tables(self, only):
        r = subprocess.run([sys.executable, "-c", TABLES, str(ROOT), only], capture_output=True, text=True,
                           cwd=ROOT, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_every_command_module_alone(self):
        full = self.tables("ALL")
        for mod in commands.NAMES:
            with self.subTest(module=mod):
                alone = self.tables(mod)
                if mod != "held":                        # see the test below
                    alone = {k: n for k, n in alone.items() if k not in OF_HOLDS}
                self.assertEqual({k: (n, full[k]) for k, n in alone.items() if k in full and n != full[k]}, {})

    def test_only_who_fills_the_tables_of_holds_asks_for_what_is_in_them(self):
        """Since #1656 nearly every command has ccx/holds.py: git is started through it, for a kind (`git`) that is in
        neither table. The functions that read them are called by repofiles, which fills them, and by `ccx held`, which
        imports it for that; whoever else calls one has to import it too."""
        reads = re.compile(r"\bholds\.(?:fingerprints|now_there|content|there|let_go|looked)\b")
        users = {f.relative_to(ROOT / "ccx").as_posix() for f in (ROOT / "ccx").rglob("*.py")
                 if any(reads.search(x.partition("#")[0]) for x in f.read_text(encoding="utf-8").splitlines())}
        self.assertEqual(users, {"repofiles.py", "commands/held.py"})
        self.assertNotIn(0, [self.tables("held")[k] for k in OF_HOLDS])
