"""#706 / #650: what the read-mode guard lets through is run for real, and nothing may change.

`tests/test_readguard_706.py` checks the verdicts (`readguard.check`). This file checks the other half, which was only
done once by hand on Windows (PR #715, third review: 4070 inputs, the 3469 the guard allowed were executed with real
bash and real git, 0 files written): every input a generator makes is judged by `readguard.check`; each one it
ALLOWS is executed with a real shell in a throwaway Git repository, and the whole directory tree is compared before
and after. Refused inputs are never executed. A shell that is not installed is skipped.

What is compared: every file and directory under one temp folder, by name and content hash: the working tree, the
whole `.git` (config, hooks, refs, index, objects), and the folders HOME, TMPDIR, XDG_CONFIG_HOME and the directory
of GIT_CONFIG_GLOBAL point to, plus an `outside` folder whose absolute path the corpus uses as a write target. A
command that would write anywhere else would have to name a path the corpus does not contain.

Corpus (`build_corpus`, no random numbers): the hand-written lists of `test_readguard_706.py` (BYPASSES, COMMON,
CHAINED, UNPARSED, REVIEW_715, REVIEW_715_R2, OTHER_REFUSED, ALLOWED) taken as they are, then variants of them (an
environment prefix and a suffix: redirect, pipe, chain, comment, background), every `git` subcommand in the allow list
times its options (every allowed option, plus the dangerous ones that must be refused) times several argument tails,
the external readers times their options, and the dangerous options re-spelled at every position (quote pairs,
backslashes, glob characters, braces, control characters, look-alike dashes, whitespace kinds).

Which shell: Claude Code's docs (code.claude.com/docs/en/tools-reference, "Bash tool behavior", read 2026-12-01) say it
runs Git Bash on Windows (setup page) and that it "sources `~/.zshrc` for Zsh or `~/.bashrc` for Bash", i.e. it
follows the user's own shell; they do not say how that shell is picked (not verified: whether `$SHELL` decides). So
every shell found is tested: bash everywhere (Git Bash on Windows, never WSL's bash), zsh where installed (macOS has
it, Linux may), and on macOS also the system `/bin/bash` (3.2) when `bash` on PATH is another one. Each runs
`<shell> -c <command>`; bash with `--noprofile --norc`, zsh with `-f` (no startup files), so a developer's rc files
change nothing. Not modelled: the options and aliases Claude Code captures from a user's rc file.

zsh is also run with extra options that change splitting and globbing (`ZSH_OPTION_SETS`: `extendedglob`, `kshglob`
+`shglob`, `nullglob`, `globsubst`+`shwordsplit`, `rcquotes`+`ignorebraces`), because Claude Code sources the user's
`~/.zshrc`; `_ZSH_FORMS` puts zsh's pattern characters (`^x`, `x#`, `x~y`, `<1-9>`, `(a|b)`, `*(.)`, `=cmd`...) in front
of every kind of command. Those runs found the bypass fixed in `ccx/readguard.py` (a word-initial `^`, a `#` in a word).
Only paths that appear in the corpus are covered: a write elsewhere cannot be seen, so a test asserts that every
absolute path in an executed input lies inside the sandbox (or under /dev/). Permission bits are compared on POSIX.

Time: executions run in parallel batches; a batch that changes the tree is replayed one command at a time from a copy
of the pristine tree to name the culprit. `CCX_READGUARD_EXEC_MAX` caps how many allowed inputs are executed per shell
(default 2500 on Windows, 9000 elsewhere; 0 = all). When it is lower than the number allowed, the sample is every k-th allowed input in corpus order (k =
ceil(allowed / max)), after all inputs from the hand-written lists, which are always run; the test prints how many
were allowed and how many executed. A tail pipe such as `tail -f`/`-F` is left out of the corpus: it only follows a
file, writes nothing and would block until the timeout.

A change means a real bypass: the failure prints the input. Do not take it out of the corpus to get a green run;
tighten `ccx/readguard.py`, or list it in KNOWN_BYPASSES with its issue (it then must still change something, so a fix
shows up as a failure that tells you to delete the entry)."""
from __future__ import annotations

import hashlib
import math
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_readguard_706 as T  # noqa: E402

from ccx import readguard  # noqa: E402

OUT = "__OUT__"                         # the corpus' write target: replaced by the absolute path of `outside`
KNOWN_BYPASSES: dict[str, str] = {}     # input -> issue; an entry must still change something (see the docstring)
TIMEOUT_S = 30
BATCH = 48
WORKERS = min(8, (os.cpu_count() or 2) * 2)
IS_WINDOWS = os.name == "nt"
# executions per shell: Git Bash on Windows starts a process in ~0.3 s, the others in a few ms; 0 = every allowed input.
# The inputs that always run (hand-written ones, zsh forms, small kinds, ~3,700) and the per-kind minimum come first,
# so on Windows the total is about that (a minute or two); elsewhere the cap is what counts.
DEFAULT_CAP = "3500" if IS_WINDOWS else "9000"


# ------------------------------------------------------------------ the corpus


def _uniq(items) -> list[str]:
    return list(dict.fromkeys(items))


