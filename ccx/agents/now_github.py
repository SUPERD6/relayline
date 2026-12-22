"""Read open and recently merged GitHub PRs separately. Cache facts, never bodies or local links."""
from __future__ import annotations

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
OPEN_LIMIT = 100
MERGED_LIMIT = 30
INCOMPLETE = {"limited", "unavailable", "stale"}
FETCH_ERRORS = (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError, AttributeError,
                RecursionError, OverflowError)
FIELDS = "number,title,headRefName,isDraft,state,mergedAt,updatedAt,body,statusCheckRollup,reviewDecision"


def _literal(value):
    # Only a single literal, optionally quoted. Do not guess at escapes or joined strings.
    match = re.fullmatch(r'\s*(?:"([^"\\]+)"|([^\s"\\#;]+))\s*(?:[#;].*)?', value or "")
    if not match:
        raise ValueError("unsupported Git value")
    return match[1] or match[2]


def _direct_url(lines):
    # Only inspect the local declarations that can affect the fetch URL. Git allows
    # repeated keys (first fetch URL, *all* insteadOf prefixes) and bare boolean keys.
    remotes = {}
    rewrites = []
    section = name = None
    for line in lines:
        line = line.strip()
        if not line or line.startswith(("#", ";")):
            continue
        if line.endswith("\\") or "\0" in line:
            return None
        if line.startswith("["):
            header = re.fullmatch(r'\[([A-Za-z0-9.-]+)(?:[ \t]+"([^"\\]*)")?\]\s*(?:[#;].*)?', line)
            if not header:  # e.g. a setting on the same line as the section
                return None
            section, dot, _ = header[1].lower().partition(".")
            name = header[2]
            if section in ("include", "includeif"):
                return None
            if section == "remote":
                if dot or not name:  # only [remote "name"] unambiguously supplies the name here
                    return None
                remotes.setdefault(name, [])
            continue

        option = re.fullmatch(r"([A-Za-z][A-Za-z0-9-]*)\s*(?:=(.*)|[#;].*)?", line)
        if not option or not section:
            return None
        key, value = option[1].lower(), option[2]
        if section == "extensions" and key == "worktreeconfig":
            if _literal(value).lower() not in ("false", "off", "no", "0"):
                return None  # config.worktree could add origin. Never open it.
        elif section == "url" and key == "insteadof":
            rewrites.append(_literal(value))
        elif section == "remote" and key == "url":
            remotes[name].append(value)

    target = "origin"
    if target not in remotes:
        if len(remotes) != 1:
            return None
        target = next(iter(remotes))
    # An empty url can reset the list. Require a nonempty literal at every position.
    urls = [_literal(value) for value in remotes[target]]
    return urls[0] if urls and not urls[0].startswith(tuple(rewrites)) else None


def _repo(root):
    # No git subprocess, config includes, hub board/intake repo or GH_REPO fallback.
    gitdir = root / ".git"
    if gitdir.is_file():
        try:
            prefix, _, target = gitdir.read_text(encoding="utf-8").strip().partition(":")
            if prefix != "gitdir" or not target.strip():
                return None
            gitdir = (root / target.strip()).resolve(strict=True)
            common = gitdir / "commondir"
            if common.is_file():
                target = common.read_text(encoding="utf-8").strip()
                if not target:
                    return None
                gitdir = (gitdir / target).resolve(strict=True)
        except (OSError, ValueError, RuntimeError):
            return None
    try:
        with (gitdir / "config").open(encoding="utf-8-sig") as f:
            url = _direct_url(f)
    except (OSError, ValueError):
        return None
    if not url or not url.isascii() or re.search(r"[\s?#;]", url):
        return None
    if not re.match(r"(?i)^(?:https?://|ssh://|git://|git@github\.com:)", url):
        return None
    key = projects._remote_key(url)
    if re.fullmatch(r"github\.com/[a-z0-9][a-z0-9-]*/(?!\.{1,2}$)[a-z0-9_.-]+", key):
        return key
    return None


def _ci(checks):
    # gh returns both CheckRun (status/conclusion) and StatusContext (state).
    if checks == []:
        return "none"
    results = {c.get("conclusion") or c.get("state") or c.get("status") for c in checks or []}
    if results & {"ERROR", "FAILURE", "TIMED_OUT", "ACTION_REQUIRED", "STARTUP_FAILURE", "STALE"}:
        return "failing"
    # The rollup can include cancelled runs alongside newer checks with the same name.
    # A name alone cannot prove that the cancellation was superseded.
    if results and results <= {"SUCCESS", "NEUTRAL", "SKIPPED", "CANCELLED"}:
        return "cancelled" if "CANCELLED" in results else "passing"
    return "pending"


