"""Under the person's yes to a list, a piece goes on from the branch of one that was checked and reviewed, before anybody accepted
that (ccx/handon.py): what is handed on and what is not, and that one `ccx q accept` lands them in order (fakes and git only)."""
import json
import shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from ccx import handon, nod, queue as wq
from ccx.commands import workqueue
from ccx.commands.workqueue import left_alone
from ccx.config import load_config, paths
from ccx.workspace import make_worktree
from test_nod import NodEnv
from test_queue_accept import AcceptEnv, git
from test_stop import wait_for

PASS = {"review": {"verdict": "pass", "independent": True, "reviewer": "claude"}}


class HandOn(NodEnv, AcceptEnv):
    def setUp(self):
        super().setUp()
        self.repo()

    def view(self):
        q = wq.load(self.work)
        return handon.mark(paths(), self.work, wq.judged(paths(), q), nod.standing(q, left_alone(self.work)))

    def starts(self):
        return self.view().get("starts") or {}

    def writer(self, word, *args, check=True):
        """A piece that Codex does and Claude reviews: it writes its word in a file of that name, and its check looks for that."""
        return self.q("add", word, "--brief", f"piece <{word}> WRITE[{word}.txt={word}]", "--to", "codex", "--mode", "write",
                      *(("--check", self.has(word)) if check else ()), *args)["id"]

    def has(self, word):
        return f"git grep --untracked -q {word} -- {word}.txt"

    def told(self, word):
        return next(c["prompt"] for c in self.calls() if f"piece <{word}>" in c["prompt"] and "[ccx review" not in c["prompt"])

    def yes(self):
        """The person's yes, given before the pieces that `piece` made were done."""
        done = [i for i, it in wq.load(self.work)["items"].items() if it["status"] != "todo"]
        was = {i: self.item(i)["status"] for i in done}
        for i in done:
            wq.update(self.work, i, status="todo")
        self.q("nod")
        for i in done:
            wq.update(self.work, i, status=was[i])

    def built_on(self, i):
        return [b["id"] for b in self.item(i).get("built_on") or ()]


class TestARealList(HandOn):
    """`ccx q run`, with the fake AI tools."""

    def test_three_in_a_row_are_done_in_one_run_and_land_in_one_go(self):
        one = self.writer("one")
        two = self.writer("two", "--dep", one)
        three = self.writer("three", "--dep", two, "--check", self.has("one"), check=False)
        beside = self.writer("beside")                                    # so that the first of them gets a copy of its own
        self.q("nod")
        got = {r["id"]: r for r in self.run_list()["results"]}
        self.assertEqual(set(got), {one, two, three, beside}, got)
        self.assertEqual({i: self.item(i)["status"] for i in got}, dict.fromkeys(got, "done"))
        self.assertEqual((self.built_on(one), self.built_on(two), self.built_on(three)), ([], [one], [two, one]))
        self.assertIn("nobody has accepted yet", self.told("two"))
        self.assertNotIn("not in this folder", self.told("two"))
        self.assertFalse((self.work / "one.txt").exists())                # nothing lands by itself
        self.assertEqual(git(self.work, "log", "--format=%s"), "base")
        self.assertIn(f"built on {two},{one}, lands after;", next(x for x in self.ccx("q", "ls").stdout.splitlines() if x.startswith(three)))
        out = self.accept("--all-ready")
        landed = [x["id"] for x in out["accepted"]]
        self.assertEqual(set(landed), {one, two, three, beside}, out)
        self.assertLess(landed.index(one), landed.index(two))
        self.assertLess(landed.index(two), landed.index(three))
        for w in ("one", "two", "three", "beside"):
            self.assertEqual((self.work / f"{w}.txt").read_text(encoding="utf-8"), w)
        self.assertNotIn("built on", self.ccx("q", "ls").stdout)

    def test_one_that_needs_two_others_has_the_work_of_both(self):
        a, b = self.writer("a"), self.writer("b")
        both = self.writer("both", "--dep", a, "--dep", b, "--check", self.has("b"), check=False)
        self.q("nod")
        self.run_list()
        self.assertEqual((self.item(both)["status"], set(self.built_on(both))), ("done", {a, b}))
        self.assertEqual({x["id"] for x in self.accept("--all-ready")["accepted"]}, {a, b, both})

    def test_it_does_not_start_when_the_first_was_changed_after_the_round_began(self):
        """`--lanes` settles on the pieces of a round before the first of them starts."""
        a = self.piece("a", {"a.txt": "a"}, record=PASS)
        hold = self.q("add", "hold", "--brief", "WRITE[hold.txt=hold] HANGONCE[k]", "--to", "codex", "--mode", "write", "--check", self.has("hold"))["id"]
        after = self.writer("after", "--dep", a)
        self.yes()
        self.env["FAKE_HANG_ONCE_S"] = "6"
        self.assertIn(after, self.starts())
        with ThreadPoolExecutor(1) as ex:
            ran = ex.submit(self.run_list, 0, "--lanes", "1")
            self.assertTrue(wait_for((self.log.parent / "fake-hang-k").exists))
            (Path(self.item(a)["worktree"]) / "a.txt").write_text("changed by hand", encoding="utf-8")
            out = ran.result()
        self.assertEqual([self.item(i)["status"] for i in (hold, after)], ["done", "todo"], out)
        self.assertIn("was changed or judged meanwhile", json.dumps(out))

    def test_without_a_yes_nothing_changes(self):
        a, b = self.writer("a"), self.writer("b")
        after = self.writer("after", "--dep", a)
        self.run_list()
        self.assertEqual(self.item(a)["status"], "done")
        self.assertTrue(self.item(a).get("worktree"))
        self.assertEqual(self.item(after)["status"], "todo")
        self.assertEqual(self.item(b)["status"], "done")

    def test_what_others_go_on_from_is_always_reviewed(self):
        """Not only when its change looks as if it needed one: they would wait for the person else."""
        a, b = self.writer("a"), self.writer("b")
        self.writer("after", "--dep", a)
        self.q("nod")
        self.run_list()
        self.assertEqual([self.rec(self.item(i)["run"]).get("review_mode") for i in (a, b)], ["on", "auto"])


