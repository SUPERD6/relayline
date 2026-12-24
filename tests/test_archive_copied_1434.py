"""An archived Claude transcript has to come back after the archive itself was copied, moved to another disk or restored
from a backup: the bytes are the same, the file id is not (#1434)."""
import json
import os
import shutil
from unittest import mock

from ccx import archive, ledger
from ccx.config import Paths
from test_archive_after_run import ArchiveEnv

TEXT = b'{"type":"user"}\n{"type":"assistant"}\n'


def copied(saved):
    """The same bytes in a new file, as `cp -a`, another disk or a backup leaves it."""
    old = saved.rename(saved.with_suffix(".old"))
    shutil.copy2(old, saved)
    assert old.stat().st_ino != saved.stat().st_ino
    old.unlink()


class TestCopiedArchive(ArchiveEnv):
    def setUp(self):
        super().setUp()
        self.p = Paths(self.hub)
        self.live = self.home_claude / "projects" / "project" / "sid.jsonl"
        self.saved = self.home_claude / "ccx-archive" / "project" / "sid.jsonl"
        self.live.parent.mkdir(parents=True)

    def candidate(self, rid):
        d = self.p.runs / rid
        d.mkdir(parents=True)
        ledger.write_record(d, {"run_id": rid, "state": "finished", "to": "claude", "session_id": "sid",
                                "attempts": [{"agent": "claude", "session_id": "sid"}]})

    def archived(self, data=TEXT):
        self.candidate("run")
        self.live.write_bytes(data)
        assert archive.archive(self.p, ["run"], apply=True)["archived"] == 1
        assert not self.live.exists() and self.saved.read_bytes() == data

    def rows(self):
        return [json.loads(x) for x in archive._log(self.p).read_text(encoding="utf-8").splitlines()]

    def rewrite(self, change):
        rows = self.rows()
        for row in rows:
            change(row)
        archive._log(self.p).write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")

    def without_marks(self):
        """The journal as the version before this fix wrote it."""
        self.rewrite(lambda row: row.pop("file_marks", None))

    def other_device(self):
        """A remount, or another Python version on Windows, reports another device number for the same file."""
        def change(row):
            row["file_ids"] = [[a, s, dev + 1, ino] for a, s, dev, ino in row["file_ids"]]
        self.rewrite(change)

    def comes_back(self, data=TEXT):
        result = archive.restore(self.p, "run")
        assert result["restored"] and not result["failed"], result
        assert self.live.read_bytes() == data and not self.saved.exists()

    def test_a_copied_archive_is_restored(self):
        self.archived()
        copied(self.saved)
        assert archive.archived_ids(self.p) == {"run"}
        self.comes_back()

    def test_a_copied_archive_comes_back_when_its_session_is_continued(self):
        self.archived()
        copied(self.saved)
        assert archive.bring_back(self.p, "sid", agent="claude")["restored"]
        assert self.live.read_bytes() == TEXT

    def test_a_copied_archive_is_shared_with_another_run(self):
        self.archived()
        copied(self.saved)
        self.candidate("other")
        assert archive.archive(self.p, ["other"], apply=True)["archived"] == 1
        copied(self.saved)                                          # copied once more: the first mark still holds
        assert archive.archived_ids(self.p) == {"run", "other"}
        self.comes_back()

    def test_a_large_transcript_with_late_writes_is_known_after_a_copy(self):
        data = os.urandom(archive.MARK_BYTES * 3)
        self.archived(data)
        with self.saved.open("ab") as stream:
            stream.write(b"late")
        copied(self.saved)
        self.comes_back(data + b"late")

    def test_a_cut_off_or_different_copy_is_still_refused(self):
        data = os.urandom(archive.MARK_BYTES * 3)
        self.archived(data)
        aside = self.saved.rename(self.saved.with_suffix(".aside"))
        for other in (data[:-1], data[:-1] + bytes([data[-1] ^ 1]), bytes([data[0] ^ 1]) + data[1:], b"other"):
            self.saved.write_bytes(other)
            result = archive.restore(self.p, "run")
            assert result["failed"] and not result["restored"]
            assert "copy it there and use --restore" in result["failed"][0]["action"]
            assert not self.live.exists() and self.saved.read_bytes() == other
            self.saved.unlink()
        aside.rename(self.saved)
        self.comes_back(data)

    def test_a_file_cut_off_or_overwritten_in_place_is_refused(self):
        """It keeps its file id, which alone does not make it the archived transcript."""
        self.archived()
        for device in ("same", "another"):
            for other in (TEXT[:-1], b"x" * len(TEXT), b""):
                ino = self.saved.stat().st_ino
                self.saved.write_bytes(other)
                assert self.saved.stat().st_ino == ino
                result = archive.restore(self.p, "run")
                assert result["failed"] and not result["restored"], (device, other)
                assert not self.live.exists() and self.saved.read_bytes() == other
            self.saved.write_bytes(TEXT)
            self.other_device()
        self.comes_back()

    def test_a_copy_that_is_not_known_is_settled_once_it_is_at_the_live_path(self):
        """What the refusal says to do for a journal without marks whose archive had already been copied."""
        self.archived()
        self.without_marks()
        copied(self.saved)
        refused = archive.restore(self.p, "run")
        assert "nothing is at its original path, copy it there and use --restore" in refused["failed"][0]["action"]
        newer = TEXT + b'{"type":"user","later":true}\n'
        self.live.write_bytes(newer)                                   # copied back earlier, and gone on with since
        said = archive.restore(self.p, "run")["failed"][0]["action"]
        assert "may be newer" in said and "copy it there" not in said
        assert (self.live.read_bytes(), self.saved.read_bytes()) == (newer, TEXT)
        shutil.copyfile(self.saved, self.live)
        self.comes_back()
        assert [f.read_bytes() for f in self.saved.parent.glob("*.bak")] == [TEXT]
        assert archive.archived_ids(self.p) == set()
        assert archive.archive(self.p, ["run"], apply=True)["archived"] == 1      # and it can be archived again

    def test_another_device_number_is_no_other_file(self):
        self.archived()
        self.other_device()
        assert archive.archived_ids(self.p) == {"run"}
        self.comes_back()

    def test_another_device_number_in_a_journal_without_marks(self):
        self.archived()
        self.without_marks()
        self.other_device()
        self.comes_back()

    def test_a_journal_without_marks_gains_them_while_the_file_is_still_the_same(self):
        self.archived()
        self.without_marks()
        archive.archive(self.p, None, apply=True)                   # as the clean-up at session start does
        assert self.rows()[-1]["file_marks"]
        count = len(self.rows())
        archive.archive(self.p, None, apply=True)
        assert len(self.rows()) == count                            # once, not at every start
        copied(self.saved)
        self.comes_back()

    def test_an_unreadable_mark_adds_nothing_to_the_journal(self):
        self.archived()
        self.without_marks()
        self.other_device()
        count = len(self.rows())
        with mock.patch.object(archive, "_digest", side_effect=OSError("unreadable")):
            archive.archive(self.p, None, apply=True)
        assert len(self.rows()) == count

    def test_a_bad_mark_is_ignored(self):
        self.archived()
        self.rewrite(lambda row: row.update(file_marks=[["claude", "sid", -1, "x"], ["claude", "sid", True, "x"], 7]))
        archive.archive(self.p, None, apply=True)                   # noted again, as if there had been none
        assert self.rows()[-1]["file_marks"][0][2] == len(TEXT)
        self.comes_back()
