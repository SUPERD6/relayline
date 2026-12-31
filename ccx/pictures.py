"""Pictures given with a task (`ccx run --image FILE`). They are copied into the run's folder at the start, so that a retry, another
AI that takes the job over, its review and a later `ccx resume` have them too, wherever the file is by then. The record says
which ones there are (`pictures`) and which each attempt was sent (`attempts[].pictures`). How they reach a tool is its
adapter's `add_pictures`."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

from . import agents
from .config import Paths, provider_of
from .printed import file_name, is_run_id
from .userfile import user_file

OPTION = "--image"
FOLDER = "pictures"                      # in the run's folder
# below what the services take (Claude's, 2026-12-31: 10 MB for one in base64, stricter rules over 20 in a request, 32 MB in all)
MOST, ONE_MAX, ALL_MAX = 20, 5_000_000, 20_000_000
STARTS = ((b"\x89PNG\r\n\x1a\n", "png"), (b"\xff\xd8\xff", "jpg"), (b"GIF87a", "gif"), (b"GIF89a", "gif"))


@dataclass(frozen=True)
class Picture:
    name: str                            # as the person's file is called
    ending: str
    data: bytes
    session: str | None = None           # the conversation it is in already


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
        out.setdefault(x.data, x)
    if len(out) > MOST or sum(map(len, out)) > ALL_MAX:
        raise ValueError(f"too many pictures for one job: at most {MOST}, and {ALL_MAX // 1_000_000} MB together")
    return list(out.values())


def rows_of(record: dict | None) -> list[dict]:
    rows = (record or {}).get("pictures")
    return [x for x in rows if isinstance(x, dict) and isinstance(x.get("name"), str)] if isinstance(rows, list) else []


def of(p: Paths, record: dict | None) -> list[Picture]:
    """Those of the job of this run. One whose copy is gone or was changed is left out."""
    rid, out = (record or {}).get("run_id"), []
    for row in rows_of(record) if is_run_id(rid) else []:
        file = Path(str(row.get("file"))).name
        try:
            data = (p.runs / str(rid) / FOLDER / file).read_bytes()
        except OSError:
            continue
        if hashlib.sha256(data).hexdigest() == row.get("sha256") and (ending := kind(data)):
            out.append(Picture(row["name"], ending, data, row.get("session")))
    return out


def gathered(p: Paths, req, before: dict | None) -> list[Picture]:
    """All that this run has to show: those of the run it goes on from, then the ones named now."""
    return _fit([*of(p, before), *(read(req.images) if req.pictures is None else req.pictures)])


def agreed(pictures: list[Picture]) -> list[dict]:
    """What a yes for a job with them holds for: these pictures, not whatever has their name later."""
    return [{"name": x.name, "sha256": hashlib.sha256(x.data).hexdigest()} for x in pictures]


def keep(run_dir: Path, pictures: list[Picture]) -> dict:
    """Copy them into the run's folder. What the record says of them; {}: there are none."""
    rows = []
    for n, x in enumerate(pictures, 1):
        (run_dir / FOLDER).mkdir(exist_ok=True)
        file = f"{n}.{x.ending}"
        (run_dir / FOLDER / file).write_bytes(x.data)
        rows.append({"name": x.name, "file": file, "sha256": hashlib.sha256(x.data).hexdigest(), "bytes": len(x.data),
                     **({"session": x.session} if x.session else {})})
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


# ---- one attempt ----

def not_seen(record: dict) -> str | None:
    """Of a review's run: why the one that reviewed was not shown the pictures of the task."""
    last = (record.get("attempts") or [{}])[-1]
    return last.get("pictures_not_shown") and f"the reviewer did not see the pictures of the task: {last['pictures_not_shown']}"


def told(rows: list[dict], shown: bool) -> str:
    """What the task says of them."""
    names = "; ".join(f"{n}. {x['name']}" for n, x in enumerate(rows, 1))
    return (f"\n\nPictures given with this task, attached to this message in this order: {names}\n" if shown else
            f"\n\nThis task came with pictures that you cannot be shown: {names}. If the work depends on one, say so in "
            "open_questions instead of guessing what is in it.\n")


def line(record: dict) -> str | None:
    """Which pictures the job has, and who was sent them, for the receipt."""
    names, tried = [x["name"] for x in rows_of(record)], [x for x in record.get("attempts") or [] if isinstance(x, dict)]
    if not names:
        return None
    saw = dict.fromkeys(str(x.get("agent")) for x in tried if x.get("pictures"))
    blind = dict.fromkeys(str(x["pictures_not_shown"]) for x in tried if x.get("pictures_not_shown"))
    return ", ".join(names) + "; ".join(["", *filter(None, [saw and f"sent to {', '.join(saw)}", *blind,
                                                           None if saw or blind or not tried else "in the conversation already"])])


class Showing:
    """What each attempt of a run is shown, and in which conversation it then is."""
    def __init__(self, record: dict, run_dir: Path, cfg: dict):
        self.record, self.folder, self.cfg = record, run_dir / FOLDER, cfg
        self.rows, self.why, self.before = [], None, None

    def attempt(self, to: str, into: str | None, before: str | None) -> str:
        """The attempt by `to` begins, in the conversation `into` (None: a new one; `before`: the one it goes on from, also when it
        branches off). What its task says of the pictures that are not in there yet; "": none."""
        self.why, self.before = cannot(to, self.cfg), before
        self.rows = [x for x in rows_of(self.record) if not into or x.get("session") != into]
        return told(self.rows, not self.why) if self.rows else ""

    @property
    def files(self) -> list[Path]:
        return [] if self.why else [self.folder / x["file"] for x in self.rows]

    @property
    def note(self) -> dict:
        """For its record."""
        return {} if not self.rows else {"pictures_not_shown": self.why} if self.why else {"pictures": [x["name"] for x in self.rows]}

    def arrived(self, session: str) -> None:
        """The conversation has begun with them (or was told that it cannot see them), or goes on under another id."""
        for x in rows_of(self.record):
            if any(x is y for y in self.rows) or self.before and x.get("session") == self.before:
                x["session"] = session
