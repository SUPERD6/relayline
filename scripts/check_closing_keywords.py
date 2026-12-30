"""Fail a pull request that would close an issue meant to stay open: one its body calls "Refs #N", or an umbrella issue.

GitHub closes an issue for a closing keyword in a commit message once it lands on the default branch, whatever the
PR body says; a squash merge here takes the PR title as the commit title and the commit messages as the body. So
"Refs #N" (part of the work, keep it open) next to "Fixes #N" there closes the issue by accident (#903).

An umbrella issue (label "umbrella ...") lists many small problems. One "Fixes #N" in the title, the body or a commit
message closes the whole list, with every line nobody has fixed yet, so for an umbrella issue that word fails wherever it
stands. For this second check only, HTML comments and code in the body are not read. Nothing else is checked: a PR needs
no closing keyword at all.

Keywords and spellings follow GitHub's "linking a pull request to an issue" page (read 2026-12-05): close, closes,
closed, fix, fixes, fixed, resolve, resolves, resolved, in any case, optionally with a colon, before #N or
owner/repo#N on the same line; the body's number must be on the same line as "Refs" too. A number in another
repository does not count (this repository's former name included). "GH-N" and full issue URLs are not on that page;
they are read as well, because GitHub links them like a number.

Run by .github/workflows/hygiene.yml on pull requests. Everything comes from environment variables, so PR text
never reaches a shell command: PR_TITLE, PR_BODY, BASE_REF, HEAD_SHA, GITHUB_REPOSITORY. The commit messages are
those of BASE_REF..HEAD_SHA. The labels of the issues that would be closed are read from GitHub (GITHUB_API_URL, with
GITHUB_TOKEN); without a closing keyword nothing is fetched. Exit 0: fine; 1: something would be closed by accident;
2: could not check.
"""
from __future__ import annotations

import http.client
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from typing import Callable, NamedTuple

REF = (r"(?:(?:[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)?#|GH-|https?://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/(?:issues|pull)/)"
       r"[0-9]+(?![A-Za-z0-9_])")
# Not preceded by a letter or digit ("prefix #1"), but Chinese text may touch the word.
START = r"(?<![A-Za-z0-9_])"
SPACE = r"[^\S\r\n]"      # white space, but not a line break: "a small fix" on one line, "#1 ..." on the next
CLOSING = re.compile(START + r"(?:close[sd]?|fix(?:es|ed)?|resolve[sd]?)(?:" + SPACE + "*:" + SPACE + "*|"
                     + SPACE + "+)(" + REF + ")", re.IGNORECASE)
# "Refs #1", "Ref. #1", "Ref: #1", and lists such as "Refs #1, #2 / #3; #4" (our own convention, read generously).
SEPARATOR = r"(?:[ \t]*(?:,|，|、|/|;|；|&|and\b|和)[ \t]*|[ \t]+)"
REFS = re.compile(START + r"refs?\.?" + SPACE + "*[:：]?" + SPACE + "*(" + REF + "(?:" + SEPARATOR + REF + ")*)",
                  re.IGNORECASE)

PAUSE_S = 3               # before GitHub is asked a second time
UMBRELLA = "umbrella"     # the label is "umbrella 总单"; its first word is enough
# What is not text in a PR body: a comment (the template's hints), a fenced block, code within a line. Only what is plainly
# opened and closed; in doubt it is text. A word flagged too many is reworded, one missed closes the list.
UNREAD = re.compile(r"<!--(?:(?!\n[ \t\r]*\n).)*?-->"                    # no blank line inside
                    r"|^[ \t]*(?:(?:[-*+]|[0-9]+[.)])[ \t]+)*(?P<fence>`{3,}|~{3,})[^`\n]*\n.*?^[ \t]*(?P=fence)[`~]*[ \t\r]*$"
                    r"|(?<!`)(?P<ticks>`+)(?!`)[^\n]*?(?<!`)(?P=ticks)(?!`)", re.DOTALL | re.MULTILINE)


class Conflict(NamedTuple):
    place: str      # "PR title", "PR body" or "commit <sha>"
    number: int
    text: str       # the matched words only, such as "Fixes #12"


def _number(ref: str, repo: str) -> int | None:
    """The issue number of "#N", "GH-N", "owner/repo#N" or an issue's address; None when it is another repository's."""
    where, number = re.fullmatch(r"(.*?)([0-9]+)", ref, re.DOTALL).groups()
    other = re.sub(r"(?i)^https?://github\.com/|/(?:issues|pull)/$|#$|^GH-$", "", where)
    return int(number) if not other or other.lower() == repo.lower() else None


def refs_in(body: str, repo: str) -> set[int]:
    numbers = {_number(ref, repo) for m in REFS.finditer(body) for ref in re.findall(REF, m.group(1), re.IGNORECASE)}
    return numbers - {None}


