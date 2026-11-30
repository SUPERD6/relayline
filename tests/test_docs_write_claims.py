"""The docs must not promise that every sub-agent's edits stay in the task folder (#644).

Claude's allow-list is not an OS sandbox (docs/threat-model.md), so each place that
talks about write mode has to name the difference between Codex and Claude, and must
not say --worktree keeps the tree untouched for Claude.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FILES = ["docs/faq.md", "docs/faq.zh.md", "site/index.html", "site/zh/index.html",
         "SECURITY.md", "SECURITY.zh.md"]
OLD_PHRASES = ["Edits stay in the task's", "只能改任务所在的文件夹", "只能改任务工作目录里的文件",
               "those two options keep your tree untouched", "这两个选项不会动你的工作区"]
# Claude's read mode is an allow-list (at most partial deny rules, #672), not a write barrier (#650, #708).
READ_FILES = FILES + ["docs/features.md", "docs/features.zh.md", "docs/threat-model.md", "docs/threat-model.zh.md"]
READ_OLD_PHRASES = [
    "keeps your tree untouched", "`--mode read` 不会动你的工作区", "<code>--mode read</code> 不会动你的工作区",
    "`--mode read` / `--worktree` leave your working tree alone", "`--mode read` / `--worktree` 不动工作区",
    "Use `--mode read` or `--worktree` for code", "用 `--mode read` 或 `--worktree`",
    "use `--worktree` or `--mode read`", "use <code>--worktree</code> or <code>--mode read</code>",
    "请用 `--worktree` 或 `--mode read`", "请用 <code>--worktree</code> 或 <code>--mode read</code>",
    "or `--mode read` on a repo you do not trust",
]
# The write-mode passage in each file: the FAQ paragraph / <details> block, or the table row.
STARTS = ["Is it safe to let a sub-agent edit files", "让子智能体改文件安全吗",
          "Sub-agents, write mode", "子智能体·可写"]


def _read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def _passage(rel):
    # Paragraphs are split on blank lines; a table row or <details> block is one line.
    for block in re.split(r"\n\s*\n", _read(rel)):
        for line in block.splitlines():
            if any(s in line for s in STARTS):
                return line if line.lstrip().startswith(("|", "<")) else block
    raise AssertionError(f"{rel}: write-mode passage not found")


def test_no_unconditional_task_folder_claim():
    for rel in FILES:
        text = _read(rel)
        for phrase in OLD_PHRASES:
            assert phrase not in text, f"{rel} still says: {phrase}"


def test_write_passage_separates_codex_and_claude():
    for rel in FILES:
        p = re.sub(r"<[^>]+>", "", _passage(rel))
        assert "Codex" in p and "Claude" in p, rel
        assert "--worktree" in p and "--mode read" in p, rel
        assert "not a sandbox" in p or "不是沙箱" in p, rel
        assert "diff" in p, rel


def test_no_read_mode_untouched_claim():
    for rel in READ_FILES:
        text = _read(rel)
        for phrase in READ_OLD_PHRASES:
            assert phrase not in text, f"{rel} still presents --mode read as safe for untrusted code: {phrase}"


def test_read_mode_is_not_called_a_write_barrier_for_claude():
    for rel in READ_FILES:
        text = re.sub(r"<[^>]+>", "", _read(rel))
        zh = ".zh." in rel or rel.startswith("site/zh/")
        want = "不是写入屏障" if zh else "not a write barrier"
        assert want in text, rel


def test_no_reworded_read_mode_promise():
    pattern = re.compile(r"--mode read(</code>)?`?[^.。\n]{0,40}(untouched|alone|不会动|不动)")
    for rel in READ_FILES:
        assert not pattern.search(_read(rel)), rel
