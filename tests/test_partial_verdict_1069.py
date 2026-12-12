"""#1069: the lead accepts the work of a run whose sub-agent reported partial (`--ok 1`): the verdict, the queue item,
the checkpoint step and the exit code stay as they were, but routing and splitting learn "this run did not get it
right" (like `--ok 0 --reason unfinished`), and the record says why (`run_status: partial`). Fakes only."""
import json

from test_queue_partial_1053 import PartialEnv, PARTIAL


class Base(PartialEnv):
    def state(self):
        f = self.hub / "ccx" / "routing-state.json"
        return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {"counts": {}, "outcomes": []}

    def outcomes(self):
        return list(self.state().get("outcomes") or [])

    def record(self, run_id):
        return json.loads((self.hub / "ccx" / "runs" / run_id / "run.json").read_text(encoding="utf-8"))

    def verify_rows(self):
        rows = [json.loads(x) for x in (self.hub / "ccx" / "ledger.jsonl").read_text(encoding="utf-8").splitlines()]
        return [r for r in rows if r.get("type") == "verify"]

    def run_partial(self, *extra, status="partial"):
        out = self.j("run", "--from", "claude", "--to", "codex", "--b", "4", "--no-escalate", *extra, "x",
                     env={"FAKE_STATUS_CODEX": status})
        self.assertEqual(out["status"], status)
        return out["run_id"]

    def verify(self, rid, *args, code=0):
        r = self.ccx("verify", rid, *args)
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        return json.loads(r.stdout)


class TestQueue(Base):
    def test_q_done_ok_on_a_partial_piece_learns_not_right_but_keeps_the_work_accepted(self):
        a, b = self.pair()
        self.q("run", env=PARTIAL)
        before = self.outcomes()
        out = self.q("done", a, "--ok", "1", "--note", "finished it by hand")
        added = self.outcomes()[len(before):]
        self.assertTrue(added, "the queue run carried no route difficulty: nothing was learned, adjust this test")
        self.assertEqual([o["ok"] for o in added], [False] * len(added))
        items = self.items()
        self.assertEqual((items[a]["status"], items[a]["verdict"]), ("done", True))
        self.assertIsNone(items[a].get("why"))
        self.assertEqual(out["id"], a)                                       # the output keys are as before
        self.assertNotIn("note", out)
        nxt = self.q("run")                                                  # what waited on it starts
        self.assertEqual([(r["id"], r["status"]) for r in nxt["results"]], [(b, "done")])
        rec = self.record(items[a]["run"])
        self.assertTrue(rec["verdict"]["ok"])
        self.assertEqual(rec["verdict"]["run_status"], "partial")


