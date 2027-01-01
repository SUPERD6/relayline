"""ccx's own data in one pack before another version of ccx writes to it, and the way back (docs/backup.md).

pip replaces ccx without asking it, so the pack is made by the first command of the new version, before that command
does anything. A pack is a plain ccx pack (ccx/packs.py) in `<hub>/ccx/backups/`; nothing in there is ever removed by
ccx. The same pack carries the data to another computer."""
from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import time
import tomllib
from contextlib import contextmanager, suppress
from pathlib import Path

from . import __version__, gitpaths, holds, inplace, keyfiles, modules, oslock, overflow, tighter
from .config import MODULES, LimitWrong, Paths, load_config, module_roots, paid_total
from .jsonfile import atomic_json
from .logfile import loads_line

KIND = "ccx-data"
# below <hub>/ccx: what a person set, decided or would miss. Runs, queues at work, locks, readings and caches are not
# here (tests/test_backup.py has the other list: a new name must be put in one of the two). Nor is what a person said yes
# to: an old pack must not bring back a yes that was taken back, and another computer is another yes
FILES = ("ledger.jsonl", "settings.toml", "tiers.toml", "layout.toml", "version.json", "ability.json",
         "ability-overrides.toml", "models.json", "intake.json", "improvements.jsonl",
         "trials.jsonl", "mem-suggestions.json", "cursors.json", "routing-state.json", "split-state.json")
FOLDERS = ("ways", "ab", "proposals", "daily", "ledger-side")
BIG = 20 << 20                  # one file, and all skills together: the command that packs is waited for
LEDGER = "ccx/ledger.jsonl"
GROWS = ("ledger.jsonl", "journal.jsonl")       # as long as they are, they go in
# a yes that is an ordinary setting: after a restore it holds only where the pack and this computer both say it
YES = ("autonomy.level", "policy.picked", "check.plan_commands", "routing.auto_paid", "relay.enabled",
       "review.late", "run.go_on", overflow.KEY, "codex_subagent.mcp", "claude_subagent.mcp",
       "claude_subagent.read_project_notes", "review.skip_when_clean", "review.must_needs_repro", "review.context")
DAY_S = 86400.0                 # another commit of a checkout makes no pack while the last one is younger
SEEN = 200                      # versions and commits that are remembered
AGAIN_S = 3600.0                # a pack that failed is tried again then, not at every command
UNHEARD = "CCX_UNHEARD"         # set for what ccx starts by itself with no output: what the pack lacks would be said to nobody
MARK = "under-way.json"         # in `folder`: a restore has begun to replace files
# a name that says its value is a key: one of its words (`OPENAI_KEY_PROD`, `apiKey`, `MYSQL_PWD`), or how it ends
_PASS = r"pass|passw(?:or)?d|passphrase|pwd|secret"
_KEY = "token|credentials?|authorization|cookie"
_NAMED = re.compile(rf"(?:^|[_\W])(?:api|access|auth|private|client)?(?:key|pat|{_KEY}|{_PASS})\d*(?![A-Za-z])"
                    rf"|(?:(?<!mon)(?<!hot)(?<!tur)(?<!don)key|{_KEY}|(?<!by)(?<!com)(?:{_PASS}))[_-]?\d*$", re.I)
_ABOUT = re.compile(r"[_\W](?:dirs?|paths?|files?|url|uri|prefix|name|type|id|count|limit|env(?:[_-]var)?)$", re.I)       # `credential_dirs`, `KEY_FILE`
_PASSWORD = re.compile(rf"(?:^|[_\W])(?:{_PASS})\d*(?![A-Za-z])|(?<!by)(?<!com)(?:{_PASS})\d*$", re.I)      # digits count there
_SCHEME = re.compile(r"(?:bearer|basic|token|oauth)\s+", re.I)
# "$TOKEN", "%TOKEN%", "MY_API_KEY", "~/.ssh/id_rsa", "%APPDATA%\\x.json": where the key is, not the key
_POINTS = re.compile(r"\$|%[^%]+%$|\[redacted\]|(?:~|\.\.?|[A-Za-z]:)[\\/]|/(?:[\w.@ -]+/)+[\w.@ -]*$"
                     r"|[\w-]+\.(?:json|pem|key|txt|toml|ya?ml)$|https?://[^@\s]*$|(?i:true|false|none|null)$")
_CAPITALS = re.compile(r"[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+")                       # a variable's name, or a key made of such parts
_RUN = re.compile(r"(?=[^A-Z]*[A-Z])(?=[^a-z]*[a-z])(?=\D*\d)[A-Za-z0-9+=]{14,}")     # not `Qwen3-Coder-480B-A35B-Instruct`

# in a command: NAME=VALUE, "NAME": "VALUE", `NAME: Bearer VALUE`; the login in an address or after an option; hex too long
# for anything but a key, a commit's number or an image's digest
_GIVEN = re.compile(r"""(?<![\w-])(?=([\w-]+)["']*(?:[ \t]*:[ \t]*|=)["']*(?:(?:bearer|basic|token|oauth)[ \t]+)?([^\s&"',;]+))""", re.I)
_LOGIN = re.compile(r"(?<=://)[^\s/@:]*:(?P<v>[^\s/@]+)@|(?<!\S)[^\s/@:]+:(?P<w>[^\s/@]+)@(?=(?:tcp|unix)\()|(?<=://)(?=[^\s/@:]*\d)(?P<x>[^\s/@:]{16,})@")
_USER = re.compile(r"""(?<!\S)(?:-u[ =]*|--(?:user|auth|basic-auth|proxy-user|login)[ =]+)["']*(?P<name>[^\s:"']+):(?P<v>[^\s"']+)""")
_LONG_HEX = re.compile(r"(?<![0-9a-f@#])(?<!sha256:)(?<!sha512:)[0-9a-f]{32,}(?![0-9a-z])", re.I)
_COMMIT_URL = re.compile(r"(https?://[\w.-]*git[\w.-]*/\S*?/)[0-9a-f]{40}(?![0-9a-f])")
_UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.I)


