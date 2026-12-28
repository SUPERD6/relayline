"""The person's project catalog: every project under the roots they name, found by code (no model, no network).

    [projects] roots = [...]    in <hub>/ccx/tiers.toml or `ccx config set projects.roots "DIR;DIR"` (default empty)
    [projects] exclude = [...]  folders to leave out, with everything under them (absolute, `~` expands; default empty)
    <hub>/ccx/projects.json     the catalog; this machine only, never in a repository, never uploaded

A project is a folder with `.git`, or with AGENTS.md / CLAUDE.md / a build file (pyproject.toml, package.json, ...),
or with a README right under a root. A folder marked only by rule files that holds projects of its own is a group
(its rules are inherited by the projects inside, so they are listed as "read first" too). Git repositories are not
entered; dependency, build, worktree, topics and archive folders are skipped. A link or junction to a folder
already seen is recorded once, under `also_at`. Temporary folders are skipped too: anything under the system temp
folder (unless the root itself is inside it) and folders with a temp name (TEMP_NAME).

Each entry: name, path, a one-line summary (README / AGENTS first paragraph), aliases (folder, titles, git remote,
package name, Chinese names in titles), rule files, state files (STATUS, handoff, .ccx/context.md, topics/),
last activity, and what was done lately (latest commit subjects, project journal lines)."""
from __future__ import annotations

import contextlib
import difflib
import hashlib
import json
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path, PurePosixPath, PureWindowsPath
from .jsonfile import atomic_json, read_json
from .runners import git_exe

RULE_FILES = ("AGENTS.md", "CLAUDE.md")
BUILD_FILES = ("pyproject.toml", "package.json", "Cargo.toml", "go.mod", "setup.py", "pom.xml", "build.gradle",
               "CMakeLists.txt", "Makefile", "requirements.txt", "environment.yml")
README_NAMES = ("README.md", "README.zh.md", "README_zh.md", "README.rst", "README.txt", "README", "readme.md")
SKIP_DIRS = {"node_modules", "venv", "env", "__pycache__", "site-packages", "dist", "build", "target", "worktrees",
             "archives", "archive", "topics", "docs", "tests", "test", "src", "lib", "outputs", "data", "scripts",
             "assets", "vendor", "backups", "backup", "third_party", "bin", "obj", "out", "logs", "tmp", "temp", "cache"}
# temp folder names: pytest-of-<user>, and "tmp" + exactly 8 of [a-z0-9_] with a digit among them (what Python's
# mkdtemp makes). So tmpl_engine, tmpfile_ops, tmpwatch and tmp_scripts are ordinary folders. The cost: about 8% of
# mkdtemp names hold no digit and pass, and so do the folders of a `pytest --basetemp` directory (any name):
# outside the system temp folder those need projects.exclude.
TEMP_NAME = re.compile(r"pytest-of-.*|tmp(?=[a-z_]*[0-9])[a-z0-9_]{8}", re.I)
STATE_FILES = ("docs/STATUS.md", "STATUS.md", ".ccx/handoff.md", ".ccx/context.md", "HANDOFF.md", "TODO.md")
MAX_DEPTH = 5
NEW_S = 7 * 86400            # a folder without any mark beside a known project may be a new one for so long after something was put in it
BESIDE = 40                  # known projects whose neighbours are looked at for a new one that a sentence names
CJK = re.compile(r"[㐀-鿿豈-﫿]{2,}")


def store(p) -> Path:
    return p.state / "projects.json"


def configured_roots(cfg: dict) -> list[str]:
    return _configured(cfg, "roots")


def excluded(cfg: dict) -> list[str]:
    return _configured(cfg, "exclude")


def _configured(cfg: dict, key: str) -> list[str]:
    v = (cfg.get("projects") or {}).get(key) or []
    if isinstance(v, str):
        v = [x for x in re.split(r"[;\n]", v)]
    return [str(x).strip() for x in v if str(x).strip()]


def _read_catalog(p) -> tuple[dict, str]:
    """(the catalog, "") or ({}, why it cannot be read). No catalog: ({}, "")."""
    cat, wrong = read_json(store(p))
    if cat is not None and not (isinstance(cat.get("projects"), list) and all(map(_sound, cat["projects"]))):
        cat, wrong = None, "it does not hold a list of projects, each with its name and folder"
    return cat or {}, wrong


def _sound(e) -> bool:
    """Has this entry the names and folders that every look at the catalog goes by?"""
    try:
        return all(isinstance(v, str) for x in (e, *(e.get("worktrees") or []))
                   for v in (x["name"], x["path"], *(x.get("aliases") or []), *(x.get("also_at") or [])))
    except (KeyError, TypeError, AttributeError):
        return False


def load(p) -> dict:
    return _read_catalog(p)[0]


def problem(p) -> str:
    """What is wrong with a catalog that is there and cannot be read, and how to mend it; else ""."""
    return look(p)[1]


def look(p) -> tuple[dict, str]:
    """`load` and `problem` from one reading."""
    cat, wrong = _read_catalog(p)
    return cat, wrong and (
        f"{store(p)} cannot be read ({wrong}), so ccx does not know which folder is which project, nor what was set for "
        "it, and takes each as L0. Run `ccx projects scan`; if it says that there are no project roots, "
        "`ccx projects scan --root DIR` with the folder your projects are in (项目目录读不出，先都按 L0 算：重新扫描一次就好)")


def save(p, cat: dict) -> Path:
    atomic_json(store(p), cat)
    return store(p)


# ---- reading one folder ----

def _names(d: Path) -> tuple[set[str], list[str]]:
    """(file names, sub-folder names) of d; empty when it can't be read."""
    files, dirs = set(), []
    try:
        with os.scandir(d) as it:
            for e in it:
                try:
                    is_dir = e.is_dir()
                except OSError:
                    continue
                if is_dir:
                    dirs.append(e.name)
                else:
                    files.add(e.name)
    except OSError:
        pass
    return files, sorted(dirs)


