"""Shared, incremental memory for Claude Code and Codex.

    snapshot  memory/MEMORY.md      "1"  short, stable, loaded by both at startup
                                         (stable text = prompt-cache hits = cheap)
    journal   memory/journal.jsonl  "+2" append-only; either side adds lines
    cursors   ccx/cursors.json           how far each side has already seen

At session start a hook runs `ccx mem delta --as <me>`: it prints only entries
newer than <me>'s cursor that the *other* side wrote, then moves the cursor.
Nothing new -> prints nothing -> costs zero tokens.

`ccx mem compact` folds the journal into the snapshot (rarely), so the
snapshot stays the single source of "1" and the journal stays short.
"""
from __future__ import annotations

import json
import math
import os
import re
import sys
import time
from contextlib import contextmanager
from pathlib import Path

from . import hooktimeout
from .config import Paths

NOTES_BEGIN = re.compile(r"<!--\s*ccx:notes begin seq=(\d+)\s*-->")
NOTES_END = "<!-- ccx:notes end -->"
# any ccx marker inside a note would let it escape its managed block
MARKER_RE = re.compile(r"<!--\s*ccx:", re.I)


def defang(text: str) -> str:
    """Make a ccx marker harmless (`&lt;!-- ccx:`) so generated text can be stored as a note."""
    return MARKER_RE.sub("&lt;!-- ccx:", text)


def topic_line(topic) -> str:
    """A topic as one `### <topic>` heading that `_split_notes` reads back whole (#1010): every line break
    `str.splitlines()` knows (U+2028, U+2029 and U+0085 among them) becomes a space, the ends are stripped as the
    reader strips them, and a topic with nothing left is "general" (the notes under an empty heading were dropped).
    Anything else, tabs and runs of spaces included, stays as written."""
    return " ".join(str(topic).splitlines()).strip() or "general"


NOTES_TITLE = "## 共享记录 / Shared notes（ccx mem compact 合并，勿手改 / merged by ccx, do not edit）"
SNAPSHOT_TEMPLATE = """# 共享记忆（Claude Code 与 Codex 共用） / Shared memory

这是两边开局都会读的“快照”。保持简短（建议 < 3 KB）：只放长期有效、两边都用得上的事实与偏好。
新内容不要直接改这里：用 `ccx mem add "..."` 追加到日志，攒够了再 `ccx mem compact` 合并进来。

## 用户与偏好 / User & preferences
- 
"""
SNAP_TAG = NOTES_BEGIN   # backwards-compatible name


def _journal(p: Paths) -> Path:
    return p.memory / "journal.jsonl"


def _cursors(p: Paths) -> Path:
    return p.state / "cursors.json"


def open_append(path: Path):
    """Open a JSON-lines log for appending (#987). A last line cut off without its newline (killed mid-write, disk
    full, edited by hand) would glue the next record onto itself and both would be unreadable: so when the file does
    not end in a newline, one is written first. The cut-off line stays as it was. Reads only the last byte; call it
    inside the lock the writer already holds, so nobody appends between the check and the write."""
    try:
        with open(path, "rb") as f:
            cut = f.seek(0, os.SEEK_END) > 0
            if cut:
                f.seek(-1, os.SEEK_END)
                cut = f.read(1) != b"\n"
    except FileNotFoundError:
        cut = False
    f = open(path, "a", encoding="utf-8")
    if cut:
        f.write("\n")
    return f


_BAD_BYTE = re.compile("[\udc80-\udcff]")      # what `surrogateescape` makes of a byte that is not UTF-8


def read_log_text(path: Path) -> str:
    """A JSON-lines log as text (#997). A byte that is not UTF-8 (a last line cut in the middle of a multi-byte
    character, a bad disk block) must not make the whole file unreadable: it comes back as a lone surrogate, which
    `loads_line` refuses, so only that line is a damaged record. The text writes back to the same bytes with
    `write_log_text`. Raises OSError as `read_text` does. Never print or store a line before `loads_line` took it."""
    return path.read_text(encoding="utf-8", errors="surrogateescape")


def write_log_text(path: Path, text: str) -> None:
    """The counterpart of `read_log_text`: lines it handed out go back to the file as the bytes they were read from."""
    path.write_text(text, encoding="utf-8", errors="surrogateescape")


def log_lines(text: str) -> list[str]:
    """The lines of a JSON-lines log, cut at "\\n" and nowhere else (#1002). `str.splitlines()` also cuts at U+2028,
    U+2029, U+0085 and a few control characters, and `json.dumps(ensure_ascii=False)` writes the first three as they
    are: a record with one of them in its text was read as two halves, neither of them JSON. `read_log_text` reads in
    text mode, which already turns "\\r\\n" into "\\n"; a "\\r" before the "\\n" of text handed in some other way is
    dropped here as a safeguard only; a "\\r" in the middle of a line stays (JSON escapes it, so a record has none). Blank lines are kept as empty strings, as `splitlines`
    gave them; the last, empty piece after a final "\\n" is not a line."""
    lines = [ln[:-1] if ln.endswith("\r") else ln for ln in text.split("\n")]
    if lines and lines[-1] == "":
        lines.pop()
    return lines


