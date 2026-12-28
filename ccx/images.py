"""Explicit, turn-local PNG inputs. Only the native Codex CLI opens the files for delivery."""
from __future__ import annotations

import fnmatch
import hashlib
import os
import re
import stat
import struct
import zlib
from dataclasses import dataclass
from pathlib import Path

from .gitpaths import path_stays_inside

MAX_COUNT = 4
MAX_BYTES = 5 * 1024 * 1024
ONLY_CODEX = "--image requires a direct Codex run (--to codex) or an existing Codex session, without a provider"
STAYS = "--image is for this Codex session only, no fallback or handoff"
FOLLOW_UP = "this run used --image. To continue, use ccx resume with explicit --image files for this turn"
HELP = ("experimental: attach a PNG within the run folder to Codex only (repeat up to 4, 5 MiB each). "
        "Foreground, no handoff. Write runs require --review off")


def attached(record: dict) -> bool:
    """A full run or its ledger entry. Neither authorizes replay of any file."""
    return bool(record.get("images") or record.get("image_count"))


def _write(record: dict) -> bool:
    return record.get("mode") == "write" or record.get("kind") == "needs_write"


def command(record: dict, *, fixed: bool = False, force_images: bool = False) -> str:
    """A foreground template only. Never carry file names over, even within the same session."""
    start = f"ccx resume {record.get('run_id') or 'RUN_ID'}"
    if not (force_images or attached(record)):
        return start + (" --env-fixed" if fixed else "")
    if not record.get("session_id") or record.get("kind") == "needs_write":
        start = "ccx run --to codex --mode " + ("write" if _write(record) else "read")
        fixed = False         # only resume accepts --env-fixed
    return start + " --image FILE" + (" --review off" if _write(record) else "") + (" --env-fixed" if fixed else "")


def manual(record: dict) -> str:
    again = "resume manually" if record.get("session_id") else "no saved session, start a new run"
    if record.get("kind") == "needs_write":
        again = "if you approve edits, start a new write run"
    review = " and arrange a separate review" if _write(record) else ""
    how = command(record, fixed=record.get("kind") == "env", force_images=True)
    return (f"{again} in the foreground. Reselect the files for this turn{review}. "
            f"In the original folder use `{how}` and supply the task")


def check_context(record: dict) -> None:
    """Both the previous session and the effective request must be direct, non-review work."""
    route = record.get("route") or {}
    if (record.get("went_on_from") or record.get("went_on") or record.get("proposal")
            or isinstance(route, dict) and (route.get("carried_on") or route.get("proposal"))):
        raise ValueError("--image cannot continue a handoff, automatic restart or proposal. Start a direct ccx run --to codex")
    if (not isinstance(route, dict) or route.get("role") or record.get("role") or record.get("seat")
            or str(record.get("label") or "").startswith(("seat:", "review:"))
            or record.get("caller") in ("ccx-review", "ccx-test-review")
            or record.get("review_round") or record.get("review_of")):
        raise ValueError("--image cannot be used with a role, seat or review task. Start a direct ccx run --to codex")


_HEADERS = ("data:image", "iVBORw0K", r"\x89PNG", "\x89PNG")
_INLINE = re.compile("|".join(r"\s*".join(map(re.escape, header)) for header in _HEADERS), re.I)
_CHUNK = re.compile(r"[A-Za-z0-9+/]{16,}|(?:^[ \t]*|:\s*)[A-Za-z0-9+/]+={0,2}\s*$", re.M)
_FILE_PATH = re.compile(r"(?:(?:[A-Za-z]:)?[\\/])?(?:[\w.-]+[\\/])*[\w.-]+\.[A-Za-z0-9]+")


def without_data(value: str) -> str:
    """Only for a decoded string field. An inline image can span the entire remainder of that field."""
    hit = _INLINE.search(value)
    return value[:hit.start()] + "[image omitted]" if hit else value