def _kind(files: set[str], dirs: list[str], depth: int) -> str | None:
    if ".git" in files or ".git" in dirs:
        return "git"
    if any(f in files for f in RULE_FILES + BUILD_FILES):
        return "marked"
    if depth == 1 and any(f in files for f in README_NAMES):
        return "marked"
    return None


def is_one(folder: Path) -> bool:
    """Does the folder itself have a mark of a project?"""
    return bool(_kind(*_names(folder), 1)) or (folder / ".ccx" / "context.md").exists()


def _read(f: Path, limit: int | None = 20000) -> str:
    try:
        return f.read_text(encoding="utf-8", errors="replace")[:limit]
    except OSError:
        return ""


def _read_tail(f: Path, limit: int) -> str:
    """The last `limit` bytes of a text file, from the first whole line on.

    A file up to `limit` bytes reads exactly as `_read` does. A bigger one is read from its end
    (the start of a log is the old part), and the first line is dropped unless the cut fell right
    after a newline: it may be half a line, or start in the middle of a multi-byte character (#1011).
    When the last record is longer than `limit` there is no whole line in the tail and the result is empty
    (before, an older few records showed); this is a known tradeoff.
    """
    try:
        size = f.stat().st_size
        if size <= limit:
            return _read(f, limit)
        with open(f, "rb") as fh:
            fh.seek(size - limit - 1)
            data = fh.read()
    except OSError:
        return ""
    if data[:1] != b"\n":                    # the byte before the cut: not a newline, so the first line is partial
        cut = data.find(b"\n")
        data = data[cut:] if cut >= 0 else b""
    return data.decode("utf-8", errors="replace").replace("\r\n", "\n")


def _plain(s: str) -> str:
    s = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", s)               # images
    s = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", s)           # links -> their text
    s = re.sub(r"<[^>]+>", "", s)
    s = s.replace("**", "").replace("__", "").replace("`", "")
    return re.sub(r"\s+", " ", s).strip()


def title_and_summary(text: str) -> tuple[str, str]:
    """The first `# ` heading and the first paragraph of prose (badges, html, code, imports and rules skipped)."""
    title, para, fence = "", [], False
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("```"):
            fence = not fence
            continue
        if fence:
            continue
        if line.startswith("#"):
            if not title and line.startswith("# "):
                title = _plain(line[2:])
            if para:
                break
            continue
        if not line:
            if para:
                break
            continue
        if line.startswith(("<!--", "[![", "![", "<", "@", "---", "===", "|", "-->")):
            continue
        if (" | " in line and len(_plain(line)) < 40) or line.count(" · ") >= 3:
            continue                    # a language switch: "[中文](README.zh.md) | English"
        para.append(line.lstrip("> ").strip())
    s = _plain(" ".join(para))
    if len(s) > 220:
        s = s[:217].rstrip() + "..."
    return title, s


