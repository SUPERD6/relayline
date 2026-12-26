"""A password in a command line that a person or an AI wrote among other words does not go on to the next AI, a note or a
file; what stands around it does."""
import json
import time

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


@pytest.mark.parametrize("text, left", [
    ('-H "Authorization: ApiKey hunter2" x', '-H "Authorization: [redacted]" x'), ("Authorization: SSWS hunter2", "Authorization: [redacted]"),
    ('{\\"Authorization\\": \\"Bearer hunter2\\"}', '{\\"Authorization\\": \\"[redacted]\\"}'),
    ("请求头是Authorization: Basic hunter2==", "请求头是Authorization: [redacted]"),
    ("Authorization: OAuth2 hunter2 and go on", "Authorization: [redacted] and go on"),
    ("Authorization: Bearer `hunter2` and go on", "Authorization: [redacted]` and go on"),
    ("Authorization: Bearer 「hunter2」", "Authorization: [redacted]」"), ("Authorization: Bearer ``hunter2``", "Authorization: [redacted]``"),
    ("Authorization: `Bearer hunter2` x", "Authorization: `[redacted]` x"),
    ('curl -H Authorization:hunter2 "https://h/page"', 'curl -H Authorization:[redacted] "https://h/page"'),
    ("**Authorization:** Basic hunter2 x", "**Authorization:** [redacted] x"), ("`Authorization`: Basic hunter2", "`Authorization`: [redacted]"),
    ("Authorization: hunter2 \\nContent-Type: json", "Authorization: [redacted] \\nContent-Type: json"),
    ("UID=sa;PWD=$hunter2;", "UID=sa;PWD=[redacted];"), ("UID=sa; Pwd=/hunter2;", "UID=sa; Pwd=[redacted];"), ("user=sa pwd=~Hunter2x y", "user=sa pwd=[redacted] y"),
    ("UID=sa;  Pwd=/hunter2", "UID=sa;  Pwd=[redacted]"), ("pwd=$PASS!hunter2", "pwd=[redacted]"),
    ("Server=db;Pwd=$hunter2;", "Server=db;Pwd=[redacted];"), ("MYSQL_PWD=/hunter2 x", "MYSQL_PWD=[redacted] x"),
    ("with --pass = hunter2 now", "with --pass = [redacted] now"), ("uid=me;pwd=hunter2", "uid=me;pwd=[redacted]"),
    ("用mysql -uroot -phunter2 登录", "用mysql -uroot -p[redacted] 登录"), ("out\\nmysql -phunter2 x", "out\\nmysql -p[redacted] x"),
    ("用curl -U me:hunter2 x", "用curl -U me:[redacted] x"), ("curl -u :hunter2 x", "curl -u :[redacted] x"),
    ("DB_PASS=int$hunter2 make", "DB_PASS=[redacted] make"), ("MYSQL_PWD=true.hunter2 x", "MYSQL_PWD=[redacted] x"),
    ("SECRET_KEY=hunter2abc x", "SECRET_KEY=[redacted] x"), ("APP_KEY=hunter2 x", "APP_KEY=[redacted] x"),
    ("用 --password=hunter2，然后修复登录页面", "用 --[redacted]，然后修复登录页面"),
    ('用 --token="hunter2"然后修复登录页面', "用 --[redacted]然后修复登录页面")])
def test_names_schemes_and_chinese_beside_a_command(text, left):
    assert transcript.redact_words(text) == left == transcript.redact_words(left)


@pytest.mark.parametrize("text", [
    "GET /cb?password=[redacted]&token=hunter2secret", "password=[redacted]hunter2pass", "--password [redacted]hunter2",
    '-u "me:[redacted] hunter2"', "--password hunter2:[redacted]", 'password="[redacted] hunter2"', "password=[redacted]，token=hunter2real",
    "password=[redacted],hunter2secret", "password=[redacted],hunter2==", '-u "me:[redacted], hunter2"'])
def test_a_mask_that_was_there_hides_nothing_beside_it(text):
    assert PASS not in transcript.redact_words(text) and PASS not in transcript.redact("x " + text, *transcript.COMMAND_SECRETS)


@pytest.mark.parametrize("text", [
    "mysql with docker run -p 3306:3306 mysql:8", "mysql first then mkdir -p data/db", "docker run -u 1000:1000 img",
    "./app -url=https://h/page", "chrome --user-data-dir=C:\\Users\\x", "add --token handling to it", "(the --token option).",
    "the --token option，然后", "ssh://git@github.com/x", '["https://a.com","x@y.z"]', "git push -u origin a:b", "run mysql -p and type it",
    "Authorization: required for all", "password=[redacted]，然后修复", "docker run --user=1000:1000 img", "./scan -u=https://h/page",
    "run `docker run -u 1000:1000`", "用 docker run -u 1000:1000，然后重启", "mysql 和 docker run -p 3306:3306，然后", "PWD=/home/me/proj make", "pwd=/home/me/proj ok", "pwd=$(pwd)", "OLDPWD=$HOME x",
    "docker run -u $(id -u):$(id -g) img", "mysql -u root --password= -h 127.0.0.1 db", "--key = the column to sort by"])
def test_what_only_looks_like_one_stays(text):
    assert transcript.redact_words(text) == text


def test_a_long_line_takes_no_long_time():
    began = time.process_time()
    transcript.redact_words("run curl it, then mysql docs. " * 8000)         # 240,000 characters; 20 s when each looked to the end
    transcript.redact_words("Authorization: " + "*(" * 4000)
    assert time.process_time() - began < 5


def test_plans_and_runs_are_masked_before_the_cut(tmp_path, monkeypatch):
    from ccx import ledger
    from ccx.commands import memory
    long = "x" * 170 + ' --password "hunter2 correct horse battery" y'
    assert "correct" not in "".join(transcript.plan_from_text([f"1. {long}\n2. go on"]))
    monkeypatch.setattr(ledger, "rows", lambda p: [{"run_id": "r1", "lead_session": "s", "to": "codex", "status": "done"}])
    monkeypatch.setattr(ledger, "load_run", lambda p, i: {"result": {"summary": long}})
    text = memory.session_runs(None, "s")
    assert "r1" in text and "correct" not in text and PASS not in text


def test_what_a_failed_command_printed(tmp_path):
    f = tmp_path / "c.jsonl"
    f.write_text("\n".join(json.dumps(x) for x in (
        {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "1", "name": "Bash", "input": {"command": "make"}}]}},
        {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "1", "is_error": True,
                                                  "content": f"no --password {PASS} " + "z" * 100}]}})), encoding="utf-8")
    failed = transcript.read_claude(f)["failed"]
    assert failed and PASS not in failed[0]["out"], failed
    from ccx.agents import agy_transcript
    from test_takeover_antigravity import RUN, result, step
    f = tmp_path / "c" / ".system_generated" / "logs" / "transcript.jsonl"
    f.parent.mkdir(parents=True)
    f.write_text("\n".join(json.dumps(x) for x in (step(RUN), result(error=f"no --password {PASS} " + "z" * 285))), encoding="utf-8")
    failed = agy_transcript.read_handoff(f)["failed"]
    assert failed and "ter2" not in failed[0]["out"], failed


def test_notes_and_packets(tmp_path):
    for said in (takeover._quote("x" * 60 + SAYS), relaypack._line(SAYS, 40), relaypack._block(SAYS, 30, tail=True)):
        assert PASS not in said and "redacted" in said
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
