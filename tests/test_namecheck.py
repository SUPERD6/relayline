"""namecheck: the static undefined-name check of the functions a write run changed (stdlib ast + symtable).
True positives are the two round-5 bugs (r5c `cmd_mem`, r5g `_brief_notes`), rebuilt as small fixtures; the false
positives are the ones the design review found in the first prototype. Runs use fakes only."""
import builtins
import json
import os
import subprocess
import sys
import textwrap
import unittest
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_ccx import Env  # noqa: E402

from ccx import namecheck  # noqa: E402
from ccx.cli import main as ccx_main  # noqa: E402
from ccx.config import Paths  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def names(src, changed=None, removed=frozenset()):
    hits, why = namecheck.check_source(textwrap.dedent(src), "m.py", changed, removed)
    return [(h["line"], h["func"], h["name"]) for h in hits], why


# r5c 2-projects-refresh: `cmd_mem` called load_config without importing it, inside `except Exception`, so the
# tests passed; two other functions import it locally (the prototype flagged those too: 2 of its 3 hits were wrong)
R5C = """\
from __future__ import annotations
import os
from ..config import paths
from .common import _caller


def _handoff_by_model(p, root, agent, f):
    from ..config import load_config
    return load_config(p)


def cmd_mem(a):
    if a.as_ == "claude":
        try:
            p = paths()
            refresh(p, load_config(p))
        except Exception:  # noqa: BLE001
            pass
    return 0


def _lead_as(tool: str) -> str:
    from ..config import load_config
    return load_config().get("x") or tool


def refresh(p, cfg):
    return os.getpid()
"""

# r5g 1-mem-report round 1: `_caller` used in delegate.py, which never imported it (a private name, so a review
# helper that skips `_names` would have missed it)
R5G = """\
from pathlib import Path
from . import memory


def _brief_notes(p, cfg, to, brief, cwd: Path, caller: str = "unknown") -> str:
    notes = memory.for_brief(p, brief, project=cwd.name)
    if not notes:
        return ""
    memory.mark_used(p, [e["seq"] for e in notes], by=_caller(None), project=cwd.name, via="brief")
    return "notes"


def other():
    return 1
"""


class TestTruePositives(unittest.TestCase):
    def test_r5c_only_the_function_without_the_import(self):
        hits, why = names(R5C)
        self.assertIsNone(why)
        self.assertEqual(hits, [(16, "cmd_mem", "load_config")])

    def test_r5g_private_helper(self):
        self.assertEqual(names(R5G)[0], [(9, "_brief_notes", "_caller")])

    def test_only_changed_functions_count(self):
        self.assertEqual(names(R5G, changed={9})[0], [(9, "_brief_notes", "_caller")])
        self.assertEqual(names(R5G, changed={5})[0], [(9, "_brief_notes", "_caller")])   # its def line
        self.assertEqual(names(R5G, changed={14})[0], [])                                 # only other() changed

    def test_removed_module_name_counts_in_unchanged_functions(self):
        src = """\
        import os


        def f():
            return json.dumps(os.sep)
        """
        self.assertEqual(names(src, changed={1})[0], [])
        self.assertEqual(names(src, changed={1}, removed={"json"})[0], [(5, "f", "json")])

    def test_scan_finds_the_removed_import(self):
        # the change takes `import json` out of the top; f() is untouched but now raises NameError
        g = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            w = Path(d)
            subprocess.run(["git", "init", "-q"], cwd=w, check=True)
            (w / "m.py").write_text("import json\nimport os\n\n\ndef f():\n    return json.dumps(os.sep)\n",
                                    encoding="utf-8")
            subprocess.run([*g, "add", "m.py"], cwd=w, check=True)
            subprocess.run([*g, "commit", "-qm", "init"], cwd=w, check=True)
            head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=w, capture_output=True, text=True).stdout.strip()
            (w / "m.py").write_text("import os\n\n\ndef f():\n    return json.dumps(os.sep)\n", encoding="utf-8")
            (w / "new.py").write_text("def g():\n    return undefined_here\n", encoding="utf-8")
            res = namecheck.scan(w, {"repo": str(w), "base": head, "untracked": []})
        got = sorted((h["file"], h["func"], h["name"]) for h in res["hits"])
        self.assertEqual(got, [("m.py", "f", "json"), ("new.py", "g", "undefined_here")])
        self.assertEqual(res["files"], 2)

    def test_non_ascii_paths_and_new_files_from_a_subfolder(self):
        g = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            w = Path(d)
            (w / "sub").mkdir()
            subprocess.run(["git", "init", "-q"], cwd=w, check=True)
            (w / "sub" / "\u4e2d\u6587.py").write_text("import json\n\n\ndef f():\n    return 1\n", encoding="utf-8")
            (w / "util.py").write_text("def ok():\n    return 1\n", encoding="utf-8")
            subprocess.run([*g, "add", "."], cwd=w, check=True)
            subprocess.run([*g, "commit", "-qm", "init"], cwd=w, check=True)
            head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=w, capture_output=True, text=True).stdout.strip()
            (w / "sub" / "\u4e2d\u6587.py").write_text("\n\n\ndef f():\n    return json.dumps(1)\n", encoding="utf-8")
            (w / "sub" / "util.py").write_text("def g():\n    return missing\n", encoding="utf-8")
            res = namecheck.scan(w / "sub", {"repo": str(w), "base": head, "untracked": []})
        got = sorted((h["file"], h["name"]) for h in res["hits"])
        self.assertEqual(got, [("sub/util.py", "missing"), ("sub/\u4e2d\u6587.py", "json")])