def _git(d: Path, *args: str) -> str:
    try:
        r = subprocess.run([git_exe(d), "-C", str(d), *args], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=10, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return ""
    return r.stdout if r.returncode == 0 else ""


def _remote_url(d: Path) -> str:
    """The origin URL (else the first remote's) from the repository's own config file; no git process."""
    cfg = _read(d / ".git" / "config", limit=None) if (d / ".git").is_dir() else ""
    # A complete key can start immediately after the header or on a later line. Never match the tail of pushurl.
    urls = re.findall(r'^[ \t]*\[remote "([^"\n]+)"\](?:[^\[\n]*\n)*?'
                      r'[ \t]*url[ \t]*=[ \t]*(.*)', cfg, re.I | re.M)
    line = next((u for n, u in urls if n == "origin"), urls[0][1] if urls else "")
    # One literal, optionally quoted. Keep internal spaces and quoted comment characters.
    literal = re.fullmatch(r'("[^"]*"[ \t]*|[^"#;]*)(?:[#;].*)?', line)
    if not literal:
        return ""
    url = literal[1].rstrip(" \t").strip('"')
    # Git doubles backslashes in Windows paths. Leave other escapes and continuations to Git.
    if "\\" in url.replace("\\\\", ""):
        return ""
    return url.replace("\\\\", "\\")


def _remote_name(d: Path) -> str:
    url = _remote_url(d)
    if not url:
        return ""
    return re.sub(r"\.git$", "", url.replace("\\", "/").rstrip("/").replace(":", "/").rsplit("/", 1)[-1])


def _remote_key(url: str) -> str:
    """One spelling for one remote: `https://u@Host/a/B.git`, `git@host:a/b` and `host/a/b/` are the same repository."""
    u = url.strip().replace("\\", "/").rstrip("/")
    if not u:
        return ""
    u = re.sub(r"\.git$", "", u)
    if "://" in u:
        u = u.split("://", 1)[1]
        host, sep, path = u.partition("/")
        u = host.rsplit("@", 1)[-1] + sep + path          # a password may hold an @: the last one ends the user part
    elif re.match(r"^[^/:]+@[^/:]+:", u) or re.match(r"^[^/@:]{2,}:[^/]", u):
        host, _, path = u.partition(":")
        u = host.rsplit("@", 1)[-1] + "/" + path
    return u.casefold()


def local_fetch_identity(root: Path, env: dict) -> tuple[str, str]:
    """Catalog comparison key and digest of the exact fetch target. Read only the selected checkout's config.

    Let Git parse the complete local file without following includes, applying address rewrites or contacting
    a remote. The identity must not depend on a push URL, user settings or a truncated display string.
    """
    result = subprocess.run([git_exe(root), "-C", str(root), "config", "--no-includes", "--file",
                             str(root / ".git" / "config"), "-z", "--get-regexp",
                             r"^(remote\..*\..+|include\.path|includeif\..*\.path|"
                             r"extensions\.worktreeconfig|core\.worktree|url\..*\.insteadof)$"],
                            env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=10)
    if result.returncode == 1 and not result.stdout:      # no remote and no indirection
        return "", ""
    problem = f"cannot determine a direct local fetch URL for {root}"
    if result.returncode or not result.stdout.endswith(b"\0"):
        raise ValueError(problem)
    remotes = {}
    for row in result.stdout[:-1].decode("utf-8").split("\0"):
        key, _, url = row.partition("\n")
        # Any setting names a remote, even a lone fetch refspec. remote.pushDefault has no subsection.
        m = re.fullmatch(r"remote\.(.+)\.([^.]+)", key)
        if not m:                                       # an include, separate worktree config or URL rewrite
            raise ValueError(problem)
        urls = remotes.setdefault(m[1], [])
        if m[2] == "url":
            if not url.strip() or not url.isprintable():  # an empty value can reset the list
                raise ValueError(problem)
            urls.append(url)
    if "origin" not in remotes and len(remotes) != 1:
        raise ValueError(problem)
    name = "origin" if "origin" in remotes else next(iter(remotes))
    if not remotes[name]:
        raise ValueError(problem)
    url = remotes[name][0]                                # Git fetches from the first URL
    return _remote_key(url), hashlib.sha256(f"{name}\0{url}".encode()).hexdigest()


def _package_name(d: Path, files: set[str]) -> str:
    if "package.json" in files:
        try:
            return str(json.loads(_read(d / "package.json")).get("name") or "")
        except ValueError:
            pass
    if "pyproject.toml" in files:
        m = re.search(r'(?m)^name\s*=\s*"([^"]+)"', _read(d / "pyproject.toml"))
        if m:
            return m.group(1)
    return ""


def _commands(d: Path, files: set[str]) -> list[str]:
    """The commands a project installs (pyproject [project.scripts], package.json bin): what people call it by."""
    out: list[str] = []
    if "pyproject.toml" in files:
        import tomllib
        try:
            out += list((tomllib.loads(_read(d / "pyproject.toml")).get("project") or {}).get("scripts") or {})
        except ValueError:
            pass
    if "package.json" in files:
        try:
            b = json.loads(_read(d / "package.json")).get("bin")
            out += list(b) if isinstance(b, dict) else []
        except ValueError:
            pass
    return out[:5]


def _journal_tail(d: Path, n: int = 3, limit: int = 400000) -> list[str]:
    from .logfile import log_lines          # cut at the newline only: a record with U+2028 in it is one line (#1002)
    out = []
    for line in log_lines(_read_tail(d / ".ccx" / "journal.jsonl", limit))[-n:]:
        try:
            e = json.loads(line)
        except ValueError:
            continue
        t = str(e.get("text") or "") if isinstance(e, dict) else ""
        if t:
            out.append(t[:160])
    return out


def _mtime(d: Path, files: set[str]) -> float:
    best = 0.0
    for name in list(files)[:200]:
        try:
            best = max(best, (d / name).stat().st_mtime)
        except OSError:
            continue
    return best


def _aliases(name: str, titles: list[str], extra: list[str]) -> list[str]:
    out: list[str] = []

    def add(x: str) -> None:
        x = x.strip(" -—:：()（）[]")
        if x and len(x) <= 60 and x.casefold() not in {a.casefold() for a in out}:
            out.append(x)
    add(name)
    for t in titles:
        if not t:
            continue
        add(re.split(r"\s+[—–-]\s+|[:：（(]", t)[0])
        for cjk in CJK.findall(t):
            add(cjk)
        for m in re.findall(r"\(formerly ([^)]+)\)", t):
            add(m)
    for x in extra:
        if x:
            add(x)
    return out


def _worked_in(d: Path, files: set[str], dirs: list[str]) -> bool:
    return ".ccx" in dirs or "topics" in dirs or any((d / f).exists() for f in STATE_FILES)


def describe(d: Path, files: set[str], dirs: list[str], inherited: list[str], kind: str, left_out=None) -> dict:
    readme = next((d / f for f in README_NAMES if f in files), None)
    titles, summary = [], ""
    for f in [readme] + [d / r for r in RULE_FILES if r in files] + \
             [d / z for z in ("README.zh.md", "README_zh.md") if z in files]:
        if f is None:
            continue
        t, s = title_and_summary(_read(f))
        titles.append(t)
        summary = summary or s
    keywords = []                       # titles of the READMEs one level down (pet/README.md: "Desk pet ...")
    for name in dirs:
        if name.startswith(".") or name.casefold() in SKIP_DIRS - {"docs", "src"}:
            continue
        if TEMP_NAME.fullmatch(name) or (left_out and left_out(str(d / name))):
            continue                    # a folder the scan leaves out says nothing about its parent either
        sf, _ = _names(d / name)
        sr = next((d / name / f for f in README_NAMES if f in sf), None)
        if sr:
            t, s = title_and_summary(_read(sr, 6000))
            if t:
                keywords.append(t)
            summary = summary or s
        if len(keywords) >= 8:
            break
    own_rules = [str(d / r) for r in RULE_FILES if r in files]
    commits, last = [], 0.0
    if kind == "git":
        for line in _git(d, "log", "-5", "--format=%ct%x1f%s").splitlines():
            ts, _, subj = line.partition("\x1f")
            if ts.isdigit():
                last = max(last, float(ts))
                commits.append(subj.strip()[:120])
    journal = _journal_tail(d)
    jf = d / ".ccx" / "journal.jsonl"
    if jf.exists():
        last = max(last, jf.stat().st_mtime)
    last = max(last, _mtime(d, files))
    topics = []
    if "topics" in dirs:
        topics = [n for n in _names(d / "topics")[1]
                  if not (TEMP_NAME.fullmatch(n) or (left_out and left_out(str(d / "topics" / n))))][:40]
    return {
        "name": d.name,
        "path": str(d),
        "summary": summary,
        "aliases": _aliases(d.name, titles, [_remote_name(d), _package_name(d, files),
                                                     *_commands(d, files)]),
        "rules": own_rules + [r for r in inherited if r not in own_rules],
        "state": [s for s in STATE_FILES if (d / s).exists()] + (["topics/"] if topics else []),
        "topics": topics,
        "git": kind == "git",
        "remote": _remote_key(_remote_url(d)) if kind == "git" else "",
        "last_active": int(last),
        "recent": commits[:3],
        "journal": journal,
        "keywords": keywords,
    }


# ---- walking the roots ----

def _same(a: str, b: str) -> bool:
    return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b))