def loads_line(line: str):
    """`json.loads` for one line of `read_log_text`. A line with a byte that was not UTF-8 is damaged even when the
    rest parses (that byte could sit inside a string), so it raises `json.JSONDecodeError` like any damaged line:
    callers skip it as they skip other damaged lines, and no surrogate reaches print, JSON output or another file.
    A line nested so deep that `json.loads` runs out of recursion (RecursionError, not a ValueError) is damaged too
    (#1033): it raises `json.JSONDecodeError` as well, without the line's text."""
    if _BAD_BYTE.search(line):
        raise json.JSONDecodeError("not valid UTF-8", "", 0)
    try:
        return json.loads(line)
    except RecursionError:
        raise json.JSONDecodeError("nested too deep", "", 0) from None
    except json.JSONDecodeError:
        raise
    except ValueError:
        # An integer with more than `sys.get_int_max_str_digits()` digits (4300 by default, Python 3.11+) is a plain
        # ValueError, not a JSONDecodeError, and most callers catch only the latter (#1087): the line is damaged too.
        raise json.JSONDecodeError("number too long", "", 0) from None


def collect_lines(lines, collect) -> int:
    """Pass each decoded log record to collect and return the number of damaged lines.

    collect returns False for a bad shape, even if it kept usable parts of the record.
    I/O errors propagate so the caller can distinguish a failed read from an empty log.
    """
    bad = 0
    for line in lines:
        try:
            record = loads_line(line)
        except ValueError:
            bad += 1
            continue
        if not collect(record):
            bad += 1
    return bad


@contextmanager
def _lock(p: Paths, timeout: float = 10.0):
    p.state.mkdir(parents=True, exist_ok=True)
    lock = p.state / "memory.lock"
    t0 = time.time()
    while True:
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except FileExistsError:
            if time.time() - t0 > timeout:
                # stale lock (crashed writer) -> take it over
                try:
                    lock.unlink()
                except FileNotFoundError:
                    pass
                continue
            time.sleep(0.05)
    try:
        yield
    finally:
        os.close(fd)
        try:
            lock.unlink()
        except FileNotFoundError:
            pass


def ensure(p: Paths) -> None:
    p.memory.mkdir(parents=True, exist_ok=True)
    if not p.memory_index.exists() and not p.snapshot_external:
        p.memory_index.parent.mkdir(parents=True, exist_ok=True)
        p.memory_index.write_text(SNAPSHOT_TEMPLATE, encoding="utf-8")
    _journal(p).touch(exist_ok=True)


def snapshot_seq(p: Paths) -> int:
    if not p.memory_index.exists():
        return 0
    m = NOTES_BEGIN.search(p.memory_index.read_text(encoding="utf-8"))
    return int(m.group(1)) if m else 0


def entries(p: Paths) -> list[dict]:
    """The journal's notes; a line with no place in the order (not an object, no numeric seq) is left out. It stays
    in the file: only `compact` rewrites the journal, and it reads the lines itself."""
    f = _journal(p)
    if not f.exists():
        return []
    out = []
    for line in log_lines(read_log_text(f)):
        line = line.strip()
        if line:
            try:
                e = loads_line(line)
            except json.JSONDecodeError:
                continue
            if _placed(e):
                out.append(e)
    return out


def archived_entries(p: Paths) -> list[dict]:
    """Notes `compact` folded into the snapshot (journal.archive.jsonl): they keep their seq, so a later
    `--supersedes N` / `verify N` can still point at them."""
    f = p.memory / "journal.archive.jsonl"
    out: list[dict] = []
    try:
        lines = log_lines(read_log_text(f))
    except OSError:
        return out
    for line in lines:
        try:
            e = loads_line(line)
        except json.JSONDecodeError:
            continue
        if isinstance(e, dict) and isinstance(e.get("seq"), int) and e.get("text"):
            out.append(e)
    return out


def _drop_from_snapshot(p: Paths, texts: set[str]) -> None:
    """Remove these note lines from the snapshot's notes section (in place, keeps hard links)."""
    if not texts or not p.memory_index.exists():
        return
    text = p.memory_index.read_text(encoding="utf-8")
    m = NOTES_BEGIN.search(text)
    end = text.find(NOTES_END, m.end()) if m else -1
    if end == -1:
        return
    body = text[m.end():end]
    kept = [ln for ln in re.findall(r"[^\n]*\n|[^\n]+", body)    # only "\n" ends a line, as `log_lines` reads the logs
            if not (ln.startswith("- ") and ln[2:].strip() in texts)]
    new = text[:m.end()] + "".join(kept) + text[end:]
    if new != text:
        with open(p.memory_index, "r+", encoding="utf-8", newline="") as fh:
            fh.seek(0)
            fh.write(new)
            fh.truncate()


def _placed(e) -> bool:
    """Whether a journal record has a place in the order (a damaged or hand-edited line may not)."""
    return isinstance(e, dict) and type(e.get("seq")) is int


def _shown(e: dict) -> dict:
    """Note `e` as the delta lines need it: KeyError / TypeError when it has no words, "?" for a missing label."""
    if not isinstance(e["text"], str):
        raise TypeError("note text")
    out = dict(e)
    for k in ("by", "topic"):
        if out.get(k) is None:
            out[k] = "?"
    if isinstance(out.get("supersedes"), (list, dict)):
        del out["supersedes"]
    return out