def _state(p: Paths) -> Path:
    return p.state / "backup.json"


def _had(p: Paths) -> dict:
    """{"seen": [versions], "last", "pack", "made_at", "left_out", "failed"}; damaged: as if nothing was noted, so one pack more."""
    try:
        got = json.loads(_state(p).read_text(encoding="utf-8"))
        whole = (isinstance(got, dict) and isinstance(got.get("seen", []), list) and isinstance(got.get("failed", {}), dict)
                 and all(isinstance(x, dict) and {"name", "why"} <= x.keys() for x in got.get("left_out", [])))
        return got if whole else {}
    except (FileNotFoundError, ValueError, TypeError):
        return {}


def folder(p: Paths) -> Path:
    return p.state / "backups"


def this_version() -> str:
    """The installed ccx: its number and, put there by pip, when: `main` has one number for weeks. A checkout: its number
    and commit; without git its number alone."""
    root = Path(__file__).resolve().parents[1]
    try:
        info = root / f"relayline-{__version__}.dist-info"
        return f"{__version__}+{int(info.stat().st_mtime)}"
    except OSError:
        return f"{__version__}@{commit}" if (commit := _commit(root)) else __version__


def _commit(root: Path) -> str | None:
    """What is checked out in `root`, read without starting git: every command asks. None: no repository of its own."""
    try:
        common, own = holds.follow(root / ".git")
        at = holds.path_in(own / "HEAD")
        if at.startswith("ref: "):
            ref = at[5:]
            at = (holds.path_in(common / ref) if (common / ref).is_file() else
                  next((x[:-len(ref) - 1] for x in os.fsdecode((common / "packed-refs").read_bytes()).splitlines()
                        if x.endswith(f" {ref}")), ""))
        return at[:12] if re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", at) else None
    except (OSError, ValueError, RuntimeError):                 # RuntimeError: a symlink loop (3.11, 3.12)
        return None


def _covered(had: dict, now: str) -> bool:
    """Is `now` only another commit of a number that ran from a checkout before, and the last pack there and less than a day
    old? Somebody who works on ccx has many commits a day, and no pack is ever removed."""
    number, at, _ = now.partition("@")
    made = had.get("made_at")
    return bool(at and any(str(x).startswith(f"{number}@") for x in had.get("seen", ())) and isinstance(made, (int, float)) and 0 <= time.time() - made < DAY_S
                and isinstance(had.get("pack"), str) and Path(had["pack"]).is_file())


def before_upgrade(p: Paths) -> str | None:
    """Called before any command does its work. What to tell the person, or None. Never raises: a pack that cannot be
    made stops nobody, as long as the format of the data stays (install._migrate_hub makes its own before it changes)."""
    now, said = this_version(), None
    try:
        if os.environ.get("CCX_DEPTH", "0") != "0" or os.environ.get(UNHEARD) or not p.state.is_dir():
            return None
        if under_way(p):
            said = go_through(p)
        if now in (had := _had(p)).get("seen", ()) or not wanted(p):
            return said
        if (failed := had.get("failed")) and failed.get("version") == now and 0 <= time.time() - failed["at"] < AGAIN_S:
            return said
        if fresh(p) and (lost := _missed(p, _had(p).get("left_out", ()))):
            return _and(said, f"the backup before this version's first use is not whole: {lost}")
    except Exception as e:  # noqa: BLE001
        return _and(said, f"ccx could not back up its data before this version's first use, and goes on: {e}")
    return said


def _and(said: str | None, more: str) -> str:
    return f"{said}. {more}" if said else more


def wanted(p: Paths) -> bool:
    try:
        said = load_config(p).get("backup")
    except (OSError, ValueError):
        return False                                    # a damaged setting is said by the command itself
    return isinstance(said, dict) and said.get("before_upgrade") is True


def used(p: Paths) -> bool:
    """A hub somebody worked with, not one that was only just created."""
    return p.ledger.exists() or (p.memory / "journal.jsonl").exists()


def fresh(p: Paths) -> str | None:
    """The pack from before this version's first use, made now if there is none; None: there was nothing to pack, the last
    one will do (`_covered`), or this ccx may not write here (a sandboxed lead): the next command that may does it."""
    now = this_version()
    try:
        probe = p.state / f"backup-{os.getpid()}-{os.urandom(4).hex()}.tmp"     # else the lock says at every command that it
        os.close(os.open(probe, os.O_CREAT | os.O_EXCL | os.O_WRONLY))          # cannot be had. `tempfile` tries for ages there
        probe.unlink()
    except OSError:
        return None
    with oslock.hold(p.state / "backup.lock", 60.0, "the backup of ccx's data"):
        had = _had(p)
        if now in had.get("seen", ()):
            return had.get("pack")
        seen = [*had.get("seen", ()), now][-SEEN:]
        if _covered(had, now):
            had.pop("failed", None)
            _note(p, {**had, "seen": seen, "last": now})
            return None
        made = None
        if used(p):
            # first: where this cannot be written down, every command would try again, or make one more pack
            if not _note(p, {**had, "failed": {"version": now, "at": time.time(), "why": "it was cut off"}}):
                return None
            try:
                made = make(p, "upgrade", since=had.get("last"), to=now)
            except Exception as e:
                _note(p, {**had, "failed": {"version": now, "at": time.time(), "why": str(e)[:300]}})
                raise RuntimeError(str(e)) from e
        had.pop("failed", None)
        _note(p, {**had, "seen": seen, "last": now, "pack": made and made["pack"], "made_at": made and time.time(),
                  "left_out": made["about"]["left_out"] if made else []})
        return made and made["pack"]


