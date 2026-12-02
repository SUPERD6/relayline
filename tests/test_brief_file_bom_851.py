"""#851: a BOM at the start of a hand-written input file (Windows PowerShell 5.1 adds one) is not task text.

Files are written as bytes so the result does not depend on the platform's default encoding.
Only fake CLIs are run."""
import json
import re
from types import SimpleNamespace

import pytest

from ccx.commands.common import _brief, read_user_text
from test_ccx import Env

BOM = "\ufeff"


def _bytes(tmp_path, raw: bytes):
    p = tmp_path / "task.md"
    p.write_bytes(raw)
    return p


def test_leading_bom_is_dropped(tmp_path):
    p = _bytes(tmp_path, b"\xef\xbb\xbfsay hello \xe4\xbd\xa0\xe5\xa5\xbd\n")
    assert _brief(SimpleNamespace(brief_file=str(p))) == "say hello 你好\n"
    assert read_user_text(p) == "say hello 你好\n"


@pytest.mark.parametrize("raw", [
    b"plain task\n", b"crlf line\r\nsecond\r\n", b"  leading and trailing space \n\n", b"", "任务\n".encode("utf-8"),
])
def test_file_without_bom_reads_as_before(tmp_path, raw):
    p = _bytes(tmp_path, raw)
    assert read_user_text(p) == p.read_text(encoding="utf-8")        # what the old code returned, byte for byte


def test_only_the_leading_bom_goes_and_nothing_else(tmp_path):
    p = _bytes(tmp_path, b"\xef\xbb\xbf  keep spaces\n\xef\xbb\xbfmiddle\n\n")
    assert read_user_text(p) == "  keep spaces\n" + BOM + "middle\n\n"


def test_two_boms_drop_only_one(tmp_path):
    p = _bytes(tmp_path, b"\xef\xbb\xbf\xef\xbb\xbfx")
    assert read_user_text(p) == BOM + "x"


class TestRunWithBomBrief(Env):
    def _run(self, raw: bytes, *extra):
        brief = self.work / "brief.md"
        brief.write_bytes(raw)
        r = self.ccx("run", "--from", "claude", "--to", "codex", "--tier", "T1", "--review", "off", "--mode", "read",
                     "--brief-file", str(brief), *extra)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return json.loads(r.stdout), self.calls()[-1]["prompt"]

    def test_sub_agent_task_does_not_start_with_bom(self):
        _, prompt = self._run(b"\xef\xbb\xbfSay MARKER-851 please")
        self.assertIn("Say MARKER-851 please", prompt)
        self.assertNotIn(BOM + "Say MARKER-851", prompt)
        self.assertNotIn(BOM, prompt)

    def test_file_without_bom_gives_the_same_task(self):
        _, with_bom = self._run(b"\xef\xbb\xbfSay MARKER-851 please")
        _, without = self._run(b"Say MARKER-851 please")
        run_id = r"\d{8}-\d{6}-[0-9a-f]{4}"                        # only the run id differs between two runs
        self.assertEqual(re.sub(run_id, "ID", without), re.sub(run_id, "ID", with_bom))

    def test_bom_inside_the_file_is_kept(self):
        _, prompt = self._run("Say A".encode() + b"\xef\xbb\xbf" + b"B MARKER-851")
        self.assertIn("Say A" + BOM + "B MARKER-851", prompt)


def test_user_words_file_with_bom(tmp_path):
    from ccx import user_words
    from ccx.delegate import Request
    src = tmp_path / "words.txt"
    src.write_bytes(b"\xef\xbb\xbforiginal wording\n")
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    block, meta = user_words.capture(Request(to="codex", brief="x", user_words_file=str(src)), {}, None, run_dir, None)
    assert "original wording" in block and BOM not in block and meta["source"] == "file"