def say_skipped(what: str, errors: list[str]) -> None:
    """One stderr line per error type for the damaged records of one batch: type names and counts, never content."""
    for name in dict.fromkeys(errors):
        n = errors.count(name)
        said = f"a damaged {what} was" if n == 1 else f"{n} damaged {what}s were"
        print(f"ccx: {said} skipped ({name})", file=sys.stderr)
        hooktimeout.note(name, f"damaged {what}", n)


def readable(es: list[dict]) -> list[dict]:
    """Notes as `ccx mem show` prints them (`_shown`): one without words is left out, with one stderr line."""
    out, bad = [], []
    for e in es:
        try:
            out.append(_shown(e))
        except (KeyError, TypeError) as err:
            bad.append(type(err).__name__)
    say_skipped("memory note", bad)
    return out


def _last_seq(p: Paths) -> int:
    es = entries(p)
    return max([snapshot_seq(p)] + [e["seq"] for e in es])


def load_cursors(p: Paths) -> dict:
    f = _cursors(p)
    if f.exists():
        try:
            return json.loads(f.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            pass
    return {}


def _save_cursors(p: Paths, c: dict) -> None:
    _cursors(p).parent.mkdir(parents=True, exist_ok=True)
    _cursors(p).write_text(json.dumps(c, indent=2), encoding="utf-8")


STALE_DAYS = 30
DELTA_CHARS = 2400          # ~600 tokens: what a session start may spend on new memory lines


def _meta(p: Paths) -> Path:
    return p.memory / "journal-meta.jsonl"


def verify(p: Paths, seq: int, by: str = "user") -> dict:
    """Mark a note as checked again today (append-only, next to the journal)."""
    if not any(e["seq"] == seq for e in entries(p) + archived_entries(p)):
        raise ValueError(f"no memory note #{seq} in the journal or archive")
    ev = {"ev": "verify", "seq": seq, "ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "by": by}
    with _lock(p):
        with open_append(_meta(p)) as f:
            f.write(json.dumps(ev) + "\n")
    return ev


def _meta_events(p: Paths) -> list[dict]:
    """Events in journal-meta.jsonl; a broken line is skipped, the lines after it still count."""
    try:
        text = read_log_text(_meta(p))
    except OSError:
        return []
    out = []
    for line in log_lines(text):
        try:
            ev = loads_line(line)
        except ValueError:
            continue
        if isinstance(ev, dict):
            out.append(ev)
    return out


def verified_at(p: Paths) -> dict[int, str]:
    """seq -> when it was last written or checked."""
    out = {e["seq"]: e["ts"] if isinstance(e.get("ts"), str) else None for e in entries(p)}
    for ev in _meta_events(p):
        try:
            if ev.get("ev") == "verify":
                out[ev["seq"]] = max(out.get(ev["seq"]) or "", ev["ts"])
        except (KeyError, TypeError):
            continue
    return out


def live_entries(p: Paths) -> list[dict]:
    """Journal notes not replaced by a newer one (`--supersedes N`)."""
    es = [e for e in entries(p) if isinstance(e.get("text"), str)]
    gone = {e.get("supersedes") for e in es if type(e.get("supersedes")) is int}
    return [e for e in es if e["seq"] not in gone]


def stale(p: Paths, days: int = STALE_DAYS) -> list[dict]:
    """Notes nobody has written or checked for `days`: shown as 'to check' at session start."""
    cutoff = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - days * 86400))
    va = verified_at(p)
    return [{**e, "checked": va.get(e["seq"])} for e in live_entries(p) if (va.get(e["seq"]) or "") < cutoff]


def search(p: Paths, words: list[str], all_words: bool = False, limit: int | None = None) -> list[dict]:
    """Notes (journal and snapshot lines), best first by BM25 (L1): a rare word counts more than a common one, and
    a note needn't contain every word. `all_words`: only notes containing every word (the old filter), still ranked."""
    ws = [w.lower() for w in words if w.strip()]
    docs = [({"seq": e["seq"], "by": e.get("by"), "topic": e.get("topic"), "kind": kind_of(e), "text": e["text"]},
             f"{e.get('topic') or ''} {e['text']}") for e in live_entries(p)]
    if p.memory_index.exists():
        for i, line in enumerate(p.memory_index.read_text(encoding="utf-8").splitlines(), 1):
            if line.strip():
                docs.append(({"seq": None, "where": f"{p.memory_index.name}:{i}", "text": line.strip()}, line))
    scores = bm25(query_terms(" ".join(ws)), [d for _h, d in docs])
    hits = []
    for n, ((h, d), s) in enumerate(zip(docs, scores)):
        if ws and not s:
            continue
        if all_words and not all(w in d.lower() for w in ws):
            continue
        hits.append((-s, h["seq"] is None, -(h["seq"] or 0), n, {**h, "score": round(s, 3)}))
    return [h for *_k, h in sorted(hits, key=lambda x: x[:4])][:limit]


KINDS = {"preference": "偏好", "constraint": "约束", "fact": "事实", "pitfall": "坑", "event": "事件",
         "other": "其他"}
