"""No new import from an earlier layer of ccx to a later one (scripts/layers.py, scripts/layers.toml)."""
from __future__ import annotations

import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import layers  # noqa: E402

TABLE = {"layers": {"low": ["a", "b"], "high": ["c", "d", "d.e", "not_here_yet"]}, "known": []}


class TheRepository(unittest.TestCase):
    def test_no_new_wrong_way_import_and_every_module_has_a_layer(self):
        table = tomllib.loads((ROOT / "scripts" / "layers.toml").read_text(encoding="utf-8"))
        wrong, _, _ = layers.check(*layers.imports(), table)
        self.assertEqual(wrong, [], "\n".join(wrong))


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
        wrong, _, back = self.run_on({"c": "from .a import x\nfrom .d import e\n", "a": "from . import b\n",
                                      "d/e": "from ..b import y\n"})
        self.assertEqual((wrong, back), ([], set()))

    def test_every_way_to_write_a_wrong_import_is_seen(self):
        for text in ("from . import c", "from .c import x", "import ccx.c", "from ccx import c", "from ccx.c import x",
                     "def f():\n    from .c import x", "try:\n    from . import c\nexcept ImportError:\n    pass"):
            with self.subTest(text=text):
                wrong, _, back = self.run_on({"a": text + "\n"})
                self.assertEqual(back, {("a", "c")})
                self.assertIn("ccx/a.py:", wrong[0])

    def test_a_module_inside_a_package(self):
        self.assertEqual(self.run_on({"a": "from .d import e\n"})[2], {("a", "d.e")})
        self.assertEqual(self.run_on({"a": "from .d.e import x\n"})[2], {("a", "d.e")})

    def test_an_import_for_the_type_checker_only_does_not_count(self):
        text = "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from .c import X\n"
        self.assertEqual(self.run_on({"a": text})[0], [])

    def test_a_known_one_passes_and_is_named_once_it_is_gone(self):
        table = {**TABLE, "known": ["a -> c"]}
        self.assertEqual(self.run_on({"a": "from . import c\n"}, table)[:2], ([], []))
        self.assertEqual(self.run_on({}, table)[:2], ([], ["a -> c"]))

    def test_a_module_without_a_layer_or_with_two(self):
        self.assertIn("ccx module new is in no layer", self.run_on({"new": ""})[0][0])
        twice = {**TABLE, "layers": {"low": ["a", "b"], "high": ["a", "c", "d", "d.e"]}}
        self.assertIn("a is in two layers", self.run_on({}, twice)[0][0])

    def test_groups_that_all_reach_each_other(self):
        pairs = {("a", "b"), ("b", "c"), ("c", "a"), ("c", "d"), ("x", "y"), ("y", "x")}
        self.assertEqual(layers.knots(pairs), [3, 2])


if __name__ == "__main__":
    unittest.main()