class TestNoFalsePositives(unittest.TestCase):
    def test_candidates_are_per_function(self):
        src = """\
        def f():
            return foo


        def g():
            foo = 1
            return foo


        def outer():
            def inner():
                y = 1
                return y
            return y


        class K:
            def m(self):
                return [bar for bar in range(3)]


        def h():
            return bar
        """
        self.assertEqual(names(src)[0], [(2, "f", "foo"), (14, "outer", "y"), (23, "h", "bar")])

    def test_local_variable_annotations_are_never_evaluated(self):
        src = """\
        def f():
            y: OnlyForTypes = 1
            z: AlsoOnlyForTypes
            return y


        def g(x: "Quoted") -> "Quoted2":
            return x
        """
        self.assertEqual(names(src)[0], [])

    def test_builtins_do_not_depend_on_the_python_running_ccx(self):
        src = """\
        def f():
            return WindowsError, PythonFinalizationError, _IncompleteInputError, ExceptionGroup, aiter
        """
        self.assertEqual(names(src)[0], [])

    def test_fixed_builtins_cover_this_interpreter(self):
        # the fixed set is what keeps verdicts the same on 3.11-3.13 (CI runs each); a new one belongs in it
        if sys.version_info < (3, 15):
            self.assertEqual(set(dir(builtins)) - namecheck._BUILTINS_FIXED, set())

    def test_injected_and_guarded_names(self):
        src = """\
        import gettext
        gettext.install("app")


        def f():
            return _("hello"), get_ipython


        def g():
            try:
                return unicode
            except NameError:
                return str
        """
        self.assertEqual(names(src)[0], [])

    def test_class_body_inside_a_function(self):
        src = """\
        class K:
            def m(self):
                class Inner:
                    y = 2
                    z = y
                return Inner


        def e():
            return y
        """
        self.assertEqual(names(src)[0], [(10, "e", "y")])

    def test_method_named_top(self):
        # symtable takes any table named "top" for the module and calls its parameters global (stdlib poplib)
        src = """\
        class POP3:
            def top(self, which, howmuch):
                return self._longcmd(which, howmuch)
        """
        self.assertEqual(names(src)[0], [])

    def test_bom_is_read_like_python(self):
        hits, why = namecheck.check_source("﻿def f():\n    return undef3\n".encode("utf-8"), "b.py")
        self.assertIsNone(why)
        self.assertEqual([h["name"] for h in hits], ["undef3"])

    def test_unparsed_file_is_reported_not_failed(self):
        hits, why = names("def f(:\n    pass\n")
        self.assertEqual(hits, [])
        self.assertTrue(why.startswith("unparsed"), why)

    def test_dynamic_files_are_skipped(self):
        for src, why in [("from os import *\ndef f():\n    return path\n", "star import"),
                         ("def f():\n    globals()['late'] = 1\n    return late\n", "writes globals()"),
                         ("mod = globals()\nmod['X'] = 1\ndef f():\n    return X\n", "globals"),
                         ("exec('Y = 1')\ndef f():\n    return Y\n", "exec"),
                         ("import builtins\nbuiltins.Z = 1\ndef f():\n    return Z\n", "writes builtins"),
                         ("import cython\ndef f():\n    return lib\n", "Cython source"),
                         ("import sys\nfor n in ('A',):\n    setattr(sys.modules[__name__], n, 1)\n"
                          "def f():\n    return A\n", "sys.modules[__name__]"),
                         ("import sys\nsys.modules[__name__].__dict__.update(A=1)\ndef f():\n    return A\n",
                          "sys.modules[__name__]"),
                         ("vars().update({'X': 1})\ndef f():\n    return X\n", "vars() at module level"),
                         ("locals()['A'] = 1\ndef f():\n    return A\n", "locals() at module level"),
                         ("import builtins as b\nb.foo = 1\ndef f():\n    return foo\n", "writes builtins"),
                         ("import builtins as b\nsetattr(b, 'foo', 1)\ndef f():\n    return foo\n",
                          "writes builtins")]:
            hits, got = names(src)
            self.assertEqual((hits, got), ([], why), src)


    def test_locals_and_vars_inside_functions_keep_the_file_checked(self):
        src = "def f(a):\n    return vars(a), '{x}'.format(**locals()), nope\n"
        self.assertEqual(names(src), ([(2, "f", "nope")], None))

    def test_class_namespace_names_display_and_package_submodules(self):
        src = """\
        def f():
            class C:
                m = __module__
                q = __qualname__
            return C, display
        """
        self.assertEqual(names(src)[0], [])
        self.assertEqual(names("def f():\n    return __qualname__\n")[0], [(2, "f", "__qualname__")])
        pkg = "from .utils import x\nfrom .a.b import y\n\n\ndef f():\n    return utils.z, a.b\n"
        self.assertEqual(namecheck.check_source(pkg, "pkg/__init__.py")[0], [])
        self.assertEqual(sorted(h["name"] for h in namecheck.check_source(pkg, "pkg/mod.py")[0]), ["a", "utils"])

    def test_a_very_deep_expression_skips_only_that_file(self):
        hits, why = names("def f():\n    return " + " + ".join(["x"] * 20000) + "\n")
        self.assertEqual(hits, [])
        self.assertTrue(why and ("RecursionError" in why or "deeply nested" in why), why)


