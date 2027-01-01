"""How ccx reads one tool's own conversations (#1199 step 4): an adapter names a `Sessions` in its `sessions` field
("module:NAME"), and the core asks it here instead of spelling out tool names. A tool without one is not read: the
helpers below say so (`not_read`) and give nothing, never an error and never a zero that looks measured."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import agents
from .agents.base import _load
from .agents.codex_log import UNKNOWN_FORM


@dataclass(frozen=True)
class Sessions:
    """find(root, exclude, session=None, home=None, since_mtime=None, unread=None, compressed=False) -> Path | None:
        its newest main conversation in that folder (not a ccx sub-run, not one of its own sub-agents), or the one
        named `session`.
    read(path) -> dict: that conversation for a handoff, in transcript.read_*'s shape (agent, users, final, plan,
        files, failed, texts, ...).
    events(since, exclude, home=None, skipped=None, unread=None, compressed=False, memo=None) -> (usage events,
        quota samples): each turn since `since` as {"ts", "agent", "role", "session", "model", "usage"}; the samples
        are [] for a tool whose quota is not in its files.
    stream_floor(stdout) -> dict: what a stopped run surely spent, read from its output stream when its conversation
        cannot be read; None = its stream says nothing before the end.
    session_file(session, home=None) -> Path | None: a conversation's file by its id, wherever it is; None = found
        through `events` instead.
    last_turn(path, state_file=None) -> (usage, model, turns) | None: its last request, read from the end of the
        file (state_file keeps the offset between calls); None = not read this way (no per-turn hint).
    latest_user(path) -> str: the person's last message in that conversation, for a brief that carries their own
        words (delegate.user_words); None = not read.
    session_id(path) -> str: the id of the conversation in that file ("" when it cannot be told).
    has_session(session, compressed=False) -> bool: whether that conversation's file is there at all (a lead with no
        turns in a window sat idle, a real zero, only when it is); None = asked of `find` by its id.
    turn_parts: ccx.leadcost has a parser for its log format (`ccx lead --breakdown / --cache`, /api/leadcost);
        False = it says it cannot break that tool's turns down yet.
    recent(since, home=None) -> [(mtime, path)]: the person's own main conversations of any project that changed since
        `since` (not ccx sub-runs, not its own sub-agents), for what setup reads on a new hub; None = not listed.
    live_file(session, home=None) -> Path | None: the file of a conversation still being written, by its id, for the
        page's live view of a run; None = `session_file` is used.
    live_tokens(state, line) -> state: folds one line of that conversation's file into state["tokens"], the tokens so
        far, for the page's live view of a run (it starts from {"tokens": 0}; other keys are the reader's own). A plain
        function: its name and the file are the key the state is kept under. None = the page says live tokens are not
        supported for this tool.
    skill_loads(home, since) -> [(skill name, time)]: each time a shared skill was loaded in its conversations
        (`ccx skills stats`); None = ccx cannot count them for this tool.
    lost(start, end, exclude, session=None, compressed=False, memo=None) -> [file name]: files with usage between the
        two times that is there but in a form ccx does not know (#1564), only that conversation's and its own
        sub-agents' when named: their sum is unknown. None = the tool's reader does not tell. `lost_words`: what such a file has, for a sentence.
    last_answer(since, home=None) -> {"ok" / "failed" / "auth" / "spent" / "unsure": (time, quota window named or "")}:
        what the service last said in the person's own conversations since `since`: an answer; any error; a refused
        login; that the quota is used up; a refusal that may mean that (`ccx agents --now`). What came before the last answer is left out.
    by_request(session, cwd, since, home=None) -> (usage, [the usage of each request]): what that conversation used
        since `since`, while it is still being written, for `--max-usd` (ccx/livecap.py): a price can depend on the
        size of one request; None = recover.partial_usage, without the single requests.
    children(session, cwd, since, home, kids, unread=None) -> [(model or None for the conversation's own, usage, [the usage of each
        request] or None)]: the same for its own sub-agents, whose requests are not in its file. `kids` (a dict the
        caller keeps) is for a tool that only gives running totals: it reads there what was counted before, and
        writes there what it counts now. `unread`: a list that gets the ids of those whose usage cannot be read
        (#1564). None = ccx cannot see them for this tool."""
    find: Callable
    read: Callable
    events: Callable
    stream_floor: Callable | None = None
    session_file: Callable | None = None
    last_turn: Callable | None = None
    latest_user: Callable | None = None
    session_id: Callable | None = None
    has_session: Callable | None = None
    turn_parts: bool = False
    recent: Callable | None = None
    skill_loads: Callable | None = None
    live_file: Callable | None = None
    live_tokens: Callable | None = None
    lost: Callable | None = None
    lost_words: str = UNKNOWN_FORM
    last_answer: Callable | None = None
    by_request: Callable | None = None
    children: Callable | None = None


def of(agent: str) -> Sessions | None:
    """The reader of `agent`'s conversations, None when ccx cannot read them (or it is no adapter's name)."""
    return _load(agents.get(agent).sessions) if agent in agents.NAMES else None


def readable() -> tuple[str, ...]:
    """The tools whose conversations ccx reads, in the order of the list of agents."""
    return tuple(a.name for a in agents.all_adapters() if a.sessions)


def recent(agent: str, since: float, home: Path | None = None) -> list[tuple[float, Path]]:
    """`agent`'s own recent conversations (any project), [] for a tool whose reader lists none."""
    s = of(agent)
    return list(s.recent(since, home)) if s and s.recent else []


def last_answer(agent: str, since: float, home: Path | None = None) -> dict[str, tuple[float, str]]:
    """What the service last said to `agent` outside ccx (see `Sessions`); empty = not known."""
    s = of(agent)
    return s.last_answer(since, home) if s and s.last_answer else {}


def not_read(agent: str) -> str:
    """The line that says so, for a tool whose conversations are not read."""
    label = agents.get(agent).display() if agent in agents.NAMES else agent
    return f"ccx cannot read {label} sessions yet"


def find(agent: str, root: Path, exclude: set[str], session: str | None = None, **kw) -> Path | None:
    s = of(agent)
    return s.find(root, exclude, session, **kw) if s else None


def read(agent: str, path: Path) -> dict:
    s = of(agent)
    return s.read(path) if s else {}


def events(agent: str, since: float, exclude: set[str], **kw) -> tuple[list[dict], list[dict]]:
    s = of(agent)
    return s.events(since, exclude, **kw) if s else ([], [])


def lost(agent: str, start: float, end: float, exclude: set[str], session: str | None = None, **kw) -> list[str]:
    s = of(agent)
    return s.lost(start, end, exclude, session, **kw) if s and s.lost else []


def lost_words(agent: str) -> str:
    return s.lost_words if (s := of(agent)) else UNKNOWN_FORM


def stream_floor(agent: str, stdout: str) -> dict:
    s = of(agent)
    return s.stream_floor(stdout) if s and s.stream_floor else {}


def has_session(agent: str, session: str, compressed: bool = False) -> bool:
    """Whether `agent`'s conversation `session` has a file at all, asked of its own reader (False: not read)."""
    s = of(agent)
    if s is None:
        return False
    if s.has_session:
        return bool(s.has_session(session, compressed))
    return s.find(Path("."), set(), session) is not None


def breaks_down(agent: str) -> bool:
    """ccx.leadcost can split this tool's turns into their parts and find its cache breaks."""
    s = of(agent)
    return bool(s and s.turn_parts)


def cannot_break_down(agent: str) -> str:
    label = agents.get(agent).display() if agent in agents.NAMES else agent
    return f"ccx cannot break down {label} turns yet"