def _note(p: Paths, state: dict) -> bool:
    try:
        atomic_json(_state(p), state)
        return True
    except OSError:
        return False


WHY = {"key": "holds a key or a password", "big": "too big", "link": "a link", "twice": "another file has that name in other capitals",
       "outside": "outside the hub, or a name not every system can have", "unread": "it could not be read"}


def _missed(p: Paths, out) -> str:
    """What the data itself lacks in a pack; "" when it is all there. A skill or an MCP registry with a key is not that."""
    notes = "" if p.snapshot_external else p.layout["snapshot"]
    return ", ".join(f"{x['name']} ({WHY.get(x['why'], x['why'])})" for x in out
                     if x["name"].startswith(("ccx/", "memory")) or x["name"] == notes)


def whole(p: Paths, why: str, **about) -> None:
    """A pack before the format of the data changes. Raises where there is none, or one that lacks a part of the data."""
    made = make(p, why, **about)
    if made and (lost := _missed(p, made["about"]["left_out"])):
        raise ValueError(f"not in the backup: {lost}")


def _names(p: Paths) -> tuple[list[str], list[dict]]:
    """(names below the hub that go into a pack, [{name, why}] of what does not)."""
    from . import packs                                 # here and below: every command imports this module
    out: list[dict] = []
    found = [p.state / x for x in FILES] + [p.mcp_registry]
    found.append(p.memory_index)
    for top in (*(p.state / x for x in FOLDERS), p.memory):
        found += _below(p, top, out)
    skills = _below(p, p.skills, out)
    if sum(_size(f) for f in skills) > BIG:
        out.append({"name": _name(p, p.skills), "why": "big"})
    else:
        found += skills
    if p.snapshot_external:                             # the person's own file, not ccx's
        found = [f for f in found if f != p.memory_index]
    names: dict[str, str] = {}
    for f in dict.fromkeys(found):
        name = _name(p, f)
        if not os.path.lexists(f) or any(name.startswith(x["name"] + "/") for x in out):
            continue
        why = ("outside" if not packs.packable(name) else "link" if not gitpaths.path_stays_inside(f, p.hub)
               else "outside" if not f.is_file()
               else "big" if f.name not in GROWS and _size(f) > BIG else "key" if _has_key(p, f, name)
               else "twice" if names.get(name.casefold(), name) != name else None)
        if why:
            out.append({"name": name, "why": why})
        else:
            names[name.casefold()] = name
    return sorted(names.values()), out


def _name(p: Paths, f: Path) -> str:
    try:
        return Path(os.path.relpath(f, p.hub)).as_posix()
    except ValueError:                                  # on another drive
        return f.as_posix()


def _size(f: Path) -> int:
    try:
        return f.stat().st_size
    except OSError:
        return 0


def _below(p: Paths, top: Path, out: list[dict]) -> list[Path]:
    """The files under `top`; a folder that is a link, as ccx's own skills are, only by name."""
    if gitpaths.is_link_or_reparse(top):
        out.append({"name": _name(p, top), "why": "link"})
        return []
    found = []

    def unread(e: OSError) -> None:
        if not isinstance(e, FileNotFoundError):
            out.append({"name": _name(p, Path(e.filename or top)), "why": "unread"})
    for at, folders, names in os.walk(top, onerror=unread):
        for d in list(folders):
            if gitpaths.is_link_or_reparse(Path(at, d)):
                out.append({"name": _name(p, Path(at, d)), "why": "link"})
                folders.remove(d)
            elif d in (".git", "__pycache__", "node_modules"):
                folders.remove(d)
        found += [Path(at, n) for n in names if not n.endswith(".tmp")]
    return found


def _has_key(p: Paths, f: Path, name: str) -> bool:
    """Something in it looks like a key or a password. A note or a row is told by the look of the key alone (docs/backup.md
    says so); settings and the MCP registry also by the name before it, a skill's scripts by both."""
    from .transcript import COMMAND_SECRETS, KEYS, readings
    if keyfiles.is_key(name):
        return True
    try:
        text = f.read_bytes().decode("utf-8", "replace")
    except OSError:
        return False                                    # `pack` says why it cannot be read
    if any(KEYS.search(x) for x in readings(text)):
        return True
    if f in (p.settings, p.user_tiers, p.state / "layout.toml", p.mcp_registry):
        try:
            return _in(tomllib.loads(text) if f.suffix == ".toml" else json.loads(text))
        except (ValueError, RecursionError):
            return _said_in(text)
    if gitpaths.path_stays_inside(f, p.skills) and f.suffix.lower() not in (".md", ".txt"):
        return any(re.search(r"\d", v) and re.search(r"[A-Za-z]", v) and len(v) >= 8 and not re.search(r"[\[(.$<{]", v)
                   and _is_one(v) for v in _values(text, COMMAND_SECRETS[:1]))
    return False


