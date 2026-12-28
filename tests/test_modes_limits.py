"""#2046: what the person asks for beside a limit, without running any agent."""
import pytest

from ccx import modes
from ccx.modes import resolve_mode


@pytest.mark.parametrize("name", ["login.py", "src/login.py"])
@pytest.mark.parametrize("edit", ["修好", "改成蓝色", "删掉"])
def test_spaces_around_a_file_member_do_not_change_the_target(name, edit):
    for where in (f"{name}里的", f" {name} 里的", f" {name} 里面的 ", f" {name} 中的 "):
        for step in ("", "再测一下", "，完成后运行单元测试"):
            command = f"把{where}重定向{edit}{step}"
            for protected in ("测试", "login.py", "重定向", "*.py", "任何文件"):
                text = f"登录还是报错，{command}，别改{protected}"
                mode = "write" if protected == "测试" else "read"
                assert resolve_mode(None, text)["mode"] == mode, text


@pytest.mark.parametrize("step", [
    "通知我", "再给我发个消息", '运行 pytest -k "login"', "再跑 pytest -k 'login'",
    '运行 pytest -k "login and not slow"',
    "运行 npm run check -- --coverage=true", "截图给我", "再提交并部署",
    "把测试结果发我", "把进度通知我", "给我一份报告",
    "把今天的测试结果发我", "再把本周的部署进度通知我", "把最新的运行结果给我",
    "把失败的测试结果发我", "再把今天报错的测试结果通知我",
])
def test_a_future_step_is_not_a_completion_report(step):
    for action, target in (("修复登录报错", "登录"), ("请修改login.py", "login.py")):
        for when in ("完成后", "完成之后", "完成以后"):
            command = f"{action}，{when}{step}"
            for suffix in ("", "失败", "，已完成", "的结果", "的方案", "：已上线", "后又出了问题"):
                text = f"{command}{suffix}，别改测试"
                assert resolve_mode(None, text)["mode"] == ("read" if suffix else "write"), text
            assert resolve_mode(None, f"{command}，别改{target}")["mode"] == "read"
            assert resolve_mode(None, f"别改{target}，{command}")["mode"] == "read"
            assert resolve_mode(None, f"别改测试，{command}")["mode"] == "write"


@pytest.mark.parametrize("where", ["", "login.py里的", "src/login.py里的"])
@pytest.mark.parametrize("order", ["修好", "修一下", "改快", "修改一下", "换掉"])
def test_the_last_step_can_check_a_repair(where, order):
    command = f"把{where}重定向{order}"
    for step in ("再测一下", "，完成后再测一下", "并运行 pytest -q"):
        for limit in ("测试", "重定向", "任何文件", "login.py", "*.py"):
            if not where and limit.endswith(".py"):
                continue
            mode = "write" if limit == "测试" else "read"
            for text in (f"登录还是报错，{command}{step}，别改{limit}", f"别改{limit}，{command}{step}"):
                assert resolve_mode(None, text)["mode"] == mode, text
        assert resolve_mode(None, command + step + "，已完成，别改测试")["mode"] == "read"


@pytest.mark.parametrize("name", ["login.py", "src/login.py", "逻辑.py"])
@pytest.mark.parametrize("action", ["修好", "修一下", "改快", "修改一下", "换掉"])
def test_a_repair_can_locate_the_component_inside_a_file(name, action):
    for space in ("", " "):
        command = f"把{space}{name}里的重定向{action}"
        for limit, mode in (("测试", "write"), (name, "read"), ("重定向", "read"), ("*.py", "read")):
            for text in (f"登录还是报错，{command}，别改{limit}", f"别改{limit}，{command}"):
                assert resolve_mode(None, text)["mode"] == mode, text
        for suffix in ("了", "：已完成", "，已完成", "的进展"):
            assert resolve_mode(None, command + suffix + "，别改测试")["mode"] == "read"


@pytest.mark.parametrize(("opening", "closing"), [("“", "”"), ("‘", "’"), ("'", "'"), ('"', '"'), ("`", "`")])
def test_quoted_replacements_keep_their_targets_and_do_not_turn_into_test_flows(opening, closing):
    for subject, value in [("标题", "蓝色"), (opening + "栏目标题" + closing, "Light blue"),
                           ("标题", "新标题"), ("a.py", "src/b.py")]:
        action = f"把{subject}改成{opening}{value}{closing}"
        for step in ("", "再测一下", "，完成后再测一下", "完成后再提交"):
            for scope, mode in [("测试", "write"), (subject.strip(opening + closing), "read"), (value, "read")]:
                for pair in ((action + step, "别改" + scope), ("别改" + scope, action + step)):
                    text = "，".join(pair)
                    assert resolve_mode(None, text)["mode"] == mode, text
            for tail in ("：已完成", "，已上线"):
                assert resolve_mode(None, action + step + tail + "，别改测试")["mode"] == "read"
        assert resolve_mode(None, action + "已经完成，别改测试")["mode"] == "read"
        assert resolve_mode(None, action + "再测一下的进展，别改测试")["mode"] == "read"
        assert resolve_mode(None, action + "测一下，别改测试")["mode"] == "read"


@pytest.mark.parametrize(("edit", "protected", "unrelated"), [
    ("Fix login.py", "login.py", "logout.py"),
    ("Update the error handling in login.py", "login.py", "login2.py"),
    ("Please edit `src/login.py`", "src/", "docs/"),
    ("Edit 'src/login.py'", "login.py", "tests/test_login.py"),
    ("Rename old.py to new.py", "new.py", "notes.md"),
    ("Rename old.py to new.py", "old.py", "src/other.py"),
    ("Update login.py and auth.py", "auth.py", "logout.py"),
    ("Edit client.js and .nvmrc", ".nvmrc", "README.md"),
    ("Edit client.js, .nvmrc", ".nvmrc", "README.md"),
    ("Update build/Dockerfile", "Dockerfile", "README.md"),
    ("Update login.py, auth.py", "auth.py", "logout.py"),
    ("Update login.py, auth.py, and lock.py", "lock.py", "readme.md"),
    ("Update login.py, auth.py and lock.py", "lock.py", "tests and output.json"),
    ("Edit login.py", "login.py", "tests, output.json"),
    ("Edit login.py", "login.py", "tests and output.json"),
    ("Fix src/login.py", "*.py", "README.md"),
    (r"Refactor src\models\auth.py", "models/", "tests/"),
    ("Change src/app.py", "src/app.py", "src/about.py"),
    ("Please edit app.py", "`app.py`", "`test_app.py`"),
])
def test_a_limit_applies_to_each_named_edit_target(edit, protected, unrelated):
    for ban in ("Don't touch", "Do not edit", "Never modify"):
        for target, expected in ((protected, "read"), (unrelated, "write")):
            limit = f"{ban} {target}"
            for text in (f"{limit}. {edit}.", f"{edit}, {limit}."):
                assert resolve_mode(None, text)["mode"] == expected, text
                assert resolve_mode("read", text)["mode"] == "read"
                assert resolve_mode("write", text)["mode"] == "write"


@pytest.mark.parametrize("text", [
    "请修改 `login.py`，别改 login.py",
    "重构 'src/login.py'，别动 src/",
    "修改 auth.py 和 login.py，别改 login.py",
    "Fix login.py. Do not touch scripts such as login.py.",
    "Fix login.py and update labels. Do not modify login.py.",
    "Don't edit scripts: fix.py, edit.py.",
    "Review the change to api.py, don't modify tests.",
])
def test_a_file_limit_or_an_example_cannot_enable_an_edit(text):
    assert resolve_mode(None, text)["mode"] == "read"


@pytest.mark.parametrize("verb", ["touching", "modifying", "editing", "changing"])
@pytest.mark.parametrize("order,target", [
    ("Edit a.py", "a.py"),
    ("Edit a.py and b.py", "b.py"),
    ("Edit a.py, .nvmrc", ".nvmrc"),
    ("Edit a.py, b.py, and `src/c.py`", "src/"),
    ("Edit a.py and src/Dockerfile", "Dockerfile"),
    ("Rename before.js to after.js", "after.js"),
])
def test_limit_is_not_a_second_target_in_the_same_clause(order, target, verb):
    for name, expected in ((target, "read"), ("tests or docs.txt", "write"), ("tests.py", "write")):
        text = f"{order} without {verb} {name}."
        assert resolve_mode(None, text)["mode"] == expected, text


def test_a_limit_stops_a_file_list_at_its_own_position():
    # The same text in a separate example cannot join the two sides of a limit.
    for suffix in ("", " Example: Edit a.py,   and b.py.", " Example: Edit a.py, and b.py."):
        for name, expected in (("a.py", "read"), ("b.py", "write")):
            text = f"Edit a.py, don't touch tests and {name}." + suffix
            assert resolve_mode(None, text)["mode"] == expected, text
        # A genuine second order must still respect the same limit.
        text = "Edit a.py, don't touch tests and b.py. Edit a.py and b.py." + suffix
        assert resolve_mode(None, text)["mode"] == "read", text
    assert resolve_mode(None, "Don't edit x.py. Edit a.py and b.py without modifying b.py.")["mode"] == "read"
    assert resolve_mode(None, "Edit a.py, b.py without editing b.py and c.py.")["mode"] == "read"
    assert resolve_mode(None, "Edit a.py, b.py without editing tests and c.py.")["mode"] == "write"


def test_repeated_file_lists_do_not_search_the_full_task_per_limit():
    class Task(str):
        searches = 0

        def __contains__(self, value):
            self.searches += 1
            return super().__contains__(value)

    text = Task(" ".join(f"Edit a{i}.py, don't touch tests and b.py." for i in range(48)))
    assert resolve_mode(None, text)["mode"] == "write"
    searches = text.searches
    assert searches <= 4


@pytest.mark.parametrize("file", ["src/Dockerfile", "src/.env", "src/login.py", "a.py、b.py"])
def test_a_failed_file_repair_is_a_report_not_a_new_order(file):
    for limit in ("别改测试", "别动测试"):
        for action in (f"修复{file}失败", f"修复 {file} 失败了", f"修复{file}文件失败了"):
            for text in (f"{action}，{limit}", f"{limit}，{action}"):
                assert resolve_mode(None, text)["mode"] == "read", text
        assert resolve_mode(None, f"修复{file}，{limit}")["mode"] == "write"
        assert resolve_mode(None, f"修复{file}里的登录失败，{limit}")["mode"] == "write"
        assert resolve_mode(None, f"修复{file}里的登录失败问题，{limit}")["mode"] == "write"


@pytest.mark.parametrize("text", [
    "修复`src/Dockerfile`失败，别改测试",
    "别动测试，修复“src/.env”又失败了",
    "修复 src/login.py 再次失败，别改测试",
    "修复src/Dockerfile失败 别动测试",
    "Fix 'src/login.py' failed. Don't touch tests.",
    "Don't edit tests. Fix src/Dockerfile failed.",
    "Fix login.py failed without touching tests.",
])
def test_a_file_outcome_remains_a_report_with_quotes_or_an_inline_limit(text):
    assert resolve_mode(None, text)["mode"] == "read"
    assert resolve_mode("write", text)["mode"] == "write"


