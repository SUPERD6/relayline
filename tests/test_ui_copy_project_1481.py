"""Copy-only drafts need a current project. No model, command, person prompt or board post."""
import json
import os
from unittest import mock

import pytest

from ccx import settings, ui
from test_ui import linked_worktree, put_run
from test_ui_agent_mode_1356 import agent_words, server  # noqa: F401 - loopback fixture
from test_ui_runs import HeadlessBrowser, request


@pytest.fixture
def project(server, tmp_path, monkeypatch):
    monkeypatch.setattr(server, "observe_runs", lambda: None)
    monkeypatch.setattr(ui.personcheck, "status", lambda: {"available": False, "why": "not_built"})
    settings.set_setting(server.p, "ui.agent_friendly", "on")
    root = tmp_path / "one project"
    (root / ".git").mkdir(parents=True)
    (root / ".ccx").mkdir()
    message = {"id": 7, "from": "codex", "to": "all", "thread": "db", "text": "@person Which DB?"}
    (root / ".ccx" / "board.jsonl").write_text(json.dumps(message) + "\n", encoding="utf-8")
    put_run(server.p.hub, "one", root)
    return root


def test_only_shown_projects_and_their_own_messages(server, project, tmp_path, monkeypatch):
    other = tmp_path / "outside"
    (other / ".git").mkdir(parents=True)
    put_run(server.p.hub, "outside", other)
    server.project = project
    data = request(server, "/api/data")[1]
    selected, = data["projects"]
    route = "/api/copy-project/" + selected["id"]
    assert request(server, route, token=False)[0] == 403
    assert isinstance(selected["copy_version"], str) and len(selected["copy_version"]) == 64
    assert request(server, route) == (200, {"id": selected["id"], "path": selected["path"],
                                            "copy_version": selected["copy_version"]})
    assert request(server, route + "/7")[1]["thread"] == "db"
    for invalid in ("/api/copy-project/" + ui.project_key(other), route + "/8", "/api/copy-project/not-a-project"):
        code, out = request(server, invalid)
        assert code in (200, 404) and "path" not in out
    # A missing board cannot borrow the task's folder. Neither can a file at the old path.
    (project / ".ccx").rename(project / "old-board")
    assert request(server, route + "/7") == (200, {})
    assert request(server, route)[1]["path"] == selected["path"]
    project.rename(project.with_name("aside"))
    project.write_text("not a directory", encoding="utf-8")
    assert request(server, route) == (200, {})

    is_dir = type(project).is_dir

    def denied(path):
        if path == project:
            raise PermissionError("private file details")
        return is_dir(path)

    monkeypatch.setattr(type(project), "is_dir", denied)
    assert request(server, route) == (200, {})


@pytest.mark.parametrize("change", ["sender", "tail", "ambiguous"])
def test_same_number_and_thread_do_not_prove_message_identity(server, project, change):
    board = project / ".ccx" / "board.jsonl"
    data = request(server, "/api/data")[1]
    shown, = data["conversations"]
    route = "/api/copy-project/" + shown["id"] + "/7"
    assert request(server, route)[1]["thread"] == "db"
    entries = [json.loads(board.read_text(encoding="utf-8"))]
    if change == "ambiguous":
        entries.append(dict(entries[0], text="@person New message"))
    elif change == "sender":
        entries[0]["from"] = "claude"
    else:
        entries[0]["text"] += "\nDifferent details after the same first line"
    board.write_text("".join(json.dumps(e) + "\n" for e in entries), encoding="utf-8")
    assert request(server, route) == (200, {})


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
@pytest.mark.parametrize("lang", ["zh", "en"])
def test_refreshed_board_does_not_transfer_a_reply_to_a_new_question(page, project, server, lang):
    evaluate = page.evaluate
    evaluate("fill('#decisions textarea', 'First draft')")
    page.wait_for("commands().length === 1")
    board = project / ".ccx" / "board.jsonl"
    msg = json.loads(board.read_text(encoding="utf-8"))
    msg["text"] += "\nAnother question after the same title"
    board.write_text(json.dumps(msg) + "\n", encoding="utf-8")
    # A second page refreshes the server's lookup first. The old page must still check its own message.
    data = request(server, "/api/data")[1]
    assert "Another question" not in json.dumps(data["conversations"])
    evaluate("fill('#decisions textarea', 'Edited first draft')")
    page.wait_for("document.querySelector('#decisions article div > :is(p,pre)') !== null")
    assert evaluate("commands()") == []
    evaluate("refresh.click()")
    page.wait_for("!refresh.disabled && document.querySelectorAll('#decisions textarea').length === 2")
    assert evaluate("[...document.querySelectorAll('#decisions textarea')].map(x => x.value)") == [
        "", "Edited first draft"]
    evaluate("fill('#decisions textarea', 'New answer')")
    page.wait_for("commands().length === 1")
    assert "New answer" in evaluate("commands()[0]") and "first draft" not in evaluate("commands()[0]")