def _in(x, name: str = "") -> bool:
    """A key anywhere in settings already read."""
    if isinstance(x, dict):
        return any(_in(v, str(k)) for k, v in x.items())
    if isinstance(x, list):
        return any(_in(v, name) for v in x) or _said_in(" " + " ".join(v for v in x if isinstance(v, str)))      # arguments
    words = re.sub(r"(?<=[a-z0-9])(?=[A-Z][a-z])", "_", name)                   # apiKey -> api_Key
    if isinstance(x, int) and not isinstance(x, bool) and _PASSWORD.search(words):
        x = str(x)
    return isinstance(x, str) and (
        bool(_NAMED.search(words)) and not _ABOUT.search(words) and _is_one(x, bool(_PASSWORD.search(words))) or _said_in(x)
        or len(x) >= 20 and re.fullmatch(r"[\w+=-]+", x, re.A) is not None and any(_RUN.fullmatch(r) for r in re.split("[-_]", x)))


def key_in_command(command: str, args: list) -> bool:
    """A key or a password in a command that another tool would be given: by its look, by the name before it, or the
    password of an address. A wrong yes costs a line to the person, not a file, so a short one counts, unlike for a pack."""
    from .transcript import KEYS, readings
    line = _COMMIT_URL.sub(r"\1", " ".join(str(x) for x in (command, *args)).replace("\\\"", '"'))
    if any(KEYS.search(x) for x in readings(line)) or _LONG_HEX.search(line):
        return True
    words = [w.strip("\"'") for w in line.split()]
    named = _GIVEN.findall(line) + [(a, b) for a, b in zip(words, words[1:]) if a[:1] == "-" != b[:1] and "=" not in a]
    given = [v for name, v in named if _names_a_key(name)] + [m["v"] or m["w"] or m["x"] for m in _LOGIN.finditer(line)]
    given += [m["v"] for m in _USER.finditer(line) if not (m["name"] == m["v"] or m["v"].isdigit() and m["name"].isdigit() or m["v"][0] in "\\/")]
    given = [re.sub(r"(?:^|:)(?:ro|rw|z)$", "", v, flags=re.I).strip("[]{}()") for v in given]          # a mounted folder's mode
    if any(v and not _points(v, sure=True) for v in given):
        return True
    parts = [x for url in re.findall(r"\w+://\S+", line) for x in re.split(r"[/?&=#\"']", url)]                      # of an address
    return any(_UUID.fullmatch(x) or re.fullmatch(r"(?=.*[a-z])(?=.*[A-Z])(?=.*\d)[\w-]{20,}", x, re.A) for x in parts) or any(
        len(w) >= 20 and re.fullmatch(r"[\w+=-]+", w, re.A) and any(_RUN.fullmatch(r) for r in re.split("[-_]", w)) for w in words)


def _names_a_key(name: str) -> bool:
    words = re.sub(r"(?<=[a-z0-9])(?=[A-Z][a-z])", "_", name)                   # apiKey -> api_Key
    return bool(_NAMED.search(words) or re.search(r"(?:key|secret|password|cookie)s$", words, re.I)) and not (
        _ABOUT.search(words) or re.match(r"-*(?:no|without)-", words))


def _points(v: str, sure: bool = False) -> bool:
    """It says where the key is and is none itself. Of a word in capitals alone that is a guess: with more than two digits it is
    taken for a key, and to be `sure` it has to name one (`MY_API_KEY`)."""
    if _CAPITALS.fullmatch(v):
        return sum(c.isdigit() for c in v) <= 2 and (not sure or bool(_NAMED.search(v)))
    return bool(_POINTS.match(v))


def _said_in(text: str) -> bool:
    from .transcript import COMMAND_SECRETS
    return any(_is_one(v) for v in _values(text, COMMAND_SECRETS))


def _values(text: str, kinds):
    from .transcript import readings
    for k, one in ((k, x) for x in readings(text) for k in kinds):
        for m in k.finditer(one):
            v = m.group("v") if "v" in k.groupindex else m.group().partition(":")[2]        # name:password@ of an address
            yield v.strip("\\\"'")


def _is_one(value: str, digits: bool = False) -> bool:
    v = _SCHEME.sub("", value.strip(), count=1)
    return len(v) >= 5 and (digits or not v.isdigit()) and not _points(v)


def _made(into: Path) -> Path:
    into.mkdir(parents=True, exist_ok=True)
    if not (ignore := into / ".gitignore").exists():
        ignore.write_text("*\n", encoding="utf-8")      # a hub kept in git does not carry its backups along
    return into


def make(p: Paths, why: str, **about) -> dict | None:
    """One pack of ccx's data now. None: there is nothing yet. Raises when it could not be made whole."""
    from . import packs
    names, out = _names(p)
    if not names:
        return None
    into = _made(folder(p))
    packs.sweep(into)
    return packs.pack(p.hub, names, into / f"ccx-{time.strftime('%Y%m%d-%H%M%S')}-{why}.zip",
                      about={"kind": KIND, "why": why, "ccx": __version__, "left_out": out, **about})


def look(path: Path) -> dict:
    """The list of a pack of ccx's data, read whole and compared. ValueError: it is something else, or too big for one."""
    from . import packs
    made = packs.check(path)
    about = made.get("about")
    if not isinstance(about, dict) or about.get("kind") != KIND:
        raise ValueError(f"{path.name} is a pack of ccx, but not of its data")
    out = about.get("left_out") or []
    if not isinstance(out, list) or not all(isinstance(x, dict) and isinstance(x.get("name"), str) and x.get("why") in WHY for x in out):
        raise ValueError(f"{path.name} says in a way ccx does not know what is missing in it")
    if big := [r["name"] for r in made["files"] if r["size"] > BIG and r["name"].rpartition("/")[2] not in GROWS]:
        raise ValueError(f"{path.name} holds files too big for a backup of ccx: {', '.join(big[:5])}")
    return made