def _list_prs(repo, state, limit, *filters):
    result = ghpriv.gh(["pr", "list", "-R", repo, "--state", state, "--limit", str(limit),
                        *filters, "--json", FIELDS], timeout=4)
    result.check_returncode()
    rows = json.loads(result.stdout)
    if not isinstance(rows, list):
        raise ValueError
    pulls = []
    for pr in rows:
        if pr["state"] != state.upper():
            continue
        merged = pr["state"] == "MERGED"
        stamp = pr["mergedAt"] if merged else pr.get("updatedAt")
        if type(pr["number"]) is not int or type(pr["isDraft"]) is not bool or (merged and not stamp):
            raise ValueError
        pulls.append({"number": pr["number"], "title": pr["title"], "branch": pr["headRefName"],
                      "draft": pr["isDraft"], "merged": merged,
                      "at": datetime.fromisoformat(stamp).timestamp() if stamp else None,
                      "ci": _ci(pr.get("statusCheckRollup")), "review": pr.get("reviewDecision") or None,
                      "refs": re.findall(r"(?i)\b(?:fixes|refs)\s+#([0-9]+)\b", pr.get("body") or "")})
    return pulls, len(rows) >= limit


def _fetch(repo, now):
    opened, limited = _list_prs(repo, "open", OPEN_LIMIT)
    since = datetime.fromtimestamp(now - WEEK, timezone.utc).date()
    try:
        merged, capped = _list_prs(repo, "merged", MERGED_LIMIT, "--search", f"merged:>={since}")
    except FETCH_ERRORS:
        return {"pulls": opened, "limited": True}
    # A PR can merge between calls. Use its more recent state only once.
    # The merged list is capped on purpose (the 30 most recently created, shown only in --all/--json):
    # not incomplete, but said in merged_capped so a reader knows older merges may be missing.
    pulls = {pr["number"]: pr for pr in opened + merged}
    return {"pulls": list(pulls.values()), "limited": limited, "merged_capped": capped}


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
    if (type(pr["number"]) is not int or pr["ci"] not in ("passing", "pending", "failing", "cancelled", "none")
            or (pr["at"] is not None and not ledger._is_finite_num(pr["at"]))):
        raise ValueError
    if not isinstance(pr["refs"], list) or not all(
            isinstance(ref, str) and re.fullmatch(r"[0-9]+", ref) for ref in pr["refs"]):
        raise ValueError
    links = list(_links(pr, references))
    target = links[0] if len(links) == 1 else {}
    group = "running"
    if pr["merged"]:
        group = "merged"
    elif pr["ci"] in ("failing", "cancelled"):
        group = "stuck"
    elif pr["ci"] in ("passing", "none") and not pr["draft"]:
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
            return [], "not applicable", False
        key = hashlib.sha256(repo.encode()).hexdigest()[:20]
        path = p.state / f"now-github-{key}.json"
        cached, fresh = {}, False
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(record, dict):
                if isinstance(record.get("pulls"), list):
                    cached = record
                # Without a snapshot, only the failure marker starts the retry delay.
                failed_only = record.keys() == {"failed"} and record["failed"] is True
                if cached or failed_only:
                    fresh = 0 <= now - path.stat().st_mtime < TTL
        except (OSError, ValueError, RecursionError):
            pass
        data = cached
        source = "cached" if fresh else "stale"
        if not offline and (refresh or not fresh):
            try:
                data = _fetch(repo, now)
                source = "live"
            except FETCH_ERRORS:
                # The new mtime backs off retries without discarding the last good snapshot.
                data = {**cached, "failed": True}
            try:
                atomic_json(path, data, until=time.monotonic())
            except OSError:
                pass  # a read-only hub need not hide a live result
        if "pulls" not in data:
            return [], "unavailable", False
        if data.get("failed"):
            source = "stale"
        elif data["limited"] and source != "stale":  # old data is said first
            source = "limited"
        references = list(_references(items))
        rows = []
        for pr in data["pulls"]:
            if type(pr["merged"]) is not bool or type(pr["draft"]) is not bool:
                raise ValueError
            if not pr["merged"] or pr["at"] >= now - WEEK:
                rows.append(_row(pr, references))
        return rows, source, data.get("merged_capped") is True
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError, OverflowError):
        return [], "unavailable", False


def line(row, short):
    facts = row["facts"]
    ci = "includes cancellations" if facts["ci"] == "cancelled" else facts["ci"]
    linked = [link["queue_id"] or link["run_id"] or link["task"] or f"message #{link['message_id']}"
              for link in row["links"]]
    link = "linked: " + short(", ".join(linked)) if linked else "external, not linked"
    return (f"- PR #{row['number']} {short(row['title'])} · {short(row['branch'])} · {row['status']} · "
            f"CI {ci} · review {short(facts['review'] or 'none')} · {link}")