class TestOnTopOfOneOnTopOfAnother(HandOn):
    """b was built on a; c waits for b."""

    def setUp(self):
        super().setUp()
        self.a, _ = self.writer("a"), self.writer("beside")
        self.b = self.writer("b", "--dep", self.a)
        self.c = self.writer("c", "--dep", self.b)
        self.q("nod")
        self.run_list()
        wq.update(self.work, self.c, status="todo", run=None, worktree=None, branch=None, built_on=None)

    def test_c_has_both_and_nothing_once_a_is_turned_down_or_done_anew(self):
        self.assertEqual(set(self.starts()[self.c]["on"]), {self.a, self.b})
        self.assertEqual(self.starts()[self.c]["parts"], [git(self.work, "rev-parse", self.item(self.b)["branch"])])
        wq.update(self.work, self.a, rejected=True)
        self.assertNotIn(self.c, self.starts())
        wq.update(self.work, self.a, rejected=None)
        self.assertIn(self.c, self.starts())
        anew = self.piece("a again", {"a.txt": "other"}, record=PASS)
        wq.update(self.work, self.a, **{k: self.item(anew)[k] for k in ("run", "worktree", "branch")})
        self.assertNotIn(self.c, self.starts())

    def test_once_a_is_accepted_c_still_goes_on_from_b(self):
        self.accept(self.a)
        self.assertEqual(self.starts()[self.c]["on"], [self.b])


    def test_one_that_was_cut_off_goes_on_in_its_own_copy_unless_what_it_was_built_on_is_another_now(self):
        b, rid = self.starts()[self.c]["built_on"], "20261029-130000-cut"
        copy = make_worktree(self.work, rid)
        git(copy, "reset", "-q", "--hard", b[0]["sha"])
        wq.update(self.work, self.c, resume="cut", run=rid, worktree=str(copy), built_on=b)
        self.assertEqual({k: set(v) for k, v in self.starts()[self.c].items()}, {"on": {self.a, self.b}})
        wq.update(self.work, self.c, built_on=b[:1])
        self.assertNotIn(self.c, self.starts())
        git(copy, "reset", "-q", "--hard", "HEAD~1")
        wq.update(self.work, self.c, built_on=b)
        self.assertNotIn(self.c, self.starts())


