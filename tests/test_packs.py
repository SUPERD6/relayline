"""ccx/packs.py: files into one pack and back, with nothing lost when a run is cut off, a pack is damaged or a name is taken."""
import json
import os
import stat
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from ccx import packs

REPO = Path(__file__).resolve().parent.parent
FILES = {"a.md": b"one\n", "sub/b.log": b"x" * 3_000_000, "sub/\u65e7 c.txt": "\u65e7".encode(), "empty": b""}


@pytest.fixture
def root(tmp_path):
    r = tmp_path / "root"
    for name, data in FILES.items():
        (r / name).parent.mkdir(parents=True, exist_ok=True)
        (r / name).write_bytes(data)
        os.utime(r / name, ns=(1_700_000_000_000_000_000,) * 2)
    return r


def _tree(folder: Path) -> dict:
    return {f.relative_to(folder).as_posix(): f.read_bytes() for f in folder.rglob("*") if f.is_file()}


def test_pack_drop_restore_gives_back_the_same_files(root, tmp_path):
    out = packs.pack(root, list(FILES), tmp_path / "packs" / "p.zip", about={"kind": "test"})
    p = Path(out["pack"])
    assert _tree(root) == FILES and p == tmp_path / "packs" / "p.zip"
    assert out["bytes"] == p.stat().st_size < 100_000
    made = packs.check(p)
    assert made == packs.listing(p) and made["about"] == {"kind": "test"}
    assert {r["name"]: r["size"] for r in made["files"]} == {n: len(d) for n, d in FILES.items()}

    assert packs.drop_packed(root, p) == {"removed": list(FILES), "kept": []}
    assert _tree(root) == {}
    assert packs.restore(p, root, ["a.md"]) == {"restored": ["a.md"], "there": [], "kept": []}
    back = packs.restore(p, root)
    assert back["there"] == ["a.md"] and sorted(back["restored"]) == sorted(set(FILES) - {"a.md"})
    assert _tree(root) == FILES and p.exists()
    assert (root / "a.md").stat().st_mtime == 1_700_000_000
    assert not [f for f in tmp_path.rglob("*.ccxtmp")]


@pytest.mark.skipif(os.name == "nt", reason="a folder's own rights apply on Windows")
def test_a_pack_and_what_it_gives_back_are_for_the_owner_only(root, tmp_path):
    old = os.umask(0)
    try:
        (root / "a.md").chmod(0o640)
        p = Path(packs.pack(root, ["a.md"], tmp_path / "p.zip")["pack"])
        packs.drop_packed(root, p)
        packs.restore(p, root)
    finally:
        os.umask(old)
    assert stat.S_IMODE(p.stat().st_mode) == 0o600
    assert stat.S_IMODE((root / "a.md").stat().st_mode) == 0o640        # as it was, no wider


def test_a_taken_name_is_never_written_over(root, tmp_path):
    first = packs.pack(root, ["a.md"], tmp_path / "p.zip")
    second = packs.pack(root, ["empty"], tmp_path / "p.zip")
    assert [Path(x["pack"]).name for x in (first, second)] == ["p.zip", "p-2.zip"]
    assert packs.listing(tmp_path / "p.zip")["files"][0]["name"] == "a.md"

    packs.drop_packed(root, tmp_path / "p.zip")
    (root / "a.md").write_text("new work\n", encoding="utf-8")
    assert packs.restore(tmp_path / "p.zip", root) == {
        "restored": [], "there": [], "kept": [{"name": "a.md", "why": "different"}]}
    assert (root / "a.md").read_text(encoding="utf-8") == "new work\n"


def test_no_hard_links_on_this_disk(root, tmp_path, monkeypatch):
    def no(*a, **k):
        raise OSError(1, "not here")
    monkeypatch.setattr(packs.os, "link", no)

    def taken(*a):
        raise FileExistsError                   # Windows, for a name taken since the look
    with monkeypatch.context() as m:
        m.setattr(packs.os, "rename", taken)
        assert not packs._place(tmp_path / "x", tmp_path / "y")
    one, two = (packs.pack(root, ["a.md"], tmp_path / "p.zip") for _ in range(2))
    assert Path(one["pack"]) != Path(two["pack"])
    packs.drop_packed(root, Path(one["pack"]))
    assert packs.restore(Path(one["pack"]), root)["restored"] == ["a.md"]