class TestScopes(unittest.TestCase):
    def test_future_annotations_type_checking_and_conditional_imports(self):
        src = """\
        from __future__ import annotations
        from typing import TYPE_CHECKING
        if TYPE_CHECKING:
            from pathlib import Path
        try:
            import tomllib
        except ImportError:
            tomllib = None


        def f(x: Path, y: NotImported) -> AlsoNot:
            global H
            H = 2
            return tomllib, Path, H
        """
        # Path is imported only for the type checker: the annotation is fine, the run-time read is a NameError
        self.assertEqual(names(src)[0], [(14, "f", "Path")])

    def test_type_checking_import_with_a_run_time_fallback(self):
        src = """\
        import typing
        if typing.TYPE_CHECKING:
            from pathlib import Path
            import collections.abc
        else:
            Path = str
        import collections


        def f(x: "Path"):
            return Path(x), collections.abc
        """
        self.assertEqual(names(src)[0], [])

    def test_comprehensions_walrus_match_lambda(self):
        src = """\
        def f(x, items):
            if (n := len(items)) > 0:
                pass
            z = [i for i in items if i]
            d = {k: v for k, v in items}
            g = list(j * n for j in z)
            nested = [a for row in items for a in row]
            fn = lambda q: q + n
            match x:
                case {"k": v2}:
                    return v2, z, d, g, nested, fn
                case Point(a=b):
                    return b
            return [undef1 for _ in items], (lambda: undef2)()
        """
        self.assertEqual(names(src)[0], [(12, "f", "Point"), (14, "f", "undef1"), (14, "f", "undef2")])

    def test_comprehension_iterable_is_the_enclosing_scope(self):
        src = """\
        def f():
            return [x for x in source]
        """
        self.assertEqual(names(src)[0], [(2, "f", "source")])

    def test_nonlocal_and_method_reading_class_attribute(self):
        src = """\
        def f():
            z = 1
            def inner():
                nonlocal z
                z += 1
                return z
            class C:
                attr = 1
                def m(self):
                    return attr
            return inner, C
        """
        self.assertEqual(names(src)[0], [(10, "m", "attr")])


class TestMode(unittest.TestCase):
    def test_flag_then_config_then_warn(self):
        self.assertEqual(namecheck.mode(SimpleNamespace(namecheck=None), {}), "warn")
        self.assertEqual(namecheck.mode(SimpleNamespace(namecheck=None), {"defaults": {"namecheck": "fail"}}), "fail")
        self.assertEqual(namecheck.mode(SimpleNamespace(namecheck="off"), {"defaults": {"namecheck": "fail"}}), "off")
        self.assertEqual(namecheck.mode(SimpleNamespace(namecheck=None), {"defaults": {"namecheck": "nope"}}), "warn")

    def test_shipped_default_is_warn(self):
        from ccx.config import load_config
        self.assertEqual(load_config(Paths(ROOT / "no-hub-here")).get("defaults", {}).get("namecheck"), "warn")


class TestThisRepo(unittest.TestCase):
    def test_no_hits_on_ccx_and_tests(self):
        # the measured false-positive rate on this repo, whole files (stricter than a run, which sees changes only)
        hits = []
        for d in ("ccx", "tests"):
            for f in sorted((ROOT / d).rglob("*.py")):
                hits += namecheck.check_source(f.read_bytes(), str(f.relative_to(ROOT)))[0]
        self.assertEqual([namecheck.line(h) for h in hits], [])


class InRepo(Env):
    """A committed a.py in the working folder, and `go`: one write run of a fake sub-agent on it."""

    def setUp(self):
        super().setUp()
        g = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run(["git", "init", "-q"], cwd=self.work, check=True)
        (self.work / "a.py").write_text("x = 1\n", encoding="utf-8")
        subprocess.run([*g, "add", "a.py"], cwd=self.work, check=True)
        subprocess.run([*g, "commit", "-qm", "init"], cwd=self.work, check=True)

    def go(self, content, *extra):
        env = {"FAKE_WRITE": f"{self.work / 'a.py'}={content}", "FAKE_REVIEW": "pass"}
        r = self.ccx("run", "--to", "codex", "--model", "gpt-6-luna", "--effort", "low", "--mode", "write",
                     "--no-fallback", *extra, "add f to a.py", env=env)
        self.assertIn(r.returncode, (0, 2), r.stderr)
        out = json.loads(r.stdout)
        rec = json.loads((Paths(self.hub).runs / out["run_id"] / "run.json").read_text(encoding="utf-8"))
        return out, rec


