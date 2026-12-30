"""A PR must not close an issue that stays open: one its body calls "Refs #N" (#903), or an umbrella issue.

Only made-up strings, a throwaway local git repo and a made-up GitHub on this machine: nothing here calls GitHub.
"""
from __future__ import annotations

import http.server
import importlib.util
import json
import re
import shutil
import subprocess
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("check_closing_keywords", ROOT / "scripts" / "check_closing_keywords.py")
ck = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ck)

REPO = "owner/project"
KEYWORDS = ["close", "closes", "closed", "fix", "fixes", "fixed", "resolve", "resolves", "resolved"]


def conflicts(title="chore: x", body="Refs #12", commits=(), repo=REPO):
    return ck.find_conflicts(title, body, list(commits), repo)


def places(found):
    return [(c.place, c.number) for c in found]


@pytest.mark.parametrize("word", KEYWORDS)
@pytest.mark.parametrize("spell", [str.lower, str.upper, str.capitalize])
def test_every_keyword_in_any_case(word, spell):
    assert places(conflicts(title=f"feat: y ({spell(word)} #12)")) == [("PR title", 12)]


@pytest.mark.parametrize("phrase", [
    "Fixes: #12", "CLOSES: #12", "resolves :#12", "Fixes   #12", "Fixes\t#12", "Fixes owner/project#12",
    "fixes Owner/Project#12", "closes: OWNER/PROJECT#12", "(Fixes #12)", "修复。Fixes #12，其余不动", "Fixes #12.",
    "这次fixes #12了", "hot-fix #12", "this does not fix #12",
])
def test_closing_spellings(phrase):
    assert places(conflicts(commits=[("abc1234", f"subject\n\n{phrase}\n")])) == [("commit abc1234", 12)]


@pytest.mark.parametrize("phrase", [
    "Fixes other/project#12", "Fixes owner/elsewhere#12", "Fixes #120", "Fixes #1", "Refs #12", "see #12",
    "prefix #12", "suffixes #12", "fixing #12", "Fixes#12", "Fixes the bug in #12", "Fixes #12abc", "(#12)",
    # the number must be on the same line as the keyword
    "Fixes\n#12", "Fixes:\n#12", "Fixes\r\n#12", "Fixes\n\n#12", "a small fix\n#12 is the follow-up",
])
def test_not_a_closing_reference_to_12(phrase):
    assert conflicts(title=phrase, commits=[("abc1234", phrase)]) == []


@pytest.mark.parametrize("body", [
    "Refs #12", "refs #12", "REFS: #12", "Ref #12", "Refs：#12", "Refs owner/project#12", "Refs Owner/Project#12",
    "Refs #12（不关闭：还有一项没实测）", "只修了一部分。\r\nRefs #12\r\n", "Refs #3, #12", "Refs #3、#12",
    "Refs #3 #12", "Refs #3 and #12", "Refs #3，#4 和 #12",
    "Refs #3 / #12", "Refs #3/#12", "Refs #3; #12", "Refs #3；#12", "Ref. #12", "Refs. #3 / #12",
])
def test_refs_spellings_in_the_body(body):
    assert places(conflicts(title="Fixes #12", body=body)) == [("PR title", 12)]


@pytest.mark.parametrize("body", [
    "", None, "Fixes #12", "see #12", "#12", "Refs other/project#12", "Refs #120", "Refs #3. See #12", "xrefs #12",
    # the number must be on the same line as "Refs"
    "改了 git refs\n#12 另说", "Refs\r\n#12", "Refs:\n#12", "Refs\n: #12", "Ref.\n#12", "Refs\n\n#12",
])
def test_body_without_refs_to_12(body):
    assert conflicts(title="Fixes #12", body=body) == []


def test_fixes_and_refs_for_the_same_number_in_the_body():
    body = "Fixes #12\n\nRefs #12"
    # The body alone is not this check's business (it only reads title and commits against the body's Refs) ...
    assert conflicts(body=body) == []
    # ... but a title or commit that closes a number the body also calls Refs is still reported.
    assert places(conflicts(title="Fixes #12", body=body)) == [("PR title", 12)]


