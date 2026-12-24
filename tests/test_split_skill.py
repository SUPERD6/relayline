"""#1200: the skills teach "分工做" (split it up and get it done) as a go-ahead to dispatch, and the split table.

What a test can check without a model: the descriptions carry the trigger words and no longer say a split never
dispatches; the worked yes/no cases sit on the right side in project-manager section 7; the five descriptions stay
within a token budget; the flow names only commands that exist (test_skills_core checks every `ccx ...` mention);
split_plan's `--table`. Whether a real model picks the skill from a sentence is on the checklist in the PR (#1200)."""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_ccx import ROOT  # noqa: E402

from ccx import skillstats  # noqa: E402

SKILLS = ROOT / "skills"
NAMES = ("agent-delegate", "task-routing", "task-split", "task-checkpoint", "project-manager")
SPLIT = SKILLS / "task-split" / "scripts" / "split_plan.py"

# sentence -> True when it asks for the work to be split up and done (project-manager section 7)
CASES = {
    "这个项目分工去做": True,
    "几个一起做": True,
    "把这个文件拆成几个模块，分给几个人做": True,
    "拆成 4 个子会话，Codex 写后端，Claude 写界面，最后互相审": True,
    "全部给 Codex 写，Gemini 来审": True,
    "split this up and get it done": True,
    "run it with a few agents in parallel": True,
    "怎么拆比较好？": False,
    "先给我个分工表看看，别动手": False,
    "这个函数拆成两个": False,
    "how should I split this?": False,
    "split this file into modules": False,
}
TOKEN_BUDGET = 380      # the five descriptions, estimated as `ccx skills stats` does; 347 before #1200, 374 after


def text(name: str, file: str = "SKILL.md") -> str:
    return (SKILLS / name / file).read_text(encoding="utf-8")


def desc(name: str) -> str:
    return re.search(r"^description: (.*)$", text(name), re.M).group(1).strip()


def section7(file: str) -> str:
    return re.split(r"\r?\n## 7\.", text("project-manager", file), maxsplit=1)[1]


class TestScriptPath(unittest.TestCase):
    def test_the_split_script_is_where_the_skill_says(self):
        """A real lead ran `find /` and used a stale copy (#1302)."""
        for file, word in (("SKILL.md", "don't search the disk"), ("README.zh.md", "不要在硬盘上搜")):
            body = text("project-manager", file)
            self.assertIn("../task-split", body, file)
            self.assertIn(word, body, file)
        self.assertTrue((SKILLS / "project-manager" / ".." / "task-split" / "scripts" / "split_plan.py").is_file())


