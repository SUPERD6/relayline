"""Hand-off requirements, item by item (#1258).

A handoff is mostly lists: what was decided, what is next, what is half done, what is still open. This module
reads those list items out of a handoff, gives each a stable id, compares two handoffs, and checks which items
actually stand in the text the incoming assistant was given at session start.

What ccx can prove is only that: an item is, or is not, in the start text it produced. It cannot know that the
assistant read or understood it, so the words used are "in the start text" / "not in the start text", never
"received" or "read". When it cannot tell (no list items, no earlier handoff, shown before items were tracked,
edited after it was shown) it says so instead of reporting a clean result.
"""
from __future__ import annotations

import difflib
import hashlib
import json
import re
import time
from pathlib import Path

from . import project
from .project import HANDOFF_BULLET, is_first_heading

# heading words -> kind; decision / constraint headings are project.is_first_heading, the same as the summary.
# The first kind whose word is in the lower-cased heading wins; "done" is last so "Next (done ones removed)" is next.
KINDS = (
    ("next", ("next", "todo", "to-do", "下一步", "接下来", "待办")),
    ("progress", ("in progress", "stopped", "进行中", "停在")),
    ("open", ("open question", "未解决", "待解决", "问题", "未决定", "待决定", "undecided", "open decision",
              "pending decision")),
    ("done", ("done", "finished", "completed", "已完成", "完成")),
)
_DONE = re.compile(r"^\[[xX]\]\s*")
_BOX = re.compile(r"^\[ \]\s*")
SIMILAR = 0.6          # two items of one kind this alike, one gone and one new, count as one that was reworded
SHOW_MISSING = 12      # at most this many missing items are listed at session start; the rest are counted
SHOW_DROPPED = 5       # at most this many "in the previous handoff, not in this one" decisions are named at start
KEEP_RECORDS = 20      # per assistant, the delivery record keeps this many of the newest handoffs
SCAN_BACK = 50         # "the previous handoff" is looked for among this many older ones
SIM_CHARS = 300        # reworded-or-not is judged on the first this many characters
PAIR_TRIES = 3         # full comparisons per new item: only its most alike candidates by the cheap bound
PAIR_SECONDS = 0.2     # pairing gives up after this long (the session start has a 2 s budget)
START_LOOKBACK = 3     # at session start, "the previous handoff" is looked for for the newest this many only


def norm(text: str) -> str:
    return " ".join(text.lower().split()).strip(" .;。；")


def item_id(text: str) -> str:
    """The same sentence gets the same id in every handoff (case, spacing and end punctuation do not matter)."""
    return hashlib.sha1(norm(text).encode("utf-8")).hexdigest()[:8]


def kind_of(heading: str) -> str | None:
    if is_first_heading(heading):
        return "decision"
    low = heading.lower()
    for kind, words in KINDS:
        if any(w in low for w in words):
            return kind
    return None


def parse(text: str) -> dict:
    """`items`: the unfinished list items of the decision / next / in-progress / open sections, in file order.
    `done`: ids of what is finished (ticked `[x]`, or listed in a Done section). Sub-items under a ticked item are
    skipped with it. An empty `items` means "nothing to compare"."""
    out, done, seen, kind, skip = [], set(), set(), None, None
    for line in text.splitlines():
        if line.startswith("## "):
            kind, skip = kind_of(line), None
            continue
        if kind is None:
            continue
        m = HANDOFF_BULLET.match(line)           # the same list-item shapes the summary cuts by
        if not m:
            continue
        indent = len(m.group(1).expandtabs(4))
        if skip is not None:
            if indent > skip:
                continue
            skip = None
        body = m.group(2)
        if _DONE.match(body):
            skip = indent
            body = _DONE.sub("", body).strip()
            if body:
                done.add(item_id(body))
            continue
        body = _BOX.sub("", body).strip()
        if not body:
            continue
        if kind == "done":
            done.add(item_id(body))
        elif item_id(body) not in seen:
            seen.add(item_id(body))
            out.append({"id": item_id(body), "kind": kind, "text": body})
    return {"items": out, "done": sorted(done)}


def items(text: str) -> list[dict]:
    return parse(text)["items"]


