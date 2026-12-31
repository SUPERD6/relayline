"""Pictures given with a task (`ccx run --image FILE`). They are copied into the run's folder at the start, so that a retry, another
AI that takes the job over, its review and a later `ccx resume` have them too, wherever the file is by then. The record says
which ones there are (`pictures`) and which each attempt was sent (`attempts[].pictures`). How they reach a tool is its
adapter's `add_pictures`."""
from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from pathlib import Path

from . import agents, metering
from .config import Paths, paths, provider_of
from .jsonfile import atomic_json, read_json
from .printed import file_name, is_run_id
from .userfile import user_file

OPTION = "--image"
FOLDER = "pictures"                      # in the run's folder
LEFT = "given.json"                      # in there: what the command that `--bg` detached has read already
# below what the services take (Claude's, 2026-12-31: 10 MB for one in base64, stricter rules over 20 in a request, 32 MB in all)
MOST, ONE_MAX, ALL_MAX = 20, 5_000_000, 20_000_000
ASK = "If the work depends on one, say so in open_questions instead of guessing what is in it."
STARTS = ((b"\x89PNG\r\n\x1a\n", "png"), (b"\xff\xd8\xff", "jpg"), (b"GIF87a", "gif"), (b"GIF89a", "gif"))


@dataclass(frozen=True)
class Picture:
    name: str                            # as the person's file is called
    ending: str = ""
    data: bytes | None = None            # None: the copy that a run before this one had is gone
    at: tuple = ()                       # what its row says of the conversations it is in: ("session", id), ("told", id)


def kind(data: bytes) -> str | None:
    """What it is by its first bytes, whatever the file is called; None: none of those that every tool takes."""
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return next((ending for start, ending in STARTS if data.startswith(start)), None)


def read(files) -> list[Picture]:
    """The files the person named, or one sentence about the first that cannot go along."""
    out = []
    for f in map(Path, files or ()):
        name = file_name(f.name)
        with user_file(f, OPTION):
            if f.exists() and not f.is_file():
                raise ValueError(f"{OPTION}: {name} is not a file")
            with open(f, "rb") as at:
                data = at.read(ONE_MAX + 1)
        ending = kind(data)
        if not ending:
            raise ValueError(f"{OPTION}: {name} is not a picture that can be sent along (PNG, JPEG, GIF and WebP can)")
        if len(data) > ONE_MAX:
            raise ValueError(f"{OPTION}: {name} is larger than {ONE_MAX // 1_000_000} MB: make it smaller")
        out.append(Picture(name, ending, data))
    return _fit(out)


def _fit(pictures: list[Picture]) -> list[Picture]:
    """Each once; not more than goes into one message."""
    out: dict[bytes, Picture] = {}
    for x in pictures:
        out.setdefault(x.data or x.name.encode("utf-8", "replace"), x)
    if len(out) > MOST or sum(len(x.data or b"") for x in out.values()) > ALL_MAX:
        raise ValueError(f"too many pictures for one job: at most {MOST}, and {ALL_MAX // 1_000_000} MB together")
    return list(out.values())


def named(a) -> list[Picture]:
    """Those of `--image` on this command line, read once: what a yes was given for is what is sent."""
    if (agreed_to := (getattr(a, "_grant_files", None) or {}).get("image")) is not None:
        return agreed_to
    if getattr(a, "_pictures", None) is None:
        here = left(os.environ.get("CCX_RUN_ID")) if getattr(a, "image", None) else None
        a._pictures = read(getattr(a, "image", None)) if here is None else here
    return a._pictures


def leave(run_dir: Path, pictures: list[Picture]) -> None:
    """For the detached half of `--bg`: the file may be another picture by the time that it looks."""
    if pictures:
        rows = keep(run_dir, pictures)
        atomic_json(run_dir / FOLDER / LEFT, rows)


