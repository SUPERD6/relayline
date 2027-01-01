"""A handoff written from the outgoing lead's session file, for when it can't write one itself (quota out, crashed,
window closed). Code only — no model tokens. What the next lead needs, most important first: the goal, the agent's
own plan, the person's recent messages, where it stopped, what changed and what failed, the tree on disk, unfinished
tasks, and where the full transcript is.

Formats read (checked against real files, 2026-10-24):
  Codex 0.164 desktop rollouts — event_msg item_completed items: UserMessage, AgentMessage (phase final_answer),
    CommandExecution (command, exit_code, aggregated_output), FileChange (changes: {path: ...});
    task_complete.last_agent_message. Older/headless rollouts: response_item message (role user/assistant),
    function_call update_plan / apply_patch, event_msg user_message / agent_message.
  Claude Code projects/<folder>/<session>.jsonl — user / assistant records; tool_use Edit / Write / MultiEdit
    (file_path), TodoWrite (todos), the desktop app's plan tool (…update_plan, items), Bash + tool_result is_error.
Neither format always carries a plan; the git state is the ground truth and is included, except for
`ccx run --carry-on`, whose AI is told to look at it."""
from __future__ import annotations

import contextlib
import itertools
import json
import os
import re
import subprocess
import time
from bisect import bisect_right
from collections.abc import Callable, Iterable
from functools import cached_property
from pathlib import Path
from .config import loads_deep_safe
from .logfile import WRONG_FORM, log_lines, read_records, take_each, text_or_none
from .osproc import git_exe
from .printed import CODES_WRITTEN
from .safely import mtime


class _Later:
    """A pattern, compiled when it is first used. All of them take 0.3 s, and ccx loads this module at every message the
    person sends, mostly with nothing to mask (#1379).

    `begins`: how it begins, given apart for a long one, which alone takes 40 ms. A text that has not even that has nothing it
    finds, so while it is not compiled yet it need not be for that text (`not_in`): most jobs name no password."""

    def __init__(self, pattern: str, flags: int = 0, begins: str = ""):
        self._how, self._begins = (begins + pattern, flags), begins

    def not_in(self, text: str) -> bool:
        return bool(self._begins) and "_made" not in vars(self) and not re.search(self._begins, text, self._how[1])

    @cached_property
    def _made(self) -> re.Pattern:
        return re.compile(*self._how)

    def __getattr__(self, name: str):
        return getattr(self._made, name)


MAX_CHARS = 6000            # about one page (~1.5k tokens); --max-chars to change
_EDIT_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit", "edit", "write")       # the tool calls that change a file, in Claude Code and dsh
# before it no letter or digit, but the end of what JSON writes for a new line or for a Chinese character is none
_AT = r"(?:(?<![A-Za-z0-9])|(?<=\\[nrt])|(?<=\\u[0-9a-fA-F]{4}))"
_BEARER = r"(?i:bearer)\s+[A-Za-z0-9._-]{20,}"
_ABSK = r"ABSK[A-Za-z0-9+/]{40,}={0,2}"
_PLAIN = (r"ghp_[A-Za-z0-9]{20,}|gh[ousr]_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|xox[abp]-[A-Za-z0-9-]{10,}"
          r"|" + _BEARER +
          r"|github_pat_[A-Za-z0-9_]{20,}|AIza[0-9A-Za-z_-]{30,}"
          r"|(?<![/\w])1//0[A-Za-z0-9_-]{30,}|\b[0-9a-f]{32}\.[A-Za-z0-9]{16}\b"
          # what may not stand in the middle of a word. The first letter is looked at first: the rest takes four times as long
          r"|(?=[AGeghnrsxy])" + _AT + r"(?:"
          r"sk-[A-Za-z0-9_-]{16,}|A(?:SIA|BIA|CCA)(?=[A-Z]*[0-9])[0-9A-Z]{16}|[sr]k_(?:live|test)_[A-Za-z0-9]{10,}"
          r"|(?<![_-])eyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}"
          # Hugging Face, npm, xAI, Groq; GitLab; Google (a sign-in, what renews it, a client's secret); Bedrock; Z.ai
          r"|(?:(?:hf|npm|gsk)_|xai-)[A-Za-z0-9]{20,}|gl(?:pat|dt|rt|cbt|ptt|ft|soat|imt|agent|oas)-[A-Za-z0-9_.-]{20,}"
          r"|ya29\.[A-Za-z0-9_.-]{20,}|GOCSPX-[A-Za-z0-9_-]{20,}|" + _ABSK +
          # what renews a ChatGPT sign-in: with a digit and a capital, so not a long name in code
          r"|rt[_.](?=[\w.-]{0,200}[0-9])(?=[\w.-]{0,200}[A-Z])[A-Za-z0-9_.-]{24,})")
_PEM = r"-----BEGIN [A-Z ]*PRIVATE KEY(?: BLOCK)?-----"
_PEM_WHOLE = _PEM + r"(?:[\s\S]*?-----END [A-Z ]*PRIVATE KEY(?: BLOCK)?-----|[\s\S]*)"
_KEY = _PLAIN + "|" + _PEM_WHOLE
KEYS = _Later(_KEY)         # by their looks alone; `_SECRET` also takes a commit's number, and what is called a password
# looked for by themselves as well: a name before the first two (`token: Bearer …`), or "bearer" before the third, takes only
# their beginning. (What is before that one is looked at from behind its first letters: such a pattern is found at once.)
_ALONE = _Later(_PEM_WHOLE), _Later(_BEARER), _Later(r"ABSK(?:(?<![A-Za-z0-9]ABSK)|(?<=\\[nrt]ABSK)|(?<=\\u[0-9a-fA-F]{4}ABSK))" + _ABSK[4:])
# For what a program printed: a private key that is only begun takes the lines that can belong to it, not all that follows
_PEM_FIRST, _PEM_LAST = re.compile(_PEM), re.compile(r"-----END [A-Z ]*PRIVATE KEY(?: BLOCK)?-----")
_ROW = re.compile(r"(?:\\[nr]|[\r\n])*((?:(?!\\[nr])[^\r\n])*)")                  # a new line may be written as \n
_ROW_OF_KEY = re.compile(r"[A-Za-z0-9+/]{16,}={0,2}(?:[ \t,]+(?:[A-Za-z0-9+/]{1,39}={1,2}(?![\w=+/])|[A-Za-z0-9+/]{1,39}$"
                         r"|(?=[A-Za-z+/]*[0-9])(?=[a-z0-9+/]*[A-Z])[A-Za-z0-9+/]{4,39}(?![\w.:=+/-])))?")
_END_OF_KEY = re.compile(r"(?P<before>.*?)\b(?P<v>[A-Za-z0-9+/]{1,39})={0,2}\W*")
_WORD, _RANDOM, _MIXED = (re.compile(x) for x in (r"[A-Za-z]{5}", r"[A-Z0-9+]", r"[a-z0-9]+[A-Z]|[A-Z]+[a-z0-9]"))
_HEAD_OF_KEY = re.compile(r"\b(?:Proc-Type|DEK-Info|Version|Comment|Hash|Charset): \S+")
_KEYS_OF_ONE_LINE = _Later(_PLAIN), _ALONE[2]
# the secret half of an AWS key has no look of its own, only its name and its length
_AWS_SECRET = re.compile(r"""(?i:secret_?access_?key\\?["']?\s*[=:]\s*\\?["']?)(?P<v>[A-Za-z0-9+/]{40})(?![A-Za-z0-9+/])""")
_CALLED = r"(?i:(?:password|passwd|secret|token|api[_-]?key)\s*[=:]\s*)"


def _secret(value: str, commit: str = r"|\b[0-9a-f]{40,}\b") -> _Later:
    return _Later(rf"({_KEY}|{_CALLED}(?:{value}){commit}"
                  r"""|(?i:access_?key(?:_?id)?\\?["']?\s*[=:]\s*\\?["']?)[A-Za-z0-9+/]{16,}={0,2})""")


def _in_quotes(end: str) -> str:
    """A value in quotes, whole, with what stands right behind it but for `end`; not `"token:"; cd …`, where the quote ends something."""
    return (r"""(?:\\"[^\s"\\][^"\\\n]*\\"|"(?![\s;&|)]|\$\()(?:\\.|[^"\\\n])*"|'(?![\s;&|)])[^'\n]*')"""
            rf"""(?:\\''[^'\n]*'|[^\s"',;|&{end}])*""")


_SECRET = _secret(r"\S{6,}")
VALUE = _in_quotes("")
_SECRET_QUOTED = _Later(_CALLED + VALUE)
_NAMED = r"""(?P<v>""" + VALUE + r"""|\\?["'][^\s;&|)]\S*|[^\s"',;|]+)"""
# the name in the quotes too: `docker run -e "DB_PASSWORD=two words"`
_NAME_IN_QUOTES = (r"""(?P<q>\\?["'])[\w-]{0,40}(?:(?<!by)(?<!com)pass(?:word|wd|phrase)?|_pwd|secret|token|(?:api|access|private|secret)[_-]?key)="""
                   r"""(?P<v>(?!\s)(?:(?!(?P=q))(?:\\.|[^\\\n])){1,500})(?=(?P=q))""")
