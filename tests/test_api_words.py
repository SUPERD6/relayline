"""What the one interface says to a person (docs/api.md): in the language of the reader, also where the rest of ccx speaks plain
English, and that a job was asked for in the same words before. Fake AIs."""
import ast
import json
import re
from pathlib import Path
from unittest import mock

import ccx
from ccx import apistart, filemoves, landing, mcp_jobs, recover
from ccx.apijobs import told
from ccx.filemoves import Cannot
from ccx.handoff_store import Rejected
from ccx.lang import table
from test_api_starts import ME, Calls
from test_api_writes import HANGS, Writes, writes

CODE = Path(ccx.__file__).resolve().parent
ENGLISH = re.compile(r"[A-Za-z]{2,}(?: [A-Za-z]{2,}){3,}")           # four English words in a row


class TestSameWords(Writes):
    WISH = {"task": "add x to a.py", "mode": "write", "to": {"agent": "codex"}}

    def about(self, **wish):
        plan = self.ask("plan", wish={**self.WISH, **wish})["plan"]
        return plan.get("same_as"), [n for n in plan["notes"] if n.startswith("same_")]

    def test_one_at_work_and_one_that_is_done(self):
        self.assertEqual(self.about(), (None, []))
        with writes(**HANGS):
            jid = self.begin()
        self.assertEqual(self.about(), (jid, ["same_running"]))
        self.assertEqual(self.about(to={"agent": "claude"}, task=" add x to a.py\n"), (jid, ["same_running"]))         # another AI: it would be done twice all the same
        self.ask("stop", job=jid, request_id="x")
        self.assertEqual(self.ended(jid)["state"], "stopped")
        self.assertEqual(self.about(), (None, []))                       # it came to nothing: that is to be done again
        done = self.made()
        self.assertEqual(self.about(), (done["id"], ["same_done"]))
        self.assertEqual(self.about(task="add y to a.py"), (None, []))
        self.assertEqual(self.about(mode="read"), (None, []))
        with mock.patch.object(apistart, "SAME", -5):
            self.assertEqual(self.about(), (None, []))
        again = self.begin()                                             # a note, no lock: started, it is done once more
        self.assertNotEqual(again, done["id"])
        self.ended(again)

    def test_a_question_that_was_stopped_does_not_speak_for_the_work(self):
        done = self.made()
        with writes(**HANGS):
            self.ask("go_on", job=done["id"], seen=done["rev"], say="why so?", mode="read", request_id="q")
            self.ask("stop", job=done["id"], request_id="s")
            self.assertEqual(self.ended(done["id"])["state"], "stopped")
        self.assertEqual(self.about(), (done["id"], ["same_done"]))

    def stopped_after(self, row, **more):
        """A message in its conversation, stopped before it was answered. The page sends no mode: it keeps that of the work."""
        with writes(**HANGS):
            self.ask("go_on", job=row["id"], seen=row["rev"], say="why so?", request_id=f"q{row['id']}", **more)
            self.ask("stop", job=row["id"], request_id=f"s{row['id']}")
            self.assertEqual(self.ended(row["id"])["state"], "stopped")

    def test_nor_for_work_that_was_accepted_before(self):
        for more in ({"mode": "read"}, {}):
            with self.subTest(more):
                wish = {"task": f"add x to a.py {len(more)}"}
                done = self.made(f"a.py=x = {len(more)}", **wish)
                self.ask("accept", job=done["id"], seen=done["rev"], ok=True, say="fine", request_id=f"y{len(more)}")
                self.stopped_after(self.ended(done["id"]), **more)
                self.assertEqual(self.about(**wish), (done["id"], ["same_done"]))
                self.assertEqual(self.about(task="why so?"), (None, []))

    def test_nor_does_any_message_that_was_stopped(self):
        done = self.made()
        self.stopped_after(done)
        self.assertEqual(self.about(), (done["id"], ["same_done"]))

    def test_nor_when_it_only_read(self):
        wish = {"task": "what is in a.py?", "mode": "read"}
        jid = self.begin(**wish)
        self.stopped_after(self.ended(jid))
        self.assertEqual(self.about(**wish), (jid, ["same_done"]))

    def test_undone_and_then_a_stopped_message_is_to_be_done_again(self):
        row = self.made()
        self.ask("confirm", token=self.ask("undo", job=row["id"], seen=row["rev"], request_id="u")["done"]["confirm"]["token"])
        self.stopped_after(self.ended(row["id"]))
        self.assertEqual(self.about(), (None, []))

    def test_what_was_turned_down_after_a_second_round_is_too(self):
        row = self.made()
        with writes("a.py=x = 2"):
            self.ask("go_on", job=row["id"], seen=row["rev"], say="make it 2", request_id="m")
            row = self.ended(row["id"])
        self.ask("accept", job=row["id"], seen=row["rev"], ok=False, say="no", request_id="n")
        self.stopped_after(self.ended(row["id"]))
        self.assertEqual(self.about(), (None, []))

    def test_and_what_was_taken_out_of_the_project_again(self):
        row, wish = self.copied(), {"task": "add y to b.py"}
        self.ask("accept", job=row["id"], seen=row["rev"], ok=True, request_id="a")
        self.assertEqual(self.about(**wish), (row["id"], ["same_done"]))
        row = self.ended(row["id"])
        self.ask("confirm", token=self.ask("undo", job=row["id"], seen=row["rev"], request_id="u")["done"]["confirm"]["token"])
        self.stopped_after(self.ended(row["id"]))
        self.assertEqual(self.about(**wish), (None, []))

    def test_a_damaged_round_stands_in_the_way_of_no_other_job(self):
        row = self.made()
        self.stopped_after(row)
        f = self.p.runs / row["id"] / "run.json"
        rec = json.loads(f.read_text(encoding="utf-8"))
        f.write_text(json.dumps({**{k: v for k, v in rec.items() if k != "tier"}, "result": "x"}), encoding="utf-8")
        for task in ("add x to a.py", "add y to b.py"):
            self.assertEqual(self.about(task=task), (None, []))

    def test_a_plan_says_nothing_of_one_that_was_done_since(self):
        old = self.ask("plan", wish=self.WISH)["plan"]["id"]
        done = self.made()
        self.no("changed", "start", plan=old, request_id="1")
        now = self.ask("plan", wish=self.WISH)["plan"]
        self.assertEqual(now["same_as"], done["id"])
        with writes("a.py=x = 2"):
            third = self.ask("start", plan=now["id"], request_id="2")["done"]["job"]["id"]
            state = self.ended(third)["state"]
        self.assertNotIn(state, apistart.NOTHING)
        self.no("changed", "start", plan=now["id"], request_id="3")      # it was for one, and that is done

    def test_the_newest_is_done_and_an_older_one_at_work(self):
        with writes(**HANGS):
            first = self.begin()
        second = self.made()
        self.assertEqual(self.about(), (second["id"], ["same_done"]))
        third = self.begin()                                             # not turned down for the first
        self.assertEqual(len({first, second["id"], third}), 3)
        self.ended(third)
        self.ask("stop", job=first, request_id="x")
        self.ended(first)

    def test_what_was_turned_down_or_undone_is_to_be_done_again(self):
        row = self.made()
        self.ask("accept", job=row["id"], seen=row["rev"], ok=False, say="no", request_id="n")
        self.assertEqual(self.about(), (None, []))
        row = self.made("b.py=y = 2")
        asked = {"job": row["id"], "seen": row["rev"], "request_id": "u"}
        self.ask("confirm", token=self.ask("undo", **asked)["done"]["confirm"]["token"])
        self.assertEqual(self.about(), (None, []))

    def test_its_plan_first_twice_and_then_the_work(self):
        wish = {**self.WISH, "tell_first": True}
        jid = self.ask("start", plan=self.ask("plan", wish=wish, lang="zh")["plan"]["id"], request_id="t")["done"]["job"]["id"]
        self.ended(jid)
        for lang in ("en", "zh"):                                        # what ccx adds to such a task is in the reader's language
            self.assertEqual(self.ask("plan", wish=wish, lang=lang)["plan"].get("same_as"), jid)
        self.assertEqual(self.about(), (None, []))                       # that one changed nothing: now it is to be done


