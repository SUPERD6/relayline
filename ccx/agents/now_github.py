"""One read of this project's GitHub PRs. Cache facts, never bodies or local links."""
from __future__ import annotations

import configparser
import hashlib
import json
import re
import subprocess
import time
from datetime import datetime, timezone

from .. import ghpriv, ledger, projects
from ..relay_state import atomic_json

WEEK = 7 * 86400
TTL = 300
LIMIT = 100
FIELDS = "number,title,headRefName,isDraft,state,mergedAt,updatedAt,body,statusCheckRollup,reviewDecision"


def _repo(root):
    # No git subprocess, config includes, hub board/intake repo or GH_REPO fallback.
    # Select the fetch URL only (a pushurl or a commented URL can point elsewhere).
    cfg = configparser.ConfigParser(interpolation=None, strict=False, allow_no_value=True, default_section="",
                                    inline_comment_prefixes=("#", ";"))
    cfg.read(root / ".git/config", encoding="utf-8-sig")
    remotes = [s for s in cfg.sections() if s.startswith('remote "')]
    origin = 'remote "origin"'
    if origin not in remotes:
        if len(remotes) != 1:
            return None
        origin = remotes[0]
    url = (cfg[origin].get("url") or "").strip('"')
    if not re.match(r"(?i)^(?:https?://|ssh://|git://|git@github\.com:)", url):
        return None
    key = projects._remote_key(url)
    if re.fullmatch(r"github\.com/[a-z0-9][a-z0-9-]*/(?!\.{1,2}$)[a-z0-9_.-]+", key):
        return key
    return None


def _ci(checks):
    # gh returns both CheckRun (status/conclusion) and StatusContext (state).
    results = {c.get("conclusion") or c.get("state") or c.get("status") for c in checks or []}
    if results & {"ERROR", "FAILURE", "CANCELLED", "TIMED_OUT", "ACTION_REQUIRED", "STARTUP_FAILURE", "STALE"}:
        return "failing"
    if results and results <= {"SUCCESS", "NEUTRAL", "SKIPPED"}:
        return "passing"
    return "pending"


def _fetch(repo, now):
    since = datetime.fromtimestamp(now - WEEK, timezone.utc).date()
    result = ghpriv.gh(["pr", "list", "-R", repo, "--state", "all", "--limit", str(LIMIT),
                        "--search", f"(is:open OR merged:>={since})", "--json", FIELDS], timeout=4)
    result.check_returncode()
    rows = json.loads(result.stdout)
    if not isinstance(rows, list):
        raise ValueError
    pulls = []
    for pr in rows:
        if pr["state"] not in ("OPEN", "MERGED"):
            continue
        merged = pr["state"] == "MERGED"
        stamp = pr["mergedAt"] if merged else pr.get("updatedAt")
        pulls.append({"number": pr["number"], "title": pr["title"], "branch": pr["headRefName"],
                      "draft": pr["isDraft"], "merged": merged,
                      "at": datetime.fromisoformat(stamp).timestamp() if stamp else None,
                      "ci": _ci(pr.get("statusCheckRollup")), "review": pr.get("reviewDecision") or None,
                      "refs": re.findall(r"(?i)\b(?:fixes|refs)\s+#([0-9]+)\b", pr.get("body") or "")})
    return {"pulls": pulls, "limited": len(rows) >= LIMIT}


def _references(items):
    # Extract once per local item, not once per PR. A similar title is never a match.
    for item in items:
        text = " ".join(str(item.get(k) or "") for k in ("title", "task", "next"))
        issues = set(re.findall(r"(?<![a-zA-Z0-9_/.-])#([0-9]+)(?![a-zA-Z0-9_])", text))
        tags = [re.escape(item[k]) for k in ("run_id", "queue_id") if item.get(k)]
        pattern = re.compile(r"(?<![a-zA-Z0-9])(?:" + "|".join(tags) + r")(?![a-zA-Z0-9])") if tags else None
        yield item, issues, pattern


def _links(pr, references):
    for item, issues, pattern in references:
        refs = sorted(issues.intersection(pr["refs"]))
        if refs or (pattern and pattern.search(pr["branch"])):
            yield {"source": item["source"], "run_id": item.get("run_id"), "queue_id": item.get("queue_id"), "issues": refs,
                   "task": item.get("task"), "message_id": item.get("message_id")}


def _row(pr, references):
    # A damaged cache must not break sorting or inject text into the card.
    if (type(pr["number"]) is not int or pr["ci"] not in ("passing", "pending", "failing")
            or (pr["at"] is not None and not ledger._is_finite_num(pr["at"]))):
        raise ValueError
    links = list(_links(pr, references))
    target = links[0] if len(links) == 1 else {}
    group = "running"
    if pr["merged"]:
        group = "merged"
    elif pr["ci"] == "failing":
        group = "stuck"
    elif pr["ci"] == "passing" and not pr["draft"]:
        group = "delivered"
    return {"source": "github", "group": group, "at": pr["at"], "title": pr["title"], "number": pr["number"],
            "branch": pr["branch"], "draft": pr["draft"], "merged": pr["merged"],
            "status": "merged" if pr["merged"] else "draft" if pr["draft"] else "ready",
            "facts": {"ci": pr["ci"], "review": pr["review"]}, "links": links,
            "run_id": target.get("run_id"), "queue_id": target.get("queue_id"), "worker": None, "next": None}


def collect(p, root, items, now, *, offline, refresh):
    try:
        repo = _repo(root)
        if not repo:
            return [], "not applicable"
        key = hashlib.sha256(repo.encode()).hexdigest()[:20]
        path = p.state / f"now-github-{key}.json"
        cached, fresh = {}, False
        try:
            cached = json.loads(path.read_text(encoding="utf-8"))
            fresh = 0 <= now - path.stat().st_mtime < TTL
        except (OSError, ValueError, RecursionError):
            pass
        data = cached
        source = "cached" if fresh else "stale"
        if not offline and (refresh or not fresh):
            try:
                data = _fetch(repo, now)
                source = "live"
            except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
                # Back off after a failed request too. Keep the last snapshot for --offline.
                data = {**cached, "failed": True}
            try:
                atomic_json(path, data, until=time.monotonic())
            except OSError:
                pass  # a read-only hub need not hide a live result
        if data.get("failed"):
            if not offline:
                return [], "unavailable"
            source = "stale"
        references = list(_references(items))
        rows = [_row(pr, references) for pr in data["pulls"] if not pr["merged"] or pr["at"] >= now - WEEK]
        return rows, "limited" if data["limited"] else source
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError, OverflowError, configparser.Error):
        return [], "unavailable"


def line(row, short):
    facts = row["facts"]
    linked = [link["queue_id"] or link["run_id"] or link["task"] or f"message #{link['message_id']}"
              for link in row["links"]]
    link = "linked: " + short(", ".join(linked)) if linked else "external, not linked"
    return (f"- PR #{row['number']} {short(row['title'])} · {short(row['branch'])} · {row['status']} · "
            f"CI {facts['ci']} · review {short(facts['review'] or 'none')} · {link}")