def test_scoped_task_never_falls_back_to_the_main_checkout(server, project):
    linked = linked_worktree(project, "topic")
    put_run(server.p.hub, "topic", linked)
    server.project = linked
    (project / ".ccx").rename(linked / ".ccx")
    data = request(server, "/api/data")[1]
    task, = data["projects"]
    board, = data["conversations"]
    task_route = "/api/copy-project/" + task["id"]
    reply_route = "/api/copy-project/" + board["id"] + "/7"
    assert task["id"] != board["id"]
    assert request(server, task_route)[1]["cwd"] == str(linked.resolve())
    # Without its own context, the command-line reply could go to the main checkout.
    assert request(server, reply_route) == (200, {})
    (linked / ".ccx" / "context.md").write_text("topic", encoding="utf-8")
    assert request(server, reply_route)[1]["path"] == str(linked.resolve())
    linked.rename(linked.with_name("aside"))
    assert request(server, task_route) == (200, {})
    assert request(server, reply_route) == (200, {})


@pytest.fixture
def page(server, project, tmp_path, lang, monkeypatch):
    settings.set_setting(server.p, "ui.lang", lang)
    refused = mock.Mock(side_effect=AssertionError("copy-only must not execute or post"))
    for owner, attr in ((ui, "execute"), (ui, "execute_chat"), (ui.board, "post")):
        monkeypatch.setattr(owner, attr, refused)
    browser = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path / "profile")
    try:
        browser.call("Page.navigate", {"url": server.url})
        browser.wait_for("!!document.querySelector('#decisions textarea') && !!document.querySelector('#draft')")
        assert browser.evaluate("document.documentElement.lang") == lang
        browser.evaluate("""
            window.fill = (selector, text) => {
              const el = document.querySelector(selector);
              el.value = text;
              el.dispatchEvent(new Event('input', {bubbles:true}));
            };
            window.commands = () => [...document.querySelectorAll('#compose pre, #decisions pre')]
              .map(el => el.textContent);
            true
        """)
        yield browser
        assert browser.evaluate("!document.querySelector('#compose button, #decisions button, #preview button')")
        refused.assert_not_called()
    finally:
        browser.close()


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
@pytest.mark.parametrize("lang", ["zh", "en"])
def test_moved_folder_on_open_page_and_refresh(page, project, lang):
    evaluate = page.evaluate
    evaluate("fill('#draft', 'Read this'); fill('#decisions textarea', 'SQLite')")
    page.wait_for("commands().length === 3")
    cwd = project.resolve().as_posix()
    assert sorted(evaluate("commands()")) == sorted([
        f'ccx run --to codex --mode read --cwd "{cwd}" -- "Read this"',
        f'ccx run --to claude --mode read --cwd "{cwd}" -- "Read this"',
        f'ccx reply --cwd "{cwd}" 7 -- "SQLite"',
    ])
    project.rename(project.with_name("aside"))
    evaluate("fill('#draft', 'Read again'); fill('#decisions textarea', 'Postgres')")
    page.wait_for("['#compose', '#decisions article'].every(s => document.querySelector(s + ' div > :is(p,pre)'))")
    stale = evaluate("commands()")
    evaluate("refresh.click()")
    page.wait_for("!refresh.disabled && !!document.querySelector('#compose div > :is(p,pre)')")
    assert (stale, evaluate("commands()")) == ([], [])
    assert evaluate("draft.value") == "Read again"
    assert evaluate("document.querySelector('#decisions textarea').value") == "Postgres"
    words = agent_words()[lang]
    for section in ("compose", "decisions"):
        content = evaluate(f"{section}.innerText")
        assert words["af_not_you"] in content and words["af_copy_unavailable"] in content


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
@pytest.mark.parametrize("lang", ["en"])
def test_late_checks_cannot_restore_old_commands(page, project, server):
    other = project.with_name("other")
    (other / ".git").mkdir(parents=True)
    put_run(server.p.hub, "other", other)
    evaluate = page.evaluate
    evaluate("refresh.click()")
    page.wait_for("!refresh.disabled && document.querySelectorAll('#project option').length === 2")
    evaluate("""
        window.original = fetch;
        window.checks = [];
        window.pauseNext = true;
        window.fetch = async (url, opts) => {
          if (!url.startsWith('/api/copy-project/')) return original(url, opts);
          checks.push([url, opts.body || '']);
          if (!pauseNext) return original(url, opts);
          pauseNext = false;
          const result = await original(url, opts);
          return new Promise(resolve => window.release = () => {
            delete window.release;
            resolve(result);
            return new Promise(done => requestAnimationFrame(() => requestAnimationFrame(() => done(true))));
          });
        };
        fill('#draft', 'Private'); fill('#draft', 'Private draft')
    """)
    page.wait_for("!!window.release")
    assert evaluate("checks") == [["/api/copy-project/" + ui.project_key(project), ""]]
    assert evaluate("commands()") == []
    evaluate(f"project.value = {json.dumps(ui.project_key(other))}; project.dispatchEvent(new Event('change'))")
    page.wait_for("commands().length === 2")
    evaluate("release()")
    assert len(evaluate("commands()")) == 2
    assert all(other.resolve().as_posix() in cmd for cmd in evaluate("commands()"))
    for invalidate in ("fill('#draft', '')", "fill('#draft', 'bad\\u200btext')", "dispatchEvent(new Event('pagehide'))"):
        evaluate("pauseNext = true; fill('#draft', 'Another draft')")
        assert evaluate("commands()") == []
        page.wait_for("!!window.release")
        evaluate(invalidate)
        evaluate("release()")
        assert evaluate("commands()") == []
    # A successful check already travelling back must not undo a newer failed refresh.
    evaluate("pauseNext = true; fill('#draft', 'Before refresh')")
    page.wait_for("!!window.release")
    evaluate("window.fetch = () => Promise.reject(Error('offline')); refresh.click()")
    page.wait_for("!refresh.disabled && receipt.classList.contains('error')")
    evaluate("release()")
    assert evaluate("commands()") == []
    assert evaluate("draft.value") == "Before refresh"


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
@pytest.mark.parametrize("lang", ["zh"])
def test_refresh_failure_and_removed_selection_preserve_drafts(page, project, server):
    evaluate = page.evaluate
    evaluate("fill('#draft', 'Review'); fill('#decisions textarea', 'Answer')")
    page.wait_for("commands().length === 3")
    evaluate("""
        window.original = fetch;
        window.fetch = (url, opts) => url === '/api/data'
          ? Promise.reject(Error('offline')) : original(url, opts);
        refresh.click()
    """)
    page.wait_for("!refresh.disabled && receipt.classList.contains('error')")
    assert evaluate("commands()") == []
    assert evaluate("draft.value") == "Review"
    assert evaluate("document.querySelector('#decisions textarea').value") == "Answer"
    evaluate("window.fetch = original; refresh.click()")
    page.wait_for("commands().length === 3")
    # A different project with the same message number must not inherit either draft.
    other = project.with_name("other")
    project.rename(other)
    (server.p.runs / "one" / "run.json").rename(server.p.runs / "one" / "old")
    put_run(server.p.hub, "other", other)
    for _ in range(2):
        evaluate("refresh.click()")
        page.wait_for("!refresh.disabled")
        assert evaluate("project.value") == ""
        assert evaluate("draft.value") == "Review"
        assert sorted(evaluate("[...decisions.querySelectorAll('textarea')].map(t => t.value)")) == ["", "Answer"]
        assert evaluate("commands()") == []


