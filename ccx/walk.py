"""`ccx walk`: after an agent changed a page, go through its steps in a browser and keep pictures, before the review.

Off until a person sets, for one project, how its page is started and where (`ccx walk set`, kept in the hub). A file in
the project cannot set it: the work is what this looks at. The steps come from the agent that did the work, which picks
what it likes, so ccx names what the task and the change speak of and no step touched. The reviewer reads the steps and
what happened; the run's own verdict does not change. Four results: passed, stuck, not_walked, not_needed. "passed"
says the steps went through, nothing more."""
from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit

from . import childenv, fence, gitconfig, own_files
from .config import Paths
from .gitpaths import worktree_repo
from .jsonfile import atomic_json
from .project import git_dirs
from .walk_drive import local, short

PASSED, STUCK, NOT_WALKED, NOT_NEEDED = "passed", "stuck", "not_walked", "not_needed"
STEPS, TEXT, FILE_BYTES = 12, 200, 20_000
START_S, WALK_S = 60, 180           # to answer at its address; for all steps
NAMES = 12                          # how many names no step touched are listed
PAGE_FILES = (".html", ".htm", ".css", ".scss", ".sass", ".less", ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".vue",
              ".svelte", ".astro", ".jinja", ".jinja2", ".j2", ".hbs", ".ejs", ".erb", ".njk", ".svg")
KINDS = ("open", "click", "fill", "see")
WHY = {"no_steps": "the agent left no steps", "not_installed": "Playwright is not installed next to ccx",
       "no_browser": "no Chrome, Edge or Chromium could be started",
       "in_use": "something else already answers at that address", "not_up": "the page did not come up",
       "stopped": "`ccx stop` came first", "held": "the repository is held (`ccx held`)", "broke_off": "it broke off"}


# ---- what the person set

def store(p: Paths) -> Path:
    return p.state / "walk.json"