# secrets as a command line has them, besides those `redact` knows by their looks: `redact(x, *COMMAND_SECRETS)`
COMMAND_SECRETS = tuple(_Later(x, re.I) for x in (
    r"""(?:pass(?:word|wd|phrase)?|_pwd|secret|token|(?:api|access|private)[_-]?key|credentials?)[\w-]{0,40}\\?["']?[ \t]*[=:][ \t]*"""
    + _NAMED,
    # looked at from every option, for one before it may have no value (`--no-token --password …`)
    r"""\s(?=--?[\w-]{0,40}(?:pass(?:word|wd|phrase)?|secret|token|key)[ \t=]+""" + _NAMED + ")",
    r"""\b(?:mysql(?:dump|admin)?|mariadb|sshpass|docker[ \t]+login)(?=\s)[^\n;|&]*?\s(?-i:-p)[ \t]*""" + _NAMED,
    # the word before the value may be its scheme (`OAuth …`) or the value itself: both go, an address or option after it stays
    r"""\bauthorization["']?[ \t]*[=:][ \t]*["']?(?P<v>\[redacted\](?!\S)|[^\s"',;|]+(?:[ \t]+(?!https?:|-[a-z][ \t]|--[a-z]|[&>])[^\s"',;|]+)?)""",
    # NAME:VALUE of `-u`, bare or with the name in quotes, and with both in the same quotes
    *(at + r"""[ \t=]*(?!\\?["']?[a-z]:[\\/])""" + pair for at in (r"\s(?:(?-i:-u)|--(?:proxy-)?user)", r"\bcurl(?=\s)[^\n;|&]*?\s(?-i:-U)")
      for pair in (r"""(?:"[^"\n]*"|'[^'\n]*'|[^\s:"'])+:""" + _NAMED, r"""\\?(?P<q>["'])[^\s:"']+:(?P<v>[^"'\n]+)""")),
    r"(?<=://)[^\s/@]+(?=@)", _NAME_IN_QUOTES))


# Chinese and its marks, and a backtick: in words a value ends there, for what follows it has no space before it. One that
# begins with either is looked at by itself (`_in_words`).
_MARKS = r"\u3000-\u303f\uff00-\uffef"
_CHINESE = r"\u3400-\u9fff" + _MARKS
_WORD_END = "`" + _CHINESE


_NEW_LINE = r"\\[nrt]"                                       # as JSON writes it
# What Chinese words after the name of an option begin with when they are about it (`--password 参数要改名`), not its value. A
# password in Chinese that begins so stays readable, unless it ends in a digit or in English and has a digit.
_ABOUT_IT = (r"参数|选项|开关|标志|变量|字段|属性|配置|设置|命令|功能|问题|处理|默认|必填|可[以选能用]|指定|支持|表示|代表|作为|格式|长度|类型|明文|你的|您的|什么|"
             r"解析|补|泄[露漏]|冲突|暴露|丢失|重复|为何|修|检查|测试(?![0-9])|崩溃|优化|隐藏|显示|遮|脱敏|加密|存|拼|写|误|登录|连接|启动|重启|重新|运行|执行|失败|成功|出错|报错|生效|无效|没有?|未|不[能要会生对传是支用需再在写填给加带同存应可行变认识正]|"
             r"有[没问两个一时]|[上下里中][的面]|里|中[有会不]|已|仅|应|由|值|按|先|通过|过期|至[少多]|最[多少长短]|密[码钥]|令牌|口令|进入|提示|回车|留空|环境|手动|自动|随机|太|很|错误|缺[少失]|连不|认证|鉴权|校验|验证|相关|方式|两[个次种]|一样|同[样理]|"
             r"之[前后]|以[前后及]|另外?|只[是有能要在]|"
             r"[是和与或及跟也都就才还再又则即会能要必需须得请把被让给对从到在于用因所如若但而并且然时后前来去传填写改加删换放读取收存打输等报的地了吗呢吧着这那该此其怎哪]")


# Such words anywhere in it: a sentence, not a password.
_PROSE = r"的|了|为|是|密码|密钥|令牌|口令|参数|变量|选项"
_IN_ONE, _HAN = rf"""[^\s"'`,;|{_MARKS}]""", r"(?=[\u3400-\u9fff])"
_WITH_DIGIT = rf"{_HAN}(?={_IN_ONE}{{0,60}}?[0-9]){_IN_ONE}{{1,60}}(?<=[!-~])(?!{_IN_ONE})"          # `测试123`, not `要8位以上`
# a full-width sign that is no comma or bracket, with English after it: `Passw0rd！2024`
_WIDE = rf"(?:[{_MARKS}](?<![\u3000-\u303f\uff08\uff09\uff0c\uff1a\uff1b\uff1f])[^\s\"',;|{_WORD_END}]+)*"
_WIDE_LOGIN = _WIDE.replace("[^", "[^/@")                      # in an address, before the `@`