START_KINDS = ("preference", "constraint")     # with [memory] by_kind: the only kinds a session start carries
BRIEF_SKIP = ("event",)                         # ... and the one a brief never carries (searchable only)
_KIND_ALIASES = {"decision": "constraint", "rule": "constraint", "rules": "constraint", "gotcha": "pitfall",
                 "pitfalls": "pitfall", "preferences": "preference", "facts": "fact", "events": "event"}
_KIND_WORDS = [     # first match wins: an old note without a kind is sorted by its words when read (L2)
    ("pitfall", r"坑|小心|注意|别忘|踩|陷阱|会失败|失败时|会被|报错|不生效|gotcha|pitfall|careful|beware|watch out|breaks|"
                r"silently|\btrap"),
    ("constraint", r"必须|只能|不能|不得|禁止|不要|不许|务必|之前不|\bmust\b|\bnever\b|\bonly\b|do not|don't|"
                   r"not allowed|required|\bshould\b"),
    ("preference", r"偏好|喜欢|希望|想要|习惯|默认|倾向|讨厌|\bprefers?\b|\b(dis)?likes?\b|\bwants?\b|"
                   r"rather|default to"),
    ("event", r"\b20\d\d-\d\d-\d\d\b|今天|昨天|上周|已上线|已发布|已合并|发生|\breleased\b|\bmerged\b|\bshipped\b|"
              r"\btagged\b|happened|yesterday|today"),
    ("fact", r"是|在|用|位于|路径|命令|版本|\buses?\b|lives? in|\bruns?\b|\bis\b|\bare\b|\bpath|\bversion|"
             r"\bbuilds?\b|\bgoe?s? in\b|\.py\b|/"),
]


def parse_kind(s: str) -> str:
    """'pitfall' or '坑' -> 'pitfall'; anything else is an error."""
    k = (s or "").strip().lower()
    k = _KIND_ALIASES.get(k, k)
    if k in KINDS:
        return k
    for en, zh in KINDS.items():
        if s.strip() == zh:
            return en
    raise ValueError(f"unknown kind {s!r}; one of: " + ", ".join(f"{k} ({v})" for k, v in KINDS.items()))


def kind_of(e: dict) -> str:
    """The note's kind: its own `kind`, else its topic when that names a kind, else guessed from its words, else
    'other'. Computed when read: old journal lines are never rewritten."""
    for v in (e.get("kind"), e.get("topic")):
        try:
            if v:
                return parse_kind(str(v))
        except ValueError:
            pass
    t = (e.get("text") or "").lower()
    for k, rx in _KIND_WORDS:
        if re.search(rx, t):
            return k
    return "other"


def by_kind_on(p: Paths) -> bool:
    """[memory] by_kind (default false; to be decided by measurement, H11 voided): kinds decide what a start and a brief carry,
    and a brief picks notes by BM25 instead of by shared words."""
    try:
        from .config import load_config
        return bool((load_config(p).get("memory") or {}).get("by_kind", False))
    except Exception:  # noqa: BLE001 — a bad config never changes what a session gets
        return False


def add(p: Paths, text: str, by: str, topic: str = "general", source: str | None = None,
        supersedes: int | None = None, kind: str | None = None) -> dict:
    text = " ".join(text.split())
    if not text:
        raise ValueError("empty memory text")
    if MARKER_RE.search(text):
        raise ValueError("a memory note cannot contain a ccx marker (<!-- ccx:...): it would escape the managed block")
    topic = topic_line("" if topic is None else topic)     # None is no topic, not the word "None"
    if MARKER_RE.search(topic):             # the topic becomes a heading inside the same block (#1021)
        raise ValueError("a memory topic cannot contain a ccx marker (<!-- ccx:...): it would escape the managed block")
    ensure(p)
    with _lock(p):
        es = entries(p)
        if any(e.get("text") == text for e in es):
            return {"seq": None, "duplicate": True, "text": text}
        seq = _last_seq(p) + 1
        e = {"seq": seq, "ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "by": by,
             "topic": topic, "text": text}
        if kind:
            e["kind"] = parse_kind(kind)
        if source:
            e["source"] = source           # where the fact came from (a file, a command, a page)
        fold_text = None
        if supersedes:
            old = [x for x in es + archived_entries(p) if x["seq"] == supersedes]
            if not old:
                raise ValueError(f"no memory note #{supersedes} to replace")
            e["supersedes"] = int(supersedes)
            fold_text = None if any(x["seq"] == supersedes for x in es) else old[0]["text"]   # already in the snapshot
        with open_append(_journal(p)) as f:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")
        if fold_text:
            _drop_from_snapshot(p, {fold_text})    # after the journal write: a failed write must not lose the old line
        # the writer has obviously "seen" its own entry
        c = load_cursors(p)
        if c.get(by, 0) == seq - 1:
            c[by] = seq
            _save_cursors(p, c)
        return e


def delta(p: Paths, me: str, advance: bool = True) -> list[dict]:
    """Entries the other side wrote that `me` has not seen yet."""
    if not p.memory.exists():
        return []
    with _lock(p):
        c = load_cursors(p)
        start = max(c.get(me, 0), snapshot_seq(p))
        es = [e for e in entries(p) if e["seq"] > start]
        new, bad = [], []
        for e in es:
            if e.get("by") == me:
                continue
            try:                # checked before the cursor moves: one damaged note must not take the batch (#972)
                new.append(_shown(e))
            except (KeyError, TypeError) as err:
                bad.append(type(err).__name__)
        if advance and es:
            c[me] = max(e["seq"] for e in es)
            _save_cursors(p, c)
    say_skipped("memory note", bad)         # outside the lock: recording it may wait for another one
    return new


