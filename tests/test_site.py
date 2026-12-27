"""The website build works with a relative --out, as the Pages workflow calls it (it failed on 2026-10-25)."""
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent


class TestSiteBuild(unittest.TestCase):
    def test_relative_out(self):
        with tempfile.TemporaryDirectory() as d:
            # as on the build machine: nobody has agreed for it (tests/agreed)
            env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
            r = subprocess.run([sys.executable, str(ROOT / "scripts" / "build_site.py"), "--out", "_site"],
                               cwd=d, env=env, capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(r.returncode, 0, r.stdout[-800:] + r.stderr[-800:])
            self.assertTrue((Path(d) / "_site" / "index.html").exists())
            self.assertTrue((Path(d) / "_site" / "demo" / "index.html").exists())
            demo = (Path(d) / "_site" / "demo" / "index.html").read_text(encoding="utf-8")
            self.assertIn("8 runs", demo)
            for page in ("index.html", "zh/index.html"):          # every image a page shows is in the built site
                html = (Path(d) / "_site" / page).read_text(encoding="utf-8")
                for src in re.findall(r'<img src="([^"]+)"', html):
                    if "://" not in src:
                        self.assertTrue(((Path(d) / "_site" / page).parent / src).resolve().exists(), (page, src))


    def build(self, *lines):
        """The script with the slow part taken out, then `lines`."""
        code = "\n".join(["import sys", f"sys.path.insert(0, {str(ROOT / 'scripts')!r})", "import build_site as b",
                          "b.sample_dashboard = lambda out: (out.parent.mkdir(), out.write_text('demo'))", *lines, "sys.exit(b.main())"])
        return subprocess.run([sys.executable, "-c", code, "--out", "_site"], cwd=self.d, capture_output=True, text=True, encoding="utf-8")

    def test_only_what_it_made_is_replaced(self):
        with tempfile.TemporaryDirectory() as d:
            self.d, site = Path(d), Path(d) / "_site"
            site.mkdir()
            (site / "mine.html").write_text("by hand")
            r = self.build()
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("Nothing was built or removed", r.stderr)
            self.assertEqual([p.name for p in site.iterdir()], ["mine.html"])
            (site / "mine.html").unlink()                           # an empty folder is fine, and then its own again
            for _ in range(2):
                r = self.build()
                self.assertEqual(r.returncode, 0, r.stderr)
            page = (site / "index.html").read_bytes()
            for name in ("a.txt", "index.html"):                    # one added, one changed
                (site / name).write_text("by hand")
                before = {p: p.read_bytes() for p in site.rglob("*") if p.is_file()}
                self.assertIn(f"added or changed since: {name}", self.build().stderr)
                self.assertEqual({p: p.read_bytes() for p in site.rglob("*") if p.is_file()}, before)
                (site / "a.txt").unlink(missing_ok=True)
            (site / "index.html").write_bytes(page)
            self.assertEqual(self.build().returncode, 0)

    def test_a_build_that_fails_leaves_the_old_site(self):
        with tempfile.TemporaryDirectory() as d:
            self.d, site = Path(d), Path(d) / "_site"
            self.assertEqual(self.build().returncode, 0)
            self.assertNotEqual(self.build("def no(out): raise SystemExit('no report')", "b.sample_dashboard = no").returncode, 0)
            self.assertEqual((site / "demo" / "index.html").read_text(), "demo")
            self.assertEqual([p.name for p in Path(d).iterdir()], ["_site"])

    def test_what_was_put_there_during_the_build_stays(self):
        with tempfile.TemporaryDirectory() as d:
            self.d, site = Path(d), Path(d) / "_site"
            self.assertEqual(self.build().returncode, 0)
            r = self.build("build = b.sample_dashboard", "def slow(out): build(out); open('_site/mine.html', 'w').close()", "b.sample_dashboard = slow")
            self.assertIn("added or changed since: mine.html", r.stderr)
            self.assertTrue((site / "mine.html").exists() and (site / "index.html").exists())

    def test_an_old_site_that_cannot_be_put_back_is_kept(self):
        with tempfile.TemporaryDirectory() as d:
            self.d = Path(d)
            self.assertEqual(self.build().returncode, 0)
            r = self.build("from pathlib import Path", "real = Path.rename", "def held(a, to):",
                           "    if to.name == '_site': raise OSError('held')", "    return real(a, to)", "Path.rename = held")
            kept = [p for p in self.d.iterdir()]
            self.assertEqual(len(kept), 1, r.stderr)
            self.assertIn(kept[0].name, r.stderr)
            self.assertTrue((kept[0] / "index.html").exists())

    @unittest.skipUnless(sys.platform == "win32", "junctions are of Windows")
    def test_a_junction_stays_one(self):
        """Python 3.11 calls a junction no link: it was moved away and a plain folder came in its place."""
        import _winapi
        with tempfile.TemporaryDirectory() as d:
            self.d = Path(d)
            real, out = self.d / "real", self.d / "_site"
            real.mkdir()
            _winapi.CreateJunction(str(real), str(out))
            for built in (False, True):
                with self.subTest(built=built):
                    if built:                                       # by this script, in the folder it leads to
                        os.rmdir(out)
                        self.assertEqual(self.build().returncode, 0)
                        real.rmdir()
                        out.rename(real)
                        _winapi.CreateJunction(str(real), str(out))
                    before = sorted(f.name for f in real.rglob("*"))
                    self.assertIn("a link", self.build().stderr)
                    self.assertEqual((os.path.samefile(out, real), sorted(f.name for f in real.rglob("*"))), (True, before))
            os.rmdir(out)                                           # before the folder goes: 3.11 would follow it

    def test_what_windows_calls_a_junction_is_a_link(self):
        """The same where there are none: by what `os.lstat` says of one."""
        spec = importlib.util.spec_from_file_location("build_site_junction", ROOT / "scripts" / "build_site.py")
        site = importlib.util.module_from_spec(spec)
        with mock.patch.object(sys, "path", list(sys.path)):
            spec.loader.exec_module(site)
        with tempfile.TemporaryDirectory() as d:
            out, inner = Path(d) / "out", Path(d) / "out" / "assets"
            inner.mkdir(parents=True)
            real = os.lstat
            for where, tag, says in ((out, 0xA0000003, "a link"), (inner, 0xA0000003, "assets"), (out, 0x9000001A, "")):     # the last: OneDrive
                def lstat(path, *a, _where=where, _tag=tag, **kw):
                    got = real(path, *a, **kw)
                    return SimpleNamespace(st_reparse_tag=_tag, st_mode=got.st_mode) if Path(path) == _where else got
                (out / site.MADE).write_text(json.dumps({"assets": "folder"}), encoding="utf-8")
                with self.subTest(where=where.name, tag=tag), mock.patch.object(site.os, "lstat", lstat):
                    self.assertIn(says, site.not_ours(out)) if says else self.assertEqual(site.not_ours(out), "")

    @unittest.skipIf(sys.platform == "win32", "links need a right there")
    def test_a_link_is_not_followed(self):
        with tempfile.TemporaryDirectory() as d:
            self.d = Path(d)
            (self.d / "real").mkdir()
            (self.d / "_site").symlink_to(self.d / "real")
            self.assertIn("a link", self.build().stderr)
            self.assertTrue((self.d / "_site").is_symlink())


class TestPagesWorkflow(unittest.TestCase):
    """The site redeploys when main changes what it is built from (it stayed stale after 2026-10-31, #658)."""

    def setUp(self):
        self.text = (ROOT / ".github" / "workflows" / "pages.yml").read_text(encoding="utf-8")

    def test_push_to_main_triggers(self):
        on = self.text.split("permissions:")[0]
        self.assertIn("push:", on)
        self.assertRegex(on, r"(?m)^  push:\n    branches: \[main\]\n    paths:\n")  # keys sit under push
        for path in ("site/**", "docs/assets/**", "scripts/build_site.py", "ccx/**", "tests/fakes/**"):
            self.assertRegex(on, rf'(?m)^      - "{re.escape(path)}"$')

    def test_manual_run_kept(self):
        self.assertIn("workflow_dispatch:", self.text)

    def test_release_checklist_mentions_site(self):
        for name in ("maintenance.md", "maintenance.zh.md"):
            self.assertIn("pages.yml", (ROOT / "docs" / name).read_text(encoding="utf-8"), name)


if __name__ == "__main__":
    unittest.main()