def _in_words() -> tuple[_Later, ...]:
    """`COMMAND_SECRETS` for where a person or an AI wrote a command among other words: `max_tokens: 4096`, `password=None`
    or `the --token option` is none, and what is around a value stays."""
    end = _WORD_END
    types = r"(?:str|string|int|bool|bytes|float|none|null|undefined|true|false)"
    with_digit, wide = _WITH_DIGIT, _WIDE
    chinese = rf"(?:{with_digit}|{_HAN}(?!{_ABOUT_IT}|{_IN_ONE}{{0,60}}?(?:{_PROSE})){_IN_ONE}{{1,60}}(?!{_IN_ONE})){wide}"
    # what stands after the backtick that ends a piece of code (``use `mysql -p`, then``) is no value
    ticks = (rf"(?!`+(?:{types}(?=[`\s|\[])|(?:optional|list|dict|union)\[|[^\w\s`]{{1,3}}(?:[\s{end}]|$)|[{_MARKS}]|{_HAN}(?!{with_digit}|{chinese}`)))"
             rf"(?:(?P<b>`+)(?![\s`-])[^`\n]*[^\s`](?P=b)(?!`)|`+(?![-`])(?:[^\s{end}]++|{with_digit})(?![^\n]{{0,2000}}`))")
    closes = r"\u201d\u2019\u300d\u300f\u3011"
    curly = (rf"[\u201c\u2018\u300c\u300e\u3010](?!(?:{_ABOUT_IT})[^0-9\n{closes}]{{0,200}}[{closes}])[^{closes}\n]{{1,200}}[{closes}]")
    of_a_key = rf"""(?P<v>{_in_quotes(end)}|{curly}|\\?["'][^\s;&|){end}][^\s{end}]*|[^\s"',;|{end}]+{wide}(?:{with_digit})?|{ticks}|{with_digit}{wide})"""
    value = rf"{of_a_key[:-1]}|{chinese})"                                             # a password; nobody has a key in Chinese alone
    no_digit = r"""[^"'\n0-9]{0,200}"""
    new_line = r"(?<=\\[nrt])|(?<=\\u[0-9a-fA-F]{4})"                                # as _AT: how JSON writes one
    # here and below `(?=…)` with the letters it can begin with comes first: in a long text that saves half the time
    option, word = rf"(?=-)(?:(?<![A-Za-z0-9_-])|{new_line})", rf"(?:(?<![A-Za-z0-9_])|{new_line})"        # not \b: Chinese may stand before it
    stop = rf"""(?=[.:)\]}}]*(?:[\s"',;|{end}]|$))"""                                  # the word before it is all there is
    is_type = rf"(?!(?:str|int|bool|bytes|float|none|null|undefined|true|false){stop})"
    next_word = (r"(?!(?:options?|flags?|arguments?|args?|param(?:eter)?s?|values?|settings?|fields?|support|required|optional|mandatory|is|are|was|"
                 r"to|and|or|as|in|on|from|for|with|by|of|at|the|a|an|it|this|that|should|must|can|will|when|if|so|instead|rather|does|do|not|"
                 rf"has|have|reads?|takes?|needs?|works?|fails?|handling){stop})(?!--[a-z]|-[a-z](?:\s|$))")
    numbers = rf"\d[\d.]*(?::\d+)+(?:/\w+)?{stop}"                                     # `-p 3306:3306`, `-u 1000:1000`
    is_address = r"""\\?["']?(?:[a-z]:[\\/]|(?:[a-z]+=)?[a-z][a-z0-9+.-]*://)"""       # with the rest of a name: `-url=https://…`
    user = rf"(?![ \t=]*(?:{is_address}|{numbers}))[ \t=]*"
    opens = rf"""(?:["'`*(\u2018\u201c\u3000-\u303f\uff08]|(?!{_NEW_LINE})\\)"""           # quotes and brackets before a value
    auth = rf"""(?!{opens}|\\|https?:|[&>]){next_word}[^\s"'`\\,;|{end}]+"""
    a_pass = r"(?-i:(?<=_)PASS)|(?<![a-z0-9])(?:db|sql|smtp|imap|mail|root|user|admin|ftp|ssh|redis|mongo|postgres|pg|rabbitmq)_pass(?![a-z])"
    folder = r"(?!(?:(?<![a-z_;])(?<!;\s)(?<!;\s\s)|(?<=\bOLD))pwd=(?:\.{0,2}[\\/]|~(?:/|\s|$)|\$\(|(?-i:\$\{?[A-Z_]+\}?)(?:[/\s]|$)|[a-z]:[\\/]))"     # not a password
    then = "\0"                                                                        # before it: how a long one begins (`_Later`)
    return tuple(_Later(rest, re.I, begins) for begins, _, rest in (x.rpartition(then) for x in (
        r"(?=[acpst]|(?-i:[A-Z]_KEY))" + folder + r"(?:(?<!by)(?<!com)pass(?:word|wd|phrase)?|pwd|secret|token|(?:api|access|private|secret)[_-]?key|credentials?|(?-i:[A-Z]_KEY))"
        rf"[=\uff1d]{then}{is_type}{value}",
        *(rf"{option}(?=--?[\w-]{{0,40}}(?:{names})[ \t=\uff1d]){then}(?=--?[\w-]{{0,40}}(?:{names})(?:[ \t]*[=\uff1d](?:[ \t]+{next_word})?|[ \t]+(?![=\uff1d]){next_word}){v})"
          for names, v in ((r"(?<!by)pass(?:word|wd|phrase)?|secret", value), ("token|key", of_a_key))),
        rf"(?=[dms]){word}(?:mysql(?:dump|admin)?|mariadb|sshpass|docker[ \t]+login)(?=\s){then}[^\n;|&]{{0,500}}?(?<!mkdir)\s(?-i:-p)(?:[ \t]+{next_word})?"
        rf"(?!{numbers}){value}",
        # in quotes to their end; else two words, for the first may be the name of a scheme
        rf"""(?=a){word}authorization(?:\\?["'`*])*[ \t]*[=:]{then}(?:[ \t]|{opens})*(?P<v>\[redacted\](?!\S)|{auth}(?:[ \t]+(?:{opens}*{auth}|{chinese}))?|{with_digit})""",
        rf"""(?P<q>["'])(?:proxy-)?authorization[ \t]*:[ \t]*(?P<v>[^"'\\\n]+)(?=\\?(?P=q))""",
        *(where + then + user + pair for where in (option + r"(?:(?-i:-u)|--(?:proxy-)?user(?![\w-]))", "(?=c)" + word + r"curl(?=\s)[^\n;|&]{0,500}?\s(?-i:-U)")
          for pair in (rf"""(?:"[^"\n]*"|'[^'\n]*'|[^\s:"'`])*:(?!\$\(){value}""", r"""\\?(?P<q>["'])[^\s:"']*:(?P<v>[^"'\n]+)""")),
        # in a tag of the person's own, which stays
        r"<(?P<tag>[\w.-]{0,40}(?:(?<!by)(?<!com)pass(?:word|wd|phrase)?|secret|token|(?:api|access|private)[_-]?key|credentials?))>"
        r"\s*(?P<v>(?!</(?P=tag)>)\S[\s\S]{0,500}?)(?<=\S)\s*</(?P=tag)>",
        rf"""(?<=://)(?!git@)[^\s/@"'{end}]+(?=@)""", rf"""(?<=://)[^\s/@:"'`{_MARKS}]*:[^\s/@"'`{_MARKS}]+{_WIDE_LOGIN}(?=@[!-~])""", _NAME_IN_QUOTES,
        # as JSON has it, but no message about one (`"no_token": "Sign in again"`, `"password": "密码"`); after a colon as Chinese
        # is typed or Markdown has it, and Chinese after a colon: not a token, which is counted
        rf"""(?=[acdfimprstu])(?:(?P<w>(?<!by)(?<!com)pass(?:word|wd|phrase)|pwd|{a_pass})|secret|(?P<t>token)|(?:api|access|private|secret)[_-]?key|credentials?)\\?["'][ \t]*:[ \t]*"""
        rf"""(?:(?P<e>\\?)(?P<q>["'])(?!{types}(?P=e)(?P=q))(?(w)(?!(?:{_ABOUT_IT}){no_digit}["']|{no_digit}(?:密码|口令|错误|不正确|\bpasswords?\b(?=[^"'\n]*\s)|\s(?=[^"'\n]*\bpasswords?\b)){no_digit}["'])|(?![^"'\n]*\s|{no_digit}[\u3400-\u9fff]{no_digit}["']))|(?(t)(?!)|(?=\d{{4,}}(?![\w.]))))"""
        r"""(?P<v>(?(q)(?:(?!(?P=e)(?P=q))(?:\\.|[^\\\n]))+|\d+))(?(q)(?=(?P=e)(?P=q)))""",
        rf"""(?:password|passwd|secret|api[_-]?key)["'*`]*[ \t]*[:=\uff1a\uff1d]\**[ \t]*(?P<v>{with_digit}{wide})""",
        # `d`: Markdown around the name, as in a list of parameters, or a key or `=`: a word of letters alone behind it is about the
        # thing, but for a password that ends its line. A key is no name of a variable and no file
        rf"""(?=[acdfimprstu])(?:password|passwd|{a_pass}|(?P<k>(?:api|access|private|secret)[ _-]?key|(?P<t>token))|secret)(?:(?P<d>[*`]+[ \t]*[:\uff1a]\**|[ \t]*[:\uff1a]\*+|(?<=key)[ \t]*[:\uff1a\uff1d]|[ \t]*=)|(?(k)(?!)|[ \t]*[:\uff1a\uff1d])){then}[ \t]*+(?(k)(?!`+(?-i:[A-Z]+(?:_[A-Z]+)+)`|(?:~|\.\.?|[a-z]:)[\\/]))"""
        rf"""(?P<v>{_in_quotes(end)}|{curly}|{ticks}|(?!{types}\b){next_word}(?(d)(?=[^\s"',;|{end}]{{0,200}}(?:[0-9!@#$%^&+=]|(?(k)(?!)|[ \t]*(?:$|[\r\n]|\\n))))(?(t)(?=[^\s"',;|{end}]{{0,200}}[a-z])))"""
        rf"""(?:[^\s"',;|{end}]+{with_digit}|[^\s"',;|{end}]{{6,}}){wide})""")))


_ANY_WORD = rf"[^\s{_WORD_END}]{{6,}}(?:{_WITH_DIGIT})?|\S{{6,}}"
_WORD_SECRETS = (_secret(_ANY_WORD), _Later(_CALLED + _in_quotes(_WORD_END)), *_ALONE, *_in_words())
_LONGER = r"|\b[0-9a-f]{41,}\b"                    # than a commit's number
_BUT_COMMITS = (_secret(_ANY_WORD, _LONGER), *_WORD_SECRETS[1:])
_AGREED_TO = (*_BUT_COMMITS, _secret(r"\S{6,}", _LONGER), _SECRET_QUOTED, *COMMAND_SECRETS)
# What a tool puts into a user turn, by the name of its tag; any other tag is the person's own and stays, with what is in it.
# Whole names only, and those a person may well use themselves (`terminal`, `skill`) only as the tool writes them; Claude Code's
# `document` and `file` have no such mark and are left in: a block too many is better than words lost. Looked up 2026-12-26
# in Claude Code 2.1's program and in openai/codex (codex-rs core/src/context, protocol).
_ADDED = (
    # Claude Code and its apps: notes, what is pasted, a command and what it printed, what is open, other sessions
    r"system-reminder|system-note|task-notification|pasted_content|user-prompt-submit-hook|new-diagnostics|"
    r"command-(?:name|message|args|contents)|local-command-(?:stdout|stderr|caveat)|bash-(?:input|stdout|stderr|exit-code)|"
    r"ide_(?:opened_file|selection|diagnostics)|launch-selected-element|(?:artifact-view|preview-annotation|session)-context|"
    r"terminal(?=\s+name=)|terminal-selection|browser(?=\s+tabGroupId=)|browser_instruction|uploaded_files|untrusted-uploads|"
    r"connected_office_files|sync_sources|slack_context|github_issue|"
    r"cross-session-message|teammate-message|agent-message|coordinator-relay|channel(?=\s+source=)|wake(?=\s+reason=)|"
    # Codex
    r"environment_context|environments_instructions|user_instructions|permissions instructions|(?:catalog_)?apps_instructions|"
    r"(?:skills|plugins)_instructions|recommended_plugins|collaboration_mode|multi_agent_mode|realtime_conversation|"
    r"app[-_]context|personality_spec|model_switch|user_shell_command|turn_aborted|hook_prompt|"
    r"subagent_notification|agent_message_board_notification|codex_internal_context|goal_context|"
    r"skill(?=>\s*<name>)")