def test_an_original_changed_since_stays(root, tmp_path):
    p = Path(packs.pack(root, ["a.md", "empty", "sub/b.log"], tmp_path / "p.zip")["pack"])
    (root / "a.md").write_bytes(b"two\n")                       # same length, other content
    (root / "empty").unlink()
    out = packs.drop_packed(root, p)
    assert out == {"removed": ["sub/b.log"], "kept": [{"name": "a.md", "why": "changed"}, {"name": "empty", "why": "gone"}]}
    assert (root / "a.md").read_bytes() == b"two\n"


def test_a_file_in_use_stays_and_is_named(root, tmp_path, monkeypatch):
    p = Path(packs.pack(root, ["a.md", "empty"], tmp_path / "p.zip")["pack"])
    real = Path.unlink

    def unlink(self, *a, **k):
        if self.name == "a.md":
            raise PermissionError(13, "in use")
        return real(self, *a, **k)
    monkeypatch.setattr(Path, "unlink", unlink)
    assert packs.drop_packed(root, p) == {"removed": ["empty"], "kept": [{"name": "a.md", "why": "in_use"}]}


@pytest.mark.parametrize("at", [30, 200, -30, "cut", "text"])
def test_a_damaged_pack_removes_and_writes_nothing(root, tmp_path, at):
    p = Path(packs.pack(root, list(FILES), tmp_path / "p.zip")["pack"])
    data = bytearray(p.read_bytes())
    if at == "cut":
        data = data[:len(data) // 2]
    elif at == "text":
        data = bytearray(b"not a zip")
    else:
        data[at] ^= 0xFF
    p.write_bytes(data)
    before = _tree(root)
    try:
        packs.check(p)
    except packs.BadPack as e:
        assert "p.zip" in str(e)
        for act in (lambda: packs.drop_packed(root, p), lambda: packs.restore(p, tmp_path / "other")):
            with pytest.raises(packs.BadPack):
                act()
        assert _tree(root) == before and not (tmp_path / "other").exists()
    else:                       # a byte that changes nothing that is read (a date, say): then all of it is still right
        assert packs.restore(p, tmp_path / "other")["kept"] == [] and _tree(tmp_path / "other") == FILES


def _forge(path: Path, names: list[str], listed: list[str] | None = None, how=zipfile.ZIP_DEFLATED, **row) -> Path:
    import hashlib
    rows = [{"name": n, "size": 1, "sha256": hashlib.sha256(b"x").hexdigest(), "mtime_ns": 0, "mode": 0o600, **row}
            for n in (names if listed is None else listed)]
    with zipfile.ZipFile(path, "w", how) as z:
        for n in names:
            z.writestr("files/" + n, b"x")
        z.writestr(packs.LIST, json.dumps({"schema": packs.SCHEMA, "files": rows}))
    return path


@pytest.mark.parametrize("name", ["../out", "/out", "a/../../out", "C:out", "a\\b", "a:stream", "a//b", "dot.", "",
                                  ".git/config", "a/.GIT/config", "a/.g\u200cit/config", "GIT~1/config"])
def test_a_name_that_leads_out_is_refused(root, tmp_path, name):
    with pytest.raises(packs.BadPack, match="entry that cannot be right"):
        packs.restore(_forge(tmp_path / "p.zip", [name]), root)
    assert not (tmp_path / "out").exists()
    with pytest.raises(ValueError):
        packs.pack(root, [name], tmp_path / "q.zip")
    assert not (tmp_path / "q.zip").exists() and not list(tmp_path.glob("*.ccxtmp"))


def test_a_pack_whose_list_and_files_differ_is_refused(tmp_path):
    for names, listed, why in ((["a", "b"], ["a"], "other files"), (["a"], ["a", "b"], "other files"),
                               (["a", "A"], None, "cannot be right")):
        with pytest.raises(packs.BadPack, match=why):
            packs.listing(_forge(tmp_path / "p.zip", names, listed))


def test_a_pack_ccx_did_not_write_is_refused_not_a_crash(tmp_path):
    packs.listing(_forge(tmp_path / "ok.zip", ["a"]))
    with pytest.raises(packs.BadPack, match="does not write"):
        packs.listing(_forge(tmp_path / "p.zip", ["a"], how=zipfile.ZIP_STORED))
    for row in ({"mode": 2 ** 70}, {"mtime_ns": 2 ** 70}, {"size": -1}):
        with pytest.raises(packs.BadPack, match="cannot be right"):
            packs.listing(_forge(tmp_path / "p.zip", ["a"], **row))
    packs.restore(_forge(tmp_path / "p.zip", ["a"], mtime_ns=2 ** 63 - 1, mode=2 ** 62), tmp_path / "out")      # no crash


def test_an_original_gone_meanwhile_is_told_from_a_changed_one(root, tmp_path):
    p = Path(packs.pack(root, ["a.md", "empty"], tmp_path / "p.zip")["pack"])
    (root / "a.md").unlink()
    got = packs.drop_packed(root, p, only=lambda n: False)
    assert got == {"removed": [], "kept": [{"name": "a.md", "why": "gone"}, {"name": "empty", "why": "changed"}]}


@pytest.mark.skipif(os.name == "nt", reason="making a link needs rights on Windows")
def test_links_are_not_followed(root, tmp_path):
    out = tmp_path / "outside"
    out.mkdir()
    (out / "f").write_text("theirs", encoding="utf-8")
    (root / "link").symlink_to(out)
    (root / "one").symlink_to(out / "f")
    for name in ("link/f", "one", "sub"):
        with pytest.raises(ValueError):
            packs.pack(root, [name], tmp_path / "p.zip")
    (root / "sub2").mkdir()
    (root / "sub2" / "f").write_text("mine", encoding="utf-8")
    p = Path(packs.pack(root, ["sub2/f"], tmp_path / "p.zip")["pack"])
    (root / "sub2" / "f").unlink()
    (root / "sub2").rmdir()
    (root / "sub2").symlink_to(out)
    assert packs.restore(p, root)["kept"] == [{"name": "sub2/f", "why": "unsafe"}]
    assert packs.drop_packed(root, p)["kept"][0]["why"] == "changed"
    assert (out / "f").read_text(encoding="utf-8") == "theirs"


@pytest.mark.parametrize("at", ["check", "_place", "_sync_folder"])
def test_killed_midway_leaves_the_originals_and_no_half_pack(root, tmp_path, at):
    """A real process that stops dead (no `finally` runs) just before each step."""
    code = f"import os, sys; from pathlib import Path; from ccx import packs\npacks.{at} = lambda *a: os._exit(9)\n" \
           "packs.pack(Path(sys.argv[1]), ['a.md', 'sub/b.log'], Path(sys.argv[2]))"
    r = subprocess.run([sys.executable, "-c", code, str(root), str(tmp_path / "p.zip")], cwd=REPO, capture_output=True,
                       text=True)
    assert r.returncode == 9, r.stderr
    assert _tree(root) == FILES
    if at == "_sync_folder":
        packs.check(tmp_path / "p.zip")                         # named only when whole
    else:
        assert not (tmp_path / "p.zip").exists()
        assert len(list(tmp_path.glob("*.ccxtmp"))) == 1
    assert packs.sweep(tmp_path) == 0                           # not while it may belong to a running one
    assert packs.sweep(tmp_path, older_s=-1) == (0 if at == "_sync_folder" else 1)


def test_two_at_once_make_two_packs(root, tmp_path):
    code = "import sys; from pathlib import Path; from ccx import packs\n" \
           "print(packs.pack(Path(sys.argv[1]), ['a.md', 'sub/b.log'], Path(sys.argv[2]))['pack'])"
    ps = [subprocess.Popen([sys.executable, "-X", "utf8", "-c", code, str(root), str(tmp_path / "p.zip")], cwd=REPO,
                           stdout=subprocess.PIPE, text=True, encoding="utf-8") for _ in range(4)]
    made = {p.communicate()[0].strip() for p in ps}
    assert len(made) == 4
    for m in made:
        packs.check(Path(m))
