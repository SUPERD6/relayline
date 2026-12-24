"""#1875: a write cut short (a full disk, a failing one, Ctrl-C) never loses the words a person wrote in a file ccx
rewrites in place. The disk is simulated: every place a write can stop at is tried."""
import errno
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_ccx import Env
from ccx import board, inplace, memory
from ccx.config import paths

REAL_OPEN = open


class Disk:
    """A disk with `room` bytes left. `grow`: only bytes past a file's end need room (a full disk); without it every
    byte does and nothing works after that (a failing disk)."""

    def __init__(self, room, grow, error=None):
        self.room, self.grow, self.error = room, grow, error or OSError(errno.ENOSPC, "No space left on device")

    def open(self, *a, **kw):
        return File(REAL_OPEN(*a, **kw), self)

    def fdopen(self, *a, **kw):
        return File(REAL_OPEN(*a, **kw), self)


class File:
    def __init__(self, f, disk):
        self.f, self.disk = f, disk

    def write(self, data):
        data, at = bytes(data), self.f.tell()
        free = max(0, os.fstat(self.f.fileno()).st_size - at) if self.disk.grow else 0
        fits = min(len(data), free + self.disk.room)
        if not fits:
            raise self.disk.error
        self.disk.room -= max(0, fits - free)
        return self.f.write(data[:fits])            # a part of it, as a raw write does

    def __getattr__(self, name):
        return getattr(self.f, name)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.f.close()


class EveryPlace(unittest.TestCase):
    def tries(self, old, new, grow, error=None):
        for room in range(len(old) + len(new) + 2):
            with tempfile.TemporaryDirectory() as d, self.subTest(old=old, new=new, grow=grow, room=room):
                f, other = Path(d, "AGENTS.md"), Path(d, "link.md")
                f.write_bytes(old)
                os.link(f, other)
                disk, said = Disk(room, grow, error), None
                with mock.patch.object(inplace, "open", disk.open, create=True), \
                        mock.patch.object(inplace.os, "fdopen", disk.fdopen):
                    try:
                        inplace.rewrite(f, new)
                    except (inplace.NotRewritten, KeyboardInterrupt) as e:
                        said = e
                yield room, f, said
                self.assertTrue(os.path.samefile(f, other))
                now, kept = f.read_bytes(), f.with_name(f.name + inplace.KEPT)
                self.assertFalse(f.with_name(kept.name + ".part").exists())
                if said is None:
                    self.assertEqual((now, kept.exists()), (new, False))
                elif kept.exists():
                    self.assertEqual(kept.read_bytes(), old)
                    self.assertIn(str(kept), str(said))
                else:
                    self.assertEqual(now, old)

    PAIRS = ((b"mine\nlast rule\n", b"notes notes notes\nmine\nlast rule\n"), (b"a long text of mine", b"short"),
             (b"abc", b"xyz"), (b"", b"new"), (b"old", b""))

    def test_a_full_disk_leaves_the_file_as_it_was_and_no_copy(self):
        for old, new in self.PAIRS:
            done = []
            for room, f, said in self.tries(old, new, grow=True):
                self.assertFalse(f.with_name(f.name + inplace.KEPT).exists())
                self.assertEqual(f.read_bytes(), new if said is None else old)
                done.append(said is None)
            self.assertEqual(done, sorted(done))                    # fails up to one size, works from there on
            self.assertTrue(done[-1])

    def test_a_failing_disk_leaves_the_old_text_in_the_file_or_in_the_copy_it_names(self):
        copies = 0
        for old, new in self.PAIRS:
            for room, f, said in self.tries(old, new, grow=False):
                copies += f.with_name(f.name + inplace.KEPT).exists()
        self.assertGreater(copies, 0)                               # the hard case did come up

    def test_ctrl_c_is_not_swallowed_and_loses_nothing(self):
        seen = set()
        for old, new in self.PAIRS[:2]:
            for room, f, said in self.tries(old, new, grow=True, error=KeyboardInterrupt()):
                seen.add(type(said))
        self.assertEqual(seen, {type(None), KeyboardInterrupt})


