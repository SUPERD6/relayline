"""Who wrote a change (or answered for it in a review's fix round), over every attempt and every earlier run it goes on
from, and whether a review by some agent can count as independent of them. Read from the run records alone; when they do
not say, the answer is "unknown", never a guess."""
from __future__ import annotations

from typing import TYPE_CHECKING, NamedTuple

if TYPE_CHECKING:
    from .config import Paths
    from .request import Request


class Writer(NamedTuple):
    agent: str
    vendor: str


def _writer(attempt: dict, record: dict, provider: str | None = None) -> Writer | None:
    """A legacy adapter name identifies its vendor unless the run used that name for a provider."""
    from . import agents
    name, vendor = attempt.get("agent"), attempt.get("vendor")
    if not isinstance(name, str) or not name.strip():
        record["writer_history_incomplete"] = True
        # Keep a known vendor out of independent candidates without guessing a provider alias.
        # The empty key in prior_writer_vendors survives a resume even if this run is lost.
        return Writer("", vendor) if isinstance(vendor, str) and vendor.strip() else None
    if not isinstance(vendor, str) or not vendor.strip():
        if name == provider or name not in agents.NAMES or "vendor" in attempt:
            record["writer_history_incomplete"] = True
        vendor = agents.vendor(name)   # no current provider settings: a name can now mean another vendor
    return Writer(name, vendor)


def _prior_writer_rows(record: dict, names, saved):
    """Read old name-only summaries and vendor snapshots, including names missing from a partial list."""
    if (not isinstance(names, list) or not all(isinstance(n, str) for n in names)
            or not isinstance(saved, dict) or not all(isinstance(v, list) and v for v in saved.values())):
        record["writer_history_incomplete"] = True
    names = names if isinstance(names, list) else []
    saved = saved if isinstance(saved, dict) else {}
    for name in dict.fromkeys(n for n in (*names, *saved) if isinstance(n, str)):
        vendors = saved.get(name)
        if isinstance(vendors, list) and vendors:
            for vendor in vendors:
                yield {"agent": name, "vendor": vendor}
        else:
            yield {"agent": name}


# Old records can have a complete snapshot and both no-op flags even when Git trusted cached file stats.
# Record which content comparison actually succeeded, separately for each attempt and the chain boundary.
BASE_CONTENT_CHECK = "base-content-v1"
HANDOFF_CONTENT_CHECK = "handoff-content-v1"


def _checked_reset(source: dict, incomplete_base: bool) -> bool:
    return (not incomplete_base and source.get("writer_base_reset") is True
            and source.get("writer_base_reset_check") == BASE_CONTENT_CHECK)


def _failed_launch(a: dict) -> bool:
    # #392: a launch failure omits started_at. Old records can also lose that timestamp even
    # though the CLI ran. Retain the possible author if anything else records execution.
    if a.get("contributed") is not False or a.get("kind") not in (None, "error", "env", "user_stopped"):
        return False
    # Only launch metadata and empty runtime fields are consistent with a failed launch.
    # New kinds of execution evidence must not silently exempt a writer from review.
    launch = {"agent", "vendor", "tier", "rung", "model", "effort", "kind", "seconds", "error",
              "dispatch_id", "dispatch_phase", "receipt", "credential_guard", "env_rule", "env_withheld",
              "env_scrub", "env_note", "substituted_for"}
    if any(k in a for k in ("started_at", "first_event_at", "startup_seconds")):
        return False
    # A measured check can round to zero. Only an absent value means no time was recorded.
    if any(a.get(k) is not None for k in ("check_started_at", "check_seconds", "timeout_context")):
        return False
    return not any(value for key, value in a.items() if key not in launch)