def load(p: Paths) -> dict:
    """{project folder: {"start": command, "url": address}}; {} when nothing was set. A file that cannot be read is an
    error (ValueError): it is not taken for "off"."""
    try:
        d = json.loads(store(p).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        raise ValueError(f"{store(p)} cannot be read ({e}): put it right or delete it") from e
    if not isinstance(d, dict) or not all(isinstance(v, dict) and isinstance(v.get("start"), str)
                                          and isinstance(v.get("url"), str) for v in d.values()):
        raise ValueError(f"{store(p)} is not as `ccx walk set` writes it: delete it and set it again")
    return d


def home(cwd: Path) -> Path:
    """The project a folder belongs to: the main checkout of a worktree, else the repository's top, else the folder."""
    if repo := worktree_repo(cwd):
        return repo
    d = git_dirs(cwd)
    if d.common and d.own != d.common and d.common.name == ".git":
        return d.common.parent.resolve()
    return (d.top or cwd).resolve()


def _key(folder: Path) -> str:
    return os.path.normcase(str(folder))


def check_url(url: str) -> str:
    try:
        at = urlsplit(url.replace("{port}", "1"))
        port = at.port
    except ValueError as e:
        raise ValueError(f"--url {url}: {e}") from e
    if at.scheme != "http" or not local(url.replace("{port}", "1")) or at.username or not port:
        raise ValueError("--url is an address on this computer with its port, for example http://127.0.0.1:5173/ "
                         "(or http://127.0.0.1:{port}/ with {port} in --start too)")
    return url if at.path else url + "/"


def set_for(p: Paths, folder: Path, start: str, url: str) -> dict:
    url = check_url(url)
    if not start.strip():
        raise ValueError("--start is the command that starts the page, for example \"npm run dev\"")
    if ("{port}" in url) != ("{port}" in start):
        raise ValueError("{port} goes in both --start and --url, or in neither")
    was = {"start": start.strip(), "url": url}
    atomic_json(store(p), {**load(p), _key(home(folder)): was})
    return was


def forget(p: Paths, folder: Path) -> bool:
    d = load(p)
    if d.pop(_key(home(folder)), None) is None:
        return False
    atomic_json(store(p), d)
    return True


def set_up(p: Paths, cwd: Path) -> dict | None:
    d = load(p)                                  # nothing set anywhere: no git is asked
    return d.get(_key(home(cwd))) if d else None


# ---- the steps

ASK = ("\n\nThis project's page is gone through by ccx when you are done, and the reviewer reads the result. If you "
       "changed what a page shows or does, write the steps to `{path}`: a JSON list of at most {n}, each one of "
       '{{"open": "/path"}}, {{"click": "the text on it"}}, {{"fill": "the field\'s label", "with": "made-up text"}}, '
       '{{"see": "text that must be there"}}. ccx opens the first page itself. Touch every button and page that you '
       "changed or that the task names. Do not start the page or a browser for this.")
KEPT = " The steps of the run before are there already: change them where the page is now different."


class Plan:
    """One run's: what the person had set when it began, so that a change made during the run does not count."""

    def __init__(self, setup: dict, cwd: Path, run_id: str):
        self.setup, self.cwd, self.top = setup, cwd, git_dirs(cwd).top or cwd
        self.folder = cwd / ".ccx" / "walk"
        self.file = self.folder / f"{run_id}.json"
        self.kept = False

    def ask(self) -> str:
        return ASK.format(path=self.file.relative_to(self.cwd).as_posix(), n=STEPS) + (KEPT if self.kept else "")


def begin(p: Paths, cwd: Path, run_id: str, before: Path | None = None) -> Plan | None:
    """None where nobody set it up. `before`: the folder of the run this one goes on with, whose steps it starts from."""
    setup = set_up(p, cwd)
    if not setup:
        return None
    plan = Plan(setup, cwd, run_id)
    if not _inside(plan.folder, cwd):
        return plan                                      # a link leads out of the project: nothing is written there
    plan.folder.mkdir(parents=True, exist_ok=True)
    (plan.folder / ".gitignore").write_text("*\n", encoding="utf-8", newline="")
    old = before / "walk" / "steps.json" if before else None
    if old and old.is_file():
        plan.file.write_bytes(old.read_bytes())
        plan.kept = True
    return plan


def _inside(f: Path, folder: Path) -> bool:
    return Path(os.path.realpath(f)).is_relative_to(os.path.realpath(folder))


def take(plan: Plan, to: Path) -> tuple[list[dict], str]:
    """(the steps the agent left, ""), or ([], why not). A copy goes into `to`."""
    try:
        if plan.file.is_symlink() or not _inside(plan.file, plan.cwd):
            return [], "its steps are behind a link, which ccx does not follow"
        with open(plan.file, "rb") as f:
            raw = f.read(FILE_BYTES + 1)
    except FileNotFoundError:
        return [], "no_steps"
    except OSError as e:
        return [], f"its steps cannot be read ({type(e).__name__})"
    (to / "steps.json").write_bytes(raw[:FILE_BYTES])
    if len(raw) > FILE_BYTES:
        return [], "its steps cannot be read (the file is too long)"
    try:
        return parse(json.loads(raw)), ""
    except (ValueError, RecursionError) as e:
        return [], f"its steps cannot be read ({e})"[:300]


def tidy(plan: Plan) -> None:
    """Leave the project as it was: this run's file, and the folder when nobody else's is in it."""
    if not _inside(plan.folder, plan.cwd):
        return
    try:
        plan.file.unlink(missing_ok=True)
        if [x.name for x in plan.folder.iterdir()] == [".gitignore"]:
            (plan.folder / ".gitignore").unlink()
            plan.folder.rmdir()
            plan.folder.parent.rmdir()                      # refused when anything else is in it
    except OSError:
        pass


def parse(d) -> list[dict]:
    if not isinstance(d, list):
        raise ValueError("not a list")
    if len(d) > STEPS:
        raise ValueError(f"{len(d)} steps, at most {STEPS}")
    out = []
    for n, x in enumerate(d, 1):
        kinds = [k for k in KINDS if isinstance(x, dict) and k in x]
        if len(kinds) != 1 or set(x) - {*kinds, "with"} or ("with" in x) != (kinds == ["fill"]):
            raise ValueError(f"step {n} is not one of: open, click, fill with, see")
        if not all(isinstance(v, str) and len(v) <= TEXT for v in x.values()) or not x[kinds[0]].strip():
            raise ValueError(f"step {n}: a text of 1 to {TEXT} characters")
        out.append(x)
    return out


def said_step(x: dict) -> str:
    kind = next(k for k in KINDS if k in x)
    q = json.dumps(x[kind], ensure_ascii=False)
    return f"fill {q} with {json.dumps(x['with'], ensure_ascii=False)}" if kind == "fill" else f"{kind} {q}"


# ---- what the task and the change speak of, and no step touched

_CONTROL = r"button|link|tab|menu|checkbox|toggle|switch|dropdown|field|input|按钮|链接|标签|菜单|开关|输入框|勾选框|下拉框"
_PAGE = r"page|screen|view|dialog|modal|页面|网页|界面|弹窗|页"
_WORD = re.compile(rf"(?<![A-Za-z])(?:{_CONTROL}|{_PAGE})s?(?![A-Za-z])", re.I)
_IS_PAGE = re.compile(rf"(?:{_PAGE})s?", re.I)
_QUOTED = re.compile(r"「([^」\n]{1,40})」|『([^』\n]{1,40})』|“([^”\n]{1,40})”|\"([^\"\n]{1,40})\"|`([^`\n]{1,40})`|'([^'\n]{2,40})'(?!\w)")
_PATH = re.compile(r"(?<![\w/.:~-])(/[A-Za-z0-9][\w-]*(?:/[\w-]+)*(?:\.html?)?|[\w-]+\.html?)(?![\w/])")
_NAMED = re.compile(rf"\b((?:[A-Z][\w-]*)(?: [A-Z][\w-]*){{0,2}}) (?:{_CONTROL}|{_PAGE})\b|"
                    rf"\bthe ([a-z][\w-]*) (?:{_CONTROL}|{_PAGE})\b|"
                    rf"([\u4e00-\u9fff]{{2,8}}?)(?:{_CONTROL}|{_PAGE})")
_NO_NAME = {"a", "an", "the", "this", "that", "each", "every", "new", "same", "first", "second", "last", "other", "web",
            "whole", "main", "start", "current", "add", "change", "make", "fix", "put", "when", "if", "on", "no",
            "一个", "这个", "那个", "每个", "所有", "新的", "其他", "整个", "当前", "两个", "几个"}
# Chinese has no space before the name: it begins after the last of these
_LEAD = re.compile(r"把|给|在|点击|点|的|和|加上|加|新增|增加|添加|修改|修|改|让|将|到|从|一下|[一这那每两几]?个|新|再|有")


def names_in(task: str) -> list[tuple[str, str]]:
    """("control" | "page", name) for the buttons and pages the task names. A guess from its words, shown to the
    reviewer as something to look at: one too many costs a glance, so it judges nothing."""
    out: dict[str, str] = {}

    def add(kind: str, name: str) -> None:
        name = " ".join(name.split()).strip(" .,:;，。：；")
        if len(name) > 1 and name.lower() not in _NO_NAME and name.lower() not in map(str.lower, out):
            out[name] = kind
    for part in re.split(r"[\n。；;！？!?]|\.(?=\s|$)", task):
        words = list(_WORD.finditer(part))
        for m in _PATH.finditer(part):
            if words or m[1].endswith((".html", ".htm")):
                add("page", m[1])
        if not words:
            continue
        for m in _QUOTED.finditer(part):
            name = next(g for g in m.groups() if g)
            if not _PATH.fullmatch(name):
                near = min(words, key=lambda w: min(abs(w.start() - m.end()), abs(m.start() - w.end())))
                add("page" if _IS_PAGE.fullmatch(near[0]) else "control", name)
        for m in _NAMED.finditer(_QUOTED.sub(" ", part)):
            name = m[1] or m[2] or _LEAD.split(m[3])[-1]
            add("page" if _IS_PAGE.fullmatch(re.split(r"\s", m[0])[-1] if m[1] or m[2] else m[0][len(m[3]):]) else "control",
                name)
    return [(k, n) for n, k in out.items()]


def _same(a: str, b: str) -> bool:
    a, b = (" ".join(x.lower().split()) for x in (a, b))
    return bool(a and b) and (a in b or len(b) > 1 and b in a)


def _first(url: str) -> str:
    """The page the person named, without the computer and the port."""
    path, q, more = url.split("//", 1)[1].partition("/")[2].partition("?")
    return f"/{path}{q}{more}"


def _path_of(url: str) -> str:
    at = unquote(urlsplit(url).path).rstrip("/")
    return at.removesuffix("/index.html") or "/"


def not_touched(task: str, files: list[str], steps: list[dict], done: list[dict], url: str) -> list[str]:
    """The buttons and pages the task names, and the .html files that were changed, that no step that went through
    clicked, filled in or opened. A button that was only seen was not tried."""
    ran = [s for s, d in zip(steps, done) if d.get("ok")]
    used = [s[k] for s in ran for k in ("click", "fill") if k in s]
    at = {_path_of(u) for u in [*(urljoin(url, s["open"]) for s in ran if "open" in s),
                                *(d["at"] for d in done if d.get("ok") and d.get("at"))]}
    seen = [s["see"] for s in ran if "see" in s]
    out = []
    for kind, name in names_in(task):
        if kind == "control":
            there = any(_same(name, u) for u in used)
        elif name.startswith("/") or name.endswith((".html", ".htm")):
            there = _path_of(urljoin(url, name)) in at
        else:
            there = any(_same(name, x) for x in (*used, *seen)) or any(_same(name, x.strip("/")) for x in at if x != "/")
        if not there:
            out.append(name)
    for f in files:
        if f.endswith((".html", ".htm")):
            name = f.rsplit("/", 1)[-1]
            if not _PART.match(name) and name not in out and not _opened(name, "/" + f, at):
                out.append(name)
    return out


_PART = re.compile(r"_|base\.|layout\.")              # a piece of other pages, which has no address of its own


def _opened(name: str, f: str, at: set[str]) -> bool:
    whole = _path_of(f)
    return (name == "index.html" and "/" in at
            or any(x != "/" and (whole.endswith(x) or whole.rsplit(".", 1)[0].endswith(x)) for x in at))


# ---- going through them

def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _answers(url: str) -> bool:
    """Whether anything that speaks HTTP is there. No proxy is asked, whatever the environment says."""
    import http.client                          # brings ssl with it: not for every hook that loads delegate.py
    at = urlsplit(url)
    c = http.client.HTTPConnection(at.hostname, at.port, timeout=3)
    try:
        c.request("GET", at.path or "/")
        c.getresponse()
        return True
    except (OSError, http.client.HTTPException):
        return False
    finally:
        c.close()


def _taken(url: str) -> bool:
    at = urlsplit(url)
    try:
        socket.create_connection((at.hostname, at.port), timeout=1).close()
        return True
    except OSError:
        return False


class _Page:
    """The person's start command, running in a thread. `close` ends it and everything it started, nothing else."""

    def __init__(self, cmd: str, cwd: Path, env: dict, to: Path):
        self.off, self.log, self.ended, self.said = to / "page.off", to / "page.log", threading.Event(), ""
        self.off.unlink(missing_ok=True)
        self.thread = threading.Thread(target=self._run, args=(cmd, cwd, env), name="ccx-walk-page", daemon=True)
        self.thread.start()

    def _run(self, cmd: str, cwd: Path, env: dict) -> None:
        from .workspace import _run_tree, _Stopped
        out, err = "", ""
        try:
            r = _run_tree(cmd, shell=True, cwd=cwd, text=True, encoding="utf-8", errors="replace", env=env,
                          stdin=subprocess.DEVNULL, timeout=START_S + WALK_S + 60, stop_file=self.off)
            out, err, self.said = r.stdout, r.stderr, f"the start command ended by itself (exit {r.returncode})"
        except _Stopped as e:
            out, err = e.stdout or "", e.stderr or ""
        except (OSError, subprocess.TimeoutExpired) as e:
            self.said = f"the start command: {type(e).__name__}"
        finally:
            self.ended.set()
        try:
            self.log.write_text(f"{out}\n{err}"[-FILE_BYTES:], encoding="utf-8", newline="")
        except OSError:
            pass

    def wait_until_up(self, url: str, stop: Path) -> str:
        """"" once it answers, else why not."""
        end = time.monotonic() + START_S
        while time.monotonic() < end:
            if self.ended.is_set():
                self.thread.join(5)
                tail = self.log.read_text(encoding="utf-8").strip()[-300:] if self.log.is_file() else ""
                return f"{self.said}; it has to go on running{f': {tail}' if tail else ''}"
            if stop.exists():
                return "stopped"
            if _answers(url):
                return ""
            time.sleep(0.2)
        return f"not_up: no answer at {url} within {START_S} s"

    def close(self) -> None:
        self.off.write_text("", encoding="utf-8")
        self.thread.join(20)


def _drive(job: dict, to: Path, env: dict, timeout: float, stop: Path) -> tuple[dict, str]:
    """(what walk_drive.py wrote, "" or how it ended early)."""
    from .workspace import _run_tree, _Stopped
    f, out, why = to / "job.json", to / "went.json", ""
    out.unlink(missing_ok=True)
    f.write_text(json.dumps({**job, "out": str(out), "shots": str(to)}, ensure_ascii=False), encoding="utf-8")
    try:
        r = _run_tree([sys.executable, "-P", str(Path(__file__).with_name("walk_drive.py")), str(f)], cwd=to, text=True,
                      encoding="utf-8", errors="replace", env=env, stdin=subprocess.DEVNULL, timeout=timeout, stop_file=stop)
        if r.returncode:
            why = f"broke_off: {((r.stderr or '').strip().splitlines() or ['no words'])[-1][:200]}"
    except _Stopped:
        why = "stopped"
    except subprocess.TimeoutExpired:
        why = f"broke_off: not done after {timeout:.0f} s"
    except OSError as e:
        why = f"broke_off: {type(e).__name__}"
    try:
        return json.loads(out.read_text(encoding="utf-8")), why
    except (OSError, ValueError):
        return {"steps": []}, why or "broke_off"


def _env(cfg: dict) -> dict:
    """The environment of an acceptance command: no login, and on Windows no bare program name from the task's folder."""
    from .runners import without_launcher_vars
    from .workspace import _no_cwd_exe_env
    env = childenv.for_check(without_launcher_vars(os.environ), cfg)[0]
    return _no_cwd_exe_env(env) if os.name == "nt" else env


def go(plan: Plan, p: Paths, cfg: dict, run_dir: Path, files: list[str], task: str, stop: Path) -> dict:
    """The run's record["walk"]. Runs the page's code with the person's rights, as the acceptance command does, so
    what that must not touch is compared here as well (`own_files_changed`)."""
    to, t0 = run_dir / "walk", time.monotonic()
    to.mkdir(parents=True, exist_ok=True)
    mine = [f for f in files if f.lower().endswith(PAGE_FILES)]
    steps, why = take(plan, to)
    tidy(plan)
    if not mine:
        return {"state": NOT_NEEDED}
    if why:
        return _not(why, mine, task)
    if not steps or "open" not in steps[0]:
        steps = [{"open": _first(plan.setup["url"])}, *steps]
    if gitconfig.settle(None, plan.cwd, None, {}):
        return _not("held", mine, task)
    env, own = _env(cfg), own_files.look(p)
    probe, broke = _drive({"probe": True}, to, env, 60, stop)
    if probe.get("cannot") or broke:
        return _not(probe.get("cannot") or broke, mine, task)
    port = str(_free_port())
    url, start = (plan.setup[k].replace("{port}", port) for k in ("url", "start"))
    for n, x in enumerate(steps, 1):
        if "open" in x and urlsplit(urljoin(url, x["open"]))[:2] != urlsplit(url)[:2]:
            return _not(f"its steps cannot be read (step {n} opens another address than the project's page)", mine, task)
    if _taken(url):
        return _not(f"in_use: {url}", mine, task)
    page, went = _Page(start, plan.top, env, to), {"steps": []}
    try:
        broke = page.wait_until_up(url, stop)
        if not broke:
            went, broke = _drive({"url": url, "steps": steps, "browser": os.environ.get("CCX_UI_BROWSER") or ""},
                                 to, env, WALK_S, stop)
    finally:
        page.close()
    done = went["steps"]
    if went.get("cannot") or not done:
        out = _not(went.get("cannot") or broke or "broke_off", mine, task, went.get("said") or "")
    else:
        stuck = next((n for n, d in enumerate(done, 1) if not d["ok"]), 0) or (0 if went.get("end") else len(done) + 1)
        out = {"state": STUCK if stuck else PASSED, "of": len(steps),
               "steps": [{"do": said_step(s), **(done[n] if n < len(done) else {})} for n, s in enumerate(steps)],
               **({"stuck_at": stuck} if stuck else {}), **({"why": _words(broke)} if broke else {})}
        _names(out, not_touched(task, mine, steps, done, url))
    if changed := own_files.compare(p, own)[0]:
        out["own_files_changed"] = changed
    out["seconds"] = round(time.monotonic() - t0, 1)
    return out


def _words(why: str) -> str:
    code, _, more = why.partition(": ")
    return WHY[code] + (f": {more}" if more else "") if code in WHY else why


def _names(out: dict, names: list[str]) -> None:
    if names:
        out["not_touched"] = names[:NAMES]
        if len(names) > NAMES:
            out["not_touched_more"] = len(names) - NAMES


def _not(why: str, files: list[str], task: str, more: str = "") -> dict:
    out = {"state": NOT_WALKED, "why": _words(why) + (f" ({more})" if more else "")}
    _names(out, not_touched(task, files, [], [], "http://127.0.0.1:1/"))
    return out


# ---- how it is said

def line(w: dict) -> str:
    """One line for the lead. "" when there was nothing to go through."""
    if not w or w.get("state") == NOT_NEEDED:
        return ""
    if w["state"] == NOT_WALKED:
        said = f"the page was not clicked through: {w['why']}"
    elif w["state"] == STUCK:
        at = w["steps"][w["stuck_at"] - 1]
        said = f"stuck at step {w['stuck_at']} of {w['of']}, {at['do']}: {at.get('why') or w.get('why') or 'it broke off'}"
    else:
        said = f"the agent's own {w['of']} steps went through the page; that is not a review"
    if bad := sum(bool(s.get("errors")) for s in w.get("steps") or []):
        said += f"; errors at {bad} step{'s' if bad > 1 else ''}"
    if idle := [str(n) for n, s in enumerate(w.get("steps") or [], 1) if s.get("changed") == []]:
        said += f"; nothing changed at step {', '.join(idle)}"
    if w.get("not_touched"):
        said += f"; not tried: {_listed(w)}"
    return said


def _listed(w: dict) -> str:
    more = f" and {w['not_touched_more']} more" if w.get("not_touched_more") else ""
    return ", ".join(w["not_touched"]) + more


def rows(w: dict) -> list[str]:
    """Each step and what came of it."""
    out = []
    for n, s in enumerate(w.get("steps") or [], 1):
        got = "not reached" if "ok" not in s else "ok" if s["ok"] else f"STUCK: {s.get('why')}"
        if "changed" in s:
            got += f"; changed: {', '.join(s['changed'])}" if s["changed"] else "; NOTHING CHANGED on the page"
        out.append(f"{n}. {s['do']} -> {got}" + (f"; {s['note']}" if s.get("note") else ""))
        out += [f"   {e}" for e in s.get("errors") or []]
    return out


def brief_note(w: dict | None) -> str:
    """For the reviewer, under Checks. The steps and what the page said are the agent's words: data."""
    if not w or w.get("state") == NOT_NEEDED:
        return ""
    if w["state"] == NOT_WALKED:
        names = f"\n{fence.block('Named by the task or changed: ' + _listed(w))}" if w.get("not_touched") else ""
        return f"\nNobody has looked at the changed page in a browser ({w['why'][:300]}). Say so in one [note].{names}"
    text = "\n".join(rows(w)) + (f"\nNot tried, though the task names it or the change is in it: {_listed(w)}"
                                 if w.get("not_touched") else "")
    return ("\nccx opened the changed page in a browser and went through these steps. The agent chose them, so they show "
            "what it wanted to show; made-up data. Where a step got stuck, changed nothing or gave an error, read the code "
            "behind it: a [must] only with a basis as below. What was not tried, or a changed button or page you miss in "
            f"the steps: name it in one [note].\n{fence.block(text)}")


__all__ = ["begin", "brief_note", "forget", "go", "line", "load", "rows", "set_for", "set_up", "short", "take", "tidy"]