def diff(prev: list[dict], cur: list[dict]) -> dict:
    """What is new, gone or reworded since the earlier handoff. A reworded item is one gone and one new of the
    same kind that read much alike; anything less certain is reported as one gone plus one new, both texts shown."""
    prev_ids, cur_ids = {i["id"] for i in prev}, {i["id"] for i in cur}
    gone = [i for i in prev if i["id"] not in cur_ids]
    new = [i for i in cur if i["id"] not in prev_ids]
    changed, deadline = [], time.monotonic() + PAIR_SECONDS
    where = {"p": {i["id"]: k for k, i in enumerate(prev)}, "c": {i["id"]: k for k, i in enumerate(cur)}}
    toks: dict[str, set] = {}
    for n in list(new):
        if time.monotonic() > deadline:             # out of time: the rest read as one gone plus one new
            break
        best = _most_alike(n, [g for g in gone if g["kind"] == n["kind"]], where, toks)
        if best:
            changed.append({"id": n["id"], "before": best["text"], "after": n["text"], "kind": n["kind"]})
            gone.remove(best)
            new.remove(n)
    return {"added": new, "removed": gone, "changed": changed}


def _seq(i: dict) -> list:
    """What two items are compared as: their words (so a long item costs tens of steps, not hundreds), or, for
    text without spaces (Chinese), its first characters. Only the first SIM_CHARS characters count."""
    t = norm(i["text"])[:SIM_CHARS]
    w = t.split()
    return w if len(w) >= 4 else list(t[:120])


def _words(i: dict, cache: dict) -> set:
    if i["id"] not in cache:
        cache[i["id"]] = set(_seq(i))
    return cache[i["id"]]


def _most_alike(n: dict, cands: list[dict], where: dict, toks: dict) -> dict | None:
    """The candidate that `n` is a rewording of (similarity >= SIMILAR), or None. The candidates are ranked by a
    cheap shared-words score (ties: the one at the nearest place in its list, as a reworded item stays put), and
    the full comparison runs on the best few only, on the first SIM_CHARS characters."""
    if not cands:
        return None
    mine, here = _words(n, toks), where["c"].get(n["id"], 0)
    scored = []
    for g in cands:
        theirs = _words(g, toks)
        union = len(mine | theirs) or 1
        score = len(mine & theirs) / union
        if score >= SIMILAR / 2:
            scored.append((-round(score, 2), abs(where["p"].get(g["id"], 0) - here), g))
    sm = difflib.SequenceMatcher(None, autojunk=False)
    sm.set_seq2(_seq(n))
    best, top = None, 0.0
    for _, _, g in sorted(scored, key=lambda x: x[:2])[:PAIR_TRIES]:
        sm.set_seq1(_seq(g))
        if sm.real_quick_ratio() < SIMILAR or sm.quick_ratio() < SIMILAR:
            continue
        r = sm.ratio()
        if r >= SIMILAR and r > top:
            best, top = g, r
    return best

def compare(prev: dict, cur: dict, cur_text: str) -> dict:
    """`diff`, where an item the earlier handoff had and this one has finished (ticked or in a Done section) is
    `done`, and one still said somewhere in the text (prose, another section) is `mentioned`: neither is `removed`."""
    d = diff(prev["items"], cur["items"])
    done_ids, hay = set(cur["done"]), norm(cur_text)
    keep, done, mentioned = [], [], []
    for g in d["removed"]:
        (done if g["id"] in done_ids else mentioned if norm(g["text"]) in hay else keep).append(g)
    return {**d, "removed": keep, "done": done, "mentioned": mentioned}


def _lines(shown: str) -> set[str]:
    out = set()
    for line in shown.splitlines():
        m = HANDOFF_BULLET.match(line)
        out.add(norm(_BOX.sub("", (m.group(2) if m else line).strip())))
    return out


def missing(its: list[dict], shown: str) -> list[dict]:
    """The items that are not a whole line of `shown` (what the incoming assistant was given): list marker, box and
    spacing do not matter, but "ship" is not found inside "ship it on friday"."""
    lines = _lines(shown)
    return [i for i in its if norm(i["text"]) not in lines]


def _header(f: Path):
    """The `<!-- ccx:handoff ... -->` line of a handoff file, read from its first bytes only."""
    try:
        with f.open("r", encoding="utf-8", errors="replace") as fh:
            return project._HEAD.match(fh.read(300))
    except OSError:
        return None


def previous(hist: Path, name: str) -> Path | None:
    """The handoff to compare `name` with: the nearest older one that is either handed to the writer (to the writer,
    or to anyone, from somebody else) or from the same writer to the same reader. None when there is none: an
    unrelated handoff is not a comparison. Only the first line of each file is read."""
    files = sorted(hist.glob("*.md"), key=project._order)
    names = [f.name for f in files]
    if name not in names:
        return None
    idx = names.index(name)
    cur = _header(files[idx])
    if not cur:
        return None
    writer, reader = cur.group(1), cur.group(2)
    for f in reversed(files[max(0, idx - SCAN_BACK):idx]):
        m = _header(f)
        if not m:
            continue
        if (m.group(2) in (writer, "any") and m.group(1) != writer) or (m.group(1) == writer and m.group(2) == reader):
            return f
    return None


