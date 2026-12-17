"""#1260: a long handoff's session-start summary keeps its decision / constraint sections and says what it cut."""
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ccx import project  # noqa: E402

HEAD = "<!-- ccx:handoff from=codex to=claude ts=2026-12-16T10:00:00 -->\n# Handoff codex -> claude\n\n"


def _doc(decision_heading="## Decisions (and why)", n=12, extra=""):
    decisions = "\n".join(f"- decision number {i}: use the cents type because floats drift ({i})" for i in range(n))
    done = "\n".join(f"- finished step {i} with a long explanation " + "x" * 60 for i in range(30))
    nxt = "\n".join(f"- next step {i} " + "y" * 80 for i in range(20))
    keyf = "\n".join(f"- src/module_{i}.py" for i in range(40))
    return (f"## Done\n{done}\n{decision_heading}\n{decisions}\n## In progress / where it stopped\n- halfway\n"
            f"## Next\n{nxt}\n## Key files\n{keyf}\n## Open questions\n- who owns the cache?\n{extra}")


def _old_summary(text: str, limit: int = 2500) -> str:
    """The summary as it was before #1260 (same keep list, file order, one cut at the limit)."""
    title, keep, cur, skip_item = "", [], None, False
    for line in text.splitlines():
        if line.startswith("# ") and not title:
            title = line
        elif line.startswith("## "):
            cur = line if any(k in line.lower() for k in project.HANDOFF_KEEP) else None
            if cur:
                keep.append(["", cur])
            skip_item = False
        elif cur:
            if line.lstrip().startswith(("- [x]", "- [X]")):
                skip_item = True
                continue
            if skip_item and line.startswith(("  ", "\t")) and not line.lstrip().startswith("- "):
                continue
            skip_item = False
            keep[-1].append(line)
    if not keep:
        return text[:limit]
    out = "\n".join([title, *("\n".join(sec).rstrip() for sec in keep)]).strip()
    return out if len(out) <= limit else out[:limit] + "\n…"


