"""Files given to the chat page of `ccx ui --chat` (ccx/chatdesk_files.py): what is taken, where it is put, and that every AI that
works on the job is told the same place. Pasted and dropped in a browser: tests/test_chat_real.py."""
import http.client
import json
import os
import subprocess
from pathlib import Path
from unittest import mock

import pytest

from ccx import chatdesk, chatdesk_files, chatdesk_sample
from ccx.api import Api, Caller
from ccx.chatdesk_files import Files, Trouble
from test_api_writes import Writes, writes
from test_chat_page import KEY, served  # noqa: F401 - a fixture

PNG = b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR made up"


def test_names_from_elsewhere_stay_inside_the_folder():
    files = Files()
    for name, end in (("image.png", "-image.png"), ("../../a b.txt", "-a-b.txt"), ("C:\\x\\报错 图.png", "-报错-图.png"), ("..", "-"), ("", "-"), (".env", "-env"), ("a" * 300 + ".md", "a.md")):
        ident = files.take(name, b"some text")
        (path, _), = files.places([ident], "/p")
        assert path.parent == Path("/p/.ccx/attached") and path.name.endswith(end) and len(path.name) < 90, path


def test_a_text_with_a_key_is_taken_only_after_a_yes_and_a_picture_is_not_read():
    files = Files()
    with pytest.raises(Trouble) as no:
        files.take("notes.txt", f"token {KEY}".encode())
    assert no.value.code == "secret" and not files.kept
    assert files.take("notes.txt", f"token {KEY}".encode(), sure=True) and files.take("a.png", PNG)
    for data in (b"", b"x" * (chatdesk_files.FILE_MAX + 1)):
        with pytest.raises(Trouble):
            files.take("a", data)


def test_the_oldest_go_first_when_too_much_waits(monkeypatch):
    monkeypatch.setattr(chatdesk_files, "KEPT_MAX", 10)
    files = Files()
    first, second = files.take("a", b"1234567"), files.take("b", b"7654321")
    assert files.places([second], None)
    with pytest.raises(Trouble):
        files.places([first], None)


def test_a_link_out_of_the_project_is_not_followed(tmp_path):
    files, out = Files(), tmp_path / "out"
    out.mkdir()
    (tmp_path / "p").mkdir()
    try:
        (tmp_path / "p" / ".ccx").symlink_to(out, target_is_directory=True)
    except OSError:
        pytest.skip("no links here")
    with pytest.raises(Trouble):
        files.put(files.places([files.take("a", b"x")], str(tmp_path / "p")))
    assert not [p for p in out.rglob("*") if p.is_file()]


def test_the_made_up_page_shows_it_and_writes_nothing(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    page = chatdesk.Page(chatdesk_sample.Sample())
    ident = page.attach({"name": "a.png"}, PNG)["data"]["id"]
    plan = page.call("plan", {"trial": True, "text": "fix the button", "project": "p-shop", "attached": [ident]})
    assert plan["data"]["wish"]["task"] == "fix the button"
    done = page.call("start", {"trial": True, "plan": plan["data"]["plan"]["id"], "request_id": "1"})["data"]["done"]
    assert ".ccx" in page.call("job", {"trial": True, "id": done["job"]["id"]})["data"]["asked"] and not (tmp_path / ".ccx").exists()
    for bad, code in (("x", "bad_request"), ([1], "bad_request"), (["gone"], "not_found")):
        assert page.call("plan", {"trial": True, "text": "fix", "project": "p-shop", "attached": bad})["error"]["code"] == code


def send(srv, data, query="name=a.png", origin="same", token=None):
    c = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=30)
    own = f"http://127.0.0.1:{srv.port}"
    c.request("POST", "/api/attach?" + query, body=data, headers={"X-CCX-Token": token or srv.token, "Origin": own if origin == "same" else origin, "Content-Type": "application/octet-stream"})
    r = c.getresponse()
    return r.status, json.loads(r.read() or b"{}")


def test_only_the_page_itself_can_hand_one_in(served, monkeypatch):  # noqa: F811
    assert send(served, PNG)[1]["data"]["id"]
    assert send(served, PNG, origin="https://example.com")[0] == 403 and send(served, PNG, token="no")[0] == 403
    assert send(served, KEY.encode(), "name=k&lang=zh")[1]["error"] == {"code": "secret", "say": chatdesk_files.SAID["secret"]["zh"]}
    assert send(served, KEY.encode(), "name=k&not_secret=1")[1]["ok"]
    monkeypatch.setattr(chatdesk_files, "FILE_MAX", 3)
    assert send(served, PNG)[0] == 413 and send(served, b"")[0] == 413


class TestTheAIs(Writes):
    def setUp(self):
        super().setUp()
        self.page = chatdesk.Page(Api(self.p).at(Caller("person")))
        self.log = Path(self.tmp.name) / "log"
        self.enterContext(mock.patch.dict(os.environ, {"FAKE_LOG": str(self.log)}))

    def go(self, name, **asked):
        out = self.page.call(name, {"trial": True, "lang": "en", **asked})
        self.assertTrue(out["ok"], out)
        return out["data"]

    def give(self, name, data):
        return self.page.attach({"name": name}, data)["data"]["id"]

    def told(self, agent):
        return [x["prompt"] for x in map(json.loads, self.log.read_text(encoding="utf-8").splitlines()) if x["agent"] == agent]

    def test_whoever_takes_over_is_told_the_same_place(self):
        shot = self.give("shot.png", PNG)
        plan = self.go("plan", text="add x to a.py, codex writes, no review", attached=[shot])
        self.assertNotIn("attached", plan["wish"]["task"])
        folder = self.work / ".ccx" / "attached"
        self.assertFalse(folder.exists())                                    # a plan changes nothing
        with writes():
            job = self.go("start", plan=plan["plan"]["id"], request_id="1")["done"]["job"]
            row = self.ended(job["id"])
        place, = folder.glob("*-shot.png")
        self.assertEqual(place.read_bytes(), PNG)
        self.assertIn(str(place), self.told("codex")[-1])
        note = self.give("note.txt", b"make it 4")
        with writes("a.py=x = 4"):
            self.go("go_on", job=row["id"], seen=row["rev"], say="as in the note", to={"agent": "claude"}, attached=[note], request_id="2")
            self.assertEqual(self.ended(row["id"])["by"]["agent"], "claude")
        said = self.told("claude")[-1]
        self.assertTrue(str(place) in said and str(next(folder.glob("*-note.txt"))) in said, said)
        seen = subprocess.run(["git", "status", "--porcelain", "-uall"], cwd=self.work, capture_output=True, text=True, check=True).stdout
        self.assertNotIn("attached", seen)