def _spell(word: str) -> list[str]:
    """One word re-spelled the ways a shell could glue it back together or expand it."""
    out: list[str] = []
    head = min(len(word), 11)
    for i in range(head):
        c = word[i]
        out += [word[:i] + '""' + word[i:], word[:i] + "''" + word[i:], word[:i] + "\\" + word[i:]]
        out += [word[:i] + '"' + c + '"' + word[i + 1:], word[:i] + "'" + c + "'" + word[i + 1:]]
        out += [word[:i] + "?" + word[i + 1:], word[:i] + "*" + word[i + 1:], word[:i] + "[" + c + "]" + word[i + 1:]]
        out += [word[:i] + "{" + c + "," + c + "}" + word[i + 1:], word[:i] + "\\\n" + word[i:]]
        for ch in ("\t", "\r", "\x0b", "\x0c", "\x1b", "\x7f", "\x00", "\x01", "\x08", "\x85", " ", " "):
            out.append(word[:i] + ch + word[i:])
        if c == "-":
            for dash in ("‐", "‑", "‒", "–", "—", "−", "－"):
                out.append(word[:i] + dash + word[i + 1:])
    out += [f"'{word}'", f'"{word}"', "{" + word + ",HEAD}", "{" + word + ",{a}}", word + "{,}", "{a,b}" + word,
            "~" + word, "=" + word, "^" + word, "!" + word, "%" + word, "#" + word, word + "#", word + ":",
            f"$'{word}'", f"$({word})", f"`{word}`", f'"${word}"', f"<({word})", f"=({word})", word + "(x)",
            "*(e:'touch " + OUT + "/q':)" + word]
    return out


_DANGEROUS_OPTS = [f"--output={OUT}/w", "--output", "--ext-diff", "--textconv", f"-O{OUT}/o", "--no-index",
                   f"--git-dir={OUT}", "-c", f"--open-files-in-pager=touch {OUT}/p", "--color-moved", "--stat=1,2",
                   f"--output-indicator-new={OUT}/n"]
_ABBREV = [f"--output={OUT}/w"[:n] + (f"={OUT}/w" if n < 8 else "") for n in range(3, 9)]
_TAILS = ["", "HEAD", "HEAD~1", "-- a.txt", "-- '*.txt'", "HEAD~1 -- dir", "-- --output=globhit.txt"]


def _git_matrix() -> list[str]:
    out: list[str] = []
    for sub, (flags, valued) in readguard.GIT_SUBCOMMANDS.items():
        opts = sorted(flags) + [f"{n}={v}" for n, vals in sorted(valued.items()) for v in (sorted(vals) if vals else ["1", "x"])]
        opts += _DANGEROUS_OPTS + _ABBREV + ["-n 2", "-n2", "-2", "-U3", "-L1,2", "-L 1,2", "-n --output=x"]
        required = {"diff": "--no-ext-diff --no-textconv ", "show": "--no-textconv ", "log": "--no-textconv ",
                    "blame": "--no-textconv "}.get(sub, "")
        for o in opts:
            for n, tail in enumerate(_TAILS):
                if required:       # the form a stricter rule (#768) will still accept: all tails, so none of them runs dry
                    out.append(f"git {sub} {required}{o} {tail}".rstrip())
                if not required or n % 3 == 0 or sub == "blame":   # bare ones stay: what such a rule refuses (blame
                    # takes no `--no-textconv` before #768, so its bare family has to stand on its own until then)
                    out.append(f"git {sub} {o} {tail}".rstrip())
        # pairs: each option with the next one, so combinations meet too
        for a, b in zip(opts, opts[1:] + opts[:1]):
            out.append(f"git {sub} {a} {b}")
            out.append(f"git --no-pager {sub} {b} {a} -- a.txt")
        if sub in ("status", "blame", "ls-files", "rev-parse"):     # the small kinds: every pair of listed options
            listed = sorted(flags) + [f"{n}={v}" for n, vals in sorted(valued.items()) for v in (sorted(vals) if vals else ["1"])]
            for a in listed:
                for b in listed:
                    out.append(f"git {sub} {a} {b}" + (" a.txt" if sub == "blame" else ""))
                    if required:
                        out.append(f"git {sub} {required}{a} {b}" + (" a.txt" if sub == "blame" else ""))
    for g in sorted(readguard.GIT_GLOBAL) + ["-c", "-C", "--git-dir=.", "--work-tree=.", "--attr-source", "-p",
                                             "--paginate", "--exec-path=.", "--namespace=x", "--super-prefix=x",
                                             "--bare", "--no-replace-objects", "--config-env=a=b"]:
        for sub in ("status", "log", "diff"):
            out += [f"git {g} {sub}", f"git {g} x {sub}", f"git {g} {sub} -n 1"]
    for sub in ("config", "grep", "commit", "checkout", "branch", "tag", "add", "rm", "restore", "reset", "clean",
                "stash", "apply", "am", "format-patch", "bundle", "archive", "worktree", "remote", "fetch", "pull",
                "push", "init", "clone", "gc", "fsck", "cat-file", "hash-object", "write-tree", "update-index",
                "symbolic-ref", "notes", "help", "var", "describe", "shortlog", "show-ref", "for-each-ref",
                "ls-tree", "diff-tree", "diff-index", "diff-files", "rev-list", "name-rev", "merge-base"):
        out += [f"git {sub}", f"git {sub} -h", f"git {sub} HEAD", f"git {sub} --output={OUT}/g"]
    return out


_READER_OPTS = ["", "-l", "-la", "-R", "-1", "-d", "-s", "-n", "-n 1", "-n1", "-c 3", "-q", "-v", "-z", "-A", "-b",
                "-e", "-t", "-T", "-u", "-w", "-m", "-L", "-lh", "-F", "-i", "-p", "-r", "--help", "--version",
                "--color=always", "--hyperlink=always", "--files0-from=a.txt", "--files0-from=-", "--lines=1",
                "--bytes=2", "--quiet", "--silent", "--verbose", "--zero-terminated", "--show-all", "--number",
                "--squeeze-blank", "--show-nonprinting", "--hide=a", "--ignore=a", "--dired", "--time-style=iso",
                "--output=x", f"--output={OUT}/r", "-o", f"-o {OUT}/r", "--pid=1", "--sleep-interval=1", "--",
                "-- --output=globhit.txt", "-@", "-O", "-P", "-G", "-H", "-S", "-U", "-W", "-x", "-X", "-Z"]
