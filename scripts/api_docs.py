"""The tables of docs/api.md and docs/api.zh.md, made from ccx/data/api.json, and the guard on its version.

    python scripts/api_docs.py                    write the tables
    python scripts/api_docs.py --check            exit 1 when they are not up to date
    python scripts/api_docs.py --base origin/main exit 1 when settled calls changed, since this branch left that one,
                                                  without a new version (CI does this for a pull request)
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from ccx import __version__, apispec  # noqa: E402

SPEC = "ccx/data/api.json"
START, END = "<!-- from ccx/data/api.json: python scripts/api_docs.py -->", "<!-- end -->"
SAY = {
    "en": {"calls": "The calls", "objects": "The objects", "words": "The words", "read": "asks", "write": "does",
           "anyone": "anyone", "person": "only you", "send": "you send", "get": "you get", "maybe": "may be missing",
           "nothing": "nothing", "field": "Field", "type": "Type", "means": "Meaning", "word": "Word",
           "call": "Call", "kind": "Kind", "who": "Who may",
           "stage": "Stage", "errors": "It may be turned down with", "yes": "It may ask for a yes",  "closed": "No word will be added", "open": "Words may be added", "trial": "trial", "settled": "settled"},
    "zh": {"calls": "调用", "objects": "对象", "words": "固定的词", "read": "问", "write": "办", "anyone": "谁都行", "person": "只有你",
           "send": "传什么", "get": "回什么", "maybe": "可能没有", "nothing": "什么都不用传", "field": "字段", "type": "类型",
           "means": "意思", "word": "词", "call": "调用", "kind": "种类", "who": "谁能用", "stage": "阶段", "errors": "可能回的错", "yes": "可能要你确认", "closed": "不会再加词", "open": "以后可能加词", "trial": "试用", "settled": "正式"}}


def cell(text: str) -> str:
    return text.replace("|", "\\|")


def kind(rule: dict, say: dict) -> str:
    return f"`{rule['type']}`" + (f", {say['maybe']}" if rule.get("optional") else "")


def table(fields: dict, lang: str) -> list[str]:
    say = SAY[lang]
    return [f"| {say['field']} | {say['type']} | {say['means']} |", "|---|---|---|",
            *(f"| `{n}` | {kind(r, say)} | {cell(r[lang])} |" for n, r in fields.items()), ""]


def tables(spec: dict, lang: str) -> str:
    say = SAY[lang]
    out = [f"## {say['calls']}", "", f"| {say['call']} | {say['kind']} | {say['who']} | {say['stage']} | {say['means']} |", "|---|---|---|---|---|"]
    out += [f"| [`{n}`](#{n}) | {say[c['kind']]} | {say[c['who']]} | {say[c['stage']]} | {cell(c[lang])} |" for n, c in spec["calls"].items()] + [""]
    for n, c in spec["calls"].items():
        out += [f"<a id=\"{n}\"></a>", "", f"### {n}", "", c[lang] + ("." if lang == "en" else "。"), ""]
        out += [f"{say['send']}:" if lang == "en" else f"{say['send']}：", "", *table(c["in"], lang)] if c["in"] else \
            [say["nothing"] + ("." if lang == "en" else "。"), ""]
        out += [f"{say['get']}:" if lang == "en" else f"{say['get']}：", "", *table(c["out"], lang)]
        sep, end = (": ", ".") if lang == "en" else ("：", "。")
        out += [say["errors"] + sep + ", ".join(f"`{x}`" for x in c["errors"]) + end
                + (f" {say['yes']}{sep}{', '.join(f'`{x}`' for x in c['confirm'])}{end}" if c["confirm"] else ""), ""]
    out += [f"## {say['objects']}", ""]
    for n, o in spec["objects"].items():
        out += [f"### `{n}`", "", o[lang] + ("." if lang == "en" else "。"), "", *table(o["fields"], lang)]
    out += [f"## {say['words']}", ""]
    for n, w in spec["words"].items():
        out += [f"### `word:{n}`", "", w[lang] + (". " if lang == "en" else "。") + say["closed" if w.get("closed") else "open"] + ("." if lang == "en" else "。"), "", f"| {say['word']} | {say['means']} |", "|---|---|",
                *(f"| `{k}` | {cell(v[lang])} |" for k, v in w["words"].items()), ""]
    return "\n".join(out)


def page(lang: str, spec: dict) -> tuple[Path, str, str]:
    file = ROOT / "docs" / ("api.md" if lang == "en" else "api.zh.md")
    text = file.read_text(encoding="utf-8")
    head, rest = text.split(START, 1)
    return file, text, f"{head}{START}\n\n{tables(spec, lang)}\n{END}{rest.split(END, 1)[1]}"


def git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8")


def against(base: str) -> str | None:
    """What is wrong with the version, compared with the file where this branch left `base`; None when nothing is, or when
    there was no such file."""
    left = git("merge-base", base, "HEAD")
    if left.returncode:
        sys.exit(f"{base}: no commit in common with it here, nothing was compared")
    at = left.stdout.strip()
    there = git("ls-tree", "--name-only", at, "--", SPEC)
    there.check_returncode()
    if not there.stdout:
        return None
    old = git("show", f"{at}:{SPEC}")
    old.check_returncode()
    return apispec.verdict(json.loads(old.stdout), apispec.load(), __version__)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--base")
    a = ap.parse_args()
    if a.base:
        why = against(a.base)
        print(f"{SPEC}: {why or 'the version fits'}")
        return int(bool(why))
    for late in (stale := apispec.overdue(apispec.load(), __version__)):
        print(f"{SPEC}: {late}")
    for lang in SAY:
        file, was, now = page(lang, apispec.load())
        if was != now:
            stale.append(file)
            if not a.check:
                file.write_text(now, encoding="utf-8", newline="\n")
            print(f"{file.relative_to(ROOT).as_posix()}: {'not up to date, run python scripts/api_docs.py' if a.check else 'written'}")
    return int(bool(stale and a.check))


if __name__ == "__main__":
    sys.exit(main())
