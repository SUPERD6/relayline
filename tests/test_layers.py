"""No new import from an earlier layer of ccx to a later one (scripts/layers.py, scripts/layers.toml)."""
from __future__ import annotations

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


class TheRepository(unittest.TestCase):
    def test_no_new_wrong_way_import_and_every_module_has_a_layer(self):
        modules, found = layers.imports()
        self.assertGreater(min(len(modules), len(found)), 100, "the check read almost nothing of ccx/")
        wrong, _ = layers.check(modules, found, REAL)
        self.assertEqual(wrong, [], "\n".join(wrong))
        self.assertEqual(len({*REAL["known"], *REAL["moving"]}), 0,
                         "the lists of old wrong-way imports in scripts/layers.toml only get shorter: fewer lines, "
                         "lower this number (again, after a merge that lowered it too); more, take the new import out")

    def test_the_command_line_may_not_import_an_optional_feature(self):
        self.assertEqual(list(REAL["layers"])[-1], "extras")
        table = {**REAL, "layers": {**REAL["layers"], "extras": ["addon"]}, "known": [], "moving": []}
        wrong, _ = layers.check({"cli", "addon"}, {("cli", "addon"): "ccx/cli.py:1"}, table)
        self.assertIn("cli (shells) imports addon (extras)", wrong[0])
        self.assertEqual(layers.check({"cli", "addon"}, {("addon", "cli"): "ccx/addon.py:1"}, table)[0], [])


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