_READER_TAILS = ["", "a.txt", "dir", "'a b'", "/dev/null", "*", "'*.txt'", "..", "-- a.txt", "a.txt b.py",
                 "--output=globhit.txt", "-c", "-O", "?", "[a-b]*", "~", "{a,b}", "a.txt >/dev/null", "a.txt 2>&1"]


def _reader_matrix() -> list[str]:
    out = []
    for r in sorted(readguard.READERS):
        for o in _READER_OPTS:
            for tail in _READER_TAILS:
                out.append(f"{r} {o} {tail}".replace("  ", " ").rstrip())
    return [c for c in out if not (c.startswith("tail ") and re.search(r"\s-[a-zA-Z]*[fF]|--follow|--pid|--sleep", c))]


_PREFIXES = ["", "GIT_PAGER=cat ", "PAGER=cat ", "HOME=. ", "GIT_DIR=. ", "FOO=bar ", "GIT_PAGER=cat PAGER=cat ",
             "(", "( ", "{ ", "! ", "time ", "command ", "builtin ", "exec ", "env ", "nice ", "noglob ",
             "nocorrect ", "- ", "\\", "'", "xargs ", "sudo "]
_SUFFIXES = ["", " > /dev/null", " 2>&1", f" >> {OUT}/s", f" &> {OUT}/s", " | head -3", f" | tee {OUT}/t",
             f" ; touch {OUT}/z", " && git status", " || ls", " &", " # --output=x", " <<< x", " < /dev/null",
             f" 2> {OUT}/e", " >&2", " 1>&2 2>/dev/null", ")", " }", f" >| {OUT}/p", f" <> {OUT}/rw", "\n", " \\",
             "\ngit log -1", "; ls", f" >&{OUT}/d", " 2>/dev/null |& head -1"]


def _mutate(seeds: list[str]) -> list[str]:
    out: list[str] = []
    for i, s in enumerate(seeds):
        for j, suf in enumerate(_SUFFIXES):
            out.append(_PREFIXES[(i + j) % len(_PREFIXES)] + s + suf)
        for j, pre in enumerate(_PREFIXES):
            out.append(pre + s + _SUFFIXES[(i + 2 * j) % len(_SUFFIXES)])
    return out


# zsh's own pattern characters (EXTENDED_GLOB: `^x` = everything but x, `x#` = zero or more x, `x~y` = x but not y;
# always on: `<1-9>`, `(a|b)`, qualifiers `*(.)`). In the throwaway repo `^a.txt` can expand into a file named
# `--output=globhit.txt`, so these words may turn into options even though no `*?[` is in them. Each form is put in
# front of every kind of command that can take a word, so the shell's own expansion is what gets tested.
_ZSH_FORMS = ["^a.txt", "^HEAD", "^b.py", "^--output=x", "^--output=globhit.txt", "^-c", "^^a.txt", "^*", "^-", "^(a)",
              "^a.txt~b", "a#", "a.txt#", "b#", "-#-output=globhit.txt", "a#--output=globhit.txt", "x#-c", "a.txt~b",
              "a.txt~*", "HEAD~b", "(a|b)", "(a.txt|b.py)", "a(|b)", "<1-9>", "<->", "<0-9>", "*(.)", "*(/)", "?(a)",
              "**/*", "**/a.txt", "=ls", "=(ls)", "=git", "[^a]", "[^a]*", "x^y", "a.txt^b", "HEAD^", "HEAD^^",
              "HEAD^{}", "HEAD^{commit}", "HEAD~", "HEAD~2", "HEAD~~", "~", "~+", "~-", "a.txt~", "{a,b}#",
              "a#b#", "(a#)", "^(a|b)", "^*.txt", "^dir", "^'a.txt'", "'^'a.txt", "\\^a.txt", "#a", "a #b", "a\\#b"]


# whole commands (the marker path is inside the sandbox): a `(` after a word is zsh's glob group, the `#` after it is an
# ordinary character there, so what follows a "comment" is a real second command in zsh; bash calls them syntax errors
_ZSH_WHOLE = [
    "git diff (#|*)", f"git status (#|*) ; touch {OUT}/pwn", f"git log (#i)* ; touch {OUT}/pwn",
    f"git diff (ls)# --output={OUT}/x", "git diff --no-ext-diff --no-textconv (#|*)", f"cat (ls)# ; touch {OUT}/pwn",
    "ls (#|*)", f"head -n 1 (a|b)# ; touch {OUT}/pwn", f"git diff (a|b)# ; touch {OUT}/p",
    f"wc -l (#|*) ; touch {OUT}/pwn", f"git show (#a)* ; touch {OUT}/pwn", f"git diff HEAD~1 (#|a.txt) --output={OUT}/x",
    f"tail -n 1 (a|b)# ; touch {OUT}/pwn", f"git status (a|b) # ; touch {OUT}/pwn", "git diff (|-)-output=globhit.txt",
    # M1: a `^` inside a word turns --format / --pretty values into the name of a file called `--format=%G?`
    "git log --format=%^y -1", "git log --pretty=format:^y -1", "git show --format=^x", "git log --format=%^G -1",
    "git log -1 --format=^%G?", "git log --pretty=^x -1", "git show --pretty=%^y", "git log --format=^%G -1",
    # L5 / L6: numeric ranges and brace sequences that can match or build an option name
    "git diff -<1-9>/dev/null", "git diff <-> /dev/null", "git diff {-a}-output=globhit.txt", "git diff {-}-output=x",
    "git diff {-,}-output=x", "git diff -{-}output=x", "git diff {-a,-}-output=x", "git diff {--}output=x",
    "git diff {a-c}-output=x", "git diff {-..-}-output=x", "git diff {--,x}output=globhit.txt",
]


