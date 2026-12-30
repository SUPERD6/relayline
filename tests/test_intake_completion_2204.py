"""A posted question may return after someone has already finished the same task."""
from types import SimpleNamespace

import pytest

from ccx import intake
from ccx.config import Paths


@pytest.mark.parametrize("close", [False, True])
def test_late_question_keeps_the_entire_completion(tmp_path, monkeypatch, close):
    p, repo = Paths(tmp_path), "example/tasks"
    item = {"number": 1, "title": "note", "author": {"login": "me"}}
    posts, closes, saved = [], [], []

    def comment(repository, number, body):
        assert (repository, number) == (repo, 1)
        posts.append(body)
        if len(posts) == 1:
            # The question reached the service. Finish before its response comes back.
            assert intake.done(p, repo, 1, "delivered", close=close)["open"] == 0
            saved.append(intake.load(p))

    def gh(argv):
        assert argv == ["issue", "close", "1", "-R", repo]
        closes.append(1)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(intake.ghpriv, "check_private", lambda *args: None)
    monkeypatch.setattr(intake.ghpriv, "login", lambda: "me")
    monkeypatch.setattr(intake.ghpriv, "comment", comment)
    monkeypatch.setattr(intake.ghpriv, "gh", gh)
    monkeypatch.setattr(intake, "_issues", lambda *_: [item])
    monkeypatch.setattr(intake, "_where", lambda *_: None)
    intake.scan(p, repo, "ccx-task", True)
    with pytest.raises(ValueError, match="question was posted.*no longer waiting"):
        intake.ask(p, repo, 1, "what next?")
    assert intake.pending(p) == 0 and intake.local(p) == []
    assert intake.load(p) == saved[0]
    with pytest.raises(ValueError, match="already reported done"):
        intake.ask(p, repo, 1, "again?")
    assert len(posts) == 2 and "what next?" in posts[0] and "delivered" in posts[1]
    assert len(closes) == int(close)