class TestTheReadersLanguage(Writes):
    def chinese(self, code, name, **args):
        said = self.no(code, name, lang="zh", **args)
        self.assertRegex(said, "[\u4e00-\u9fff]")
        self.assertNotRegex(said, ENGLISH)
        self.assertNotIn("ccx_show", said + self.no(code, name, lang="en", **args))
        return said

    def test_one_whose_task_another_job_has_is_told_whether_that_one_ended(self):
        ask = mcp_jobs.Jobs._ccx
        for n, (state, zh, en) in enumerate((("running", "正在做", "is doing this same task now"), ("finished", "刚刚结束", "ended just now"))):
            plan = self.ask("plan", wish={"task": f"read {n}", "mode": "read", "to": {"agent": "codex"}})["plan"]["id"]
            out = {"run_id": "r1", "same_task": "r1", "state": state, "delegated": False, "why": "x"}
            with self.subTest(state), mock.patch.object(mcp_jobs.Jobs, "_ccx", lambda *a, **k: out if "--bg" in a else ask(*a, **k)):
                self.assertIn(zh, self.chinese("cannot", "start", plan=plan, request_id=f"s{n}"))
                self.assertIn(en, self.no("cannot", "start", lang="en", plan=plan, request_id=f"e{n}"))

    def test_no_second_one_without_a_copy_and_none_of_the_same_task(self):
        same = {"task": "add x to a.py", "mode": "write", "to": {"agent": "codex"}}
        old = self.ask("plan", wish=same)["plan"]["id"]                   # when nothing was at work yet: it says nothing of the other
        with writes(**HANGS):
            first = self.begin()
            self.assertIn("同一句话在这之后又派过一件活", self.chinese("changed", "start", plan=old, request_id="b"))
            # who was told of the other can have it done twice, and is told of that one before there is a third
            told_of = self.ask("plan", wish=same)["plan"]
            second = self.ask("start", plan=told_of["id"], request_id="c1")["done"]["job"]["id"]
            self.assertEqual((told_of["same_as"], second == first), (first, False))
            self.chinese("changed", "start", plan=told_of["id"], request_id="c2")
            self.assertEqual(self.ask("start", plan=told_of["id"], request_id="c1")["done"]["job"]["id"], second)         # the same click
            self.assertEqual(self.ask("plan", wish=same)["plan"]["same_as"], second)
            self.ask("stop", job=second, request_id="y")
            self.ended(second)
            with mock.patch.object(mcp_jobs, "LIVE", 1):
                plan = self.ask("plan", wish={"task": "add y to b.py", "mode": "write", "to": {"agent": "codex"}})["plan"]["id"]
                self.assertIn("已经有 1 件活在做", self.chinese("cannot", "start", plan=plan, request_id="c"))
        self.ask("stop", job=first, request_id="x")
        self.ended(first)

    def test_a_result_that_does_not_fit_any_more(self):
        self.commit(c_py="one")
        with writes(**HANGS):
            first = self.begin()
        with writes("c.py=two"):
            old = self.ended(self.begin("change c.py"))
        self.ask("stop", job=first, request_id="x")
        self.ended(first)
        new = self.copied("b.py=y = 2")
        (self.work / "c.py").write_text("mine", encoding="utf-8", newline="")          # a place that is not as it was
        (self.work / "b.py").write_text("mine", encoding="utf-8", newline="")          # and one that was not there
        for row, name in ((old, "c.py"), (new, "b.py")):
            said = self.chinese("cannot", "accept", job=row["id"], seen=row["rev"], ok=True, request_id="r" + name)
            for words in ("没收成，你的文件夹没有动", "撞在一处", name):
                self.assertIn(words, said)

    def test_every_file_that_does_not_fit_is_named(self):
        names = ["c.py", "d.py", "e.py"]
        self.commit(c_py="one", d_py="one", e_py="one")
        with writes(**HANGS):
            first = self.begin()
        with writes("c.py=two;d.py=two;e.py=two"):
            row = self.ended(self.begin("change them"))
        self.ask("stop", job=first, request_id="x")
        self.ended(first)
        for name in names:
            (self.work / name).write_text("mine", encoding="utf-8", newline="")
        said = self.chinese("cannot", "accept", job=row["id"], seen=row["rev"], ok=True, request_id="r")
        self.assertEqual([n for n in names if n in said], names, said)

    def test_a_stop_names_what_to_look_at(self):
        hold = {"kind": "git", "cwd": str(self.work), "look_at": str(self.work / ".git" / "config"), "names": ["core.hooksPath"], "why": "x", "run_id": None}
        with mock.patch("ccx.holds.held", return_value=hold), self.assertRaises(Cannot) as no, filemoves._alone(self.p, self.work, "a test"):
            pass
        for lang, words in (("en", "config (core.hooksPath) and put right"), ("zh", "config (core.hooksPath)，把不该有的改掉")):
            self.assertIn(words, told(no.exception, self.p, lang))

    def test_the_folder_is_in_use(self):
        row = self.copied()
        asked = dict(job=row["id"], seen=row["rev"], ok=True, request_id="1")
        with landing.landing(self.p, self.work, "a test"), mock.patch("ccx.landing.WAIT_S", 0.1, create=True):
            self.chinese("busy", "accept", **asked)
        with writes(**HANGS):
            other = self.begin("add z to c.py")
        self.chinese("busy", "accept", **asked)
        self.ask("stop", job=other, request_id="x")
        self.ended(other)

    def test_one_that_broke_off(self):
        row = self.made()
        f = self.p.runs / row["id"] / "run.json"
        rec = json.loads(f.read_text(encoding="utf-8"))

        def problem(error, lang="zh"):
            f.write_text(json.dumps(rec | {"kind": "interrupted", "state": "interrupted", "ok": False, "error": error}), encoding="utf-8")
            got = self.ask("job", id=row["id"], lang=lang)
            self.assertEqual(got["job"]["state"], "interrupted")
            return got["problem"]
        plain = table()["zh"]["api_broke_off"]
        self.assertEqual(problem(recover.BROKE_OFF + f"continue with `ccx resume {row['id']}`"), plain)
        for sure in (True, False):                                       # its AI is at work still: that, and how to end it, is not left out
            said = problem(recover.BROKE_OFF + recover.left_note((4711, sure), row["id"]))
            self.assertTrue(said.startswith(plain + "\nccx 的原话（英文）："), said)
            self.assertIn(f"`ccx stop {row['id']}`" if sure else "process 4711", said)
        full = "the disk was full when it ended (no space); continue with `ccx resume 1`"
        self.assertEqual((problem(full), problem(full, "en")), ("ccx 的原话（英文）：" + full, full))         # another reason stays the reason

    def test_what_has_no_words_here_is_called_its_own(self):
        self.assertEqual(told(ValueError("odd thing"), self.p, "zh"), "ccx 的原话（英文）：odd thing")
        self.assertEqual(told("cannot read the file 说明.txt", self.p, "zh"), "ccx 的原话（英文）：cannot read the file 说明.txt")      # only a name
        self.assertEqual((told("odd thing", self.p, "en"), told("odd (怪事)", self.p, "zh"), told(None, self.p, "zh")), ("odd thing", "odd (怪事)", ""))
        self.assertEqual(told(Rejected("no answer", "no_answer"), self.p, "zh"), table()["zh"]["api_no_answer"])


