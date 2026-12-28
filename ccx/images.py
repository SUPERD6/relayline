"""Explicit, turn-local PNG inputs. Only the native Codex CLI opens the files for delivery."""
from __future__ import annotations

import base64
import fnmatch
import hashlib
import os
import re
import stat
import struct
import zlib
from dataclasses import dataclass
from itertools import islice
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


def _spaced(literal: str) -> str:
    return r"\s*".join(map(re.escape, literal))


_HEADERS = ("data:image", "iVBORw0K", r"\x89PNG", "\x89PNG")
_INLINE = re.compile("|".join(map(_spaced, _HEADERS)), re.I)
_OMITTED = "[image omitted]"
# In a reply with an image, a standalone or labelled continuation may be very short.
# Trailing punctuation is outside the Base64 alphabet, including between two pictures.
_CHUNK = re.compile(r"(?:^[ \t]*|:\s*)([A-Za-z0-9+/]+={0,2})(?=[^\w+/=]*$)|([A-Za-z0-9+/]{16,}={0,2})", re.M)
_PIECE = re.compile(r"[A-Za-z0-9+/=]+")
_WORD = re.compile(r"[A-Z]?[a-z]+(?:[A-Z][a-z]+)*")
# Permit a leading acronym only on a filename. A bare chunk can look just like one.
_FILENAME = re.compile(rf"[A-Z]+{_WORD.pattern}\.[a-zA-Z0-9]+\b")
_FILE_PATH = re.compile(r"(?<![\w./\\-])[\w./\\-]+\.[a-zA-Z0-9]+\b")
# The empty IEND chunk (length, type, CRC) has three possible Base64 alignments.
_IEND = b"\0\0\0\0IEND\xaeB\x60\x82"
_ENDS = tuple(base64.b64encode(b"\0" * n + _IEND).decode()[-16:] for n in range(3))
_TAILS = [end[-8:] for end in _ENDS]
_PNG_TAIL = re.compile("|".join(map(re.escape, _TAILS)))
_PNG_MARK = re.compile(
    rf"(?:(?i:{_spaced('data:image/png;base64,')})\s*)?(?P<head>{_spaced('iVBORw0KGgo')})"
    rf"|(?P<end>{'|'.join(map(_spaced, _TAILS))})|[^\sA-Za-z0-9+/]")
_B64_CHAR = re.compile(r"[A-Za-z0-9+/]")
_ALNUM = re.compile(r"[A-Za-z0-9]")
# Compare two Base64 blocks (the shortest tail checked above), ignoring whitespace.
# Look ahead so overlapping copies are found even inside a path or across a line wrap.
_WINDOW = re.compile(r"(?=([A-Za-z0-9+/=](?:\s*[A-Za-z0-9+/=]){7}))")


def _png_spans(value: str, pictures: set[str]):
    """Pair markers in one pass. A new header or punctuation ends an unfinished candidate."""
    start = None
    for mark in _PNG_MARK.finditer(value):
        if start and mark["end"]:
            encoded = value[start.start("head"):mark.end()]
            if re.search(r"\s", encoded):
                # Bound split's temporary list even for a wrap every single character.
                encoded = "".join("".join(encoded[i:i + 65536].split()) for i in range(0, len(encoded), 65536))
            if len(encoded) % 4 == 0 and encoded.endswith(_ENDS):
                pictures.add(encoded)
                yield start.start(), mark.end()
        start = mark if mark["head"] else None


def _omit_pictures(items: list[str], pictures: set[str]) -> list[str]:
    """An image may straddle entries. Retain nearby text for the split-header check."""
    spans = _png_spans("\n".join(items), pictures)
    span = next(spans, None)
    offset = 0
    for index, item in enumerate(items):
        if not span:
            break
        stop = offset + len(item)
        kept, pos = [], 0
        while span and span[0] < stop:
            kept.extend((item[pos:max(0, span[0] - offset)], _OMITTED))
            pos = span[1] - offset
            if span[1] > stop:
                break
            span = next(spans, None)
        if kept:
            kept.append(item[pos:])
            items[index] = "".join(kept)
        offset = stop + 1
    return items


def _safe_windows(text: dict[str, str], pictures: set[str]) -> set[str] | None:
    """Index the remaining text, not every offset of a multi-megabyte picture."""
    if not pictures:
        return None
    safe = set()
    # Consider short fields first so a long repeated payload cannot crowd out
    # the separate verdict, commands or paths.
    for match in (m for value in sorted(text.values(), key=len) for m in _WINDOW.finditer(value)):
        safe.add("".join(match[1].split()))
        # On oversized replies, treat unchecked fragments as possible copies.
        if len(safe) == 65536:
            break
    for picture in pictures:
        if len(safe) <= 64:
            safe = {piece for piece in safe if piece not in picture}
        else:
            for i in range(len(picture) - 7):
                safe.discard(picture[i:i + 8])
    return safe


