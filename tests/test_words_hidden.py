"""A password in a command line that a person or an AI wrote among other words does not go on to the next AI, a note or a
file; what stands around it does."""
import json

import pytest

from ccx import context_share, relaypack, takeover, transcript, user_words
from ccx.commands import carry_on

PASS = "hunter2"


@pytest.mark.parametrize("text, left", [
    ("log in with --password hunter2 and run it", "log in with --password [redacted] and run it"),
    ("用 --password hunter2，然后修复登录页面", "用 --password [redacted]，然后修复登录页面"),
    ("用--password hunter2 登录", "用--password [redacted] 登录"),
    ("--api-key hunter2 first", "--api-key [redacted] first"),
    ("run `x --key=hunter2` twice", "run `x --key=[redacted]` twice"),
    ("curl -u me:hunter2 https://x", "curl -u me:[redacted] https://x"),
    ("mysql -u root -phunter2 db", "mysql -u root -p[redacted] db"),
    ("--password 'hunter2 and more' ok", "--password [redacted] ok"),
    ("git clone https://me:hunter2@h/x", "git clone https://[redacted]@h/x"),
    ("Authorization: Bearer hunter2，继续", "Authorization: [redacted]，继续"),
    ("Authorization: Bearer hunter2 and fix the page", "Authorization: [redacted] and fix the page"),
    ("--password in$ide99 x", "--password [redacted] x"), ("--password A#9dk x", "--password [redacted] x"),
    ("--db-pass=to.be.99 x", "--db-pass=[redacted] x"), ("curl -u me:is.it.me9 x", "curl -u me:[redacted] x"),
    ("--no-token --password hunter2 x", "--no-token --password [redacted] x"), ("--password -hunter2 x", "--password [redacted] x"),
    ("DB_PASS=hu1 make", "DB_PASS=[redacted] make"), ("MYSQL_PWD=hu1 mysql", "MYSQL_PWD=[redacted] mysql"),
    ("out\\n--password hunter2 x", "out\\n--password [redacted] x")])                       # a new line as JSON writes it
def test_what_goes_and_what_stays(text, left):
    assert transcript.redact_words(text) == left
    assert transcript.redact_words(left) == left                 # masked twice on some ways: no more goes the second time
    assert "[redacted]" in transcript.redact(left, *transcript.COMMAND_SECRETS) and left.split("[redacted]")[1] in transcript.redact(
        left, *transcript.COMMAND_SECRETS)


@pytest.mark.parametrize("text", [
    "def login(token: str, password: str = None) -> int", "add a `--token` flag", "the --token option is broken",
    "加一个 --api-key 选项，读环境变量", "add --key to the CLI", "sort by key, then by name", "密码框的 key 要唯一",
    "def f(secret: bool, api_key: str)", "login(password=None, user=x)", "set max_tokens=4096", "Tests passed: 312, failed: 2",
    "token_ttl: 3600", "tokenizer: bert-base", "token失效时间: 3600", "token: UUID", "bypass=1", "make --token required",
    "-u https://host/x?id=1", "见https://a.com，然后@张三", "--token-file /home/x/t"])
def test_a_type_and_the_next_word_are_no_password(text):
    assert transcript.redact_words(text) == text


def _session(**more) -> dict:
    return {"agent": "claude", "session": "s", "users": [], "plan": [], "texts": [], "files": [], "final": "", "failed": [], **more}


SAYS = f"deploy with --password {PASS} and check it"


@pytest.mark.parametrize("d, before", [
    (_session(users=[SAYS, "go on", SAYS]), None),
    (_session(users=["go on"], final=SAYS, cut_by=SAYS), ("codex", "t", SAYS, True)),
    (_session(users=["x"], final="z" * 20 + f" --password {PASS} " + "y" * 1489), None),                 # [-1500:] begins in it
    (_session(users=["x"], failed=[{"cmd": SAYS, "exit": 1, "out": f"no --password {PASS} " + "z" * 150}]), None)])
def test_the_handoff(tmp_path, d, before):
    text = transcript.build({**d, "continued_from": before} if before else d, tmp_path, tmp_path / "s.jsonl",
                            **({"continued_from": before} if before else {}))
    assert PASS not in text and "[redacted]" in text


def test_what_carry_on_gives_the_next_ai():
    half = carry_on.ONE // 2
    said = {"users": [SAYS, "x" * half + f" --password {PASS} " + "y" * (half - 4)], "continued_from": ("codex", "t", SAYS, True)}
    asked, cut = carry_on._asked("claude", "s", said, "")
    assert PASS not in asked and "er2" not in asked and "deploy with --password [redacted] and check it" in asked and cut


def test_notes_and_packets(tmp_path):
    assert PASS not in takeover._quote("x" * 80 + SAYS) + relaypack._line(SAYS, 30) + relaypack._block(SAYS, 30, tail=True)
    assert context_share._short(SAYS, 30) == "deploy with --password [red..."
    assert user_words.sanitize(SAYS) == "deploy with --password [redacted] and check it"


def test_what_a_program_printed_before_it_is_cut(tmp_path):
    f = tmp_path / "c.jsonl"
    f.write_text("\n".join(json.dumps(x) for x in (
        {"type": "session_meta", "payload": {"id": "s", "cwd": "/w"}},
        {"type": "event_msg", "payload": {"type": "item_completed", "item": {
            "type": "CommandExecution", "command": "make", "exit_code": 1, "aggregated_output": f"--password {PASS}" + "z" * 296}}})), encoding="utf-8")
    failed = transcript.read_codex(f)["failed"]
    assert all(x not in failed[0]["out"] for x in ("ter2", "r2z")), failed


def test_the_whole_task_of_carry_on(tmp_path):
    d = _session(users=[f"用 --password {PASS}，然后修复登录页面", "keep `token: str`"], final=f"用 --password {PASS}，还差登录页面")
    page = transcript.redacted(transcript.build(d, tmp_path, tmp_path / "s.jsonl"), *transcript.COMMAND_SECRETS)
    task = carry_on._task("claude", "s", page, d, "", True)
    assert PASS not in task and "，然后修复登录页面" in task and "，还差登录页面" in task


def test_what_the_other_ways_keep(tmp_path):
    from ccx import memsuggest, takeover_run
    assert PASS not in transcript.from_model(SAYS, "x", tmp_path, tmp_path / "s", max_chars=500)
    assert takeover_run.keep_prompt(tmp_path, SAYS) and PASS not in (tmp_path / takeover_run.PROMPT).read_text(encoding="utf-8")
    assert PASS not in memsuggest._clip(SAYS)
