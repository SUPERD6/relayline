"""Quota schema 1. Only numbers, vendors and window names leave this module."""
from ... import agents
from ...quota import _finite

schema = 1
NAME_MAX = 64


def collect(ctx):
    from ...ui import quota_view
    sources = {}
    raw = quota_view(ctx.reader, wait=True, sources=sources)
    if not isinstance(raw, list):
        raise ValueError
    rows = []
    for row in raw:
        if row.get("read_error"):
            raise OSError
        if row.get("loading"):
            return {"loading": True}
        vendor = row["agent"]
        minutes = row.get("minutes")
        rows.append({"vendor": vendor, "window": row["window"] and row["window"][:NAME_MAX], "used": row["used"],
                     "resets_at": row["resets_at"], "read_at": row["read_at"],
                     "minutes": minutes if _finite(minutes) and minutes > 0 else None,
                     "skipped": sources[vendor]["bad_lines"]})
    return {"rows": rows, "sources": {k: v["state"] for k, v in sources.items()}}


def state(data):
    if data == {"loading": True}:
        return "loading"
    rows, sources = data["rows"], data["sources"]
    if (set(data) != {"rows", "sources"} or not isinstance(rows, list) or not isinstance(sources, dict)
            or set(sources) != set(agents.quota_readers()) or {r["vendor"] for r in rows} != set(sources)
            or any(s not in ("ok", "partial", "empty", "unreadable") for s in sources.values())):
        raise ValueError
    for r in rows:
        if (set(r) != {"vendor", "window", "used", "resets_at", "read_at", "minutes", "skipped"}
                or not isinstance(r["window"], str | None)
                or any(r[k] is not None and not _finite(r[k]) for k in ("used", "read_at", "resets_at", "minutes"))
                or (r["used"] is not None and r["used"] < 0)
                or type(r["skipped"]) is not int or r["skipped"] < 0):
            raise ValueError
    if any(r["used"] is not None for r in rows):
        return "ok"                 # one vendor's broken files must not freeze the other's numbers; sources names it
    return "read_error" if "unreadable" in sources.values() else "unknown"


def retained(last, current):
    """An old snapshot must not report 'empty' for a source which has since become unreadable."""
    return {**last, "sources": current["sources"]}
