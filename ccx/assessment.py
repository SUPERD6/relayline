"""Read-only interpretation of stored run evidence. Never executes a check or grants an action."""
from __future__ import annotations

import re


def positive_self_report(text: object) -> bool:
    """Narrow compatibility rule for provisional learning and session retention only.

    This field is free prose. Never use a substring (e.g. "passed" in "some passed, others failed"),
    and never turn it into a check result, a verdict, or permission to merge.
    """
    if not isinstance(text, str):
        return False
    return bool(re.fullmatch(
        r"(?:(?:python -m )?pytest(?: -q)? |tests? )?(?:pass(?:ed)?|ok|通过)"
        r"|(?:0 failed, )?[1-9][0-9]* passed(?:, 0 failed)?",
        text.strip().casefold()))


def check_status(record: dict) -> str:
    """Historical check result, independent of execution, review and the lead's decision."""
    check = record.get("check")
    kind = record.get("kind")
    if kind in ("check_failed", "check_baseline_failed"):
        return "failed"
    if kind == "check_broken":
        return "broken"
    if check is None:
        return "missing"
    if not isinstance(check, dict) or check.get("stopped") or check.get("started") is False:
        return "unknown"
    if check.get("broken") or check.get("status") == "check_broken":
        return "broken"
    if check.get("passed") is False or check.get("status") == "check_failed":
        return "failed"
    code = check.get("exit")
    if code is not None and type(code) is not int:
        return "unknown"
    if code:
        return "failed"
    if check.get("passed") is not True or check.get("status") not in (None, "ok", "passed", "pass", "done"):
        return "unknown"
    covers = check.get("covers") or {}
    if not isinstance(covers, dict):
        return "unknown"
    # covers.unknown is normal for every non-Python command. It describes test discovery,
    # not the exit status of the command the person explicitly requested.
    if (check.get("weak") or check.get("unchanged_tree") or check.get("basis_changed")
            or covers.get("basis_changed")):
        return "weak"
    if kind == "ok_self_checked" or check.get("basis") or covers.get("self_authored"):
        return "self_checked"
    return "passed"


def review_status(record: dict) -> str:
    review = record.get("review")
    if record.get("kind") in ("review_issues", "review_failed"):
        return "issues"
    # The skip-when-clean policy records unmet conditions even when a real review follows.
    skip = record.get("review_skip")
    if skip and (not isinstance(skip, dict) or skip.get("stopped")):
        return "not-run"
    if review is None:
        return "unknown" if skip else "missing"
    if not isinstance(review, dict):
        return "unknown"
    verdict = review.get("verdict")
    if verdict in ("fail", "issues"):
        return "issues"
    if verdict in ("skipped", "not-run"):
        return verdict
    if (verdict != "pass" or review.get("error") or review.get("downgraded")
            or review.get("status", "done") != "done"):
        return "unknown"
    return "passed"


def assess(record: dict, *, current_tree: str | None = None) -> dict:
    """Keep separate facts for the UI. Missing version information never means that the tree matches."""
    result = record.get("result")
    delivery = result.get("status") if isinstance(result, dict) else None
    verdict = record.get("verdict")
    decision = "pending"
    if isinstance(verdict, dict) and isinstance(verdict.get("ok"), bool):
        decision = "provisional" if verdict.get("soft") else ("accepted" if verdict["ok"] else "rejected")
    checked = record.get("checked_tree")
    revision = "unknown"
    if current_tree and isinstance(checked, str) and checked:
        revision = "same" if checked == current_tree else "changed"
    return {"version": 1, "execution": record.get("state") or "unknown", "delivery": delivery or "unknown",
            "check": check_status(record), "review": review_status(record), "decision": decision,
            "revision": revision}
