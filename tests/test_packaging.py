"""What PyPI shows (P1-6, 2026-10-31): README.md is the package's long description, and PyPI resolves no relative
link or image, so every one in README.md is an absolute URL, and the ones into this repository name files that
exist; the metadata a PyPI page lists is there. README.zh.md is not on PyPI and keeps its relative links."""
import fnmatch
import re
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BLOB = "https://github.com/SUPERD6/relayo/blob/main/"
RAW = "https://raw.githubusercontent.com/SUPERD6/relayo/main/"


def link_targets(text: str) -> list[str]:
    text = re.sub(r"^ {0,3}(```|~~~).*?^ {0,3}\1", "", text, flags=re.S | re.M)   # fenced code: no links there
    text = re.sub(r"`[^`\n]+`", "", text)
    out = re.findall(r"""\b(?:src|href)\s*=\s*["']([^"']+)["']""", text, flags=re.I)
    for srcset in re.findall(r"""\bsrcset\s*=\s*["']([^"']+)["']""", text, flags=re.I):
        out += [c.split()[0] for c in srcset.split(",") if c.strip()]
    out += re.findall(r"\]\(\s*<?([^)\s>]+)", text)                    # [x](target "title"), ![x](<target>)
    out += re.findall(r"^ {0,3}\[[^\]]+\]:\s*<?(\S+?)>?(?:\s|$)", text, flags=re.M)   # [x]: target
    return out


def relative_targets(text: str) -> list[str]:
    return [t for t in link_targets(text) if not re.match(r"^([a-z][a-z0-9+.-]*:|#)", t, flags=re.I)]


class TestPyPIPage(unittest.TestCase):
    def test_readme_links_and_images_are_absolute(self):
        self.assertEqual(relative_targets((ROOT / "README.md").read_text(encoding="utf-8")), [],
                         f"PyPI renders README.md without the repository: use {BLOB}<path> for links and "
                         f"{RAW}<path> for images")

    def test_readme_links_into_the_repository_name_real_files(self):
        missing = []
        for t in link_targets((ROOT / "README.md").read_text(encoding="utf-8")):
            for base in (BLOB, RAW):
                if t.startswith(base):
                    path = t[len(base):].split("#")[0].split("?")[0]
                    if path and not (ROOT / path).exists():
                        missing.append(t)
        self.assertEqual(missing, [])

    def test_finder_sees_relative_ones(self):
        md = ('<img src="docs/a.svg"> <IMG SRC=\'docs/c.svg\'> [x](docs/b.md "t") [y](#z) [w](https://e.x/) '
              '<source srcset="https://e.x/1.svg 1x, docs/d.svg 2x"> [m](mailto:a@example.com)\n'
              '[ref]: docs/e.md\n```\nd[0](x) <img src="docs/code.svg">\n```\n`a[i](j)`\n')
        self.assertEqual(sorted(relative_targets(md)), ["docs/a.svg", "docs/b.md", "docs/c.svg", "docs/d.svg",
                                                         "docs/e.md"])

    def test_install_commands_have_no_and_and(self):
        # Windows PowerShell 5.1 has no `&&` (#659): an install command is one command per line.
        bad = []
        for name in ("README.md", "README.zh.md", "docs/install.md", "docs/install.zh.md"):
            text = (ROOT / name).read_text(encoding="utf-8")
            for block in re.findall(r"^ {0,3}(?:```|~~~).*?\n(.*?)^ {0,3}(?:```|~~~)", text, flags=re.S | re.M):
                for line in block.splitlines():
                    if "&&" in line and re.search(r"pipx|pip install|ccx setup|plugin", line):
                        bad.append(f"{name}: {line.strip()}")
        self.assertEqual(bad, [])

    def test_plugin_commands_name_the_tag_of_this_version(self):
        # The tag decides which plugin.json is installed, so a tag from before a rename or a release installs another plugin.
        # The records of real runs further down keep the tag they were run with.
        want = "v" + re.search(r'__version__ = "([^"]+)"', (ROOT / "ccx/__init__.py").read_text(encoding="utf-8")).group(1)
        for name, records in (("docs/install.md", "**Installed it as relayline?**"),
                              ("docs/install.zh.md", "**以前装的是 relayline？**")):
            text = (ROOT / name).read_text(encoding="utf-8")
            self.assertEqual(text.count(records), 1, name)
            with self.subTest(name):
                self.assertEqual(set(re.findall(r"[#@](v\d+\.\d+\.\d+)", text[:text.index(records)])), {want})

    def test_metadata_for_the_project_page(self):
        with open(ROOT / "pyproject.toml", "rb") as f:
            project = tomllib.load(f)["project"]
        self.assertEqual((project["name"], project["scripts"]["ccx"], project["readme"]),
                         ("relayo", "ccx.cli:main", "README.md"))
        self.assertEqual(project["license"], "MIT")
        self.assertTrue({"Homepage", "Repository", "Issues"} <= set(project["urls"]))
        py = {c.rsplit(" :: ", 1)[-1] for c in project["classifiers"] if c.startswith("Programming Language :: Python :: 3.")}
        self.assertEqual(py, {"3.11", "3.12", "3.13"})          # what CI runs (.github/workflows/test.yml)

    def test_notify_script_ships_in_the_package(self):
        # ccx notify on Windows runs ccx/notify.ps1 next to notify_desktop.py; a wheel without it fails every send.
        with open(ROOT / "pyproject.toml", "rb") as f:
            tool = tomllib.load(f)["tool"]["setuptools"]
        self.assertIn("ccx", tool["packages"])
        shipped = [g for g in tool["package-data"]["ccx"] if fnmatch.fnmatch("notify.ps1", g)]
        self.assertTrue(shipped, "add notify.ps1 to [tool.setuptools.package-data] ccx")
        self.assertTrue((ROOT / "ccx" / "notify.ps1").is_file())

    def test_quota_panel_ships_with_both_scripts(self):
        with open(ROOT / "pyproject.toml", "rb") as f:
            tool = tomllib.load(f)["tool"]["setuptools"]
        self.assertTrue({"ccx.console", "ccx.console.panels"} <= set(tool["packages"]))
        for name in ("shell.js", "quota.js"):
            path = ROOT / "ccx" / "ui_static" / "panels" / name
            self.assertTrue(path.is_file())
            self.assertTrue(any(path in (ROOT / "ccx").glob(pattern)
                                for pattern in tool["package-data"]["ccx"]))


if __name__ == "__main__":
    unittest.main()
