"""#735: a read-mode run with --check. The sub-agent has no shell there, so it must be told ccx runs the check and that
not running it is no reason for partial; write mode keeps the old text. What the sub-agent receives, captured
in-process (tests/b3_capture.py); nothing real runs."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import b3_capture as B  # noqa: E402

from ccx import prompts  # noqa: E402

CHECK = "git diff --quiet -- README.md"
GIVEN = {"mode_source": "explicit", "mode_why": "--mode given", "check": CHECK}


def finish(prompt: str) -> str:
    return prompt.split("## Finish", 1)[1]


def test_read_with_check_says_ccx_runs_it_and_not_running_is_not_partial():
    for to in ("claude", "codex"):
        f = finish(B.capture(to, "read", req_kw=GIVEN)["prompt"])
        assert f"The acceptance check is `{CHECK}`. ccx runs it itself after you finish and that result counts" in f
        assert "you may skip it" in f
        assert "is not a reason to report partial, blocked or unverified" in f
        assert "no shell" not in f and "do not run it" not in f and "do not try" not in f   # Permission line: shell works
        assert "run it again afterwards" not in f and "List the check in commands_run" not in f
        assert prompts.ANSWER in f                      # an answer-only read task still gets its answer sentence


def test_write_with_check_keeps_the_old_text():
    f = finish(B.capture("codex", "write", req_kw=GIVEN)["prompt"])
    assert prompts.SELFCHECK_CMD.format(check=CHECK) in f
    assert "Not running it is not a reason" not in f


def test_read_without_check_keeps_the_old_text():
    f = finish(B.capture("codex", "read", req_kw={"mode_source": "explicit", "mode_why": "--mode given"})["prompt"])
    assert prompts.SELFCHECK in f


def test_read_with_check_slim_brief():
    f = finish(B.capture("claude", "read", req_kw=GIVEN, tiers_extra="[brief]\nslim = true\n")["prompt"])
    assert prompts.SELFCHECK_CMD_READ_SLIM.format(check=CHECK) in f
    assert "is not a reason to report partial, blocked or unverified" in f
