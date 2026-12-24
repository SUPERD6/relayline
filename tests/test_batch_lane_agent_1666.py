"""#1666: a piece of `ccx batch --lanes` goes on in the lane's session only when that session is the agent's it was
routed to; the queue's side is tests/test_lane_agent_1612.py."""
import contextlib
import io
import json
import os
from unittest import mock

from ccx import cli, ledger
from ccx.commands import delegation
from test_adapters import AdapterEnv


class TestBatchLaneAgent(AdapterEnv):
    def batch(self, *pieces):
        f = self.work / "plan.json"
        f.write_text(json.dumps({"tasks": [
            {"id": f"p{i}", "to": "codex", "tier": "T1", "mode": "read", "brief": f"read piece {i}", **x}
            for i, x in enumerate(pieces)]}), encoding="utf-8")
        r = self.ccx("batch", str(f), "--from", "claude", "--lanes", "1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        res = json.loads(r.stdout)["results"]
        return res, [self.rec(x["run_id"]) for x in res]

    def test_after_a_quota_switch_the_next_piece_starts_its_own_session(self):
        self.env["FAKE_STATUS_CODEX"] = "quota"
        res, recs = self.batch({}, {}, {})
        self.assertEqual([r["to"] for r in recs], ["claude"] * 3)
        for r in recs:
            for a in r["attempts"]:                   # never one vendor's model with the other's program
                self.assertEqual(a["model"].startswith("gpt"), a["agent"] == "codex", a)
        self.assertEqual([r["warm"] for r in res], [False] * 3)
        self.assertEqual(len({r["session_id"] for r in recs}), 3)
        self.assertFalse(any(r.get("continued") for r in recs))

    def test_the_same_agent_still_shares_one(self):
        res, recs = self.batch({}, {})
        self.assertEqual([r["warm"] for r in res], [False, True])
        self.assertEqual(recs[1]["session_id"], recs[0]["session_id"])

    def test_an_earlier_record_that_cannot_be_read_costs_one_piece(self):
        """#1666's look at it is part of the piece: the results already paid for are still printed."""
        f = self.work / "plan.json"
        f.write_text(json.dumps({"tasks": [{"id": f"p{i}", "to": "codex", "tier": "T1", "mode": "read", "brief": f"read {i}"}
                                           for i in range(3)]}), encoding="utf-8")
        real, asked = ledger.load_run, []

        def load_run(p, rid, *a, **k):
            asked.append(rid)
            if len(asked) == 1:
                raise PermissionError(13, "in use", rid)
            return real(p, rid, *a, **k)
        out = io.StringIO()
        with (mock.patch.dict(os.environ, self.env), mock.patch.object(delegation.ledger, "load_run", load_run),
              contextlib.redirect_stdout(out), contextlib.chdir(self.work)):
            code = cli.main(["batch", str(f), "--from", "claude", "--lanes", "1"])
        self.assertEqual(code, 2)
        self.assertEqual([x["ok"] for x in json.loads(out.getvalue())["results"]], [True, False, True])