class TestWhatIsHandedOn(HandOn):
    """Finished pieces made by hand; asked of ccx/handon.py."""

    def two(self, record=PASS, **kw):
        """A finished piece and one that waits for it; the person's yes covers both."""
        first = self.piece("a", {"a.txt": "a"}, record=record, **kw)
        after = self.add("after", "--dep", first, mode="write")
        self.yes()
        return first, after

    def test_a_piece_that_was_checked_and_reviewed(self):
        first, after = self.two()
        got = self.starts()[after]
        tip = git(self.work, "rev-parse", self.item(first)["branch"])
        self.assertEqual((got["on"], got["parts"], got["sha"]), ([first], [tip], tip))
        self.assertEqual(got["built_on"], [{"id": first, "run": self.item(first)["run"], "sha": tip}])
        self.assertEqual(self.q("ls", "--long")["ready"], [after])
        self.assertNotIn("starts", wq.load(self.work))                    # in memory only

    def test_not_what_is_unproven(self):
        for name, record, kw in (
                ("no check", PASS, {"check": None}), ("no review", {}, {}),
                ("reviewed by its own vendor", {"review": {**PASS["review"], "independent": False}}, {}),
                ("the review found something", {"review": {**PASS["review"], "verdict": "issues", "issues": ["[must] a.txt:1"]}}, {}),
                ("a pass with findings", {"review": {**PASS["review"], "issues": ["[must] a.txt:1"]}}, {}),
                ("the check failed", {**PASS, "check": {"cmd": "x", "passed": False}}, {}),
                ("it stopped at a cap", {**PASS, "max_usd": 1.0}, {}),
                ("not verified", {**PASS, "ok": False, "kind": "unverified"}, {"status": "unverified"})):
            with self.subTest(name):
                self.setUp()
                _, after = self.two(record, **kw)
                self.assertNotIn(after, self.starts())
                self.assertNotIn(after, self.q("ls", "--long")["ready"])

    def test_not_what_was_judged_or_changed_since(self):
        first, after = self.two()
        self.assertIn(after, self.starts())
        for change in ({"verdict": False}, {"rejected": True}, {"latest_run": "20261029-130000-later"}, {"newer_run": "20261029-130000-later"},
                       {"status": "unverified"}):
            with self.subTest(change):
                before = {k: self.item(first).get(k) for k in change}
                wq.update(self.work, first, **change)
                self.assertNotIn(after, self.starts())
                wq.update(self.work, first, **before)
        self.assertIn(after, self.starts())
        copy = Path(self.item(first)["worktree"])
        (copy / "a.txt").write_text("changed by hand", encoding="utf-8")
        self.assertNotIn(after, self.starts())
        git(copy, "commit", "-qam", "by hand")
        self.assertNotIn(after, self.starts())

    def test_not_when_its_copy_is_gone(self):
        first, after = self.two()
        shutil.rmtree(self.item(first)["worktree"])
        self.assertNotIn(after, self.starts())

    def test_not_without_a_yes_that_covers_both_nor_with_gate(self):
        first = self.piece("a", {"a.txt": "a"}, record=PASS)
        after = self.add("after", "--dep", first, mode="write")
        self.assertEqual(self.starts(), {})
        self.yes()
        self.assertIn(after, self.starts())
        late = self.add("late", "--dep", first, mode="write")
        self.assertNotIn(late, self.starts())
        self.assertNotIn(late, self.q("ls", "--long")["ready"])

    def test_not_to_one_that_only_reads(self):
        first = self.piece("a", {"a.txt": "a"}, record=PASS)
        look = self.add("look", "--dep", first)
        self.yes()
        self.assertNotIn(look, self.starts())

    def test_two_that_change_the_same_place_are_waited_for(self):
        a = self.piece("a", {"shared.txt": "a\n"}, record=PASS)
        b = self.piece("b", {"shared.txt": "b\n"}, record=PASS)
        both, one = self.add("both", "--dep", a, "--dep", b, mode="write"), self.add("one", "--dep", a, mode="write")
        self.yes()
        self.assertEqual(list(self.starts()), [one])
        self.assertEqual(self.item(both)["status"], "todo")

    def test_nor_while_work_it_needs_is_only_in_the_project_folder(self):
        a = self.piece("a", {"a.txt": "a"}, record=PASS)
        here = self.add("here", mode="write")
        wq.update(self.work, here, status="done", run="20261029-120099-here")
        after = self.add("after", "--dep", a, "--dep", here, mode="write")
        self.yes()
        (self.work / "shared.txt").write_text("from here\n", encoding="utf-8")
        self.assertNotIn(after, self.starts())


class TestAccepting(HandOn):
    def setUp(self):
        super().setUp()
        self.a, beside = self.writer("a"), self.writer("beside")
        self.b = self.writer("b", "--dep", self.a)
        self.q("nod")
        self.run_list()
        self.assertEqual(self.built_on(self.b), [self.a])
        wq.update(self.work, beside, status="failed")

    def test_the_second_does_not_land_without_the_first(self):
        out = self.accept(self.b, code=2)
        self.assertIn(self.a, json.dumps(out["refused"]))
        self.assertEqual(git(self.work, "log", "--format=%s"), "base")
        self.assertEqual([x["id"] for x in self.accept(self.b, self.a)["accepted"]], [self.a, self.b])

    def test_when_the_first_is_turned_down_neither_lands(self):
        self.q("done", self.a, "--ok", "0", "--note", "wrong")
        out = self.accept("--all-ready", code=2)
        self.assertFalse(out.get("accepted"), out)
        self.assertEqual(git(self.work, "log", "--format=%s"), "base")

    def test_when_the_check_after_the_first_fails_the_second_stays_out_too(self):
        cmd, log = self.joint(fail_if="a.txt")
        out = self.accept("--all-ready", "--check", cmd, code=2)
        self.assertEqual([x["id"] for x in out["rolled_back"]], [self.a])
        self.assertFalse(out.get("accepted"), out)
        self.assertFalse((self.work / "b.txt").exists())

    def test_one_at_a_time(self):
        self.assertEqual([x["id"] for x in self.accept(self.a)["accepted"]], [self.a])
        self.assertEqual([x["id"] for x in self.accept(self.b)["accepted"]], [self.b])


class TestWhoIsReviewed(HandOn):
    def takers(self, i):
        q = wq.load(self.work)
        return workqueue._takers(paths(), load_config(paths()), wq.judged(paths(), q), q["items"][i], nod.standing(q, left_alone(self.work)))

    def test_only_a_piece_with_a_check_that_somebody_waits_for(self):
        a, plain, alone = self.writer("a"), self.writer("plain", check=False), self.writer("alone")
        after = self.writer("after", "--dep", a, "--dep", plain)
        self.assertEqual(self.takers(a), [])                              # no yes
        self.q("nod")
        self.assertEqual([self.takers(i) for i in (a, plain, alone, after)], [[after], [], [], []])