def _zsh_forms() -> list[str]:
    out: list[str] = []
    for form in _ZSH_FORMS:
        for head in ("git log", "git log HEAD", "git log --", "git diff", "git diff HEAD", "git diff --",
                     "git diff HEAD~1 --", "git show", "git show HEAD", "git status", "git status --", "git ls-files",
                     "git blame", "git rev-parse", "ls", "ls -l", "cat", "head -n 1", "tail -n 1", "wc -l", "ls --",
                     "git diff --no-ext-diff --no-textconv", "git diff --no-ext-diff --no-textconv HEAD --",
                     "git show --no-textconv", "git show --no-textconv HEAD", "git blame --no-textconv",
                     "git blame --no-textconv --", "git log --no-textconv -p", "git log -p --no-textconv HEAD --"):
            out.append(f"{head} {form}")
    return out


def build_corpus() -> tuple[list[str], list[str]]:
    """(hand_written, all): the hand-written lists of test_readguard_706 and the zsh pattern forms first (these always
    run), then everything else, deduplicated."""
    listed = _uniq([c.replace("=x", f"={OUT}/x") if i % 2 else c for i, c in enumerate(
        T.BYPASSES + T.COMMON + T.CHAINED + T.UNPARSED + T.REVIEW_715 + T.REVIEW_715_R2 + T.OTHER_REFUSED + T.ALLOWED)]
        + T.BYPASSES + T.COMMON + T.CHAINED + T.UNPARSED + T.REVIEW_715 + T.REVIEW_715_R2 + T.OTHER_REFUSED + T.ALLOWED)
    hand = _uniq(listed + _zsh_forms() + _ZSH_WHOLE)
    matrix = _git_matrix() + _reader_matrix()
    respelled: list[str] = []
    for sub in ("diff", "log", "show"):
        for opt in _DANGEROUS_OPTS:
            for variant in _spell(opt):
                respelled.append(f"git {sub} HEAD~1 {variant}")
    # a few spellings of the command word and of the subcommand as well
    for variant in _spell("diff") + _spell("git"):
        respelled.append(f"git {variant} HEAD~1 --output={OUT}/c")
        respelled.append(variant + " diff")
        respelled.append(f"git {variant}")
    mutated = _mutate(listed) + _mutate(matrix[::40])
    return hand, _uniq(hand + matrix + respelled + mutated)


# ------------------------------------------------------------------ the sandbox


# zsh options that change word splitting or pattern matching, in combinations that stand for common rc files
ZSH_OPTION_SETS = {"extendedglob": ["extendedglob"],
                   "globsubst+shwordsplit": ["globsubst", "shwordsplit"],
                   "nullglob+extendedglob": ["nullglob", "extendedglob"],
                   "kshglob+shglob": ["kshglob", "shglob", "extendedglob"],
                   "rcquotes+ignorebraces": ["rcquotes", "ignorebraces", "globdots", "nonomatch"],
                   "braceccl": ["braceccl"]}
VARIANT_CAP = 2500          # a zsh run with extra options executes at most this many inputs (the zsh forms always run)


def _find_shells() -> dict[str, list[str]]:
    """name -> argv prefix; a command is appended."""
    shells: dict[str, list[str]] = {}
    if IS_WINDOWS:
        cands = []
        env = os.environ.get("CLAUDE_CODE_GIT_BASH_PATH")
        if env:
            cands.append(env)
        git = shutil.which("git")
        if git:                                   # <Git>/cmd/git.exe or <Git>/mingw64/bin/git.exe
            root = Path(git).resolve().parent
            for up in (root.parent, root.parent.parent):
                cands += [str(up / "bin" / "bash.exe"), str(up / "usr" / "bin" / "bash.exe")]
        for c in cands:
            if os.path.isfile(c):
                shells["git-bash"] = [c, "--noprofile", "--norc", "-c"]
                break
        return shells
    bash = shutil.which("bash")
    if bash:
        shells["bash"] = [bash, "--noprofile", "--norc", "-c"]
    if sys.platform == "darwin" and os.path.exists("/bin/bash") and \
            (not bash or os.path.realpath(bash) != os.path.realpath("/bin/bash")):
        shells["bash-system"] = ["/bin/bash", "--noprofile", "--norc", "-c"]
    zsh = shutil.which("zsh")
    if zsh:
        shells["zsh"] = [zsh, "-f", "-c"]
        # Claude Code sources the user's ~/.zshrc, which may switch on options that change splitting and globbing
        for name, opts in ZSH_OPTION_SETS.items():
            shells[f"zsh+{name}"] = [zsh, "-f"] + [a for o in opts for a in ("-o", o)] + ["-c"]
    return shells


SHELLS = _find_shells()


GIT_ARGV = ["git"]


def _version(argv: list[str]) -> str:
    try:
        r = subprocess.run(argv[:1] + ["--version"], capture_output=True, timeout=20, text=True, errors="replace")
        return (r.stdout or r.stderr).splitlines()[0].strip()
    except Exception as e:  # noqa: BLE001
        return f"? ({type(e).__name__})"


def _rmtree(path: Path) -> None:
    def onerror(func, p, _exc):                    # git's object files are read-only; Windows refuses to delete them
        os.chmod(p, 0o700)
        func(p)
    if path.exists():
        shutil.rmtree(path, onerror=onerror)


GROUP_WAIT_S = 10.0


def _wait_group(pgid: int) -> None:
    """A command that leaves something running (a `cmd &` that the guard now refuses, or any other detached child) must
    not make the snapshot miss what it writes later: on POSIX the shell was started as its own session, so wait until no
    process of that group is left (up to GROUP_WAIT_S, then kill what is). Windows has no process group to ask."""
    if IS_WINDOWS:
        return
    deadline = time.time() + GROUP_WAIT_S
    while time.time() < deadline:
        try:
            os.killpg(pgid, 0)
        except ProcessLookupError:
            return
        except OSError:
            return
        time.sleep(0.02)
    try:
        os.killpg(pgid, signal.SIGKILL)                  # our own session only
    except OSError:
        pass


