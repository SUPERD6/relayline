"""Per-request numbers of one sub-agent attempt (B3 "fewer runs"): how many requests it made and how big each
request's input was. Display and accounting only; nothing here changes what a sub-agent does.

Why: a run's total input is mostly the same prefix (system prompt, tool definitions, instructions, the conversation
so far) re-sent on every request: Codex ~18-25k and Claude ~13-15k a request, about 5 requests a run, and every
re-check or fix round adds 3-5 more. So "how much did a change save" is answered by two numbers, not the total:
requests per run, and the input of one request (its prefix). m1h2 (2026-10-30) showed why: the total's median moved
-36% while the paired total was +8%, because the baseline had more fix rounds.

Sources, both written by the tools themselves (checked 2026-10-30 on Claude Code 2.1.309 and codex-cli 0.164.0):
- Claude: the stream-json stdout ccx keeps as runs/<id>/events.N.log. Each request is one `assistant` message
  whose `message.usage` has input_tokens + cache_creation_input_tokens + cache_read_input_tokens; a message spans
  several lines (one per content block), so it is counted once by message.id. The stream marks an Agent-tool
  helper's message with a non-null `parent_tool_use_id` (a transcript file uses `isSidechain`): those are the
  sub-agent's own helpers, not this conversation's requests, and are left out, as Codex children are (they write
  their own rollout files). So `requests` counts the run's own conversation only, while its token totals include
  children: two columns, two scopes, said on the page.
- Codex: `exec --json` prints only the turn's total, so the session's rollout file is read: codex-cli 0.164 writes
  a `token_usage_record` per request (payload.usage.input_tokens, cached part inside), with a timestamp, so one
  attempt's records are those since it began (recover._codex_attempt reads the same lines after a kill).
A run that cannot be read (older record, no session id, file gone, gemini / dsh) records nothing: no guess.

Which number to compare (review of 2026-10-30): the per-request inputs grow through a run (each request carries the
one before), so their median moves with the number of rounds, the very confounder m1h2 hit. The ruler is therefore
`first_input` (the first request of a fresh session: system prompt + tools + instructions + the task, what a leaner
start has to lower), `requests`, and the mean input per request; the median is kept per attempt for the record.

What the cache did (#1592): `repaid_tokens`, what had been sent before and was not read back from the cache (see
`repaid`), and `first_cached`, how much of `first_input` the cache already held. Records only, like the rest.
"""
from __future__ import annotations

import json
import os
import statistics
from pathlib import Path

# A request re-sends the whole conversation; what the last one sent should come back from the cache at about a tenth of
# the price. When this much of it did not, it was paid for in full again: over 5,000 tokens and over a tenth of the last
# request's input (the test of arXiv 2612.11850 for "the history was rewritten").
REPAID_MIN, REPAID_SHARE = 5_000, 0.1
KEEP = 200       # per-request inputs kept in run.json per attempt (a long session has fewer than this)


