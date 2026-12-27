"""A password in a command line that a person or an AI wrote among other words does not go on to the next AI, a note or a
file; what stands around it does."""
import json
import time

import pytest

from ccx import context_share, relaypack, takeover, transcript, user_words
from ccx.commands import carry_on
from ccx.transcript import redact, redact_agreed, redact_all, redact_words, without_keys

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


@pytest.mark.parametrize("text, left", [
    # in Chinese, or with Chinese or full-width signs in it
    ("tool --password 测试123", "tool --password [redacted]"), ("password=测试123", "password=[redacted]"), ("登录用 --password 小猫爱吃鱼 就行", "登录用 --password [redacted] 就行"),
    ("--password 小猫爱吃鱼，然后修复登录页面", "--password [redacted]，然后修复登录页面"), ("--password=小猫爱吃鱼2024", "--[redacted]"),
    ("DB_PASSWORD=小猫爱吃鱼 make", "DB_PASSWORD=[redacted] make"), ("--password Passw0rd！2024 x", "--password [redacted] x"),
    ("--password 不告诉你2024 x", "--password [redacted] x"), ("password: 测试123", "password: [redacted]"), ("password：测试123，好", "password：[redacted]，好"),
    ("password：hunter2secret", "password：[redacted]"), ("mysql -p测试123 db", "mysql -p[redacted] db"), ("curl -u me:小猫爱吃鱼 x", "curl -u me:[redacted] x"),
    ("https://me:小猫爱吃鱼@h/x", "https://[redacted]@h/x"), ('{"password": "小猫爱吃鱼"}', '{"password": "[redacted]"}'),
    ('{\\"db_password\\": \\"hunter2\\"}', '{\\"db_password\\": \\"[redacted]\\"}'), ("--password “小猫 爱吃鱼” x", "--password [redacted] x"),
    ('"password": "a\\"hunter2", "x": "y"', '"password": "[redacted]", "x": "y"'), ('"api_key": 12345678,', '"api_key": [redacted],'),
    ("Authorization: Bearer 小猫hunter2 x", "Authorization: [redacted] x"), ("password：“小猫 hunter2”，好", "password：[redacted]，好"), ("password：`hunter2` 好", "password：[redacted] 好"),
    ("password＝hunter2secret x", "password＝[redacted] x"), ("password＝测试123", "password＝[redacted]"), ("--password＝hunter2 x", "--password＝[redacted] x"), ("password = 测试123", "password = [redacted]"),
    ("--password Hunter测试123 x", "--password [redacted] x"), ("--password 小猫！2024 x", "--password [redacted] x"), ('{"invalid_password": "测试hunter2"}', '{"invalid_password": "[redacted]"}'),
    ("**Password:** hunter2secret", "**Password:** [redacted]"), ("**password**: hunter2secret", "**password**: [redacted]"), ("`password`: `hunter2secret`", "`password`: [redacted]"),
    ("password: `hunter2 horse battery` x", "[redacted] x"), ("password: “hunter2 horse” x", "[redacted] x"),
    ("**Password**：hunter2secret", "**Password**：[redacted]"), ("**Password：** hunter2secret", "**Password：** [redacted]"), ("`password`：`hunter2secret`", "`password`：[redacted]"), ("**Token:** hunter2secret", "**Token:** [redacted]"),
    ("password: Hunter测试123 x", "[redacted] x"), ("password：Hunter测试123 x", "password：[redacted] x"), ("password：my测试123 x", "password：[redacted] x"), ("password: my测试123 x", "[redacted] x"),
    ("--password `加油2024` x", "--password [redacted] x"), ("mysql -p`如意2024`", "mysql -p[redacted]"), ("password：`必胜2024`", "password：[redacted]"), ("--password 【必胜2024】 x", "--password [redacted] x"), ("--password `加油2024", "--password [redacted]"),
    ("https://me:小猫@h/x", "https://[redacted]@h/x"), ("https://me:hunter！2024@h/x", "https://[redacted]@h/x"), ('{"DB_PASS": "hunter2"}', '{"DB_PASS": "[redacted]"}'), ('{"password": "不要紧2024"}', '{"password": "[redacted]"}'),
    ("**Token：** hunter2secret", "**Token：** [redacted]"), ("`token`：`hunter2secret`. Next", "`token`：[redacted]. Next"), ("**API Key:** hunter2secret", "**API Key:** [redacted]"),
    ("SMTP_PASS: hunter2", "SMTP_PASS: [redacted]"), ('$env:DB_PASS = "hunter2" x', "$env:DB_PASS = [redacted] x"), ('{"db_pass": "hunter2"}', '{"db_pass": "[redacted]"}'), ("--token 测试hunter2 x", "--token [redacted] x"),
    ('docker run -e "DB_PASSWORD=my hunter2" x', 'docker run -e "DB_PASSWORD=[redacted]" x'), ("--password 小猫爱吃鱼 x", "--password [redacted] x"), ("**Password:** 2024202420", "**Password:** [redacted]"), ("**Password:** correcthorse", "**Password:** [redacted]"),
    ("API key: hunter2secret", "API key: [redacted]"), ("Secret access key: /wJal2hunter2/K7MDENG", "Secret access key: [redacted]"), ("**Password:** `HUNTER_HORSE`", "**Password:** [redacted]"), ("""-e "DB_PASSWORD=it's hunter2" x""", """-e "DB_PASSWORD=[redacted]" x"""), ('-e \\"DB_PASSWORD=my hunter2\\" x', '-e \\"DB_PASSWORD=[redacted]\\" x'),
    # in backticks, as Markdown has it
    ("tool --password `hunter2` x", "tool --password [redacted] x"), ("--password=`hunter2` x", "--[redacted] x"), ("--password `hunter2 and more` x", "--password [redacted] x"),
    ("--password `小猫爱吃鱼`，然后", "--password [redacted]，然后"), ("--password ``hunter2`` x", "--password [redacted] x"), ("--password `hunter2", "--password [redacted]"),
    ("用 `tool --password 小猫爱吃鱼` 登录", "用 `tool --password [redacted]` 登录"), ("mysql -p`hunter2` x", "mysql -p[redacted] x"), ("curl -u me:`hunter2` x", "curl -u me:[redacted] x")])