def test_replaced_project_requires_a_new_selection_for_each_kind(server, project):
    import shutil

    data = request(server, "/api/data")[1]
    selected, = data["projects"]
    route = "/api/copy-project/" + selected["id"]
    assert request(server, route)[1]["path"] == str(project)
    assert request(server, route + "/7")[1]["thread"] == "db"
    previous = project.rename(project.with_name("original"))
    shutil.copytree(previous, project)
    assert request(server, route) == (200, {})
    assert request(server, route + "/7") == (200, {})


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
@pytest.mark.parametrize("lang", ["zh", "en"])
@pytest.mark.parametrize("edit", [False, True])
def test_replaced_project_does_not_inherit_drafts(page, project, server, lang, edit):
    import shutil

    evaluate = page.evaluate
    evaluate("fill('#draft', 'Inspect'); fill('#decisions textarea', 'Answer')")
    page.wait_for("commands().length === 3")
    previous = project.rename(project.with_name("original"))
    shutil.copytree(previous, project)  # Same path, project id, question, sender and message number.
    if edit:
        # A different tab has already refreshed the server's project table.
        assert request(server, "/api/data")[0] == 200
        evaluate("fill('#draft', 'Edited'); fill('#decisions textarea', 'Edited reply')")
        page.wait_for("['#compose', '#decisions article'].every(s => document.querySelector(s + ' div > :is(p,pre)'))")
        assert evaluate("commands()") == []
        assert evaluate("project.selectedIndex") == -1
    evaluate("refresh.click()")
    page.wait_for("!refresh.disabled && !!document.querySelector('#compose div > :is(p,pre)')")
    assert evaluate("commands()") == []
    assert evaluate("project.selectedIndex") == -1
    assert evaluate("draft.value") == ("Edited" if edit else "Inspect")
    assert evaluate("[...decisions.querySelectorAll('textarea')].map(t => t.value)") == [
        "", "Edited reply" if edit else "Answer"]
    evaluate("project.selectedIndex = 0; project.dispatchEvent(new Event('change'))")
    page.wait_for("commands().length === 2")
    assert all("ccx run " in c for c in evaluate("commands()"))
