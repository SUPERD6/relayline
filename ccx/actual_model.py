"""Which model a pinned run's CLI really used (#917), from what it reported about itself. Read for pinned runs only.

Claude: the model with the most tokens in the result event's `modelUsage` (it may include the CLI's own sub-agents
and background models). An adapter with `used_model`: what that reads. Codex: the last `turn_context` model this
attempt wrote to the session's file, which is the locally configured model: a switch on the server side does not show.
Other CLIs: no source. None = could not be read, never a guess."""
from __future__ import annotations

from pathlib import Path

from .config import codex_home, loads_deep_safe

_TOKENS = ("inputTokens", "cacheCreationInputTokens", "cacheReadInputTokens", "outputTokens")
_REQUEST_TOKENS = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")


def read(cli: str, stdout: str, sid: str | None, since: float, resumed: bool, env: dict) -> str | None:
    """`resumed`: the attempt went on an earlier Claude session, whose `modelUsage` is the whole session's running
    total (#817), so only this call's own requests are counted. `env`: the sub-agent's environment."""
    try:
        if cli == "claude":
            return _claude(stdout, resumed)
        from .agents import NAMES, get
        if cli in NAMES and get(cli).used_model:
            return get(cli).used_model(stdout)
        if cli == "codex":
            home = env.get("CODEX_HOME")
            return _codex(sid, since, Path(home).expanduser() if home else codex_home())
    except Exception:  # noqa: BLE001 — a label on the record, never a reason to fail the run
        pass
    return None


def _events(stdout: str, marker: str):
    for line in stdout.splitlines():
        if marker in line:
            try:
                e = loads_deep_safe(line)
            except ValueError:
                continue
            if isinstance(e, dict):
                yield e


def _most(used: dict) -> str | None:
    return max(used, key=used.get) if used else None


def _claude(stdout: str, resumed: bool) -> str | None:
    used: dict[str, int] = {}
    if not resumed:
        for e in _events(stdout, '"modelUsage"'):
            if e.get("type") == "result" and isinstance(e.get("modelUsage"), dict):
                used = {m: sum(int((v or {}).get(k) or 0) for k in _TOKENS) for m, v in e["modelUsage"].items()}
        return _most(used)
    requests: dict[str, tuple[str, int]] = {}       # message id -> (model, tokens): one message spans several lines
    for e in _events(stdout, '"assistant"'):
        msg = e.get("message")
        if e.get("type") != "assistant" or e.get("parent_tool_use_id") or not isinstance(msg, dict):
            continue                                # its sub-agents' requests are not the pinned model's
        u = msg.get("usage")
        if msg.get("model") and isinstance(u, dict):
            requests[str(msg.get("id"))] = (msg["model"], sum(int(u.get(k) or 0) for k in _REQUEST_TOKENS))
    for model, tokens in requests.values():
        used[model] = used.get(model, 0) + tokens
    return _most(used)


def _codex(sid: str | None, since: float, home: Path) -> str | None:
    from .agents import codex_log
    from .usage import _ts, codex_rollouts
    model = None
    for f in codex_rollouts(home, f"rollout-*{sid}.jsonl") if sid else []:
        with f.open(encoding="utf-8", errors="replace") as fh:
            for line in fh:
                for e in _events(line, codex_log.TURN_MARK):
                    t = _ts(e.get("timestamp"))     # a resumed session's file holds the earlier turns too
                    if t is not None and t >= since and (named := codex_log.turn_model(e)) is not None:
                        model = named or None       # one that cannot be read is not the turn before's
    return model