def activity_event(event: dict, tools: dict | None = None) -> list[dict]:
    """Read Codex exec JSON/rollout and Claude stream-json as display-only activity.

    No request/token accounting is changed. Missing event times and command exits stay unknown; tool output is
    untrusted text, never opened or executed. `tools` pairs Claude/rollout results with their calls across lines.
    """
    tools = tools if tools is not None else {}
    ts = event.get("timestamp") or event.get("ts")
    out = []

    def add(kind, text, **extra):
        out.append({"ts": ts, "kind": kind, "text": str(text or "")[:8000], **extra})

    def call(name, args, ident):
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except ValueError:
                args = {"input": args}
        args = args if isinstance(args, dict) else {}
        low = str(name).lower()
        kind = "command" if any(x in low for x in ("bash", "exec_command", "shell")) else (
            "read" if any(x in low for x in ("read", "glob", "grep", "search", "view")) else (
                "change" if any(x in low for x in ("edit", "write", "patch"))
                and low != "todowrite" else "tool"))                # a list of things to do is no file
        text = (args.get("command") or args.get("cmd") or args.get("file_path") or args.get("path")
                or args.get("input") or json.dumps(args, ensure_ascii=False))
        tools[ident] = {"kind": kind, "text": str(text), "tool": name}
        add(kind, text, tool=name, phase="started", call_id=ident, exit_code=None)

    def result(ident, body, error=False):
        import re
        prev = tools.get(ident, {"kind": "tool", "text": ident})
        code = body.get("exit_code") if isinstance(body, dict) else None
        text = json.dumps(body, ensure_ascii=False) if not isinstance(body, str) else body
        if code is None:
            match = re.search(r'(?:exit[_ ]code|Process exited with code)\s*[:=]?\s*(-?\d+)', text, re.I)
            code = int(match.group(1)) if match else None
        add(prev["kind"], prev["text"], tool=prev.get("tool"), phase="completed", call_id=ident,
            exit_code=code, error=bool(error), output=text[-8000:])

    typ = event.get("type")
    if typ in ("item.started", "item.updated", "item.completed"):
        item = event.get("item") or {}
        kind = item.get("type")
        if kind == "command_execution":
            add("command", item.get("command"), phase=typ.split(".")[-1], call_id=item.get("id"),
                exit_code=item.get("exit_code"), output=str(item.get("aggregated_output") or "")[-8000:])
        elif kind == "file_change":
            for change in item.get("changes") or []:
                add("change", change.get("path"), phase=typ.split(".")[-1], action=change.get("kind"))
        elif kind in ("agent_message", "reasoning"):
            add("message" if kind == "agent_message" else "reasoning", item.get("text"))
        elif kind == "mcp_tool_call":
            add("tool", item.get("tool"), phase=typ.split(".")[-1], output=str(item.get("result") or "")[-8000:])
    elif typ == "response_item":
        payload = event.get("payload") or {}
        if payload.get("type") in ("function_call", "custom_tool_call"):
            call(payload.get("name"), payload.get("arguments", payload.get("input")), payload.get("call_id"))
        elif payload.get("type") in ("function_call_output", "custom_tool_call_output"):
            result(payload.get("call_id"), payload.get("output"))
        elif payload.get("type") == "message" and payload.get("role") == "assistant":
            for block in payload.get("content") or []:
                if block.get("text"):
                    add("message", block["text"])
    elif typ in ("assistant", "user"):
        content = (event.get("message") or {}).get("content") or []
        if isinstance(content, str):
            if typ == "assistant":
                add("message", content)
        else:
            for block in content:
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "tool_use":
                    call(block.get("name"), block.get("input"), block.get("id"))
                elif block.get("type") == "tool_result":
                    result(block.get("tool_use_id"), block.get("content"), block.get("is_error"))
                elif typ == "assistant" and block.get("type") == "text":
                    add("message", block.get("text"))
    return out


def claude_inputs(lines) -> list[int]:
    """One entry per request of the main conversation, in order: the request's whole input (prefix)."""
    return [n for n, _ in _claude_pairs(lines)]


def _claude_pairs(lines) -> list[tuple[int, int | None]]:
    """`claude_inputs` with the part of each that came from the cache: (input, cached). None where the line does not say
    (a service behind Claude Code that reports no cache): unknown, not 0."""
    from .agents.claude import said_usage
    out = []
    for u in _own_usages(lines).values():
        fresh, write, _, cached, _ = said_usage(u)[0]
        out.append((int(fresh + write + cached), int(cached)
                    if isinstance(u, dict) and type(u.get("cache_read_input_tokens")) in (int, float) else None))
    return out


def claude_request_usages(lines) -> list[dict]:
    """One usage_dict per request of the main conversation (same selection and de-duplication by message.id as
    `claude_inputs`; a message repeated per content block keeps its last line). Used to price a request by its own
    prompt length (learn.price_usd `requests=`, #759); [] when the stream has none."""
    return list(_usages_by_id(lines).values())