_ADDED_BLOCKS = _Later(rf"<({_ADDED})(?=[\s>])[^>]*>.*?</\1(?:\s[^>]*)?>", re.S | re.I)
# What a program using Codex gives it beside the person's words, `<external_KEY>` with any KEY. Codex writes it only into the
# model's history, as a user turn of its own (core/src/context/world_state/additional_context.rs, read 2026-12-26), never as the
# person's message: in one of those, and in Claude Code, such a tag is the person's own.
_CLIENTS = re.compile(r"<(external_[^>]*)>.*</\1>", re.S)            # as Codex itself tells them apart: whatever is in between
_INJECTED = ("# AGENTS.md instructions", "<environment_context>", "<user_instructions>", "<permissions instructions>",
             "<command-name>", "<local-command-", "<system-reminder>", "Caveat: The messages below were generated by the user while")


def command_line(words: list[str]) -> str:
    """A command kept word by word, as one line that shows where each word ends, so that all of a password is masked: what a shell
    was given, else the words, in quotes behind the name of an option (`-p"a b"`, `NAME="a b"`) unless they are plain."""
    if re.fullmatch(r"-(?!exec)[lixeu]{0,3}c|(?i:-command|/c)", "".join(words[-2:-1])):
        return words[-1]
    return " ".join(x if re.fullmatch(r"[\w./:\\@%+~=-]+", x) else (m := re.match(r"--?[\w-]+=|[A-Za-z_]\w*=|-[A-Za-z]|", x))[0]
                    + json.dumps(x[m.end():], ensure_ascii=False) for x in words)


def redact(text: str, *more: re.Pattern) -> str:
    return redacted(text or "", _SECRET, _SECRET_QUOTED, *_ALONE, *more)


def redact_all(text: str) -> str:
    """`redact` for what may be a command, what somebody said, or both."""
    return redact(redact_agreed(text))


def redact_words(text: str, commits: bool = False) -> str:
    """`redact` for what a person or an AI said, with the command lines in it. `commits`: a commit's number stays."""
    return redacted(text or "", *(_BUT_COMMITS if commits else _WORD_SECRETS))


def _begun_key(text: str, at: int) -> int:
    """Where what may belong to a private key ends, one whose first line ends at `at` and whose last line is not there (or
    far away). Its lines are long and random. Before each may stand what the program that printed it puts there: a line's
    number, a time, a name; then a blank line is none to look at either. Of the words after it nothing is taken."""
    def words(s: str) -> str:
        return re.sub(r"[\W\d_]+", " ", s).strip()
    end, begun, put, short, other = at, False, "", "", 0            # put: the words that stood before its lines; other: rows since the last
    stop = following.start() if (following := _PEM_FIRST.search(text, at)) else len(text)
    while at < stop and other <= 4:                     # a header and a blank line may come first
        m = _ROW.match(text, at, stop)
        row, at = m[1], m.end()
        if heads := [*_HEAD_OF_KEY.finditer(row)]:       # of a key on one line the key itself comes after them
            row = " " * heads[-1].end() + row[heads[-1].end():]
            if m.start(1) > m.start() or not _ROW_OF_KEY.search(row):
                continue
        first, last_word = w.start() if (w := _WORD.search(row)) else len(row), len(row) - (x.start() if (x := re.search(r"\w", row[::-1])) else 0)

        def its(r: re.Match) -> bool:
            before = r.start() <= first or begun and r.start() < 400 and words(row[:r.start()]) == put
            return bool(_RANDOM.search(r[0])) and (before or len(r[0]) >= 40 or r[0][0] != "/" and r.end() >= last_word)
        runs = [r for r in _ROW_OF_KEY.finditer(row) if its(r)]
        if runs:
            end, begun, put, other = m.start(1) + runs[-1].end(), True, words(row[:runs[0].start()]), 0
            continue
        last = _END_OF_KEY.fullmatch(row)
        if last and begun and words(last["before"]) == put:
            return m.start(1) + last.end("v")
        if (last and not begun and m.start(1) > m.start() and not re.search(r"[0-9]|[A-Za-z]{2}", last["before"]) and _MIXED.search(last["v"])
                and row.startswith(short)):             # all of a key that is there, or what stands before each line of it
            end, short = m.start(1) + last.end("v"), row.rstrip()
        if begun and first < len(row) and words(row) != put:
            break
        other += 1
    return end


def _private_keys(text: str):
    at = 0
    for m in _PEM_FIRST.finditer(text):
        if m.start() >= at:
            last = _PEM_LAST.search(text, m.end(), m.end() + 10_000)
            at = last.end() if last else _begun_key(text, m.end())
            yield m.start(), at


def readings(text: str) -> list[str]:
    """The ways to look for something in what a program printed: as it is and, when there are codes for a terminal in it, without them (one
    may stand within a word) and with blanks for them (one may move the cursor, and part two words)."""
    if not CODES_WRITTEN.search(text):
        return [text]
    return [text, CODES_WRITTEN.sub("", text), CODES_WRITTEN.sub(lambda m: " " * len(m[0]), text)]


def _in_each_reading(find: Callable[[str], Iterable[tuple[int, int]]], text: str) -> list[tuple[int, int]]:
    """What `find` finds in any of the `readings`, as places in the text as it is."""
    first, *others = readings(text)
    got = list(find(first))
    if others:
        starts, shown, at = [], 0, 0                           # (where a part begins without the codes, and in the text)
        for a, b in [*(m.span() for m in CODES_WRITTEN.finditer(text)), (len(text), 0)]:
            if a > at:
                starts.append((shown, at))
                shown += a - at
            at = b

        def where(i: int) -> int:
            part, there = starts[bisect_right(starts, i, key=lambda x: x[0]) - 1]
            return there + i - part
        got += [(where(a), where(b - 1) + 1) for a, b in find(others[0]) if b > a]
        got += find(others[1])
    return sorted(got)


def _without(text: str, spans: list[tuple[int, int]]) -> str:
    out, end = [], 0
    for a, b in spans:
        if a >= end:
            out += [text[end:a], "[redacted]"]
        end = max(end, b)
    return "".join(out) + text[end:]


def masked(x, name: str = ""):
    """The same with `redact_words` on every text in it: what is printed for an AI. A commit's number stays, and so does what a
    person is to copy (`for_the_person`) and the number that stands for a file or a contract (`name`: where it is)."""
    if isinstance(x, str):
        return x if name in ("fingerprints", "contract_hash") and re.fullmatch("[0-9a-f]{64}", x) else redact_words(x, commits=True)
    if isinstance(x, dict):
        return {k: v if k == "for_the_person" else masked(v, name if name == "fingerprints" else k) for k, v in x.items()}
    return [masked(v) for v in x] if isinstance(x, (list, tuple)) else x


def cut(text: str, n: int) -> str:
    """The first `n` characters. One that is longer has its secrets masked first: half a key would not be known as one."""
    return text if len(text) <= n else redact_words(text, commits=True)[:n]


def check_tail(check: dict) -> str:
    """The end of what a check printed, with secrets masked. One that was cut begins anywhere, in a key too: from its second word
    on, below the lines of ccx's own it may have above it; of one that is a single word, that it was."""
    tail = str(check.get("tail") or "")
    if check.get("tail_cut") and (m := re.match(r"((?:ccx(?:: |'s own files )[^\n]*\n)*+)\S+\s*", tail)):
        tail = m[1] + (tail[m.end():] or "(one long word, cut: not shown)")
    return masked(tail)


def redact_agreed(text: str) -> str:
    """What the person agrees to or types themselves, a command with a job's words in it: all that `redact`, COMMAND_SECRETS
    and `redact_words` find, but a commit's number stays."""
    return redacted(text or "", *_AGREED_TO)


def without_keys(text: str) -> str:
    """What a program printed, for someone who has to work with it: only what looks like a key is taken out. A commit's
    number stays, and so does what is merely called a token (`assert token == 'abc'`), unlike with `redact`."""
    return redacted(_without(text, _in_each_reading(_private_keys, text)), *_KEYS_OF_ONE_LINE, _AWS_SECRET)


# a mask that is there already: all of a value but for marks, up to where the next thing begins
_DONE = re.compile(rf"""(?:{_CALLED})?\[redacted\](?=[^\w\s]*(?:$|[{_CHINESE}])|&[\w.-]+=[^=]|\\[nrt])""")