def test_a_password_in_chinese_or_in_backticks(text, left):
    assert transcript.redact_words(text) == left == transcript.redact_words(left)
    for more in (transcript.redact_words(text, commits=True), transcript.redact_agreed(text)):
        assert not any(x in more for x in ("hunter", "小猫", "测试", "2024", "告诉")), more


@pytest.mark.parametrize("text", [
    "--password 参数要改名", "--password 是必填的，别漏", "--token 不能为空", "用 `--password` 选项", "`--password` 和 `--token` 都要", "把 --token 改成 --key", "--password 后面要跟空格",
    "密码是 测试123", "省 token：中间损耗尽量少", "token：Claude 用了一半", "mysql -p 然后输入", "password: `str`", "--password `str` 类型", "run `x --password ` and `y`",
    "secret 这个词", '{"max_tokens": 4096, "token": null}', '{"password": "string"}', '{"no_token": "This address has no token", "review_pass": "通过"}', "看https://a.com这里，找@张三", "password=你的密码", "用 --token 时会报错",
    *(f"--password {x}" for x in ("为空时会报错", "不正确", "密码不能为空", "至少8位", "已过期", "通过环境变量传入", "仅用于测试", "应该放在后面", "里有空格", "由服务端生成", "密钥从环境变量读", "值为空", "客户端生成的")),
    "mysql -uroot -p 进入数据库", "mysql -p 回车后输入密码", "Connect with `mysql -u root -p`.", "set `--password=`, then restart", "用`mysql -uroot -p`，然后执行`show tables`",
    "把`DB_PASS=`改成`DB_PASS=`", "`--key=`、`--pass=`", "`--key=`/`--pass=`", '{"invalid_token": "令牌无效，请重新登录"}', '{"missing_api_key": "未配置密钥"}',
    '{"password": "密码", "forgot_password": "忘记密码？"}', '{"invalid_password": "The password is wrong"}', "**Password:** required", "`password`: `string`",
    '{"errors": {"password": "不能为空"}}', '{"password": "必填"}', '{"wrong_password": "账号不正确"}', "**`mysql -u root -p`** opens a prompt", "**`mysql -u root -p`**然后执行`show tables`", "`mysql -uroot -p`连不上，改用`sudo mysql`",
    "把http://localhost:3000发给@张三", "--password 【必填】 登录密码", "password：“不能为空”", "--password 错误，检查一下", "mysql -uroot -p 连不上数据库", "--token 认证失败", "`api_key`: `str | None`", "修复 --token 解析失败", "给 --token 补测试", "修复 --key 冲突", "检查 --password 泄露", "- `password`: Plaintext password of the user",
    "- `api_key`: Defaults to the OPENAI_API_KEY variable", "**Password:** Changed to bcrypt", "**Token:** 128000 in", "secret key = generated by the server", "Secret key: generated by the server", "Invalid API key: please check it", "API key: missing from config",
    "API key: `OPENAI_API_KEY`", "private key: ~/.ssh/id_ed25519", '{"tests_pass": "yes, all"}', "`password`: `Optional[str]`", '{"token": 4096}'])