def _usages_by_id(lines) -> dict:
    """`claude_request_usages` keyed by message id (a message without an id gets its position), in order."""
    from .agents.claude import said_usage
    from .cliparts import usage_dict
    return {k: usage_dict(*said_usage(u)[0]) for k, u in _own_usages(lines).items()}


def _own_usages(lines) -> dict:
    """The `usage` of each request of the main conversation as Claude Code wrote it, keyed as `_usages_by_id` says."""
    by_id: dict = {}
    order: list = []
    for line in lines:
        if '"assistant"' not in line or '"usage"' not in line:
            continue
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get("type") != "assistant" or e.get("isSidechain") or e.get("parent_tool_use_id"):
            continue
        m = e.get("message") or {}
        u = m.get("usage") if isinstance(m, dict) else None
        if not u or m.get("model") == "<synthetic>":
            continue
        key = str(m.get("id")) if m.get("id") is not None else len(order)
        if key not in by_id:
            order.append(key)
        by_id[key] = u
    return {k: by_id[k] for k in order}


def attempt_lines(stdout: str, sid: str | None, cwd: Path | str | None, since: float = 0.0,
                  home: Path | None = None) -> list[str]:
    """The assistant lines of ONE Claude attempt, for `claude_request_usages` / recover's sums (#813): the session's
    transcript rows stamped at or after `since` (the attempt's start, `time.time()` seconds), else `stdout`'s lines.

    The transcript is one file per session and a resumed session appends to it under the same session id, so the id
    cannot tell this attempt's messages from an earlier one's; the row's `timestamp` can. Rules, each tested:
    - `timestamp` is ISO 8601 as the CLI writes it (`...Z` or `+hh:mm`; a value with no offset is read as this
      machine's local time, like usage._ts); a row stamped before `since` is dropped, equal to `since` is kept;
    - a row with no usable timestamp (missing, not a string, unparseable) is kept: it cannot be shown to be old, and
      keeping it is what reading the whole file did before;
    - `since` of 0 (the default) keeps every row;
    - no transcript (ephemeral run, `sessions.archive=after_run` moved it, file missing, unreadable, a Windows path
      that cannot be opened), or no row left in the window: `stdout.splitlines()`, exactly what callers had before.
    The window has a lower bound only: it is right for the LATEST attempt of a session. Asking for an earlier attempt
    with its own start would also return every later attempt's rows.
    Never raises. Only assistant rows with a `usage` are returned, the only ones its callers read."""
    fallback = stdout.splitlines()
    if not (sid and cwd):
        return fallback
    try:
        return [line for t, line in _transcript(sid, cwd, home) if not since or t is None or t >= since] or fallback
    except Exception:  # noqa: BLE001 — a missing or odd transcript means "no transcript", never an error
        return fallback


def _transcript(sid: str, cwd: Path | str, home: Path | None):
    """Each assistant row with a `usage` of a Claude session's transcript: (its time or None, the line)."""
    from .config import claude_home
    from .transcript import claude_project_dirs
    from .usage import _scan_path, _ts
    root = Path(cwd)
    # `_scan_path`: a Windows path near the 260-character limit is opened with the long-path prefix (#820 review)
    f = next((d / f"{sid}.jsonl" for d in claude_project_dirs(root, home or claude_home())
              if os.path.exists(_scan_path(d / f"{sid}.jsonl"))), root / f"{sid}.jsonl")
    with open(_scan_path(f), "r", encoding="utf-8", errors="replace") as fh:
        text = fh.read()
    for line in text.splitlines():
        if '"assistant"' not in line or '"usage"' not in line:
            continue
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if isinstance(e, dict) and e.get("type") == "assistant":
            stamp = e.get("timestamp")
            yield _ts(stamp) if isinstance(stamp, str) else None, line