def _inside(path: str, base: str) -> bool:
    """path is base or under it; both as `_real` spells them."""
    return path == base or path.startswith(os.path.join(base, ""))


def exclusions(entries: list[str]) -> tuple[list[str], list[str]]:
    """projects.exclude split into (absolute once `~` is expanded, the rest). A relative one is not used: it would
    mean another folder in every directory a scan is started from."""
    ok, bad = [], []
    for x in entries:
        full = os.path.expanduser(x)
        if os.path.isabs(full):
            ok.append(full)
        else:
            bad.append(x)
    return ok, bad


def _left_out(roots: list[str], exclude: list[str]):
    """A test on a folder: under an excluded one, or under the system temp folder. A root that is itself inside the
    temp folder was named on purpose, so the temp rule does not apply below it."""
    temp = _real(tempfile.gettempdir())             # real path: Windows may give the 8.3 short form
    banned = [_real(x) for x in exclusions(exclude)[0]]
    named = [r for r in (_real(os.path.expanduser(x)) for x in roots) if _inside(r, temp)]

    def left_out(path: str) -> bool:
        k = _real(path)
        return any(_inside(k, b) for b in banned) or (_inside(k, temp) and not any(_inside(k, n) for n in named))
    return left_out


def scan(roots: list[str], max_depth: int = MAX_DEPTH, exclude: list[str] | None = None) -> dict:
    """The catalog of every project under the roots; a linked Git worktree is listed under its repository."""
    cat = dict(fold(_scan_raw(roots, max_depth, exclude)))
    cat.pop("_folded", None)                    # the marks are for this process only, never saved
    cat.pop("_raw", None)
    return cat


def _full(path: str) -> Path:
    """The whole path without "..", because the catalog is read from other folders and compared as text. A link stays as
    given, unless a ".." after it leads elsewhere: then the real folder."""
    p = Path(path).expanduser().absolute()
    flat = Path(os.path.normpath(p))
    return flat if os.path.realpath(flat) == os.path.realpath(p) else Path(os.path.realpath(p))


def _scan_raw(roots: list[str], max_depth: int = MAX_DEPTH, exclude: list[str] | None = None) -> dict:
    left_out = _left_out(roots, exclude or [])
    found: dict[str, dict] = {}         # normcase(real path) -> entry
    links: list[tuple[Path, int, list[str]]] = []
    missing: list[str] = []
    walked: list[str] = []

    def walk(d: Path, depth: int, inherited: list[str]) -> int:
        """Record the projects inside d (d itself excluded); how many of them are d's direct children."""
        direct = 0
        real_d = os.path.realpath(d)
        _, dirs = _names(d)
        for name in dirs:
            if name.startswith(".") or name.casefold() in SKIP_DIRS or TEMP_NAME.fullmatch(name):
                continue
            c = d / name
            real = os.path.realpath(c)
            if left_out(real):
                continue
            if not _same(real, os.path.join(real_d, name)):
                links.append((c, depth + 1, inherited))
                continue
            key = os.path.normcase(real)
            if key in found:
                continue
            files, sub = _names(c)
            kind = _kind(files, sub, depth + 1)
            rules = [str(c / r) for r in RULE_FILES if r in files]
            if kind == "git":
                found[key] = describe(c, files, sub, inherited, kind, left_out)
                direct += 1
                continue
            before = set(found)
            inner = walk(c, depth + 1, rules + inherited) if depth + 1 < max_depth else 0
            if kind and (not inner or _worked_in(c, files, sub)):
                # a project (its own repositories inside, e.g. shared/source/X, stay projects of their own); a
                # folder with projects right inside it and no work of its own (.ccx, topics, STATUS) is a group
                found[key] = describe(c, files, sub, inherited, kind, left_out)
                direct += 1
                for k in set(found) - before - {key}:
                    found[k].setdefault("parent", found[key]["name"])
        return direct

    for r in roots:
        root = _full(r)
        if not root.is_dir():
            missing.append(str(root))
            continue
        if left_out(str(root)):
            continue
        walked.append(os.path.realpath(root))
        files, _ = _names(root)
        walk(root, 0, [str(root / x) for x in RULE_FILES if x in files])
    for c, depth, inherited in links:
        real = os.path.realpath(c)
        key = os.path.normcase(real)
        if key in found:
            found[key].setdefault("also_at", []).append(str(c))
            continue
        if any(os.path.normcase(real).startswith(os.path.normcase(w) + os.sep) or _same(real, w) for w in walked):
            continue                    # a link into a root: what it points at was (or will be) walked there
        if not Path(real).is_dir():
            continue
        files, sub = _names(c)
        kind = _kind(files, sub, depth)
        if kind:
            e = describe(Path(real), files, sub, inherited, kind, left_out)
            e["also_at"] = [str(c)]
            found[key] = e
    projects = sorted(found.values(), key=lambda e: -e["last_active"])
    _unique_names(projects)
    return {"scanned_at": int(time.time()), "roots": [str(_full(r)) for r in roots],
            "missing_roots": missing, "projects": projects}


def named_new(text: str, roots: list[str], known: list[Path], exclude: list[str], now: float | None = None) -> list[tuple[Path, bool]]:
    """Folders the text names that no scan has seen yet: right under a root, or beside a known project. True: it looks like a
    project. Without a mark it counts only under a root, or beside a project when it is new (often still empty), and the person
    should be asked. Cheap: folder names are read, no tree."""
    left_out, have = _left_out([*roots, *(str(k.parent) for k in known[:BESIDE])], exclude), {_real(str(k)) for k in known}
    under = {_real(str(_full(r))): _full(r) for r in roots}
    beside = {_real(str(k.parent)): k.parent for k in known[:BESIDE]}
    out, said, new = [], " ".join(text.casefold().split()), (now or time.time()) - NEW_S
    for key, base in {**beside, **under}.items():
        for name in _names(base)[1]:
            if " ".join(name.casefold().split()) not in said or name.startswith(".") or name.casefold() in SKIP_DIRS or TEMP_NAME.fullmatch(name) or not _said_at(name, text):
                continue
            c = base / name
            real = _real(str(c))
            if real in have or left_out(real) or any(_inside(k, real) for k in have) or _worktree_home(str(c)):
                continue
            have.add(real)
            marked = bool(_kind(*_names(c), 1))
            with contextlib.suppress(OSError):
                if marked or key in under or c.stat().st_mtime > new:
                    out.append((c, marked))
    return out