def test_chinese_about_an_option_is_no_password(text):
    assert transcript.redact_words(text) == text


def _session(**more) -> dict:
    return {"agent": "claude", "session": "s", "users": [], "plan": [], "texts": [], "files": [], "final": "", "failed": [], **more}


SAYS = f"deploy with --password {PASS} and check it"
FORMS = [SAYS, f"deploy with --password `{PASS}` and check it", f"deploy with --password 测试{PASS} and check it",
         f"deploy with `password`: `{PASS}` and check it", f"deploy with password：{PASS} and check it"]


@pytest.mark.parametrize("d, before", [
    (_session(users=[SAYS, "go on", SAYS]), None),
    (_session(users=["go on"], final=SAYS, cut_by=SAYS), ("codex", "t", SAYS, True)),
    (_session(users=["x"], final="z" * 20 + f" --password {PASS} " + "y" * 1489), None),                 # [-1500:] begins in it
    (_session(users=["x"], failed=[{"cmd": SAYS, "exit": 1, "out": f"no --password {PASS} " + "z" * 150}]), None)])
def test_the_handoff(tmp_path, d, before):
    text = transcript.build({**d, "continued_from": before} if before else d, tmp_path, tmp_path / "s.jsonl",
                            **({"continued_from": before} if before else {}))
    assert PASS not in text and "[redacted]" in text


@pytest.mark.parametrize("says", FORMS)
def test_each_way_to_write_it_is_masked_wherever_it_goes(tmp_path, monkeypatch, says):
    from ccx import apijobs, handdown, mcp_jobs, nod, now, repofiles, ui
    d = _session(users=[says, "go on"], final=says, failed=[{"cmd": says, "exit": 1, "out": says}])
    page = transcript.build(d, tmp_path, tmp_path / "s.jsonl")
    asked = carry_on._asked("claude", "s", {"users": [says]}, "")[0]
    left = {"past": [], "base": "", "ran": [("/w", says, False), ("/w", json.dumps({"command": ["tool", "--password", f"{PASS};correct"]}), True),
                                                        ("/w", json.dumps({"args": ["tool", "--password", f"{PASS};correct"]}), True)]}
    for text in (page, asked, carry_on._task("claude", "s", page, d, "", True), carry_on._ran(left), handdown._line(says, 200), apijobs.clean(says), nod._safe(says),
                 ui._to_hand_on(says), repofiles._clean(says), takeover._quote(says), relaypack._line(says, 200), user_words.sanitize(says),
                 context_share._short(says, 200), mcp_jobs._cut(says, 200), now._short(says)):
        assert PASS not in text and "redacted" in text and ";correct" not in text, text
    assert all("and check it" in x for x in (page, asked, user_words.sanitize(says)))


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
    transcript.redact_words("**Password:**" + " " * 60000 + "x y password =" + " " * 60000)
    for begun in ("--password “", "--password 小猫爱吃鱼", "`a` password=`x ", '"password": "', "password：", "https://a:b", "https://:::", "**Token:** x", "password：`小猫", "https://a:b！c", "password*:", "token:*", "API key:", '\\\\"token=x', '\\\\"token=x\\\\" ', "`a` password=`x23456789012345678901 "):
        transcript.redact_words(begun * 3000)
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