@pytest.mark.parametrize("status", ["又失败了", "再次失败", "仍然失败", "还是失败了", "又成功了", "但是失败了", "但仍失败了"])
def test_a_separated_outcome_does_not_grant_an_edit(status):
    for path in ("src/Dockerfile", "a.py", "src/.env"):
        action = f"修复{path}，{status}"
        for text in (action + "，别改测试", "别改测试，" + action):
            assert resolve_mode(None, text)["mode"] == "read", text


@pytest.mark.parametrize("join", ["和", "与", "及", "以及", "还有"])
def test_a_joined_limit_names_either_file(join):
    for a, b in (("src/Dockerfile", "Makefile"), ("src/a.py", "b.py"), ("a.py", "src/.env")):
        edit = f"修改{a}{join}{b}"
        for name in (a, b, a.split("/")[-1], b.split("/")[-1]):
            for text in (f"{edit}，别改{name}", f"别改{name}，{edit}"):
                assert resolve_mode(None, text)["mode"] == "read", text
        assert resolve_mode(None, edit + "，别改c.py")["mode"] == "write", edit


@pytest.mark.parametrize("text", [
    "修复src/Dockerfile和Makefile又失败了",
    "修复src/Dockerfile出错了",
    "修复src/Dockerfile，出现错误",
    "修复src/.env、Makefile，操作取消",
    "修复src/Dockerfile和Makefile文件，进程意外退出",
    "修改src/Dockerfile以及尚未确定的文件",
    "修改src/Dockerfile和Makefile里的配置",
    "修改src/Dockerfile和",
    ".修复src/Dockerfile",
    "修复src/Dockerfile和Makefile，日志已保存",
    "模板：修复src/Dockerfile",
    "引用：修复src/Dockerfile",
    "“修复src/Dockerfile”",
])
def test_a_config_order_needs_the_whole_instruction(text):
    for limit in ("别改测试", "别动测试"):
        for request in (f"{text}，{limit}", f"{limit}，{text}"):
            assert resolve_mode(None, request)["mode"] == "read", request
            assert resolve_mode("write", request)["mode"] == "write"


@pytest.mark.parametrize("order", [
    "修改src/Dockerfile和Makefile文件",
    "请修复src/.env、build/Dockerfile及Makefile",
    "修改src/Dockerfile 与 Makefile",
])
def test_a_complete_config_list_checks_each_file(order):
    for name, mode in (("Makefile", "read"), ("src/", "read"), ("*.txt", "read"), ("other.txt", "write")):
        for text in (f"{order}，别改{name}", f"别改{name}，{order}"):
            assert resolve_mode(None, text)["mode"] == mode, text
            assert resolve_mode("read", text)["mode"] == "read"


def test_only_an_independent_limit_can_authorize_a_config_order():
    for text in ("别改脚本：修复src/Dockerfile。", "修复src/Dockerfile，别改测试是模板",
                 "修复src/Dockerfile，修改b.py，别改Dockerfile", "别改Dockerfile，修复src/Dockerfile，修改b.py"):
        assert resolve_mode(None, text)["mode"] == "read", text
    assert resolve_mode(None, "请修改src/Dockerfile， 别改测试。")["mode"] == "write"


@pytest.mark.parametrize(("order", "limit", "separator", "expected"), [
    ("请修改 Dockerfile", "别改 README.md", "。\n", "write"),
    ("请修改 Dockerfile", "别改 README.md", ".\r\n  ", "write"),
    ("请修改 Dockerfile", "别改说明.md", "，", "write"),
    ("请修改 Dockerfile", "别改 docs/说明.md", "，", "write"),
    ("请修改 docs/Dockerfile", "别改 docs/说明.md", "，", "write"),
    ("请修改 docs/Dockerfile", r"别改 docs\说明.md", "，", "write"),
    ("请修改 docs/Dockerfile", "别改 docs/", "，", "read"),
    ("修复 Dockerfile，完成后运行 pytest -q failed", "别改测试", "，", "read"),
    ("修复 Dockerfile，完成后运行 pytest -x passed", "别改测试", "，", "read"),
    ("修复 Dockerfile，完成后运行 pytest -k login failed", "别改测试", "，", "read"),
    ("修复 Dockerfile，完成后运行 pytest -k failed", "别改测试", "，", "write"),
    ("修复 Dockerfile，完成后运行 pytest -k failed", "别改 Dockerfile", "，", "read"),
    ("修复 Dockerfile，完成后运行 pytest -q failed. Exit code 1", "别改测试", "。", "read"),
    ("修复 Dockerfile，完成后运行 pytest -m smoke passed. Error", "别改测试", "。", "read"),
    ("修复 Dockerfile，完成后运行 pytest -k failed", "别改测试", "。", "write"),
    ("请修改 Dockerfile", "别改 README.md", "。\n\n", "write"),
    ("请修改 Dockerfile", "别改 Dockerfile", "。\r\n \t\r\n  ", "read"),
    ("请修改 src/Dockerfile，Makefile", "别改 docs/说明.md", "。\n\n", "write"),
    ("请修改 src/Dockerfile, Makefile", "别改 other.md", "，", "write"),
    ("请修改 src/Dockerfile，Makefile", "别改 Makefile", "，", "read"),
    ("请修改 src/Dockerfile，Makefile", "别改 src", "，", "read"),
    ("请修改 env/Dockerfile，再跑测试", "别改 other.py", "，", "write"),
    ("请修改 env/Dockerfile，再跑测试", "别改 env/Dockerfile", "，", "read"),
    ("请修改 env/Dockerfile，再跑测试失败", "别改 other.py", "，", "read"),
    ("修复 Dockerfile，结果出错", "别改 docs/说明.md", "。\n\n", "read"),
    ("示例：请修改 Dockerfile，Makefile", "别改 docs/说明.md", "。\n\n", "read"),
    ("请修改 Dockerfile，修复.py", "别改 README.md", "。\n\n", "read"),
    ("请修改 Dockerfile", "别改 Dockerfile文件", "。\n\n", "read"),
    (".修复src/Dockerfile", "别改 README.md", "。\n\n", "read"),
    ("请修改 .env", "别改使用指南.txt", "；\n", "write"),
    ("请修改 Dockerfile", "别改 Dockerfile", "。\n", "read"),
    ("请修改 Dockerfile", "别改Dockerfile文件", "，", "read"),
    ("请修改 .env", "别改 .env", ".\n", "read"),
    ("修复 Dockerfile，又失败了", "别改说明.md", "。\n", "read"),
    ("模板：请修改 Dockerfile", "别改说明.md", "。\n", "read"),
    (".修复src/Dockerfile", "别改测试", "。\n", "read"),
])
def test_config_order_and_single_file_limit_in_either_order(order, limit, separator, expected):
    for text in (order + separator + limit + "。", limit + separator + order + "。"):
        assert resolve_mode(None, text)["mode"] == expected, text


@pytest.mark.parametrize("file", ["docs/Dockerfile", "docs/Makefile"])
def test_a_named_file_in_the_same_folder_does_not_protect_the_whole_folder(file):
    for name, expected in (("docs/说明.md", "write"), ("docs/", "read"), (file, "read")):
        for text in (f"Edit {file}. Don't touch {name}.", f"Don't touch {name}. Edit {file}."):
            assert resolve_mode(None, text)["mode"] == expected, text


def test_a_test_command_cannot_swallow_the_next_sentence():
    text = "别改测试。修复 Dockerfile，完成后运行 pytest -q failed. Exit code 1."
    assert resolve_mode(None, text)["mode"] == "read"


@pytest.mark.parametrize("path", ["../tests/", "..\\tests\\", ".", "src/", "../tests/.", ".."])
@pytest.mark.parametrize("report", [
    "Exit code 1", "exit status 0", "Return code 2", "Process exited with code 1", "returned status -1",
])
def test_an_exit_report_after_a_directory_is_not_a_test_argument(path, report):
    order = f"修复src/Dockerfile，完成后运行 pytest {path}. {report}"
    for text in ("别改测试。" + order + ".", order + "。别改测试"):
        assert resolve_mode(None, text)["mode"] == "read", text


@pytest.mark.parametrize(("args", "expected"), [
    ("../tests/. Exit code = 1", "read"),
    (r"..\tests\. Exit code=1", "read"),
    ("../tests/.Exit code=1", "read"),
    ("../tests/. Segmentation fault", "read"),
    ("../tests/.Segmentation fault", "read"),
    ("--rootdir=. 3 errors", "read"),
    ("-q 3 errors in 0.12s", "read"),
    ("-q 1 warning", "read"),
    ("-q 2 skipped", "read"),
    ("-q -o addopts=", "write"),
    ("-q --override-ini cache_dir=../cache", "write"),
    ("-o addopts= 3 errors", "read"),
    ("../tests/ status=1", "read"),
    ("../tests/. -k failed", "write"),
    ("../tests/. --filter status=failed", "write"),
    ("../tests/ --maxfail 1 --status=failed", "write"),
    (r"..\tests\ --rootdir=. -k 'failed or passed'", "write"),
    ('. tests/failed.py --filter="Exit code = 1"', "write"),
])
def test_a_config_order_requires_a_complete_test_command(args, expected):
    for space in ("", " "):
        order = f"修复{space}src/Dockerfile，完成后运行 pytest {args}"
        for text in ("别改测试。" + order + ".", order + "。别改测试"):
            assert resolve_mode(None, text)["mode"] == expected, text
            assert resolve_mode("read", text)["mode"] == "read"
            assert resolve_mode("write", text)["mode"] == "write"
        assert resolve_mode(None, "别改 Dockerfile。" + order)["mode"] == "read"


@pytest.mark.parametrize("report", ["Segmentation fault", "out of memory", "collection interrupted", "internal error"])
def test_an_ambiguous_path_and_unmarked_test_output_do_not_grant_an_edit(report):
    text = f"别改测试。修复src/Dockerfile，完成后运行 pytest -q {report}"
    assert resolve_mode(None, text)["mode"] == "read"


@pytest.mark.parametrize("command", [
    "python -m unittest discover -s tests", "pytest --color yes", "pytest src",
    "python -m pytest -q -o addopts=", "python -m pytest --override-ini addopts=-q",
    "pytest --maxfail 1 tests/", "pytest --maxfail 1 tests/unit", "pytest --maxfail 1 tests",
    "pytest --maxfail 1 errors/logging.py", "pytest -n 2 test",
    "pytest ../tests/. --color yes", "pytest src -k failed",
    "pytest --rootdir=. tests", "pytest . src -q", "pytest .. src",
])
def test_subcommands_and_bare_test_arguments_keep_the_file_limit(command):
    order = f"请修改 Dockerfile，完成后运行 {command}"
    for name, mode in (("other.py", "write"), ("Dockerfile", "read")):
        for text in (f"别改 {name}。{order}", f"{order}。别改 {name}"):
            assert resolve_mode(None, text)["mode"] == mode, text
    assert resolve_mode(None, f"别改 other.py。{order}. Exit code=1.")["mode"] == "read"


