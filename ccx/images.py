"""Explicit, turn-local PNG inputs. Only the native Codex CLI opens the files for delivery."""
from __future__ import annotations

import base64
import fnmatch
import hashlib
import os
import re
import stat
import string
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
NO_CHECK = ("--image cannot be combined with --check, including an inherited check. Check logs could contain the "
            "image. Start a separate image run and run the acceptance command separately")
HELP = ("experimental: attach a PNG within the run folder to Codex only (repeat up to 4, 5 MiB each). "
        "Foreground, no handoff or --check. Write runs require --review off")


def native_target(agent: object) -> bool:
    """The direct CLI whose --image, resume, thread IDs and event decoder form one protocol."""
    return agent == "codex"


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


def _switched_tools(record: dict) -> bool:
    """Quota and takeover name agents, capacity recovery names agent:model:effort rungs."""
    moves = [record.get("quota_fallback"), record.get("takeover")]
    recovery = record.get("capacity_recovery")
    if isinstance(recovery, list):
        moves.extend(recovery)
    for move in moves:
        if not isinstance(move, dict) or not move.get("to"):
            continue  # no other tool took over
        if str(move.get("from")).partition(":")[0] != str(move["to"]).partition(":")[0]:
            return True
    return False


def check_context(record: dict) -> None:
    """Both the previous session and the effective request must be direct, non-review work."""
    # On CLI arguments and the resolved request, check is the command. On a
    # saved run, check is a result, not an instruction to execute it again.
    if isinstance(record.get("check"), str):
        raise ValueError(NO_CHECK)
    route = record.get("route") or {}
    if (record.get("went_on_from") or record.get("went_on") or record.get("proposal") or _switched_tools(record)
            or isinstance(route, dict) and (route.get("carried_on") or route.get("proposal"))):
        raise ValueError("--image cannot continue a handoff, automatic restart or proposal. Start a direct ccx run --to codex")
    if (not isinstance(route, dict) or route.get("role") or record.get("role") or record.get("seat")
            or str(record.get("label") or "").startswith(("seat:", "review:"))
            or record.get("caller") in ("ccx-review", "ccx-test-review")
            or record.get("review_round") or record.get("review_of")):
        raise ValueError("--image cannot be used with a role, seat or review task. Start a direct ccx run --to codex")


def _spaced(literal: str) -> str:
    return r"\s*".join(map(re.escape, literal))


_PNG = b"\x89PNG\r\n\x1a\n"
# Each position has alternative spellings, none a prefix of another. Keep
# choices local to a byte rather than generating every possible whole dump.
_Header = tuple[tuple[str, ...], ...]
_SEPARATORS = "".join(c for c in string.punctuation if c not in "\\$%") + "，；：、"


def _byte_header(spec: str, *prefixes: str) -> tuple[_Header, str]:
    """Short alternatives for field edges and a compact regex for scanning long strings in place."""
    # Neither prefixes nor digits consume separators. Skip gaps once, even
    # on a mismatch after a very long run of spaces.
    gap = rf"[\s{re.escape(_SEPARATORS)}]*+"
    prefix = "|".join(gap.join(map(re.escape, p)) for p in prefixes)
    lead = f"(?:(?:{prefix}){gap})?" if prefix else ""
    tokens, patterns = [], []
    for byte in _PNG:
        digits = format(byte, spec)
        padding = 4 - len(digits)  # from unpadded up to a four-digit escape
        tokens.append(tuple(p + "0" * n + digits for p in ("", *prefixes) for n in range(padding + 1)))
        patterns.append(lead + rf"(?:0{gap}){{0,{padding}}}+" + gap.join(digits))
    return tuple(tokens), gap.join(patterns)


_TEXT = ("data:image", base64.b64encode(_PNG[:6]).decode().lower(), r"\x89png", "\x89png")
_DUMPS = (_byte_header("d"), _byte_header("x", "0x", r"\x", r"\u", "$", "%"))
_INLINE = re.compile("|".join([*map(_spaced, _TEXT), *(pattern for _, pattern in _DUMPS)]), re.I)
_OMITTED = "[image omitted]"
# For an unfinished image only, require every token to look like prose or a path.
_TOKEN = re.compile(r"[A-Za-z0-9+/=\\._-]+")
_WORD = re.compile(r"[A-Z]?[a-z]{2,}(?:[A-Z][a-z]{2,})*|-[a-z]")
_PATH_PART = re.compile(r"[A-Z]*[a-z]+(?:[A-Z][a-z]+)*(?:V\d+)?|[A-Z]{2,7}|v\d+")
# The empty IEND chunk (length, type, CRC) has three possible Base64 alignments.
_IEND = b"\0\0\0\0IEND\xaeB\x60\x82"
_ENDS = tuple(base64.b64encode(b"\0" * n + _IEND).decode()[-16:] for n in range(3))
_TAILS = [end[-8:] for end in _ENDS]
_PNG_TAIL = re.compile("|".join(map(re.escape, _TAILS)))
_PNG_MARK = re.compile(
    rf"(?:(?i:{_spaced('data:image/png;base64,')})\s*)?(?P<head>{_spaced('iVBORw0KGgo')})"
    rf"|(?P<end>{'|'.join(map(_spaced, _TAILS))})|[^\sA-Za-z0-9+/]")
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


