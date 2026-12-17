"""Hand-off requirements, item by item (#1258).

A handoff is mostly lists: what was decided, what is next, what is half done, what is still open. This module
reads those list items out of a handoff, gives each a stable id, compares two handoffs, and checks which items
actually stand in the text the incoming assistant was given at session start.

What ccx can prove is only that: an item is, or is not, in the start text it produced. It cannot know that the
assistant read or understood it, so the words used are "in the start text" / "not in the start text", never
"received" or "read". When it cannot tell (no list items, no earlier handoff, shown before items were tracked) it
says so instead of reporting a clean result.
"""
from __future__ import annotations

import difflib
import hashlib
import json
import re
from pathlib import Path

from .project import HANDOFF_BULLET

# heading words -> kind; the first kind whose word is in the lower-cased heading wins
KINDS = (                      # decision / constraint headings are project.is_first_heading, the same as the summary
    ("next", ("next", "todo", "to-do", "下一步", "接下来", "待办")),
    ("progress", ("in progress", "stopped", "进行中", "停在")),
    ("open", ("open question", "未解决", "待解决", "问题", "未决定", "待决定", "undecided", "open decision",
              "pending decision")),
)
_DONE = re.compile(r"^\[[xX]\]\s*")
_BOX = re.compile(r"^\[ \]\s*")
SIMILAR = 0.6          # two items of one kind this alike, one gone and one new, count as one that was reworded
SHOW_MISSING = 12      # at most this many missing items are listed at session start; the rest are counted


def norm(text: str) -> str:
    return " ".join(text.lower().split()).strip(" .;。；")


def item_id(text: str) -> str:
    """The same sentence gets the same id in every handoff (case, spacing and end punctuation do not matter)."""
    return hashlib.sha1(norm(text).encode("utf-8")).hexdigest()[:8]


def kind_of(heading: str) -> str | None:
    from .project import is_first_heading
    if is_first_heading(heading):
        return "decision"
    low = heading.lower()
    for kind, words in KINDS:
        if any(w in low for w in words):
            return kind
    return None


def items(text: str) -> list[dict]:
    """The unfinished list items of the decision / next / in-progress / open sections, in file order.
    Finished `[x]` items are left out, as in the session-start summary; an empty list means "nothing to compare"."""
    out, seen, kind = [], set(), None
    skipping = False
    for line in text.splitlines():
        if line.startswith("## "):
            kind, skipping = kind_of(line), False
            continue
        if kind is None:
            continue
        m = HANDOFF_BULLET.match(line)           # the same list-item shapes the summary cuts by
        if not m:
            continue
        body = m.group(2)
        if _DONE.match(body):
            continue
        body = _BOX.sub("", body).strip()
        if not body or item_id(body) in seen:
            continue
        seen.add(item_id(body))
        out.append({"id": item_id(body), "kind": kind, "text": body})
    return out


def diff(prev: list[dict], cur: list[dict]) -> dict:
    """What is new, gone or reworded since the earlier handoff. A reworded item is one gone and one new of the
    same kind that read much alike; anything less certain is reported as one gone plus one new, both texts shown."""
    prev_ids, cur_ids = {i["id"] for i in prev}, {i["id"] for i in cur}
    gone = [i for i in prev if i["id"] not in cur_ids]
    new = [i for i in cur if i["id"] not in prev_ids]
    changed = []
    for n in list(new):
        best = max((g for g in gone if g["kind"] == n["kind"]), default=None,
                   key=lambda g: difflib.SequenceMatcher(None, norm(g["text"]), norm(n["text"])).ratio())
        if best and difflib.SequenceMatcher(None, norm(best["text"]), norm(n["text"])).ratio() >= SIMILAR:
            changed.append({"id": n["id"], "before": best["text"], "after": n["text"], "kind": n["kind"]})
            gone.remove(best)
            new.remove(n)
    return {"added": new, "removed": gone, "changed": changed}


def missing(its: list[dict], shown: str) -> list[dict]:
    """The items whose text is not in `shown` (what the incoming assistant was given)."""
    hay = norm(shown)
    return [i for i in its if norm(i["text"]) not in hay]