class TestSummaryKeepsDecisions(unittest.TestCase):
    def test_long_handoff_keeps_every_decision(self):
        text = _doc()
        self.assertGreater(len(text), 3500)
        out = project._handoff_summary(text)
        for i in range(12):
            self.assertIn(f"decision number {i}:", out)
        self.assertLess(out.index("decision number 0"), out.index("## Next"))   # decisions come first

    def test_other_headings_are_recognised(self):
        for heading in ("## Constraints", "## 已定的决定 / Decisions", "## 约束", "## Must keep", "## 必须保留",
                        "## 约定"):
            out = project._handoff_summary(_doc(heading))
            self.assertIn("decision number 11:", out, heading)

    def test_cut_is_announced_and_names_the_sections(self):
        out = project._handoff_summary(_doc())
        self.assertIn("other sections were cut", out)
        self.assertIn("read the full handoff", out)

    def test_decisions_come_first_even_when_they_are_last_in_the_file(self):
        text = _doc().replace("## Decisions (and why)", "## Next-ish").replace(
            "## Open questions", "## Decisions\n- the late decision\n## Open questions")
        out = project._handoff_summary(text)
        self.assertIn("the late decision", out)
        self.assertLess(out.index("the late decision"), out.index("## Key files") if "## Key files" in out else 10**9)

    def test_huge_decision_section_is_cut_per_item_with_a_count(self):
        out = project._handoff_summary(_doc(n=400))
        self.assertIn("decision number 0:", out)
        m = re.search(r"(\d+) more decision/constraint item\(s\) not shown", out)
        self.assertTrue(m)
        shown = len(re.findall(r"^- decision number \d+:.*\(\d+\)$", out, re.M))     # every shown item is whole
        self.assertEqual(shown + int(m.group(1)), 400)

    def test_huge_decision_section_leaves_the_other_sections_as_they_were(self):
        text = _doc(n=400)
        out = project._handoff_summary(text)
        no_dec = text.replace("## Decisions (and why)", "## Background")
        old = _old_summary(no_dec)                   # the other sections alone, the way they always read
        body = old[old.index("## In progress"):]
        self.assertIn(body.split("\n…")[0], out)
        self.assertIn("## Next", out)
        self.assertIn("## In progress", out)

    def test_decision_part_stays_within_its_own_budget(self):
        out = project._handoff_summary(_doc(n=400))
        self.assertLessEqual(len(out), project.HANDOFF_FIRST_CAP + 2500 + 400)

    def _whole_and_counted(self, text, pattern, total):
        out = project._handoff_summary(text)
        m = re.search(r"(\d+) more decision/constraint item\(s\) not shown", out)
        self.assertTrue(m, out[-300:])
        shown = len(re.findall(pattern, out, re.M))
        self.assertEqual(shown + int(m.group(1)), total)
        self.assertLess(len(out), project.HANDOFF_FIRST_CAP + 2500 + 400)

    def test_numbered_items_are_cut_per_item(self):
        for fmt in ("{i}. ", "{i}) ", "{i}、"):
            with self.subTest(fmt=fmt):
                body = "\n".join(fmt.format(i=i + 1) + f"numbered decision {i} " + "z" * 40 for i in range(300))
                self._whole_and_counted(f"## 决定\n{body}\n## Next\n- go\n", r"^\d+[.)、] numbered decision|^\d+[.)、]numbered",
                                        300)

    def test_paragraphs_without_a_list_are_cut_per_paragraph(self):
        body = "\n\n".join(f"paragraph decision {i} " + "w" * 180 for i in range(60))
        self._whole_and_counted(f"## Decisions\n{body}\n## Next\n- go\n", r"^paragraph decision", 60)

    def test_one_huge_item_shows_its_first_part_and_says_so(self):
        out = project._handoff_summary("## Decisions\n- " + "h" * 30000 + "\n## Next\n- go\n")
        self.assertLess(len(out), project.HANDOFF_FIRST_CAP + 600)
        self.assertIn("shown only in part", out)
        self.assertIn("- go", out)

    def test_a_later_constraints_section_keeps_its_first_items(self):
        text = _doc(n=400) + "## Constraints\n- never touch the billing table\n- keep the CLI flags\n"
        out = project._handoff_summary(text)
        self.assertIn("never touch the billing table", out)
        self.assertIn("decision number 0:", out)

    def test_cut_names_a_section_by_position_not_by_prefix(self):
        text = ("## Next\n- a\n## Key files\n" + "\n".join(f"- f{i}.py " + "q" * 80 for i in range(40))
                + "\n## Next steps\n- late\n## Decisions\n- d\n")
        out = project._handoff_summary(text)
        self.assertIn("not shown: Next steps", out)

    def test_heading_words_are_whole_words(self):
        out = project._handoff_summary(_doc("## Disagreed points"))
        self.assertEqual(out, project._handoff_summary(_doc("## Background")))          # neither is "agreed"
        for heading in ("## 未决定", "## 待决定的事", "## Open decisions", "## Undecided"):
            with self.subTest(heading=heading):       # not decided yet: an open question, in the other sections
                text = _doc(heading)
                self.assertEqual(project._handoff_summary(text), _old_summary(text))
                self.assertIn(heading, project._handoff_summary(text))
        for heading in ("## Agreed", "## Decision log", "## Constraint list", "## 已定的事"):
            with self.subTest(heading=heading):
                self.assertIn("decision number 11:", project._handoff_summary(_doc(heading)))

    def test_without_those_sections_the_output_is_unchanged(self):
        text = _doc(decision_heading="## Background").replace("decision number", "background item")
        got = project._handoff_summary(text)
        self.assertEqual(got, _old_summary(text))
        self.assertTrue(got.endswith("\n…"))
        self.assertNotIn("were cut", got)

    def test_short_handoff_is_shown_whole(self):
        root = Path(tempfile.mkdtemp())
        hdir = root / ".ccx" / "handoffs"
        hdir.mkdir(parents=True)
        body = "## Decisions (and why)\n- use integer cents\n## Next\n- ship it\n"
        (hdir / "2026-12-16T100000-codex-to-claude.md").write_text(HEAD + body, encoding="utf-8")
        out = project.pending_handoff(root, "claude")
        self.assertIn(body.strip(), out)
        self.assertNotIn("summary;", out)

    def test_session_start_shows_decisions_of_a_long_handoff(self):
        root = Path(tempfile.mkdtemp())
        hdir = root / ".ccx" / "handoffs"
        hdir.mkdir(parents=True)
        (hdir / "2026-12-16T100000-codex-to-claude.md").write_text(HEAD + _doc(), encoding="utf-8")
        out = project.pending_handoff(root, "claude")
        self.assertIn("(summary; the full handoff is in", out)
        self.assertIn("decision number 7:", out)


if __name__ == "__main__":
    unittest.main()