def test_a_pr_without_any_closing_word_or_fixes_passes():
    assert conflicts(title="docs: status", body="Refs #528", commits=[("abc1234", "docs: status (Refs #528)")]) == []


def test_fixes_in_body_title_and_commit_passes():
    assert conflicts(title="fix: y (Fixes #12)", body="Fixes #12\n\nRefs #13",
                     commits=[("abc1234", "fix: y (Fixes #12)\n\nRefs #13")]) == []


def test_every_place_and_number_is_named():
    found = conflicts(title="fix: a (Fixes #12)", body="Refs #12\nRefs #13",
                      commits=[("aaaaaaa", "fix: a (Fixes #12)"), ("bbbbbbb", "docs: note (Refs #12)"),
                               ("ccccccc", "fix: b\n\ncloses #13, resolves owner/project#12, fixes #14")])
    assert places(found) == [("PR title", 12), ("commit aaaaaaa", 12), ("commit ccccccc", 13),
                             ("commit ccccccc", 12)]
    assert found[0].text == "Fixes #12"


LABELS = {12: ["P2", "umbrella 总单"], 13: ["bug"], 14: []}


def umbrellas(title="chore: x", body="", commits=(), asked=None):
    def labels_of(number):
        if asked is not None:
            asked.append(number)
        return LABELS[number]
    return places(ck.find_umbrellas(title, body, list(commits), REPO, labels_of))


def test_an_umbrella_issue_is_never_closed_wherever_the_word_stands():
    assert umbrellas(title="fix: a (Fixes #12)", body="Closes: owner/project#12",
                     commits=[("aaaaaaa", "fix: a\n\nresolves #12")]) == [
        ("PR title", 12), ("PR body", 12), ("commit aaaaaaa", 12)]


def test_other_issues_may_be_closed_and_each_is_looked_up_once():
    asked = []
    assert umbrellas(title="fix: a (Fixes #13)", body="Fixes #13\nFixes #14\nRefs #12, the third line",
                     commits=[("aaaaaaa", "fix: a (Fixes #13)")], asked=asked) == []
    assert sorted(asked) == [13, 14]


@pytest.mark.parametrize("body", [
    None, "", "Refs #12", "Fixes other/project#12",
    "Refs #12 <!-- never write Fixes #12 here -->", "<!-- several\nlines: Fixes #12\n--> done",
    "Refs #12, not ``Fixes #12``", "~~~\nFixes #12\n~~~", "````\n```\nFixes #12\n```\n````", "- a\n\n    ```\n    Fixes #12\n    ```",
    "```\r\nFixes #12\r\n```\r\nRefs #12\r\n", "<!-- Fixes\r\nFixes #12 -->\r\nRefs #12",
    "Fixes https://github.com/other/project/issues/12",
    "Refs #12, not `Fixes #12`", "```\nFixes #12\n```\nRefs #12",
])
def test_a_body_that_does_not_close_the_umbrella_issue(body):
    asked = []
    assert umbrellas(body=body, asked=asked) == [] and asked == []


@pytest.mark.parametrize("before", [
    "- a\n <!-- hint -->\n", "- a\n  <!-- hint -->\n", "- a\n   <!-- hint -->\n", "  <!-- hint\n  more -->\n",
    "```ccx run``` is quiet\n", "```ccx run``` is quiet\n\n```\ncode\n```\n", "```\ncode\n```\n", "```sh\r\ncode\r\n```\r\n",
    "- ```sh\n  cmd\n  ```\n\n", "1. ```sh\n   cmd\n   ```\n\n", "- * ~~~\n    cmd\n    ~~~\n",
    "a stray <!-- in the text\n\n", "<!-- never closed\n", "a stray ` in the text\n",
])
@pytest.mark.parametrize("after", ["", "\n\n<!-- hint -->\n", "\r\n\r\n`code` <!-- hint -->",
                                   "\n\n```\nlog\n```\n", "\n\n~~~\nlog\n~~~\n"])
def test_what_stands_before_or_after_never_hides_a_closing_word(before, after):
    assert umbrellas(body=f"{before}Fixes #12{after}") == [("PR body", 12)]