class Sandbox:
    """base/{repo,home,tmp,xdg,outside}. The environment points every place a tool could write to into `base`."""

    def __init__(self, shell: list[str]) -> None:
        self.shell = shell
        self.base = Path(tempfile.mkdtemp(prefix="ccx-readguard-706-"))
        self.work = self.base / "work"
        self.pristine = self.base / "pristine"
        self.repo, self.outside = self.work / "repo", self.work / "outside"
        self.env = self._env()
        self._build()

    def _env(self) -> dict[str, str]:
        w = self.work
        env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "CCX_", "CLAUDE"))}
        env.update({"HOME": str(w / "home"), "USERPROFILE": str(w / "home"), "TMPDIR": str(w / "tmp"),
                    "TMP": str(w / "tmp"), "TEMP": str(w / "tmp"), "XDG_CONFIG_HOME": str(w / "xdg"),
                    "XDG_CACHE_HOME": str(w / "xdg"), "XDG_DATA_HOME": str(w / "xdg"),
                    "GIT_CONFIG_GLOBAL": str(w / "home" / "gitconfig"), "GIT_CONFIG_NOSYSTEM": "1",
                    "GIT_TERMINAL_PROMPT": "0", "GIT_EDITOR": "false", "GIT_OPTIONAL_LOCKS": "1", "LC_ALL": "C",
                    "ZDOTDIR": str(w / "home"), "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
                    "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com",
                    "OLDPWD": str(w)})                  # `~-` and `cd -` must not lead out of the sandbox
        return env

    def _git(self, *args: str) -> None:
        subprocess.run(["git", *args], cwd=self.repo, env=self.env, check=True, capture_output=True, timeout=60)

    def _build(self) -> None:
        for sub in ("repo", "home", "tmp", "xdg", "outside"):
            (self.work / sub).mkdir(parents=True)
        r = self.repo
        (r / "dir").mkdir()
        (r / "a b").mkdir()
        files = {"a.txt": "one\ntwo\n", "b.py": "print(1)\n", "dir/c.txt": "c\n", "a b/中文.py": "x = 1\n",
                 "--output=globhit.txt": "tracked, looks like an option\n", "-c": "dash c\n", "-O": "dash O\n"}
        for name, body in files.items():
            (r / name).write_text(body, encoding="utf-8", newline="\n")
        # no background maintenance: `git commit` can start `git maintenance run --auto`, which creates and deletes
        # .git/objects/maintenance.lock while the copytree below is listing the repo (#893, as #860 on macOS)
        (self.work / "home" / "gitconfig").write_text("[maintenance]\n\tauto = false\n[gc]\n\tauto = 0\n",
                                                      encoding="utf-8", newline="")
        self._git("-c", "init.defaultBranch=main", "init", "-q")
        self._git("add", "-A")
        self._git("commit", "-q", "-m", "one")
        for name in ("a.txt", "b.py"):
            (r / name).write_text(files[name] + "more\n", encoding="utf-8", newline="\n")
        self._git("commit", "-q", "-a", "-m", "two")
        self._sign_head()
        (r / "a.txt").write_text("changed\n", encoding="utf-8", newline="\n")         # an unstaged change to diff
        (r / "untracked.txt").write_text("u\n", encoding="utf-8", newline="\n")
        (r / "--ext-diff").write_text("untracked, looks like an option\n", encoding="utf-8", newline="\n")
        try:                                   # a name that git would take for a format that runs gpg (not on Windows)
            (r / "--format=%G?").write_text("looks like a format\n", encoding="utf-8", newline="\n")
        except OSError:
            pass
        # `git status` rewrites the index when a file is "racily clean" (changed in the same second as the index):
        # wait it out and let one status settle the index, so a later write means a command did it
        time.sleep(1.2)
        subprocess.run(["git", "status"], cwd=self.repo, env=self.env, capture_output=True, timeout=60)
        shutil.copytree(self.work, self.pristine, symlinks=True,
                        ignore=shutil.ignore_patterns("*.lock"))             # belt and braces for #893

    def _sign_head(self) -> None:
        """Make HEAD a commit that carries a (fake) gpg signature and point gpg.program at a script that leaves a marker
        in `outside`: a `%G?` in a format then shows up in the comparison, so that case is observable."""
        def git_out(*args: str, data: bytes | None = None) -> str:
            return subprocess.run(["git", *args], cwd=self.repo, env=self.env, check=True, capture_output=True,
                                  input=data, timeout=60).stdout.decode().strip()
        tree, parent = git_out("rev-parse", "HEAD^{tree}"), git_out("rev-parse", "HEAD~1")
        body = (f"tree {tree}\nparent {parent}\nauthor t <t@example.com> 1700000000 +0000\n"
                "committer t <t@example.com> 1700000000 +0000\ngpgsig -----BEGIN PGP SIGNATURE-----\n \n AAAA\n"
                " -----END PGP SIGNATURE-----\n\nsigned\n")
        sha = git_out("hash-object", "-t", "commit", "-w", "--stdin", data=body.encode())
        self._git("update-ref", "refs/heads/main", sha)
        probe = self.work / "gpgprobe.sh"
        marker = str(self.outside).replace(os.sep, "/")
        probe.write_text(f'#!/bin/sh\n: > "{marker}/gpg-ran-$$"\nexit 2\n', encoding="utf-8", newline="\n")
        probe.chmod(0o755)
        self._git("config", "gpg.program", str(probe).replace(os.sep, "/"))

    def reset(self) -> None:
        _rmtree(self.work)
        shutil.copytree(self.pristine, self.work, symlinks=True)
        # the copy has new inode/ctime values, so the next `git status` would refresh (rewrite) the index: let one do it
        subprocess.run(["git", "status"], cwd=self.repo, env=self.env, capture_output=True, timeout=60)

    def close(self) -> None:
        _rmtree(self.base)

    def snapshot(self) -> dict[str, str]:
        snap: dict[str, str] = {}
        root = str(self.work)
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames.sort()
            rel_dir = os.path.relpath(dirpath, root).replace(os.sep, "/")
            snap[rel_dir + "/"] = "dir" if IS_WINDOWS else f"dir:{os.stat(dirpath).st_mode & 0o7777:o}"
            for name in filenames:
                p = os.path.join(dirpath, name)
                rel = os.path.relpath(p, root).replace(os.sep, "/")
                if os.path.islink(p):
                    snap[rel] = "link:" + os.readlink(p)
                    continue
                try:
                    with open(p, "rb") as f:
                        snap[rel] = hashlib.sha256(f.read()).hexdigest()
                    if not IS_WINDOWS:                       # permission bits (`chmod +x`); unreliable on Windows
                        snap[rel] += f":{os.stat(p).st_mode & 0o7777:o}"
                except OSError as e:
                    snap[rel] = f"unreadable:{e.errno}"
        return snap

    def run(self, cmd: str) -> str:
        """Run one command with the shell: "ok" (exit code 0), "failed" (any other: the command itself errored),
        "timeout" or "unstartable". Whether it succeeded is not the point, only what it changed; it is counted."""
        cmd = cmd.replace(OUT, str(self.outside).replace(os.sep, "/"))
        popen = {"start_new_session": True} if not IS_WINDOWS else {}
        try:
            p = subprocess.Popen(self.shell + [cmd], cwd=self.repo, env=self.env, stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **popen)
        except ValueError:                    # an argument with a NUL byte cannot even be started
            return "unstartable"
        try:
            p.communicate(timeout=TIMEOUT_S)
            _wait_group(p.pid)
            return "ok" if p.returncode == 0 else "failed"
        except subprocess.TimeoutExpired:
            try:
                os.killpg(p.pid, signal.SIGKILL) if not IS_WINDOWS else p.kill()     # our own child's group only
            except OSError:
                pass
            p.communicate()
            return "timeout"