class TestDirect(Base):
    def test_verify_ok_on_a_partial_run(self):
        rid = self.run_partial()
        before = self.outcomes()
        v = self.verify(rid, "--ok", "1")
        self.assertIs(v["verdict"], True)
        self.assertIn("partial", v["note"])
        added = self.outcomes()[len(before):]
        self.assertEqual([o["ok"] for o in added], [False])
        rec = self.record(rid)
        self.assertEqual((rec["verdict"]["ok"], rec["verdict"]["run_status"], rec["learned"]), (True, "partial", "lead"))
        row = self.verify_rows()[-1]
        self.assertEqual((row["ok"], row["run_status"]), (True, "partial"))

    def test_a_done_run_is_unchanged(self):
        rid = self.run_partial(status="done")
        before = self.outcomes()
        v = self.verify(rid, "--ok", "1")
        self.assertNotIn("note", v)
        self.assertNotIn("run_status", self.record(rid)["verdict"])
        self.assertNotIn("run_status", self.verify_rows()[-1])
        added = self.outcomes()[len(before):]
        self.assertTrue(added or self.record(rid)["learned"] == "auto")   # a self-checked done run learned when it ended
        self.assertTrue(all(o["ok"] for o in added))

    def test_a_partial_run_that_ended_with_an_automatic_record_is_not_learned_again(self):
        rid = self.run_partial()
        f = self.hub / "ccx" / "runs" / rid / "run.json"
        rec = json.loads(f.read_text(encoding="utf-8"))
        # models a partial run whose check failed at the end, so it already taught "not right" once; a real record has
        # more fields, but `verify` reads only `ok`, `result.status` and `learned`
        rec["learned"] = "auto"
        f.write_text(json.dumps(rec), encoding="utf-8")
        before = len(self.outcomes())
        v = self.verify(rid, "--ok", "1")
        self.assertEqual(v["learned"], [])
        self.assertEqual(len(self.outcomes()), before)
        self.assertEqual(self.record(rid)["verdict"]["run_status"], "partial")

    def split_after(self, name, status, *verdict):
        """The same run (same --minutes, model, effort) in its own hub, judged as given: what splitting learned."""
        hub = self.hub.parent / name
        hub.mkdir()
        env = {"CCX_HUB": str(hub), "FAKE_STATUS_CODEX": status}
        out = self.j("run", "--from", "claude", "--to", "codex", "--b", "4", "--no-escalate", "--minutes", "60",
                     "--model", "gpt-6.1-sol", "--effort", "medium", "x", env=env)
        r = self.ccx("verify", out["run_id"], *verdict, env={"CCX_HUB": str(hub)})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return json.loads((hub / "ccx" / "split-state.json").read_text(encoding="utf-8"))

    def test_minutes_teach_the_split_state_not_right_too(self):
        def stable(o):                                       # no clock-dependent values
            if isinstance(o, dict):
                return {k: stable(v) for k, v in o.items() if "ts" not in k and "time" not in k and k != "updated"}
            return [stable(v) for v in o] if isinstance(o, list) else o
        partial_ok = stable(self.split_after("hub-a", "partial", "--ok", "1"))
        partial_no = stable(self.split_after("hub-b", "partial", "--ok", "0", "--reason", "unfinished"))
        done_ok = stable(self.split_after("hub-c", "done", "--ok", "1"))
        self.assertEqual(partial_ok, partial_no)             # --ok 1 on a partial run teaches what --ok 0 does
        self.assertNotEqual(partial_ok, done_ok)             # and not what a done run teaches

    def test_ok_0_unfinished_on_a_partial_run_is_as_before(self):
        rid = self.run_partial()
        before = self.outcomes()
        v = self.verify(rid, "--ok", "0", "--reason", "unfinished")
        self.assertIs(v["verdict"], False)
        self.assertNotIn("note", v)
        self.assertEqual([o["ok"] for o in self.outcomes()[len(before):]], [False])

    def test_the_same_verdict_twice_and_a_changed_mind_do_not_learn_twice(self):
        rid = self.run_partial()
        before = len(self.outcomes())
        self.verify(rid, "--ok", "1")
        self.assertEqual(len(self.outcomes()), before + 1)
        again = self.verify(rid, "--ok", "1")
        self.assertEqual(again["learned"], [])
        flip = self.verify(rid, "--ok", "0", "--reason", "unfinished")      # it was learned as not right already
        self.assertEqual(flip["learned"], [])
        self.assertEqual(len(self.outcomes()), before + 1)
        self.assertIs(self.record(rid)["verdict"]["ok"], False)
        back = self.verify(rid, "--ok", "1")                                # 0 -> 1: still the same thing learned
        self.assertEqual(back["learned"], [])
        self.assertEqual(len(self.outcomes()), before + 1)
        self.assertIs(self.record(rid)["verdict"]["ok"], True)

    def test_a_record_judged_before_this_change_is_not_learned_again(self):
        rid = self.run_partial()
        f = self.hub / "ccx" / "runs" / rid / "run.json"
        rec = json.loads(f.read_text(encoding="utf-8"))
        rec["verdict"] = {"ok": True, "note": "", "reason": "", "ts": 1.0}      # the old shape: no run_status
        rec["learned"] = "lead"
        f.write_text(json.dumps(rec), encoding="utf-8")
        before = len(self.outcomes())
        v = self.verify(rid, "--ok", "1")
        self.assertEqual(v["learned"], [])
        self.assertEqual(len(self.outcomes()), before)
        self.assertEqual(self.record(rid)["verdict"]["run_status"], "partial")