@pytest.mark.parametrize("limit,mode", [("other.py", "write"), ("app.py", "read"), ("src/", "read"), ("Makefile", "read")])
def test_a_later_directory_is_not_part_of_the_first_target(limit, mode):
    order = "请修改app.py，src/Makefile，完成后运行 pytest src"
    for text in (f"别改 {limit}。{order}", f"{order}。别改 {limit}"):
        assert resolve_mode(None, text)["mode"] == mode, text


@pytest.mark.parametrize("file", ["login.py", "Dockerfile"])
@pytest.mark.parametrize("path", [
    ".", "..", "./tests", "--rootdir=.", "../tests", r"..\tests", "../../tests", r"lib\..\tests",
    "--rootdir=../tests", "unit/../tests", "tests/unit.test.py", '"../unit tests"',
])
def test_a_path_argument_is_not_a_sentence_break(file, path):
    edit = f"请修改 {file}，完成后运行 pytest {path} -q"
    for name, expected in (("other.py", "write"), (file, "read")):
        assert resolve_mode(None, f"别改 {name}。{edit}")["mode"] == expected
        assert resolve_mode(None, f"{edit}。别改 {name}")["mode"] == expected
    assert resolve_mode(None, f"别改 other.py。{edit} failed. Exit code 1.")["mode"] == "read"


@pytest.mark.parametrize("order", [
    "修改src/Dockerfile和Makefile里的配置",
    "修改src/app.py和Makefile文件",
    "修改src/app.py和Makefile里的配置",
    "修改a.py和build/Makefile文件中的命令",
])
def test_prose_after_the_last_name_does_not_hide_a_protected_file(order):
    for text in (f"{order}，别改Makefile", f"别改Makefile，{order}"):
        assert resolve_mode(None, text)["mode"] == "read", text


@pytest.mark.parametrize("quotes", ["“”", "‘’", "''", '""', "``"])
def test_a_quoted_second_name_keeps_its_veto(quotes):
    second = quotes[0] + "b.py" + quotes[1]
    for name, expected in (("a.py", "read"), ("b.py", "read"), (second, "read"), ("c.py", "write")):
        for text in (f"Edit a.py and {second} without modifying {name}.", f"Don't modify {name}. Edit a.py, {second}."):
            assert resolve_mode(None, text)["mode"] == expected, text


@pytest.mark.parametrize("names", ["修复.py、a.py", "删除.js、 src/foo.js", "修改.env、.nvmrc、a.py", "修复.py、a.py里的逻辑"])
def test_a_later_filename_cannot_turn_the_first_name_into_a_verb(names):
    for text in (names + "，别改测试", "别改测试，" + names):
        assert resolve_mode(None, text)["mode"] == "read", text


def test_a_separated_dotfile_can_start_an_explicit_file_list():
    assert resolve_mode(None, "修改 .env、a.py，别改测试")["mode"] == "write"
    assert resolve_mode(None, "修改 .env、a.py，别改a.py")["mode"] == "read"


@pytest.mark.parametrize("file", ["src/Dockerfile", "src/.nvmrc", "src/login.py"])
def test_a_config_path_is_a_target_even_without_a_space_after_the_verb(file):
    edit = "请修改" + file
    for name, expected in ((file, "read"), (file.split("/")[-1], "read"), ("other.txt", "write")):
        limit = "别改" + name
        for text in (edit + "，" + limit, limit + "，" + edit):
            assert resolve_mode(None, text)["mode"] == expected
    assert resolve_mode(None, "别改脚本：" + edit + "。")["mode"] == "read"


@pytest.mark.parametrize(("order", "limit", "overlap", "separator", "status"), [
    ("新建login.py", "别改测试", "别改login.py", "，", "：已完成"),
    ("修改login.py", "别改测试", "别改*.py", "，", "：已上线"),
    ("请修改login.py文件", "别改测试", "别改login.py", "，", "：已完成"),
    ("请修改login.py并保留原接口", "别改测试", "别改login.py", "，", "：已完成"),
    ("请修改login.py文件里的登录逻辑", "别改测试", "别改登录", "，", "：已完成"),
    ("请修改login.py里的登录成功提示", "别改测试", "别改提示", "，", "：已完成"),
    ("请修改login.py里的查询结果排序", "别改测试", "别改排序", "，", "：已完成"),
    ("请修改login.py中的任务进度", "别改测试", "别改进度", "，", "：已完成"),
    ("请修改.nvmrc里的版本号", "别改测试", "别改.nvmrc", "，", "：已完成"),
    ("修改.gitignore中的文档路径", "别改测试", "别改路径", "，", "：已完成"),
    ("请修改 .nvmrc里的版本号", "别改测试", "别改版本号", "，", "：已完成"),
    ("请修改login.py里的返回结果", "别改测试", "别改返回", "，", "：已完成"),
    ("请修改login.py里的已读标记", "别改测试", "别改标记", "，", "：已完成"),
    ("请修改login.py里的 timeout", "别改测试", "别改timeout", "，", "：已完成"),
    ("请修改login.py，完成后运行单元测试", "别改测试", "别改login.py", "，", "：已完成"),
    ("请修改login.py、auth.py", "别改测试", "别改auth.py", "，", "：已完成"),
    ("请修改login.py、auth.py", "别改测试、文档", "别改login.py", "，", "：已完成"),
    ("请修改login.py", "别改测试、文档", "别改测试、login.py", "，", "：已完成"),
    ("请修改login.py", "别改配置、说明", "别改配置、*.py", "，", "：已完成"),
    ("请修改login.py、 src/helper.py、lib/util.py", "别改文档", "别改src/", "，", "：已完成"),
    ("请修改login.py，完成后提交", "别改测试", "别改login.py", "，", "：已完成"),
    ("请修改login.py，完成后再提交改动", "别改测试", "别改login.py", "，", "：已完成"),
    ("请修改login.py，完成后部署到测试环境", "别改测试", "别改login.py", "，", "：已完成"),
    ("修复登录报错，完成后跑一遍单元测试", "别改测试", "别改登录", "，", "：已完成"),
    ("修复登录报错，完成后跑集成测试", "别改测试", "别改登录", "，", "：已完成"),
    ("修复Python3.11兼容性问题", "别改测试", "别改Python", "，", "：已完成"),
    ("修复Python3.11下无法启动的问题", "别改测试", "别改Python", "，", "：已完成"),
    ("修复Python3.11下无法完成初始化的问题", "别改测试", "别改初始化", "，", "：已完成"),
    ("修复Python3.11下不能正常上线的问题", "别改测试", "别改Python", "，", "：已完成"),
    ("修复Python3.11下的崩溃问题", "别改测试", "别改3.11", "，", "：已完成"),
    ("请修复Node20.11.1启动问题", "别改测试", "别改启动", "，", "：已上线"),
    ("修改login.py，完成后运行 pytest", "别改测试", "别改login.py", "，", "：已完成"),
    ("修改login.py，完成后运行测试", "别改测试", "别改*.py", "，", "：已完成"),
    ("修改登录.py", "别改测试", "别改登录.py", "，", "：已完成"),
    ("请修改login.py以支持多用户", "别改测试", "别改login.py", "，", "：已完成"),
    ("请修改login.py，完成后运行 pytest -q", "别改测试", "别改login.py", "，", "：已完成"),
    ("修改src/login.py支持中文，完成后运行 python -m pytest tests", "别改配置", "别改src/", "，", "：已完成"),
    ("请重构用户页.py增加分页", "别改测试", "别改用户页.py", "，", "：已完成"),
    ("Please update from Python 3.11 to Python 3.12 in `pyproject.toml`", "don't touch the tests",
     "don't touch `pyproject.toml`", ", ", ": done"),
    ("Please update from Python 3.11 to Python 3.12 in Dockerfile", "don't touch the tests",
     "don't touch Dockerfile", ", ", ": done"),
    ("Please update from Node 18 to Node 20 in package.json", "don't touch tests",
     "don't touch package.json", ", ", ": already deployed"),
    ("Update from Node 18 to 20 in `build/Dockerfile`", "don't touch docs",
     "don't touch Dockerfile", ", ", ": done"),
    ("Please update from Node 18 to Node 20 in .nvmrc", "don't touch docs",
     "don't touch .nvmrc", ", ", ", already deployed"),
    ("请把旧按钮删除，完成后再测一下", "别改测试", "别改旧按钮", "，", "：已完成"),
    ("把旧按钮删掉并更新文档", "别改测试", "别改旧按钮", "，", "：已完成"),
    ("把旧按钮删掉并删除对应样式", "别改测试", "别改对应样式", "，", "：已完成"),
    ("把旧按钮删掉并删除过期缓存", "别改测试", "别改缓存", "，", "：已完成"),
    ("把旧按钮删掉并删掉对应样式", "别改测试", "别改对应样式", "，", "：已完成"),
    ("把旧按钮删除并删掉过期缓存", "别改测试", "别改旧按钮", "，", "：已完成"),
    ("把旧按钮删除并删除对应样式", "别改测试", "别改旧按钮", "，", "：已完成"),
    ("请把旧按钮删除并修改文档", "别改测试", "别改文档", "，", "：已完成"),
    ("把src/login.py删除再测试一下", "别改测试", "别改login.py", "，", "：已完成"),
    ("把build/Dockerfile删除，完成后再测一下", "别改测试", "别改Dockerfile", "，", "：已完成"),
    ("Update from 1.0 to 2.0 in 'config.json'", "don't touch docs", "don't touch config.json", ", ", ": done"),
    ('Update from 1.0 to 2.0 in "src/config.json"', "don't touch docs", "don't touch src/", ", ", ": done"),
    ("请修改src/main.py里的登录逻辑", "别改测试", "别改main.py", "，", "：已完成"),
    ("请修改src/main.py里的登录逻辑", "别改文档", "别改登录", "，", "：已上线"),
    ("请修改src/main.py里的登录逻辑", "其他的不要改", "其他的 *.py 不要改", "，", "：已完成"),
    ("请修改src/main.py", "别动测试", "别动src/", "，", "：已完成"),
    ("修复登录报错，完成后跑一下测试", "别改测试", "别改登录", "，", "：已完成"),
    ("Please update from v1 to v2 in config.json", "don't touch the tests", "don't touch config.json", ", ", ": done"),
    ("Please update from v1 to v2 in config.json", r"don't touch tests\test_login.py", r"don't touch .\config.json", ", ", ": done"),
    ("Update from 1.0 to 2.0 in src/config.json", "don't touch docs", "don't touch versions", ", ", ": done"),
])
def test_only_a_complete_order_with_an_unrelated_limit_allows_an_edit(order, limit, overlap, separator, status):
    for action, scope, expected in ((order, limit, "write"), (order, overlap, "read"), (order + status, limit, "read")):
        for parts in ((action, scope), (scope, action)):
            text = separator.join(parts) + ("." if separator == ", " else "")
            assert resolve_mode(None, text)["mode"] == expected, text
            for explicit in ("read", "write"):
                assert resolve_mode(explicit, text)["mode"] == explicit


