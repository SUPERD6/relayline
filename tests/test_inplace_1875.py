"""#1875: a write cut short (a full disk, a failing one, Ctrl-C) never loses the words a person wrote in a file ccx
rewrites in place. The disk is simulated: every place a write can stop at is tried."""
import errno
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_ccx import Env
from ccx import board, inplace, memory, roles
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
                        inplace.rewrite(f, new, old)
                    except (inplace.NotRewritten, KeyboardInterrupt) as e:
                        said = e
                yield room, f, said
                self.assertTrue(os.path.samefile(f, other))
                now, kept = f.read_bytes(), f.with_name(f.name + inplace.KEPT)
                self.assertEqual(list(f.parent.glob("*.part")), [])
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
            inplace.rewrite(self.f, b"new", self.f.read_bytes())
        self.assertIn(str(self.kept), str(e.exception))
        self.assertEqual((self.f.read_bytes(), self.kept.read_bytes()), (b"half of the n", b"all of mine"))

    def test_a_crash_before_the_first_change_needs_nobody(self):
        self.f.write_bytes(b"all of mine")
        self.kept.write_bytes(b"all of mine")
        self.f.with_name(self.kept.name + ".part").write_bytes(b"all o")
        inplace.rewrite(self.f, b"new", self.f.read_bytes())
        self.assertEqual((self.f.read_bytes(), self.kept.exists()), (b"new", False))

    def test_a_new_file_and_an_unchanged_one(self):
        self.assertIsNone(inplace.read(self.f))
        inplace.rewrite(self.f, b"one", None)
        inplace.rewrite(self.f, b"one", b"one")
        self.assertEqual((self.f.read_bytes(), self.kept.exists()), (b"one", False))
        with self.assertRaises(inplace.NotRewritten):                # it came after the caller had looked
            inplace.rewrite(self.f, b"two", None)
        self.assertEqual(self.f.read_bytes(), b"one")

    def test_a_save_by_somebody_else_in_the_meantime_is_kept(self):
        self.f.write_bytes(b"mine")
        real = os.replace

        def saves(a, b):
            real(a, b)
            self.f.write_bytes(b"mine, and one more line")

        def saves_by_replacing(a, b):                               # as most editors do
            real(a, b)
            other = self.f.with_name("editor.tmp")
            other.write_bytes(b"mine, and one more line")
            real(other, self.f)

        def saves_the_same(a, b):                                   # same words, but another file now
            saves_by_replacing(a, b)
            self.f.write_bytes(b"mine")
        if os.name != "nt":                                         # Windows does not replace a file that is open
            with mock.patch.object(inplace.os, "replace", saves_the_same), self.assertRaises(inplace.NotRewritten):
                inplace.rewrite(self.f, b"new", b"mine")
            self.assertEqual((self.f.read_bytes(), self.kept.exists()), (b"mine", False))
        hooks = [saves, saves_by_replacing, real] if os.name != "nt" else [saves, real]
        for hook in hooks:                                          # while the copy is made; before `rewrite` began
            self.f.write_bytes(b"mine, and one more line" if hook is real else b"mine")
            with mock.patch.object(inplace.os, "replace", hook), self.assertRaises(inplace.NotRewritten) as e:
                inplace.rewrite(self.f, b"new", b"mine")
            self.assertIn("somebody else", str(e.exception))
            self.assertEqual((self.f.read_bytes(), self.kept.exists()), (b"mine, and one more line", False))

    def test_a_failing_flush_or_cut_puts_the_old_text_back(self):
        for name in ("fsync", "truncate"):
            for fails_at in range(1, 5):
                self.f.write_bytes(b"a long text of mine")
                n = [0]

                def once(real, *a):
                    n[0] += 1
                    if n[0] == fails_at:
                        raise OSError(errno.EIO, "Input/output error")
                    return real(*a)
                if name == "fsync":
                    real = os.fsync
                    patch = mock.patch.object(inplace.os, "fsync", lambda fd: once(real, fd))
                else:
                    patch = mock.patch.object(File, "truncate", lambda me, size: once(me.f.truncate, size), create=True)
                disk = Disk(10 ** 6, grow=False)
                with self.subTest(name=name, fails_at=fails_at), patch, \
                        mock.patch.object(inplace, "open", disk.open, create=True):
                    try:
                        inplace.rewrite(self.f, b"short", b"a long text of mine")
                        self.assertEqual(self.f.read_bytes(), b"short")
                    except inplace.NotRewritten:
                        self.assertEqual(self.f.read_bytes(), b"a long text of mine")
                    self.assertFalse(self.kept.exists())

    def test_a_second_ctrl_c_still_says_where_the_text_is(self):
        self.f.write_bytes(b"mine")
        disk = Disk(5, grow=False, error=KeyboardInterrupt())       # room for the copy and one byte more
        with mock.patch.object(inplace, "open", disk.open, create=True), \
                mock.patch.object(inplace.os, "fdopen", disk.fdopen), self.assertRaises(inplace.NotRewritten) as e:
            inplace.rewrite(self.f, b"new!", b"mine")
        self.assertIn(str(self.kept), str(e.exception))
        self.assertEqual(self.kept.read_bytes(), b"mine")

    def test_a_folder_that_cannot_be_flushed_is_no_error(self):
        self.f.write_bytes(b"mine")
        real = os.open

        def no_folder(path, *a, **kw):
            if Path(path).is_dir():
                raise OSError(errno.EINVAL, "Invalid argument")
            return real(path, *a, **kw)
        with mock.patch.object(inplace.os, "open", no_folder):
            inplace.rewrite(self.f, b"new", b"mine")
        self.assertEqual((self.f.read_bytes(), self.kept.exists()), (b"new", False))

    @unittest.skipIf(os.name == "nt", "symlinks need a right on Windows")
    def test_a_symlink_stays_one(self):
        real = self.f.with_name("real.md")
        real.write_bytes(b"mine")
        self.f.symlink_to(real)
        inplace.rewrite(self.f, b"new", b"mine")
        self.assertTrue(self.f.is_symlink())
        self.assertEqual(real.read_bytes(), b"new")

    @unittest.skipIf(os.name == "nt", "POSIX modes")
    def test_the_copy_is_only_for_this_user(self):
        self.f.write_bytes(b"mine")
        modes = []
        real = os.replace
        with mock.patch.object(inplace.os, "replace",
                               lambda a, b: (modes.append(os.stat(a).st_mode & 0o777), real(a, b))):
            inplace.rewrite(self.f, b"new", self.f.read_bytes())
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

    def test_compact_cut_off_half_way_at_any_step_can_be_run_again(self):
        p, before = self.snapshot()
        memory.add(p, "second note", "claude")
        left = '{"seq": "damaged"}'
        with open(p.memory / "journal.jsonl", "a", encoding="utf-8") as f:
            f.write(left + "\n")
        for room in (len(before) + 5, len(before) + len(before) // 2):       # the copy fits, the new text does not
            a, b = self.full(room)
            with a, b, self.assertRaises(inplace.NotRewritten):
                memory.compact(p)
            now, kept = p.memory_index.read_bytes(), p.memory_index.with_name(p.memory_index.name + inplace.KEPT)
            self.assertEqual(kept.read_bytes() if kept.exists() else now, before)
            if kept.exists():
                os.replace(kept, p.memory_index)                    # what the error asks the person to do
        with mock.patch.object(memory, "replace", side_effect=OSError(errno.ENOSPC, "full")), self.assertRaises(OSError):
            memory.compact(p)                                       # the snapshot has it, the journal could not be cut
        self.assertEqual([e["text"] for e in memory.entries(p)], ["second note"])
        memory.compact(p)
        now = p.memory_index.read_text(encoding="utf-8")
        self.assertEqual((now.count("- second note"), memory.entries(p)), (1, []))
        self.assertIn(self.MINE.strip(), now)
        self.assertEqual((p.memory / "journal.jsonl").read_text(encoding="utf-8"), left + "\n")
        self.assertEqual([f.name for f in p.memory.glob("*.tmp")], [])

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

    def test_a_replacement_when_the_snapshot_may_not_be_written(self):
        p, before = self.snapshot()
        with mock.patch.object(inplace, "open", side_effect=PermissionError(13, "denied"), create=True):
            e = memory.add(p, "better note", "claude", supersedes=1)
        self.assertIn("denied", e["not_replaced"])
        self.assertEqual([x["text"] for x in memory.entries(p)], ["better note"])

    def test_roles_keep_the_persons_own_lines(self):
        p = paths()
        f = p.user_tiers
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(b"# mine\r\n[defaults]\r\n")
        a, b = self.full(3)
        with a, b, self.assertRaises(inplace.NotRewritten):
            roles.set_role(p, self.work, "writer", "claude:auto:auto")
        self.assertEqual(f.read_bytes(), b"# mine\r\n[defaults]\r\n")
        roles.set_role(p, self.work, "writer", "claude:auto:auto")
        self.assertTrue(f.read_bytes().startswith(b"# mine\r\n[defaults]\r\n"))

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