def unpacked(p: Paths, path: Path, into: Path) -> dict:
    """`look`, and all its files under `into`, a folder of their own. ValueError: one does not belong into ccx's data, or
    ccx could not read its settings afterwards. Nothing of the hub `p` is touched."""
    from . import packs
    made = look(path)
    if (free := shutil.disk_usage(into.parent).free) < 2 * sum(r["size"] for r in made["files"]):
        raise OSError(f"there is not enough space for it ({free >> 20} MB are free)")
    got = packs.restore(path, into)
    if got["kept"]:
        raise OSError("; ".join(f"{k['name']}: {k.get('error') or k['why']}" for k in got["kept"][:3]))
    try:
        cfg, elsewhere = load_config(Paths(into)), _own_places(p, into)
        if bad := [k for k in YES if not isinstance(cfg.get(k.partition(".")[0], {}), dict)]:
            raise ValueError(f"{bad[0].partition('.')[0]} is no table")
        if bad := tighter.no_fit(cfg):
            raise ValueError(f"{bad} is not what belongs there")
    except (ValueError, TypeError, AttributeError) as e:
        raise ValueError(f"{path.name} holds settings ccx cannot read: {e}") from e
    lay = (Paths(into) if (into / "ccx" / "layout.toml").exists() else p).layout
    if bad := [r["name"] for r in made["files"] if not _belongs(r["name"], *(lay[k] for k in PLACES))]:
        raise ValueError(f"{path.name} holds files that do not belong into ccx's data: {', '.join(bad[:5])}"
                         + "".join(f". Its {k} was {a}: say so in {p.state / 'layout.toml'} first, if that is right" for k, a in elsewhere))
    return {**made, "elsewhere": elsewhere}


PLACES = ("skills", "mcp", "snapshot")


def _own_places(p: Paths, into: Path) -> list[tuple[str, str]]:
    """Skills, servers or notes the pack's layout has outside the hub, or in a hidden folder of it, stay where this
    computer has them: that folder is another one here, or another program's. -> [(setting, what the pack said)]."""
    from . import packs, settings
    out = []
    if (at := into / "ccx" / "layout.toml").exists():
        tomllib.loads(at.read_text(encoding="utf-8"))   # `layout` reads a damaged one as none
        its = Paths(into).layout
        if bad := [k for k in (*PLACES, "external_sync") if not isinstance(its[k], str)]:
            raise ValueError(f"layout.{bad[0]} is no text")
        for k in PLACES:
            if (a := its[k]) != p.layout[k] and (not packs.packable(a) or a.startswith(".") or a.casefold().partition("/")[0] == "ccx"):
                settings.write_value(at, f"layout.{k}", p.layout[k])
                out.append((f"layout.{k}", a))
    return out


def _belongs(name: str, skills: str, *files: str) -> bool:
    top, _, rest = name.partition("/")
    if top.casefold() == "ccx":
        return top == "ccx" and (rest in FILES or rest.partition("/")[0] in FOLDERS)
    return top == "memory" or name.startswith(skills + "/") or name in files


def brings(p: Paths, path: Path) -> dict:
    """What a pack would change that can start a program, for the person to see before the yes, and its `format`."""
    with tempfile.TemporaryDirectory(prefix="ccx-") as tmp:
        into = Path(tmp) / "pack"
        into.mkdir()
        made, its = unpacked(p, path, into), Paths(into)
        lay = its if (into / "ccx" / "layout.toml").exists() else p
        skills, registry = into / lay.layout["skills"], into / lay.layout["mcp"]
        try:
            raw = json.loads(registry.read_text(encoding="utf-8")) if registry.exists() else {}
            servers = [*(raw.get("mcpServers") or raw.get("servers") or {})]
        except (ValueError, AttributeError):
            servers = []
        now, then = _flat(load_config(p, unread=[])), _flat(load_config(its))
        try:
            fmt = json.loads((its.state / "version.json").read_text(encoding="utf-8")).get("hub_format")
        except (OSError, ValueError, AttributeError):
            fmt = None
        return {"made": made, "skills": sorted(d.name for d in skills.iterdir()) if skills.is_dir() else [], "servers": servers,
                "settings": sorted(k for k in {*now, *then} if not tighter.same(now.get(k), then.get(k))),
                "command": lay.layout["external_sync"] if lay.layout["external_sync"] != p.layout["external_sync"] else "", "format": fmt}


def _flat(x: dict) -> dict:
    return {".".join(k): v for k, v in tighter.parts(x).items()}


def at_work(p: Paths) -> list[str]:
    """The runs at work: what they write would be lost with the data they write it to."""
    from . import ledger
    out = []
    for d in p.runs.iterdir() if p.runs.is_dir() else ():
        try:
            if ledger.load_run(p, d.name).get("state") == "running":
                out.append(d.name)
        except (OSError, ValueError, AttributeError):
            continue
    return sorted(out)


@contextmanager
def _alone(p: Paths, wait: float):
    """No other ccx packs, or writes settings, notes or the ledger."""
    from . import memory
    with oslock.hold(p.state / "backup.lock", wait and 60.0, "the backup of ccx's data"), \
            oslock.hold(p.state / "settings.lock", wait, "ccx's settings"), memory.locked(p, wait), \
            oslock.hold(p.state / "ledger.lock", wait, "the ledger"):
        yield