class TestRuns(InRepo):
    BAD = "def f():\n    return helper_never_imported()\n"

    def test_warn_by_default_shows_the_hit_and_tells_the_reviewer(self):
        out, rec = self.go(self.BAD, "--review", "on")
        self.assertEqual(rec["namecheck"]["mode"], "warn")
        self.assertEqual(out["namecheck"], ["a.py:2 f() uses undefined name 'helper_never_imported'"])
        self.assertTrue(out["ok"], out)
        self.assertNotEqual(rec.get("kind"), "check_failed")
        rev = [c for c in self.calls() if c["agent"] == "claude" and "[ccx review" in c["prompt"]]
        self.assertIn("ccx namecheck", rev[0]["prompt"])
        self.assertIn("helper_never_imported", rev[0]["prompt"])

    def test_fail_mode_fails_like_a_check_and_skips_the_command(self):
        marker = self.hub / "check-ran"
        check = f'"{sys.executable}" -c "open(r\'{marker}\', \'w\').close()"'
        out, rec = self.go(self.BAD, "--namecheck", "fail", "--check", check)
        self.assertEqual(rec["kind"], "check_failed")
        self.assertEqual(out["check"]["cmd"], f"ccx namecheck --run {rec['run_id']}")
        self.assertFalse(out["check"]["passed"])
        self.assertEqual(rec["check"]["reason"], "namecheck")
        self.assertFalse(marker.exists())
        self.assertIn("hint", out)

    def test_fail_mode_climbs_a_rung_and_the_next_rung_runs_the_real_check(self):
        marker = self.hub / "check-runs.txt"
        check = (f'"{sys.executable}" -c "import pathlib;f=pathlib.Path(r\'{marker}\');'
                 f'f.write_text(f.read_text()+\'x\' if f.exists() else \'x\')"')
        env = {"FAKE_WRITE": f"{self.work / 'a.py'}={self.BAD}",
               "FAKE_WRITE_RESUMED": f"{self.work / 'a.py'}=def f():\n    return 2\n"}
        r = self.ccx("run", "--to", "codex", "--tier", "T1", "--mode", "write", "--review", "off",
                     "--namecheck", "fail", "--check", check, "add f to a.py", env=env)
        out = json.loads(r.stdout)
        rec = json.loads((Paths(self.hub).runs / out["run_id"] / "run.json").read_text(encoding="utf-8"))
        self.assertTrue(out["ok"], out)
        self.assertIn("->", out.get("escalated", ""))
        self.assertEqual(rec["attempts"][0]["kind"], "check_failed")
        self.assertEqual(marker.read_text(), "x")             # not on the first rung, once on the second
        self.assertTrue(rec["check"]["passed"])
        self.assertEqual(rec["namecheck"]["hits"], [])        # the final scan replaced the first rung's hits
        prompts = [c["prompt"] for c in self.calls() if c["agent"] == "codex"]
        self.assertIn("`ccx namecheck --run", "".join(prompts))     # the ESCALATE prompt names the re-run

    def test_resume_keeps_the_mode_and_the_command_reruns_it(self):
        out, rec = self.go(self.BAD, "--namecheck", "fail", "--review", "off")
        self.assertEqual((rec["kind"], rec["namecheck_mode"]), ("check_failed", "fail"))
        self.assertIn("undefined names", out["hint"])
        r = self.ccx("namecheck", "--run", out["run_id"])
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("helper_never_imported", r.stdout)
        r = self.ccx("resume", out["run_id"], "try again", "--review", "off",
                     env={"FAKE_WRITE": f"{self.work / 'a.py'}={self.BAD}"})
        self.assertTrue(r.stdout, r.stderr)
        again = json.loads(r.stdout)
        rec2 = json.loads((Paths(self.hub).runs / again["run_id"] / "run.json").read_text(encoding="utf-8"))
        self.assertEqual((rec2["namecheck"]["mode"], rec2["kind"]), ("fail", "check_failed"))

    def test_a_blocked_run_still_gets_a_fresh_scan_but_is_not_failed_by_it(self):
        env = {"FAKE_WRITE": f"{self.work / 'a.py'}={self.BAD}", "FAKE_STATUS": "blocked"}
        r = self.ccx("run", "--to", "codex", "--model", "gpt-6-luna", "--effort", "low", "--mode", "write",
                     "--no-fallback", "--no-escalate", "--namecheck", "fail", "--review", "off", "x", env=env)
        out = json.loads(r.stdout)
        rec = json.loads((Paths(self.hub).runs / out["run_id"] / "run.json").read_text(encoding="utf-8"))
        self.assertNotEqual(rec.get("kind"), "check_failed")
        self.assertEqual(len(rec["namecheck"]["hits"]), 1)

    def test_a_hit_holds_back_the_probable_verdict(self):
        bad, _ = self.go(self.BAD, "--check", "exit 0", "--review", "off")
        good, _ = self.go("def f():\n    return 2\n", "--check", "exit 0", "--review", "off")
        r = self.ccx("verify", "--sweep", "--after-h", "0")
        got = [g["run_id"] for g in json.loads(r.stdout)["recorded"]]
        self.assertEqual(got, [good["run_id"]])
        self.assertNotIn(bad["run_id"], got)

    def test_command_on_files_and_on_the_working_tree(self):
        (self.work / "b.py").write_text(self.BAD, encoding="utf-8")
        r = self.ccx("namecheck", str(self.work / "b.py"))
        self.assertEqual(r.returncode, 1)
        self.assertIn("helper_never_imported", r.stdout)
        r = subprocess.run([sys.executable, str(ROOT / "ccx.py"), "namecheck", "--json"], cwd=self.work,
                           capture_output=True, text=True, env=self.env, encoding="utf-8")
        self.assertEqual(r.returncode, 1, r.stderr)              # b.py is untracked: a new file, checked whole
        r = self.ccx("namecheck", str(self.work / "a.py"))
        self.assertEqual(r.returncode, 0)

    def test_clean_change_and_off(self):
        _, rec = self.go("def f():\n    return 2\n")
        self.assertEqual(rec["namecheck"]["hits"], [])
        self.assertEqual(rec["namecheck"]["files"], 1)
        out, rec = self.go(self.BAD, "--namecheck", "off")
        self.assertNotIn("namecheck", rec)
        self.assertNotIn("namecheck", out)