def dropped(prev_text: str, cur_text: str) -> list[dict]:
    """Decisions / constraints the earlier handoff had that this one neither carries, rewords, finishes nor
    mentions. Only decisions are compared. Nothing when this handoff has no list items at all (a free-form one
    cannot be judged)."""
    cur = parse(cur_text)
    if not cur["items"]:
        return []
    prev = parse(prev_text)
    before = {i["id"] for i in prev["items"]}
    cur_ids, hay = {i["id"] for i in cur["items"]} | set(cur["done"]), norm(cur_text)
    left = [g for g in prev["items"]
            if g["kind"] == "decision" and g["id"] not in cur_ids and norm(g["text"]) not in hay]
    if not left:
        return []
    new = [i for i in cur["items"] if i["kind"] == "decision" and i["id"] not in before]
    return diff(left, new)["removed"]

# ------------------------------------------------------------------ files next to the handoffs
def _sha(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def _write(path: Path, value: dict) -> None:
    try:
        from .relay_state import atomic_json
        atomic_json(path, value)
    except Exception:  # noqa: BLE001 — a record that cannot be written must never break a handoff or a start
        pass


def save(hist: Path, name: str, text: str) -> None:
    """Write `<handoff>.items.json` beside a new handoff. Best effort: the handoff itself never depends on it."""
    _write(hist / (Path(name).stem + ".items.json"), {"v": 2, "sha": _sha(text), **parse(text)})


def load(hist: Path, name: str, text: str) -> dict:
    """The parsed items of a handoff: from its list file when that is readable and still matches the text, else read
    again from the full text (an older handoff, a damaged or outdated list file, an edited handoff)."""
    try:
        d = json.loads((hist / (Path(name).stem + ".items.json")).read_text(encoding="utf-8"))
        if d.get("v") == 2 and d.get("sha") == _sha(text) and isinstance(d.get("items"), list) \
                and isinstance(d.get("done"), list):
            return {"items": d["items"], "done": d["done"]}
    except (OSError, ValueError, AttributeError):
        pass
    return parse(text)


def _shown_file(root: Path) -> Path:
    return root / ".ccx" / "handoff.shown.json"


def shown_record(root: Path) -> dict:
    try:
        d = json.loads(_shown_file(root).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def record(root: Path, me: str, results: list[tuple[str, int, list[dict], str]]) -> None:
    """Remember, per assistant and handoff file, how many items there were, which were not in the start text, and the
    handoff's content hash at that time (an edit afterwards makes the record unknown). Only the newest
    KEEP_RECORDS handoffs per assistant are kept."""
    rec = shown_record(root)
    mine = dict(rec[me]) if isinstance(rec.get(me), dict) else {}
    for name, total, miss, sha in results:
        mine[name] = {"total": total, "missing": [i["id"] for i in miss], "sha": sha}
    keep = sorted(mine, key=lambda n: project._order(Path(n)))[-KEEP_RECORDS:]
    rec[me] = {n: mine[n] for n in keep}
    _write(_shown_file(root), rec)


def clip(text: str, n: int = 110) -> str:
    text = " ".join(text.split())
    return text if len(text) <= n else text[:n - 1] + "…"


def note(entries: list[tuple[str, int, list[dict]]]) -> str:
    """The extra paragraph for the start text, or "" when every item is in it. `entries`: (file, how many items,
    the items not in the text). Says only what is true: these items are not in the text above."""
    flat = [(rel, i) for rel, _, miss in entries for i in miss]
    if not flat:
        return ""
    files = list(dict.fromkeys(rel for rel, _ in flat))
    lines = [f"[ccx: {len(flat)} item(s) of the handoff are not in the text above; read the full file "
             f"({', '.join(files)})]"]
    for rel, i in flat[:SHOW_MISSING]:
        lines.append(f"- ({i['id']}, {i['kind']}) {clip(i['text'])}")
    if len(flat) > SHOW_MISSING:
        lines.append(f"- … and {len(flat) - SHOW_MISSING} more")
    return "\n".join(lines)


def dropped_note(entries: list[tuple[str, list[dict]]]) -> str:
    """The paragraph for the start text naming decisions the previous handoff had and this one does not, or "".
    `entries`: (previous handoff file, its decisions that are missing here). At most SHOW_DROPPED are named."""
    flat = [(rel, i) for rel, gone in entries for i in gone]
    if not flat:
        return ""
    files = list(dict.fromkeys(rel for rel, _ in flat))
    lines = [f"[ccx: {len(flat)} decision/constraint item(s) in the previous handoff ({', '.join(files)}) are not in "
             "this one and not marked done. They may have been dropped on purpose; confirm before you act on this "
             "handoff:]"]
    for rel, i in flat[:SHOW_DROPPED]:
        lines.append(f"- ({i['id']}) {clip(i['text'])}")
    if len(flat) > SHOW_DROPPED:
        lines.append(f"- … and {len(flat) - SHOW_DROPPED} more (see the previous handoff)")
    return "\n".join(lines)


# ------------------------------------------------------------------ `ccx project status`
def report(root: Path, last: int = 5) -> list[dict]:
    """For each of the last handoffs: how many items, what changed since the one before, and, for each assistant
    it is for, whether its items were put in the start text. Never raises: a project status must still print."""
    try:
        return _report(root, last)
    except Exception as e:  # noqa: BLE001
        return [{"error": f"handoff items could not be checked: {type(e).__name__}"}]


def _report(root: Path, last: int) -> list[dict]:
    hist = root / ".ccx" / "handoffs"
    files = sorted(hist.glob("*.md"), key=project._order) if hist.exists() else []
    seen, shown, slim = project._seen(root), shown_record(root), _slim()
    out = []
    for idx in range(max(0, len(files) - last), len(files)):
        f = files[idx]
        text = f.read_text(encoding="utf-8", errors="replace")
        m = project._HEAD.match(text)
        cur = load(hist, f.name, text)
        its = cur["items"]
        row = {"file": f.relative_to(root).as_posix(), "from": m.group(1) if m else None,
               "to": m.group(2) if m else None, "items": len(its)}
        if not its:
            row["items_note"] = ("no list items under the decision / next / in-progress / open headings "
                                 "(hand-written or auto-assembled): no item-by-item check was made")
        prev = previous(hist, f.name)
        if prev is None:
            row["compared_with"] = None
            row["diff_note"] = "no earlier handoff from the other side or from the same writer to compare with"
        else:
            ptext = prev.read_text(encoding="utf-8", errors="replace")
            pre = load(hist, prev.name, ptext)
            row["compared_with"] = prev.relative_to(root).as_posix()
            if not pre["items"]:
                row["diff_note"] = "the earlier handoff has no list items: nothing to compare"
            else:
                d = compare(pre, cur, text)
                row["diff"] = {k: [{x: v for x, v in i.items() if x != "kind"} for i in d[k]]
                               for k in d if d[k] or k in ("added", "removed", "changed")}
                gone = dropped(ptext, text)
                if gone:
                    row["decisions_not_carried"] = [_short(i) for i in gone]
        row["start_text"] = _delivery(m, f.name, _sha(text), its, seen, shown, slim)
        out.append(row)
    return out


def _slim() -> bool:
    try:
        from .config import paths
        from .lead_slim import minimal_context_on
        return bool(minimal_context_on(paths()))
    except Exception:  # noqa: BLE001
        return False


def _was_shown(names, name: str, ts: str) -> bool:
    """The older `handoff.seen.json` formats: a list of file names, or (oldest) the last timestamp shown."""
    if isinstance(names, list):
        return name in names
    return isinstance(names, str) and bool(ts) and ts <= names


def _delivery(m, name: str, sha: str, its: list[dict], seen: dict, shown: dict, slim: bool) -> list[dict]:
    if not its:
        return []
    to, ts = (m.group(2), m.group(3)) if m else ("any", "")
    who = [to] if to != "any" else [a for a, rec in shown.items() if isinstance(rec, dict) and name in rec] \
        or [a for a, names in seen.items() if _was_shown(names, name, ts)] or ["any"]
    res = []
    for a in who:
        rec = (shown.get(a) or {}).get(name) if isinstance(shown.get(a), dict) else None
        if isinstance(rec, dict) and isinstance(rec.get("missing"), list):
            if rec.get("sha") not in (None, sha):
                res.append({"to": a, "status": "unknown: edited after it was shown"})
                continue
            gone = [i for i in its if i["id"] in rec["missing"]]
            res.append({"to": a, "status": "partly in the start text" if gone else "all in the start text",
                        "in_start_text": len(its) - len(gone), "not_in_start_text": [_short(i) for i in gone]})
        elif _was_shown(seen.get(a), name, ts):
            res.append({"to": a, "status": "unknown: shown before items were tracked"})
        else:
            why = ("slim session start is on: it does not put handoffs in the start text, the assistant is only "
                   "pointed at the file" if slim else
                   "no session start has shown it; a tool without a start hook is only told to read the file")
            res.append({"to": a, "status": "not in any start text yet", "in_start_text": 0,
                        "not_in_start_text": [_short(i) for i in its], "why": why})
    return res


def _short(i: dict) -> dict:
    return {"id": i["id"], "kind": i["kind"], "text": clip(i["text"])}
