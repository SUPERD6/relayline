"""The fakes' shared call log stays whole when several fake CLIs append at once (`ccx batch` runs pieces in parallel;
#196 lost a line and read an empty one on Windows)."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import test_ccx
from _own_sleep import own_sleep

FAKES = Path(__file__).resolve().parent / "fakes"
WRITER = """import json, sys
sys.path.insert(0, sys.argv[1])
from fake_log import locked_append
for i in range(int(sys.argv[3])):
    with locked_append(sys.argv[2]) as f:
        f.write(json.dumps({"w": sys.argv[4], "i": i, "pad": "x" * 2000}) + "\\n")
"""


class TestLockedAppend(unittest.TestCase):
    def test_parallel_writers_lose_no_line(self):
        d = Path(tempfile.mkdtemp())
        (d / "w.py").write_text(WRITER, encoding="utf-8")
        log = d / "calls.jsonl"
        procs = [subprocess.Popen([sys.executable, str(d / "w.py"), str(FAKES), str(log), "40", str(k)])
                 for k in range(8)]
        for p in procs:
            self.assertEqual(p.wait(timeout=120), 0)
        rows = [json.loads(ln) for ln in log.read_text(encoding="utf-8").splitlines()]   # no empty or torn line
        self.assertEqual(len(rows), 8 * 40)
        self.assertEqual({(r["w"], r["i"]) for r in rows}, {(str(k), i) for k in range(8) for i in range(40)})


class TestReadingWhileAFakeAppends(unittest.TestCase):
    """#916: `Env.calls()` reads again when the read meets a writer. The reads are patched; no file is held."""
    LINE = '{"agent": "codex"}\n'

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="calls-916-")
        self.addCleanup(tmp.cleanup)
        log = Path(tmp.name) / "calls.jsonl"
        log.write_text(self.LINE, encoding="utf-8")
        self.env = SimpleNamespace(log=log)

    def calls(self, **read):
        self.sleep = mock.Mock()
        with mock.patch.object(Path, "read_text", **read) as self.read, mock.patch("time.sleep", own_sleep(self.sleep)):
            return test_ccx.Env.calls(self.env)

    def test_permission_error_twice_then_the_lines(self):
        denied = PermissionError(13, "Permission denied")
        self.assertEqual(self.calls(side_effect=[denied, denied, self.LINE]), [{"agent": "codex"}])
        self.assertEqual(self.read.call_count, 3)

    def test_permission_error_every_time_is_raised(self):
        denied = PermissionError(13, "Permission denied")
        with self.assertRaises(PermissionError) as caught:
            self.calls(side_effect=denied)
        self.assertIs(caught.exception, denied)
        self.assertEqual(self.read.call_count, 30)
        waited = sum(c.args[0] for c in self.sleep.call_args_list)
        self.assertTrue(1 <= waited <= 2, waited)

    def test_another_error_is_not_retried(self):
        with self.assertRaises(OSError):
            self.calls(side_effect=OSError(5, "I/O error"))
        self.assertEqual(self.read.call_count, 1)

    def test_a_half_written_last_line_is_read_again(self):
        two = self.calls(side_effect=[self.LINE + '{"agent": "cl', self.LINE + '{"agent": "claude"}\n'])
        self.assertEqual(two, [{"agent": "codex"}, {"agent": "claude"}])

    def test_a_line_that_stays_broken_is_not_dropped(self):
        with self.assertRaises(json.JSONDecodeError):
            self.calls(return_value=self.LINE + '{"agent": "cl')


if __name__ == "__main__":
    unittest.main()