def _unique_names(projects: list[dict]) -> None:
    """Two folders with one name become parent/name (the catalog's names are what people type)."""
    by: dict[str, list[dict]] = {}
    for e in projects:
        by.setdefault(e["name"].casefold(), []).append(e)
    for same in by.values():
        if len(same) > 1:
            for e in same:
                e["name"] = f"{Path(e['path']).parent.name}/{Path(e['path']).name}"


def refresh(p, cfg: dict, roots: list[str] | None = None) -> dict:
    """Scan the given roots (else the configured ones, else the ones the last scan used) and save the catalog."""
    roots = roots or configured_roots(cfg) or load(p).get("roots") or []
    if not roots:
        if wrong := _read_catalog(p)[1]:
            raise ValueError(f"{store(p)} cannot be read ({wrong}) and projects.roots is not set, so the folders it was "
                             "made from are not known: `ccx projects scan --root DIR` (项目目录读不出，请给出项目所在的文件夹)")
        raise ValueError('no project roots: `ccx config set projects.roots "DIR;DIR"`, or '
                         "`ccx projects scan --root DIR`")
    depth = int((cfg.get("projects") or {}).get("max_depth") or MAX_DEPTH)
    exclude = _configured(cfg, "exclude")
    cat = scan(roots, depth, exclude)
    ignored = exclusions(exclude)[1]
    if ignored:
        cat["ignored_exclude"] = ignored
    save(p, cat)
    return cat


# ---- one repository seen several times (#835) ----

def _real(path: str) -> str:
    try:
        return os.path.normcase(os.path.realpath(path))
    except (OSError, ValueError, RuntimeError):         # RuntimeError: a symlink loop (3.11, 3.12)
        return os.path.normcase(os.path.abspath(path))


def _is_dir(path: str) -> bool:
    try:
        return os.path.isdir(path)
    except (OSError, ValueError):
        return False


def _worktree_home(path: str) -> str | None:
    """The repository whose linked worktree (`git worktree add`) this folder is, or None. It is the judgement the
    live workbench uses to show a worktree under its repository (`gitpaths._group`): a file read, no git process;
    a submodule, a bare repository's worktree and a broken `.git` file are not worktrees here."""
    from .gitpaths import _group
    home = Path(path)
    repo = _group(home)
    return str(repo) if repo != home else None


def fold(cat: dict, live: bool = True) -> dict:
    """The catalog as it is looked through, never written back: a linked worktree of a repository that is in the
    catalog is listed under that repository (`worktrees`: name, path, aliases, last_active) instead of as a project
    of its own, and, with `live`, a folder that no longer exists is left out (the catalog is rebuilt only at its next
    scan). Two clones of one remote stay two projects; each may hold changes of its own. Catalogs scanned before this
    kept worktrees as projects: they are folded here, so it needs no rescan. Each folder is looked at once; one
    that cannot be read costs only its own entry. The result is marked, so folding it again is free."""
    mode = "live" if live else "all"
    if cat.get("_folded") == mode:
        return cat
    entries = cat.get("projects") or []
    rows = []                                   # (entry, real path key): only the folders that are there (when live)
    for e in entries:
        if live and not _is_dir(e["path"]):
            continue
        rows.append((e, _real(e["path"])))
    keyed = {}
    for e, k in rows:
        keyed.setdefault(k, e)
    adopted: dict[int, list[tuple[dict, str]]] = {}
    kept = []
    for e, k in rows:
        home = None
        if e.get("git"):
            try:
                home = _worktree_home(e["path"])
            except (OSError, ValueError, UnicodeDecodeError, RuntimeError, ImportError):
                home = None
        main = keyed.get(_real(home)) if home else None
        if main is not None and main is not e:
            adopted.setdefault(id(main), []).append(
                ({"name": e["name"], "path": e["path"], "aliases": list(e.get("aliases") or []),
                  "rules": e.get("rules") or [], "last_active": e.get("last_active") or 0}, k))
            continue
        kept.append(e)
    out = []
    for e in kept:
        wts, seen = [], set()
        own = [(w, None) for w in e.get("worktrees") or []]
        for w, k in own + adopted.get(id(e), []):
            if k is None:
                if live and not _is_dir(w["path"]):
                    continue
                k = _real(w["path"])
            if k not in seen:
                seen.add(k)
                wts.append(w)
        if wts != (e.get("worktrees") or []):
            e = {**e, "worktrees": wts,
                 "last_active": max([e.get("last_active") or 0] + [w.get("last_active") or 0 for w in wts])}
        out.append(e)
    return {**cat, "projects": out, "_folded": mode, "_raw": cat.get("_raw", cat)}

def _in_worktree(e: dict, w: dict) -> dict:
    """The repository's entry, pointed at one of its worktrees: same name, aliases and summary, the folder (and the
    rule files inside it) of that worktree, with the rules of the folders around it as well."""
    old, new = e["path"], w["path"]

    def swap(f: str) -> str:
        tail = f[len(old):]
        inside = os.path.normcase(f[:len(old)]) == os.path.normcase(old) and (not tail or tail[0] in "\\/")
        return new + tail if inside else f
    rest = {k: v for k, v in e.items() if k not in ("worktrees", "also_at")}
    return {**rest, "path": new, "worktree_of": old,
            "rules": list(dict.fromkeys([*(w.get("rules") or []), *(swap(f) for f in e.get("rules") or [])]))}


