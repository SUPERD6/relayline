"""What ccx and its skills tell an agent to run has a file, not a quoted stand-in, where text of any length goes."""
import ast
import json
import re
from pathlib import Path

import pytest

from ccx.cli import build_parser

ROOT = Path(__file__).resolve().parent.parent
# "..." and its like where the text itself goes; not the value of an option such as --check "..."
INLINE = re.compile(r"""ccx (?:run|resume|reply|say|handoff|way|discuss) [^`\n]*?(?<!--check )(?<!--note )(?<!--next )"""
                    r""""(?:\.\.\.|\u2026|<[^">]*>|brief(?:\.\.\.)?|question|\u7b80\u62a5(?:\.\.\.)?|\u95ee\u9898"""
                    r"""|what [^">]*|[^">]*\u4ec0\u4e48)\"""")


def _said(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".json":
        return [v for part in json.loads(text).values() if isinstance(part, dict) for v in part.values() if isinstance(v, str)]
    if path.suffix == ".md":
        return [" ".join(text.split())]
    out = []
    for n in ast.walk(ast.parse(text)):
        if isinstance(n, ast.JoinedStr):
            out.append("".join(str(v.value) if isinstance(v, ast.Constant) else "X" for v in n.values))
        elif isinstance(n, ast.Constant) and isinstance(n.value, str):
            out.append(n.value)
    return out


def test_no_command_has_a_stand_in_for_text_in_quotes():
    files = [*sorted((ROOT / "ccx").rglob("*.py")), ROOT / "ccx" / "ui_static" / "strings.json", *sorted((ROOT / "skills").rglob("*.md"))]
    said = {f.relative_to(ROOT).as_posix(): INLINE.findall(t) for f in files for t in _said(f) if INLINE.search(t)}
    assert said == {}


@pytest.mark.parametrize("old", ['`ccx resume X "..."`', 'ccx run --to X --model X "<brief>"  (then', '`ccx reply <id> "..."`.]',
                                 'ccx run --proposal X --minutes ... [--check "CMD"] "<brief>"', '`ccx way --risk low "brief" [--check CMD]`',
                                 '`ccx discuss --confirmed "question" [', '`ccx resume X "what is left"`', '`ccx resume X "\u7f3a\u4ec0\u4e48"`',
                                 '`ccx handoff --by <you> --to <other> "\u2026"`'])
def test_it_finds_the_old_ones(old):
    assert INLINE.search(old)
    assert not INLINE.search('`ccx resume X --brief-file FILE --check "..."`')


@pytest.mark.parametrize("command", [
    "resume r1 --brief-file FILE --check CMD", "resume r1 --env-fixed --brief-file FILE --max-usd 1", "reply 1 --file FILE",
    "say --to codex --file FILE", "handoff --by codex --to claude --file FILE", "way --risk low --brief-file FILE",
    "way --preset p --dry-run --brief-file FILE", "discuss --dry-run --question-file FILE", "discuss --confirmed --question-file FILE",
    "run --proposal p1 --minutes 5 --brief-file FILE", "run --task t --step 1 --brief-file FILE", "run --tier T1 --brief-file FILE",
    "q add --plan FILE"])
def test_ccx_reads_each_of_them(command):
    build_parser().parse_args(command.split())