def relevant(e: dict, project: str | None) -> bool:
    """A note about this project (its name in the topic, source or text) — H6: these come first."""
    if not project:
        return False
    pj = project.lower()
    return any(pj in str(e.get(k) or "").lower() for k in ("topic", "source", "text"))


def format_delta(new: list[dict], budget: int = DELTA_CHARS, project: str | None = None,
                 shown: list[int] | None = None, kinds: tuple[str, ...] | None = None) -> str:
    """This project's notes first, then newest first, within ~600 tokens; replaced notes say which one they
    replace. The seqs actually shown are appended to `shown` (usage counts, H6). `kinds`: only notes of these
    kinds (L2, behind [memory] by_kind); the rest stay for search and briefs."""
    if not new:
        return ""
    gone = {e.get("supersedes") for e in new if e.get("supersedes")}
    keep = [e for e in new if e["seq"] not in gone and (kinds is None or kind_of(e) in kinds)]
    if not keep:
        return ""
    lines, used, left = ["[ccx shared memory: new since your last session]"], 0, 0
    for e in sorted(keep, key=lambda e: (not relevant(e, project), -e["seq"])):
        extra = f" (replaces #{e['supersedes']})" if e.get("supersedes") else ""
        src = f" [source: {e['source']}]" if e.get("source") else ""
        line = f"- #{e['seq']} ({e['by']}, {defang(topic_line(e['topic']))}){extra}: {e['text']}{src}"
        if used + len(line) > budget:
            left += 1
            continue
        lines.append(line)
        used += len(line)
        if shown is not None:
            shown.append(e["seq"])
    if left:
        lines.append(f"- … {left} more: `ccx mem search <words>` or `ccx mem show`")
    return "\n".join(lines)


BRIEF_NOTES = 4
BRIEF_CHARS = 1200          # ~300 tokens: what a sub-agent's brief may spend on shared notes


_STOP = frozenset("the and for with this that are was were from not but you all can has have had into its our "
                  "out any one two who how what when then than them they their there here will would should could "
                  "also just like more most some such only very use used using".split())
# CJK pairs too common to say what a note is about
_STOP_ZH = frozenset("我们 你们 他们 它们 这个 那个 一个 一些 这些 那些 没有 可以 就是 什么 如果 因为 所以 但是 还是 "
                     "已经 不是 时候 自己 然后 或者 以及 并且 而且 这样 那样 怎么 为了".split())


def _cjk_pairs(t: str) -> list[str]:
    return [run[i:i + 2] for run in re.findall(r"[一-鿿]{2,}", t) for i in range(len(run) - 1)
            if run[i:i + 2] not in _STOP_ZH]


def _words(text: str) -> set[str]:
    """Latin words of 3+ letters (dots and dashes at either end off: `JSON.` is `json`) and CJK pairs, without common
    English and Chinese words: enough to tell which notes a task is about."""
    t = (text or "").lower()
    out = {w.strip(".-") for w in re.findall(r"[a-z0-9_][a-z0-9_.-]{2,}", t)}
    out = {w for w in out if len(w) >= 3 and w not in _STOP}
    out.update(_cjk_pairs(t))
    return out


def _tokens(text: str) -> list[str]:
    """`_words` as a list (BM25 counts repeats), trailing dots and dashes off, `a.b-c` also as its parts, and no
    common English words. Same Latin words of 3+ letters and CJK pairs."""
    t = (text or "").lower()
    out = []
    for w in re.findall(r"[a-z0-9_][a-z0-9_.-]{2,}", t):
        w = w.rstrip(".-")
        if len(w) >= 3 and w not in _STOP:
            out.append(w)
        parts = [x for x in re.split(r"[.-]", w) if len(x) >= 3 and x not in _STOP]
        if len(parts) > 1:
            out.extend(parts)
    out.extend(_cjk_pairs(t))
    return out


def query_terms(text: str) -> list[str]:
    """A query's distinct terms; a word too short to be a token (`ci`, `坑`) is kept whole, matched as a substring."""
    out = list(dict.fromkeys(_tokens(text)))
    for w in (text or "").lower().split():
        if not _tokens(w) and w not in _STOP and w not in out:
            out.append(w)
    return out


BM25_K1, BM25_B = 1.5, 0.75


def bm25(terms: list[str], docs: list[str]) -> list[float]:
    """Okapi BM25 of each doc for these terms (L1). A term that isn't one of a doc's tokens but sits inside its text
    (`snap` in `snapshot`, `坑`) counts half, so a note the old every-word filter found always scores above 0."""
    if not terms or not docs:
        return [0.0] * len(docs)
    toks = [_tokens(d) for d in docs]
    low = [d.lower() for d in docs]
    avg = (sum(len(t) for t in toks) / len(toks)) or 1.0
    tf = []
    for t, d in zip(toks, low):
        row = {}
        for q in terms:
            n = t.count(q) or (d.count(q) * 0.5)
            if n:
                row[q] = n
        tf.append(row)
    df = {q: sum(q in row for row in tf) for q in terms}
    big_n = len(docs)
    out = []
    for t, row in zip(toks, tf):
        norm = BM25_K1 * (1 - BM25_B + BM25_B * max(len(t), 1) / avg)
        out.append(sum(math.log(1 + (big_n - df[q] + 0.5) / (df[q] + 0.5)) * n * (BM25_K1 + 1) / (n + norm)
                       for q, n in row.items()))
    return out


