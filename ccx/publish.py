"""`ccx report --publish`: the dashboard into the person's own private usage repository (report.publish_dir), as a commit
of its two files. Whatever else waits in that repository, staged or committed, is not ccx's to send: then nothing is
published, and the error says what it is."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from .config import Paths, load_config
from .ghpriv import check_private
from .osproc import which
from .printed import inside_quotes
from .runners import git_exe
from .transcript import redact_agreed, redact_all

FILES = ("usage/index.html", "usage/summary.json")
FOLDER = "a folder"
_HTTP = re.compile(r"[a-z][a-z0-9+.-]*://(?:[^/?#]*@)?(?P<host>\[[^\]/]*\]|[^/:?#]+)(?::(?P<port>\d+))?/+(?P<path>.+)", re.I)
_SSH = re.compile(r"(?:[^/@:]+@)?\[?(?P<host>[^/:\]]+)\]?:(?!//)/*(?P<path>.+)")         # git's short form


def publish(p: Paths, page: Path, summary: Path) -> dict:
    """Only numbers, run ids and labels are in the two files — never prompts or file contents."""
    # `<clone>#private=<address>`: the person says of that address that it is private
    target, *said = ((load_config(p).get("report") or {}).get("publish_dir") or "").split("#private=")
    if not target:
        raise ValueError("set the target first: ccx config set report.publish_dir <local clone of your private repo>")
    repo = Path(target).expanduser()
    if not (repo / ".git").exists():
        raise ValueError(f"{repo} is not a git clone")
    try:
        return _publish(repo, page, summary, target, {x.strip() for x in said})
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as e:
        raise ValueError(f"nothing was published: {e}. The page itself is at {page}") from e


def _publish(repo: Path, page: Path, summary: Path, folder: str, said: set[str]) -> dict:
    def run(*a) -> subprocess.CompletedProcess:
        return subprocess.run([git_exe(repo), *a], cwd=repo, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", stdin=subprocess.DEVNULL)

    def git(*a) -> str:
        if (r := run(*a)).returncode:
            raise RuntimeError(f"`git {a[0]}` failed in {repo}: {_said(r)}")
        return r.stdout.strip()

    def setting(name: str) -> str:
        return run("config", "--get", name).stdout.strip()

    branch = run("symbolic-ref", "--short", "-q", "HEAD").stdout.strip()
    upstream, ref = setting(f"branch.{branch}.remote"), setting(f"branch.{branch}.merge")
    if not (branch and upstream and ref):
        raise ValueError(f"{repo} is not on a branch that has one to push to; check one out there and run `git push -u` once")
    remote = setting(f"branch.{branch}.pushRemote") or setting("remote.pushDefault") or upstream
    if remote != upstream:
        ref = f"refs/heads/{branch}"
    urls = git("remote", "get-url", "--push", "--all", remote).splitlines()
    places = [_place(u) for u in urls]
    if (unasked := [x for x in dict.fromkeys(places) if x not in ("", FOLDER)]) and not said.issuperset(unasked):
        raise ValueError(_unsaid(folder, unasked))
    # where the branch is at each of them, "" for nowhere yet: asked, not what the clone remembers
    there = [next((line.split()[0] for line in git("ls-remote", "--", u, ref).splitlines() if line.split()[1] == ref), "") for u in urls]
    if any(x and run("merge-base", "--is-ancestor", x, "HEAD").returncode for x in there):
        raise ValueError(f"{remote} has commits that this branch of {repo} does not have yet; run `git pull` there first")

    def waiting() -> set[str]:
        """The files of the commits a push would send."""
        if run("rev-parse", "-q", "--verify", "HEAD").returncode:             # a new repository: no commit yet
            return set()
        plain = ("--no-renames", "--no-color", "--name-only")
        names = [git("log", "--no-show-signature", "-c", "--root", *plain, "--format=", "HEAD", *([f"^{x}"] if x else [])) for x in there]
        names += [git("diff", *plain, x, "HEAD") for x in there if x]          # what a merge took back is in no commit's list
        return {name for one in names for name in one.split("\n") if name}

    if other := waiting() - set(FILES):
        raise ValueError(f"{repo} has commits that are not pushed yet and change other files ({_few(other)}); push them "
                         "yourself first, or take them back")
    if other := set(git("diff", "--cached", "--no-renames", "--name-only").split("\n")) - {"", *FILES}:
        raise ValueError(f"{repo} has other files staged ({_few(other)}); commit or unstage them first")
    (repo / "usage").mkdir(parents=True, exist_ok=True)
    for source, name in zip((page, summary), FILES):
        if source.resolve() != (repo / name).resolve():
            shutil.copy2(source, repo / name)
    git("add", "--", *FILES)
    committed = bool(git("diff", "--cached", "--name-only", "--", *FILES))
    if committed:
        git("commit", "-m", f"usage report {time.strftime('%Y-%m-%d %H:%M')}", "--", *FILES)
    out = {"published": str(repo / "usage"), "committed": committed, "pushed": False,
           "private": ", ".join(dict.fromkeys({"": "yes", FOLDER: FOLDER}.get(x, "you said so") for x in places))}
    if other := (files := waiting()) - set(FILES):
        raise ValueError(f"a hook of {repo} put other files into the report's commit ({_few(other)}); it is there, not pushed")
    if files:
        r = run("push", "--no-follow-tags", "--recurse-submodules=no", remote, f"HEAD:{ref}")
        out.update({"pushed": True} if r.returncode == 0 else {"push_error": _said(r)})
    return out


def _few(names: set[str]) -> str:
    return ", ".join(sorted(names)[:3]) + (", ..." if len(names) > 3 else "")


def _said(r: subprocess.CompletedProcess) -> str:
    return redact_all(r.stderr or r.stdout or f"exit {r.returncode}").strip()[-300:]


def _place(url: str) -> str:
    """Where a push to `url` goes. "": to a repository that GitHub says is PRIVATE. FOLDER: to one on this machine. Else the
    address, without a login: nobody can be asked there. Raises for GitHub's others, and when it cannot be known."""
    # as git reads it: a folder has no colon before its first slash, but for a drive's on Windows; `//server/share` is no folder here
    path = re.sub(r"^file://(?:localhost(?=/)|(?=[A-Za-z]:[\\/]))?" if os.name == "nt" else r"^file://(?:localhost(?=/))?", "", url)
    drive = os.name == "nt" and re.match(r"[A-Za-z]:[\\/]", path)
    if path != url and not path.startswith("/") and not drive or re.match(r"/?(?:[\\/]|%2f|%5c){2}", path, re.I):
        return url
    if path != url or ":" not in url.split("/")[0] or drive:
        return FOLDER
    m = None if re.match(r"[\w+.-]+::", url) else (_SSH if "://" not in url else _HTTP).fullmatch(url)       # `x::`: git's helper x
    if not m:
        return url
    over_ssh = "://" not in url or re.match(r"(?:git\+)?ssh(?:\+git)?:", url, re.I) is not None
    host, port = _real_host(m["host"]) if over_ssh else (m["host"].lower(), "")
    if host.rstrip(".") not in ("github.com", "www.github.com", "ssh.github.com"):
        address = url[:m.start("host")] + host + url[m.end("host"):]
        if port and not m.groupdict().get("port"):                                        # as ~/.ssh/config has it for this name
            path = url[m.end("host"):].lstrip("]") if "://" in url else url[m.end("host"):].split(":", 1)[1]
            path = path if path.startswith("/") else "/~/" + path                         # from the home folder there
            address = f"ssh://{url[:m.start('host')].split('://')[-1].rstrip('[')}{host}:{port}{path}"
        return re.sub(r"(://[^/:@]*):[^/]*@", r"\1@", address) if over_ssh else re.sub(r"(?<=://)[^/]*@", "", address)
    name = re.sub(r"(?:\.git)?/*$", "", m["path"])
    try:
        check_private(name, "report.publish_dir", "ccx report --publish", at="github.com/")
    except (RuntimeError, OSError, subprocess.SubprocessError) as e:
        raise RuntimeError(f"ccx could not ask GitHub whether {name} is private ({e}). It needs `gh`, signed in to an account "
                           "that sees that repository") from e
    return ""


