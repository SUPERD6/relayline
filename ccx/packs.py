"""One file that holds others, and gives them back: a zip with a list of what is in it (docs/tidy.md).

It knows a root folder and names under it, nothing of what they are. `pack` leaves the originals where they are;
`drop_packed` removes those still equal to their packed copy, once the pack is on disk under its final name. `restore`
never writes over a file. A pack is readable by its owner only, like the most private file that may be in it.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
import uuid
import zipfile
from pathlib import Path, PurePosixPath
from typing import Callable

from . import gitpaths
from .jsonfile import utc_now

SCHEMA = "ccx.pack.v1"
LIST = "ccx-pack.json"
_FILES = "files/"
_CHUNK = 1 << 20
_LIST_MAX = 64 << 20            # a list longer than this is not one of ours
_GIT = (".git", "git~1")        # the second is its short name on Windows
_IGNORED = re.compile("[\u200c-\u200f\u202a-\u202e\u206a-\u206f\ufeff]")        # what macOS leaves out of a name
_TMP = re.compile(r"\.[0-9a-f]{32}\.ccxtmp")


class BadPack(ValueError):
    """The pack cannot be read whole, or holds something else than its list says. Nothing was removed or written."""


def packable(name: str) -> bool:
    """A name that stays under the root on every system: `a/b.txt`, not `/a`, `../a`, `C:a`, `a\\b` or `a:stream`;
    nor one no zip can hold (bytes that are no text, as Linux allows), nor anything in a `.git`, whose settings name
    programs that git runs."""
    parts = name.split("/")
    if any(0xD800 <= ord(c) <= 0xDFFF for c in name) or any(_IGNORED.sub("", p).casefold() in _GIT for p in parts):
        return False
    return bool(name) and not any(p in ("", ".", "..") or p != p.rstrip(". ") for p in parts) \
        and not re.search(r'[\x00-\x1f\\:*?"<>|]', name)


def _copy(src, out=None, limit: int | None = None) -> tuple[int, str]:
    """(bytes, sha256) of what `src` gives, written to `out`. Stops one chunk past `limit`: the caller sees too many."""
    size, sha = 0, hashlib.sha256()
    while block := src.read(_CHUNK):
        size += len(block)
        sha.update(block)
        if out is not None:
            out.write(block)
        if limit is not None and size > limit:
            break
    return size, sha.hexdigest()


def _private(path: Path):
    """A new file only its owner can read (on Windows: whoever may read the folder, as for the originals)."""
    return os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0), 0o600), "wb")


def _tmp_beside(path: Path) -> Path:
    return path.with_name(f".{uuid.uuid4().hex}.ccxtmp")      # short: a long name must not grow past the limit


def _place(tmp: Path, dest: Path) -> bool:
    """Give `tmp` its final name. False, and `tmp` left there: the name is taken."""
    try:
        os.link(tmp, dest)                      # refuses a name that is taken, on every system, in one step
    except FileExistsError:
        return False
    except OSError:                             # a disk without hard links (exFAT, some network folders)
        if os.path.lexists(dest):
            return False
        try:
            os.rename(tmp, dest)                # Windows refuses a taken name here too; POSIX has only the look above
        except FileExistsError:
            return False
        return True
    _drop(tmp)
    return True


def _drop(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass                                    # `sweep` gets it later


def pack(root: Path, names: list[str], dest: Path, *, about: dict | None = None) -> dict:
    """Put `names` (relative to `root`, `/` between folders) into a new pack at `dest`, `-2`, `-3` ... added to the name
    when it is taken. Returns its list with `pack` (the path) and `bytes`. Written beside `dest` under another name, read
    back and compared, then named: a run cut off anywhere leaves the originals and no half pack under the final name.
    A name that is no plain file under `root`, or changes while it is read, raises; the originals are never touched."""
    if len({n.casefold() for n in names}) != len(names):
        raise ValueError("a name is given twice (or two that differ in capitals only)")
    if not names:
        raise ValueError("nothing to pack")
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = _tmp_beside(dest)
    rows = []
    try:
        with _private(tmp) as raw:
            with zipfile.ZipFile(raw, "w", zipfile.ZIP_DEFLATED) as z:
                for name in names:
                    src = root / name
                    if not packable(name) or not gitpaths._path_stays_inside(src, root) or not src.is_file():
                        raise ValueError(f"not a plain file under {root}: {name!r}")
                    with src.open("rb") as f, z.open(_entry(name), "w", force_zip64=True) as out:
                        st = os.fstat(f.fileno())
                        size, sha = _copy(f, out)
                    if size != st.st_size:
                        raise OSError(f"changed while it was read: {name}")
                    rows.append({"name": name, "size": size, "sha256": sha, "mtime_ns": st.st_mtime_ns,
                                 "mode": st.st_mode & 0o777})
                made = {"schema": SCHEMA, "made_at": utc_now(), "about": about or {}, "files": rows}
                z.writestr(_entry(LIST, inside=""), json.dumps(made, ensure_ascii=False, indent=1).encode("utf-8"))
            raw.flush()
            os.fsync(raw.fileno())
        if check(tmp) != made:
            raise BadPack("the pack does not read back as it was written")
        final, n = dest, 2
        while not _place(tmp, final):
            final = dest.with_name(f"{dest.stem}-{n}{dest.suffix}")
            n += 1
        _sync_folder(final.parent)
    except BaseException:
        _drop(tmp)
        raise
    return {**made, "pack": str(final), "bytes": final.stat().st_size}


def _entry(name: str, inside: str = _FILES) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(inside + name, time.localtime()[:6])
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = 0o600 << 16
    return info


def _sync_folder(folder: Path) -> None:
    """The new name itself on disk, before anyone removes an original (POSIX; Windows has no such call)."""
    if os.name == "nt":
        return
    try:
        fd = os.open(folder, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass


def _read_list(z: zipfile.ZipFile) -> dict:
    info = z.getinfo(LIST)
    if info.file_size > _LIST_MAX:
        raise BadPack("its list is too long")
    made = json.loads(z.read(info).decode("utf-8"))
    rows = made.get("files") if isinstance(made, dict) and made.get("schema") == SCHEMA else None
    if not isinstance(rows, list):
        raise BadPack("not a pack of ccx, or of a newer one")
    seen = set()
    for r in rows:
        if not (isinstance(r, dict) and isinstance(r.get("name"), str) and packable(r["name"])
                and all(type(r.get(k)) is int and low <= r[k] < 2 ** 63          # (a date before 1970 is below 0)
                        for k, low in (("size", 0), ("mode", 0), ("mtime_ns", -2 ** 63)))
                and isinstance(r.get("sha256"), str)) or r["name"].casefold() in seen:
            raise BadPack("its list has an entry that cannot be right")
        seen.add(r["name"].casefold())
    if sorted(i.filename for i in z.infolist()) != sorted([LIST, *(_FILES + r["name"] for r in rows)]):
        raise BadPack("it holds other files than its list says")
    if any(i.compress_type != zipfile.ZIP_DEFLATED for i in z.infolist()):
        raise BadPack("it is packed in a way ccx does not write")
    return made


_UNREADABLE = (zipfile.BadZipFile, zipfile.LargeZipFile, KeyError, ValueError, EOFError, NotImplementedError,
               RuntimeError, RecursionError)


def _wrap(path: Path, e: Exception) -> BadPack:
    return BadPack(f"{path.name}: {e or type(e).__name__}")


def listing(path: Path) -> dict:
    """The list of a pack: {schema, made_at, about, files: [{name, size, sha256, mtime_ns, mode}]}, without reading the
    files in it. BadPack when it is no pack; OSError when it cannot be opened."""
    import zlib
    try:
        with zipfile.ZipFile(path) as z:
            return _read_list(z)
    except (*_UNREADABLE, zlib.error) as e:
        raise _wrap(path, e) from None


def check(path: Path) -> dict:
    """`listing`, with every file in the pack read and compared with it."""
    import zlib
    try:
        with zipfile.ZipFile(path) as z:
            made = _read_list(z)
            for r in made["files"]:
                with z.open(_FILES + r["name"]) as f:
                    if _copy(f, limit=r["size"]) != (r["size"], r["sha256"]):
                        raise BadPack(f"{r['name']} is damaged")
            return made
    except (*_UNREADABLE, zlib.error) as e:
        raise _wrap(path, e) from None


def _same(path: Path, row: dict) -> bool:
    if gitpaths._is_link_or_reparse(path) or not path.is_file() or path.stat().st_size != row["size"]:
        return False
    with path.open("rb") as f:
        return _copy(f, limit=row["size"]) == (row["size"], row["sha256"])


def drop_packed(root: Path, path: Path, only: Callable[[str], bool] | None = None) -> dict:
    """Remove the originals of the pack at `path` that are still equal to their packed copy, after reading the pack
    whole. `only`: asked about each name right before. {"removed": [names], "kept": [{name, why}]}: `changed` (or `only`
    said no), `in_use` or `gone`."""
    removed, kept = [], []
    for r in check(path)["files"]:
        f = root / r["name"]
        try:
            if not os.path.lexists(f):          # first: a caller that sees `gone` keeps the pack, now the only copy
                why = "gone"
            elif only is not None and not only(r["name"]):
                why = "changed"
            elif not gitpaths._path_stays_inside(f, root) or not _same(f, r):
                why = "changed"
            else:
                f.unlink()
                removed.append(r["name"])
                continue
        except OSError:
            why = "in_use"
        kept.append({"name": r["name"], "why": why})
    return {"removed": removed, "kept": kept}


def restore(path: Path, root: Path, names: list[str] | None = None, *, keep_times: bool = True) -> dict:
    """Write the files of a pack (all, or `names`) back under `root`; the pack stays. Never over a file that is there.
    {"restored": [names], "there": [names, same content], "kept": [{name, why}]}: `different` (another file has that
    name), `unsafe` (its folder is a link or leads out of `root`), `failed` with `error`. The pack is read whole first."""
    rows = check(path)["files"]
    if names is not None:
        if missing := sorted(set(names) - {r["name"] for r in rows}):
            raise ValueError(f"not in {path.name}: {', '.join(missing[:5])}")
        rows = [r for r in rows if r["name"] in set(names)]
    out: dict = {"restored": [], "there": [], "kept": []}
    with zipfile.ZipFile(path) as z:
        for r in rows:
            name, f = r["name"], root / PurePosixPath(r["name"])
            try:
                if not gitpaths._path_stays_inside(f, root):
                    out["kept"].append({"name": name, "why": "unsafe"})
                elif _write_back(z, r, f, keep_times):
                    out["restored"].append(name)
                elif _same(f, r):
                    out["there"].append(name)
                else:
                    out["kept"].append({"name": name, "why": "different"})
            except (OSError, OverflowError, *_UNREADABLE) as e:
                out["kept"].append({"name": name, "why": "failed", "error": str(e) or type(e).__name__})
    return out


def _write_back(z: zipfile.ZipFile, r: dict, f: Path, keep_times: bool) -> bool:
    if os.path.lexists(f):
        return False
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = _tmp_beside(f)
    try:
        with z.open(_FILES + r["name"]) as src, _private(tmp) as dst:
            if _copy(src, dst, limit=r["size"]) != (r["size"], r["sha256"]):
                raise BadPack("changed since it was checked")
            dst.flush()
            os.fsync(dst.fileno())
        if os.name != "nt":
            os.chmod(tmp, r["mode"] & 0o666)        # what is given back is text: nothing out of a pack may be run
        if keep_times:
            os.utime(tmp, ns=(r["mtime_ns"], r["mtime_ns"]))
        return _place(tmp, f)
    finally:
        _drop(tmp)


def sweep(folder: Path, older_s: float = 86400.0) -> int:
    """Remove the temporary files a run of this module left in `folder` when it was cut off. How many."""
    n = 0
    try:
        entries = list(folder.iterdir())
    except OSError:
        return 0
    for f in entries:
        try:
            if _TMP.fullmatch(f.name) and not gitpaths._is_link_or_reparse(f) and f.is_file() \
                    and time.time() - f.stat().st_mtime > older_s:
                f.unlink()
                n += 1
        except OSError:
            continue
    return n