# ---- the text output says which files were not checked (#1176) ----

def by_hand(capsys, *argv):
    rc = ccx_main(["namecheck", *argv])
    return rc, capsys.readouterr().out


def unread(path) -> str:
    """The `not_checked` entry of a file that cannot be read, in this system's words."""
    try:
        Path(path).read_bytes()
    except OSError as e:
        return f"{path}: {e.strerror or e}"
    raise AssertionError(f"{path} can be read")


@pytest.fixture
def three(tmp_path):
    good, broken, missing = tmp_path / "good.py", tmp_path / "broken.py", tmp_path / "missing.py"
    good.write_text("def f():\n    return 1\n", encoding="utf-8")
    broken.write_text("def f(:\n", encoding="utf-8")
    return str(good), str(broken), str(missing)


def test_a_file_that_cannot_be_read_is_named(three, capsys):
    _, _, missing = three
    assert by_hand(capsys, missing) == (0, f"namecheck: not checked: {unread(missing)}\n")


def test_a_file_that_cannot_be_parsed_is_named(three, capsys):
    _, broken, _ = three
    assert by_hand(capsys, broken) == (0, f"namecheck: not checked: {broken}: unparsed: SyntaxError line 1\n")


def test_good_and_bad_files_together(three, capsys):
    good, broken, missing = three
    assert by_hand(capsys, good, missing, broken) == (0, (
        f"namecheck: not checked: {unread(missing)}\n"
        f"namecheck: not checked: {broken}: unparsed: SyntaxError line 1\n"
        "namecheck: no undefined names in the files that were checked\n"))


def test_a_hit_and_a_file_not_checked(three, tmp_path, capsys):
    _, _, missing = three
    bad = tmp_path / "bad.py"
    bad.write_text("def f():\n    return nowhere\n", encoding="utf-8")
    assert by_hand(capsys, str(bad), missing) == (1, (
        f"{bad}:2 f() uses undefined name 'nowhere'\n"
        f"namecheck: not checked: {unread(missing)}\n"))


def test_nothing_left_out_prints_as_before(three, capsys):
    good, _, _ = three
    assert by_hand(capsys, good) == (0, "namecheck: no undefined names (1 file)\n")
    assert by_hand(capsys, good, good) == (0, "namecheck: no undefined names (2 files)\n")


def test_json_keeps_its_shape(three, capsys):
    good, broken, missing = three
    rc, out = by_hand(capsys, good, missing, broken, "--json")
    assert (rc, json.loads(out)) == (0, {"hits": [], "files": 2, "not_checked": [
        unread(missing), f"{broken}: unparsed: SyntaxError line 1"], "could_not_check": 2, "not_read": 1})


def test_odd_characters_in_a_name_do_not_reach_the_terminal(tmp_path, capsys):
    # ESC and a line separator, and a lone surrogate (how Python holds a name that is not UTF-8)
    odd = str(tmp_path / ("a" + chr(0x1B) + "b" + chr(0x2028) + "c" + chr(0xDCFF) + ".py"))
    why = unread(odd)[len(odd) + 2:]
    assert by_hand(capsys, odd) == (0, f"namecheck: not checked: {tmp_path / ('a b c' + chr(92) + 'udcff.py')}: {why}\n")