def _copy_spans(value: str, safe: set[str] | None):
    """A match crossing whitespace may only redact whole words at either edge."""
    if safe is None:
        return
    for match in _WINDOW.finditer(value):
        parts = match[1].split()
        if "".join(parts) in safe:
            continue
        start, end = match.span(1)
        if len(parts) > 1:
            # The K of "OK" can complete a match with the next line. Leave it
            # in place. Overlapping windows still cover every full wrapped word.
            if start and _ALNUM.match(value, start - 1):
                start += len(parts[0])
                while value[start].isspace():
                    start += 1
            if _ALNUM.match(value, end):
                end -= len(parts[-1])
        if start < end:
            yield start, end


def without_data(value: str) -> str:
    """Only for a decoded string field. An inline image can span the entire remainder of that field."""
    hit = _INLINE.search(value)
    return value[:hit.start()] + _OMITTED if hit else value


def _header_edges(value: str) -> str:
    """Only the first and last few non-space characters can join a split header."""
    size = max(map(len, _HEADERS))

    def edge(chars):
        return "".join(islice((c for c in chars if not c.isspace()), size))

    head = edge(value)
    if len(head) == size:
        head += edge(reversed(value))[::-1]
    return head.lower()


def _header_offsets(text: dict[str, str]) -> dict[str, int]:
    """Find headers inside fields and across their boundaries, independent of JSON key order."""
    offsets = {k: m.start() for k, v in text.items() if (m := _INLINE.search(v))}
    compact = {k: piece for k, v in text.items() if (piece := _header_edges(v))}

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


def _possible_tail(value: str) -> int:
    """Only an unfinished picture needs conservative checks for unknown continuations."""
    end = len(value)
    # Preserve offsets. An omitted picture is a boundary. Slashes separate components
    # in complete paths only, so an encoded component still gets checked.
    scan = value.replace(_OMITTED, "\n" * len(_OMITTED))
    scan = _FILE_PATH.sub(lambda m: m[0].replace("/", "\\"), scan)
    # A short tail can look like a filename in a command, even after splitting a path.
    if tail := _PNG_TAIL.search(scan):
        end = tail.start()
        while end and _B64_CHAR.fullmatch(scan[end - 1]):
            end -= 1
    # A middle fragment may be wrapped below the single-token threshold. Count
    # adjacent encoded pieces across any whitespace, including one-character wraps.
    previous = start = size = 0
    for piece in _PIECE.finditer(scan):
        if size and not scan[previous:piece.start()].isspace():
            size = 0
        if len(piece[0]) > 1 and (_WORD.fullmatch(piece[0]) or _FILENAME.match(scan, piece.start())):
            size = 0
            continue
        if not size:
            start = piece.start()
        elif size + len(piece[0]) >= 8:
            end = min(start, end)
            break
        previous = piece.end()
        size += len(piece[0])
    for match in _CHUNK.finditer(scan):
        chunk = match[1] or match[2]
        if not (_WORD.fullmatch(chunk) or _FILENAME.match(scan, match.start())):
            return min(match.start(), end)
    return end


def reply_text(result: dict) -> dict:
    """Filter a decoded reply as a unit. An image tail can sort before its header."""
    pictures = set()
    fields = {}
    for key, value in result.items():
        if key in ("summary", "verification", "next_step") and isinstance(value, str):
            fields[key] = _omit_pictures([value], pictures)[0]
        elif key in ("commands_run", "files_changed", "open_questions") and isinstance(value, list):
            fields[key] = _omit_pictures([v for v in value if isinstance(v, str)], pictures)
    # Adjacent commands or paths are separate units when deciding what to keep.
    text = {k: v if isinstance(v, str) else "\n".join(v) for k, v in fields.items()}
    offsets = _header_offsets(text)
    if offsets or pictures:
        for key, end in offsets.items():
            text[key] = text[key][:end]
        safe_windows = _safe_windows(text, pictures)
        for key, value in fields.items():
            spans = _copy_spans(text[key], safe_windows)
            span = next(spans, None)
            if isinstance(value, str):
                cut = _possible_tail(text[key]) if offsets else len(text[key])
                if span:
                    cut = min(cut, span[0])
                if cut < len(value):
                    fields[key] = value[:cut] + _OMITTED
            else:
                # Never present part of a path, command or question as a complete one.
                kept = []
                start = 0
                for item in value:
                    stop = start + len(item)
                    if stop > len(text[key]):
                        kept.append(_OMITTED)
                        break
                    while span and span[1] <= start:
                        span = next(spans, None)
                    safe = (_OMITTED not in item and (not span or stop <= span[0])
                            and (not offsets or _possible_tail(item) == len(item)))
                    kept.append(item if safe else _OMITTED)
                    start = stop + 1
                fields[key] = kept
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