def _contributing_attempts(source: dict, record: dict, *, incomplete_base: bool = False) -> list[dict]:
    """Latest first. An interrupted attempt can duplicate a saved one only if their identities agree."""
    from .metering import attempts_of
    attempts = attempts_of(source)
    raw = source.get("attempts", [])
    if not isinstance(raw, list) or len(attempts) != len(raw):
        record["writer_history_incomplete"] = True
    rows = []
    disputed = None
    if (cur := source.get("current")) is not None:
        cur = cur if isinstance(cur, dict) else {}
        n = cur.get("n")
        saved = raw[n] if isinstance(raw, list) and type(n) is int and 0 <= n < len(raw) else None
        provider = source.get("provider")
        if (not isinstance(saved, dict) or saved.get("agent") != cur.get("agent")
                or ("vendor" in cur and _writer(cur, record, provider) != _writer(saved, record, provider))):
            record["writer_history_incomplete"] = True
            rows.append(cur)
            disputed = saved  # conflicting identities also cast doubt on whose no-op this was
    reset = _checked_reset(source, incomplete_base)
    # An agent that answered a review's fix round speaks for the change, also when it only argued against the review and
    # left the files alone: it would judge its own answer. Only the answer that stood counts, the last one given.
    fix_round = isinstance(source.get("review_round"), int) and source["review_round"] >= 1
    answered = next((a for a in reversed(attempts) if a.get("ok") is True), None) if fix_round else None
    for a in reversed(attempts):
        if a is answered and a.get("contribution_check") == HANDOFF_CONTENT_CHECK:
            rows.append(a)
            continue
        if a.get("contributed") is False and a is not disputed:
            check = a.get("contribution_check")
            # Comparing the full tree before and after this attempt does not need the original base.
            if _failed_launch(a) or check == HANDOFF_CONTENT_CHECK or (reset and check == BASE_CONTENT_CHECK):
                continue
        rows.append(a)
    return rows


def own_attempts(record: dict) -> list[dict]:
    """This run's own attempts that may have changed the files, oldest first: {agent, vendor, handover_tree,
    handover_ignored}, the last two as workspace.handover_border read them when it took over from another
    company's agent (None: not known)."""
    out = []
    for a in reversed(_contributing_attempts(record, record)):
        if w := _writer(a, record, record.get("provider")):
            out.append({"agent": w.agent, "vendor": w.vendor, **{k: a.get(k) for k in ("handover_tree", "handover_ignored")}})
    return out


def inherit_writers(p: Paths, record: dict, prev: dict, snap: dict | None) -> None:
    """Collect the attempts covered by the review base, including links predating prior_writers."""
    from .autonomy import _resumed
    from .printed import _is_run_id
    from .workspace import has_content_baseline, run_snapshot

    if snap is not None and "chain_from" not in snap:
        return                          # fresh base, including a chain broken by an intervening edit
    base = snap if snap is not None else run_snapshot(p, record)
    if base is None:
        return                          # no base at all (no git): there is no diff to review either
    incomplete_base = not has_content_baseline(base)
    root = (snap or {}).get("chain_from")
    seen = set()
    history: dict[str, list[str]] = {}
    summaries = []
    reached_base = False

    def remember(row: dict, provider: str | None = None, *, summary: bool = False) -> None:
        writer = _writer(row, record, provider)
        if not writer:
            return
        vendors = history.setdefault(writer.agent, [])
        if writer.vendor not in vendors:
            if summary:  # A saved identity missing from the attempts is itself evidence of a gap.
                record["writer_history_incomplete"] = True
            vendors.append(writer.vendor)
        # Keep the old name-only form for legacy chains. In mixed chains keep *all* vendors for each name.
        if "vendor" in row:
            record["prior_writer_vendors"] = history

    for _ in range(100):
        rid = prev.get("run_id")
        if not _is_run_id(rid) or rid in seen:
            break
        seen.add(rid)
        # A link with no snapshot can inherit the first earlier one, even when named as the chain's start.
        if root is None or (rid == root and prev.get("resumed_from")):
            inherited = run_snapshot(p, prev, depth=1)
            root = inherited.get("chain_from", rid) if isinstance(inherited, dict) else None
        if not prev.get("attempts") or prev.get("writer_history_incomplete"):
            record["writer_history_incomplete"] = True
        cur = prev.get("current")
        if cur is not None and (not isinstance(cur, dict) or prev.get("to") != cur.get("agent")):
            # Older records wrote the next target before replacing current.
            remember({"agent": prev.get("to")}, prev.get("provider"))
        for row in _contributing_attempts(prev, record, incomplete_base=incomplete_base):
            remember(row, prev.get("provider"))
        if rid == root or _checked_reset(prev, incomplete_base):
            reached_base = True
            break  # keep newer summaries, never the summary from before this boundary
        summaries.append((prev.get("prior_writers", []), prev.get("prior_writer_vendors", {})))
        parent = prev.get("resumed_from")
        prev, why = _resumed(p, rid, parent)
        if why or not prev or prev.get("run_id") != parent:
            break
    if not reached_base:
        record["writer_history_incomplete"] = True
    # Reconcile only summaries collected on this side of the review base or last reset.
    for names, saved in summaries:
        for row in _prior_writer_rows(record, names, saved):
            remember(row, summary=True)
    record["prior_writers"] = [name for name in history if name]