def by_folder(cat: dict) -> dict[str, dict]:
    """The entries by the folder they really are (`_real`), a project's worktrees too (with their own rule files): the
    catalog keeps a path as `scan` was given it, which may go through a link. Of two for one folder the first listed
    counts. `also_at` is left out: those are other names of the same folder, and one that points elsewhere by now would
    name the wrong project. So is a path that is not absolute (an old scan of `--root .`): it says nothing here."""
    out, listed = {}, cat.get("projects") or []
    for of in (lambda e: [e], lambda e: [_in_worktree(e, w) for w in e.get("worktrees") or []]):    # its own first
        for e in listed:
            try:
                for x in of(e):
                    if Path(x["path"]).is_absolute():       # not os.path.isabs: before 3.13 it takes a path without a drive
                        out.setdefault(_real(x["path"]), x)
            except (KeyError, OSError, TypeError, ValueError, AttributeError, RuntimeError):
                continue
    return out


def _hits(cat: dict, raw: str) -> list[dict]:
    want = raw.casefold()

    def is_path(x: str) -> bool:
        return _same(want, x) or _same(raw, x)
    entries = cat.get("projects") or []
    hits = [e for e in entries
            if want == e["name"].casefold() or want in (a.casefold() for a in e.get("aliases") or [])
            or is_path(e["path"])]
    if not hits and os.path.isabs(raw):         # the same folder by another way (#1578); before a name kept from the scan
        hits = [e for e in [by_folder(cat).get(_real(raw))] if e]
    hits = hits or [e for e in entries if any(is_path(x) for x in e.get("also_at") or [])]
    if hits:
        exact = [e for e in hits if e["name"].casefold() == want]
        return exact or hits
    # a worktree named on purpose (its folder or its own name) is that folder, under its repository's entry
    return [_in_worktree(e, w) for e in entries for w in e.get("worktrees") or []
            if want == w["name"].casefold() or want in (a.casefold() for a in w.get("aliases") or [])
            or is_path(w["path"])]


def find(cat: dict, name: str) -> dict | None:
    """The entry whose name, alias or path is exactly `name` (case-insensitive), or whose folder an absolute path
    leads to, through links on either side; None if none or several. A folder
    that is gone loses to one that is there; a project whose folder is gone is still found when nothing else is."""
    entry, _ = lookup_exact(cat, name)
    return entry


def lookup_exact(cat: dict, name: str) -> tuple[dict | None, str | None]:
    """Return the exact match and any reason to refuse a fuzzy fallback."""
    raw = name.strip()
    hits = _hits(fold(cat), raw)
    if hits:
        want = raw.casefold()
        if not any(h["name"].casefold() == want for h in hits):
            # found only by an alias: not when a project of exactly that name is gone, the person says which
            gone = [e for e in fold(cat.get("_raw", cat), live=False).get("projects") or []
                    if e["name"].casefold() == want and not _is_dir(e["path"])]
            if gone:
                holders = ", ".join(h["name"] for h in hits)
                return None, (f"the folder of the project named exactly {gone[0]['name']!r} is gone "
                              f"({gone[0]['path']}). "
                              f"That name is also an alias for {holders}. Give the intended project name or path.")
    else:
        hits = _hits(fold(cat.get("_raw", cat), live=False), raw)
    return (hits[0] if len(hits) == 1 else None), None


def brief_row(e: dict) -> dict:
    return {"name": e["name"], "summary": (e.get("summary") or "")[:90],
            "last_active": time.strftime("%Y-%m-%d", time.localtime(e["last_active"])) if e.get("last_active")
            else ""}


# ---- finding a project from one sentence ("改一下那个桌宠", "the harness PR") ----

# words that say what to do, not which project
STOP_EN = {"the", "a", "an", "that", "this", "my", "our", "one", "fix", "change", "update", "edit", "open", "look",
           "at", "in", "on", "of", "for", "to", "and", "or", "project", "repo", "pr", "prs", "issue", "please", "can",
           "you", "it", "with", "about", "work", "go", "let", "lets", "some", "new", "old", "again", "do", "make",
           "bug", "bugs", "thing", "stuff"}
STOP_ZH = ("帮我", "改一下", "改改", "修一下", "修改", "看一下", "看看", "那个", "这个", "一下", "项目", "仓库", "里面",
           "里的", "上的", "继续", "接着", "处理", "弄一下", "我的", "我们", "的", "了", "吧", "呢", "把", "给", "再",
           "那个", "这个", "问题", "东西", "部分")
VERB_ZH = "改修看做弄查跑开写"
# where a word was found, and how much that says (an exact name says most)
WEIGHTS = (("name", 10), ("alias", 8), ("path", 5), ("keyword", 5), ("topic", 4), ("summary", 3), ("recent", 3))


def _terms(text: str) -> list[str]:
    """English/latin words and Chinese pieces of the sentence that can name a project."""
    t = text.casefold()
    words = [w for w in re.findall(r"[a-z0-9][a-z0-9._+-]*[a-z0-9]|[a-z0-9]", t)
             if w not in STOP_EN and len(w) >= 2]
    out = list(dict.fromkeys(words))
    for run in CJK.findall(t):
        for s in STOP_ZH:
            run = run.replace(s, " ")
        for piece in run.split():
            if len(piece) > 2 and piece[0] in VERB_ZH:
                piece = piece[1:]       # "改桌宠" -> "桌宠"
            if len(piece) >= 2 and piece not in out:
                out.append(piece)
    return out


def _fields(e: dict) -> dict[str, list[str]]:
    parts = [x for x in re.split(r"[\\/]", e["path"]) if x][-3:-1]
    return {"name": [e["name"]], "alias": e.get("aliases") or [], "path": parts,
            "keyword": e.get("keywords") or [], "topic": e.get("topics") or [], "summary": [e.get("summary") or ""],
            "recent": (e.get("recent") or []) + (e.get("journal") or [])}


def _bigrams(s: str) -> list[str]:
    return [s[i:i + 2] for i in range(len(s) - 1)] or [s]


