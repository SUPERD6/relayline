"""#692: a broken journal-meta line does not drop the events after it, the handoff "seen" list is not cut at 200,
`repair --apply` can be re-run after a failed ledger replace, and the `mem stale` hint matches `compact`."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ccx import ledger, memory, project  # noqa: E402
from ccx.config import Paths  # noqa: E402


class TestMetaTolerant(unittest.TestCase):
    def setUp(self):
        self.p = Paths(Path(tempfile.mkdtemp()))
        memory.ensure(self.p)

    def _break_middle(self):
        meta = memory._meta(self.p)
        lines = meta.read_text(encoding="utf-8").splitlines()
        lines.insert(1, "{not json")
        meta.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def test_bad_line_keeps_verify_used_and_projects(self):
        a = memory.add(self.p, "first note", by="claude")["seq"]
        b = memory.add(self.p, "second note", by="claude")["seq"]
        memory.mark_used(self.p, [a], by="claude", project="proj-one", via="search")
        memory.verify(self.p, b, by="claude")
        memory.mark_used(self.p, [b], by="claude", project="proj-two", via="search")
        self._break_middle()
        self.assertEqual(memory.usage(self.p)[b]["n"], 1)
        self.assertIn(b, memory.verified_at(self.p))
        self.assertEqual(memory.project_names(self.p), ["proj-one", "proj-two"])
        self.assertEqual(memory.usage(self.p)[a]["n"], 1)


class TestHandoffSeen(unittest.TestCase):
    def test_old_files_are_not_shown_again_after_200(self):
        root = Path(tempfile.mkdtemp())
        hdir = root / ".ccx" / "handoffs"
        hdir.mkdir(parents=True)
        for i in range(205):
            (hdir / f"2026-01-01T{i // 60:02d}{i % 60:02d}00-codex-to-claude.md").write_text(
                f"<!-- ccx:handoff from=codex to=claude ts=2026-01-01T{i // 60:02d}:{i % 60:02d}:00 -->\nnote {i}\n",
                encoding="utf-8")
        project.pending_handoff(root, "claude")
        seen = json.loads((root / ".ccx" / "handoff.seen.json").read_text(encoding="utf-8"))["claude"]
        self.assertEqual(len(seen), 205)
        self.assertEqual(project.pending_handoffs(root, "claude"), [])


class TestRepairRerun(unittest.TestCase):
    def _run(self, p, rid, ts, inp, sid="s1"):
        d = p.runs / rid
        d.mkdir(parents=True)
        rec = {"run_id": rid, "ts": ts, "to": "codex", "label": "x", "attempts": [{
            "agent": "codex", "session_id": sid, "model": "gpt-5", "rung": "codex:gpt-5", "seconds": 1.0,
            "usage": {"input_tokens": inp, "cached_input_tokens": 0, "output_tokens": 10}, "ae_usd": 1.0}]}
        (d / "run.json").write_text(json.dumps(rec), encoding="utf-8")
        p.ledger.parent.mkdir(parents=True, exist_ok=True)
        with open(p.ledger, "a", encoding="utf-8") as f:
            f.write(json.dumps({"run_id": rid, "ts": ts}) + "\n")
        return d / "run.json"

    def test_failed_ledger_replace_can_be_rerun(self):
        p = Paths(Path(tempfile.mkdtemp()))
        self._run(p, "r1", 1, 100)
        second = self._run(p, "r2", 2, 300)
        real = ledger.replace

        def boom(tmp, dst):
            if Path(dst) == p.ledger:
                raise OSError("busy")
            return real(tmp, dst)

        with mock.patch.object(ledger, "replace", boom), self.assertRaises(OSError):
            ledger.repair(p, apply=True)
        self.assertNotIn("codex_total", json.loads(second.read_text(encoding="utf-8"))["attempts"][0])
        out = ledger.repair(p, apply=True)
        self.assertEqual(out["runs_fixed"], 1)
        self.assertIn("codex_total", json.loads(second.read_text(encoding="utf-8"))["attempts"][0])


class TestStaleHint(unittest.TestCase):
    def test_hint_does_not_promise_removal(self):
        src = (Path(__file__).resolve().parent.parent / "ccx" / "commands" / "memory.py").read_text(encoding="utf-8")
        self.assertNotIn("can go at the next", src)


if __name__ == "__main__":
    unittest.main()