def changed_repo(tmp_path, monkeypatch, files):
    w = tmp_path / "repo"
    w.mkdir()
    g = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run(["git", "init", "-q"], cwd=w, check=True)
    subprocess.run([*g, "commit", "-qm", "init", "--allow-empty"], cwd=w, check=True)
    for name, src in files.items():
        (w / name).write_text(src, encoding="utf-8")
    monkeypatch.chdir(w)


def test_the_changes_path_names_them_too(tmp_path, monkeypatch, capsys):
    changed_repo(tmp_path, monkeypatch, {"good.py": "x = 1\n", "broken.py": "def f(:\n"})
    assert by_hand(capsys) == (0, (
        "namecheck: not checked: broken.py: unparsed: SyntaxError line 1\n"
        "namecheck: no undefined names in the files that were checked\n"))


def test_the_changes_path_says_how_many_its_list_leaves_out(tmp_path, monkeypatch, capsys):
    changed_repo(tmp_path, monkeypatch, {f"b{i:02}.py": "def f(:\n" for i in range(11)})
    rc, out = by_hand(capsys)
    lines = out.splitlines()
    assert rc == 0 and len(lines) == 11, out
    assert lines[:10] == [f"namecheck: not checked: b{i:02}.py: unparsed: SyntaxError line 1" for i in range(10)]
    assert lines[10] == "namecheck: 11 files were not checked; only the first 10 are listed"
    assert "no undefined names" not in out


def test_exactly_ten_beside_a_checked_file_is_a_whole_list(tmp_path, monkeypatch, capsys):
    files = {f"b{i:02}.py": "def f(:\n" for i in range(10)}
    changed_repo(tmp_path, monkeypatch, {**files, "good.py": "x = 1\n"})
    rc, out = by_hand(capsys)
    lines = out.splitlines()
    assert rc == 0 and len(lines) == 11, out
    assert lines[-1] == "namecheck: no undefined names in the files that were checked"


def test_hit_lines_are_printed_like_the_not_checked_ones(three, monkeypatch, capsys):
    # the hit lines and the not-checked lines are printed the same way: control characters become spaces
    good, _, _ = three
    name = "a" + chr(0x1B) + "b" + chr(0x2028) + "c"

    def found(file):
        hit = {"file": file, "line": 2, "func": "f", "name": "nowhere"}
        monkeypatch.setattr(namecheck, "check_source", lambda *a, **k: ([hit], None))

    said = ":2 f() uses undefined name 'nowhere'\n"
    found(name + chr(0xDCFF) + ".py")
    assert by_hand(capsys, good) == (1, "a b c" + chr(92) + "udcff.py" + said)
    found(name + ".py")
    rc, out = by_hand(capsys, good, "--json")
    assert rc == 1
    assert json.loads(out)["hits"][0]["file"] == name + ".py"            # the JSON alone, the name as it was (#1188)


# ---- every file that was not checked is told, and --json is one JSON document (#1188) ----

GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "core.autocrlf=false"]
CLEAN = "def f():\n    return 1\n"
HIT = "def f():\n    return nowhere\n"


def commit(w, files):
    for name, data in files.items():
        (w / name).write_bytes(data.encode("utf-8"))
    subprocess.run([*GIT, "add", "."], cwd=w, check=True)
    subprocess.run([*GIT, "commit", "-qm", "more"], cwd=w, check=True)


def head_snap(w):
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=w, capture_output=True, text=True).stdout.strip()
    return {"repo": str(w), "base": head, "untracked": []}


def refuse(monkeypatch, name, error):
    """Opening the file `name` to read it raises `error` (untracked.file_bytes), the other files open as usual."""
    real = os.open

    def opened(path, *a, **k):
        if os.path.basename(os.fspath(path)) == name:
            raise error
        return real(path, *a, **k)

    monkeypatch.setattr(os, "open", opened)


def test_no_permission_in_the_changes_is_told(tmp_path, monkeypatch, capsys):
    changed_repo(tmp_path, monkeypatch, {"locked.py": HIT, "good.py": CLEAN})
    refuse(monkeypatch, "locked.py", PermissionError(13, "Permission denied"))
    assert by_hand(capsys) == (0, (
        "namecheck: not checked: locked.py: Permission denied\n"
        "namecheck: no undefined names in the files that were checked\n"))
    rc, out = by_hand(capsys, "--json")
    res = json.loads(out)
    assert (rc, res["files"], res["not_checked"], res["not_read"]) == (0, 1, ["locked.py: Permission denied"], 1)


def test_nothing_readable_has_no_all_clear_line(tmp_path, monkeypatch, capsys):
    changed_repo(tmp_path, monkeypatch, {"locked.py": HIT})
    refuse(monkeypatch, "locked.py", PermissionError(13, "Permission denied"))
    assert by_hand(capsys) == (0, "namecheck: not checked: locked.py: Permission denied\n")