def _found(kind: re.Pattern, text: str):
    """(from, to) of each secret `kind` finds: its group `v`, else all of it. What is masked already is none, and the
    search goes on right after it."""
    if isinstance(kind, _Later) and kind.not_in(text):
        return
    at, group = 0, "v" if "v" in kind.groupindex else 0
    while m := kind.search(text, at):
        done = _DONE.match(text, *m.span(group))
        if not done:
            yield m.span(group)
        at = done.end() if done else max(m.end(), m.start() + 1)


def redacted(text: str, *kinds: re.Pattern) -> str:
    """Without what any of them finds. Each looks at the whole text: what one takes away does not hide from another where
    a secret begins. Its own answer given to it again stays as it is."""
    return _without(text, _in_each_reading(lambda t: [x for k in kinds for x in _found(k, t)], text))


def _user_text(t: str, history: bool = False) -> str | None:
    """The person's own words of a user turn, None when there are none. `history`: it stands in the history of Codex's model
    (a `response_item`), where a turn may also be a program's (`_CLIENTS`)."""
    t = _ADDED_BLOCKS.sub("", t or "").strip()
    return None if not t or t.startswith(_INJECTED) or history and _CLIENTS.fullmatch(t) else t


_TASK_BRIEF = re.compile(
    r"\[ccx (?:sub-task|shared work context)|"
    r"(?:^|\n)[ \t]*(?:#{1,6}[ \t]*)?(?:Task|任务)[ \t]*[:：]?[ \t]*\r?\n(?=[\s\S]*\S)|"
    r"Background \(from the session that started this one\)|"
    r"你是[^\n。]{0,100}(?:主统筹|接替|接任)", re.I)


def _preference_text(t: str, history: bool = False) -> str | None:
    """A user-role envelope can contain an agent's assignment, not the person's words.

    ccx/prompts.py emits `[ccx sub-task]`; lead handoffs use a Background/Task
    heading. Role alone cannot establish authorship for these briefs. Claude's
    isMeta/isSidechain/isCompactSummary flags are handled by read_claude; Codex's
    session_meta originator/source by read_codex. Unmarked ordinary user text has
    no finer author field in the formats we read; do not invent one.
    """
    text = _user_text(t, history)
    return text if text and not _TASK_BRIEF.search(text) else None


def _append_user(d: dict, raw: str, delegated: bool = False, history: bool = False) -> bool:
    text = _user_text(raw, history)
    if text:
        # Without spawn metadata, a first-turn task brief still identifies an
        # agent-started session. Return the state for every Codex message format.
        if not d["users"] and _TASK_BRIEF.search(text):
            delegated = True
        d["users"].append(text)  # preserve the handoff reader's existing field
        human = _preference_text(raw, history)
        # A spawned/headless helper's user turns can all come from its lead.
        # There is no verified human-author signal for later turns either.
        if human and not delegated:
            d["preference_users"].append(human)
    return delegated


_PATCHED = re.compile(r"^\*\*\* (?:(?:Update|Add|Delete) File|Move to): (.+)", re.M)


def _joined(blocks) -> str:
    """The texts of a message's blocks in one piece."""
    return "".join(text_or_none(c.get("text")) or "" for c in blocks or [])


def _steps(items: list, name: str) -> list[dict]:
    return [{"step": text_or_none(t.get(name)), "status": text_or_none(t.get("status"))} for t in items]


def read_codex(path: Path) -> dict:
    """What the conversation says, for `build`. `lines_not_read`: how many of its lines could not be read (#1026); 0 is not said."""
    d = {"agent": "codex", "users": [], "final": "", "plan": [], "files": [], "failed": [], "texts": [],
         "session": None, "preference_users": []}
    delegated = False
    lines, why = _codex_lines(path)
    if why:
        d["not_read_in_full"] = why

    def take(e: dict) -> None:
        nonlocal delegated
        pl = e.get("payload") or {}
        typ = pl.get("type")
        it = pl.get("item") or {}
        if e.get("type") == "session_meta" and not d["session"]:
            from .usage import codex_headless, codex_spawned
            d["session"] = text_or_none(pl.get("id") or pl.get("session_id"))
            d["cwd"] = text_or_none(pl.get("cwd"))
            # These are the existing ccx session-discovery/usage signals for a
            # headless run or native spawned helper, not a guessed author field.
            delegated = codex_headless(pl) or codex_spawned(pl)
        if typ == "item_completed" and it.get("type") == "AgentMessage":
            d["texts"].append(_joined(it.get("content")))
        elif typ == "agent_message" and pl.get("message"):
            d["texts"].append(text_or_none(pl["message"]))
        elif e.get("type") == "response_item" and typ == "message" and pl.get("role") == "assistant":
            d["texts"].append(_joined(pl.get("content")))
        if typ == "item_completed" and it.get("type") == "UserMessage":
            delegated = _append_user(d, _joined(it.get("content")), delegated)
        elif typ == "item_completed" and it.get("type") == "AgentMessage" and it.get("phase") == "final_answer":
            d["final"] = _joined(it.get("content"))
        elif typ == "item_completed" and it.get("type") == "FileChange":
            d["files"] += [text_or_none(f) for f in (it.get("changes") or {}).keys()]
        elif typ == "item_completed" and it.get("type") == "CommandExecution" and it.get("exit_code") not in (0, None):
            cmd = it.get("command") or []
            if isinstance(cmd, list) and cmd:            # what a shell was given, else all the words: the last may be a password
                cmd = command_line([str(x) for x in cmd])
            d["failed"].append({"cmd": str(cmd),
                                "exit": it.get("exit_code"), "out": redact_words(it.get("aggregated_output") or "")[-300:]})
        elif typ == "task_complete" and pl.get("last_agent_message"):
            d["final"] = text_or_none(pl["last_agent_message"])
        elif typ == "user_message":
            delegated = _append_user(d, text_or_none(pl.get("message")) or "", delegated)
        elif typ == "agent_message" and pl.get("message"):
            d["final"] = text_or_none(pl["message"])
        elif e.get("type") == "response_item" and typ == "custom_tool_call" and pl.get("name") == "apply_patch":
            d["files"] += _PATCHED.findall(str(pl.get("input") or ""))
        elif e.get("type") == "response_item" and typ == "function_call":
            try:
                args = loads_deep_safe(pl.get("arguments") or "{}")
            except ValueError:
                args = {}
            if pl.get("name") == "update_plan" and isinstance(args.get("plan"), list):
                d["plan"] = _steps(args["plan"], "step")
            elif pl.get("name") == "apply_patch":
                d["files"] += _PATCHED.findall(text_or_none(str(args.get("input") or args.get("patch") or "")))

    def take_user(e: dict) -> None:
        nonlocal delegated
        pl = e.get("payload") or {}
        if pl.get("type") == "message" and pl.get("role") == "user":
            delegated = _append_user(d, _joined(pl.get("content")), delegated, history=True)

    bad = read_records(lines, take, odd := set())
    if not d["users"]:                        # very old format: user turns only as response_item messages
        bad = read_records(lines, take_user, odd)
    if bad:
        d["lines_not_read"] = bad
    return d


