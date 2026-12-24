"""#919 A4: every key `ccx config set` accepts (ccx/settings.py SETTINGS) is written on the advanced page, English and
Chinese, so the page that says "nothing was removed" is also a complete list of what can be changed."""
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ccx.settings import SETTINGS  # noqa: E402

PAGES = ("docs/advanced.md", "docs/advanced.zh.md")


def mentions(text: str, key: str) -> bool:
    """The whole dotted key, not as the tail of a longer name (`review.mode` is not found in `xreview.mode`)."""
    return re.search(r"(?<![\w.])" + re.escape(key) + r"(?![\w.])", text) is not None


class TestAdvancedPageListsEveryKey(unittest.TestCase):
    def test_every_setting_is_on_both_pages(self):
        for page in PAGES:
            text = (ROOT / page).read_text(encoding="utf-8")
            missing = [k for k in SETTINGS if not mentions(text, k)]
            self.assertEqual(missing, [], f"{page} does not mention these `ccx config set` keys "
                                         "(write each key whole and in backticks; a key glued to a following '.' is not found)")

    def test_finder_matches_whole_keys_only(self):
        self.assertTrue(mentions("| `review.mode` (`read`) |", "review.mode"))
        self.assertFalse(mentions("xreview.mode and review.mode.x", "review.mode"))


class TestDocsIndex(unittest.TestCase):
    """#919 A5: docs/README.md and docs/README.zh.md are the catalog of docs/; every link in them opens a real file."""

    def links(self, name: str) -> list[str]:
        text = (ROOT / "docs" / name).read_text(encoding="utf-8")
        return [t.split("#")[0] for t in re.findall(r"\]\(\s*<?([^)\s>]+)", text)
                if not re.match(r"^([a-z][a-z0-9+.-]*:|#)", t, flags=re.I)]

    def test_every_link_points_at_a_real_file(self):
        for name in ("README.md", "README.zh.md"):
            missing = [t for t in self.links(name) if not (ROOT / "docs" / t).resolve().exists()]
            self.assertEqual(missing, [], f"docs/{name} links to files that do not exist")

    def test_the_two_pages_link_to_each_other(self):
        self.assertIn("README.zh.md", self.links("README.md"))
        self.assertIn("README.md", self.links("README.zh.md"))

    def test_chinese_page_lists_the_same_pages_as_the_english_one(self):
        def pages(name: str) -> set[str]:
            return {t.removesuffix(".zh.md").removesuffix(".md") for t in self.links(name) if t.endswith(".md")
                    and not t.startswith("..")}
        self.assertEqual(pages("README.md"), pages("README.zh.md"))


if __name__ == "__main__":
    unittest.main()