def test_a_file_that_goes_away_while_being_checked_is_told(tmp_path, monkeypatch):
    from ccx import review
    changed_repo(tmp_path, monkeypatch, {})
    w = tmp_path / "repo"
    commit(w, {"going.py": CLEAN, "removed.py": CLEAN})
    snap = head_snap(w)
    (w / "going.py").write_bytes(HIT.encode("utf-8"))
    (w / "new.py").write_bytes(HIT.encode("utf-8"))
    (w / "removed.py").unlink()                              # the run's own deletion: nothing to check, as before
    names, diff = review.changes(w, snap)
    assert sorted(names) == ["going.py", "new.py", "removed.py"]
    (w / "going.py").unlink()                                # gone after the list was made
    (w / "new.py").unlink()
    res = namecheck.scan(w, snap, names, diff)
    assert sorted(res["not_checked"]) == ["going.py: gone before it could be read",
                                          "new.py: gone before it could be read"]
    assert (res["files"], res["not_read"]) == (0, 2)


def test_a_name_git_could_not_give_in_utf8_says_so(tmp_path):
    # gitpaths.z_names puts U+FFFD for each byte of a name that is not UTF-8: that path opens nothing
    name = "a" + chr(0xFFFD) + ".py"
    res = namecheck.scan(tmp_path, {"repo": str(tmp_path)}, [name], f"--- /dev/null\n+++ b/{name}\n+x = 1\n")
    assert res["not_checked"] == [f"{name}: not opened: its name is not UTF-8"]


@pytest.mark.parametrize("data", [b"x = '\xff\xfe'\n", b"# coding: no-such-codec\nx = 1\n"])
def test_a_wrong_encoding_is_told_with_its_reason(data):
    hits, why = namecheck.check_source(data, "m.py")
    assert hits == [] and why.startswith("unparsed: SyntaxError: "), why
    assert "encoding" in why


def test_a_changed_file_git_reads_as_binary_is_told(tmp_path, monkeypatch, capsys):
    changed_repo(tmp_path, monkeypatch, {})
    w = tmp_path / "repo"
    commit(w, {"wide.py": CLEAN})
    (w / "wide.py").write_bytes(HIT.encode("utf-16"))        # what `>` in Windows PowerShell 5.1 writes
    assert by_hand(capsys) == (0, "namecheck: not checked: wide.py: changed, but git shows no changed lines "
                                  "(it may read the file as binary)\n")


def test_a_file_with_no_content_change_is_not_told(tmp_path, monkeypatch, capsys):
    changed_repo(tmp_path, monkeypatch, {})
    w = tmp_path / "repo"
    commit(w, {"same.py": CLEAN})
    monkeypatch.setattr("ccx.changed.changes", lambda *a, **k: (["same.py"], ""))    # listed, no hunk
    assert by_hand(capsys) == (0, "namecheck: no undefined names (0 files)\n")


def test_a_cut_list_says_how_many(tmp_path, monkeypatch, capsys):
    changed_repo(tmp_path, monkeypatch, {f"b{i:02}.py": "def f(:\n" for i in range(12)})
    rc, out = by_hand(capsys, "--json")
    res = json.loads(out)
    assert (len(res["not_checked"]), res["not_checked_total"]) == (10, 12)
    assert namecheck.unchecked(res)["count"] == 12


def test_named_files_are_all_listed(tmp_path, capsys):
    files = [str(tmp_path / f"missing{i:02}.py") for i in range(12)]
    rc, out = by_hand(capsys, *files)
    assert (rc, out) == (0, "".join(f"namecheck: not checked: {unread(f)}\n" for f in files))
    rc, out = by_hand(capsys, *files, "--json")
    assert len(json.loads(out)["not_checked"]) == 12 and "not_checked_total" not in json.loads(out)


def test_json_holds_a_name_utf8_cannot(tmp_path, capsys):
    odd = str(tmp_path / ("a" + chr(0xDCFF) + ".py"))        # a file name that is not UTF-8, as Python holds it
    rc, out = by_hand(capsys, odd, "--json")
    assert rc == 0 and json.loads(out)["not_checked"][0].startswith(odd + ": ")


@pytest.mark.parametrize("files, rc, hits, missed", [
    ({"a.py": HIT}, 1, 1, 0),
    ({"a.py": CLEAN}, 0, 0, 0),
    ({"a.py": HIT, "b.py": "def f(:\n"}, 1, 1, 1),
])
def test_json_is_all_of_stdout(tmp_path, monkeypatch, capsys, files, rc, hits, missed):
    changed_repo(tmp_path, monkeypatch, files)
    for argv in (["--json"], [*files, "--json"]):            # the changes, and files by name
        code, out = by_hand(capsys, *argv)
        res = json.loads(out)
        assert (code, len(res["hits"]), len(res.get("not_checked") or [])) == (rc, hits, missed), argv


STAR = "from os import *\n\n\ndef f():\n    return path\n"


def test_a_skip_by_design_is_marked_not_told_from_its_words():
    assert isinstance(namecheck.check_source(STAR, "m.py")[1], namecheck.ByDesign)
    for src in ("def f(:\n", b"x = '\xff'\n"):
        assert not isinstance(namecheck.check_source(src, "m.py")[1], namecheck.ByDesign), src