class TestDescriptions(unittest.TestCase):
    def test_project_manager_is_the_entry_for_split_and_do(self):
        d = desc("project-manager")
        for w in ("分工做", "几个一起做", "拆成N个子会话", "split it up and get it done", "go-ahead", "ccx q run",
                  "split table",
                  "以后审查都用 X", "ccx roles set review"):        # stored, not only promised (#1303)
            self.assertIn(w, d)
        for w in ("how-to-split questions", "splitting a function", "small edits"):    # the negatives, named
            self.assertIn(w, d)

    def test_the_old_blockers_are_gone_and_the_gates_kept(self):
        self.assertNotIn("splitting alone does not authorize delegation", desc("task-split"))
        self.assertNotIn("task splitting or token saving alone", desc("agent-delegate"))
        self.assertIn("token saving alone does not start a delegation", desc("agent-delegate"))
        self.assertIn("no cost estimates needed", desc("task-split"))
        self.assertIn("怎么拆分", desc("task-split"))
        for n in ("task-split", "agent-delegate"):
            self.assertIn("project-manager", desc(n))

    def test_split_and_do_has_a_way_without_project_manager(self):
        """project-manager may not be installed: a bare "分工做 is project-manager" left the model nowhere to go."""
        for n in ("task-split", "agent-delegate"):
            d = desc(n)
            self.assertIn("分工做", d, n)
            self.assertIn("project-manager if installed, else your own way of dispatching work", d, n)
            self.assertNotIn('"分工做" is project-manager', d, n)

    def test_without_project_manager_the_split_is_done_here(self):
        """#1627: without project-manager, "分工做" splits here and picks how each piece runs by the three-way guide."""
        three_way = "../agent-delegate/references/three-way.md"
        self.assertTrue((SKILLS / "task-split" / three_way).resolve().is_file())
        en = " ".join(text("task-split").split())
        self.assertIn("Without project-manager, split it here, then for each piece choose how it runs", en)
        self.assertIn(three_way, en)
        zh = text("task-split", "README.zh.md")
        self.assertIn("没装就在这里拆", zh)
        self.assertIn(three_way, zh)

    def test_the_four_short_descriptions_stay_short(self):
        """Clients cap the total length of skill descriptions: these four were 902 characters before, 806 after."""
        four = {
            "agent-delegate": ("派给 Codex/Claude", "ccx", "verify", "offer that in one line", "the person decides",
                               "分工做", "token saving alone does not start a delegation"),
            "task-routing": ("model/effort", "self vs. delegation", "approved delegation", "token saving alone",
                             "no cost estimate"),
            "task-split": ("multi-hour", "any the person asks to split", "checkable pieces", "dependencies",
                           "怎么拆分/拆成几块", "no cost estimates needed", "分工做"),
            "task-checkpoint": ("20+ min", "resumable before a quota cut or crash", "unfinished task", "从断点继续",
                                '"继续" in another tool', "我不在时怎么样了", "ccx ui --changes"),
        }
        self.assertLessEqual(sum(len(desc(n)) for n in four), 820)
        for n, words in four.items():
            for w in words:                                    # each skill keeps its own trigger words
                self.assertIn(w, desc(n), f"{n}: {w}")

    def test_descriptions_stay_within_the_budget(self):
        total = sum(skillstats.est_tokens(desc(n)) for n in NAMES)
        self.assertLessEqual(total, TOKEN_BUDGET, total)
        for n in NAMES:
            self.assertLessEqual(len(desc(n)), 1024, n)            # skill loaders cap a description