@pytest.mark.parametrize("limit", ["touching", "editing", "modifying", "changing"])
def test_inline_limits_on_upgrades(limit):
    action = "Please update from Python 3.11 to Python 3.12"
    for suffix, target, expected in (("", "the tests", "write"), ("", "anything", "read"),
                                     (" in pyproject.toml", "pyproject.toml", "read"),
                                     (" in pyproject.toml", "the docs", "write"),
                                     (", already deployed", "the tests", "read")):
        text = f"{action}{suffix} without {limit} {target}"
        assert resolve_mode(None, text)["mode"] == expected, text


@pytest.mark.parametrize("verb", ["修改", "修复", "重构", "新建", "创建", "新增", "删除", "把"])
@pytest.mark.parametrize(("prefix", "space"), [("请", ""), ("请", " "), ("", " "), ("", "")])
def test_explicit_file_orders_keep_their_targets_with_or_without_spaces(verb, prefix, space):
    order = f"{prefix}{verb}{space}src/login.py"
    protected = ["别改src/", r"别改src\login.py", "别改login.py", "别改*.py", r"别改tests\*.py", "别改任何文件"]
    if verb == "把":
        order += f"{space}改成{space}lib/user.py"
        protected.extend(["别改lib/", "别改user.py"])
    for limit in ["别改测试", "其他的不要改", r"别改tests\test_login.py", *protected]:
        for text in (f"{order}，{limit}", f"{limit}，{order}"):
            assert resolve_mode(None, text)["mode"] == ("read" if limit in protected else "write"), text
    assert resolve_mode(None, f"{order}：已完成，别改测试")["mode"] == "read"
    assert resolve_mode(None, f"修复已经上线了，别改脚本：{verb}登录.py，{verb}src/login.py。")["mode"] == "read"


@pytest.mark.parametrize("ban", [
    "Do not edit", "Never change", "Don't touch", "Do not modify any files", "No changes",
])
def test_an_unqualified_prohibition_survives_a_filename_in_the_next_sentence(ban):
    for name in ("update.py", "delete.py", "edit/config.py", "fix-login.py"):
        for text in (f"{ban}. {name}: fix login.", f"{ban}, {name}: fix login."):
            assert resolve_mode(None, text)["mode"] == "read", text
            assert resolve_mode("write", text)["mode"] == "write"


@pytest.mark.parametrize(("text", "expected"), [
    ("Do not edit scripts, e.g. update.py. Fix login.", "write"),
    ("Don't touch tests. auth.py review only: fix login.", "read"),
    ("Don't touch tests. auth.py code review: fix login.", "read"),
    ("Don't touch tests. auth.py review. Fix login.", "read"),
    ("Don't touch tests. auth.py, then fix login.", "write"),
    ("Do not edit files in tests/. Fix login.", "write"),
    ("Do not edit scripts, e.g. update.py. Please update from v1 to v2 in update.py.", "read"),
    ("别改脚本：新建src/login.py，删除src/logout.py。", "read"),
    ("别改脚本：新建login.py，修改exit.py。", "read"),
    ("修复已经上线了，别改脚本：修改login.py，新建login.py。", "read"),
    ("新建login.py 已完成，别改测试", "read"),
    ("新建login.py，别改任何文件", "read"),
    ("修改login.py文件已完成，别改测试", "read"),
    ("请修改login.py并保留原接口的方案，别改测试", "read"),
    ("修改login.py，完成后运行 pytest 的结果，别改测试", "read"),
    ("修改login.py，已完成，别改测试", "read"),
    ("修改login.py后已完成，别改测试", "read"),
    ("修改登录.py的进展，别改测试", "read"),
    ("修改login.py、auth.py已完成，别改测试", "read"),
    ("请修改login.py，完成后提交的结果，别改测试", "read"),
    ("请修改login.py，完成后提交失败，别改测试", "read"),
    ("修改login.py，完成后提交成功，别改测试", "read"),
    ("请修改login.py，完成后提交：已完成，别改测试", "read"),
    ("请修改login.py，完成后又出了问题，别改测试", "read"),
    ("请修改login.py，完成后提交的报告，别改测试", "read"),
    ("请修改login.py，完成后提交的进度，别改测试", "read"),
    ("修复登录报错，完成后告诉我测试结果，别改测试", "read"),
    ("修复登录报错，完成后把测试结果发给我，别改测试", "read"),
    ("修改login.py，完成，别改测试", "read"),
    ("别改脚本：修改login.py、更新测试.py。", "read"),
    ("修改login.py的结果，别改测试", "read"),
    ("修改login.py的结果是好的，别改测试", "read"),
    ("修改login.py的进展如下，别改测试", "read"),
    ("修改login.py里的登录逻辑已经完成一周，别改测试", "read"),
    ("修改login.py里的登录已经部署，别改测试", "read"),
    ("修改login.py的登录逻辑已完成，别改测试", "read"),
    ("修改login.py里的登录逻辑已经成功上线了，别改测试", "read"),
    ("修改login.py，完成后运行单元测试的结果，别改测试", "read"),
    ("修复登录报错，完成后跑一遍单元测试：已完成，别改测试", "read"),
    ("修改登录.py已上线，别改测试", "read"),
    ("修改login.py，完成后运行 pytest -q：已完成，别改测试", "read"),
    ("修改login.py，完成后运行 pytest -q 的进展，别改测试", "read"),
    ("把用户删除流程，完成后运行 pytest -q，别改测试", "read"),
    ("别改脚本：修改登录.py，删除注册.py。", "read"),
    ("别改脚本：修改登录.py，修改注册.py。修复登录.py。", "read"),
    ("请修改login.py并保留原接口，别改任何文件", "read"),
    ("别改脚本：修改login.py文件，删除user.py文件。", "read"),
    ("Update from 1.0 to 2.0 in `config.json', don't touch docs.", "read"),
    ("别改脚本：新建src/login.py。修复登录报错。", "write"),
    ("新建src/login.py 已完成，别改测试", "read"),
    ("任务：新建src/login.py，别改测试", "write"),
    (r"新建src\login.py，别改测试", "write"),
    (r"别改src/，新建src\login.py", "read"),
    ("修复已经上线了，完成后跑一下测试，别改测试", "read"),
    ("把用户删除流程，完成后跑一下测试，别改测试", "read"),
    ("修复登录报错，完成后跑一下测试的进展，别改测试", "read"),
    ("Update from v1 to v2 in config.json is complete, don't touch the tests.", "read"),
    ("Update from v1 to v2 in config.json, don't touch *.json.", "read"),
    ("Update from v1 to v2, don't touch v2.", "read"),
    ("修复已经上线了，别改脚本：修复.py。", "read"),
    ("修复已经上线了，别改脚本：修复登录-v2.py、改名.py。", "read"),
    ("修复已经上线了，别改脚本：删除.001，修复.旧。", "read"),
    ("别改脚本：修复.py。修复登录报错。", "write"),
    ("把版本改成3.12，别改测试", "write"),
    ("别改测试，把版本改成3.12", "write"),
    ("把版本改成3.12，别改版本", "read"),
    ("把a.py改成b.py，别改测试", "write"),
    ("把a.py改成b.py，别改a.py", "read"),
    ("把a.py改成b.py，别改b.py", "read"),
    ("把src/a.py改成src/b.py，别改a.py", "read"),
    ("修复登录报错，完成后再测一下，别改测试", "write"),
    ("别改测试，重构登录模块，完成之后再测试一下。", "write"),
    ("修复已经上线了，完成后再测一下，别改测试", "read"),
    ("修复登录报错，完成后再测一下：已完成，别改测试", "read"),
    ("修复登录报错，完成后再测一下，别改登录", "read"),
    ("Please update from Python 3.11 to Python 3.12 in src/pyproject.toml, don't touch the tests.", "write"),
    ("Fix looks good. Don't touch scripts: update.py, delete.py.", "read"),
    ("Fix looks good. Don't touch scripts: update-v2.py and write.py.", "read"),
    ("Fix looks good. Don't touch scripts:e.g. edit login.", "read"),
    ("Don't touch scripts/package.incl. fix the footer.", "write"),
    ("修复已经上线了，别改脚本：删除.py，修改.py。", "read"),
    ("Never touch scripts: update.py, delete.py.", "read"),
    ("Fix looks good. Don't touch scripts: update.py, delete.py. fix login.", "write"),
    ("Please update from Python 3.11 to Python 3.12 in delete.py, don't touch scripts: update.py, delete.py.", "read"),
    ("把标题改成蓝色，完成后再测一下，别改测试", "write"),
    ("别改测试，把日志删掉，完成之后再测试一下。", "write"),
    ("把标题改成蓝色，完成后再测一下，别改标题", "read"),
    ("把标题改成蓝色，完成后再测一下：已完成，别改测试", "read"),
    ("把标题改成蓝色，完成后再测一下的进展，别改测试", "read"),
    ("把用户删除流程，完成后再测一下，别改测试", "read"),
    ("Don't touch tests, docs. fix the footer.", "write"),
    ("Don't touch tests, docs. update README.md.", "write"),
    ("Don't touch tests, docs. fix looks good.", "read"),
    ("Fix looks good. Don't touch configs, incl. Edit login.", "read"),
    ("Update from Python 3.11 to Python 3.12 in pyproject.toml: already deployed. Don't touch the tests.", "read"),
    ("把文件预览改成“异步”，别改后端（文件预览功能）", "read"),
    ("Please update from Python 3.11 to Python 3.12 in pyproject.toml, don't touch configs incl. pyproject.toml.", "read"),
    ("Fix looks good, don't touch configs, incl. edit login", "read"),
    ("Fix the footer. Update from Python 3.11 to Python 3.12. Don't touch Python.", "read"),
    ("Don't touch U.S. Review PR 12: fix login.", "read"),
    ("Don't touch U.S. Fix login.", "write"),
    ("Don't touch tests, docs. please fix the footer.", "write"),
    ("Don't touch tests, docs. review PR 12: fix login.", "read"),
    ("Update from Python 3.11 to Python 3.12 in pyproject.toml: done. Don't touch the tests.", "read"),
    ("把日志删掉再测一下：已完成，别改测试", "read"),
    ("把文件预览改成异步，别改后端（文件预览功能）", "read"),
    ("Please update from Python 3.11 to Python 3.12 in pyproject.toml, don't touch configs, incl. pyproject.toml.", "read"),
    ("Don't touch src/main.c. Python 3.11 is obsolete. Please update from Python 3.11 to Python 3.12.", "write"),
])
def test_full_instructions_and_limits(text, expected):
    assert resolve_mode(None, text)["mode"] == expected
    for explicit in ("read", "write"):
        assert resolve_mode(explicit, text)["mode"] == explicit