def _header_offsets(text: dict[str, str]) -> dict[str, int]:
    """Find headers inside fields and across their boundaries, independent of JSON key order."""
    offsets = {k: m.start() for k, v in text.items() if (m := _INLINE.search(v))}
    compact = {k: re.sub(r"\s+", "", v).lower() for k, v in text.items() if v.strip()}

    # Only six possible fields. Follow matching prefixes of the short header, never shuffle whole replies.
    def continuations(rest, keys):
        for key in keys:
            piece = compact[key]
            if piece.startswith(rest):
                yield (key,)
            elif rest.startswith(piece):
                for tail in continuations(rest[len(piece):], keys - {key}):
                    yield (key, *tail)

    for header in map(str.lower, _HEADERS):
        for n in range(1, len(header)):
            for key, piece in compact.items():
                if not piece.endswith(header[:n]):
                    continue
                for others in continuations(header[n:], compact.keys() - {key}):
                    start = len(text[key])
                    for _ in range(n):
                        start -= 1
                        while text[key][start].isspace():
                            start -= 1
                    offsets[key] = min(start, offsets.get(key, start))
                    offsets.update(dict.fromkeys(others, 0))
    return offsets


def reply_text(result: dict) -> dict:
    """Filter a decoded reply as a unit. An image tail can sort before its header."""
    fields = {}
    for key, value in result.items():
        if key in ("summary", "verification", "next_step") and isinstance(value, str):
            fields[key] = value
        elif key in ("commands_run", "files_changed", "open_questions") and isinstance(value, list):
            fields[key] = [v for v in value if isinstance(v, str)]
    text = {k: v if isinstance(v, str) else "".join(v) for k, v in fields.items()}
    if offsets := _header_offsets(text):
        for key, value in fields.items():
            # A field can finish one image before starting another. Scan the prefix, even
            # for a short final token immediately before the next header.
            cut = offsets.get(key, len(text[key]))
            if chunk := _CHUNK.search(text[key], 0, cut):
                cut = chunk.start()
            if cut == len(text[key]):
                continue
            if isinstance(value, str):
                fields[key] = value[:cut] + "[image omitted]"
            elif key == "files_changed" and key not in offsets:
                # '/' is also Base64. Only treat it as a separator in a complete path with a
                # suffix, and still check each component. A split or inline header always wins.
                fields[key] = [
                    path if _FILE_PATH.fullmatch(path) and not _CHUNK.search(path.replace("/", "\\"))
                    else "[image omitted]" for path in value
                ]
            else:
                # Never present part of a path, command or question as a complete one.
                fields[key] = ["[image omitted]"]
    return fields


@dataclass(frozen=True)
class Image:
    path: Path
    digest: bytes
    identity: tuple[int, int] | str


def _png(raw: bytes) -> bool:
    """Check the container, dimensions and bounded scanline stream of a non-interlaced PNG.
    Pixel decoding belongs to the receiving tool."""
    if not raw.startswith(b"\x89PNG\r\n\x1a\n") or raw[8:16] != b"\0\0\0\rIHDR" or len(raw) < 33:
        return False
    width, height, bits, color, compression, filtering, interlace = struct.unpack(">IIBBBBB", raw[16:29])
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(color)
    if (not channels or not 0 < width * height <= 16_000_000 or max(width, height) > 16384
            or compression or filtering or interlace or bits not in (1, 2, 4, 8, 16)
            or bits < 8 and color not in (0, 3) or bits == 16 and color == 3):
        return False
    stride = 1 + (width * channels * bits + 7) // 8
    data = bytearray()
    pos, palette = 8, False
    while pos + 12 <= len(raw):
        size, kind = struct.unpack_from(">I4s", raw, pos)
        end = pos + 8 + size
        if end + 4 > len(raw) or zlib.crc32(raw[pos + 4:end]) != struct.unpack_from(">I", raw, end)[0]:
            return False
        if kind == b"IDAT":
            data.extend(raw[pos + 8:end])
        elif kind == b"PLTE":
            palette = True
        elif kind == b"IEND":
            if size or end + 4 != len(raw) or (color == 3 and not palette):
                return False
            stream = zlib.decompressobj()
            try:
                rows = stream.decompress(data, stride * height + 1)
            except zlib.error:
                return False
            return (stream.eof and not stream.unused_data and len(rows) == stride * height
                    and max(rows[::stride]) <= 4)
        elif pos != 8 and not kind[0] & 32:     # another header or an unknown critical chunk
            return False
        pos = end + 4
    return False