@pytest.mark.parametrize("cmd, shown", [(["tool", "--password", PASS], "`tool --password [redacted]`"), (["tool", "--password", f"{PASS} correct horse"], "`tool --password [redacted]`"), (["bash", "-lc", "make x"], "`make x`"),
                                        (["tool", "--password", f"{PASS};correct"], "`tool --password [redacted]`"), (["tool", f"--password={PASS} correct"], "`tool --[redacted]`"), (["find", ".", "-exec", "ls x"], '`find . -exec "ls x"`'),
                                        (["bash", "-lc", f"tool --password {PASS}"], "`tool --password [redacted]`"), (["mysql", "-uroot", f"-p{PASS}!", "db"], "`mysql -uroot -p[redacted] db`"), (["env", f"PGPASSWORD={PASS} correct", "psql"], "`env PG[redacted] psql`"),
                                        (["curl", f"-ume:{PASS};correct", "h"], '`curl -u"me:[redacted]" h`'), (["pwsh", "-NoProfile", "-Command", "make x"], "`make x`"), (["make"], "`make`")])
def test_a_failed_command_given_word_by_word(tmp_path, cmd, shown):
    f = tmp_path / "c.jsonl"
    f.write_text("\n".join(json.dumps(x) for x in ({"type": "session_meta", "payload": {"id": "s", "cwd": "/w"}}, {"type": "event_msg", "payload": {
        "type": "item_completed", "item": {"type": "CommandExecution", "command": cmd, "exit_code": 1, "aggregated_output": ""}}})), encoding="utf-8")
    text = transcript.build(transcript.read_codex(f), tmp_path, f)
    assert shown in text and PASS not in text and "correct" not in text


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


def test_a_long_file_name_and_what_git_said_are_masked_before_the_cut(monkeypatch):
    from types import SimpleNamespace
    from ccx import latereview, pipeline, printed
    name = "x" * 170 + f" --password {PASS}-correct-horse-battery-staple"
    assert "hunter" not in printed.file_name(name) and len(printed.file_name(name)) <= 200
    assert "ghp" not in printed.file_name("x" * 180 + ".ghp_" + "A" * 36) and "ghp" not in pipeline._few(["x" * 100 + ".ghp_" + "A" * 36])[0]
    assert "eyJ" not in printed.file_name("x" * 100 + " eyJ" + "A" * 20 + ".eyJ" + "B" * 40 + "." + "C" * 43)
    monkeypatch.setattr(latereview.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=1, stdout="", stderr=name))
    with pytest.raises(RuntimeError, match="cannot be read") as e:
        latereview._Copy.git(SimpleNamespace(top=".", _env=lambda **k: {}), "show")
    assert "hunter" not in str(e.value)


@pytest.mark.parametrize("before", ["secret: ", "api_key=", 'token: "', "password=abc123，secret: "])
def test_a_key_of_several_lines_goes_whole_behind_a_name_too(before):
    row = "MIIEabc0" * 5
    said = f"{before}-----BEGIN RSA PRIVATE KEY-----\n{row}\n{row}\n-----END RSA PRIVATE KEY----- then"
    for mask in (redact, redact_words, redact_agreed, redact_all):
        assert "MIIE" not in mask(said) and mask(said).endswith("then"), mask(said)


def test_a_token_goes_also_when_its_scheme_is_the_first_word_behind_the_name():
    for mask in (redact, redact_words, redact_agreed, redact_all):
        assert "q7W8" not in mask("the api_key: Bearer q7W8e9R0t1Y2u3I4o5P6a7 is old")


def test_a_bearer_token_with_signs_and_padding_goes_whole():
    said = "password=abcdef，bearer ABSK" + "a1B2" * 5 + "+" + "c3D4e" * 5 + "/x== then"
    for mask in (redact, redact_words, redact_agreed, redact_all, without_keys):
        assert "c3D4" not in mask(said) and mask(said).endswith("] then"), mask(said)
    after = redact("Bearer ABSK" + "a1B2" * 10 + "==-----BEGIN RSA PRIVATE KEY-----\n" + "MIIEabc0" * 5)
    assert "MIIE" not in after and "hunter22" not in redact("Bearer ABSK" + "a1B2" * 10 + "/api_key=hunter22")
    for sign in "._-":
        assert "c3D4" not in redact("Bearer ABSK" + "a1B2" * 10 + sign + "c3D4e" * 3)
    path = "fix bearer src/auth/middleware_of_the_api.py"
    assert redact(path) == redact_words(path) == path
    assert "hunter22" not in redact("use bearer access_token/api_key=hunter22")