def for_brief(p: Paths, brief: str, project: str | None = None, k: int = BRIEF_NOTES,
              budget: int = BRIEF_CHARS, by_kind: bool | None = None) -> list[dict]:
    """I6: the few notes a task is about (shared words; this project's notes win ties), for a sub-agent's brief
    (sub-agents don't get the start hook's delta). No shared word, no note: an unrelated note costs tokens and helps nothing.
    With [memory] by_kind (L1/L2): ranked by BM25 instead, and events stay out (they are found by search only)."""
    if by_kind is None:
        by_kind = by_kind_on(p)
    scored = []
    if by_kind:
        es = [e for e in live_entries(p) if kind_of(e) not in BRIEF_SKIP]
        for e, s in zip(es, bm25(query_terms(brief), [f"{e.get('topic') or ''} {e['text']}" for e in es])):
            if s:
                scored.append((round(s, 6) + (1e-6 if relevant(e, project) else 0), e["seq"], e))
    else:
        bw = _words(brief)
        for e in live_entries(p):
            n = len(bw & _words(f"{e.get('topic') or ''} {e['text']}"))
            if n:
                scored.append((n + (1 if relevant(e, project) else 0), e["seq"], e))
    out, used = [], 0
    for _n, _s, e in sorted(scored, key=lambda x: (-x[0], -x[1]))[:k]:
        if used + len(e["text"]) > budget:
            continue
        out.append(e)
        used += len(e["text"])
    return out


UNUSED_DAYS = 60


def _written_at(e: dict) -> str:
    """A note's time, "" when it has none that can be compared."""
    return e["ts"] if isinstance(e.get("ts"), str) else ""


def mark_used(p: Paths, seqs: list[int], by: str | None = None, project: str | None = None,
              via: str | None = None) -> None:
    """A note was shown at a session start, found by a search or put in a sub-agent's brief (H6: how often each one
    is used, and by whom: `by` the tool that saw it, `project` the folder it worked in, `via` start|search|brief)."""
    if not seqs:
        return
    ts = time.strftime("%Y-%m-%dT%H:%M:%S")
    extra = {k: v for k, v in (("by", by), ("project", project), ("via", via)) if v}
    with _lock(p):
        with open_append(_meta(p)) as f:
            for s in sorted(set(seqs)):
                f.write(json.dumps({"ev": "used", "seq": s, "ts": ts, **extra}) + "\n")


def use_report(p: Paths, days: float = 14) -> dict:
    """H6: in the last `days`, who wrote the notes that were used and who used them (writer x user), per project,
    and how many notes written in that time nobody used. Uses recorded before `by` was kept count as "unknown"."""
    cutoff = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - days * 86400))
    arch = p.memory / "journal.archive.jsonl"
    old = []
    if arch.exists():
        for line in log_lines(read_log_text(arch)):
            try:
                old.append(loads_line(line))
            except json.JSONDecodeError:
                continue
    writer = {e["seq"]: e.get("by") or "unknown" for e in [*old, *entries(p)] if _placed(e)}
    matrix: dict[str, dict[str, int]] = {}
    by_project: dict[str, dict[str, dict[str, int]]] = {}
    via: dict[str, int] = {}
    used: set[int] = set()
    for ev in _meta_events(p):
        if ev.get("ev") != "used" or str(ev.get("ts") or "") < cutoff:
            continue
        w, u = writer.get(ev.get("seq"), "unknown"), ev.get("by") or "unknown"
        matrix.setdefault(w, {}).setdefault(u, 0)
        matrix[w][u] += 1
        pj = by_project.setdefault(ev.get("project") or "unknown", {}).setdefault(w, {})
        pj[u] = pj.get(u, 0) + 1
        via[ev.get("via") or "unknown"] = via.get(ev.get("via") or "unknown", 0) + 1
        used.add(ev.get("seq"))
    new = [e for e in entries(p) if _written_at(e) >= cutoff]
    written: dict[str, int] = {}
    for e in new:
        written[e.get("by") or "unknown"] = written.get(e.get("by") or "unknown", 0) + 1
    return {"days": days, "uses": sum(via.values()), "matrix": matrix, "by_project": by_project, "via": via,
            "written": written, "written_never_used": sum(e["seq"] not in used for e in new)}