def _one(root: Path, name: str, number: int, protected: list[str], previous: Image | None = None) -> Image:
    label = f"--image #{number}"
    path = root / name
    # Reject UNC/device paths and alternate streams before looking up the file. Some Codex versions split on commas.
    if (path.drive.startswith("\\\\") or ":" in path.as_posix()[len(path.drive):]
            or "," in str(path) or any(ord(c) < 32 for c in str(path))
            or any(part.casefold() in ("..", ".git", ".ccx") for part in path.parts)
            or not path_stays_inside(path, root)):
        raise ValueError(f"{label} must be inside the run folder, without links, .., .git, .ccx or commas")
    if path.suffix.lower() != ".png":
        raise ValueError(f"{label} must be a .png file")
    try:
        # The launcher denies both a target and its descendants. Check lexical and filesystem spellings
        # (including Windows short names) here, before any open, digest or PNG inspection.
        canonical = path.resolve(strict=True)
        if protected and any(fnmatch.fnmatch(candidate.as_posix(), pattern)
                             for alias in (path, canonical) for candidate in (alias, *alias.parents)
                             for pattern in protected):
            raise ValueError(f"{label} is in a protected location and cannot be attached")
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError(f"{label} must be a regular file without links")
        if not 0 < info.st_size <= MAX_BYTES:
            raise ValueError(f"{label} must be nonempty and at most 5 MiB")
        with path.open("rb") as f:
            if not os.path.samestat(info, os.fstat(f.fileno())):
                raise ValueError(f"{label} changed while opening")
            raw = f.read(MAX_BYTES + 1)
    except OSError as e:
        raise ValueError(f"{label} cannot be read ({e.strerror or type(e).__name__})") from e
    identity = (info.st_dev, info.st_ino) if info.st_ino else os.path.normcase(str(canonical))
    item = Image(path, hashlib.sha256(raw).digest(), identity)
    if len(raw) != info.st_size or previous and item != previous:
        raise ValueError(f"{label} changed since it was checked. Check the file and request it again")
    if not previous and not _png(raw):
        raise ValueError(f"{label} needs a valid non-interlaced PNG (up to 16 megapixels, 16384 per side)")
    return item


def check(root: Path, names: list[str], *, protected: list[str] | None = None) -> tuple[Image, ...]:
    if len(names) > MAX_COUNT:
        raise ValueError("--image accepts at most 4 files")
    if root.drive.startswith("\\\\"):
        raise ValueError("--image requires a local run folder")
    root = root.resolve(strict=True)
    return tuple(_one(root, name, i, protected or []) for i, name in enumerate(names, 1))


def check_review(mode: str | None, review: str | None, reviewer: str | None) -> None:
    if reviewer or review == "on" or mode == "write" and review != "off":
        raise ValueError("--image cannot go to a separate review session. Use read mode or, for writes, "
                         "explicitly choose --review off and arrange review separately")


def summary(count: int, *, rejected: bool = False) -> dict:
    return {"image_input": {"count": count, "channel": "codex --image", "scope": STAYS,
                            "status": "rejected" if rejected else "requested"}} if count else {}


def before_launch(files: tuple[Image, ...], cwd: Path, agent: str, session: str | None,
                  record: dict, *, protected: list[str] | None = None) -> str | None:
    """A check or an earlier attempt can change a file. Never send a replacement or start a different session."""
    if agent != "codex":
        return ONLY_CODEX
    if record["attempts"] and (not session or session != record.get("session_id")):
        return "--image cannot be sent to a new session on retry. Start a new run explicitly"
    try:
        for i, item in enumerate(files, 1):
            _one(cwd, str(item.path), i, protected or [], item)
    except ValueError as e:
        return str(e)
    return None


def refuse_plan(*items: object) -> None:
    if any(isinstance(t, dict) and ("images" in t or "image" in t) for t in items):
        raise ValueError("queue and batch plans do not support image inputs. Use ccx run --to codex --image FILE")