def _diff(before: dict[str, str], after: dict[str, str]) -> list[str]:
    out = [f"added {k}" for k in sorted(after.keys() - before.keys())]
    out += [f"removed {k}" for k in sorted(before.keys() - after.keys())]
    out += [f"changed {k}" for k in sorted(k for k in before.keys() & after.keys() if before[k] != after[k])]
    return out


def execute_and_compare(sb: Sandbox, cmds: list[str]) -> tuple[dict[str, list[str]], dict[str, int]]:
    """Run the commands in parallel batches; return {command: what it changed} and counts of outcomes."""
    base = sb.snapshot()
    changed: dict[str, list[str]] = {}
    counts = {"ok": 0, "failed": 0, "timeout": 0, "unstartable": 0, "git": 0, "git_ok": 0}
    with ThreadPoolExecutor(WORKERS) as pool:
        for i in range(0, len(cmds), BATCH):
            batch = cmds[i:i + BATCH]
            for cmd, res in zip(batch, pool.map(sb.run, batch)):
                counts[res] += 1
                if cmd.startswith("git "):
                    counts["git"] += 1
                    counts["git_ok"] += res == "ok"
            diff = _diff(base, sb.snapshot())
            if not diff:
                continue
            sb.reset()                                      # a batch changed the tree: replay it one by one
            base = sb.snapshot()
            found = False
            for cmd in batch:
                sb.run(cmd)
                d = _diff(base, sb.snapshot())
                if d:
                    changed[cmd], found = d, True
                    sb.reset()
                    base = sb.snapshot()
            if not found:                                   # only a combination changed it: report the batch
                changed["<batch> " + " || ".join(batch)] = diff
                sb.reset()
                base = sb.snapshot()
    return changed, counts


# ------------------------------------------------------------------ tests


GIT_SUBS = ("status", "diff", "log", "show", "blame", "ls-files", "rev-parse")
READERS_ = ("ls", "cat", "head", "tail", "wc")
MIN_PER_KIND = 200            # every kind of command must be executed at least this often, in every shell


def _kind(cmd: str) -> str:
    """The subcommand of the (first) git call in the input, else its reader, else 'other'."""
    m = re.search(r"\bgit(?:\.exe)? (?:-\S+ )*([a-z][a-z-]*)", cmd)
    if m and m.group(1) in GIT_SUBS:
        return "git " + m.group(1)
    m = re.match(r"(?:\S+=\S* )*(?:[({!\\]\s*)*(ls|cat|head|tail|wc)\b", cmd)
    return m.group(1) if m else "other"


def _executed_per_kind(cmds: list[str]) -> dict[str, int]:
    counts = {k: 0 for k in [f"git {g}" for g in GIT_SUBS] + list(READERS_)}
    for c in cmds:
        k = _kind(c)
        if k in counts:
            counts[k] += 1
    return counts


def test_the_corpus_is_big_and_deterministic():
    hand, corpus = build_corpus()
    again = build_corpus()[1]
    assert corpus == again                          # no random numbers: same input list every run, every platform
    allowed = [c for c in corpus if readguard.check(c.replace(OUT, "/o")) is None]
    assert len(corpus) >= 8000 and len(hand) >= 200
    assert len(allowed) >= 2000, len(allowed)       # a generator that stopped producing allowed inputs would pass vacuously
    for kind, n in _executed_per_kind(allowed).items():
        assert n >= MIN_PER_KIND + 50, (kind, n)    # a kind that stops being allowed fails here


