"""No new import from an earlier layer of ccx to a later one (scripts/layers.py, scripts/layers.toml), and six amounts
that may only go down (`AT_MOST`)."""
from __future__ import annotations

import ast
import contextlib
import io
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import layers  # noqa: E402

REAL = tomllib.loads((ROOT / "scripts" / "layers.toml").read_text(encoding="utf-8"))
TABLE = {"layers": {"low": ["__init__", "a", "b"], "high": ["c", "d", "d.e", "not_here_yet"]},
         "known": [], "moving": []}
# These may only go down: a change that needs more of one takes some away elsewhere, or does it another way (what to do is
# next to each). After a merge that made one smaller, lower its number here. Not an exact match, so two pull requests that
# are open at once do not trip over a number. "JSON files" is every place such a name stands alone in the code, so also a
# text file of the page's own and a hint for people.
AT_MOST = {
    "lines of delegate.run": (1330, "put the new part in a function of its own that `run` calls"),
    "lines past 300 in one function": (1480, "put the new part, or an old one, in a function of its own"),
    "inner names of another module": (584, "use what that module offers without a `_`, or make the name one of those"),
    "JSON files named in a shell": (89, "use the module that owns the file: for ccx's own one in `records`, for another tool's "
                                        "one in `tools`"),
    "queue written from outside": (11, "write through a function of ccx/queue.py"),
    "settings": (109, "do without it, or take one out that nobody needs"),
}


class TheRepository(unittest.TestCase):
    def test_no_new_wrong_way_import_and_every_module_has_a_layer(self):
        modules, found = layers.imports()
        self.assertGreater(min(len(modules), len(found)), 100, "the check read almost nothing of ccx/")
        wrong, _ = layers.check(modules, found, REAL)
        self.assertEqual(wrong, [], "\n".join(wrong))
        self.assertEqual(len({*REAL["known"], *REAL["moving"]}), 0,
                         "the lists of old wrong-way imports in scripts/layers.toml only get shorter: fewer lines, "
                         "lower this number (again, after a merge that lowered it too); more, take the new import out")

    def test_what_may_only_go_down(self):
        now = layers.amounts(REAL)
        self.assertEqual(now.keys(), AT_MOST.keys())
        for what, (most, instead) in AT_MOST.items():
            with self.subTest(what):
                if most:
                    self.assertGreater(len(now[what]), 0, "the check found none. Is there none left? Then make the limit 0")
                self.assertLessEqual(len(now[what]), most, f"{what}: this may only go down. Instead, {instead}. What there "
                                     f"is now, to compare with main: python scripts/layers.py --amounts \"{what}\"")

    def test_the_command_line_may_not_import_an_optional_feature(self):
        self.assertEqual(list(REAL["layers"])[-1], "extras")
        table = {**REAL, "layers": {**REAL["layers"], "extras": ["addon"]}, "known": [], "moving": []}
        wrong, _ = layers.check({"cli", "addon"}, {("cli", "addon"): "ccx/cli.py:1"}, table)
        self.assertIn("cli (shells) imports addon (extras)", wrong[0])
        self.assertEqual(layers.check({"cli", "addon"}, {("addon", "cli"): "ccx/addon.py:1"}, table)[0], [])


