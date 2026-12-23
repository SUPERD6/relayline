"""How an `agent:model:effort` text is cut (#1223). A model name may hold a colon (some providers name one `x:free`),
so cutting at the first two colons would hand the CLI `x` and call `free:medium` the effort. Two rules, used by every
place that reads such a text, so they cannot disagree:

- `split_rung`: a rung ccx built itself always ends with an effort, so the effort is the part after the LAST colon and
  the model is everything between the agent and it.
- `split_spec`: a text a person typed (`--lead`, `[roles]`, a review pin) may leave the effort out. The last part is
  the effort only when it is a known effort name; otherwise it belongs to the model. A model whose own last part is
  an effort name (`x:high`) therefore needs its effort written too (`x:high:medium`).

`parse_entry` / `parse_list` read security.allowed_models (#1059), which is `agent:model` only: an effort at the end is
refused there, not cut off."""
from __future__ import annotations

# the effort names ccx knows; roles.EFFORTS is this same set
EFFORT_NAMES = frozenset({"auto", "none", "low", "medium", "high", "xhigh", "max", "ultra", "default"})


def split_rung(rung: str) -> tuple[str, str, str]:
    """(agent, model, effort) of a rung with all three parts. ValueError when it has fewer than three."""
    agent, sep, rest = str(rung).partition(":")
    model, sep2, effort = rest.rpartition(":")
    if not sep or not sep2:
        raise ValueError(f"not an agent:model:effort rung: {rung!r}")
    return agent, model, effort


def split_spec(text: str) -> tuple[str, str, str | None]:
    """(agent, model, effort or None) of a typed `agent[:model[:effort]]`. The model may be empty."""
    agent, _, rest = str(text).partition(":")
    head, sep, tail = rest.rpartition(":")
    if sep and tail in EFFORT_NAMES:
        return agent, head, tail
    return agent, rest, None


def model_of(rung: str) -> str:
    """The model of a rung ccx recorded (`agent:model:effort`; a two-part `agent:model` is read too); "" when
    there is none."""
    agent, sep, rest = str(rung).partition(":")
    if not sep:
        return ""
    head, sep2, _ = rest.rpartition(":")
    return head if sep2 else rest


def parse_entry(entry) -> tuple[str, str]:
    """One "agent:model" text as (agent, model); ValueError says what is wrong with it."""
    if not isinstance(entry, str):
        raise ValueError(f"security.allowed_models: {entry!r} is not a text of the form agent:model")
    # #1223: a model name may hold ':' (`x:free`), so everything after the first colon is the model, except a last part
    # that is an effort name: that is still refused, as before (this list does not limit effort)
    agent, _, model = (x.strip() for x in entry.partition(":"))
    if ":" not in entry:
        raise ValueError(f"security.allowed_models: {entry!r} must be agent:model")
    segments = [x.strip() for x in model.split(":")]
    if len(segments) >= 2 and (segments[-1] in EFFORT_NAMES or not all(segments)):
        raise ValueError(f"security.allowed_models: {entry!r} has three parts; write agent:model "
                         "(this list does not limit effort)")
    if not agent:
        raise ValueError(f"security.allowed_models: {entry!r} has no agent before the colon")
    if not model:
        raise ValueError(f"security.allowed_models: {entry!r} has no model after the colon")
    return agent, model


def parse_list(items) -> list[tuple[str, str]]:
    """Every entry of the list as (agent, model); the first bad entry raises ValueError."""
    if not isinstance(items, (list, tuple)):
        raise ValueError("security.allowed_models must be a list of agent:model texts")
    return [parse_entry(x) for x in items]