def _unsaid(folder: str, places: list[str]) -> str:
    """What the person has to say before ccx sends anything to these addresses: a line to copy, without quotes, which are shown
    with a backslash before them. A folder with spaces stands behind it."""
    value = "#private=".join([folder.replace("\\", "/") if os.name == "nt" else folder, *places])
    plain = [re.sub(r"(?:(?<=ssh://)|(?<=\+git://))[\w.%-]+@", "", x) for x in places]              # a user's name is no secret: `_place` took the password
    hidden = redact_agreed(" ".join(plain)) != " ".join(plain)
    if hidden or inside_quotes(value) != value or any(re.search(r"\s|\\", x) for x in places):
        value = "<the clone>#private=<the address>"
    say = value if re.fullmatch(r"[\w./:#@%+~=-]+", value) else "<the value>"
    shown = redact_agreed(", ".join(plain)) if hidden else ", ".join(places)
    return (f"{shown} is no repository on GitHub, so ccx cannot ask whether it is private. Only the person can say that it is, "
            f"once for each address: `ccx config set report.publish_dir {say}`"
            + (f"; the value, in double quotes, is `{value}`" if say != value else ""))


def _real_host(host: str) -> tuple[str, str]:
    """(the host, its port when it is not ssh's own) behind a name of the person's own in ~/.ssh/config (`github.com-work`)."""
    ssh = which("ssh")
    r = subprocess.run([ssh, "-G", "--", host], capture_output=True, text=True, encoding="utf-8", errors="replace",
                       stdin=subprocess.DEVNULL, timeout=20) if ssh else None
    real = re.search(r"^hostname (\S+)", r.stdout, re.M | re.I) if r and r.returncode == 0 else None
    at = (real[1] if real else host).lower()
    # ssh gives a name it does not know back as it is: git may be set to read another configuration than ssh does here
    name = at.removesuffix(".")
    if at == host.lower() and (re.match(r"github\.com[^a-z0-9]|[^.]*github[^.]*$", name) or not real and "." not in name):
        raise RuntimeError(f"ccx could not tell which site {host} is (`ssh -G {host}`)")
    port = re.search(r"^port (\d+)", r.stdout, re.M | re.I) if real else None
    return at, port[1] if port and port[1] != "22" else ""