def read_claude(path: Path) -> dict:
    """What the conversation says, for `build`. `lines_not_read`: how many of its lines could not be read (#1026); 0 is not said."""
    d = {"agent": "claude", "users": [], "final": "", "plan": [], "files": [], "failed": [], "texts": [],
         "session": path.stem, "preference_users": []}
    bash: dict[str, str] = {}
    delegated = False

    def from_user(content) -> None:
        nonlocal delegated
        blocks = [{"type": "text", "text": content}] if isinstance(content, str) else content or []
        # One user turn may contain several text blocks. Classify the whole
        # brief so a second block cannot turn its instructions into preferences.
        raw = "\n".join(c.get("text") or "" for c in blocks if isinstance(c, dict) and c.get("type") == "text"
                        and isinstance(c.get("text"), (str, type(None))))
        text = _user_text(raw)
        if not d["users"] and text and _TASK_BRIEF.search(text):
            # A task brief as the first real user turn identifies an agent-
            # started session. Later user-role turns may also be from its
            # lead, so exclude preferences for the whole session.
            delegated = True
        human = _preference_text(raw)
        if human and not delegated:
            d["preference_users"].append(human)

        def take_block(c: dict) -> None:
            if c.get("type") == "text":
                t = _user_text(text_or_none(c.get("text")))
                if t:
                    d["users"].append(t)
            elif c.get("type") == "tool_result" and c.get("is_error") and c.get("tool_use_id") in bash:
                out = c.get("content")
                out = out if isinstance(out, str) else json.dumps(out, ensure_ascii=False)
                d["failed"].append({"cmd": bash[c["tool_use_id"]], "exit": "error", "out": redact_words(out)[-300:]})
        take_each(blocks, take_block)

    def tool(c: dict) -> None:
        if c.get("type") != "tool_use":
            return
        d["cut_by"] = ""                        # it went on
        name, inp = c.get("name") or "", c.get("input") or {}
        if name in ("Edit", "Write", "MultiEdit", "NotebookEdit") and inp.get("file_path"):
            d["files"].append(text_or_none(inp["file_path"]))
        elif name == "TodoWrite" and isinstance(inp.get("todos"), list):
            d["plan"] = _steps(inp["todos"], "content")
        elif name.endswith("update_plan"):
            _plan_update(d["plan"], inp)
        elif name == "Bash":
            bash[c.get("id")] = text_or_none(inp.get("command")) or ""

    def take(e: dict) -> None:
        if e.get("isSidechain") or e.get("isMeta") or e.get("isCompactSummary"):
            return
        content = (e.get("message") or {}).get("content")
        if e.get("type") == "user":
            from_user(content)
        elif e.get("type") == "assistant":
            texts: list[str] = []

            def take_text(c: dict) -> None:
                if c.get("type") == "text":
                    texts.append(text_or_none(c.get("text")) or "")

            def take_answer(blocks) -> None:
                try:
                    take_each(blocks, take_text)
                finally:                         # what could be read of it is said all the same
                    if e.get("isApiErrorMessage") and d["final"]:
                        d["cut_by"] = " ".join(t for t in texts if t.strip())
                    elif any(t.strip() for t in texts):
                        d["cut_by"] = ""
                        # #1809: "You've hit your limit" is the tool's notice; what the model said before it stays
                        d["final"] = "\n".join(t for t in texts if t.strip())
                        d["texts"].append(d["final"])
            take_each((take_answer, lambda blocks: take_each(blocks, tool)), lambda part: part(content or []))

    bad = read_records(log_lines(path.read_text(encoding="utf-8", errors="replace")), take)
    if bad:
        d["lines_not_read"] = bad
    return d


def _plan_update(plan: list[dict], inp: dict) -> None:
    """The desktop app's plan tool: a whole list (`items`), or a change to the last one: `advance` (finish the
    step in progress, start the next pending one), `done` (1-based steps finished), `start` (step now in progress)."""
    if isinstance(inp.get("items"), list):
        plan[:] = _steps(inp["items"], "content")
        return
    if inp.get("advance"):
        cur = next((s for s in plan if s["status"] == "in_progress"), None)
        if cur:
            cur["status"] = "completed"
        nxt = next((s for s in plan if s["status"] == "pending"), None)
        if nxt:
            nxt["status"] = "in_progress"
    for i in inp.get("done") or []:
        if isinstance(i, int) and 0 < i <= len(plan):
            plan[i - 1]["status"] = "completed"
    i = inp.get("start")
    if isinstance(i, int) and 0 < i <= len(plan):
        for s in plan:
            if s["status"] == "in_progress":
                s["status"] = "pending"
        plan[i - 1]["status"] = "in_progress"


def _codex_sessions(home: Path, compressed: list | None = None, archived: bool = False) -> list[Path]:
    from .usage import codex_rollouts
    return sorted(codex_rollouts(home, "rollout-*.jsonl", None, compressed, archived), key=lambda f: f.stat().st_mtime,
                  reverse=True)


# Compressed Codex sessions in a handoff (#904): at most HEAD_TRIES files looked at, one file at most FILE_S, and all
# the decoding of one command (picking the session, reading it) within DECODE_S, from begin_decoding() on.
HEAD_TRIES, FILE_S, DECODE_S = 20, 10.0, 30.0
_until: list[float] = []         # the monotonic deadline begin_decoding() set; none: each call gets DECODE_S
# In memory only, for this process, by (path, mtime_ns, size), so that no file is decoded twice in one command: the
# lines of the compressed file a handoff is made from, and of other main sessions looked at (another folder of the same
# handoff, a worktree's main checkout, may pick one) up to KEEP_BYTES in all; the first line of every one looked at.
KEEP_BYTES = 64 * 1024 * 1024    # a rough bound: counted in characters of the lines kept, not in bytes of memory used
_lines: dict[tuple, tuple[list[str], str]] = {}
_heads: dict[tuple, dict] = {}


def begin_decoding(seconds: float = DECODE_S) -> None:
    """One command's decoding budget starts now (a handoff calls it once, before it looks for the session)."""
    _until[:] = [time.monotonic() + seconds]


def end_decoding() -> None:
    """The handoff is done: its deadline and everything kept in memory go (a later caller starts afresh)."""
    _until.clear()
    _lines.clear()
    _heads.clear()


def _decode(paths: list[Path], per_file: bool):
    """zstdlines results for these compressed files, in order, whole lines (every Codex line has a "type"), within
    what is left of the command's budget; `per_file`: one file gets at most FILE_S of it."""
    from . import zstdlines
    left = max(0.0, _until[0] - time.monotonic()) if _until else DECODE_S
    return zstdlines.iter_rollouts(paths, ('"type"',), limits=zstdlines.Limits(
        total_s=left, file_s=min(FILE_S, left) if per_file else left))


def _key(path: Path) -> tuple:
    try:
        st = os.stat(path)
    except OSError:                  # gone since the listing: never remembered as anything
        return str(path), None, None
    return str(path), st.st_mtime_ns, st.st_size


def _first(lines: list[str]) -> dict:
    """The session_meta payload of a Codex session's lines, {} without one."""
    try:
        e = loads_deep_safe(lines[0]) if lines else {}
        pl = (e.get("payload") or {}) if e.get("type") == "session_meta" else {}
    except (ValueError, AttributeError):
        return {}
    return pl if isinstance(pl, dict) else {}


def decoded_already(path: Path) -> bool:
    """Whether this compressed file's lines are in memory (the notes after a handoff use only those)."""
    try:
        return _key(path) in _lines
    except OSError:
        return False


def _codex_lines(path: Path) -> tuple[list[str], str]:
    """(the JSON lines, "" or why not all of them) of a plain or compressed (#904) Codex session file."""
    if not path.name.endswith(".zst"):
        return log_lines(path.read_text(encoding="utf-8", errors="replace")), ""
    key = _key(path)
    if key in _lines:
        return _lines[key]
    with contextlib.closing(_decode([path], per_file=False)) as rs:
        res = next(rs)
    got = (res.lines, "" if res.status == "ok" else res.why)
    if res.status != "fail":                 # a failure is not kept: a later try may have more time
        _lines[key] = got
    return got


CLAUDE_SLUG_MAX = 200     # Claude Code cuts a longer folder name to 200 characters plus "-<hash>" (seen on 2.1.309)


def long_path(p: Path, below: int = 0) -> Path:
    r"""Windows: a file `below` characters under p that passes the 260-character limit only opens with the \\?\
    prefix; shorter paths are left as they are."""
    s = str(p)
    if os.name != "nt" or s.startswith("\\\\") or len(str(p.resolve())) + below < 250:
        return p
    return Path("\\\\?\\" + str(p.resolve()))


def _slug(folder) -> str:
    return re.sub(r"[^A-Za-z0-9]", "-", str(folder))


def another_folder(cwd, root: Path, name: Callable[[str], str]) -> bool | None:
    """A tool names the folder of a project's conversations after its path (`name`), and two projects can get one name:
    was the conversation opened at `cwd` opened in another of these than `root`? None: that has another name (the
    conversation was brought here), or is no folder's. One that is gone or cannot be looked at is another, too: it may have
    been renamed to this one, but nothing says so, and the person can name the conversation."""
    try:
        if name(str(Path(cwd).resolve())) != name(str(root.resolve())):
            return None
        here, there = (os.path.normcase(Path(x).resolve()) for x in (root, cwd))
        if here == there:
            return False
        try:
            return not os.path.samefile(cwd, root)
        except OSError:
            return True
    except (OSError, ValueError, TypeError, RuntimeError):       # RuntimeError: a symlink loop (3.11, 3.12)
        return None


def of_another_folder(f: Path, root: Path) -> bool:
    """Was this Claude session opened in another project whose folder has the same name (another_folder), as the first record
    that can tell has it? One where no record names a folder may have been."""
    last = None
    try:
        with f.open("rb") as lines:
            for raw in itertools.islice(lines, 2000):
                try:
                    cwd = loads_deep_safe(raw.decode("utf-8", errors="replace")).get("cwd") if b'"cwd"' in raw else None
                except (ValueError, AttributeError):           # a record cut off, or no record
                    continue
                if cwd and cwd != last:
                    other = another_folder(cwd, root, lambda x: _slug(x).lower()[:CLAUDE_SLUG_MAX])
                    if other is not None:
                        return other
                    last = cwd
    except OSError:
        pass
    return last is None