def _hit(term: str, texts: list[str]) -> tuple[float, str]:
    """How well `term` is found in these texts (1 = as it is, less = in part), and the text it was found in."""
    best, where = 0.0, ""
    cjk = bool(CJK.fullmatch(term))
    for raw in texts:
        t = raw.casefold()
        if not t:
            continue
        if term in t:
            q = 1.0
        elif cjk and len(term) > 2:
            grams = _bigrams(term)
            frac = sum(g in t for g in grams) / len(grams)
            q = 0.8 * frac if frac >= 0.5 else 0.0
        elif not cjk and len(term) >= 4:
            q = max((difflib.SequenceMatcher(None, term, w).ratio() for w in re.split(r"[^a-z0-9]+", t)
                     if len(w) >= 4), default=0.0)
            q = 0.7 * q if q >= 0.8 else 0.0
        else:
            q = 0.0
        if q > best:
            best, where = q, raw
    return best, where


def _score(e: dict, terms: list[str]) -> tuple[float, list[str]]:
    fields = _fields(e)
    total, why = 0.0, []
    for term in terms:
        best, said = 0.0, ""
        for field, w in WEIGHTS:
            q, text = _hit(term, fields[field])
            if q and w * q > best:
                exact = field in ("name", "alias") and text.casefold() == term
                best = w * q + (2 if exact else 0)
                said = f"{field} {text[:60]!r} has {term!r}"
        if not best and CJK.fullmatch(term) and len(term) > 2:
            # the pieces of a longer Chinese phrase found in different places ("月球" in a title, "短片" in the summary)
            grams = _bigrams(term)
            got = [max((w for field, w in WEIGHTS if any(g in t.casefold() for t in fields[field])), default=0)
                   for g in grams]
            if sum(1 for x in got if x) * 2 >= len(grams):
                best = 0.8 * sum(got) / len(grams)
                said = f"parts of {term!r}: " + ", ".join(g for g, x in zip(grams, got) if x)
        if best:
            total += best
            why.append(said)
    return total, why


def where(cat: dict, text: str, limit: int = 5) -> dict:
    """Candidates for the project a sentence is about, best first: score, confidence 0..1 and why. `pick` is set
    only when one candidate is clearly ahead; otherwise the person (or the lead) chooses."""
    terms = _terms(text)
    rows = []
    now = time.time()
    for e in fold(cat).get("projects") or []:
        s, why = _score(e, terms)
        if s <= 0:
            continue
        if e.get("last_active") and now - e["last_active"] < 7 * 86400:
            s += 0.5                    # a tie goes to what was worked on this week
        rows.append((s, e, why))
    rows.sort(key=lambda r: (-r[0], -(r[1].get("last_active") or 0)))

    def confidence(s: float, why: list[str]) -> float:
        # how strongly the words it matched point at it (12 = an exact name), less when words matched nothing
        n = max(1, len(why))
        return round(min(1.0, s / (12.0 * n)) * (n / max(1, len(terms))) ** 0.5, 2)
    cands = [{"name": e["name"], "path": e["path"], "score": round(s, 1), "confidence": confidence(s, why),
              "why": why, "summary": (e.get("summary") or "")[:90]} for s, e, why in rows[:limit]]
    # two clones of one remote are not merged (each may have changes of its own): say so, the person chooses
    remotes = [(e.get("remote") if "remote" in e else _remote_key(_remote_url(Path(e["path"])))) or ""
               for _, e, _ in rows[:limit]]
    for i, (c, (_, e, _)) in enumerate(zip(cands, rows)):
        if e.get("worktrees"):                  # the folder used is the repository's; its worktrees are named
            c["worktrees"] = [w["name"] for w in e["worktrees"]]
        same = [cands[j]["path"] for j in range(len(cands)) if j != i and remotes[i] and remotes[j] == remotes[i]]
        if same:
            c["same_repo_as"] = same
    pick = None
    if cands:
        first, second = cands[0], (cands[1] if len(cands) > 1 else None)
        clear = second is None or first["score"] >= 1.5 * second["score"]
        # alone and found in a title or keyword (5+) is enough; with rivals it needs a clear lead and confidence
        if clear and (first["confidence"] >= 0.4 or (second is None and first["score"] >= 5)):
            pick = first["name"]
    return {"query": text, "terms": terms, "pick": pick, "candidates": cands}


# ---- delegating into a project (ccx run --project) ----

APPROVAL = re.compile(r"审批|批准|授权|同意后|冻结|签字|approv|authori[sz]|sign-?off|frozen|freeze", re.I)


def _said_at(name: str, sentence: str) -> list[tuple[int, int]]:
    """Where `name` stands in the sentence. In doubt it counts, also inside a path (that may be the folder that is
    gone): a needless refusal asks for the exact name, a miss starts work in the wrong project. It does not count
    - as part of a longer word: a letter, digit, "_", "-" or "+" beside it. Chinese has no spaces, so a Chinese
      character beside it ends the word, except for a name that is itself a Chinese verb ("改" in "改一下");
    - as a file ("name.ext"), and a one-letter name as a language or a drive ("C#", "C:\\"; "v#42" is an issue of v);
    - when the name is only a filler word ("old", "the")."""
    text, want = (" ".join(x.casefold().split()) for x in (sentence, name))
    if not want or want in STOP_EN or want in STOP_ZH:
        return []

    def cjk(ch: str) -> bool:
        return bool(CJK.fullmatch(ch * 2))

    def joins(a: str, b: str) -> bool:
        return all((ch.isalnum() or ch in "_-+") and (want in tuple(VERB_ZH) or not cjk(ch)) for ch in (a, b))
    out, i = [], text.find(want)
    while i >= 0:
        j = i + len(want)
        before, after = text[:i].rstrip("."), text[j:]
        other = (after[:1] == "." and after[1:2].isalnum() and not cjk(after[1])
                 or len(want) == 1 and re.match(r"#(?!\d)|:[\\/]", after))
        if not other and not (before and joins(before[-1], want[0])) and not (after and joins(want[-1], after[0])):
            out.append((i, j))
        i = text.find(want, i + 1)
    return out


def _is_absolute(words: str) -> bool:
    """A whole path, as this system or the other one writes it (Git Bash gives /d/x on Windows)."""
    return any(kind(words.strip()).is_absolute() for kind in (PurePosixPath, PureWindowsPath))