class AfterACut(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.f = Path(d.name, "AGENTS.md")
        self.kept = self.f.with_name(self.f.name + inplace.KEPT)

    def test_a_rewrite_cut_off_by_a_crash_is_not_written_over(self):
        self.f.write_bytes(b"half of the n")
        self.kept.write_bytes(b"all of mine")
        with self.assertRaises(inplace.NotRewritten) as e:
            inplace.rewrite(self.f, b"new")
        self.assertIn(str(self.kept), str(e.exception))
        self.assertEqual((self.f.read_bytes(), self.kept.read_bytes()), (b"half of the n", b"all of mine"))

    def test_a_crash_before_the_first_change_needs_nobody(self):
        self.f.write_bytes(b"all of mine")
        self.kept.write_bytes(b"all of mine")
        self.f.with_name(self.kept.name + ".part").write_bytes(b"all o")
        inplace.rewrite(self.f, b"new")
        self.assertEqual((self.f.read_bytes(), self.kept.exists()), (b"new", False))

    def test_a_new_file_and_an_unchanged_one(self):
        inplace.rewrite(self.f, b"one")
        inplace.rewrite(self.f, b"one")
        self.assertEqual((self.f.read_bytes(), self.kept.exists()), (b"one", False))

    @unittest.skipIf(os.name == "nt", "POSIX modes")
    def test_the_copy_is_only_for_this_user(self):
        self.f.write_bytes(b"mine")
        modes = []
        real = os.replace
        with mock.patch.object(inplace.os, "replace",
                               lambda a, b: (modes.append(os.stat(a).st_mode & 0o777), real(a, b))):
            inplace.rewrite(self.f, b"new")
        self.assertEqual(modes, [0o600])


class Memory(Env):
    MINE = "\n# my own rules\n" + "\n".join(f"rule {i}" for i in range(50)) + "\nLAST RULE\n"

    def snapshot(self):
        p = paths()
        memory.add(p, "first note", "claude")
        memory.compact(p)
        with open(p.memory_index, "a", encoding="utf-8", newline="") as f:
            f.write(self.MINE)
        return p, p.memory_index.read_bytes()

    def full(self, room=40):
        disk = Disk(room, grow=False)
        return (mock.patch.object(inplace, "open", disk.open, create=True),
                mock.patch.object(inplace.os, "fdopen", disk.fdopen))

    def test_compact_on_a_full_disk_keeps_the_persons_text_and_the_note(self):
        p, before = self.snapshot()
        memory.add(p, "second note", "claude")
        a, b = self.full()
        with a, b, self.assertRaises(inplace.NotRewritten):
            memory.compact(p)
        self.assertEqual(p.memory_index.read_bytes(), before)
        self.assertEqual([e["text"] for e in memory.entries(p)], ["second note"])
        self.assertEqual(memory.compact(p)["folded"], 1)              # works once there is room
        now = p.memory_index.read_text(encoding="utf-8")
        self.assertIn("- second note", now)
        self.assertIn(self.MINE.strip(), now)

    def test_a_replacement_that_cannot_take_the_old_line_out_is_saved_once(self):
        p, before = self.snapshot()
        a, b = self.full()
        with a, b:
            e = memory.add(p, "better note", "claude", supersedes=1)
        self.assertIn("next `ccx mem compact`", e["not_replaced"])
        self.assertEqual(p.memory_index.read_bytes(), before)
        memory.compact(p)
        now = p.memory_index.read_text(encoding="utf-8")
        self.assertNotIn("- first note", now)
        self.assertEqual(now.count("- better note"), 1)

    def test_board_rules_keep_the_projects_own_file(self):
        f = self.work / "AGENTS.md"
        f.write_bytes(b"# ours\r\nkeep this\r\n")
        a, b = self.full(5)
        with a, b, self.assertRaises(inplace.NotRewritten):
            board.init_rules(self.work)
        self.assertEqual(f.read_bytes(), b"# ours\r\nkeep this\r\n")
        board.init_rules(self.work)
        now = f.read_bytes()
        self.assertTrue(now.startswith(b"# ours\r\nkeep this\r\n"))
        self.assertEqual(now.count(b"\n"), now.count(b"\r\n"))


if __name__ == "__main__":
    unittest.main()
