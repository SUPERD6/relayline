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