class TheAmounts(unittest.TestCase):
    def of(self, what: str, sources: dict) -> list[str]:
        with tempfile.TemporaryDirectory() as td:
            Path(td, "ccx", "commands").mkdir(parents=True)
            for name, text in {"__init__": "", "commands/__init__": "", "queue": "", "a": "", **sources}.items():
                Path(td, "ccx", f"{name}.py").write_text(text, encoding="utf-8")
            return layers.amounts({"layers": {"base": ["a", "queue"], "shells": ["ui", "commands.x"]}}, Path(td))[what]

    def test_inner_names(self):
        what = "inner names of another module"
        for text in ("from .a import _x", "from . import a\na._x", "from . import a as b\ndef f():\n    return b._x()",
                     "import ccx.a as b\nb._x = 1", "from ccx.a import _x as y"):
            with self.subTest(text):
                self.assertEqual(self.of(what, {"ui": text + "\n"}), ["ccx/ui.py a._x"])
        self.assertEqual(self.of(what, {"commands/x": "from ..a import _x\nfrom .. import a\na._x\na._y\n"}),
                         ["ccx/commands/x.py a._x", "ccx/commands/x.py a._x", "ccx/commands/x.py a._y"])
        self.assertEqual(self.of(what, {"commands/__init__": "from . import x\nx._z\n", "commands/x": "",
                                        "a": "from .commands import x\nx._z\n"}),
                         ["ccx/a.py commands.x._z", "ccx/commands/__init__.py commands.x._z"])
        for text in ("from .a import x", "from . import a\na.x\na.__name__", "import os\nos._exit", "_x = 1\n_x", "self._x",
                     "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from .a import _X"):
            with self.subTest(text):
                self.assertEqual(self.of(what, {"ui": text + "\n"}), [])

    def test_the_queue_written_from_outside(self):
        what, own = "queue written from outside", {"queue": "def _append(r, e): ...\n_append(1, 2)\n"}
        text = ("from . import queue as wq\nwith wq._lock(r):\n    wq._append(r, {})\n    wq.append_many(r, [])\n"
                "wq.add(r)\nwq._file(r)\n")
        self.assertEqual(self.of(what, {**own, "a": text}),
                         ["ccx/a.py queue._append", "ccx/a.py queue._file", "ccx/a.py queue.append_many"])
        text = "from . import queue as wq\nfrom .queue import _append\nwq._append(r, {})\nwq._append(r, {})\n_append(r, {})\n"
        self.assertEqual(self.of(what, {**own, "a": text}), ["ccx/a.py queue._append"] * 3)
        text = "from .queue import _append as put, add\nput(1, 2)\nput(3, 4)\nadd(1)\n"     # each call, not the import
        self.assertEqual(self.of(what, {**own, "a": text}), ["ccx/a.py queue._append"] * 2)
        copy, text = "def append(): ...\ndef begin(): ...\n", "from . import queuecopy\nqueuecopy.append()\nqueuecopy.begin()\n"
        self.assertEqual(self.of(what, {"queuecopy": copy, "a": text, "queue": text}), ["ccx/a.py queuecopy.append"])

    def test_what_writes_the_queue_file_has_a_name_that_is_counted(self):
        """Renamed, one of these would drop out of the count without a word. ccx/queuecopy.py writes the file, for
        ccx/queue.py alone."""
        def top(name):
            return [f for f in ast.parse((ROOT / "ccx" / name).read_text(encoding="utf-8")).body if isinstance(f, ast.FunctionDef)]

        def calls(f):
            return {ast.unparse(n.func) for n in ast.walk(f) if isinstance(n, ast.Call)}
        WRITERS = {"_add", "_mirror", "_replace", "_put", "_settle", "_rename", "_copy_for", "_mark", "_take_over"}
        writes = [f.name for f in top("queuecopy.py") if f.name[0] != "_" and calls(f) & WRITERS]
        self.assertEqual(writes, ["begin", "append", "settle_strays", "begin_anew", "settle_moved"], "another function writes "
                         "the queue, or one has a new name: have COPY_WRITE in scripts/layers.py match it, then name it here")
        for name in writes[1:]:                              # `begin` copies what is there and may be called by everyone
            self.assertTrue(layers.COPY_WRITE.match(name), name)
        self.assertEqual([ast.unparse(n) for f in top("queue.py") for n in ast.walk(f) if isinstance(n, ast.Call)
                          and ast.unparse(n.func).endswith(("open", "open_append", "write_text", "write_bytes"))
                          and any(x in ast.unparse(n) for x in ("_file(root)", "journal(root"))], [], "ccx/queue.py writes through "
                         "ccx/queuecopy.py")
        self.assertEqual([f.name for f in top("queue.py") if "queuecopy.append" in calls(f)], ["_append_many", "confirm"],
                         "another function adds lines, or one has a new name: have QUEUE_WRITE in scripts/layers.py match it if "
                         "it takes the lines from its caller, then name it here")
        self.assertLessEqual({"_append", "_append_many", "_file"}, {f.name for f in top("queue.py")},
                             "renamed: have QUEUE_WRITE in scripts/layers.py match the new name, then change it here")
        for name in ("_append", "_append_many", "_file"):
            self.assertTrue(layers.QUEUE_WRITE.match(name), name)

    def test_json_files_named_in_a_shell(self):
        text = ('"""Shows run.json"""\nA = r / "run.json"\nB = f"{r}/state/x.jsonl"\nC = r.glob("*.json")\nD = f"{x}.json"\n'
                'E = x + ".jsonl"\nF = [".json", "see run.json", "x.py"]\n'
                'p.with_suffix(".json")\nx += ".json"\n')
        self.assertEqual(self.of("JSON files named in a shell", {"ui": text, "a": text}),
                         [f"ccx/ui.py {n}" for n in ("*.json", ".json", ".json", ".json", ".jsonl", "/state/x.jsonl", "run.json")])

    def test_the_length_of_run_and_the_settings(self):
        text = "def run():\n    def run():\n        pass\n\n    return 1\n"
        self.assertEqual(len(self.of("lines of delegate.run", {"delegate": text, "a": text})), 5)
        what, long = "lines past 300 in one function", "    pass\n" * 301
        for head in ("def", "async def"):
            self.assertEqual(self.of(what, {"delegate": "def run():\n" + long, "a": f"{head} f():\n" + long + "def g():\n    pass\n"}),
                             ["ccx/a.py f"] * 2)
        text = 'OTHER = {"x": 1}\nSETTINGS = {\n    "a.b": 1,\n    "a.c": 2}\n'
        self.assertEqual(self.of("settings", {"settings": text, "a": text}),
                         ["ccx/settings.py 'a.b'", "ccx/settings.py 'a.c'"])