def claude_project_dirs(root: Path, home: Path | None = None) -> list[Path]:
    """The folders Claude Code keeps root's sessions in: <projects>/<root, every non-alphanumeric a '-'>; a name
    longer than 200 characters is cut to 200 plus "-<hash>", so those are found by the first 200 (two projects that
    share them both match)."""
    from .config import claude_home
    slug = _slug(Path(root).resolve())
    base = long_path((home or claude_home()) / "projects", min(len(slug), CLAUDE_SLUG_MAX + 8) + 50)
    if len(slug) <= CLAUDE_SLUG_MAX:
        return [base / slug] if (base / slug).exists() else []
    head = slug[:CLAUDE_SLUG_MAX] + "-"
    try:
        return [d for d in base.iterdir() if d.is_dir() and (d.name == slug or d.name.startswith(head))]
    except OSError:
        return []


def claude_session_file(session: str, home: Path | None = None) -> Path | None:
    """A Claude session's file by its id, in whichever project folder it is."""
    from .config import claude_home
    base = (home or claude_home()) / "projects"
    hits = list(base.glob(f"*/{session}.jsonl"))
    if not hits and long_path(base, 260) != base:      # a session in a long-named folder: only seen with the prefix
        hits = list(long_path(base, 260).glob(f"*/{session}.jsonl"))
    return max(hits, key=lambda f: mtime(f) or 0.0) if hits else None          # one id in two folders: the one still written to


def _resolved(cwd) -> str:
    """A recorded folder as `here` is written: Windows may record a short 8.3 name (C:\\Users\\RUNNER~1\\...)."""
    if not cwd:
        return ""
    try:
        return str(Path(cwd).resolve()).lower().rstrip("\\/")
    except OSError:
        return str(cwd).lower().rstrip("\\/")


def find_session(agent: str, root: Path, exclude: set[str], session: str | None = None,
                 codex_home: Path | None = None, claude_home: Path | None = None,
                 since_mtime: float | None = None, unread: list | None = None,
                 compressed: bool = False) -> Path | None:
    """The newest main session of `agent` in this project folder (not a ccx sub-run, not a sub-agent).
    `since_mtime`: sessions last written before it are not considered (the newest come first, so the search
    stops there, and the first line of an older file is never read).
    `unread` gets the compressed Codex files that could have been the answer: newer than the file returned (all of
    them when none is), and named after `session` when one is asked for. Their project cannot be told unread.
    `compressed` (#904, #961; a command a person waits for, never a hook): archived_sessions/ is looked in too, and
    such a compressed file may be the answer: the one named after `session`, else the first of the newest HEAD_TRIES
    whose first line says this folder. The decoder cannot stop after the first line, so each is decoded whole, at most
    FILE_S each and all within the command's budget (begin_decoding); the one picked keeps its lines in memory for
    read_codex. Files not looked at, or not read, stay in `unread`.
    The adapter's `sessions` reader does the finding (#1199 step 4); None for a tool whose sessions ccx cannot read.
    `codex_home` / `claude_home`: that tool's own folder, as callers have always passed it (one of them is given)."""
    from . import sessions
    s = sessions.of(agent)
    if s is None:
        return None
    return s.find(root, exclude, session, home=codex_home or claude_home, since_mtime=since_mtime, unread=unread,
                  compressed=compressed)


def find_codex_session(root: Path, exclude: set[str], session: str | None = None, home: Path | None = None,
                       since_mtime: float | None = None, unread: list | None = None,
                       compressed: bool = False) -> Path | None:
    """find_session for Codex: its rollouts under <CODEX_HOME>/sessions (and archived_sessions)."""
    from .config import codex_home as xh
    from .usage import codex_headless, codex_spawned
    from .sessionmeta import header
    here = str(root.resolve()).lower().rstrip("\\/")

    def mine(meta: dict) -> bool:
        try:
            return (_resolved(meta.get("cwd")) == here and not codex_headless(meta)
                    and not codex_spawned(meta) and (meta.get("id") or meta.get("session_id")) not in exclude)
        except WRONG_FORM:                         # a header of a form this ccx does not know is nobody's (#1026)
            return False

    home, packed = home or xh(), []

    def wanted(newer_than: float) -> list:
        return sorted(((n, m, p) for n, m, p in packed if m > newer_than and m >= (since_mtime or 0) and (
            session in n if session else n.partition(".jsonl")[0][-36:] not in exclude)), key=lambda x: -x[1])

    def note(newer_than: float) -> Path | None:
        from . import zstdlines
        cands = wanted(newer_than)
        if compressed and cands and zstdlines.decoder_available() == "none":
            pass                                   # nothing can read them: all counted below
        elif compressed and cands and session:
            return cands[0][2]                     # named after it: no need to open it
        elif compressed and cands:
            look = [c[2] for c in cands[:HEAD_TRIES]]
            keys = [_key(p) for p in look]
            todo = [p for p, k in zip(look, keys) if k not in _heads and k not in _lines]
            with contextlib.closing(_decode(todo, per_file=True)) as rs:
                for i, (p, k) in enumerate(zip(look, keys)):
                    meta = _heads.get(k)
                    if meta is None and k in _lines:
                        meta = _first(_lines[k][0])
                    elif meta is None:
                        res = next(rs, None)       # the decoder reads the whole file: no early stop in it
                        lines, why = (res.lines, "" if res.status == "ok" else res.why) if res else ([], "none")
                        meta = _first(lines)
                        size = sum(len(x) for x in lines)
                        kept = sum(len(x) for v in _lines.values() for x in v[0])
                        if mine(meta) or (meta and not codex_headless(meta)
                                          and not codex_spawned(meta) and kept + size <= KEEP_BYTES):
                            _lines[k] = (lines, why)    # read_codex (or the next folder) uses it, not decoded again
                        if meta:
                            _heads[k] = meta
                    if mine(meta):
                        if unread is not None:
                            unread.extend(c[0] for c in cands[:i] if c)
                        return p
                    if meta and k in _heads:
                        cands[i] = None            # read, and someone else's: not a file left unread
        if unread is not None:
            unread.extend(c[0] for c in cands if c)
        return None

    for f in (_codex_sessions(home) if unread is None and not compressed
              else _codex_sessions(home, packed, compressed)):
        if since_mtime is not None:
            try:
                if f.stat().st_mtime < since_mtime:
                    break
            except OSError:                        # gone since the listing: skipped, as reading its first line was
                continue
        if session and session not in f.name:
            continue
        try:
            meta = header(f)
        except (OSError, ValueError):
            continue
        if session or mine(meta):
            return note(f.stat().st_mtime) or f
    return note(0.0)


def find_claude_session(root: Path, exclude: set[str], session: str | None = None, home: Path | None = None,
                        since_mtime: float | None = None, unread: list | None = None,
                        compressed: bool = False) -> Path | None:
    """find_session for Claude Code: <projects>/<folder slug>/<session>.jsonl (unread and compressed are about Codex's
    files and change nothing here)."""
    from .config import claude_home as ch
    cands = sorted((f for d in claude_project_dirs(root, home or ch()) for f in d.glob("*.jsonl")),
                   key=lambda f: f.stat().st_mtime, reverse=True)
    for f in cands:
        if session and f.stem == session:
            return f
        if not session and since_mtime is not None and f.stat().st_mtime < since_mtime:
            break
        if not session and f.stem not in exclude and not of_another_folder(f, root):
            return f
    # a session named by its id may have been opened in another folder (one further up, a project below)
    return claude_session_file(session, home) if session and re.fullmatch(r"[A-Za-z0-9_-]+", session) else None


def _git(root: Path, *args: str) -> str:
    try:
        r = subprocess.run([git_exe(root), *args], cwd=root, capture_output=True, text=True, timeout=20,
                           stdin=subprocess.DEVNULL, encoding="utf-8", errors="replace")
        return r.stdout.rstrip().lstrip("\n") if r.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def _first_sentence(t: str) -> str:
    t = " ".join(t.split())
    m = re.match(r"(.+?[.!?。！？])(\s|$)", t)
    return (m.group(1) if m else t)[:160]


_NUMBERED = re.compile(r"^\s*(\d{1,2})[.)、．]\s+(\S.*)$")


def plan_from_text(texts: list[str]) -> list[str]:
    """No plan tool was used: the numbered list (2+ items) in the agent's latest message that has one."""
    for t in reversed(texts or []):
        steps = [m.group(2).strip() for m in map(_NUMBERED.match, (t or "").splitlines()) if m]
        if len(steps) >= 2:
            return [redact_words(x)[:200] for x in steps[:15]]
    return []


def _plan_text(d: dict) -> str:
    if d["plan"]:
        return "\n".join(f"- [{'x' if p.get('status') == 'completed' else ' '}] {p.get('step')} ({p.get('status')})"
                         for p in d["plan"])
    steps = plan_from_text(d.get("texts") or [])
    if steps:
        return ("(no plan tool was used: the numbered list from its latest message that had one; which steps are "
                "done is not tracked)\n" + "\n".join(f"{i}. {x}" for i, x in enumerate(steps, 1)))
    return "(no plan list found in the transcript: judge from the sections below)"