def _recorded_writers(record: dict, rows: list[dict]) -> tuple[Writer, ...]:
    """Distinct contributors to the files, using the vendors recorded when they wrote them."""
    writers = {}
    for a in rows:
        if w := _writer(a, record, record.get("provider")):
            writers[w] = None
    for row in _prior_writer_rows(record, record.get("prior_writers", []), record.get("prior_writer_vendors", {})):
        if w := _writer(row, record):
            writers[w] = None
    return tuple(writers)


def implementation_writers(req: Request | None, record: dict, cfg: dict) -> tuple[Writer, ...]:
    """Before the first attempt, the requested worker is the only routing hint."""
    from . import agents
    default = record.get("agent") or record.get("to") or (req.provider or req.to if req else "")
    rows = _contributing_attempts(record, record)
    return _recorded_writers(record, rows) or (Writer(default, agents.vendor(default, cfg)),)


def _returning_reviewer(result: dict) -> dict | None:
    """Use the same final attempt for the receipt and the independence check."""
    attempts = result.get("attempts", [])
    if not isinstance(attempts, list):
        return None
    last = attempts[-1] if attempts else {}
    if not isinstance(last, dict):
        return None
    if result.get("ok"):
        # Older receipts may omit either status flag. Empty diagnostics are normal, but
        # a failure in the final attempt is inconsistent with a successful answer.
        if last.get("ok", True) is not True or last.get("kind", "ok") != "ok":
            return None
        # #1677: a reset time next to a stated success is when the usage window ends, not a refusal
        signs = ("error", "auth_problem", "stalled", "recovered") + (
            () if last.get("ok") is True and last.get("kind") == "ok" else ("retry_after",))
        if (any(last.get(k) for k in signs)
                or last.get("timeout_context") is not None or _failed_launch(last)):
            return None
    actual = result.get("agent") or last.get("agent")
    if not isinstance(actual, str) or not actual.strip() or last.get("agent", actual) != actual:
        return None
    return {**last, "agent": actual}


def reviewer_receipt(requested: str, result: dict) -> dict[str, str]:
    """Keep the agent:model:effort format without assigning another agent the requested model."""
    from .rungs import split_rung
    last = _returning_reviewer(result)
    if last is None:
        by = "unknown:unknown:unknown" if result.get("ok") else requested
    else:
        agent, model, effort = split_rung(requested)
        if agent != last["agent"]:
            model = effort = "unknown"
        model = last.get("model") or result.get("model") or model
        effort = last.get("effort") or result.get("effort") or effort
        by = f"{last['agent']}:{model}:{effort}"
    from .agents import not_proven
    unseen = not_proven(by.split(":")[0])          # a reviewer the person named: that it stops at read-only is all we know
    return {"by": by, **({"requested_by": requested} if by != requested else {}),
            **({"reviewer_not_proven": unseen} if unseen else {})}


def writer_vendor(agent: str, writers: tuple[Writer, ...], cfg: dict, result: dict | None = None, *,
                  wrote_tests: bool = False) -> bool | None:
    """True for any overlap. None when the returned review cannot establish independence."""
    from . import agents
    if result is None:
        vendor = agents.vendor(agent, cfg)  # selecting a candidate
        return any(w.vendor == vendor for w in writers)
    same, unknown = review_overlap(writers, result, wrote_tests=wrote_tests)
    return None if unknown else same


def review_overlap(writers: tuple[Writer, ...], result: dict, *, wrote_tests: bool) -> tuple[bool, bool]:
    """Return known overlap and incomplete evidence separately. Both can hold at the same time."""
    evidence = dict(result)
    rows = _contributing_attempts(result, evidence)
    last = _returning_reviewer(result)
    # An unidentified answer does not erase another attempt's known test authorship.
    reviewer = _writer(last, evidence, result.get("provider")) if last is not None else None
    authors = ()
    if wrote_tests:
        # Tests can survive a failed attempt. The person returning the verdict matters even if
        # they made no edits. A legacy receipt may have only that agent and no attempts field.
        if "attempts" not in result and last is not None:
            rows = [last]
        # A conflicting in-progress identity makes this review uncertain. Only saved
        # attempts and prior writer history establish an actual overlap.
        confirmed = [a for a in rows if a is not result.get("current")]
        authors = _recorded_writers(evidence, confirmed)
    vendors = {w.vendor for w in writers}
    same = (reviewer is not None and reviewer.vendor in vendors) or any(w.vendor in vendors for w in authors)
    unknown = reviewer is None or (wrote_tests and not authors) or bool(evidence.get("writer_history_incomplete"))
    return same, unknown


UNKNOWN_WRITERS_NOTE = ("not counted as an independent review: the run records do not identify all vendors "
                        "involved in writing and reviewing the change")
