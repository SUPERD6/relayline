"""#1569: docs/settings.md and docs/settings.zh.md name only settings that exist in config/tiers.toml."""
import re
import sys
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ccx.settings import SETTINGS  # noqa: E402

PAGES = ("docs/settings.md", "docs/settings.zh.md")
UNSHIPPED = {"ui.lang"}          # `ccx config set` keys that have no line in tiers.toml: unset is the default
FILES = (".toml", ".md", ".json", ".py")
EVERYDAY = {"routing.mode", "defaults.tradeoff", "policy.picked", "review.mode", "autonomy.level", "run.max_usd",
            "defaults.timeout_sec", "security.allowed_models", "projects.roots", "ui.lang",
            "providers.<name>.daily_usd"}          # the rows #1569 asks for, without the quota relay (experimental)


def keys_in(text: str) -> set[str]:
    """Every dotted name written inside backticks, file names aside."""
    found = set()
    for span in re.findall(r"`([^`\n]+)`", text):
        for name in re.findall(r"(?<![\w./-])[a-z_]\w*(?:\.(?:<name>|\w+))+(?![\w/])", span):
            if not name.endswith(FILES):
                found.add(name)
    return found


def in_config(key: str, table: dict) -> bool:
    """`<name>` stands for any one table, e.g. providers.<name>.daily_usd."""
    head, _, rest = key.partition(".")
    if head == "<name>":
        return any(isinstance(v, dict) and in_config(rest, v) for v in table.values())
    if head not in table:
        return False
    return not rest or (isinstance(table[head], dict) and in_config(rest, table[head]))


class TestSettingsPage(unittest.TestCase):
    def setUp(self):
        self.config = tomllib.loads((ROOT / "config" / "tiers.toml").read_text(encoding="utf-8"))
        self.text = {p: (ROOT / p).read_text(encoding="utf-8") for p in PAGES}

    def test_every_key_on_the_page_exists(self):
        for page, text in self.text.items():
            unknown = sorted(k for k in keys_in(text) - UNSHIPPED if not in_config(k, self.config))
            self.assertEqual(unknown, [], f"{page} names settings config/tiers.toml does not have")

    def test_unshipped_keys_are_real_settings(self):
        for key in UNSHIPPED:
            self.assertIn(key, SETTINGS)
            self.assertFalse(in_config(key, self.config), f"{key} is in tiers.toml now: take it out of UNSHIPPED")

    def test_the_keys_config_set_does_not_take_are_named_at_the_top(self):
        for page, text in self.text.items():
            top = text.split("\n## ")[0]
            self.assertEqual(sorted(keys_in(text) - set(SETTINGS) - keys_in(top)),
                             ["pay_per_token.dsh.daily_usd", "providers.<name>.daily_usd"], page)   # "the two" caps
            self.assertEqual(sorted(keys_in(top) & set(SETTINGS)), [], page)

    def test_both_pages_name_the_same_keys_and_link_each_other(self):
        en, zh = (self.text[p] for p in PAGES)
        self.assertEqual(keys_in(en), keys_in(zh))
        self.assertIn("](settings.zh.md)", en)
        self.assertIn("](settings.md)", zh)

    def test_the_everyday_table_lists_every_required_key(self):
        for page, text in self.text.items():
            table = text.split("\n## ")[1]          # the first section: the everyday table
            first_cells = [line.split("|")[1] for line in table.splitlines() if line.startswith("|")]
            listed = set().union(*map(keys_in, first_cells))
            self.assertEqual(sorted(EVERYDAY - listed), [], f"{page} lost a row from the everyday table")

    def test_a_key_that_does_not_exist_is_caught(self):
        self.assertEqual(keys_in("`review.no_such_key` in `tiers.toml`"), {"review.no_such_key"})
        self.assertFalse(in_config("review.no_such_key", self.config))
        self.assertFalse(in_config("providers.<name>.no_such_key", self.config))
        self.assertTrue(in_config("providers.<name>.daily_usd", self.config))


if __name__ == "__main__":
    unittest.main()
