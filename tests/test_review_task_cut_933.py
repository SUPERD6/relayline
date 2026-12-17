"""#933: a task longer than 2000 characters is cut in the review brief, and the brief says so (with the full length);
a task that fits gives the brief it always gave. Only strings are built, no CLI is run."""
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ccx import review  # noqa: E402

NOTE = ("(The task is {n} characters; cut to 2000, the rest is not shown. Do not guess what it asked: "
        "name in one [note] that part of the task was not visible to you.)")
FOCUS = {"issues": ["[must] a.py:1 — wrong"], "delta": "+y"}


def test_issue_repro_a_cut_task_is_marked():
    task = "x" * 2000 + " MUST-DO-Y"
    b = review.brief("r1", task, "done", "+x", 12000)
    assert "MUST-DO-Y" not in b                   # the limit itself did not move
    assert NOTE.format(n=len(task)) in b
    assert "x" * 2000 + "\n\n" + NOTE.format(n=len(task)) + "\n\n## What it says it did" in b


@pytest.mark.parametrize("focus", [None, FOCUS])
def test_the_length_is_that_of_the_stripped_task(focus):
    b = review.brief("r1", "\n  " + "x" * 2500 + "  \n", "done", "+x", 12000, focus=focus)
    assert NOTE.format(n=2500) in b
    assert b.count("(The task is ") == 1          # a focus brief builds on brief(): one note, not two


@pytest.mark.parametrize("n", [1, 100, 1999, 2000])
@pytest.mark.parametrize("focus", [None, FOCUS])
def test_a_task_that_fits_is_unchanged(n, focus):
    got = review.brief("r1", "  " + "x" * n + "\n", "did it", "+x", 12000, focus=focus)
    assert "(The task is " not in got and "cut to 2000" not in got
    assert "x" * n + "\n\n## What it says it did\n" in got
    same = lambda t: re.sub(r"ccx-ref [0-9a-f]{8}", "ccx-ref T", t)     # noqa: E731 — the diff's marker is random
    assert same(got) == same(review.brief("r1", "x" * n, "did it", "+x", 12000, focus=focus))


def test_one_past_the_limit_is_marked():
    got = review.brief("r1", "x" * 2001, "did it", "+x", 12000)
    assert NOTE.format(n=2001) in got


def test_the_plan_still_follows_the_cut_note():
    got = review.brief("r1", "x" * 2100, "did it", "+x", 12000, plan="PLAN")
    assert "x" * 2000 + "\n\n" + NOTE.format(n=2100) + "\n\n## The plan it was given\nPLAN\n\n## What it says" in got