def format_use_report(r: dict) -> str:
    """The writer x user matrix as a small text table."""
    users = sorted({u for row in r["matrix"].values() for u in row})
    lines = [f"Shared notes used in the last {r['days']:g} days: {r['uses']} time(s)"
             + (" (" + ", ".join(f"{k} {v}" for k, v in sorted(r["via"].items())) + ")" if r["via"] else "")]
    if users:
        w = max(len("written by \\ used by"), *(len(x) for x in r["matrix"]))
        lines.append("written by \\ used by".ljust(w) + "".join(f"  {u:>8}" for u in users))
        for wr in sorted(r["matrix"]):
            lines.append(wr.ljust(w) + "".join(f"  {r['matrix'][wr].get(u, 0):>8}" for u in users))
    if r["by_project"]:
        lines.append("by project: " + ", ".join(
            f"{pj} {sum(n for row in m.values() for n in row.values())}" for pj, m in sorted(r["by_project"].items())))
    n_new = sum(r["written"].values())
    lines.append(f"written in that time: {n_new}"
                 + (" (" + ", ".join(f"{k} {v}" for k, v in sorted(r["written"].items())) + ")" if n_new else "")
                 + (f", {r['written_never_used']} not used yet" if n_new else ""))
    return "\n".join(lines)


def usage(p: Paths) -> dict[int, dict]:
    """seq -> {"n": times used, "last": when}."""
    out: dict[int, dict] = {}
    for ev in _meta_events(p):
        try:
            if ev.get("ev") == "used":
                u = out.setdefault(ev["seq"], {"n": 0, "last": ""})
                u["n"] += 1
                u["last"] = max(u["last"], ev["ts"])
        except (KeyError, TypeError):
            continue
    return out


def unused(p: Paths, days: int = UNUSED_DAYS) -> list[dict]:
    """Notes older than `days` that nobody was shown, found or checked in that time: candidates to clean up."""
    cutoff = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - days * 86400))
    us, va = usage(p), verified_at(p)
    return [{**e, "used": us.get(e["seq"], {}).get("n", 0)} for e in live_entries(p)
            if _written_at(e) < cutoff and max(us.get(e["seq"], {}).get("last", ""), va.get(e["seq"]) or "") < cutoff]


def _split_notes(text: str) -> tuple[str, dict[str, list[str]], str]:
    """-> (text before the notes section, existing notes by topic, text after it)."""
    m = NOTES_BEGIN.search(text)
    if not m:
        return text, {}, ""
    end = text.find(NOTES_END, m.end())
    if end == -1:
        return text, {}, ""
    body = text[m.end():end]
    blocks: dict[str, list[str]] = {}
    cur = None
    for line in log_lines(body):            # at "\n" only: a heading with U+2028 in it is one heading (#1010)
        if line.startswith("### "):
            cur = line[4:].strip()
            blocks.setdefault(cur, [])
        elif line.startswith("- ") and cur is not None:     # "" too: its notes are not dropped
            blocks[cur].append(line[2:].strip())
    return text[:m.start()], blocks, text[end + len(NOTES_END):]


def _split_journal(p: Paths) -> tuple[list[dict], list[dict], list[str]]:
    """For `compact`, which rewrites the journal: (the notes to fold as written, the same as shown, the lines that are
    not a whole note). The last are said on stderr and have to be written back: nothing else keeps them."""
    es, shown, left, bad = [], [], [], []
    for line in log_lines(read_log_text(_journal(p))):
        if not line.strip():
            continue
        try:
            e = loads_line(line)
            if type(e["seq"]) is not int:
                raise TypeError("note seq")
            shown.append(_shown(e))
            es.append(e)
        except (ValueError, KeyError, TypeError) as err:
            left.append(line)
            bad.append(type(err).__name__)
    say_skipped("memory note", bad)
    return es, shown, left


def _left_seqs(left: list[str]) -> list[int]:
    """The integer seq of each line `compact` leaves in the journal (as `_placed` reads it; none for the others), so
    that the snapshot's seq is not below a number the journal has already handed out (#991)."""
    out = []
    for line in left:
        try:
            e = loads_line(line.strip())      # `entries` strips first, so `_last_seq` counts these lines too
        except ValueError:
            continue
        if _placed(e):
            out.append(e["seq"])
    return out


def compact(p: Paths) -> dict:
    """Fold all journal entries into a marked notes section of the snapshot; archive the journal. A line that is not
    a whole note (damaged or edited by hand) stays in the journal as written.

    The snapshot may be a file other tools also read (e.g. a shared AGENTS.md that one tool sees through
    a hard link). It is rewritten IN PLACE (same inode), never replaced, so such links keep working."""
    ensure(p)
    if not p.memory_index.exists():
        raise FileNotFoundError(f"snapshot {p.memory_index} does not exist")
    with _lock(p):
        es, shown, left = _split_journal(p)
        if not es:
            return {"folded": 0, "seq": snapshot_seq(p)}
        text = p.memory_index.read_text(encoding="utf-8")
        head, found, tail = _split_notes(text)
        blocks: dict[str, list[str]] = {}
        for topic, items in found.items():      # a heading or journal line from before the checks in `add`
            blocks.setdefault(defang(topic_line(topic)), []).extend(items)
        existing = {t for items in blocks.values() for t in items}
        gone = {y.get("supersedes") for y in shown if y.get("supersedes")}
        replaced = {defang(x["text"]) for x in es + archived_entries(p) if x["seq"] in gone}
        for items in blocks.values():                # a replaced note leaves the snapshot too
            items[:] = [t for t in items if t not in replaced]
        for e in shown:
            t = defang(e["text"])
            if t in replaced:
                continue
            if t not in existing:
                blocks.setdefault(defang(topic_line(e["topic"])), []).append(t)
                existing.add(t)
        # never back: a number is not handed out twice, also not one a line left in the journal has (#991)
        seq = max(snapshot_seq(p), *(e["seq"] for e in es), *_left_seqs(left))
        body = "\n".join(f"### {topic}\n" + "\n".join(f"- {t}" for t in items) for topic, items in blocks.items())
        section = f"<!-- ccx:notes begin seq={seq} -->\n{NOTES_TITLE}\n\n{body}\n{NOTES_END}"
        new = head.rstrip() + "\n\n" + section + ("\n" + tail.lstrip("\n") if tail.strip() else "\n")
        with open(p.memory_index, "r+", encoding="utf-8", newline="") as f:   # in place: keeps hard links
            f.seek(0)
            f.write(new)
            f.truncate()
        arch = p.memory / "journal.archive.jsonl"
        with open_append(arch) as f:
            for e in es:
                f.write(json.dumps(e, ensure_ascii=False) + "\n")
        write_log_text(_journal(p), "".join(line + "\n" for line in left))
        return {"folded": len(es), "seq": seq, "snapshot": str(p.memory_index),
                "snapshot_bytes": len(new.encode("utf-8"))}