class TestWithoutGit(Calls):
    def test_a_second_one_waits_for_the_first(self):
        folder = self.work.parent / "plain"
        folder.mkdir()
        pid = self.known(folder)

        def plan(task):
            return self.ask("plan", wish={"task": task, "mode": "write", "to": {"agent": "codex"}}, project=pid)["plan"]["id"]
        with writes(**HANGS):
            first = self.ask("start", plan=plan("add x to a.py"), request_id="1")["done"]["job"]["id"]
        for lang, words in (("zh", "没法给新的活单开一个副本"), ("en", "no job can have a copy")):
            said = self.no("cannot", "start", ME, plan=plan("add y to b.py"), request_id="2" + lang, lang=lang)
            self.assertIn(words, said)
            self.assertNotIn("ccx_show", said)
        self.ask("stop", job=first, request_id="x")
        self.ended(first)


def test_every_key_a_refusal_carries_has_its_sentence():
    keys = set()
    for f in CODE.rglob("*.py"):
        for n in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in ("Rejected", "Unsure", "Cannot", "Busy", "Halfway") and len(n.args) > 1:
                keys |= {x.value for x in ast.walk(n.args[1]) if isinstance(x, ast.Constant)}
    assert {"no_answer", "too_many", "busy_no_copy", "clash", "held", "busy_landing", "still_at_work", "not_installed", "request_id"} <= keys
    assert not [k for k in keys for lang in ("en", "zh") if "api_" + k not in table()[lang]]
    assert str(Cannot("plain", "clash", files="a")) == "plain"