def restore(p: Paths, path: Path, a_yes=lambda key: False) -> dict:
    """Put each file of a pack in the place of the one that is there; a file the pack does not have stays. All that is
    there goes into a pack of its own first, and a copy of what is replaced aside; the ledger keeps its own rows and gets
    the pack's. `a_yes`: is this setting one only the person changes (onlyperson.a_yes)? When it cannot, it raises, and
    everything is as it was. Cut off (a power cut), the next command of ccx goes through with it."""
    p.state.mkdir(parents=True, exist_ok=True)
    with _alone(p, 10.0):
        if busy := at_work(p):
            raise RuntimeError(f"work is running ({', '.join(busy[:3])}): wait for it or `ccx stop --all`, then try again")
        if (mark := folder(p) / MARK).exists():
            _go_through(p, mark)
        for left in folder(p).glob("incoming-*"):       # of one cut off before it began, or after it was done: copies only
            shutil.rmtree(left, ignore_errors=True)
        before = make(p, "before-restore")
        stamp = f"{time.strftime('%Y%m%d-%H%M%S')}-{os.urandom(2).hex()}"
        aside, comes = folder(p) / f"replaced-{stamp}", folder(p) / f"incoming-{stamp}"
        try:
            _made(folder(p))
            comes.mkdir()
            made = unpacked(p, path, comes)
            rows = _join(p.hub / LEDGER, comes / LEDGER)
            try:
                said = _no_yes_from_before(p, comes, a_yes)
            except (TypeError, AttributeError, LimitWrong) as e:
                raise ValueError(f"the settings of this computer or of the backup have a value where a table belongs ({e}): "
                                 "put that right, or move the file away, first") from e
            names = sorted(Path(at, n).relative_to(comes).as_posix() for at, _, some in os.walk(comes) for n in some)
            old = []
            for n in names:
                if not gitpaths.path_stays_inside(p.hub / n, p.hub):
                    raise OSError(f"{n} is a link, or in a folder that is one")
                if os.path.lexists(p.hub / n):
                    old.append(n)
                    _copy(p.hub / n, aside / n)
                    if (kept := (p.hub / n).with_name(Path(n).name + inplace.KEPT)).exists():       # another rewrite was cut off
                        _copy(kept, _later(aside) / (n + inplace.KEPT))
            notes = [n for n in old if n.startswith("memory/") and not _same(p.hub / n, comes / n)]
            atomic_json(mark, {"names": names, "old": old, "aside": aside.name, "comes": comes.name})
        except BaseException:                           # nothing was replaced yet: both hold copies only
            shutil.rmtree(comes, ignore_errors=True)
            shutil.rmtree(aside, ignore_errors=True)
            shutil.rmtree(_later(aside), ignore_errors=True)
            raise
        try:
            _go_through(p, mark, again=False)
        except (OSError, RuntimeError) as e:
            if _later(aside).exists():
                raise RuntimeError(f"{e}. Copies of what had changed meanwhile: {_later(aside)}") from e
            raise
    return {"restored": len(names), "from": str(path), "made_at": made["made_at"], "ledger_rows_kept": rows,
            "before": before and before["pack"], "aside": str(aside) if old else None, "notes_changed": notes,
            "later": str(_later(aside)) if _later(aside).exists() else None, **said,
            "elsewhere": made["elsewhere"], "fill_in": made["about"].get("left_out") or []}


def under_way(p: Paths) -> bool:
    """Was a restore cut off, and no command has finished it yet?"""
    return (folder(p) / MARK).exists()


def go_through(p: Paths) -> str | None:
    """A restore that was cut off, finished by the next command. What to tell the person."""
    said = "`ccx setup --restore` was cut off before"
    try:
        with _alone(p, 0.0):
            if not (mark := folder(p) / MARK).exists():
                return None
            aside = _places(p, mark)[1]
            try:
                said += ("; it had failed, and all is as it was before it" if _go_through(p, mark) else
                         f"; it is finished now. What was there: {aside}")
            except (OSError, ValueError, RuntimeError) as e:
                said += f", and could not be finished: {e}"
            return said + (f". Copies of what had changed since: {_later(aside)}" if _later(aside).exists() else "")
    except oslock.Busy:
        return None                                     # it is at it
    except (OSError, ValueError, KeyError, TypeError) as e:
        return f"{said}, and could not be finished: {e}"


def _places(p: Paths, mark: Path) -> tuple[dict, Path, Path]:
    job = json.loads(mark.read_text(encoding="utf-8"))
    return job, folder(p) / Path(job["aside"]).name, folder(p) / Path(job["comes"]).name


def _go_through(p: Paths, mark: Path, again: bool = True) -> bool:
    """Give every file what the pack has or, once that failed, what was there. Both begin at the first file again and take
    nothing away from `comes` and `aside`, so it does not matter where one was cut off. -> it put back what was there."""
    job, aside, comes = _places(p, mark)
    if again:
        _keep_later(p, job, aside, comes)
    if not (back := bool(job.get("back"))):
        try:
            for n in job["names"]:
                _put(p, n, comes, aside, comes)
        except BaseException as e:
            with suppress(OSError):                     # cannot be written down: cut off again, it would go forward again
                atomic_json(mark, {**job, "back": True})
            _put_back(p, mark, job, aside, comes, e)
            raise
    else:
        _put_back(p, mark, job, aside, comes, None)
    mark.unlink(missing_ok=True)
    shutil.rmtree(comes, ignore_errors=True)
    return back


def _put_back(p: Paths, mark: Path, job: dict, aside: Path, comes: Path, why: BaseException | None) -> None:
    lost = []
    for n in job["names"]:
        try:
            _put(p, n, aside if n in job["old"] else None, aside, comes)
        except (OSError, RuntimeError):
            lost.append(n)
    mark.unlink(missing_ok=True)
    shutil.rmtree(comes, ignore_errors=True)
    if lost:
        raise RuntimeError(f"{why or 'it had failed'}. These could not be put back as they were, their copies are in {aside}: "
                           f"{', '.join(lost)}") from why


