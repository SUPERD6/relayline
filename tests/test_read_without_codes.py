"""What ccx masks is masked the same in a text with a terminal's codes for colours in it."""
import time

import pytest

from ccx import backup, check_baseline, repofiles, worktree_files
from ccx.config import Paths
from ccx.transcript import COMMAND_SECRETS, redact, redact_all, redact_words, without_keys
from ccx.workspace import printed_end, run_check

BODY = "A1b2C3d4E5" * 4
KEY = "ghp_" + BODY
KEYS = (KEY, "sk-ant-api03-" + BODY, "hf_" + BODY[:34], ".".join(("eyJhbGciOi" + BODY[:10], "eyJzdWIiOi" + BODY[:10], BODY)))
ROWS = [f"{chr(97 + i)}Q7{BODY}{BODY[:20]}" for i in range(4)]
ALL = (without_keys, redact, redact_words, redact_all)
OF_WORDS = (redact_words, redact_all, lambda t: redact(t, *COMMAND_SECRETS))


@pytest.mark.parametrize("red, off", [("\x1b[31m", "\x1b[0m"), ("\x1b[1;38;5;9m", "\x1b(B\x1b[m"), ("\x9b31m", "\x9b0m"), ("\\u001b[31m", "\\u001b[0m"),
                                      ("\\x1b[31m", "\\x1b[0m"), ("\\033[31m", "\\033[0m"), ("\x1b[K", "\x1b[K"),
                                      ("\x1b[2K\x1b[1G", "\x1b[m\x0f"), ("\x1b[20G", "\x1b="), ("\\u001b[01;31m\\u001b[K", "\\u001b[m\\u001b[K"),
                                      ("\\\\u001b[31m", "\\\\u001b[0m")])
def test_a_colour_before_in_or_after_a_key(red, off):
    for text in (f"{red}{KEY}{off} then", f"gh{red}p_{BODY}{off} then", f"ghp_{BODY[:9]}{off}{red}{BODY[9:]} then", f"a{red}{KEY}{off} then"):
        for mask in ALL:
            out = mask(text)
            assert BODY[:9] not in out and BODY[-9:] not in out and "[redacted]" in out and out.endswith(" then"), (mask, text, out)
            assert mask(out) == out
    for key in KEYS:
        for text in (f"{red}{key}{off} then", f"Creating key{red}{key}{off} then", f"{key[:-9]}{off}{red}{key[-9:]} then"):
            for mask in ALL:
                assert key[-9:] not in mask(text) and key[:12] not in mask(text) and mask(text).endswith(" then"), (mask, text, mask(text))
    for text in (f"PASSWORD{off}={red}hunter2hunter{off}", f"run {red}--password{off} {red}hunter2hunter{off}", f"password: {red}hunter2{off}{red}hunter{off}"):
        for mask in OF_WORDS:
            assert "hunter" not in mask(text), (mask, text, mask(text))


def test_a_private_key_with_a_colour_on_every_line():
    begin, end = ("-----{} PRIVATE KEY-----".format(x) for x in ("BEGIN", "END"))
    lines = [begin, *ROWS, end]
    for text in ("\n".join(f"\x1b[31m{x}\x1b[0m" for x in lines), "\n".join(lines).replace("PRIVATE", "\x1b[1mPRIVATE\x1b[0m"),
                 "\n".join(f"\x1b[31m{x}\x1b[0m" for x in lines[:-1])):
        out = without_keys(f"before\n{text}\nafter it")
        assert not any(r[3:] in out for r in ROWS) and out.startswith("before\n") and out.endswith("after it"), out


def test_what_is_no_key_keeps_its_colours():
    text = "\x1b[32m3 passed\x1b[0m at 0123456789abcdef0123456789abcdef01234567 \x1b[31massert token == 'abc'\x1b[0m"
    assert without_keys(text) == text and redact_words("\x1b[1mbold\x1b[0m words") == "\x1b[1mbold\x1b[0m words"
    assert without_keys("") == redact(None) == "" and without_keys("\x1b[0m") == "\x1b[0m"


def test_the_end_of_a_check_and_its_log(tmp_path):
    text = f"start\n\x1b[31mgh\x1b[1mp_{BODY}\x1b[0m\n" + "x" * 30
    assert BODY[:9] not in printed_end(text, 60) and BODY[-5:] not in printed_end(text, 35)          # masked, and then cut
    (tmp_path / "p.py").write_text(f"print({text!r}); raise SystemExit(1)", encoding="utf-8")
    import sys
    got = run_check(f'"{sys.executable}" p.py', tmp_path, log_dir=tmp_path)
    assert got["passed"] is False and BODY[:9] not in str(got)
    assert not any(BODY[:9] in f.read_text(encoding="utf-8", errors="replace") for f in tmp_path.glob("check*"))
    assert check_baseline.failed_cases("\x1b[31mFAILED\x1b[0m t.py::\x1b[1mtest_a\x1b[0m - x\n1 failed in 1s", 1) == ["t.py::test_a"]


def test_a_code_that_is_part_of_a_test_s_name_stays():
    text = "FAILED t.py::test_x[\\x1b[3{}m-1] - a\n1 failed in 1s"
    assert check_baseline.failed_cases(text.format(1), 1) is None                 # not known, and not the same as with another colour


def test_where_ccx_asks_whether_there_is_a_key(tmp_path):
    for text in (f"\x1b[31m{KEYS[1]}\x1b[0m", f"Creating\x1b[2K\x1b[1G{KEYS[1]}"):
        assert backup.key_in_command("tool", [text]), text
        (tmp_path / "note.md").write_text(text, encoding="utf-8")
        assert backup._has_key(Paths(tmp_path), tmp_path / "note.md", "note.md"), text
    (tmp_path / "a.log").write_text("PASSWORD\x1b[0m=\x1b[31mhunter2hunter\x1b[0m", encoding="utf-8")
    assert worktree_files._holds_key(tmp_path / "a.log")
    assert "hunter" not in repofiles._clean("tool --password\x1b[0m \x1b[31mhunter2hunter\x1b[0m x")
    assert repofiles._clean("\x1b[1mtool\x1b[0m -v").endswith("-v")


def test_many_colours_take_no_time():
    text = "\x1b[32mok\x1b[0m line of a log\n" * 20_000
    began = time.monotonic()
    for long in (text, "\\" * 200_000, "\\" * 200_000 + "\x1b[0m", "\x1b" * 200_000, "\x1b[" * 100_000, "\x1b]" * 100_000):
        assert without_keys(long) == long
    assert time.monotonic() - began < 20