def leads_elsewhere(e: dict, words: str) -> bool:
    """`words` is a path the scan kept for `e`, and a link in it leads to another folder by now."""
    at = words.strip()
    return _is_absolute(at) and os.path.isdir(at) and _real(at) != _real(e["path"])


def resolve(cat: dict, words: str) -> dict:
    """The one project `words` names (a name, an alias, a path or a sentence); ValueError listing the candidates
    when there is none or more than one. A whole path names the project in that very folder or none."""
    if words.strip().startswith(("~/", "~\\")):
        words = os.path.expanduser(words.strip())
    if os.name == "nt":                     # Git Bash writes D:\\x as /d/x
        words = re.sub(r"^\s*/([A-Za-z])(?=/|$)", r"\1:/", words)
    e, refusal = lookup_exact(cat, words)
    if refusal:
        raise ValueError(f"--project {words!r}: {refusal}")
    if e and not leads_elsewhere(e, words):
        return e
    if _is_absolute(words):                 # a folder is that folder, never one with a name like it
        around = [e for e in fold(cat).get("projects") or [] if _real(words) != _real(e["path"])
                  and Path(_real(words)).is_relative_to(_real(e["path"]))]
        raise ValueError(f"--project {words!r}: no project of the catalog is in exactly this folder"
                         + (f"; it lies inside {max(around, key=lambda e: len(e['path']))['name']}, give that name if you "
                            "mean it" if around else "")
                         + "; `ccx projects` lists them, `ccx projects scan` looks for new ones")
    r = where(cat, words)
    if r["pick"]:
        picked = find(cat, r["pick"]) or {}
        said = {n: _said_at(n, words) for n in [r["pick"], *(picked.get("aliases") or [])]}
        for alias, spots in said.items():
            # "Widget" inside "Old Widget" is not said on its own; next to the project's real name it is, and is refused
            alone = [(i, j) for i, j in spots if not any(x <= i and j <= y and y - x > j - i
                                                         for other in said.values() for x, y in other)]
            refusal = lookup_exact(cat, alias)[1] if alone else None
            if refusal:
                raise ValueError(f"--project {words!r}: {refusal}")
        return picked
    names = ", ".join(f"{c['name']} ({c['confidence']})" for c in r["candidates"])
    raise ValueError(f"--project {words!r} does not name one project: "
                     + (f"candidates {names}; give the name" if names else "nothing in the catalog fits; "
                        "`ccx projects` lists them, `ccx projects scan` refreshes"))


def with_rules_now(e: dict, folder: Path | str, cat: dict | None = None) -> dict:
    """The entry with the rule files that `folder` has now, too, not only those the last scan saw: a worktree may have its own.
    With `cat`, those of the folders around it as well, up to the one that was scanned."""
    roots = [Path(os.path.realpath(_full(r))) for r in (cat or {}).get("roots") or []]
    around = [d for d in Path(os.path.realpath(folder)).parents if any(d == r or r in d.parents for r in roots)]
    here = [str(f) for d in (Path(folder), *around) for x in RULE_FILES if (f := d / x).is_file()]
    same = {os.path.realpath(x) for x in here}               # one file, however the way to it is written
    return {**e, "rules": [*here, *(x for x in e.get("rules") or [] if os.path.realpath(x) not in same)]}


def approval_rules(e: dict, limit: int = 12) -> list[dict]:
    """The lines of the project's rule files (its own and the ones it inherits) that speak of approval,
    authorization or a freeze, quoted as written. ccx shows them; whether a task is allowed is the lead's call."""
    out = []
    for f in e.get("rules") or []:
        for n, line in enumerate(_read(Path(f), 200000).splitlines(), 1):
            if APPROVAL.search(line) and line.strip():
                out.append({"file": f, "line": n, "text": line.strip()[:400]})
                if len(out) >= limit:
                    return out
    return out


def brief_header(e: dict) -> str:
    """What a sub-agent sent into the project is told first: where it is, what to read before working."""
    lines = [f"Project: {e['name']} ({e['path']})"]
    if e.get("rules"):
        lines.append("Read these rules first (nearest first) and follow them: " + "; ".join(e["rules"]))
    state = [s for s in e.get("state") or [] if s != "topics/"]
    if state:
        lines.append("Where things stand: " + "; ".join(state))
    return "\n".join(lines)


_HEADER = re.compile(r"Project: [^\n]* \([^\n]+\)\n(?:(?:Read these rules first|Where things stand)[^\n]*\n)*\n")


def without_header(text: str) -> str:
    """A task as it was given, without what `brief_header` put before it."""
    return _HEADER.sub("", text, count=1) if text.startswith("Project: ") else text


# ---- keeping the catalog fresh (session start) ----

REFRESH_GUARD_SEC = 600         # one background scan at a time: a start within 10 minutes of the last one waits


def refresh_due(p, cfg: dict, now: float | None = None) -> bool:
    """True when the catalog is older than [projects] refresh_hours (default 24; 0 = never) and there are roots
    to scan, or when roots are set but nothing was scanned yet."""
    hours = float((cfg.get("projects") or {}).get("refresh_hours", 24) or 0)
    if hours <= 0:
        return False
    now = now or time.time()
    cat = load(p)
    if not (configured_roots(cfg) or cat.get("roots")):
        return False
    guard = p.state / "projects.scanning"
    try:
        if now - guard.stat().st_mtime < REFRESH_GUARD_SEC:
            return False
    except OSError:
        pass
    return now - float(cat.get("scanned_at") or 0) > hours * 3600


def refresh_later(p, cfg: dict) -> bool:
    """At session start: rescan in a detached, windowless process when due (the start never waits; a scan of
    a few dozen projects takes a second or two). Returns whether one was started."""
    if not refresh_due(p, cfg):
        return False
    from .config import ccx_argv
    from .winproc import BACKGROUND as flags
    guard = p.state / "projects.scanning"
    guard.parent.mkdir(parents=True, exist_ok=True)
    guard.write_text(str(int(time.time())), encoding="utf-8")
    subprocess.Popen([*ccx_argv(), "projects", "scan"], env={**os.environ, "CCX_UNHEARD": "1"},
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, close_fds=True, cwd=str(p.state), **flags)
    return True