def left(rid: str | None) -> list[Picture] | None:
    """What `leave` put there for this run; None: nothing. Raises when one of them cannot be read any more."""
    if not is_run_id(rid):
        return None
    p = paths()
    rows, why = read_json(p.runs / str(rid) / FOLDER / LEFT)
    if why:                                                     # never without them and without a word
        raise ValueError(f"{OPTION}: which pictures were given cannot be read any more ({why}), so nothing was started: give the command again")
    if rows is None:
        return None
    out = of(p, {**rows, "run_id": rid})
    if gone := [x.name for x in out if not x.data]:
        raise ValueError(f"{OPTION}: the copy of {', '.join(gone)} cannot be read any more, so nothing was started: give the command again")
    return out


def rows_of(record: dict | None) -> list[dict]:
    rows = (record or {}).get("pictures")
    return [x for x in rows if isinstance(x, dict) and isinstance(x.get("name"), str)] if isinstance(rows, list) else []


def of(p: Paths, record: dict | None) -> list[Picture]:
    """Those of the job of this run. Of one whose copy is gone or was changed there is only the name."""
    rid, out = (record or {}).get("run_id"), []
    for row in rows_of(record) if is_run_id(rid) else []:
        try:
            data = (p.runs / str(rid) / FOLDER / Path(str(row["file"])).name).read_bytes()
        except (OSError, ValueError, KeyError):
            data = b""
        there = hashlib.sha256(data).hexdigest() == row.get("sha256") and kind(data)
        at = tuple((k, row[k]) for k in ("session", "told") if isinstance(row.get(k), str))
        out.append(Picture(row["name"], there, data, at) if there else Picture(row["name"], at=at))
    return out


def gathered(p: Paths, req, before: dict | None) -> list[Picture]:
    """All that this run has to show: those of the run it goes on from, then the ones named now."""
    now = read(req.images) if req.pictures is None else req.pictures
    again = {x.name for x in now}            # given once more, because its copy is gone
    return _fit([*(x for x in of(p, before) if x.data or x.name not in again), *now])


def agreed(pictures: list[Picture]) -> list[dict]:
    """What a yes for a job with them holds for: these pictures, not whatever has their name later."""
    return [{"name": x.name, "sha256": hashlib.sha256(x.data).hexdigest()} for x in pictures]


def keep(run_dir: Path, pictures: list[Picture]) -> dict:
    """Copy them into the run's folder. What the record says of them; {}: there are none."""
    rows = []
    (run_dir / FOLDER / LEFT).unlink(missing_ok=True)
    for n, x in enumerate(pictures, 1):
        row = {"name": x.name}
        if x.data:
            (run_dir / FOLDER).mkdir(exist_ok=True)
            row |= {"file": f"{n}.{x.ending}", "sha256": hashlib.sha256(x.data).hexdigest(), "bytes": len(x.data)}
            (run_dir / FOLDER / row["file"]).write_bytes(x.data)
        rows.append({**row, **dict(x.at)})
    return {"pictures": rows} if rows else {}


# ---- who can be shown one ----

def cannot(agent: str, cfg: dict) -> str | None:
    """Why ccx can give this AI no picture; None: it can."""
    if provider_of(cfg, agent):
        return f"{agent} cannot be given pictures: ccx does not know that its models take any"
    return None if agents.get(agent).add_pictures else f"{agent} cannot be given pictures through ccx"


def refuse(req, to: str, cfg: dict) -> None:
    """Pictures named now, for one that cannot be shown any. Those of a job that somebody hands to it by name are no reason to
    stop: it is told of them (`told`)."""
    if req.images and (why := cannot(to, cfg)):
        able = [a for a in agents.NAMES if agents.get(a).add_pictures]
        raise ValueError(f"{why}, so nothing was started. {', '.join(able)} can: name one with --to, or leave {OPTION} out and "
                         "describe what is in the picture")