def test_a_comment_or_code_does_not_hide_the_words_after_it():
    assert umbrellas(body="```\nnever closed\nFixes #12") == [("PR body", 12)]
    assert umbrellas(body="<!-- hint --> Fixes #12") == [("PR body", 12)]
    assert umbrellas(body="it wraps the text in ``` fences\nFixes #12") == [("PR body", 12)]
    assert umbrellas(body="a stray <!-- in the text\nFixes #12") == [("PR body", 12)]
    assert umbrellas(body="```\ncode\n```\nFixes #12\n```\nmore\n```") == [("PR body", 12)]
    assert umbrellas(body="`ccx run` is quiet again.\n\nFixes #12, see `ccx show`") == [("PR body", 12)]


@pytest.mark.parametrize("ref", [
    "https://github.com/owner/project/issues/12", "https://github.com/Owner/Project/issues/12", "GH-12", "gh-12",
])
def test_an_address_or_gh_number_counts_like_a_number(ref):
    assert umbrellas(body=f"Fixes {ref}") == [("PR body", 12)]
    assert places(conflicts(title=f"Fixes {ref}", body="Refs #12")) == [("PR title", 12)]
    assert places(conflicts(title="Fixes #12", body=f"Refs {ref}")) == [("PR title", 12)]


@pytest.mark.parametrize("label,umbrella", [
    ("umbrella 总单", True), ("umbrella", True), ("Umbrella: queue", False), ("no umbrella", False), ("", False),
])
def test_which_label_makes_an_umbrella_issue(label, umbrella):
    assert bool(ck.find_umbrellas("Fixes #12", "", [], REPO, lambda n: [label])) is umbrella


def test_the_templates_own_words_pass():
    template = (ROOT / ".github" / "PULL_REQUEST_TEMPLATE.md").read_text(encoding="utf-8")
    assert "Fixes # <!--" in template and "Review tier:" in template
    assert umbrellas(body=template, asked=[]) == []
    assert umbrellas(body=template.replace("Fixes # ", "Fixes #12 ")) == [("PR body", 12)]
    assert conflicts(title="Fixes #12", body=template) == []


def test_the_label_the_issue_forms_set_is_spelled_the_same_in_both():
    for name in ("bug.yml", "feature.yml"):
        text = (ROOT / ".github" / "ISSUE_TEMPLATE" / name).read_text(encoding="utf-8")
        assert '"needs-triage 待分类"]' in text and "umbrella 总单" in text, name