def test_the_cut_never_hides_a_file_that_could_not_be_checked(tmp_path, monkeypatch, capsys):
    changed_repo(tmp_path, monkeypatch, {**{f"a{i:02}.py": STAR for i in range(10)}, "z.py": "def f(:\n"})
    rc, out = by_hand(capsys, "--json")
    res = json.loads(out)
    assert (res["could_not_check"], res["not_checked_total"], res["not_checked"][0]) == (
        1, 11, "z.py: unparsed: SyntaxError line 1")
    assert namecheck.unchecked(res) == {"count": 1, "files": ["z.py: unparsed: SyntaxError line 1"]}


def test_only_skips_by_design_say_nothing_new(tmp_path, monkeypatch, capsys):
    changed_repo(tmp_path, monkeypatch, {f"a{i:02}.py": STAR for i in range(11)})
    res = json.loads(by_hand(capsys, "--json")[1])
    assert "could_not_check" not in res and namecheck.unchecked(res) is None


def test_what_the_receipt_says_was_not_checked():
    assert namecheck.unchecked(None) is None
    assert namecheck.unchecked({"hits": [], "files": 3}) is None
    assert namecheck.unchecked({"hits": [], "files": 1, "not_checked": ["m.py: star import"]}) is None
    assert namecheck.unchecked({"hits": [], "files": 0, "skipped": "no undo snapshot (not a git repo?)"}) is None
    assert namecheck.unchecked({"not_checked": [f"{i}.py: x" for i in range(7)], "could_not_check": 7}) == {
        "count": 7, "files": [f"{i}.py: x" for i in range(5)]}
    assert namecheck.unchecked({"files": 0, "base": "abc", "skipped": "the change could not be read: git diff"}) == {
        "reason": "the change could not be read: git diff"}
    assert namecheck.unchecked({"files": 0, "error": "OSError: no"}) == {"reason": "OSError: no"}


class TestReceiptTellsUncheckedFiles(InRepo):
    def test_a_one_line_receipt_tells_them(self):
        (self.work / "test_ok.py").write_text("def test_ok():\n    pass\n", encoding="utf-8")
        check = f'"{sys.executable}" -m pytest -q -p no:cacheprovider test_ok.py'
        out, rec = self.go("def f(:\n", "--check", check, "--review", "off")
        self.assertEqual(rec["namecheck"]["not_checked"], ["a.py: unparsed: SyntaxError line 1"])
        self.assertEqual(out["view"], "line")
        self.assertEqual(out["namecheck_not_checked"], {"count": 1, "files": ["a.py: unparsed: SyntaxError line 1"]})
        self.assertIn("namecheck: 1 file not checked", out["recap"])

    def test_a_whole_receipt_tells_them_too(self):
        out, _ = self.go("def f(:\n", "--review", "off")
        self.assertEqual(out["namecheck_not_checked"]["count"], 1)
        self.assertIn("namecheck: 1 file not checked", out["recap"])

    def clean_run(self, content):
        """A run with a real passing check, so its receipt can be one line."""
        (self.work / "test_ok.py").write_text("def test_ok():\n    pass\n", encoding="utf-8")
        check = f'"{sys.executable}" -m pytest -q -p no:cacheprovider test_ok.py'
        return self.go(content, "--check", check, "--review", "off")

    def receipts(self, rec):
        """The three places a lead reads, from one record: compact, the one line, the recap."""
        from ccx import leadview
        from ccx.delegate import compact, recap
        res = compact(rec)
        res["recap"] = recap(rec, res)
        return res, leadview.line(res), res["recap"]

    def test_a_star_import_leaves_the_receipt_word_for_word(self):
        out, rec = self.clean_run(STAR)
        self.assertEqual(rec["namecheck"]["not_checked"], ["a.py: star import"])     # still in run.json
        self.assertNotIn("namecheck_not_checked", out)
        self.assertNotIn("not checked", out["recap"])
        without = {**rec, "namecheck": {k: v for k, v in rec["namecheck"].items() if k != "not_checked"}}
        self.assertEqual(self.receipts(rec), self.receipts(without))

    def test_why_the_whole_check_did_not_happen_reaches_all_three(self):
        _, rec = self.clean_run("def f():\n    return 2\n")
        for whole in ({"error": "OSError: no"}, {"skipped": "the change could not be read: OSError: no"}):
            nc = {"hits": [], "files": 0, "mode": "warn", "base": rec["namecheck"]["base"], **whole}
            res, one, said = self.receipts({**rec, "namecheck": nc})
            why = {"reason": next(iter(whole.values()))}
            self.assertEqual((res["namecheck_not_checked"], one["namecheck_not_checked"]), (why, why))
            self.assertIn("namecheck: the changed files were not checked", said)
            self.assertIn("namecheck: the changed files were not checked", one["recap"])

    def test_all_read_says_nothing_new(self):
        out, _ = self.go("def f():\n    return 2\n", "--check", "exit 0", "--review", "off")
        self.assertNotIn("namecheck_not_checked", out)
        self.assertNotIn("not checked", out["recap"])


if __name__ == "__main__":
    unittest.main()