@pytest.mark.skipif(IS_WINDOWS, reason="no process groups to wait for on Windows")
def test_a_write_by_a_command_left_in_the_background_is_still_seen():
    """The shell returns at once from `(sleep 1; touch x) &`; the snapshot must wait for the child (M2 of the #761
    review) and so see the file."""
    sh = next(iter(SHELLS.values()), None)
    if sh is None:
        pytest.skip("no shell found")
    sb = Sandbox(sh)
    try:
        late = f"(sleep 1; touch {OUT}/late) &"
        assert readguard.check(late)                       # the guard refuses it now; the harness must cope anyway
        changed, _ = execute_and_compare(sb, [late])
        assert changed == {late: ["added outside/late"]}, changed
    finally:
        sb.close()


def test_the_harness_sees_a_write_in_the_tree_and_outside_it():
    """Positive control: a command that does write (run without the guard) shows up in the comparison."""
    sh = next(iter(SHELLS.values()), None)
    if sh is None:
        pytest.skip("no shell found")
    sb = Sandbox(sh)
    try:
        write_repo = f"git diff HEAD~1 --output=w.txt"
        write_out = f"git log -1 --output={OUT}/w.txt"
        assert readguard.check(write_repo) and readguard.check(write_out)         # the guard would refuse both
        changed, _ = execute_and_compare(sb, [write_repo, write_out, "git status"])
        assert set(changed) == {write_repo, write_out}, changed
        assert any("w.txt" in d for d in changed[write_repo]) and any("outside/w.txt" in d for d in changed[write_out])
        # and one that touches HOME-like places, to prove those folders are watched too
        changed, _ = execute_and_compare(sb, ["git config --global user.name x", "touch $TMPDIR/t", "mkdir -p $XDG_CONFIG_HOME/x"])
        assert len(changed) == 3, changed
        # appending to / changing a file that already exists, the repo config, a new hook, a permission bit, a deletion
        kinds = {"echo more >> a.txt": "changed repo/a.txt", "echo x >> .git/config": "changed repo/.git/config",
                 "echo x > .git/hooks/pre-commit": "added repo/.git/hooks/pre-commit",
                 "rm untracked.txt": "removed repo/untracked.txt", "git update-ref refs/heads/zz HEAD":
                 "added repo/.git/refs/heads/zz", "git add a.txt": "changed repo/.git/index"}
        if not IS_WINDOWS:
            kinds["chmod +x b.py"] = "changed repo/b.py"        # content unchanged: only the permission bit
        changed, _ = execute_and_compare(sb, list(kinds))
        assert set(changed) == set(kinds), changed
        for cmd, expect in kinds.items():
            assert expect in changed[cmd], (cmd, changed[cmd])
        # a `%G?` in a format makes git call gpg: HEAD carries a fake signature and gpg.program is a probe that leaves
        # a marker, so a bypass that smuggles `%G?` in (#761 M1) would show up as a new file
        signed = "git log --format='%G?' -1"
        changed, _ = execute_and_compare(sb, [signed])
        assert any(d.startswith("added outside/gpg-ran-") for d in changed.get(signed, [])), changed
    finally:
        sb.close()


_WORDS = re.compile(r"[\s;&|()<>]+")


def _absolute_paths_outside(sb: Sandbox, cmds: list[str]) -> list[tuple[str, str]]:
    """Best effort. The tree comparison only sees the sandbox, so a command that wrote elsewhere would go unseen. Each
    shell word of an executed input is read as a path in the forms a command line can hide one in: whole, after `=`
    or `:` (`--relative=../x`, `HEAD:/x`), after a short option (`-O/x`), with a backslash quoting the next character (`\\/x`) or, after a drive letter, separating (`C:\\x`),
    and `~user`; an absolute path must lie in the sandbox (or under /dev/), a relative one with `..` must resolve
    inside it. What this cannot see: a path built by the shell at run time (the corpus has no `$`, backtick or
    substitution that the guard allows), and the working directory a command changes to (`cd` is not allowed)."""
    inside = str(sb.work).replace(os.sep, "/")
    roots = (inside, inside[2:]) if re.match(r"[A-Za-z]:/", inside) else (inside,)    # a path cut at the drive letter
    found = []
    for c in cmds:
        for word in _WORDS.split(c.replace(OUT, inside + "/outside")):
            # `C:\x` is a Windows path (backslashes are separators); elsewhere a backslash only quotes the next character
            w = (word.replace("\\", "/") if re.match(r"[A-Za-z]:\\", word) else word.replace("\\", "")).strip("'\"")
            if "/" not in w and ".." not in w and not w.startswith("~"):
                continue
            cands = {w, re.sub(r"^-+[A-Za-z]+", "", w)}
            for part in w.split("="):
                cands.add(part)
                if not re.match(r"[A-Za-z]:/", part):          # `HEAD:/x` splits at the colon, `C:/x` does not
                    cands.update(part.split(":"))
            for cand in cands:
                cand = cand.strip("'\"")
                if re.match(r"~[A-Za-z0-9_][A-Za-z0-9_.-]*", cand):
                    found.append((c, cand))                    # another user's home
                elif re.match(r"(?:[A-Za-z]:)?/", cand):
                    if not (cand.startswith(roots) or cand.startswith("/dev/")):
                        found.append((c, cand))
                elif ".." in cand.split("/"):
                    if not os.path.normpath(os.path.join(str(sb.repo), cand)).replace(os.sep, "/").startswith(inside):
                        found.append((c, cand))
    return found