def _header_edges(value: str, size: int, separators: str) -> str:
    """Only the first and last few significant characters can join a split header."""
    def edge(chars):
        return "".join(islice((c for c in chars if not c.isspace() and c not in separators), size))

    head = edge(value)
    if len(head) == size:
        head += edge(reversed(value))[::-1]
    return head.lower()


def _header_offsets(text: dict[str, str]) -> dict[str, int]:
    """Find headers inside fields and across their boundaries, independent of JSON key order."""
    offsets = {k: m.start() for k, v in text.items() if (m := _INLINE.search(v))}
    if len(text) > 1:
        _split_header(text, offsets, (_TEXT,), "")
        for header, _ in _DUMPS:
            _split_header(text, offsets, header, _SEPARATORS)
    return offsets


def _remainder(header: _Header, piece: str) -> _Header | None:
    """None for a mismatch, () for a complete header, otherwise what still needs matching."""
    for index, forms in enumerate(header):
        if not piece:
            return header[index:]
        for word in forms:
            if piece.startswith(word):
                piece = piece[len(word):]
                break
        else:
            # A field can end inside a byte, including in its prefix.
            partial = tuple(word[len(piece):] for word in forms if word.startswith(piece))
            return (partial, *header[index + 1:]) if partial else None
    return ()


def _split_header(text: dict[str, str], offsets: dict[str, int], header: _Header, separators: str) -> None:
    size = sum(max(map(len, forms)) for forms in header)
    compact = {k: piece for k, v in text.items() if (piece := _header_edges(v, size, separators))}

    # Only six possible fields. Follow matching prefixes of the short header, never shuffle whole replies.
    def continuations(rest, keys):
        for key in keys:
            more = _remainder(rest, compact[key])
            if more == ():
                yield (key,)
            elif more:
                for tail in continuations(more, keys - {key}):
                    yield (key, *tail)

    for key, piece in compact.items():
        longest = 0
        for n in range(1, min(size, len(piece) + 1)):
            rest = _remainder(header, piece[-n:])
            if not rest:
                continue
            for others in continuations(rest, compact.keys() - {key}):
                longest = n
                offsets.update(dict.fromkeys(others, 0))
        # Several suffixes (89, 089, 0x089) can match. Walk back over
        # potentially long separators only once, to the earliest start.
        if longest and offsets.get(key) != 0:
            start = len(text[key])
            for _ in range(longest):
                start -= 1
                while text[key][start].isspace() or text[key][start] in separators:
                    start -= 1
            offsets[key] = min(start, offsets.get(key, start))


def _plain_text(value: str) -> bool:
    """Unknown continuations can be short and have arbitrary prefixes. Keep or omit a whole field/item."""
    if _PNG_TAIL.search(value):
        return False
    for match in _TOKEN.finditer(value):
        # Bound the path split even for a very large, unbroken payload.
        if match.end() - match.start() > 512:
            return False
        token = match[0].rstrip(".")
        if not token or token == "--" or _WORD.fullmatch(token):
            continue
        # File names can have acronyms and versions. Check each component separately.
        if "." not in token or not all(_PATH_PART.fullmatch(part)
                                       for part in re.split(r"[/\\._-]", token.lstrip("/\\"))):
            return False
    return True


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
                cut = 0 if offsets and not _plain_text(text[key]) else len(text[key])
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
                            and (not offsets or _plain_text(item)))
                    kept.append(item if safe else _OMITTED)
                    start = stop + 1
                fields[key] = kept
    # delegate.run treats these blocked replies as a stop. Redacting the
    # summary must not cause an escalation or another send of the files.
    if result.get("status") == "blocked" and fields.get("summary") == _OMITTED:
        summary = result["summary"].lstrip()
        for marker in ("NEEDS_WRITE", "SPLIT"):
            if summary[:len(marker)].upper() == marker:
                fields["summary"] = marker + ": " + _OMITTED
                break
    return fields


@dataclass(frozen=True)
class Image:
    path: Path
    digest: bytes
    identity: tuple[int, int] | str


def _png(raw: bytes) -> bool:
    """Check the container, dimensions and bounded scanline stream of a non-interlaced PNG.
    Pixel decoding belongs to the receiving tool."""
    if not raw.startswith(_PNG) or raw[8:16] != b"\0\0\0\rIHDR" or len(raw) < 33:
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
    if not native_target(agent):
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