# ------------------------------------------------------------------ files next to the handoffs
def _sha(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def save(hist: Path, name: str, text: str) -> None:
    """Write `<handoff>.items.json` beside a new handoff. Best effort: the handoff itself never depends on it."""
    try:
        (hist / (Path(name).stem + ".items.json")).write_text(
            json.dumps({"v": 1, "sha": _sha(text), "items": items(text)}, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def load(hist: Path, name: str, text: str) -> list[dict]:
    """The items of a handoff: from its list file when that is readable and still matches the text, else read
    again from the full text (an older handoff, a damaged or outdated list file, an edited handoff)."""
    try:
        d = json.loads((hist / (Path(name).stem + ".items.json")).read_text(encoding="utf-8"))
        if d.get("v") == 1 and d.get("sha") == _sha(text) and isinstance(d.get("items"), list):
            return d["items"]
    except (OSError, ValueError, AttributeError):
        pass
    return items(text)


def _shown_file(root: Path) -> Path:
    return root / ".ccx" / "handoff.shown.json"


def shown_record(root: Path) -> dict:
    try:
        d = json.loads(_shown_file(root).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def record(root: Path, me: str, results: list[tuple[str, int, list[dict]]]) -> None:
    """Remember, per assistant and handoff file, how many items there were and which were not in the start text."""
    rec = shown_record(root)
    mine = rec.get(me) if isinstance(rec.get(me), dict) else {}
    for name, total, miss in results:
        mine[name] = {"total": total, "missing": [i["id"] for i in miss]}
    rec[me] = mine
    try:
        _shown_file(root).write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def clip(text: str, n: int = 110) -> str:
    text = " ".join(text.split())
    return text if len(text) <= n else text[:n - 1] + "…"


def note(entries: list[tuple[str, str, list[dict]]]) -> str:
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


# ------------------------------------------------------------------ `ccx project status`
def report(root: Path, last: int = 5) -> list[dict]:
    """For each of the last handoffs: how many items, what changed since the one before, and, for each assistant
    it is for, whether its items were put in the start text. Never raises: a project status must still print."""
    try:
        return _report(root, last)
    except Exception as e:  # noqa: BLE001
        return [{"error": f"handoff items could not be checked: {type(e).__name__}"}]


def _report(root: Path, last: int) -> list[dict]:
    from . import project
    hist = root / ".ccx" / "handoffs"
    files = sorted(hist.glob("*.md"), key=project._order) if hist.exists() else []
    seen, shown = project._seen(root), shown_record(root)
    out = []
    for idx in range(max(0, len(files) - last), len(files)):
        f = files[idx]
        text = f.read_text(encoding="utf-8", errors="replace")
        m = project._HEAD.match(text)
        its = load(hist, f.name, text)
        row = {"file": f.relative_to(root).as_posix(), "from": m.group(1) if m else None,
               "to": m.group(2) if m else None, "items": len(its)}
        if not its:
            row["items_note"] = ("no list items under the decision / next / in-progress / open headings "
                                 "(hand-written or auto-assembled): no item-by-item check was made")
        if idx == 0:
            row["compared_with"] = None
            row["diff_note"] = "no earlier handoff to compare with"
        else:
            p = files[idx - 1]
            ptext = p.read_text(encoding="utf-8", errors="replace")
            row["compared_with"] = p.relative_to(root).as_posix()
            pits = load(hist, p.name, ptext)
            if not pits:
                row["diff_note"] = "the earlier handoff has no list items: nothing to compare"
            else:
                d = diff(pits, its)
                row["diff"] = {k: [{x: v for x, v in i.items() if x != "kind"} for i in d[k]] for k in d}
        row["start_text"] = _delivery(m, f.name, its, seen, shown)
        out.append(row)
    return out


def _delivery(m, name: str, its: list[dict], seen: dict, shown: dict) -> list[dict]:
    if not its:
        return []
    to = m.group(2) if m else "any"
    who = [to] if to != "any" else [a for a, rec in shown.items() if isinstance(rec, dict) and name in rec] \
        or [a for a, names in seen.items() if isinstance(names, list) and name in names] or ["any"]
    res = []
    for a in who:
        rec = (shown.get(a) or {}).get(name) if isinstance(shown.get(a), dict) else None
        if isinstance(rec, dict) and isinstance(rec.get("missing"), list):
            gone = [i for i in its if i["id"] in rec["missing"]]
            res.append({"to": a, "status": "partly in the start text" if gone else "all in the start text",
                        "in_start_text": len(its) - len(gone), "not_in_start_text": [_short(i) for i in gone]})
        elif isinstance(seen.get(a), (list, str)) and (name in seen[a] or isinstance(seen[a], str)):
            res.append({"to": a, "status": "unknown: shown before items were tracked"})
        else:
            res.append({"to": a, "status": "not in any start text yet", "in_start_text": 0,
                        "not_in_start_text": [_short(i) for i in its],
                        "why": "no session start has shown it; a tool without a start hook is only told to read the file"})
    return res


def _short(i: dict) -> dict:
    return {"id": i["id"], "kind": i["kind"], "text": clip(i["text"])}