@pytest.fixture
def github(monkeypatch):
    """A GitHub on this machine that knows LABELS; answers[number] replaces the answer for one issue."""
    asked, answers = [], {}
    monkeypatch.setattr(ck, "PAUSE_S", 0)

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            asked.append((self.path, self.headers.get("Authorization")))
            number = int(self.path.rsplit("/", 1)[1])
            given = answers.get(number)
            code, body = (given.pop(0) if isinstance(given, list) else given) or (
                (200, json.dumps({"labels": [{"name": x} for x in LABELS[number]]})) if number in LABELS else (404, "{}"))
            self.send_response(code)
            if body == "cut off":
                self.send_header("Content-Length", "1000")
            self.end_headers()
            self.wfile.write(body.encode("utf-8"))

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv("GITHUB_API_URL", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setenv("GITHUB_TOKEN", "made-up")
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    yield asked, answers
    server.shutdown()
    server.server_close()
    thread.join(10)


def _git(cwd, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false",
                           *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8", check=True).stdout


@pytest.fixture
def branch(tmp_path, monkeypatch):
    """A repo with a "main" commit that closes #12 and a feature branch on top of it."""
    if not shutil.which("git"):
        pytest.skip("git is not installed")
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "commit", "-q", "--allow-empty", "-m", "old work (Fixes #12)")
    base = _git(tmp_path, "rev-parse", "HEAD").strip()
    monkeypatch.chdir(tmp_path)
    for name in ("PR_TITLE", "PR_BODY", "BASE_REF", "HEAD_SHA", "GITHUB_REPOSITORY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GITHUB_REPOSITORY", REPO)
    monkeypatch.setenv("BASE_REF", base)

    def commit(message):
        _git(tmp_path, "commit", "-q", "--allow-empty", "-m", message)
        monkeypatch.setenv("HEAD_SHA", _git(tmp_path, "rev-parse", "HEAD").strip())
        return _git(tmp_path, "rev-parse", "--short=9", "HEAD").strip()
    return commit


def test_main_fails_and_names_the_commit(branch, github, monkeypatch, capsys):
    sha = branch("feat: part one\n\n部分完成。\nFixes #12")
    branch("docs: more")
    monkeypatch.setenv("PR_TITLE", "feat: part one")
    monkeypatch.setenv("PR_BODY", "Refs #12")
    assert ck.main() == 1
    out = capsys.readouterr().out
    assert f"commit {sha}" in out and "#12" in out and "Fixes #12" in out
    assert "部分完成" not in out        # only the matched words are echoed, never free text from a commit


def test_main_passes_and_ignores_commits_already_on_the_base(branch, monkeypatch, capsys):
    branch("docs: note (Refs #12)")
    monkeypatch.setenv("PR_TITLE", "docs: note")
    monkeypatch.setenv("PR_BODY", "Refs #12")
    assert ck.main() == 0
    assert "1 commit message" in capsys.readouterr().out


def test_main_does_not_pass_when_the_commits_cannot_be_read(branch, monkeypatch):
    branch("docs: note")
    monkeypatch.setenv("BASE_REF", "no-such-ref")
    monkeypatch.setenv("PR_TITLE", "docs: note")
    monkeypatch.setenv("PR_BODY", "Refs #12")
    assert ck.main() == 2


def test_main_needs_its_variables(monkeypatch):
    for name in ("BASE_REF", "HEAD_SHA", "GITHUB_REPOSITORY"):
        monkeypatch.delenv(name, raising=False)
    assert ck.main() == 2


def _pr(monkeypatch, title, body):
    monkeypatch.setenv("PR_TITLE", title)
    monkeypatch.setenv("PR_BODY", body)


def test_main_fails_when_the_body_would_close_an_umbrella_issue(branch, github, monkeypatch, capsys):
    branch("fix: one line")
    _pr(monkeypatch, "fix: one line", "一条小毛病\n\nFixes #12\nFixes #13")
    assert ck.main() == 1
    out = capsys.readouterr().out
    assert 'PR body: "Fixes #12" would close #12, an umbrella issue' in out and "#13" not in out
    assert "小毛病" not in out and "made-up" not in out
    assert sorted(github[0]) == [(f"/repos/{REPO}/issues/{n}", "Bearer made-up") for n in (12, 13)]


def test_main_passes_and_asks_nothing_without_a_closing_keyword(branch, github, monkeypatch):
    branch("fix: one line (Refs #12)")
    _pr(monkeypatch, "fix: one line", "Refs #12, the third line")
    assert ck.main() == 0 and github[0] == []


def test_main_passes_for_an_issue_that_does_not_exist(branch, github, monkeypatch):
    branch("fix: x")
    _pr(monkeypatch, "fix: x", "Fixes #99")
    assert ck.main() == 0


@pytest.mark.parametrize("answer", [(500, "{}"), (403, "{}"), (200, "not json"), (200, "[]"), (200, "{}"),
                                    (200, "cut off")])
def test_main_does_not_pass_when_github_cannot_say(branch, github, monkeypatch, capsys, answer):
    branch("fix: x")
    github[1][13] = answer
    _pr(monkeypatch, "fix: x", "Fixes #13")
    assert ck.main() == 2
    assert "cannot check for umbrella issues" in capsys.readouterr().out


@pytest.mark.parametrize("first", [(502, "{}"), (200, "cut off")])
def test_main_asks_once_more_after_a_bad_moment(branch, github, monkeypatch, first):
    branch("fix: x")
    github[1][13] = [first, (200, '{"labels": []}')]
    _pr(monkeypatch, "fix: x", "Fixes #13")
    assert ck.main() == 0 and len(github[0]) == 2


def test_main_still_reports_the_contradiction_when_github_cannot_say(branch, github, monkeypatch, capsys):
    branch("fix: x")
    github[1][12] = (500, "{}")
    _pr(monkeypatch, "fix: x (Fixes #12)", "Refs #12")
    assert ck.main() == 1
    assert "but the PR body says Refs #12" in capsys.readouterr().out


def _workflow() -> str:
    return (ROOT / ".github" / "workflows" / "hygiene.yml").read_text(encoding="utf-8")


def _jobs(text: str) -> dict[str, str]:
    """Job name -> its lines (whole-line comments dropped), for the two-space-indented jobs of a workflow."""
    code = re.sub(r"^\s*#.*\n", "", text.split("\njobs:\n", 1)[1], flags=re.M)
    parts = re.split(r"^  ([\w-]+):\n", code, flags=re.M)
    return dict(zip(parts[1::2], parts[2::2]))


def _run_blocks(text: str) -> list[str]:
    """The script of every "run:" key: its value and all lines indented deeper than the key (a "run: |" block)."""
    lines = text.splitlines()
    blocks = []
    for i, line in enumerate(lines):
        m = re.match(r"(\s*(?:- )?)run:(.*)", line)
        if not m:
            continue
        block = [m.group(2)]
        for follow in lines[i + 1:]:
            if follow.strip() and len(follow) - len(follow.lstrip()) <= len(m.group(1)):
                break
            block.append(follow)
        blocks.append("\n".join(block))
    return blocks


@pytest.mark.parametrize("yml", [
    "      - run: echo '${{ github.event.pull_request.title }}'\n",
    "      - run: |\n          set -e\n\n          echo '${{ github.event.pull_request.body }}'\n",
    "      - name: x\n        run: >-\n          echo\n          ${{ github.event.pull_request.head.ref }}\n",
    "      - run:\n          echo ${{ github.event.pull_request.title }}\n",
])
def test_run_blocks_see_multi_line_scripts(yml):
    assert any("${{ github.event.pull_request." in block for block in _run_blocks(yml))


def test_run_blocks_stop_at_the_next_key():
    yml = "      - run: |\n          echo hi\n        env:\n          T: ${{ github.event.pull_request.title }}\n"
    assert _run_blocks(yml) == [" |\n          echo hi"]


def test_hygiene_groups_main_by_commit_and_cancels_only_on_other_refs():
    block = _workflow().split("\nconcurrency:\n", 1)[1].split("\njobs:", 1)[0]
    settings = [line.partition("#")[0].rstrip() for line in block.splitlines()]
    assert "  group: hygiene-${{ github.ref == 'refs/heads/main' && github.sha || github.ref }}" in settings
    assert "  cancel-in-progress: ${{ github.ref != 'refs/heads/main' }}" in settings


def test_workflow_passes_pr_text_through_the_environment():
    text = _workflow()
    assert "PR_TITLE: ${{ github.event.pull_request.title }}" in text
    assert "PR_BODY: ${{ github.event.pull_request.body }}" in text
    assert "edited" in text             # editing the title or body runs the check again
    assert any("scripts/check_closing_keywords.py" in block for block in _run_blocks(text))
    assert not [block for block in _run_blocks(text) if "${{" in block]


def test_the_check_has_its_own_job_apart_from_the_required_one():
    # "personal-data" is a required status check: this check must not ride in it, nor stop its scan.
    jobs = _jobs(_workflow())
    assert set(jobs) == {"personal-data", "closing-keywords"}
    assert "check_closing_keywords" not in jobs["personal-data"] and "fetch-depth" not in jobs["personal-data"]
    assert "if: github.event_name == 'pull_request'" in jobs["closing-keywords"]
    assert "fetch-depth: 0" in jobs["closing-keywords"]
    assert "      contents: read\n      issues: read" in jobs["closing-keywords"] and "write" not in jobs["closing-keywords"]
    assert "GITHUB_TOKEN" not in jobs["personal-data"]
    assert "run: python scripts/check_closing_keywords.py" in jobs["closing-keywords"]
    assert "needs:" not in _workflow()
