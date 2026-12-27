"""Check the getting-started commands and the limits described alongside them (#2168)."""
import re
import shlex
from pathlib import Path

import pytest

from ccx.cli import parse

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(params=["README.md", "README.zh.md", "docs/install.md", "docs/install.zh.md"])
def page(request):
    return (ROOT / request.param).read_text(encoding="utf-8")


def example(page, prefix):
    for paragraph in re.split(r"\n\s*\n|\n- ", page):
        for cmd in re.findall(r"`(ccx [^`\n]+)`", paragraph):
            if cmd.startswith(prefix):
                return parse(shlex.split(cmd)[1:]), " ".join(paragraph.split())
    pytest.fail(f"Missing example: {prefix}")


def test_first_write_explains_how_to_retry(page):
    held, text = example(page, "ccx held ")
    assert held.path and held.kind == "first" and held.ok
    assert "[y/N]" in text and re.search("script|脚本", text)
    assert "--bg" in text
    assert "Windows Hello" in text
    assert re.search("does not start|won't start|不会启动|不会开始", text, re.I)
    assert re.search("retry|rerun|重试|重新|再派", text, re.I)


def test_uninstall_previews_before_removal(page):
    removal, text = example(page, "ccx uninstall --apply")
    assert removal.apply and not parse(["uninstall"]).apply
    assert re.search(r"`ccx uninstall`[^.。]*?(preview|dry run|预览|列出)", text, re.I)


def test_accept_is_local_even_on_protected_branches(page):
    accept, text = example(page, "ccx q accept ")
    assert accept.into_protected and accept.ids
    assert re.search("local|本地|本机", text, re.I)
    assert re.search("does not push|never pushes|不推送|不会推送", text, re.I)
    assert re.search("push .*yourself|本人推送|自己推送", text, re.I)