_SUM_KEYS = ("input_tokens", "cache_write_tokens", "cache_write_1h_tokens", "cached_input_tokens", "output_tokens")


def priced_requests(stdout: str, sid: str | None, cwd: Path | str | None, since: float, base: dict | None,
                    home: Path | None = None) -> list[dict]:
    """The per-request usages `learn.price_usd(requests=)` surcharges long prompts with (#811), for ONE Claude attempt.

    The stream-json `output_tokens` of an assistant message is a placeholder written when the message starts (264 /
    309 / 364 against 65,852 / 54,227 / 66,769 in `modelUsage`, three Haiku streams of the #811 review), so a long
    request's output surcharge was nearly all missed. The transcript's rows hold the final numbers, so the requests
    are taken from the attempt's window of the transcript (`attempt_lines`), merged by message id with the stream's:
    a message in both is taken from the transcript (same input, final output), one only in the stream is kept as the
    stream has it. The transcript can lack the last rows (a process killed hard, a late flush); without the merge the
    request they held, and its input surcharge, would drop out and the estimate could fall BELOW the old one. With
    it every field of every request is at least what the stream had, so the estimate never goes down.

    One check guards it: the window's main-conversation requests must not add up to more than `base`, the attempt's
    own totals (`modelUsage`, or its growth over the earlier total, #817), field by field. More than the total means
    the window took in rows that are not this attempt's, or the two sides count differently. Then the stream's own
    requests are used, exactly as before this change. Because the check holds, the surcharge cannot exceed
    (factor - 1) x the flat price of `base`, so the attempt stays between the flat price and "every request long".
    With no transcript `attempt_lines` returns the stream's lines and the result is the old one. Never raises."""
    stream = claude_request_usages(stdout.splitlines())
    try:
        if not base:
            return stream
        merged = _usages_by_id(stdout.splitlines())
        merged.update(_usages_by_id(attempt_lines(stdout, sid, cwd, since, home)))
        reqs = list(merged.values())
        for k in _SUM_KEYS:
            if sum(r.get(k, 0) or 0 for r in reqs) > (base.get(k, 0) or 0):
                return stream
        return reqs
    except Exception:  # noqa: BLE001 — only refines an estimate
        return stream


def codex_inputs(sid: str | None, since: float, home: Path | None = None) -> list[int]:
    """One entry per request the Codex session made since `since` (the attempt's start), from its rollout file; [] =
    unknown, also when one of them cannot be read (#1564)."""
    return [n for n, _ in _codex_pairs(sid, since, home)[1]]


def _codex_pairs(sid: str | None, since: float, home: Path | None) -> tuple[int | None, list[tuple[int, int | None]]]:
    """The input of the session's last request before `since` (None: there is none, or it cannot be read), and
    `codex_inputs` with the part of each that came from the cache: (input, cached), None where the record does not say."""
    if not sid:
        return None, []
    from .agents import codex_log
    from .config import codex_home
    from .usage import _ts, codex_rollouts
    out: list[tuple[float, int, int | None]] = []
    last: tuple[float, int | None] = (0.0, None)
    for f in codex_rollouts(home or codex_home(), f"rollout-*{sid}.jsonl"):
        try:
            lines = f.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            if codex_log.REQUEST_MARK not in line:
                continue
            try:
                e = json.loads(line)
            except ValueError:
                continue
            used, t = codex_log.request(e), _ts(e.get("timestamp"))
            if used is None or t is None:
                continue
            if t < since:
                last = max(last, (t, used.get("input")), key=lambda x: x[0])
                continue
            if not used:
                return None, []
            said = e["payload"]["usage"].get("cached_input_tokens") is not None
            out.append((t, used["input"], used["cached"] if said else None))
    return last[1], [(n, c) for _, n, c in sorted(out, key=lambda x: x[0])]