class TheCheck(unittest.TestCase):
    def run_on(self, sources: dict, table: dict = TABLE):
        """check() on a small ccx/ whose files hold these sources."""
        with tempfile.TemporaryDirectory() as td:
            empty = dict.fromkeys(("__init__", "a", "b", "c", "d/__init__", "d/e"), "")
            for name, text in {**empty, **sources}.items():
                f = Path(td, "ccx", f"{name}.py")
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_text(text, encoding="utf-8")
            return layers.check(*layers.imports(Path(td)), table)

    def test_down_and_sideways_are_fine(self):
        wrong, back = self.run_on({"c": "from .a import x\nfrom .d import e\n", "a": "from . import b\n",
                                      "d/e": "from ..b import y\n"})
        self.assertEqual((wrong, back), ([], set()))

    def test_every_way_to_write_a_wrong_import_is_seen(self):
        for text in ("from . import c", "from .c import x", "import ccx.c", "from ccx import c", "from ccx.c import x",
                     "def f():\n    from .c import x", "try:\n    from . import c\nexcept ImportError:\n    pass"):
            with self.subTest(text=text):
                wrong, back = self.run_on({"a": text + "\n"})
                self.assertEqual(back, {("a", "c")})
                self.assertIn("ccx/a.py:", wrong[0])

    def test_the_message_names_the_first_line_and_what_to_do(self):
        text = "import os\ndef f():\n    from .c import x\nfrom .c import y\n"
        self.assertEqual(self.run_on({"a": text})[0], [
            "ccx/a.py:3: a (low) imports c (high), a later layer. "
            "Move the shared part down, or have the caller pass it in"])

    def test_the_exit_code(self):
        self.assertEqual(layers.main([]), 0)
        with mock.patch.object(layers, "check", return_value=(["something"], set())), \
                contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(layers.main([]), 1)
        self.assertEqual(err.getvalue(), "something\n")

    def test_a_module_may_not_be_in_an_earlier_layer_than_its_package(self):
        table = {**TABLE, "layers": {"low": ["__init__", "a", "b", "d.e"], "high": ["c", "d"]}}
        self.assertEqual(self.run_on({}, table)[0], [
            "d.e (low) is in an earlier layer than its package d (high): importing it runs the package too. "
            "Put it in high or later"])

    def test_a_module_inside_a_package(self):
        self.assertEqual(self.run_on({"a": "from .d import e\n"})[1], {("a", "d.e")})
        self.assertEqual(self.run_on({"a": "from .d.e import x\n"})[1], {("a", "d.e")})

    def test_the_init_file_of_a_package_and_of_ccx_itself(self):
        table = {"layers": {"low": ["__init__", "a", "b", "d"], "high": ["c", "d.e"]}, "known": [], "moving": []}
        text = "from ..c import x\nfrom . import e\nfrom .. import a\n"
        self.assertEqual(self.run_on({"d/__init__": text}, table)[1], {("d", "c"), ("d", "d.e")})
        self.assertEqual(self.run_on({"__init__": "from . import c\n"})[1], {("__init__", "c")})

    def test_an_import_for_the_type_checker_only_does_not_count(self):
        text = "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from .c import X\n"
        self.assertEqual(self.run_on({"a": text})[0], [])
        self.assertEqual(self.run_on({"a": text.replace("if TYPE", "if not TYPE")})[1], {("a", "c")})

    def test_a_known_one_passes_and_its_line_must_go_once_it_is_gone(self):
        table = {**TABLE, "known": ["a -> c"]}
        self.assertEqual(self.run_on({"a": "from . import c\n"}, table)[0], [])
        self.assertEqual(self.run_on({}, table)[0], [
            "a -> c: no longer a wrong-way import, delete its line under `known` in scripts/layers.toml "
            "and lower the number in tests/test_layers.py by one"])

    def test_one_that_an_open_pull_request_moves_may_be_there_or_not(self):
        table = {**TABLE, "moving": ["a -> c"]}
        self.assertEqual(self.run_on({"a": "from . import c\n"}, table)[0], [])
        self.assertEqual(self.run_on({}, table)[0], [])

    def test_a_module_without_a_layer_or_with_two(self):
        said = self.run_on({"new": ""})[0][0]
        self.assertIn("ccx module new is in no layer: add the line `\"new\",`", said)
        self.assertTrue(said.endswith("allow low or high"))
        self.assertTrue(self.run_on({"new": "from . import c\n"})[0][0].endswith("allow high"))
        self.assertIn("allow low. An optional feature goes in high,",
                      self.run_on({"a": "from . import new\n", "new": ""})[0][0])
        self.assertIn("allow none of them", self.run_on({"a": "from . import new\n", "new": "from . import c\n"})[0][0])
        twice = {**TABLE, "layers": {"low": ["__init__", "a", "b"], "high": ["a", "c", "d", "d.e"]}}
        self.assertIn("a is in two layers", self.run_on({}, twice)[0][0])

    def test_groups_that_all_reach_each_other(self):
        pairs = {("a", "b"), ("b", "c"), ("c", "a"), ("c", "d"), ("x", "y"), ("y", "x")}
        self.assertEqual(layers.knots(pairs), [["a", "b", "c"], ["x", "y"]])
        self.assertEqual(layers.circle(["a", "b", "c"], pairs), ["a", "b", "c"])
        self.assertEqual(layers.circle(["a", "b", "c"], pairs | {("c", "b")}), ["b", "c"])     # the shortest one

    def test_a_circle_within_a_layer_is_wrong_however_long(self):
        said = self.run_on({"a": "from . import b\n", "b": "def f():\n    from .a import x\n"})[0]
        self.assertEqual(said, [
            "these import each other in a circle: a imports b (ccx/a.py:1), b imports a (ccx/b.py:2). "
            "Move the part both need to a module that imports neither, or have the caller pass it in"])
        said, = self.run_on({"c": "from .d.e import x\n", "d/e": "from .. import d\n", "d/__init__": "from .. import c\n"})[0]
        self.assertIn("c imports d (ccx/c.py:1), d imports c (ccx/d/__init__.py:1); 3 modules hang together", said)
        said, = self.run_on({"c": "from .d.e import x\n", "d/__init__": "from .. import c\n"})[0]
        self.assertIn("c imports d (ccx/c.py:1), d imports c", said)    # importing d.e runs d/__init__.py too
        self.assertEqual(self.run_on({"d/__init__": "from . import e\n", "c": "from .d.e import x\n"})[0], [])
        said, = self.run_on({"c": "from . import a, d\n", "a": "from . import c\n"})[0]
        self.assertIn("a (low) imports c (high)", said)                # one that needs a wrong-way import: told once


if __name__ == "__main__":
    unittest.main()
