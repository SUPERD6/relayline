"""The website build works with a relative --out, as the Pages workflow calls it (it failed on 2026-10-25)."""
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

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
