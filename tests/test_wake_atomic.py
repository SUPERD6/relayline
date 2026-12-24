"""#993: a pending run notice is written atomically (temp file + rename), so the hook's `take()` never meets half a
file and deletes it as damaged. Temp dirs and fake data only; the half-written state is forced with mocks, no threads."""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ccx import ledger, wake  # noqa: E402

RID = "20261031-120000-abcd"


def _p(root: Path):
    return SimpleNamespace(state=root / "ccx", runs=root / "ccx" / "runs")


class _Writes:
    """An open file whose `write` is another one."""

    def __init__(self, f, write):
        self._f, self.write = f, write

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self._f.close()

    def __getattr__(self, name):
        return getattr(self._f, name)


class TestAtomicNotice(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = _p(Path(self.tmp.name))
        self.d = wake._dir(self.p)

    def tearDown(self):
        self.tmp.cleanup()

    def pend(self, line="done"):
        wake._pending(self.p, RID, "claude", "s1", "/w", line)

    def test_no_incomplete_json_while_writing(self):
        """Looked at when half of it is written: at that moment no `*.json` may hold a partial notice."""
        seen = []
        real_open = Path.open

        def halfway(path, *a, **kw):
            f = real_open(path, *a, **kw)
            real_write = f.write if path.suffix == ".tmp" else None

            def write(data):
                real_write(data[: len(data) // 2])
                f.flush()                                           # first half is on disk ...
                seen.append(sorted(x.name for x in path.parent.iterdir() if x.suffix == ".json"))
                # ... and `take()` running right now must find nothing to delete or show
                seen.append(wake.take(self.p, "claude", "s1"))
                return real_write(data[len(data) // 2:])
            return _Writes(f, write) if real_write else f

        with mock.patch.object(Path, "open", halfway):
            self.pend("one line")
        self.assertEqual(seen[0], [])
        self.assertEqual(seen[1], [])
        self.assertEqual(wake.take(self.p, "claude", "s1"), ["one line"])

    def test_old_notice_stays_whole_until_rename(self):
        self.pend("old")
        before = (self.d / f"{RID}.json").read_text(encoding="utf-8")
        seen = []
        real_replace = os.replace

        def spy(src, dst):
            seen.append((self.d / f"{RID}.json").read_text(encoding="utf-8"))
            return real_replace(src, dst)

        with mock.patch("ccx.ledger.os.replace", spy):
            self.pend("new")
        self.assertEqual(seen, [before])
        self.assertEqual(json.loads((self.d / f"{RID}.json").read_text(encoding="utf-8"))["line"], "new")

    def test_file_name_and_content_unchanged(self):
        self.pend("x")
        self.assertEqual([f.name for f in self.d.iterdir()], [f"{RID}.json"])
        n = json.loads((self.d / f"{RID}.json").read_text(encoding="utf-8"))
        self.assertEqual(sorted(n), ["cwd", "lead", "lead_session", "line", "run_id", "ts"])

    def test_take_ignores_a_live_temp_file(self):
        tmpf = self.d / f"{RID}.json.123.tmp"
        self.d.mkdir(parents=True)
        tmpf.write_text('{"half', encoding="utf-8")
        self.assertEqual(wake.take(self.p, "claude", "s1"), [])
        self.assertTrue(tmpf.exists())                              # young: its writer may still be going

    def test_take_clears_an_old_temp_file(self):
        self.d.mkdir(parents=True)
        old = self.d / f"{RID}.json.123.tmp"
        young = self.d / f"{RID}.json.456.tmp"
        old.write_text("{", encoding="utf-8")
        young.write_text("{", encoding="utf-8")
        t = time.time() - wake.TMP_KEEP_SEC - 10
        os.utime(old, (t, t))
        wake.take(self.p, "claude", "s1")
        self.assertFalse(old.exists())
        self.assertTrue(young.exists())

    def test_rename_retries_on_permission_error(self):
        real_replace = os.replace
        calls = []

        def flaky(src, dst):
            calls.append(1)
            if len(calls) < 3:
                raise PermissionError("a reader has it open")
            return real_replace(src, dst)

        with mock.patch("ccx.ledger.os.replace", flaky), mock.patch("ccx.ledger.time.sleep"):
            self.pend("later")
        self.assertEqual(len(calls), 3)
        self.assertEqual(wake.take(self.p, "claude", "s1"), ["later"])

    def test_rename_that_never_works_raises_and_leaves_no_temp(self):
        with mock.patch("ccx.ledger.os.replace", side_effect=PermissionError("held")), \
                mock.patch("ccx.ledger.time.sleep"):
            with self.assertRaises(PermissionError):
                self.pend("never")
        self.assertEqual(list(self.d.iterdir()), [])

    def test_notify_still_never_raises_when_the_notice_cannot_be_written(self):
        (self.p.runs / RID).mkdir(parents=True)
        with mock.patch("ccx.ledger.os.replace", side_effect=PermissionError("held")), \
                mock.patch("ccx.ledger.time.sleep"):
            out = wake.notify(self.p, {}, RID, "recap", "claude", "s1", "/w", env={})
        self.assertIn("error", out)
        self.assertEqual(list(self.d.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