def _sent_before(sid: str | None, cwd: Path | str | None, since: float, home: Path | None) -> int | None:
    """The input of a Claude session's last request before `since`, from its transcript; None when it cannot be told."""
    if not (sid and cwd and since):
        return None
    last, sent = 0.0, None
    try:
        for t, line in _transcript(sid, cwd, home):
            if t is not None and last <= t < since and any(got := claude_inputs([line])):   # a helper's row is no request of it
                last, sent = t, got[0]
    except Exception:  # noqa: BLE001 - as attempt_lines: an odd transcript cannot tell, and costs the run nothing else
        return None
    return sent


def repaid(pairs: list[tuple[int, int]], before: int | None = None) -> int:
    """Tokens an attempt paid for in full although its conversation had already sent them: for each request, what the one
    before it had sent and this one did not read back from the cache (see REPAID_MIN). `before`: the input of the last
    request before this attempt, when it went on in a session; the cache is often gone by then. A request smaller by over a
    tenth than the one before is a shortened history (compaction), other text, and not counted.

    An estimate, usually low: small losses are left out. Too high when old text was dropped and more new text added in
    one step."""
    total = 0
    for now, cached in pairs:
        lost = min(now, before or 0) - cached
        if before is not None and now >= (1 - REPAID_SHARE) * before and lost > max(REPAID_MIN, REPAID_SHARE * before):
            total += lost
        before = now
    return total


def measure(cli: str, stdout: str, sid: str | None, since: float, fresh_session: bool = True,
            cwd: Path | str | None = None, home: Path | None = None) -> dict:
    """`fields` of one attempt, and what the cache did: `repaid_tokens`, and for an attempt that started its session
    `first_cached`, the part of `first_input` that was already in the cache. {} when the requests cannot be read, and
    without those two when one of them does not say what it read from the cache; without `repaid_tokens` too when it went
    on in a session and what that had sent cannot be told."""
    before, pairs = None, []
    if cli == "claude":
        pairs = _claude_pairs(stdout.splitlines())
        if pairs and not fresh_session:
            before = _sent_before(sid, cwd, since, home)
    elif cli == "codex":
        before, pairs = _codex_pairs(sid, since, home)
    out = fields([n for n, _ in pairs], fresh_session)
    if pairs and all(cached is not None for _, cached in pairs):
        if fresh_session or before is not None:
            out["repaid_tokens"] = repaid(pairs, before)
        if fresh_session:
            out["first_cached"] = pairs[0][1]
    return out


def fields(inputs: list[int], fresh_session: bool = True) -> dict:
    """What an attempt records: requests, prefix_tokens (median input of one), input_per_request (mean), the inputs
    themselves (capped), and first_input when the attempt started its session (a resumed session's first request
    already carries history, so it is no start-up measure)."""
    if not inputs:
        return {}
    out = {"requests": len(inputs), "prefix_tokens": int(statistics.median(inputs)),
           "input_per_request": int(sum(inputs) / len(inputs)), "request_inputs": inputs[:KEEP]}
    if fresh_session:
        out["first_input"] = int(inputs[0])
    return out


def run_fields(attempts: list[dict]) -> dict:
    """The ledger row's numbers: requests (all attempts), prefix_tokens (mean input per request over every request,
    weighted by each attempt's count), first_input (the first attempt that started a session), and where recorded its
    first_cached and the sum of the attempts' repaid_tokens, left out when one of them does not have it. {} when no attempt
    recorded requests; a malformed attempt is skipped, never an error (ledger.append must not fail a run)."""
    reqs, total, first = 0, 0, None
    cache: dict = {}
    again: list = []
    for a in attempts:
        try:
            n = int(a.get("requests") or 0)
            if n <= 0:
                continue
            per = a.get("input_per_request")
            if per is None:
                ins = [int(x) for x in a.get("request_inputs") or []]
                per = sum(ins) / len(ins) if ins else a.get("prefix_tokens")
            reqs += n
            total += n * int(per or 0)
            if first is None and a.get("first_input") is not None:
                first = int(a["first_input"])
                if a.get("first_cached") is not None:
                    cache["first_cached"] = int(a["first_cached"])
            again.append(None if a.get("repaid_tokens") is None else int(a["repaid_tokens"]))
        except (TypeError, ValueError):
            again.append(None)
            continue
    if not reqs:
        return {}
    if None not in again:                      # a sum of some of them would read as the whole run's
        cache["repaid_tokens"] = sum(again)
    return {"requests": reqs, "prefix_tokens": int(total / reqs) if total else None, "first_input": first, **cache}


