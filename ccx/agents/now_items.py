"""Join item intent to this card's evidence, including runs hidden from the short card."""
from __future__ import annotations

from .. import progress

GROUPS = {"waiting-for-you": "waiting", "waiting": "external", "active": "running",
          "open": "queued", "done": "closed", "cancelled": "closed"}


def collect(p, root, entries, checkpoints):
    rows = progress.items(p, root)
    if not rows:
        return []
    evidence = {("task", ref): facts for ref, facts in checkpoints.items()}
    for entry in entries.values():
        row = entry.row
        for kind in ("run", "queue"):
            if not (ref := row.get(kind + "_id")):
                continue
            key = kind, ref
            # Two checkouts can both have q1. Never guess which reference was meant.
            evidence[key] = ({"status": row["status"], "facts": row["facts"]} if key not in evidence
                             else {"status": "ambiguous", "facts": {}})
    result = []
    for item in rows:
        status = item["status"]
        matches = []
        for link in item["links"]:
            key = link["kind"], link["ref"]
            if link["confirmed"] and key[0] in ("run", "queue", "task"):
                detail = evidence.get(key, {"status": "missing", "facts": {}})
                matches.append({"kind": key[0], "ref": key[1], **detail})
        row = dict(item, source="item", item_id=item["id"], group=GROUPS[status], evidence=matches)
        if status == "done" and not any(
                e["kind"] == "run" and e["facts"].get("check") == e["facts"].get("review") == "passed"
                for e in matches):
            row["warning"] = "claimed done, no evidence"
        result.append(row)
    return result


def line(row, short):
    parts = [f"- item {short(row['item_id'])}", short(row["title"]), row["status"], f"version {row['version']}"]
    if row.get("warning"):
        parts.append(row["warning"])
    if row["waiting_for"]:
        parts.append("waiting for " + short(row["waiting_for"]))
    if row["next"]:
        parts.append("next: " + short(row["next"]))
    for e in row["evidence"]:
        detail = [e["kind"], short(e["ref"], 64), e["status"]]
        for key in ("step", "check", "review"):
            if e["facts"].get(key) is not None:
                detail.append(f"{key} {short(e['facts'][key], 24)}")
        parts.append(" ".join(detail))
    return " · ".join(parts)