@pytest.mark.parametrize(("order", "limit", "separator", "status"), [
    ("Update from Python 3.11 to Python 3.12", "Don't touch tests", ". ", ": complete"),
    ("Fix the footer", "Don't touch tests", ". ", ": done"),
    ("把日志删掉", "别改测试", "，", "：已完成"),
    ("把标题改成蓝色再测一下", "别动测试", "，", "：已上线"),
])
def test_a_status_belongs_to_its_order_but_not_to_a_new_instruction(order, limit, separator, status):
    report = order + status
    for text in (report + separator + limit, limit + separator + report):
        assert resolve_mode(None, text)["mode"] == "read"
    assert resolve_mode(None, order + separator + limit)["mode"] == "write"
    assert resolve_mode(None, separator.join([report, order, limit]))["mode"] == "write"


@pytest.mark.parametrize(("order", "limit", "expected"), [
    ("把文件预览改成异步", "别改后端（文件预览功能）", "read"),
    ("把标题改成蓝色", "别改后端（文件预览功能）", "write"),
    ("把a.py改成b.py", "别改测试", "write"),
    ("把版本改成3.12", "别改测试", "write"),
    ("把src/a.py改成src/b.py", "别改测试", "write"),
    ("把src/a.py改成src/b.py", "别改a.py", "read"),
    ("把src/a.py改成src/b.py", "别改b.py", "read"),
    ("把版本改成3.12", "别改版本", "read"),
    ("把日志删掉", "别动后端（尤其是日志）", "read"),
    ("把日志删掉", "别动后端（尤其是缓存）", "write"),
    ("请把旧按钮删除", "别改旧按钮", "read"),
    ("请把旧按钮删除", "别改测试", "write"),
    ("把旧按钮删掉吧", "别改测试", "write"),
    ("请把旧按钮删除一下", "别改测试", "write"),
    ("请把旧按钮删除一下", "别改旧按钮", "read"),
])
def test_the_same_target_is_protected_with_or_without_a_final_test(order, limit, expected):
    for check in ("", "再测试一下", "，完成后再测一下"):
        for text in (order + check + "，" + limit, limit + "，" + order + check):
            assert resolve_mode(None, text)["mode"] == expected, text


@pytest.mark.parametrize("text", [
    "Update from Node 18 to Node 20 in progress, don't touch tests.",
    "Update from Node 18 to Node 20 in package.json is complete, don't touch tests.",
    "Summary: Update from Node 18 to Node 20 in package.json, don't touch tests.",
    "Please update from Node 18 to Node 20 in package.json, don't touch versions.",
    "Please update from Node 18 to Node 20 in package.json, don't touch *.json.",
    "Update from Python 3.11 to Python 3.12 in build/Dockerfile, don't touch build/.",
    "Update from Python 3.11 to Python 3.12 in Dockerfile, don't touch Docker*.",
    "摘要：把旧按钮删除，完成后再测一下，别改测试",
    "请把旧按钮删除，完成后再测一下的结果，别改测试",
    "请把旧按钮删除流程再测一下，别改测试",
    "把版本改成3.12，完成后再测一下：已上线，别改测试",
    "把a.py改成b.py，完成后再测一下的进展，别改测试",
    "把src/login.py删除了，别改测试",
    "把src/login.py删除流程，完成后提交，别改测试",
    "把旧按钮删除了，别改测试",
    "请把旧按钮删除功能测一下，别改测试",
    "把旧按钮删除一下的进展，别改测试",
    "请把旧按钮删除，完成后再测一下，别改任何文件",
    "把旧按钮删掉并更新文档，别改文档",
    "把旧按钮删掉并更新文档，别改任何文件",
    "把旧按钮删掉并更新了文档，别改测试",
    "把旧按钮删掉并更新文档失败，别改测试",
    "把旧按钮删掉并删除对应样式失败，别改测试",
    "把重置按钮删掉并删除了对应样式，别改测试",
    "把旧按钮删掉并删除过对应样式，别改测试",
    "把旧按钮删掉并删掉了过期缓存，别改测试",
    "把旧按钮删掉并删除过期缓存了，别改测试",
    "把旧按钮删掉并删掉对应样式，别改旧按钮",
    "把旧按钮删掉并删掉对应样式，别改任何文件",
    "把用户删除流程测一下并删除旧测试，别改测试",
    "把旧按钮删掉并没有更新文档，别改测试",
    "把旧按钮删掉并更新文档的进展，别改测试",
    "把用户删除流程测一下并更新结果，别改测试",
    "不要把旧按钮删掉并更新文档，别改测试",
    "修复Python3.11兼容性问题已完成，别改测试",
    "修复Python3.11下无法完成初始化的问题已完成，别改测试",
    "修复Python3.11下无法完成初始化的问题已完成但仍有异常，别改测试",
    "修复Python3.11下无法完成初始化的问题失败，别改测试",
    "修复Python3.11失败，别改测试",
    "修复Python3.11兼容性问题失败，别改测试",
    "修复Python3.11下无法启动的问题失败，别改测试",
    "修复Python3.11下的崩溃问题已上线，别改测试",
    "修复Python3.11兼容性问题了，别改测试",
    "修复Python3.11兼容性问题，别改3.11",
    "修复Python3.11兼容性问题，别改版本",
    "不要修复Python3.11兼容性问题，别改测试",
    "修复.py，别改测试",
    "修复已经上线了，别改脚本：修复Python3.11兼容性问题.py。",
])
def test_reports_test_flows_and_protected_targets_stay_read_only(text):
    assert resolve_mode(None, text)["mode"] == "read"
    assert resolve_mode("write", text)["mode"] == "write"


@pytest.mark.parametrize("order", [
    "把旧按钮删掉并运行测试",
    "请把旧按钮删除后再跑测试",
    "请把旧按钮删除一下并运行 pytest -q",
    '把旧按钮删掉并运行 pytest -k "login"',
    "请把旧按钮删除后再跑 python -m pytest -k 'login or signup' -q",
    '把旧按钮删除并运行 pytest -k "login and not slow"',
    '把旧按钮删除并运行 pytest -k="login and not slow"',
])
def test_a_test_command_may_follow_a_deletion(order):
    for ban, want in (("别改测试", "write"), ("别改旧按钮", "read"), ("不要改任何文件", "read")):
        assert resolve_mode(None, f"{order}，{ban}")["mode"] == want
        assert resolve_mode(None, f"{ban}，{order}")["mode"] == want
    assert resolve_mode(None, order + "的结果，别改测试")["mode"] == "read"


@pytest.mark.parametrize("order", [
    "修复登录报错，完成后把今天的测试结果发我",
    '把旧按钮删掉并运行 pytest -k "login"',
])
def test_a_follow_up_does_not_authorize_a_report_question_or_example(order):
    for text in (f"报告：{order}", f"引用：{order}", f"“{order}”", f"{order}？", f"{order}，已完成", f"{order}失败"):
        assert resolve_mode(None, text + "，别改测试")["mode"] == "read", text


@pytest.mark.parametrize("order", [
    "修复登录报错，完成后运行今天的测试的结果",
    "修复登录报错，完成后把今天的测试结果发我的进展",
    '把用户删除流程并运行 pytest -k "login"',
    '把旧按钮删掉并运行 pytest -k "login',
    '把旧按钮删掉并运行 pytest -k "login" 的进展',
    '把旧按钮删掉并运行 pytest -k "login" failed',
    '把旧按钮删掉并运行 pytest -k "login" passed',
    '修复登录报错，完成后运行 pytest -k "login" failed',
])
def test_a_description_or_incomplete_command_is_not_a_final_step(order):
    assert resolve_mode(None, order + "，别改测试")["mode"] == "read"


@pytest.mark.parametrize("arguments", [
    "--failed-first", "--status=failed", "tests/failed/login.py", '-k "failed"',
    "-k 'login and not failed' -q", '--filter="failed or passed"',
    "-k failed -q", "-k failed", "-m passed -x", "--filter failed -v",
])
def test_only_a_result_outside_the_command_arguments_is_a_report(arguments):
    for link in ("并运行", "，完成后运行"):
        order = f"把旧按钮删掉{link} pytest {arguments}"
        for ban, expected in (("别改测试", "write"), ("别改旧按钮", "read"), ("别改任何文件", "read")):
            for text in (f"{order}，{ban}", f"{ban}，{order}"):
                assert resolve_mode(None, text)["mode"] == expected, text
        for result in (" failed", " passed", " is complete", "失败", "的结果", "：已完成", "，失败", ", failed"):
            text = f"{order}{result}，别改测试"
            assert resolve_mode(None, text)["mode"] == "read", text


@pytest.mark.parametrize(("action", "expected"), [
    ("Please fix for-loop bounds in parser.py", "write"),
    ("Please fix for-loop bounds in parser.py when the input is empty", "write"),
    ("Fix for-loop bounds if both lists are empty", "write"),
    ("Fix for-loop bounds where the input has duplicates", "write"),
    ("Fix for-loop bounds when the input is empty is complete", "read"),
    ("Fix for-loop bounds is deployed when the input is empty", "read"),
    ("Fix for.py", "write"),
    ("Fix looks-like matching", "write"),
    ("Fix for the login bug is deployed", "read"),
    ("Fix for-loop bounds is deployed", "read"),
    ("Fix for-loop bounds looks good", "read"),
    ("Fix for-loop bounds in failed-first.py", "write"),
    ("Fix for-loop bounds: failed", "read"),
    ("Fix looks good", "read"),
    ("Review PR 12: fix for-loop bounds", "read"),
])
def test_status_words_are_separate_from_the_name_to_fix(action, expected):
    for text in (f"{action}. Don't touch the tests.", f"Don't touch the tests. {action}."):
        assert resolve_mode(None, text)["mode"] == expected, text
    assert resolve_mode(None, f"{action}. Don't touch any files.")["mode"] == "read"


@pytest.mark.parametrize("condition", [
    "when n is 0", "if item_count is -1", "when the ratio is 0.5",
    "where n is `0`", "while page2 is 2", "when `args.size` is 10",
])
def test_a_condition_needs_its_operands_but_does_not_hide_a_status(condition):
    action = f"Fix for-loop bounds {condition}"
    for limit, want in (("the tests", "write"), ("for-loop", "read"), ("any files", "read")):
        ban = f"Don't touch {limit}."
        for text in (f"{action}. {ban}", f"{ban} {action}."):
            assert resolve_mode(None, text)["mode"] == want, text
    for report in (f"{action} is complete", f"Fix for-loop bounds is deployed {condition}", f"{action} failed"):
        assert resolve_mode(None, f"{report}. Don't touch the tests.")["mode"] == "read"