_COST_STATE_SCAN = 16 * 1024 * 1024      # how far back from the end of a session file to look for its last cost-state


def _last_line_with(f: Path, marker: bytes, limit: int = _COST_STATE_SCAN) -> bytes | None:
    """The last line of `f` that contains `marker`, read from the end in blocks; None when none is within `limit`
    bytes of the end (a session file can be hundreds of MB, so it is never read whole)."""
    with open(f, "rb") as fh:
        fh.seek(0, 2)
        pos = fh.tell()
        floor = max(0, pos - limit)
        tail = b""
        while pos > floor:
            step = min(1 << 20, pos - floor)
            pos -= step
            fh.seek(pos)
            tail = fh.read(step) + tail
            parts = tail.split(b"\n")
            # parts[0] may be cut at the block's start: only trust it once the file's start is reached
            for line in reversed(parts[1:] if pos > 0 else parts):
                if marker in line:
                    return line
            tail = parts[0]
        return tail if marker in tail and pos == 0 else None


def session_total(sid: str | None, cwd: Path | str | None, home: Path | None = None) -> dict | None:
    """What a Claude session had counted when its last call ended (#817): the last `cost-state` line of its
    transcript, `{"usage": <usage_dict summed over models>, "cost_usd": totalCostUSD}`. `cost-state` is Claude
    Code's own bookkeeping (not a documented interface): it is what the CLI restores on `--resume`, and its n-th line
    matched the n-th call's cumulative `result` in all 8 attempts of 3 session chains checked (Claude Code 2.1.309 and
    2.1.316). None when anything is missing or odd (no id, no file, unreadable, no such line, a broken line, a
    non-number): the caller then keeps the numbers it has."""
    if not sid or not isinstance(sid, str):
        return None
    try:
        from .config import claude_home
        from .transcript import claude_project_dirs, claude_session_file
        h = home or claude_home()
        f = next((d / f"{sid}.jsonl" for d in (claude_project_dirs(Path(cwd), h) if cwd else [])
                  if (d / f"{sid}.jsonl").is_file()), None) or claude_session_file(sid, h)
        if f is None or not f.is_file():
            return None
        line = _last_line_with(f, b'"cost-state"')
        e = json.loads(line) if line else None
        if not isinstance(e, dict) or e.get("type") != "cost-state":
            return None
        cost, mu = e.get("totalCostUSD"), e.get("modelUsage")
        if isinstance(cost, bool) or not isinstance(cost, (int, float)) or not isinstance(mu, dict) or not mu:
            return None

        def tot(k: str) -> int:
            n = 0
            for v in mu.values():
                x = (v or {}).get(k, 0) or 0
                if isinstance(x, bool) or not isinstance(x, int):
                    raise ValueError(k)
                n += x
            return n
        from .cliparts import usage_dict
        return {"usage": usage_dict(fresh=tot("inputTokens"), write=tot("cacheCreationInputTokens"),
                                    write_1h=tot("cacheCreationEphemeral1hInputTokens"),
                                    cached=tot("cacheReadInputTokens"), out=tot("outputTokens")),
                "cost_usd": float(cost)}
    except (OSError, ValueError, TypeError, AttributeError):
        return None