_CONTINUE_WORDS = {"continue", "goon", "keepgoing", "resume", "carryon", "proceed", "continuefromwhereyoustopped",
                   "pickupwhereyouleftoff", "继续", "接着", "接着做", "继续做", "接着干", "继续干", "往下做", "继续往下做",
                   "接着往下做", "接着来", "继续下去", "接着上次", "接着上次的", "继续上次的", "continuewhereyouleftoff",
                   "goahead", "keepworking", "继续刚才的", "接着刚才的", "继续之前的", "接着之前的", "继续工作", "继续任务"}
_CONTINUE_LEADS = tuple(sorted(("please", "ok", "okay", "yes", "好的", "好吧", "好啊", "好呀", "好嘞", "好", "嗯", "那", "行", "请"),
                               key=len, reverse=True))   # longest first: "okay" before "ok"


def only_continue(text: str) -> bool:
    """#1694: a message that only asks to go on ("continue", "接着做"), which is not a goal."""
    t = re.sub(r"[\W_]+", "", (text or "").lower())
    for tail in ("please", "吧", "呀", "啊", "哈", "一下"):
        t = t.removesuffix(tail)
    for _ in range(2):                                   # "please continue", "好的，继续吧", "ok, please continue"
        lead = next((x for x in _CONTINUE_LEADS if t.startswith(x) and t[len(x):]), None)
        if t in _CONTINUE_WORDS or lead is None:
            break
        t = t[len(lead):]
    return len(text or "") <= 40 and t in _CONTINUE_WORDS


def goal_of(users: list[str]) -> int | None:
    """Index of the first message that is more than a request to go on; None when there is none."""
    return next((i for i, u in enumerate(users) if not only_continue(u)), None)


def build(d: dict, root: Path, path: Path, unfinished: str = "", max_chars: int = MAX_CHARS, runs: str = "",
          continued_from: tuple[str, str, str, bool] | None = None, on_disk: bool = True) -> str:
    """`on_disk` False: no git is started in `root`, and the part that says what is changed there is left out.
    `continued_from` = (tool, session id, its goal or '', read): where a session whose first message only asked to
    continue took its work from (#1694); `read` False = that session's file could not be read here."""
    users = [redact_words(u) for u in d["users"]]       # redact before any cut: a tail cut drops a token's prefix
    while len(users) > 2 and only_continue(users[-1]) and only_continue(users[-2]):
        users.pop()                               # tried again and again at a full limit: once says it (#1790)
    at = goal_of(users)
    if continued_from and continued_from[2]:
        tool, sid, was, _ = continued_from
        goal_head = f"## Goal (from {tool} session {sid}, which this session continued)"
        goal = redact_words(was) + (f"\n\nThis session's own first request beyond \"continue\": {users[at][:600]}"
                              if at else "")
    elif continued_from:
        tool, sid, _, read = continued_from
        goal_head = "## Goal (not in this session)"
        why = ("whose file ccx could not read here" if not read
               else "which only asked to continue too; ccx found no goal before it")
        goal = (f"Its first message only asks to continue; it continued {tool} session {sid}, {why}: "
                f"`ccx handoff --from-transcript {tool} --session {sid} --to any --print`"
                + (f"\n\nThis session's own first request beyond \"continue\": {users[at][:600]}" if at else ""))
    elif at is None and users:
        goal_head = "## Goal (not in this session)"
        goal = (f"Its first message only asks to continue (\"{' '.join(users[0].split())[:60]}\"); the goal is in "
                "the session it continued from, which ccx could not find. Ask the person, or check `git log` and "
                "the files below.")
    elif at:
        goal_head = "## Goal (the person's first message that is more than \"continue\")"
        goal = users[at]
    else:
        goal_head = "## Goal (the person's first message)"
        goal = users[0] if users else "(no user message found)"
    d = {**d, "final": redact_words(d["final"] or ""),
         "failed": [{**x, "cmd": redact(redact_words(str(x["cmd"])), *COMMAND_SECRETS), "out": redact_words(str(x["out"]))} for x in d["failed"]]}
    recent = users[-3:] if len(users) > 1 else []
    earlier = users[1:-3] if len(users) > 4 else []
    files = list(dict.fromkeys(d["files"]))
    status = _git(root, "status", "--short") if on_disk else ""
    stat = _git(root, "diff", "--stat") if on_disk else ""
    parts = [
        f"_Auto-assembled from the {d['agent']} session file by `ccx handoff --from-transcript` "
        f"({time.strftime('%Y-%m-%d %H:%M')}); the agent did not write it. Check before trusting: the files exist, "
        f"the tests named here pass, `git status` matches._",
        goal_head + "\n" + goal[:1200],
        "## Plan, as the agent last left it\n" + _plan_text(d),
        "## The person's recent messages\n" + ("\n".join(f"- {u[:600]}" for u in recent) or "(none)")
        + ("\n\nEarlier, first sentences only:\n" + "\n".join(f"- {_first_sentence(u)}" for u in earlier[-8:])
           if earlier else ""),
        "## Where it stopped (the agent's last conclusion)\n" + ((d["final"] or "(none)")[-1500:])
        + (f"\n\nAfter that it was cut off: {redact_words(d['cut_by'])[:200]}" if d.get("cut_by") else ""),
        "## Files it changed\n" + ("\n".join(f"- {f}" for f in files[-25:]) or "(none recorded)")
        + ("\n\nLast failed commands:\n" + "\n".join(f"- `{x['cmd'][:160]}` (exit {x['exit']}): {x['out'][-160:]}"
                                                     for x in d["failed"][-3:]) if d["failed"] else ""),
        *(["## On disk now\n```\n" + (status or "(clean or not a git repository)") + "\n```"
           + (f"\n```\n{stat}\n```" if stat else "")] if on_disk else []),
    ]
    if runs:
        parts.append("## ccx runs from this conversation (newest last)\n" + runs)
    if unfinished:
        parts.append("## Unfinished tasks\n" + unfinished)
    parts.append(f"## Full transcript\n`{path}` — open it for details; it is not copied here.")
    # near the top, where the one-page cut below never reaches (#904)
    if n := d.get("lines_not_read"):
        parts.insert(1, f"## {n} line(s) not read\n{n} line(s) of the session file are damaged, not written to their end or in a form this ccx does not know: "
                        "what they say is missing below. The rest was read.")
    if d.get("not_read_in_full"):
        parts.insert(1, f"## Not read in full\nThe session file could not be read in full ({d['not_read_in_full']}): "
                        "what is below may leave out parts of it.")
    if Path(path).name.endswith(".zst"):
        parts.insert(1, "_The session file is zstd-compressed: decompress a copy elsewhere first "
                        "(e.g. `zstd -dc FILE > copy.jsonl`) to read it._")
    text = redact_words("\n\n".join(parts))
    if len(text) > max_chars:                    # trim the long free-text parts first, keep the structure
        cut = len(text) - max_chars
        text = text.replace(goal[:1200], goal[:max(200, 1200 - cut)], 1)
        if len(text) > max_chars:
            tail = "\n\n… (trimmed to one page; see the full transcript)"
            text = text[:max_chars - len(tail)] + tail
    return text


def empty(d: dict) -> bool:
    """Code found nothing it recognises (a format it doesn't know): time for the model fallback."""
    return not (d["users"] or d["final"] or d["files"] or d["plan"])


MODEL_BRIEF = """Write a handoff for the next lead from a session file ccx's code could not read (unknown format).
File: {path} ({agent}, {size} KB). Read its last part first, then earlier parts only as needed; do not change it.
Write the handoff, at most one page, to {out} (create that one file, touch nothing else), with these sections:
## Goal  ## Plan (steps and status)  ## The person's recent messages  ## Where it stopped
## Files it changed and failed commands  ## Open questions
Facts from the file only; say Unknown where it doesn't tell. Never copy keys, tokens or passwords."""


def from_model(text: str, by: str, root: Path, path: Path, unfinished: str = "", max_chars: int = MAX_CHARS) -> str:
    status = _git(root, "status", "--short")
    parts = [f"_Written by {by} from the session file (`ccx handoff --from-transcript`, model fallback: the code "
             f"could not read its format; {time.strftime('%Y-%m-%d %H:%M')}). Check before trusting._",
             redact_words(text.strip())[:max_chars * 3 // 4],   # redact first: a cut must not leave a token body
             "## On disk now\n```\n" + (status or "(clean or not a git repository)") + "\n```"]
    if unfinished:
        parts.append("## Unfinished tasks\n" + unfinished)
    parts.append(f"## Full transcript\n`{path}`")
    out = redact_words("\n\n".join(parts))
    return out if len(out) <= max_chars else out[:max_chars - 20] + "\n\n… (trimmed)"