SCENE_CHARS = 400           # ~100 tokens: one project's scene block
SCENE_LINE = 90
SCENES_TITLE = "# 按项目的场景块 / Scene blocks by project（ccx mem compact --by project 生成，勿手改 / generated, do not edit）"


def _scenes_file(p: Paths) -> Path:
    return p.memory / "scenes.md"


def project_names(p: Paths) -> list[str]:
    """Projects a note can belong to: the catalog's (`ccx projects scan`) and the ones notes were used in."""
    names: list[str] = []
    try:
        from . import projects
        names += [str(x.get("name")) for x in (projects.load(p).get("projects") or []) if x.get("name")]
    except Exception:  # noqa: BLE001 — no catalog: the used-in projects still count
        pass
    for ev in _meta_events(p):
        if ev.get("ev") == "used" and ev.get("project"):
            names.append(str(ev["project"]))
    return [n for n in dict.fromkeys(names) if n and n != "unknown"]


def _snapshot_notes(p: Paths) -> list[str]:
    if not p.memory_index.exists():
        return []
    _h, blocks, _t = _split_notes(p.memory_index.read_text(encoding="utf-8"))
    return [t for items in blocks.values() for t in items]


def scenes(p: Paths, names: list[str] | None = None, budget: int = SCENE_CHARS) -> dict[str, list[str]]:
    """L3: notes grouped by the project they name (topic, source or text), newest first, each cut to one short
    line, within `budget` per project. A note naming no project is left to search; nothing is summarised by a model."""
    names = project_names(p) if names is None else names
    notes = [e for e in reversed(live_entries(p))]
    have = {e["text"] for e in notes}
    notes += [{"seq": None, "text": t} for t in _snapshot_notes(p) if t not in have]
    out: dict[str, list[str]] = {}
    for n in sorted(names, key=len, reverse=True):          # `relayline-site` before `relayline`
        lines, used, left = [], 0, 0
        for e in notes:
            if e.get("_scene") or not relevant(e, n):
                continue
            e["_scene"] = n
            t = e["text"] if len(e["text"]) <= SCENE_LINE else e["text"][:SCENE_LINE - 1] + "…"
            line = (f"#{e['seq']} " if e.get("seq") else "") + t
            if used + len(line) > budget:
                left += 1
                continue
            lines.append(line)
            used += len(line)
        if left:
            lines.append(f"… {left} more: `ccx mem search {n}`")
        if lines:
            out[n] = lines
    for e in notes:
        e.pop("_scene", None)
    return dict(sorted(out.items()))


def compact_by_project(p: Paths) -> dict:
    """`ccx mem compact --by project`: (re)write memory/scenes.md, one short block per project. The journal and the
    snapshot are left as they are; nothing reads the file at a session start unless [memory] start_scene is on."""
    ensure(p)
    sc = scenes(p)
    body = "\n\n".join(f"## {n}\n" + "\n".join(f"- {x}" for x in lines) for n, lines in sc.items())
    text = SCENES_TITLE + "\n\n" + body + "\n"
    with _lock(p):
        _scenes_file(p).write_text(text, encoding="utf-8")
    return {"by": "project", "projects": len(sc), "file": str(_scenes_file(p)),
            "bytes": len(text.encode("utf-8")),
            "largest_block_bytes": max([len("\n".join(v).encode("utf-8")) for v in sc.values()] or [0])}


def scene_block(p: Paths, project: str | None) -> str:
    """This project's block from memory/scenes.md, or '' (no file, no block)."""
    f = _scenes_file(p)
    if not project or not f.exists():
        return ""
    cur, lines = None, []
    for line in f.read_text(encoding="utf-8").splitlines():
        if line.startswith("## "):
            cur = line[3:].strip()
        elif cur == project and line.startswith("- "):
            lines.append(line)
    return f"[ccx shared memory: {project}]\n" + "\n".join(lines) if lines else ""


def start_scene_on(p: Paths) -> bool:
    try:
        from .config import load_config
        return bool((load_config(p).get("memory") or {}).get("start_scene", False))
    except Exception:  # noqa: BLE001
        return False