def find_conflicts(title: str, body: str | None, commits: list[tuple[str, str]], repo: str) -> list[Conflict]:
    """Closing keywords in the title or in a (sha, message) commit that point at a number the body calls Refs."""
    refs = refs_in(body or "", repo)
    return [c for c in _closings([("PR title", title or ""), *_commit_places(commits)], repo) if c.number in refs]


def find_umbrellas(title: str, body: str | None, commits: list[tuple[str, str]], repo: str,
                   labels_of: Callable[[int], list[str]]) -> list[Conflict]:
    """Closing keywords anywhere in the PR that point at an umbrella issue. Each number is looked up once."""
    places = [("PR title", title or ""), ("PR body", UNREAD.sub(" ", body or "")), *_commit_places(commits)]
    found = _closings(places, repo)
    umbrellas = {number for number in {c.number for c in found}
                 if any(label.lower().split()[:1] == [UMBRELLA] for label in labels_of(number))}
    return [c for c in found if c.number in umbrellas]


def _commit_places(commits: list[tuple[str, str]]) -> list[tuple[str, str]]:
    return [(f"commit {sha}", message) for sha, message in commits]


def _closings(places: list[tuple[str, str]], repo: str) -> list[Conflict]:
    """Every closing keyword in these texts that points at an issue of this repository."""
    return [Conflict(place, number, " ".join(m.group(0).split()))
            for place, text in places for m in CLOSING.finditer(text)
            if (number := _number(m.group(1), repo)) is not None]


def read_labels(number: int, repo: str) -> list[str]:
    """The label names of one issue; none when there is no such issue. OSError or ValueError when GitHub cannot say."""
    url = f"{os.environ.get('GITHUB_API_URL') or 'https://api.github.com'}/repos/{repo}/issues/{number}"
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "check-closing-keywords"}
    if token := os.environ.get("GITHUB_TOKEN"):
        headers["Authorization"] = f"Bearer {token}"
    for again in (True, False):       # one bad moment at GitHub is not worth a red check
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=20) as answer:
                issue = json.load(answer)
            break
        except urllib.error.HTTPError as e:
            if e.code in (404, 410):      # never existed, or deleted: nothing there to close
                return []
            if e.code < 500 or not again:
                raise
        except (OSError, http.client.HTTPException) as e:
            if not again:
                raise OSError(f"{type(e).__name__}: {e}") from e
        time.sleep(PAUSE_S)
    if not isinstance(issue, dict) or not isinstance(issue.get("labels"), list):
        raise ValueError("no labels in the answer")
    return [str(label.get("name", "")) if isinstance(label, dict) else str(label) for label in issue["labels"]]


def read_commits(base: str, head: str) -> list[tuple[str, str]]:
    """(short sha, full message) for the commits in base..head, newest first."""
    out = subprocess.run(["git", "log", "-z", "--abbrev=9", "--format=%h%x00%B", f"{base}..{head}", "--"],
                         capture_output=True, check=True).stdout.decode("utf-8", "replace")
    parts = out.split("\0")
    return list(zip(parts[0::2], parts[1::2]))


def main() -> int:
    env = os.environ
    missing = [name for name in ("BASE_REF", "HEAD_SHA", "GITHUB_REPOSITORY") if not env.get(name)]
    if missing:
        print(f"cannot check: {', '.join(missing)} not set")
        return 2
    try:
        commits = read_commits(env["BASE_REF"], env["HEAD_SHA"])
    except (OSError, subprocess.CalledProcessError) as e:
        print(f"cannot check: git log failed: {getattr(e, 'stderr', b'').decode('utf-8', 'replace').strip() or e}")
        return 2
    repo = env["GITHUB_REPOSITORY"]
    pr = (env.get("PR_TITLE", ""), env.get("PR_BODY", ""), commits, repo)
    found = find_conflicts(*pr)
    print(f"checked the PR title and {len(commits)} commit message(s) against the body's Refs")
    for c in found:
        print(f'{c.place}: "{c.text}" would close #{c.number}, but the PR body says Refs #{c.number}')
    if found:
        print("Reword the title or commit message (for example to 'Refs #N'), or, if this PR really finishes the "
              "issue, drop the Refs line from the body and write Fixes there.")
    try:
        umbrellas = find_umbrellas(*pr, lambda number: read_labels(number, repo))
    except (OSError, ValueError) as e:
        print(f"cannot check for umbrella issues: GitHub did not give an issue's labels: {e}")
        return 1 if found else 2
    for c in umbrellas:
        print(f'{c.place}: "{c.text}" would close #{c.number}, an umbrella issue, with every line still open in it')
    if umbrellas:
        print("Write 'Refs #N' and name the line this PR fixes; the line is ticked off by hand after the merge.")
    return 1 if found or umbrellas else 0


if __name__ == "__main__":
    sys.exit(main())