def _keep_later(p: Paths, job: dict, aside: Path, comes: Path) -> None:
    """Of a restore that was cut off. Rows a hook wrote into the ledger since go into both copies of it, so they are there
    whichever way it goes, and the old text of a rewrite that was cut off goes away or beside `aside`."""
    for n in job["names"]:
        at, was, new = p.hub / n, aside / n, comes / n
        if (kept := at.with_name(at.name + inplace.KEPT)).exists():     # of this one's rewrite, or of an earlier one's
            if not _same(kept, was) and not _same(kept, new):
                _keep(kept, _later(aside) / (n + inplace.KEPT))
            kept.unlink()
        if n == LEDGER and at.exists():
            rows, known, own = _rows(at), {_row(x) for x in _rows(was)}, {_row(x) for x in _rows(new)}
            good = [x for x in rows if _reads(x) is not None]
            if any(_row(x) not in known | own for x in (rows if not was.exists() else [x for x in rows if _reads(x) is None])):
                _keep(at, _later(aside) / n)            # half a row, or no ledger it could be put back into
            if was.exists():                            # first: once they are in `new`, they would pass for the pack's
                _add(was, [x for x in good if _row(x) not in own])
            _add(new, good)


def _same(a: Path, b: Path) -> bool:
    return a.is_file() and b.is_file() and a.read_bytes() == b.read_bytes()


def _copy(at: Path, to: Path) -> None:
    to.parent.mkdir(parents=True, exist_ok=True)
    with open(at, "rb") as f, open(to, "wb") as g:
        shutil.copyfileobj(f, g)
        g.flush()
        os.fsync(g.fileno())
    shutil.copystat(at, to)


def _later(aside: Path) -> Path:
    return aside.with_name(aside.name + "-later")


def _keep(at: Path, to: Path) -> None:
    while to.exists() and not _same(at, to):
        to = to.with_name(to.name + "~")
    if not to.exists():
        _copy(at, to)


def _put(p: Paths, n: str, of: Path | None, aside: Path, comes: Path) -> None:
    """`n` of the hub becomes what it is in `of` (None: it was not there). A file that has a second name (a hard link, by
    which another tool may read it) is written in place."""
    at, was, new = p.hub / n, aside / n, of and of / n

    def look() -> None:
        if n != LEDGER and at.exists() and not _same(at, was) and not _same(at, comes / n):
            _keep(at, _later(aside) / n)                # an editor, or another ccx, wrote it since the copies were made
    look()
    if new is None:
        return at.unlink(missing_ok=True)
    if _same(at, new):
        return None
    at.parent.mkdir(parents=True, exist_ok=True)
    mode = (was if was.exists() else new).stat().st_mode & 0o777
    tmp = comes.with_name(comes.name + ".tmp")
    try:
        if at.exists() and (os.name == "nt" or at.stat().st_nlink > 1):
            os.chmod(at, mode | 0o200)                  # a read-only file cannot be written, nor replaced on Windows
            if at.stat().st_nlink > 1:
                at.with_name(at.name + inplace.KEPT).unlink(missing_ok=True)    # of this very restore: _keep_later
                old = inplace.read(at)
                look()                                  # what is saved after `old` was read, `rewrite` sees itself
                return inplace.rewrite(at, new.read_bytes(), old)
        _gone(tmp)
        _copy(new, tmp)
        os.chmod(tmp, mode)
        for again in range(20):
            try:
                look()
                return os.replace(tmp, at)
            except PermissionError:                     # Windows refuses what another program has open for a moment
                if os.name != "nt" or again == 19:
                    raise
                time.sleep(0.05)
    finally:
        _gone(tmp)
        with suppress(OSError):
            os.chmod(at, mode)


def _gone(f: Path) -> None:
    with suppress(FileNotFoundError):
        os.chmod(f, 0o600)                              # Windows does not delete a read-only file
        f.unlink()


def _rows(f: Path) -> list[bytes]:
    return [x for x in re.findall(rb"[^\n]*\n|[^\n]+$", f.read_bytes()) if x.strip()] if f.exists() else []


def _write(f: Path, rows: list[bytes]) -> None:
    """`f` stays whole: a cut-off restore begins from it again."""
    tmp = f.with_name("ledger.tmp")
    with open(tmp, "wb") as g:
        g.write(b"".join(x if x.endswith(b"\n") else x + b"\n" for x in rows))
        g.flush()
        os.fsync(g.fileno())
    shutil.copymode(f, tmp)
    os.replace(tmp, f)


def _add(f: Path, rows: list[bytes]) -> None:
    there = _rows(f)
    have = {_row(x) for x in there}
    if more := [x for x in rows if _row(x) not in have]:
        _write(f, [*there, *more])


def _join(now: Path, comes: Path) -> int:
    """The ledger that takes the place of `now`: its own rows, as they are (`ccx repair` may have put a cost right since),
    after those only the pack has. What was spent stays counted, once. How many of its own the pack did not have."""
    if not now.exists() or not comes.exists():
        return 0
    was, own = _rows(comes), _rows(now)
    have, had = {_row(x) for x in own}, {_row(x) for x in was}
    _write(comes, [*(x for x in was if _row(x) not in have), *own])
    return sum(_row(x) not in had for x in own)


def _row(line: bytes) -> str | bytes:
    """Which row it is; one that is damaged, or has no number of its own, is what it says."""
    row = _reads(line)
    if isinstance(row, dict):
        for key in ("side_id", *(() if row.get("type") else ("run_id",))):
            if isinstance(row.get(key), str):
                return f"{key} {row[key]}"
    return line.strip()


