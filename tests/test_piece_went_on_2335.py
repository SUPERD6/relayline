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
        self.assertIn("q2", [x["id"] for x in wq.ready(wq.judged(self.p, wq.load(self.work)))])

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