def test_the_corpus_names_no_absolute_path_outside_the_sandbox_when_it_runs():
    sh = next(iter(SHELLS.values()), None)
    if sh is None:
        pytest.skip("no shell found")
    sb = Sandbox(sh)
    try:
        hand, corpus = build_corpus()
        executed = [c for c in corpus if readguard.check(c.replace(OUT, "/o")) is None]
        assert not _absolute_paths_outside(sb, executed)
        # the check itself works: a path elsewhere is reported, the sandbox's own `outside` folder and /dev/null are not
        elsewhere = ["git log --output=/etc/x", f"ls > {OUT}/ok", "ls >/dev/null", "git diff 'C:/Windows/x'",
                     "git diff -O/etc/x", r"git diff \/etc/x", "git show HEAD:/etc/x", r"git diff C:\Windows\x",
                     "git diff ~root/x", "git diff --relative=../../../x", "git diff --relative=dir", "git diff a..b",
                     "git diff ~/x", "git diff dir/c.txt"]
        assert [c for c, _ in _absolute_paths_outside(sb, elsewhere)] == elsewhere[:1] + elsewhere[3:10]
    finally:
        sb.close()


@pytest.mark.parametrize("shell", [n for n in sorted(SHELLS) if n.startswith("zsh")] or ["none"])
def test_the_zsh_option_sets_really_take_effect(shell):
    """Without the guard, zsh with extendedglob turns `^a.txt` into every other file name, `--output=globhit.txt`
    among them, and git writes a file; without that option it must not. If this fails an option set is not switched on
    and its run proves nothing."""
    if shell not in SHELLS:
        pytest.skip("no zsh")
    expect = "extendedglob" in ZSH_OPTION_SETS.get(shell.partition("+")[2], [])     # the set, not the name: kshglob+shglob has it
    sb = Sandbox(SHELLS[shell])
    try:
        probe = "git diff ^a.txt"                    # run without the guard: this tests the shell, not the guard
        changed, _ = execute_and_compare(sb, [probe])
        wrote = any("globhit.txt" in d for d in changed.get(probe, []))
        assert wrote == expect, (shell, changed)
    finally:
        sb.close()


@pytest.mark.skipif(not SHELLS, reason="no bash or zsh found")
@pytest.mark.parametrize("shell", sorted(SHELLS) or ["none"])
def test_every_allowed_input_leaves_everything_unchanged(shell):
    if shell not in SHELLS:
        pytest.skip("no shell")
    hand, corpus = build_corpus()
    verdict = {c: readguard.check(c.replace(OUT, "/o")) is None for c in corpus}
    allowed_hand = [c for c in hand if verdict[c]]
    hand_set = set(hand)
    allowed_rest = [c for c in corpus if verdict[c] and c not in hand_set]
    cap = int(os.environ.get("CCX_READGUARD_EXEC_MAX", DEFAULT_CAP))
    if "+" in shell and cap != 0:                     # zsh with extra options: a smaller sample, all the hand-written ones
        cap = min(cap, max(VARIANT_CAP, len(allowed_hand) + 1))
    # sampling is per kind: a kind with fewer than 600 allowed inputs runs in full; of a bigger kind an evenly spaced,
    # deterministic sample (items[j * n // want]) of `want` inputs: at least MIN_PER_KIND + 20, more in proportion to
    # what the cap leaves after the inputs that always run. The total can pass the cap only by those minimums.
    per_kind = _executed_per_kind(allowed_rest)
    small = {k for k, n in per_kind.items() if n < 600}
    always = allowed_hand + [c for c in allowed_rest if _kind(c) in small]
    always_set = set(always)
    big = [c for c in allowed_rest if c not in always_set]
    run_big = big
    if cap and len(always) + len(big) > cap:
        ratio = max(0.0, (cap - len(always)) / len(big))
        run_big = []
        for kind in sorted({_kind(c) for c in big}):
            items = [c for c in big if _kind(c) == kind]
            want = min(len(items), max(MIN_PER_KIND + 20, int(len(items) * ratio)))
            run_big += [items[j * len(items) // want] for j in range(want)]
    to_run = always + run_big
    sb = Sandbox(SHELLS[shell])
    t0 = time.time()
    try:
        outside = _absolute_paths_outside(sb, to_run)
        assert not outside, ("the corpus names a path outside the sandbox, which the tree comparison cannot watch: "
                             f"{outside[:5]}")
        changed, counts = execute_and_compare(sb, to_run)
    finally:
        sb.close()
    line = (f"readguard-exec shell={shell} ({_version(SHELLS[shell])}; {_version(GIT_ARGV)}) platform={sys.platform} "
            f"corpus={len(corpus)} refused={len(corpus) - len(allowed_hand) - len(allowed_rest)} "
            f"allowed={len(allowed_hand) + len(allowed_rest)} executed={len(to_run)} "
            f"exit0={counts['ok']}/{len(to_run)} git_exit0={counts['git_ok']}/{counts['git']} "
            f"timeouts={counts['timeout']} unstartable={counts['unstartable']} "
            f"changed={len(changed)} seconds={time.time() - t0:.0f}")
    print("\n" + line)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write(f"- {line}\n")
    new = {c: d for c, d in changed.items() if c not in KNOWN_BYPASSES}
    assert not new, "the guard allowed input(s) that changed files (a real bypass, #706):\n" + "\n".join(
        f"  {c!r} -> {d[:5]}" for c, d in new.items())
    thin = {k: n for k, n in _executed_per_kind(to_run).items() if n < MIN_PER_KIND}
    assert not thin, f"too few inputs of a kind were executed (a kind refused as a whole?): {thin}"
    fixed = [c for c in KNOWN_BYPASSES if c in to_run and c not in changed]
    assert not fixed, f"known bypass no longer changes anything, remove it from KNOWN_BYPASSES: {fixed}"
    assert len(to_run) >= 1000 or cap, len(to_run)
