"""The docs must not promise that every sub-agent's edits stay in the task folder (#644).

Claude's allow-list is not an OS sandbox (docs/threat-model.md), so each place that
talks about write mode has to name the difference between Codex and Claude.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FILES = ["docs/faq.md", "docs/faq.zh.md", "site/index.html", "site/zh/index.html",
         "SECURITY.md", "SECURITY.zh.md"]
OLD_PHRASES = ["Edits stay in the task's", "只能改任务所在的文件夹", "只能改任务工作目录里的文件"]


def _read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def test_no_unconditional_task_folder_claim():
    for rel in FILES:
        text = _read(rel)
        for phrase in OLD_PHRASES:
            assert phrase not in text, f"{rel} still says: {phrase}"


def test_each_place_separates_codex_and_claude():
    for rel in FILES:
        text = _read(rel)
        assert "Codex" in text and "Claude" in text, rel
        assert "--worktree" in text and "--mode read" in text, rel
        assert "sandbox" in text or "沙箱" in text, rel