class TestSection7(unittest.TestCase):
    def test_each_case_is_taught_on_its_side(self):
        s = section7("SKILL.md")
        yes, no = s.split("- no:", 1)[0], s.split("- no:", 1)[1].split("Such a sentence", 1)[0]
        for sentence, wanted in CASES.items():
            self.assertIn(sentence, yes if wanted else no, sentence)
            self.assertNotIn(sentence, no if wanted else yes, sentence)

    def test_the_chinese_notes_teach_the_same_cases(self):
        s = section7("README.zh.md")
        yes, no = s.split("- 不算", 1)
        no = no.split("说了这样的话", 1)[0]
        for sentence, wanted in CASES.items():
            self.assertIn(sentence, yes if wanted else no, sentence)
            self.assertNotIn(sentence, no if wanted else yes, sentence)

    def test_the_flow_names_each_step(self):
        for file in ("SKILL.md", "README.zh.md"):
            s = section7(file)
            for w in ("ccx config get routing.mode", "ccx route", "split_plan.py check .ccx/split-plan.json",
                      "--table", "ccx q add --plan .ccx/split-plan.json", "ccx verify <run_id> --ok 1",
                      "git switch -c split/", "ccx show <run>", "ccx q run --bg --max", "ccx show <live ids> --any --wait",
                      "ccx q accept", "ccx q done", "ccx q budget 0", "ccx stop <run_id>", "dep_blocked",
                      "stopped: backpressure", "#941", "#917", "ccx autonomy --project", "--into-protected"):
                self.assertIn(w, s, f"{file}: {w}")

    def test_no_task_named_means_look_before_asking(self):
        """#1298, a real run: "这个项目分工去做" in a fresh conversation stopped to ask what to do, beside a written plan."""
        en = " ".join(text("project-manager").split())
        self.assertIn("The one exception: a request to split and do the work that does not say which work", en)
        step = " ".join(section7("SKILL.md").split())
        self.assertLess(step.index("don't ask yet"), step.index("ask that one question"))
        self.assertIn("Look where the project says what is left", step)
        zh = section7("README.zh.md")
        self.assertLess(zh.index("先别问，去看项目自己写的"), zh.index("才问这一个问题"))
        # section 1 says to ask before anything else: it and the opening line must both point here
        self.assertIn("look first, section 7, step 2", en)
        whole = "".join((SKILLS / "project-manager" / "README.zh.md").read_text(encoding="utf-8").split())
        self.assertIn("只有一个例外：用户让分工去做、却没说做什么（第7节第2步）", whole)
        self.assertIn("却没说做什么时先去看，见第7节第2步", whole)
        self.assertIn("shows is done already", step)

    def test_who_does_what_is_never_fixed(self):
        """Maintainer, 2026-12-16: the order is this sentence, saved preferences (ccx roles), routing, what is
        installed (by the adapters' capability fields); preferences are recorded only when said, shown, removable."""
        for file in ("SKILL.md", "README.zh.md"):
            s = section7(file)
            order = [s.index(w) for w in ('"by": "person"', "ccx roles", "ccx route --minutes", "ccx agents")]
            self.assertEqual(order, sorted(order), file)
            for w in ("can_work", "can_resume", "pay_per_token", "ccx roles set review X:auto", "--project",
                      "ccx roles unset review", "Gemini CLI", "DeepSeek"):
                self.assertIn(w, s, f"{file}: {w}")
        en = " ".join(section7("SKILL.md").split())
        for w in ("No vendor is set for a kind of work", "never by a vendor's name", "never set it yourself",
                  "it is not a cross-vendor review", "nothing stops"):
            self.assertIn(w, en)

    def test_no_fixed_vendor_for_a_kind_of_work(self):
        fixed = re.compile(r"(review|审查|审|code|写代码|build|写)\S{0,6}\s?(with|by|go(?:es)? to|用|给|交给)\s?"
                           r"(Claude|Codex|Gemini|DeepSeek)\b(?!\s*(来审|写))", re.I)
        vendor_first = re.compile(r"(?<![A-Za-z])(Claude(?: Code)?|Codex|Gemini(?: CLI)?|DeepSeek)\s?(负责)?"
                                  r"(审查|来审|审|reviews?|writes?|builds?|写)",
                                  re.I)
        self.assertTrue(vendor_first.search("Codex writes, Claude reviews"))     # the patterns catch what they should
        self.assertTrue(vendor_first.search("界面交给 Claude 审查"))
        for s in ("交给Claude审查", "后端Codex写", "Claude Code writes the UI", "Codex 负责审"):
            self.assertTrue(vendor_first.search(s), s)
        self.assertTrue(fixed.search("Reviews go to Codex"))
        for n in NAMES:
            for file in ("SKILL.md", "README.zh.md"):
                path = SKILLS / n / file
                if not path.exists():
                    continue
                body = re.sub(r"[「\"“][^」\"”]*[」\"”]", "", path.read_text(encoding="utf-8"))   # the person's quoted words
                self.assertIsNone(fixed.search(body), f"{n}/{file}: {fixed.search(body)}")
                # vendor first ("Codex writes, Claude reviews", "Claude 审查"): only inside the one sentence that
                # lists sample mixes on purpose
                mixes = re.sub(r"The split can be any mix.*?works the same way\.|组合随意.*?都一样走。", "", body,
                               flags=re.S)
                self.assertIsNone(vendor_first.search(mixes), f"{n}/{file}: {vendor_first.search(mixes)}")

    def test_l1_yes_is_written_where_the_level_is(self):
        self.assertIn("a sentence asking for the work to be split up and done (section 7) is that yes",
                      " ".join(text("project-manager").split()))