def _reads(line: bytes):
    try:
        return loads_line(line.decode("utf-8", "surrogateescape"))
    except ValueError:                                  # damaged: it stays, as everywhere
        return None


def _no_yes_from_before(p: Paths, comes: Path, a_yes) -> dict:
    """Set each of YES in the settings that come to what both sides allow, leave each other one that is `a_yes` as this
    computer has it, if it was set here, and let what is only written by hand get stricter, never looser (ccx/tighter.py).
    -> yes_not_taken: [(setting, what the pack said)], came: [(what the person should look at, its value now, what it was)],
    unread: the settings files of this computer that could not be read."""
    from . import settings
    its = Paths(comes)
    there = [f for f in ("settings.toml", "tiers.toml") if (its.state / f).exists()]
    for f in {"settings.toml", "tiers.toml"} - {*there}:            # the pack leaves that one as it is
        if (p.state / f).exists():
            try:
                tomllib.loads((p.state / f).read_text(encoding="utf-8"))
            except ValueError as e:
                raise ValueError(f"{p.state / f} cannot be read, and the backup does not have it: repair it or move it "
                                 f"away first ({e})") from e
            its.state.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(p.state / f, its.state / f)
    try:
        is_here = load_config(p, unread=(unread := []))
        if bad := tighter.no_fit(is_here):
            raise ValueError(f"{bad} in the settings of this computer is not what belongs there: put it right, or move the "
                             "file away, first")
        try:
            paid_total(is_here)
        except LimitWrong as e:
            raise ValueError(f"{e}. Do that first: a backup does not lift what stops paid work here") from e
        now, then = _flat(is_here), _flat(comes_with := load_config(its))
        out = []
        for key in YES:
            a, b = now.get(key), then.get(key)
            both = (b if tighter.same(a, b) else overflow.both(now, then) if key == overflow.KEY
                    else min(a, b) if key == "autonomy.level" and {a, b} <= {"L0", "L1", "L2"}
                    else [x for x in b if x in a] if isinstance(a, list) and isinstance(b, list)
                    else {"autonomy.level": "L0", "policy.picked": "", "check.plan_commands": []}.get(key, False))
            if not tighter.same(both, b):
                settings.write_value(its.settings, key, both)
                out.append((key, b))
        here = {k: v for k, v in tighter.parts(is_here).items() if k[0] in tighter.BY_HAND and ".".join(k) not in settings.SETTINGS}
        for f in (p.user_tiers, p.settings):
            with suppress(OSError, ValueError):             # damaged: maybe why somebody restores
                here |= tighter.parts(tomllib.loads(f.read_text(encoding="utf-8")))
        for parts, v in here.items():
            if len(parts) < 2 or parts[0] == "providers" and parts[1] not in (comes_with.get("providers") or {}):
                continue                    # says nothing there; a provider the pack does not have goes with its file
            if (key := ".".join(parts)) not in YES and a_yes(key) and not tighter.same(v, then.get(key)):
                settings.write_value(its.settings, parts, v)
                out.append((key, then.get(key)))
        for name in {*comes_with["permissions"], *MODULES}:
            if own := _of_module(p, name):                  # its own arguments, under what each side wrote over them
                for cfg in (is_here, comes_with):
                    cfg["permissions"][name] = {**own, **cfg["permissions"].get(name, {})}
        for parts, (v, was) in tighter.held(is_here, comes_with).items():
            settings.write_value(its.settings, parts, v)
            out.append((".".join(parts), was))
        told = {k for k, _ in out} | {*YES}
        came = [(k, *v) for at, v in tighter.came(is_here, load_config(its), a_yes, settings.SETTINGS).items()
                if (k := ".".join(at)) not in told]
        return {"yes_not_taken": out, "came": came, "unread": [f.name for f in unread]}
    finally:
        for f in {"settings.toml", "tiers.toml"} - {*there}:
            if _same(p.state / f, its.state / f):
                (its.state / f).unlink()


def _of_module(p: Paths, name: str) -> dict:
    """What the module `name` may do as it was made, on or off; {}: it is none, or cannot be used here."""
    try:
        return (MODULES.get(name) or modules.read(name, module_roots(p), (), __version__))["permissions"]
    except (OSError, ValueError, TypeError):
        return {}


def status(p: Paths) -> tuple[str, str] | None:
    """The row of `ccx doctor`, or None: no backup yet and none was due."""
    had = _had(p)
    found = sorted(folder(p).glob("ccx-*.zip")) if folder(p).is_dir() else []
    if (folder(p) / MARK).exists():
        return "WARN", "`ccx setup --restore` was cut off; the next command of ccx finishes it"
    if failed := had.get("failed"):
        return "WARN", f"the backup before {failed.get('version')} could not be made: {failed.get('why')}"
    if wanted(p) and used(p) and (now := this_version()) not in had.get("seen", ()) and not _covered(had, now):
        return "WARN", f"none from before this version yet: the next ordinary command that may write into {p.state} makes it"
    if not found:
        return None
    size = sum(_size(f) for f in found) / (1 << 20)
    out = had.get("left_out", ())
    rest = [x for x in out if x["why"] != "link"]
    return ("WARN" if _missed(p, out) else "ok"), (
        f"{len(found)} backup(s), {size:.1f} MB, newest {found[-1].name}; ccx never deletes them"
        + (f"; not in the last one: {', '.join(x['name'] + ' (' + WHY.get(x['why'], x['why']) + ')' for x in rest)}" if rest else ""))
