"""#2335: a piece of a list (`ccx q`) stopped because files have to change, and the person let another run do that. The piece is
done once somebody said that this run is right; until then every place says that this is what is left."""
import json

from ccx import ledger, ui
from ccx import queue as wq
from test_api_writes import Writes, writes
from test_ui import pieces


class TestWentOn(Writes):
    def setUp(self):
        super().setUp()
        self.ccx("q", "add", "look at b", "--brief", "what about b.py", "--mode", "read")
        self.ccx("q", "add", "then c", "--brief", "what about c.py", "--mode", "read", "--dep", "q1")
        self.ccx("q", "run", "--max", "1", env={"FAKE_STATUS": "blocked", "FAKE_SUMMARY": "NEEDS_WRITE: edit b.py"})
        self.first = self.item()["run"]
        self.assertEqual((self.item()["status"], self.item("q2")["status"]), ("needs_write", "dep_blocked"))

    def item(self, i="q1"):
        return wq.load(self.work)["items"][i]

    def goes_on(self, *more, after=None):
        r = self.ccx("run", "--after", after or self.first, "--mode", "write", "--review", "off", *more, "edit b.py", env={"FAKE_WRITE": "b.py=y = 2"})
        return json.loads(r.stdout)["run_id"]

    def verify(self, rid, ok="1"):
        return json.loads(self.ccx("verify", rid, "--ok", ok, "--note", "looked").stdout)

    def still_waits(self):
        self.assertEqual((self.item()["status"], self.item()["run"], self.item("q2")["status"]), ("needs_write", self.first, "dep_blocked"))

    def follows(self, rid):
        it = self.item()
        self.assertEqual((it["status"], it["verdict"], it["verdict_run"], self.item("q2")["status"]), ("done", True, rid, "todo"))
        q = wq.judged(self.p, wq.load(self.work))
        self.assertEqual((q["items"]["q1"].get("newer_run"), [x["id"] for x in wq.ready(q)], [x["id"] for x in wq.ready(q, gate=True)]),
                         (None, ["q2"], ["q2"]))

    def test_a_yes_to_the_run_that_went_on_finishes_the_piece(self):
        for text in (self.ccx("q", "ls").stdout.splitlines()[0], self.ask("look", lang="en")["needs"][0]["yourself"],
                     self.ask("look", lang="zh")["needs"][0]["yourself"], self.ccx("show", self.first).stdout):
            self.assertIn(f"ccx run --after {self.first} --mode write --brief-file FILE", text)
            self.assertIn("ccx verify", text)
            self.assertIn("q1", text)
        rid = self.goes_on()
        self.still_waits()                                 # nobody looked at it yet
        self.verify(rid)
        self.follows(rid)

    def test_a_run_that_failed_or_was_judged_wrong_does_not(self):
        failed = self.goes_on("--check", "exit 1")
        self.assertEqual(ledger.load_run(self.p, failed)["kind"], "check_failed")
        self.still_waits()
        rid = self.goes_on()
        self.verify(rid, "0")
        self.still_waits()

    def test_a_run_that_never_began_or_only_answered_a_message_does_not(self):
        for more in ({"kind": "refused", "ok": False}, {"resume_chain": 0}):
            with self.subTest(more):
                rid = self.goes_on()
                f = self.p.runs / rid / "run.json"
                f.write_text(json.dumps({**json.loads(f.read_text(encoding="utf-8")), **more}), encoding="utf-8")
                self.assertNotIn(rid, self.ccx("q", "ls").stdout.splitlines()[0])
                self.verify(rid)
                self.still_waits()

    def test_a_run_that_only_read_does_not(self):
        r = self.ccx("run", "--after", self.first, "--mode", "read", "say more")
        self.verify(json.loads(r.stdout)["run_id"])
        self.still_waits()

    def test_a_yes_to_an_older_one_says_which_is_newer(self):
        old = self.goes_on()
        new = self.goes_on(after=old)
        said = self.verify(old)["not_updated"]
        self.assertIn(new, said["why"])
        self.assertIn("q1 stays needs_write", said["next"])
        self.still_waits()
        self.verify(new)
        self.follows(new)

    def test_when_a_run_between_cannot_be_read_it_says_so(self):
        old = self.goes_on()
        new = self.goes_on(after=old)
        (self.p.runs / old / "run.json").unlink()
        said = self.verify(new)["not_updated"]
        self.assertIn(old, said["why"])
        self.assertIn("ccx q done q1 --ok 1", said["next"])
        self.still_waits()

    def test_every_place_names_the_run_that_went_on(self):
        """Also when a question was asked of the first run after that, and when the list never heard of the yes."""
        act = lambda: next(p for p in pieces(ui.collect(self.p)) if p["id"] == "q1")["act"]
        rid = self.goes_on()
        self.ccx("run", "--after", self.first, "--mode", "read", "and why?")
        f = self.p.runs / rid / "run.json"
        for verdict in (None, {"ok": True}):
            with self.subTest(verdict=verdict):
                f.write_text(json.dumps({**json.loads(f.read_text(encoding="utf-8")), "verdict": verdict}), encoding="utf-8")
                row = self.ccx("q", "ls").stdout.splitlines()[0]
                self.assertIn(f"ccx verify {rid} --ok 1 finishes q1", row)
                self.assertNotIn("--after", row)
                self.assertIn(f"ccx verify {rid} --ok 1", [b["cmd"] for b in act()["buttons"]])
        self.verify(rid)
        self.follows(rid)

    def waits_for(self, new):
        """#2322: the yes was not to what the piece is now, so with the gate nothing that builds on it starts."""
        q = wq.judged(self.p, wq.load(self.work))
        self.assertEqual((q["items"]["q1"]["verdict"], q["items"]["q1"]["newer_run"], wq.ready(q, gate=True)), (True, new, []))
        self.assertIn(f"ccx verify {new} --ok 1", self.ccx("q", "ls").stdout.splitlines()[0])

    def test_a_yes_to_the_piece_is_not_one_to_a_run_nobody_looked_at(self):
        rid = self.goes_on()
        said = json.loads(self.ccx("q", "done", "q1", "--ok", "1", "--note", "looked").stdout)
        self.assertIn(rid, said["not_looked_at"]["why"])
        self.waits_for(rid)
        self.verify(rid)
        self.follows(rid)

    def test_what_went_on_after_the_yes_is_looked_at_too(self):
        seen = self.goes_on()
        self.verify(seen)
        new = self.goes_on(after=seen)
        self.waits_for(new)
        self.assertIn(new, self.verify(seen)["not_looked_at"]["why"])          # the same yes again changes nothing
        self.waits_for(new)
        self.verify(new)
        self.follows(new)

    def asks(self, after):
        return json.loads(self.ccx("run", "--after", after, "--mode", "read", "and why?").stdout)["run_id"]

    def test_a_question_does_not_stand_in_for_the_run_that_changed_files(self):
        """Its answer is no version of the work: a yes to it is none to the change, and it takes no yes away."""
        for after in (0, 1):                                # asked of the run that only read, and of the one that wrote
            with self.subTest(after=after):
                rid = self.goes_on()
                asked = self.asks((self.first, rid)[after])
                self.verify(asked)
                self.still_waits()
                said = json.loads(self.ccx("q", "done", "q1", "--ok", "1", "--note", "looked").stdout)["not_looked_at"]
                self.assertIn(rid, said["next"])
                self.assertNotIn(asked, json.dumps(said))
                self.waits_for(rid)
                self.verify(asked)
                self.waits_for(rid)
                self.verify(rid)
                self.follows(rid)
                self.asks(rid)
                self.follows(rid)
                self.tearDown()
                self.setUp()

    def test_a_question_does_not_put_right_what_was_judged_wrong(self):
        rid = self.goes_on()
        for ok in "10":
            self.verify(rid, ok)
        asked = self.asks(self.first)
        for look in (lambda: None, lambda: self.verify(asked)):
            look()
            q = wq.judged(self.p, wq.load(self.work))
            self.assertEqual((wq.ready(q), wq.ready(q, gate=True)), ([], []))
        said = self.verify(asked)["not_updated"]
        self.assertIn(rid, said["why"])
        self.assertIn(f"ccx resume {rid} ", said["next"])        # going on from the question would only read again

    def test_a_question_before_it_was_let_change_files(self):
        self.asks(self.first)
        rid = self.goes_on()
        self.assertIn(rid, json.loads(self.ccx("q", "done", "q1", "--ok", "1", "--note", "looked").stdout)["not_looked_at"]["next"])
        self.waits_for(rid)
        self.verify(rid)
        self.follows(rid)

    def test_a_question_while_the_change_is_being_made(self):
        rid = self.goes_on()
        asked = self.asks(self.first)
        f = self.p.runs / rid / "run.json"
        f.write_text(json.dumps({**json.loads(f.read_text(encoding="utf-8")), "state": "running", "attempts": []}), encoding="utf-8")
        self.ccx("q", "done", "q1", "--ok", "1", "--note", "looked")
        self.verify(asked)
        self.waits_for(rid)

    def test_a_change_that_was_taken_back_makes_no_answer_of_what_is_read_after_it(self):
        self.ccx("q", "done", "q1", "--ok", "1", "--note", "looked")
        rid = self.goes_on()
        self.ccx("undo", rid, "--apply")
        self.ccx("verify", rid, "--dismiss")
        self.assertIsNone(wq.judged(self.p, wq.load(self.work))["items"]["q1"].get("newer_run"))
        again = self.asks(self.first)
        self.waits_for(again)
        self.verify(again)
        self.follows(again)

    def test_a_yes_reaches_it_from_a_run_under_another_label(self):
        rid = self.goes_on("--label", "by-hand")
        self.still_waits()
        self.verify(rid)
        self.follows(rid)

    def test_a_used_up_cap_is_raised_in_every_line(self):
        f = self.p.runs / self.first / "run.json"
        f.write_text(json.dumps({**json.loads(f.read_text(encoding="utf-8")), "max_usd_cap": 1.0, "cap_chain": {"usd": 1.0}}), encoding="utf-8")
        self.assertRegex(self.ccx("q", "ls").stdout.splitlines()[0], r"--brief-file FILE --max-usd \d")
        self.assertIn("with --max-usd N when that is used up", self.ccx("show", self.first).stdout)

    def test_the_answer_on_the_page_and_then_accept(self):
        need, = self.ask("look")["needs"]
        with writes("b.py=y = 2"):
            job = self.ask("answer", need=need["id"], option="write", request_id="1")["done"]["job"]["id"]
            row = self.ended(job)
        self.still_waits()
        self.ask("accept", job=job, seen=row["rev"], ok=True, request_id="2")
        self.follows(self.rounds()[-1])

    def test_not_needed_on_the_page_says_what_the_list_waits_for(self):
        need, = self.ask("look")["needs"]
        got = self.ask("answer", lang="en", need=need["id"], option="no", request_id="1")["done"]
        self.assertIn("done q1 --ok 0", got["say"])
        self.still_waits()

    def test_the_dashboard_shows_the_run_that_went_on(self):
        act = lambda: next(p for p in pieces(ui.collect(self.p)) if p["id"] == "q1")["act"]
        self.assertEqual(act()["what"], "a_needs_write")
        rid = self.goes_on()
        self.assertNotIn("--after", json.dumps(act()))         # not a second time
        self.assertIn(f"ccx verify {rid} --ok 1", [b["cmd"] for b in act()["buttons"]])
        self.verify(rid, "0")
        self.assertIn(f"--after {self.first}", json.dumps(act()))       # that was not it: it can be let again