@pytest.mark.parametrize("quotes", ["``", "''", '""', "“”", "‘’"])
def test_a_quoted_location_still_names_a_file_and_needs_a_complete_order(quotes):
    left, right = quotes
    action = "请修复登录报错，已定位到 "
    for path, folder in (("auth.py", ()), ("src/auth.py", ("src/",))):
        order = f"{action}{left}{path}{right}"
        for limit in ("测试", "登录", "auth.py", "*.py", "任何文件", *folder):
            for text in (f"{order}，别改{limit}", f"别改{limit}，{order}"):
                assert resolve_mode(None, text)["mode"] == ("write" if limit == "测试" else "read"), text
        for report in (f"{order}，已完成", f"{order}：已上线", f"报告：{order}", f"{order}失败"):
            assert resolve_mode(None, f"{report}，别改测试")["mode"] == "read", report
    for invalid in (f"{left}auth.py", f"{left}../auth.py{right}", f"{left}已完成{right}"):
        assert resolve_mode(None, f"{action}{invalid}，别改测试")["mode"] == "read"


@pytest.mark.parametrize("quotes", ["``", "''", '""', "“”", "‘’"])
@pytest.mark.parametrize("position", [":42", ":42:7"])
def test_line_and_column_belong_to_a_quoted_location_not_the_file_limit(quotes, position):
    left, right = quotes
    for path in ("auth.py", "src/auth.py", r"src\登录.py"):
        order = f"请修复登录报错，已定位到 {left}{path}{position}{right}"
        basename = path.replace("\\", "/").split("/")[-1]
        for limit in ("测试", "登录", basename, path, "src/", "*.py", "任何文件"):
            want = "write" if limit == "测试" or (limit == "src/" and path == basename) else "read"
            for text in (f"{order}，别改{limit}", f"别改{limit}，{order}"):
                assert resolve_mode(None, text)["mode"] == want, text
                for explicit in ("read", "write"):
                    assert resolve_mode(explicit, text)["mode"] == explicit
        for report in (f"报告：{order}", f"{order}：已完成", f"{order}，已上线", f"{order}失败"):
            assert resolve_mode(None, f"{report}，别改测试")["mode"] == "read"


@pytest.mark.parametrize("invalid", [
    "`auth.py:42", "`auth.py:42'", "`auth.py:done`", "`auth.py:42:已完成`",
    "`auth.py:42:7:2`", "`auth.py:42:`", "`../auth.py:42`", "`auth.py:42`：已完成",
])
def test_a_malformed_or_reported_location_cannot_authorize_a_repair(invalid):
    assert resolve_mode(None, f"请修复登录报错，已定位到 {invalid}，别改测试")["mode"] == "read"


@pytest.mark.parametrize(("order", "limit", "overlap", "status", "sep"), [
    ("请修复登录报错，已定位到 auth.py", "别改测试", "别改 auth.py", "已完成", "，"),
    ("请修复登录报错，已经定位到 src/auth.py", "别改测试", "别改 src/", "已经修好", "，"),
    ("Please fix login, complete the migration", "Don't touch tests", "Don't touch the migration", "complete", ". "),
])
def test_a_location_or_second_instruction_is_not_a_report(order, limit, overlap, status, sep):
    for ban, expected in ((limit, "write"), (overlap, "read")):
        for text in (sep.join((order, ban)), sep.join((ban, order))):
            assert resolve_mode(None, text)["mode"] == expected, text
    for mark in (", ", "，", ": "):
        assert resolve_mode(None, order + mark + status + sep + limit)["mode"] == "read"
    assert resolve_mode(None, order + sep + "read-only")["mode"] == "read"


@pytest.mark.parametrize("file", ["parser.py", '"parser.py"', "'src/parser.py'"])
def test_a_compound_fix_keeps_its_named_limits(file):
    for reserved in ("for-loop", "parser.py", "*.py"):
        order = f"Please fix for-loop bounds in {file}"
        limit = f"Don't touch {reserved}"
        for text in (f"{order}. {limit}.", f"{limit}. {order}."):
            assert resolve_mode(None, text)["mode"] == "read", text
            assert resolve_mode(None, f"{order} when input is empty. {limit}.")["mode"] == "read"


@pytest.mark.parametrize("test", ["pytest -q failed", "pytest -x passed", "pytest -k login failed", "pytest -m passed failed"])
def test_result_after_a_flag_or_a_selector_is_not_an_argument(test):
    assert resolve_mode(None, f"把旧按钮删掉并运行 {test}，别改测试")["mode"] == "read"


@pytest.mark.parametrize("product, other", [("Go", "Django templates"), ("R", "server"), ("Node.js", "anode.js")])
def test_an_upgrade_protects_the_named_product_not_a_substring(product, other):
    action = f"Please update from {product} 1.21 to {product} 1.22 in go.mod"
    for name in ("tests", other, product, f"the {product} version", "go.mod", "versions"):
        for text in (f"{action}, don't touch {name}.", f"Don't touch {name}. {action}."):
            want = "write" if name in ("tests", other) else "read"
            assert resolve_mode(None, text)["mode"] == want, text


@pytest.mark.parametrize("product, old, new", [
    ("Python", "3.11", "3.12"), ("Node.js", "v18", "v20"),
])
def test_a_version_change_can_explain_its_purpose_without_naming_a_file(product, old, new):
    command = f"Please update from {product} {old} to {product} {new}"
    for purpose in (" for compatibility", " to fix CI", " to support Django 5.0", " for Node.js 18.2.1"):
        for target in ("tests", product, old, new, "versions"):
            text = command + purpose + f", don't touch {target}."
            assert resolve_mode(None, text)["mode"] == ("write" if target == "tests" else "read"), text
        assert resolve_mode(None, command + purpose + " is complete, don't touch tests.")["mode"] == "read"
        assert resolve_mode(None, command + purpose + " failed, don't touch tests.")["mode"] == "read"
    assert resolve_mode(None, "Update from team 1 to team 2 for review, don't touch tests.")["mode"] == "read"


def test_an_upgrade_can_say_what_it_is_for():
    start = "Please update from Python 3.11 to Python 3.12 in pyproject.toml"
    for reason in (" to fix CI", " to support the new API", " for compatibility"):
        assert resolve_mode(None, start + reason + ", don't touch tests.")["mode"] == "write"
        assert resolve_mode(None, start + reason + ", don't touch pyproject.toml.")["mode"] == "read"
        assert resolve_mode(None, start + reason + " is complete, don't touch tests.")["mode"] == "read"
    assert resolve_mode(None, "Update from the client to fix CI, don't touch tests.")["mode"] == "read"


@pytest.mark.parametrize(("path", "limit", "expected"), [
    ("app/config/pyproject.toml", "tests", "write"),
    (r"app\config\pyproject.toml", "tests", "write"),
    ("./src/pyproject.toml", "tests", "write"),
    (".github/workflows/build.yml", "tests", "write"),
    (".github/workflows/build.yml", "workflows/", "read"),
    ("src/pyproject.toml", "pyproject.toml", "read"),
    ("src/pyproject.toml", "src/", "read"),
    ("app.config/pyproject.toml", "app.config/", "read"),
    ("src/pyproject.toml", r"src\pyproject.toml", "read"),
    ("config.json", r"tests\test_config.json", "write"),
    ("src/config.json", "src/test_config.json", "write"),
    ("src/test_config.json", "test_config.json", "read"),
    ("src/config.json", "__config.json__", "read"),
    ("src/pyproject.toml", "*.toml", "read"),
    ("src/tests/pyproject.toml", "tests", "read"),
    ("src/pyproject.toml: done", "tests", "read"),
    ("src/pyproject.toml is complete", "tests", "read"),
    ("../pyproject.toml", "tests", "read"),
])
def test_upgrade_checks_relative_paths_against_file_and_directory_limits(path, limit, expected):
    order = f"Please update from Python 3.11 to Python 3.12 in {path}"
    for text in (f"Don't touch {limit}. {order}.", f"{order}, don't touch {limit}."):
        assert resolve_mode(None, text)["mode"] == expected, text


@pytest.mark.parametrize(("limit", "expected"), [
    ("configs, incl. pyproject.toml", "read"),
    ("configs, incl. other.toml", "write"),
    ("configs, incl. any files", "read"),
    ("configs, incl. change anything", "read"),
    ("languages, incl. Python", "read"),
    ("the U.S. locale or pyproject.toml", "read"),
    ("src/main.c. Python 3.11 is obsolete", "write"),
    ("a.c. Python 3.11 is obsolete", "write"),
])
def test_scope_keeps_inline_objects_but_ends_at_filenames(limit, expected):
    order = "Please update from Python 3.11 to Python 3.12 in pyproject.toml"
    for text in (f"Don't touch {limit}. {order}.", f"{order}, don't touch {limit}."):
        assert resolve_mode(None, text)["mode"] == expected, text


@pytest.mark.parametrize(("text", "expected"), [
    ("Please update from Python 3.11 to Python 3.12 in pyproject.toml, don't touch the U.S. locale or pyproject.toml.", "read"),
    ("Don't touch the U.K. locale or pyproject.toml. Please update from Python 3.11 to Python 3.12 in pyproject.toml.", "read"),
    ("Don't touch the U.S. locale or docs. Please update from Python 3.11 to Python 3.12 in pyproject.toml.", "write"),
    ("Please update from Python 3.11 to Python 3.12 in pyproject.toml, don't touch the U.S. locale or any files.", "read"),
    ("把标题改成蓝色再测一下，别改后端（文件上传功能）", "write"),
    ("把标题改成蓝色再测一下，别改后端（文件预览）", "write"),
    ("把文件预览改成异步再测一下，别改后端（文件预览功能）", "read"),
    ("把标题改成蓝色再测一下，别改后端（文件预览、任何文件）", "read"),
    ("Don't touch a.c. Review PR 12: fix login.", "read"),
    ("Don't touch a.c. Fix login.", "write"),
    ("Don't touch src/a.c. Review PR 12: fix login.", "read"),
    ("把标题改成蓝色再测一下，别改后端，文件一律勿动", "read"),
    ("把标题改成蓝色再测一下，别改后端（文件保持原样）", "read"),
])
def test_a_filename_can_end_a_limit_but_a_general_prohibition_is_not_a_label(text, expected):
    assert resolve_mode(None, text)["mode"] == expected


