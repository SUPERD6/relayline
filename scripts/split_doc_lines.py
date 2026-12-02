#!/usr/bin/env python3
"""One-off helper for #781: split over-long Markdown lines into one sentence per line.

Only layout changes. Every word, punctuation mark and their order stay the same: a break replaces the single
space after an English sentence end (or sits right after a Chinese "。" / "；"), and a continuation line is indented
to the list item's text column, so Markdown still renders one paragraph.

Rules
- Only lines longer than --min-len (default 600) are touched. Table rows (start with "|"), headings and fenced
  code are left alone: a table row cannot span lines.
- English: break after "." or ";" (plus any closing "**", ")", quote) followed by a space. A "." is a sentence end
  only if the next word does not start with a lowercase letter (so "e.g. the", "i.e. a" stay on one line).
- Chinese: break after "。" or "；" (plus closers).
- Never break inside a code span (backticks) or a link "[text](url)".
- Never start a continuation line with something Markdown reads as a new block ("- ", "1. ", "#", ">", "|", fences).

Usage:
  python scripts/split_doc_lines.py FILE...            rewrite the files in place
  python scripts/split_doc_lines.py --check FILE...    only report what would change
  python scripts/split_doc_lines.py --verify OLD NEW   compare two versions (see verify())
"""
from __future__ import annotations

import re
import sys

CODE = re.compile(r"(`+)(?:(?!\1).)+?\1")
LINK = re.compile(r"\[[^\]]*\]\([^)]*\)")
LIST_MARK = re.compile(r"^(\s*)([-*+]|\d+[.)])\s+")
BLOCK_START = re.compile(r"^(?:[-*+]\s|\d+[.)]\s|#|>|\||```|~~~)")
EN_BREAK = re.compile(r"([.;])([)*\"'”’]*) +(?=\S)")
ZH_BREAK = re.compile(r"([。；])([)*\"'”’）」』]*)")


def _masked(line: str) -> list[tuple[int, int]]:
    spans = [m.span() for m in CODE.finditer(line)]
    spans += [m.span() for m in LINK.finditer(line)]
    return spans


def _inside(pos: int, spans: list[tuple[int, int]]) -> bool:
    return any(a <= pos < b for a, b in spans)


def split_line(line: str) -> list[str]:
    """Return the pieces (each with its indent) of one over-long line."""
    m = LIST_MARK.match(line)
    lead = re.match(r"\s*", line).group(0)
    indent = (" " * len(m.group(0))) if m else lead
    spans = _masked(line)
    cuts: list[tuple[int, int]] = []  # (end of kept text, start of next piece)
    for mt in EN_BREAK.finditer(line):
        if _inside(mt.start(), spans):
            continue
        nxt = line[mt.end()]
        if mt.group(1) == "." and nxt.islower():
            continue
        # skip a dot that closes a short abbreviation such as "e.g." / "i.e." / "etc." / "vs."
        if mt.group(1) == "." and re.search(r"(?:\be\.g|\bi\.e|\betc|\bvs|\bcf)$", line[: mt.start()]):
            continue
        cuts.append((mt.end(1) + len(mt.group(2)), mt.end()))
    for mt in ZH_BREAK.finditer(line):
        if _inside(mt.start(), spans):
            continue
        end = mt.end()
        if end >= len(line):
            continue
        cuts.append((end, end))
    cuts.sort()
    pieces: list[str] = []
    start = 0
    for keep_end, next_start in cuts:
        if keep_end <= start:
            continue
        if BLOCK_START.match(line[next_start:]):
            continue
        pieces.append(line[start:keep_end])
        start = next_start
    pieces.append(line[start:])
    return [pieces[0]] + [indent + p for p in pieces[1:]]


def transform(text: str, min_len: int = 600) -> str:
    eol = "\r\n" if "\r\n" in text else "\n"
    out: list[str] = []
    fenced = False
    for line in text.split(eol):
        if line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
        if (not fenced and len(line) > min_len and not line.lstrip().startswith(("|", "#"))):
            out.extend(split_line(line))
        else:
            out.append(line)
    return eol.join(out)


def verify(old: str, new: str) -> list[str]:
    """Return problems; empty list means: same words in the same order, only whitespace differs."""
    problems = []
    # Chinese has no spaces between sentences, so a break there adds a token; the whitespace-free check below covers it.
    if "。" not in new and old.split() != new.split():
        problems.append("word sequence differs")
    if re.sub(r"\s+", "", old) != re.sub(r"\s+", "", new):
        problems.append("text differs once all whitespace is removed")
    return problems


def main(argv: list[str]) -> int:
    if argv and argv[0] == "--verify":
        old = open(argv[1], encoding="utf-8", newline="").read()
        new = open(argv[2], encoding="utf-8", newline="").read()
        probs = verify(old, new)
        print("OK: same words, same order, only line breaks and indent differ" if not probs else "\n".join(probs))
        return 1 if probs else 0
    check = bool(argv and argv[0] == "--check")
    files = argv[1:] if check else argv
    for path in files:
        old = open(path, encoding="utf-8", newline="").read()
        new = transform(old)
        probs = verify(old, new)
        if probs:
            print(f"{path}: REFUSED ({'; '.join(probs)})")
            return 1
        longest = max(len(x) for x in new.split("\n"))
        print(f"{path}: lines {old.count(chr(10)) + 1} -> {new.count(chr(10)) + 1}, longest line {longest}")
        if not check and new != old:
            with open(path, "w", encoding="utf-8", newline="") as f:
                f.write(new)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