class TestSplitTable(unittest.TestCase):
    def run_split(self, plan: dict, *args) -> subprocess.CompletedProcess:
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "plan.json"
            f.write_text(json.dumps(plan), encoding="utf-8")
            return subprocess.run([sys.executable, str(SPLIT), "check", str(f), *args], capture_output=True,
                                  text=True, encoding="utf-8", env={**os.environ, "TASK_SPLIT_HOME": d})

    PLAN = {"pieces": [
        {"id": "a", "title": "A", "minutes": 20, "files": ["x.py"], "to": "codex", "model": "brand-new-model",
         "effort": "high", "by": "person", "usd": 0.1, "check": "pytest -q tests/test_a.py"},
        {"id": "b", "title": "B | pipe", "minutes": 20, "files": ["x.py", "y.py"], "rung": "claude:sonnet:high",
         "by": "route"},
        {"id": "c", "title": "C", "minutes": 20, "depends_on": ["a", "b"], "files": ["z.py"]}]}

    def test_table_columns_unknowns_and_notes(self):
        r = self.run_split(self.PLAN, "--lanes", "3", "--table")
        self.assertEqual(r.returncode, 0, r.stderr)
        t = r.stdout
        self.assertIn("| 1 | a | A | codex:brand-new-model:high (you) | — | x.py | `pytest -q tests/test_a.py` | $0.10 |",
                      t)                                            # a rung with no prior does not stop the table
        self.assertIn("| 1 | b | B \\| pipe | claude:sonnet:high (route) |", t)   # GFM shows \\| as |
        self.assertIn("| 2 | c | C | routed when it starts | a, b | z.py | no check | unknown |", t)
        self.assertIn("At most 1 at once", t)                      # a and b share x.py
        self.assertIn("a and b both edit x.py", t)
        self.assertIn("at least $0.10, the rest unknown", t)
        self.assertIn("No check (done is judged by reading): b, c.", t)

    def test_chinese_headings(self):
        t = self.run_split(self.PLAN, "--table", "zh").stdout
        self.assertIn("| 批 | 块 | 做什么 | 谁做（谁定的） | 等谁 | 改哪些文件 | 怎么算做完 | 预计费用 |", t)
        self.assertIn("a 和 b 都改 x.py", t)

    def test_cells_keep_commands_and_skip_odd_costs(self):
        plan = {"pieces": [
            {"id": "a", "minutes": 20, "check": "pytest -q | tee log", "usd": True},
            {"id": "b", "minutes": 20, "check": "run `x`\r\nthen y", "usd": float("nan")}]}
        t = self.run_split(plan, "--table").stdout
        self.assertIn("`pytest -q \\| tee log` | unknown |", t)    # a pipe in a check stays a pipe; True is no price
        self.assertIn("`` run `x` then y `` | unknown |", t)
        self.assertNotIn("$nan", t)

    def test_json_mode_is_unchanged(self):
        """Without --table the output is byte for byte what main's split_plan.py prints (#1200 review N3). A check
        for before the merge: a shallow CI checkout has no main and skips it, and after the merge main is this file."""
        for ref in ("main", "origin/main"):                         # a shallow CI checkout may have neither
            old = subprocess.run(["git", "show", f"{ref}:skills/task-split/scripts/split_plan.py"],
                                 capture_output=True, text=True, encoding="utf-8", cwd=SPLIT.parents[3])
            if old.returncode == 0:
                break
        if old.returncode != 0:
            self.skipTest("main is not reachable from this checkout")
        plans = [self.PLAN, {"pieces": [{"id": "a", "minutes": 5, "rung": ""}, {"id": "b", "minutes": 5,
                                                                                  "rung": None}]}]
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "scripts").mkdir()
            (Path(d) / "data").mkdir()                              # it reads ../data/horizons.toml
            (Path(d) / "data" / "horizons.toml").write_bytes((SPLIT.parents[1] / "data" / "horizons.toml").read_bytes())
            main_copy = Path(d) / "scripts" / "split_plan_main.py"
            main_copy.write_text(old.stdout, encoding="utf-8")
            for plan in plans:
                f = Path(d) / "plan.json"
                f.write_text(json.dumps(plan), encoding="utf-8")
                runs = [subprocess.run([sys.executable, str(x), "check", str(f)], capture_output=True, text=True,
                                       encoding="utf-8", env={**os.environ, "TASK_SPLIT_HOME": d})
                        for x in (main_copy, SPLIT)]
                self.assertEqual((runs[1].returncode, runs[1].stdout), (runs[0].returncode, runs[0].stdout), plan)
        out = json.loads(self.run_split(self.PLAN).stdout)
        self.assertEqual(out["waves"], [["a", "b"], ["c"]])
        bad = {"pieces": [{"id": "a", "minutes": 5, "rung": "nobody:knows:this"}]}
        self.assertIn("unknown rung", self.run_split(bad).stderr)  # without --table an unknown rung still stops


if __name__ == "__main__":
    unittest.main()