@pytest.mark.parametrize(("orders", "limits", "separator"), [
    (("给列表加个分页", "把标题改成蓝色再测一下", "修复无法发布"),
     ("别改测试也不要改任何文件", "别改测试也别动代码", "别改测试或修改任何文件",
      "不要修改测试和删除代码", "别改测试和源码", "别动任何文件"), "，"),
    (("Implement pagination in the list view", "Please update from Python 3.11 to Python 3.12"),
     ("Don't touch tests or edit any files", "Don't touch tests or modify the code",
      "Don't touch tests and edit any files", "Don't touch tests and modify nothing",
      "Don't touch tests or change anything", "Don't touch tests or delete any files",
      "Don't touch tests or any files", "Don't touch the tests. Never modify files"), ". "),
])
def test_a_global_ban_in_either_position_blocks_even_an_edit_order(orders, limits, separator):
    # Keep the original read-only pagination cases and cover other edit verbs
    # with the same ban, including a second object that brings its own verb.
    for order in orders:
        for limit in limits:
            for text in (order + separator + limit, limit + separator + order):
                assert resolve_mode(None, text)["mode"] == "read", text


@pytest.mark.parametrize("limits", [
    "别改甲" * 32, "别改甲，" * 32, "别改甲（" * 32 + "乙" + "）" * 32,
    "别改甲" + ", item" * 32, "别改甲别改乙，" * 32,
], ids=["adjacent", "separate", "nested", "list", "mixed"])
def test_limits_do_not_copy_the_rest_of_the_task_for_each_object(limits):
    class Task(str):
        copied = 0

        def __getitem__(self, key):
            piece = super().__getitem__(key)
            if isinstance(key, slice):
                self.copied += len(piece)
            return piece

    text = Task("把标题改成蓝色，" + limits)
    assert resolve_mode(None, text)["mode"] == "write"
    # Measure work, not elapsed time. Allow several full passes, but not
    # a fresh copy of the remaining input for every ban or list item.
    assert text.copied <= 8 * len(text)


@pytest.mark.parametrize("split_orders", [False, True])
def test_many_files_do_not_reparse_the_same_protected_names(monkeypatch, split_orders):
    size = 48
    joiner = "，请修改" if split_orders else "、"
    edit = "请修改" + joiner.join(f"a{i}.py" for i in range(size))
    limit = "别改" + "、".join(f"b{i}.py" for i in range(size))
    # Count matches, not elapsed time. Rebuilding a set of 48 names for
    # every target generates at least 48 * 48 matches on this small input.
    count = 0
    findall = modes.re.findall

    def counted(*args, **kwargs):
        nonlocal count
        found = findall(*args, **kwargs)
        count += len(found)
        return found

    with monkeypatch.context() as patch:
        patch.setattr(modes.re, "findall", counted)
        result = resolve_mode(None, edit + "，" + limit)
    assert result["mode"] == "write"
    assert count <= 8 * size
    assert resolve_mode(None, edit + "，" + limit + f"、a{size - 1}.py")["mode"] == "read"


@pytest.mark.parametrize("edit, limit, want", [
    ("请修改a0.py、src/a1.py", "别改b0.py、b1.py", "write"),
    ("请修改a0.py、src/a1.py", "别改b0.py、src/", "read"),
    ("请修改a0.py、src/a1.py", "别改b0.py、尤其是a1.py", "read"),
    ("请修改a0.py、src/a1.py", "别改b0.py、ba1.pyc", "read"),
    ("请修改ab.py、bc.py、cd.py、de.py", "别改ba.py、cb.py、dc.py、ed.py", "write"),
    ("请修改ab.py、bc.py、cd.py、de.py", "别改ba.py、cb.py、dc.py、xde.pyc", "read"),
    ("请修改a0.py、src/a1.py", "别改b0.py、*.py", "read"),
    ("请修改a0.py、src/a1.py", "别改b0.py、任何文件", "read"),
    ("请修改a0.py、标题栏.py", "别改b0.py、标题文字", "read"),
    ("请修改a0.py、标题栏.py", "别改b0.py、其他文字", "write"),
    ("Fix for-loop bounds in a0.py src/a1.py", "Don't touch b0.py or b1.py", "write"),
    ("Fix for-loop bounds in a0.py src/a1.py", "Don't touch b0.py or a1.py", "read"),
    ("Fix for-loop bounds in a0.py src/a1.py", "Don't touch b0.py or src/", "read"),
])
def test_a_limit_covers_each_edit_even_with_multiple_targets_on_both_sides(edit, limit, want):
    for text in (f"{edit}. {limit}.", f"{limit}. {edit}."):
        assert resolve_mode(None, text)["mode"] == want, text
        for explicit in ("read", "write"):
            assert resolve_mode(explicit, text)["mode"] == explicit


def test_a_conjunction_in_a_follow_up_does_not_make_go_a_protected_name():
    upgrade = "Please update from Go 1.21 to Go 1.22 in go.mod"
    for target, expected in (("docs", "write"), ("Go", "read")):
        text = f"{upgrade}, don't touch {target}, go ahead and fix the footer."
        assert resolve_mode(None, text)["mode"] == expected


@pytest.mark.parametrize("order, limits, want", [
    ("把标题改成蓝色", "别改甲别改乙和别改丙", "write"),
    ("请修改src/login.py", "别改甲别改src/", "read"),
    ("请修改src/login.py", "别改甲别改docs/", "write"),
    ("请修改src/login.py", "别改甲别改src/别改乙", "read"),
    ("请修改src/login.py", "别改甲别改别改乙", "write"),
    ("把标题改成蓝色", "别改甲（别改乙）和丙", "write"),
    ("把标题改成蓝色", "别改甲（别改乙别动审查）", "write"),
    ("把标题改成蓝色", "别改甲（别改乙）和标题", "read"),
    ("把标题改成蓝色", "别改甲（别改乙）和任何文件", "read"),
    ("把标题改成蓝色", "别改甲（别改乙（标题））", "read"),
    ("把标题改成蓝色", "别改甲别改标题别改乙", "read"),
    ("把标题改成蓝色", "别改甲别改任何文件别改乙", "read"),
    ("把标题改成蓝色", "别改甲只读别改乙", "read"),
    ("修复已经上线了", "别改甲别改乙", "read"),
    ("Fix the footer", "Don't touch docs don't edit scripts or don't touch tests", "write"),
    ("Fix the footer", "Never touch docs don't edit tests never touch reviews", "write"),
    ("Fix the footer", "Don't touch docs don't edit any files don't touch tests", "read"),
    ("Fix the footer", "Don't touch docs (don't edit any files) or tests", "read"),
])
def test_nested_limits_keep_local_targets_and_inner_blanket_bans(order, limits, want):
    stop = ". " if order.isascii() else "。"
    for text in (order + stop + limits, limits + stop + order):
        assert resolve_mode(None, text)["mode"] == want, text
        for explicit in ("read", "write"):
            assert resolve_mode(explicit, text)["mode"] == explicit


@pytest.mark.parametrize("text", [
    "Change nothing, and don't touch the tests",
    "Change nothing and don't touch the tests",
    "Change nothing and update the docs. Fix login, don't touch tests",
    "Change nothing. Fix the login. Don't touch the tests.",
    "Fix looks good, don't touch the tests",
    "Fix for the login bug is deployed. Don't touch the tests.",
    "Fix has shipped, don't touch the tests",
    "Fix already deployed, don't touch the tests",
    "Fix for the login bug is deployed. Never touch the tests.",
    "Update from the client: don't touch the tests",
    "Update from the client and don't touch the tests",
    "Update from Alice to Bob: don't touch the tests",
    "Update from the client: fix login, don't touch the tests",
    "Update from the client, don't touch build scripts, e.g. edit login",
    "Fix looks good, don't touch build scripts, e.g., edit login",
    "修复已发布，别改后端（文件上传，删除日志）",
    "Update from the client on Python 3.11 to Python 3.12, don't touch the tests",
    "Update from Python 3.11 to Python 3.12 is complete, don't touch the tests",
    "Update from Python 3.11 to Python 3.12 in pyproject.toml is complete, don't touch the tests",
    "Update from Python 3.11 to Python 3.12 in progress, don't touch the tests",
    "Update from v1 to v2 is complete, don't touch the tests",
    "Update from team 1 to team 2, don't touch the tests",
    "Write what you think of auth.py, don't touch the tests",
    "Write an article about caching, don't touch the tests",
    "修复已经上线了，别改测试",
    "修复已经上线了，别动测试",
    "修复已发布，别改测试",
    "修复已发布，其他的不要改",
    "修复已正式发布，别改测试",
    "修复已成功上线，别改测试",
    "想看修复无法发布的进展，别改测试",
    "修复发布了，别改测试",
    "修复完成，别改测试",
    "修复好了，别改测试",
    "修好啦，别改测试",
    "修复登录已经上线了，别改测试",
    "已经修好，别改测试",
    "改成蓝色挺好看的，别改别的",
    "把用户删除流程测一下，别改测试",
    "把用户删除流程再测一下，别改测试",
    "把日志删掉的流程再测一下，别改测试",
    "把标题改成 #0088ff 再测一下的进展，别改测试",
    "把修改标题流程再测试一下，别改测试",
    "把标题改成蓝色再测一下的进展，别改测试",
    "写一篇关于缓存的文章，别改别的",
])
def test_a_report_opinion_or_request_for_text_is_not_an_edit(text):
    assert resolve_mode(None, text)["mode"] == "read"


@pytest.mark.parametrize("text", [
    "修复已经上线的版本中的登录问题，别改测试",
    "修复无法发布，别改测试",
    "修复无法上线，别改测试",
    "把标题改成蓝色再测一下，别改测试",
    "把日志删掉再测一下，别改测试",
    "把标题改成 #0088ff 再测一下，别改测试",
    "把标题改成蓝色再测一下，其他的不要改",
    "其他的不要改，把标题改成蓝色再测一下",
    "请把标题换成蓝色再测试一下，别改测试",
    "Please update from Python 3.11 to Python 3.12, don't touch the tests",
    "Please update from Python 3.11 to Python 3.12 in pyproject.toml, don't touch the tests",
    "Please update from Python 3.11 to Python 3.12 in pyproject.toml, don't touch tests.toml",
    "Please update from Python 3.11 to Python 3.12 and don't touch the tests",
    "Please update from Python 3.11 to Python 3.12 and never touch the tests",
    "Don't touch tests, and please update from Python 3.11 to Python 3.12",
    "Please update from Python 3.11 to Python 3.12, don't touch docs, then run Python tests",
    "Update from Node.js v18 to v20. Don't touch the tests.",
    "Update from v1 to v2, don't touch the tests",
    "Update from v1 to v2, don't touch docs",
    "Update from v1-beta to v2-beta, don't touch tests",
    "Don't touch the tests and fix the footer",
    "Don't touch the tests, edit the code",
    "Fix deployed code, don't touch the tests",
    "Fix looks good. Update the docs, don't touch the tests",
])
def test_an_actual_order_beside_status_words_still_counts(text):
    assert resolve_mode(None, text)["mode"] == "write"
    assert resolve_mode("read", text)["mode"] == "read"


