"""Not for main: what the page answers when the cut-off accept is not cut off."""
import json
import unittest

import test_api_writes as t


class TestDiag(t.TestAccept):
    pass


for _n in [n for n in dir(TestDiag) if n.startswith("test_")]:
    setattr(TestDiag, _n, None)


def _one(self):
    row = self.copied("a.py=x = 1;b.py=y = 2")
    try:
        with self.last_note(KeyboardInterrupt):
            out = self.api.call("accept", {"job": row["id"], "seen": row["rev"], "ok": True, "request_id": "1"}, t.ME)
    except KeyboardInterrupt:
        return
    now = self.ask("job", id=row["id"])["job"]
    moved = {k: (row.get(k), now.get(k)) for k in {*row, *now} if row.get(k) != now.get(k)}
    self.fail("DIAG " + json.dumps({"out": out, "moved": moved, "row": row}, default=str, ensure_ascii=True)[:6000])


for _i in range(60):
    setattr(TestDiag, f"test_d{_i}", _one)
del t, unittest
