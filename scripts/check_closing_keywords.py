"""Fail a pull request whose body says "Refs #N" while its title or a commit message would close #N (#903).

GitHub closes an issue for a closing keyword in a commit message once it lands on the default branch, whatever the
PR body says; a squash merge here takes the PR title as the commit title and the commit messages as the body. So
"Refs #N" (part of the work, keep it open) next to "Fixes #N" there closes the issue by accident. Nothing else is
checked: a PR needs no closing keyword at all.

Keywords and spellings follow GitHub's "linking a pull request to an issue" page (read 2026-12-05): close, closes,
closed, fix, fixes, fixed, resolve, resolves, resolved, in any case, optionally with a colon, before #N or
owner/repo#N on the same line; the body's number must be on the same line as "Refs" too. A number in another
repository does not count (this repository's former name included). "GH-N" and full issue URLs are not on that page
and are not checked.

Run by .github/workflows/hygiene.yml on pull requests. Everything comes from environment variables, so PR text
never reaches a shell command: PR_TITLE, PR_BODY, BASE_REF, HEAD_SHA, GITHUB_REPOSITORY. The commit messages are
those of BASE_REF..HEAD_SHA. Exit 0: no contradiction; 1: contradiction; 2: could not check.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from typing import NamedTuple

REF = r"(?:[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)?#[0-9]+(?![A-Za-z0-9_])"
# Not preceded by a letter or digit ("prefix #1"), but Chinese text may touch the word.
START = r"(?<![A-Za-z0-9_])"
SPACE = r"[^\S\r\n]"      # white space, but not a line break: "a small fix" on one line, "#1 ..." on the next
CLOSING = re.compile(START + r"(?:close[sd]?|fix(?:es|ed)?|resolve[sd]?)(?:" + SPACE + "*:" + SPACE + "*|"
                     + SPACE + "+)(" + REF + ")", re.IGNORECASE)
# "Refs #1", "Ref. #1", "Ref: #1", and lists such as "Refs #1, #2 / #3; #4" (our own convention, read generously).
SEPARATOR = r"(?:[ \t]*(?:,|，|、|/|;|；|&|and\b|和)[ \t]*|[ \t]+)"
REFS = re.compile(START + r"refs?\.?" + SPACE + "*[:：]?" + SPACE + "*(" + REF + "(?:" + SEPARATOR + REF + ")*)",
                  re.IGNORECASE)


class Conflict(NamedTuple):
    place: str      # "PR title" or "commit <sha>"
    number: int
    text: str       # the matched words only, such as "Fixes #12"


def _number(ref: str, repo: str) -> int | None:
    """The issue number of "#N" or "owner/repo#N"; None when it points at another repository."""
    other, number = ref.split("#")
    return int(number) if not other or other.lower() == repo.lower() else None


def refs_in(body: str, repo: str) -> set[int]:
    numbers = {_number(ref, repo) for m in REFS.finditer(body) for ref in re.findall(REF, m.group(1))}
    return numbers - {None}


def find_conflicts(title: str, body: str | None, commits: list[tuple[str, str]], repo: str) -> list[Conflict]:
    """Closing keywords in the title or in a (sha, message) commit that point at a number the body calls Refs."""
    refs = refs_in(body or "", repo)
    places = [("PR title", title or "")] + [(f"commit {sha}", message) for sha, message in commits]
    return [Conflict(place, number, " ".join(m.group(0).split()))
            for place, text in places for m in CLOSING.finditer(text)
            if (number := _number(m.group(1), repo)) in refs]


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
    found = find_conflicts(env.get("PR_TITLE", ""), env.get("PR_BODY", ""), commits, env["GITHUB_REPOSITORY"])
    print(f"checked the PR title and {len(commits)} commit message(s) against the body's Refs")
    for c in found:
        print(f'{c.place}: "{c.text}" would close #{c.number}, but the PR body says Refs #{c.number}')
    if found:
        print("Reword the title or commit message (for example to 'Refs #N'), or, if this PR really finishes the "
              "issue, drop the Refs line from the body and write Fixes there.")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