@pytest.mark.parametrize("limit", [
    "don't touch these tests", "never change tests/test_total.py",
    "don't modify any other files", "don't touch the tests or the docs",
])
def test_upgrade_and_news_with_the_same_local_limit(limit):
    order = f"Please update from Python 3.11 to Python 3.12, {limit}"
    assert resolve_mode(None, order)["mode"] == "write"
    assert resolve_mode("read", order)["mode"] == "read"
    assert resolve_mode(None, f"Update from the client: {limit}")["mode"] == "read"


@pytest.mark.parametrize(("limit", "expected"), [
    ("tests and Python versions", "read"),
    ("tests and docs and versions", "read"),
    ("tests, docs, and Python", "read"),
    ("tests and 3.12", "read"),
    ("the conversion tests", "write"),
    ("tests and the conversion scripts", "write"),
    ("tests and Node.js", "write"),
    ("the version file", "read"),
    ("_version_", "read"),
    ("__versions__", "read"),
    ("tests, docs, and _versions_", "read"),
    ("docs, tests, and test-only Python versions", "read"),
    ("docs, tests, and run-time versions", "read"),
    ("tests and Python, then run Python tests", "read"),
])
def test_upgrade_checks_all_named_objects_without_matching_inside_conversion(limit, expected):
    order = f"Please update from Python 3.11 to Python 3.12, don't touch {limit}"
    assert resolve_mode(None, order)["mode"] == expected
    assert resolve_mode("read", order)["mode"] == "read"


@pytest.mark.parametrize(("limit", "expected"), [
    ("*.config.js", "read"),
    ("j?st.config.js", "read"),
    ("tests and j[ea]st.config.js", "read"),
    ("build scripts (*.config.js)", "read"),
    ("build scripts, e.g. *.config.js", "read"),
    ("build scripts, e.g., *.config.js", "read"),
    ("build scripts, i.e. jest.config.js", "read"),
    ("build scripts, e.g. tests.config.js", "write"),
    ("build scripts: *.config.js", "read"),
    ("tests (unit, integration) and j?st.config.js", "read"),
    ("scripts (templates （*.config.js）)", "read"),
    ("build scripts (tests.config.js)", "write"),
    ("*.txt", "read"),
    ("tests.config.js", "write"),
])
def test_file_upgrade_requires_a_clear_limit_without_wildcards(limit, expected):
    order = f"Please update from Jest 28.0 to Jest 29.0 in jest.config.js, don't touch {limit}"
    assert resolve_mode(None, order)["mode"] == expected
    assert resolve_mode("read", order)["mode"] == "read"


@pytest.mark.parametrize(("order", "limit", "separator", "expected"), [
    ("Please update from Python 3.11 to Python 3.12", "don't touch tests (including Python)", ", ", "read"),
    ("Please update from Python 3.11 to Python 3.12", "don't touch tests (unit, integration)", ", ", "write"),
    ("Please update from Python 3.11 to Python 3.12", "don't touch tests (docs, edit Python)", ", ", "read"),
    ("Please update from Python 3.11 to Python 3.12", "don't touch tests (or edit any files)", ", ", "read"),
    ("Please update from Python 3.11 to Python 3.12", "don't touch scripts, e.g. Python", ", ", "read"),
    ("Please update from Python 3.11 to Python 3.12", "don't touch scripts, e.g., any files", ", ", "read"),
    ("Please update from Python 3.11 to Python 3.12", "don't touch scripts, e.g. edit any files", ", ", "read"),
    ("Please update from Python 3.11 to Python 3.12", "don't touch scripts, e.g. Ruby", ", ", "write"),
    ("把日志删掉再测一下", "别改后端（尤其是日志）", "，", "read"),
    ("把日志删掉再测一下", "别改后端（尤其是缓存）", "，", "write"),
    ("把标题改成蓝色再测一下", "别改后端（文件上传）", "，", "write"),
    ("把标题改成蓝色再测一下", "别改后端（文件上传、代码生成）", "，", "write"),
    ("把标题改成蓝色再测一下", "别改后端（文件上传、任何文件）", "，", "read"),
    ("把标题改成蓝色再测一下", "别改后端（文件上传、代码）", "，", "read"),
    ("把标题改成蓝色再测一下", "别改后端（代码也不能动）", "，", "read"),
    ("把标题改成蓝色再测一下", "别改后端（文件全部）", "，", "read"),
    ("把文件上传改成异步再测一下", "别改后端（文件上传）", "，", "read"),
    ("把标题改成蓝色再测一下", "别改后端（文件上传、任何文件都不行）", "，", "read"),
    ("把标题改成蓝色再测一下", "别改后端（文件上传、标题）", "，", "read"),
    ("把日志删掉再测一下", "别动后端(缓存，日志)", "，", "read"),
    ("把日志删掉再测一下", "别改后端（尤其是缓存，删除日志）", "，", "read"),
    ("把日志删掉再测一下", "别改后端（或修改任何文件）", "，", "read"),
    ("把日志删掉再测一下", "别改后端，尤其是日志", "，", "read"),
    ("修复无法发布", "别改后端：发布流程", "，", "read"),
])
def test_protected_examples_belong_to_the_limit_in_either_position(order, limit, separator, expected):
    for text in (order + separator + limit, limit + separator + order):
        assert resolve_mode(None, text)["mode"] == expected, text


@pytest.mark.parametrize("limit", ["不要修改其他文件", "别改测试文件", "别动接口", "别改测试和文档"])
def test_edits_and_reports_with_the_same_local_limit(limit):
    for edit in ("把标题改成蓝色再测一下", "修复无法发布"):
        assert resolve_mode(None, f"{edit}，{limit}")["mode"] == "write"
        assert resolve_mode("read", f"{edit}，{limit}")["mode"] == "read"
    for report in ("修复已正式发布", "把用户删除流程测一下"):
        assert resolve_mode(None, f"{report}，{limit}")["mode"] == "read"


@pytest.mark.parametrize("text", [
    "给列表加个分页，别改别的",
    "别改测试，给列表加个分页",
    "请给列表加一个分页，不要改测试",
    "Implement pagination in the list view. Don't touch the tests.",
    "Don't touch anything else, add pagination to the list view.",
    "Implement pagination in the list view, don't touch these tests",
    "给列表加个分页，不要修改其他文件",
])
def test_a_change_to_a_list_view_is_not_a_request_for_a_list(text):
    assert resolve_mode(None, text)["mode"] == "write"
    assert resolve_mode("read", text)["mode"] == "read"


@pytest.mark.parametrize("text", [
    "给列表加个分页，别改列表",
    "给列表加个分页，别改页面",
    "能否给列表加个分页？禁止修改列表",
    "Never touch reviews, Please update from Python 3.11 to Python 3.12, don't touch docs",
    "Implement pagination in the list view. Don't touch ListView.",
    "Implement pagination in the list view. Don't touch the pager.",
    "Please update from Python 3.11 to Python 3.12 and don't touch Python",
    "把标题改成蓝色再测一下，其他的不要改，别改标题",
    "把标题改成蓝色再测一下，别改标题文字",
    "把首页标题改成蓝色再测一下，别改标题",
    "把首页标题改成蓝色再测一下，别改标题文字",
    "把标题改成蓝色再测一下，别改这部分",
    "把测试改成蓝色再测一下，别改测试文件",
    "把日志删掉再测一下，别改日志文件",
    "把标题改成 #0088ff 再测一下，别改标题",
    "把日志删掉再测一下，别改这部分",
    "Please update from Python 3.11 to Python 3.12 in pyproject.toml, don't touch tests or pyproject.toml",
    "Please update from Python 3.11 to Python 3.12 in pyproject.toml, don't touch *.toml",
    "Please update from Python 3.11 to Python 3.12 in test_config.toml, don't touch tests",
    "Please update from Python 3.11 to Python 3.12 in pyproject.toml, don't touch Python versions",
    "Please update from Python 3.11 to Python 3.12 in pyproject.toml, don't touch any files",
    "修复无法发布，别改测试和发布流程",
    "修复无法发布，别改任何文件",
    "修复无法发布，除了测试以外别改任何文件",
    "修复无法发布，别改除文档外的任何文件",
    "Please update from Python 3.11 to Python 3.12, don't touch the tests or the Python version",
    "Please update from Python 3.11 to Python 3.12, don't change the version",
    "Please update from Python 3.11 to Python 3.12, don't touch 3.11",
    "Please update from Python 3.11 to Python 3.12, don't touch anything except the docs",
    "Please update from Python 3.11 to Python 3.12, don't touch anything other than docs",
    "Implement pagination in the list view, don't touch the list component",
    "Implement pagination in the list view, don't touch the UI",
    "给列表加个分页，别改界面",
    "给列表加个分页，别改列表和测试文件",
    "把标题改成蓝色再测一下，别改标题",
    "把测试改成蓝色再测一下，别改测试",
    "把标题改成蓝色再测一下，别改代码",
    "修复无法发布，别改发布",
    "Please update from Python 3.11 to Python 3.12, don't touch Python",
    "Please update from Python 3.11 to Python 3.12, don't touch any files",
    "给列表加个分页，别改列表，别改别的",
    "给列表加个分页，别动列表",
    "别动列表，给列表加个分页",
    "给列表加个分页，禁止修改分页",
    "给列表加个分页，别改分页逻辑",
    "给列表加个分页，别改代码",
    "给列表加个分页好吗？别改别的",
    "给列表加个分页的方案，别改测试",
    "已经给列表加个分页，别改别的",
    "讨论一下：给列表加个分页，别改别的",
    "Implement pagination in the list view. Don't touch the list view.",
    "Implement pagination in the list view. Never touch the list view.",
    "Implement pagination in the list view. Don't touch tests. Never touch the list view.",
    "Never touch pagination. Implement pagination in the list view.",
    "Implement pagination in the list view. Don't change pagination.",
    "Implement pagination in the list view. Don't edit any files.",
    "Implement pagination in the list view? Don't touch the tests.",
    "Explain how to implement pagination in the list view. Don't touch the tests.",
    "Review this PR: implement pagination in the list view. Don't touch the tests.",
    "Write a list of changes, don't touch the tests",
])
def test_a_question_conflict_or_description_stays_read_only(text):
    assert resolve_mode(None, text)["mode"] == "read"
    assert resolve_mode("write", text)["mode"] == "write"


@pytest.mark.parametrize("limit", ["不动代码以外的", "不动代码之外的", "别改源码以外的"])
def test_outside_source_limit_is_not_a_wildcard_on_a_named_source_file(limit):
    for command in (f"请修改login.py，{limit}", f"{limit}，请修改login.py"):
        assert resolve_mode(None, command)["mode"] == "write"
        assert resolve_mode("read", command)["mode"] == "read"
        for extra in ("别改login.py", "别改 *.py", "不要修改任何文件"):
            assert resolve_mode(None, f"{command}，{extra}")["mode"] == "read"