def able(names: list[str], cfg: dict) -> list[str]:
    return [a for a in names if not cannot(a, cfg)]


def able_first(record: dict | None, names: list, cfg: dict, agent=lambda x: x) -> list:
    """`names` as they are; for a job with pictures those that can be shown them come first."""
    return sorted(names, key=lambda x: bool(cannot(agent(x), cfg))) if rows_of(record) else names


# ---- one attempt ----

def not_seen(record: dict) -> str | None:
    """Of a review's run: why the one that reviewed was not shown the pictures of the task."""
    last = (record.get("attempts") or [{}])[-1] or {}            # a damaged record can hold no attempt there
    return last.get("pictures_not_shown") and f"the reviewer did not see the pictures of the task: {last['pictures_not_shown']}"


def told(rows: list[dict], shown: bool) -> str:
    """What the task says of them."""
    out, there = "", [x for x in rows if x.get("file")]
    if there:
        names = "; ".join(f"{n}. {x['name']}" for n, x in enumerate(there, 1))
        out = (f"\n\nPictures given with this task, attached to this message in this order: {names}\n" if shown else
               f"\n\nThis task came with pictures that you cannot be shown: {names}. {ASK}\n")
    if gone := [x["name"] for x in rows if not x.get("file")]:
        out += f"\n\nThis task came with pictures of which there is no copy any more: {'; '.join(gone)}. {ASK}\n"
    return out


def line(record: dict) -> str | None:
    """Which pictures the job has, and who was sent them, for the receipt."""
    rows, tried = rows_of(record), metering.attempts_of(record)
    if not rows:
        return None
    saw = dict.fromkeys(str(x.get("agent")) for x in tried if x.get("pictures"))
    blind = dict.fromkeys(str(x["pictures_not_shown"]) for x in tried if x.get("pictures_not_shown"))
    if saw or blind:
        said = [*([f"sent to {', '.join(saw)}"] if saw else []), *blind]
    else:
        here = record.get("session_id")      # none when the program never began: another vendor's conversation is not this one
        said = [] if not tried else ["in the conversation already" if here and all(x.get("session") == here for x in rows) else "not sent"]
    return "; ".join([", ".join(x["name"] + ("" if x.get("file") else " (its copy is gone)") for x in rows), *said])


class Showing:
    """What each attempt of a run is shown, and in which conversation it then is. A row has `session`: the conversation that has the
    picture, or `told`: the one that was told of it and cannot see it."""
    def __init__(self, record: dict, run_dir: Path, cfg: dict):
        self.record, self.folder, self.cfg = record, run_dir / FOLDER, cfg
        self.rows, self.why, self.before = [], None, None

    def attempt(self, to: str, into: str | None, before: str | None) -> str:
        """The attempt by `to` begins, in the conversation `into` (None: a new one; `before`: the one it goes on from, also when it
        branches off). What its task says of the pictures that are not in there yet; "": none."""
        self.why, self.before = cannot(to, self.cfg), before
        self.rows = [x for x in rows_of(self.record) if not into or into not in (
            x.get("session"), x.get("told") if self.why or not x.get("file") else None)]
        return told(self.rows, not self.why)

    @property
    def files(self) -> list[Path]:
        return [] if self.why else [self.folder / x["file"] for x in self.rows if x.get("file")]

    def note(self, started: bool) -> dict:
        """For the record of the attempt."""
        if self.why:
            return {"pictures_not_shown": self.why} if rows_of(self.record) else {}
        names = [x["name"] for x in self.rows if x.get("file")]
        return {"pictures": names} if names and started else {}

    def arrived(self, session: str) -> None:
        """The conversation has begun with them (or was told that it cannot see them), or goes on under another id."""
        for x in rows_of(self.record):
            if any(x is y for y in self.rows):
                x["told" if self.why or not x.get("file") else "session"] = session
            else:
                x.update({k: session for k in ("session", "told") if self.before and x.get(k) == self.before})
