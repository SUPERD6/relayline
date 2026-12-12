"""#1123: a run whose sub-agent said done but whose check failed already taught routing "not right" when it ended
(`learned == "auto"`). `ccx verify --ok 0` must infer that, not "it taught done right", so it does not learn the
failure a second time. Fakes only."""
import json

from test_partial_verdict_1069 import Base


class TestCheckFailedAutoRecord(Base):
    def make(self, check):
        rid = self.run_partial(status="done")
        f = self.hub / "ccx" / "runs" / rid / "run.json"
        rec = json.loads(f.read_text(encoding="utf-8"))
        rec["ok"] = True
        rec["learned"] = "auto"
        rec.pop("verdict", None)
        if check is None:
            rec.pop("check", None)
        else:
            rec["check"] = check
        self.assertIsNotNone((rec.get("route") or {}).get("b"), "the run carried no difficulty: adjust this test")
        f.write_text(json.dumps(rec), encoding="utf-8")
        return rid

    def test_ok_0_after_a_failed_check_is_not_learned_twice(self):
        rid = self.make({"passed": False})
        before = len(self.outcomes())
        v = self.verify(rid, "--ok", "0")
        self.assertEqual(v["learned"], [])
        self.assertEqual(len(self.outcomes()), before)
        self.assertIs(self.record(rid)["verdict"]["ok"], False)

    def test_ok_0_after_a_passed_check_still_corrects_once(self):
        rid = self.make({"passed": True})
        before = self.outcomes()
        self.verify(rid, "--ok", "0")
        added = self.outcomes()[len(before):]
        self.assertEqual([o["ok"] for o in added], [False])

    def test_a_record_without_check_is_as_before(self):
        rid = self.make(None)
        before = self.outcomes()
        self.verify(rid, "--ok", "0")
        self.assertEqual([o["ok"] for o in self.outcomes()[len(before):]], [False])
