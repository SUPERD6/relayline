"""The workbench's live output shows what a sub-agent prints while it works, in a foreground run too (#1505)."""
import json
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

from ccx import cliparts, delegate, ledger, project, runners, workbench_stream as ws
from ccx.config import Paths
from test_ccx import FAKES, Env
from test_workbench_stream import STATIC, _get_json, _running_ui


def says(text):
    return json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": text}})


class TestLiveRun(Env):
    def slow_codex(self):
        """Says one thing, waits for the test, then goes on as the usual fake."""
        fake = self.work / "slow_codex.py"
        fake.write_text(
            "import pathlib, runpy, sys, time\n"
            f"go, end = pathlib.Path({str(self.go)!r}), time.time() + 60\n"
            "if sys.argv[1:2] == ['exec']:             # not when ccx asks for the version\n"
            f"    print({says('reading the parser first')!r}, flush=True)\n"
            "    while not go.exists() and time.time() < end:\n        time.sleep(.05)\n"
            f"runpy.run_path({str(FAKES / 'fake_codex.py')!r}, run_name='__main__')\n", encoding="utf-8")
        return {**self.env, "CCX_CODEX_BIN": str(fake), "PYTHONPATH": str(FAKES)}

    def watch(self, *extra):
        """Run it, look while the sub-agent waits, let it finish, and look again from where the first look ended."""
        self.go = self.work.parent / "go"
        project.init(self.work)
        p = Paths(self.hub)
        args = ["run", "--from", "claude", "--to", "codex", "--mode", "read", "--tier", "T1", "--review", "off", "--no-escalate",
                "--no-fallback", *extra, "read the parser"]
        proc = subprocess.Popen([sys.executable, str(self.ccx_entrypoint), *args], cwd=self.work,
                                env=self.slow_codex(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            with _running_ui(p, self.work) as srv:
                def look(after=0):
                    rid = next(iter(p.runs.iterdir())).name
                    return _get_json(srv, f"/api/workbench/stream/{rid}?after={after}")[1]

                def until(ready, after=0):
                    end = time.time() + 45
                    while True:
                        body = look(after) if p.runs.is_dir() and any(p.runs.iterdir()) else {}
                        if (body and ready(body)) or time.time() > end:
                            return body
                        time.sleep(.1)
                live = until(lambda b: b["source"] == "events" and b["chunks"] or b["status"] == "finished")
                self.go.touch()
                done = until(lambda b: b["status"] == "finished", live["next_cursor"])
        finally:
            self.go.touch()
            proc.wait(timeout=60)
            end = time.time() + 30                # a --bg run writes a little more after it says finished
            while any(runners.ccx_alive(ledger.read_record(f)) for f in p.runs.glob("*/run.json")) and time.time() < end:
                time.sleep(.05)
        return live, done

    def test_a_foreground_run_shows_its_agents_words_while_it_works(self):
        live, done = self.watch()
        self.assertEqual((live["status"], live["source"], live["eof"]), ("running", "events", False))
        self.assertEqual([(c["kind"], c["text"]) for c in live["chunks"]], [("message", "reading the parser first")])
        self.assertEqual((done["source"], done["reset"], done["cursor"]), ("events", False, live["next_cursor"]))
        self.assertTrue(done["chunks"] and done["eof"])
        self.assertNotIn("reading the parser first", [c["text"] for c in done["chunks"]])       # not shown twice

    def test_a_background_run_shows_them_too(self):
        live, done = self.watch("--bg")
        self.assertEqual((live["status"], live["source"]), ("running", "events"))
        self.assertEqual([c["text"] for c in live["chunks"]], ["reading the parser first"])
        self.assertEqual((done["source"], done["reset"]), ("events", False))

    def test_the_file_holds_the_whole_output_and_nothing_twice(self):
        self.watch()
        run, = Paths(self.hub).runs.iterdir()
        lines = (run / "events.0.log").read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines.count(says("reading the parser first")), 1)
        self.assertIn("turn.completed", lines[-1])


@pytest.fixture
def run_dir(tmp_path):
    def make(state="running"):
        ledger.write_record(d, {"run_id": "r", "state": state, "to": "codex", "result": {"summary": "the summary"}})
    p = Paths(tmp_path)
    d = p.runs / "r"
    d.mkdir(parents=True)
    make()
    return p, d, make


def texts(body):
    return [c["text"] for c in body["chunks"]]


def test_attempts_are_one_stream_in_order_and_an_offset_keeps_its_place(run_dir):
    p, d, state = run_dir
    (d / "bg.log").write_bytes(b"ccx: started\n")
    assert texts(ws.read_stream(p, "r")) == ["ccx: started"]            # nothing from an agent yet
    (d / "events.0.log").write_bytes((says("one") + "\n" + says("cut o")[:-9]).encode())
    first = ws.read_stream(p, "r")
    assert texts(first) == ["one"] and first["source"] == "events"      # the unfinished line is held back
    (d / "events.1.log").write_bytes((says("two") + "\n").encode())     # the next attempt: nothing more comes in the first
    (d / "events.10.log").write_bytes((says("eleven") + "\n").encode())
    second = ws.read_stream(p, "r", after=first["next_cursor"])
    assert texts(second)[1:] == ["two", "eleven"] and len(second["chunks"]) == 3 and not second["reset"]
    assert not second["eof"]
    state("finished")
    end = ws.read_stream(p, "r", after=second["next_cursor"])
    assert texts(end) == ["ccx: started"] and end["eof"] and not end["reset"]
    everything, after = [], 0
    while True:                                                          # one line at a time, across the files
        body = ws.read_stream(p, "r", after=after, limit=1)
        everything += texts(body)
        after = body["next_cursor"]
        if body["eof"]:
            break
    assert everything == ["one", *texts(second), "ccx: started"]


def test_an_event_longer_than_a_slice_stays_one_event(run_dir):
    p, d, state = run_dir
    long = json.dumps({"type": "user", "message": {"content": [
        {"type": "tool_result", "content": [{"type": "text", "text": "first line\n" + "x" * 3 * ws.MAX_BYTES}]}]}})
    small = [says(f"n{i}") for i in range(5)]
    (d / "events.0.log").write_bytes("\n".join([*small, long, says("after")]).encode() + b"\n")
    state("finished")
    got, after = [], 0
    for _ in range(10):
        body = ws.read_stream(p, "r", after=after)
        got += texts(body)
        after = body["next_cursor"]
        if body["eof"]:
            break
    assert got == [*(f"n{i}" for i in range(5)), "result: first line", "after"]


def test_a_long_unfinished_event_is_held_back(run_dir):
    p, d, _ = run_dir
    (d / "events.0.log").write_bytes(b'{"type": "' + b"x" * 2 * ws.MAX_BYTES)
    body = ws.read_stream(p, "r")
    assert (body["chunks"], body["next_cursor"], body["eof"]) == ([], 0, False)


def test_two_large_attempts_open_at_the_tail(run_dir):
    p, d, state = run_dir
    half = (says("y" * 60_000) + "\n") * (ws.MAX_TAIL_READ_BYTES // 100_000)
    for n in (0, 1, 2):
        (d / f"events.{n}.log").write_text(half, encoding="utf-8", newline="")
    state("finished")
    body = ws.read_stream(p, "r")
    assert body["reset"] and body["truncated"] and body["cursor"] > 0
    assert all(c["kind"] == "message" for c in body["chunks"])
    again = ws.read_stream(p, "r", after=body["next_cursor"])
    assert not again["reset"] and again["chunks"][0]["seq"] == body["next_cursor"]


def test_an_agent_that_printed_nothing_leaves_the_error_visible(run_dir):
    p, d, _ = run_dir
    ledger.write_record(d, {"run_id": "r", "state": "finished", "to": "codex", "error": "unknown option --x"})
    (d / "events.0.log").write_bytes(b"")
    body = ws.read_stream(p, "r")
    assert (body["source"], texts(body)) == ("summary", ["unknown option --x"])
    (d / "bg.log").write_bytes(b"ccx: could not start\n")
    assert texts(ws.read_stream(p, "r")) == ["ccx: could not start"]


@pytest.mark.parametrize("pid, host, alive", [
    ("alive", "here", True), ("exited", "here", False), ("abc", "here", False), (10**20, "here", False),
    ("alive", "another machine", False), (None, None, False)])
def test_an_abandoned_run_goes_on_until_its_ccx_is_gone(run_dir, pid, host, alive):
    p, d, _ = run_dir
    if pid == "exited":
        child = subprocess.Popen([sys.executable, "-c", ""])
        child.wait()
        pid = child.pid
    elif pid == "alive":
        pid = os.getpid()
    host = socket.gethostname() if host == "here" else host
    ledger.write_record(d, {"run_id": "r", "state": "abandoned", "to": "codex", "ccx_pid": pid, "host": host})
    (d / "bg.log").write_bytes(b"ccx: closed\n")
    (d / "events.0.log").write_bytes((says("one") + "\n").encode())
    body = ws.read_stream(p, "r")
    assert (texts(body), body["eof"]) == ((["one"], False) if alive else (["one", "ccx: closed"], True))


def test_a_claude_agents_commands_and_files_are_named():
    def line(*blocks):
        return ws._format_event_line(json.dumps({"type": "assistant", "message": {"content": list(blocks)}}))[:2]
    assert line({"type": "tool_use", "name": "Bash", "input": {"command": "pytest -q"}}) == ("tool", "tool: Bash pytest -q")
    assert line({"type": "tool_use", "name": "Read", "input": {"file_path": "a.py"}},
                {"type": "tool_use", "name": "Todo", "input": None}) == ("tool", "tool: Read a.py, Todo")
    assert line({"type": "thinking", "thinking": "x", "signature": "y" * 900}) == ("tool", "tool: (thinking)")


def test_a_last_event_longer_than_the_tail_is_not_an_empty_page(run_dir):
    p, d, state = run_dir
    (d / "events.0.log").write_text(says("one") + "\n" + says("y" * ws.MAX_TAIL_READ_BYTES) + "\n", encoding="utf-8")
    state("finished")
    assert ws.read_stream(p, "r")["chunks"]
    (d / "bg.log").touch()                          # ccx itself had nothing to say
    assert ws.read_stream(p, "r")["chunks"]


def test_a_tail_that_starts_in_an_attempts_last_line_goes_on_with_the_next_attempt(run_dir):
    p, d, state = run_dir
    (d / "events.0.log").write_text(says("one") + "\n" + says("x" * 500_000) + "\n", encoding="utf-8")
    line = says("two") + "\n"
    (d / "events.1.log").write_text(line * ((ws.MAX_TAIL_READ_BYTES - 250_000) // len(line)), encoding="utf-8")
    state("finished")
    chunks = ws.read_stream(p, "r")["chunks"]
    assert chunks and {c["text"] for c in chunks} == {"two"}


def test_bookkeeping_events_are_named_not_dumped():
    def line(ev):
        return ws._format_event_line(json.dumps(ev))[:2]
    assert line({"type": "system", "subtype": "init", "tools": ["Read"] * 90}) == ("event", "system init")
    assert line({"type": "thread.started", "thread_id": "t"}) == ("event", "thread.started")
    assert line({"type": "result", "subtype": "success", "result": "all done"}) == ("message", "all done")
    assert "why it failed" in line({"type": "error", "message": "why it failed"})[1]


@pytest.mark.parametrize("fails", ["open", "write", "never"])
def test_the_events_file_is_complete_whatever_happened_while_it_ran(tmp_path, fails):
    log = delegate._EventLog(tmp_path / "events.0.log")
    if fails == "open":
        log.path = tmp_path / "missing" / "events.0.log"
    log.add("one\n")
    if fails == "write":
        log.file.close()
    log.add("two\n")
    log.path = tmp_path / "events.0.log"
    before = log.path.stat().st_ino if log.path.exists() else None
    log.finish("one\ntwo\n")
    assert log.path.read_text(encoding="utf-8") == "one\ntwo\n"
    if fails == "never":
        assert log.path.stat().st_ino == before


def test_a_failing_listener_does_not_stop_the_run(tmp_path):
    inv = cliparts.Invocation(argv=[sys.executable, "-c", "print('a'); print('b')"], stdin="", cwd=tmp_path)
    heard = []

    def on_line(line):
        heard.append(line.strip())
        raise RuntimeError("no room")
    _, so, _ = runners.execute("codex", inv, 60, None, on_line=on_line)
    assert heard == ["a", "b"] == so.split()


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_the_page_catches_up_without_waiting_for_the_next_poll():
    script = r"""
const vm = require("vm"), fs = require("fs");
const waits = [], box = { setTimeout: (f, ms) => (waits.push(ms), 1), clearTimeout() {}, document: {}, navigator: {} };
box.window = box;
vm.runInNewContext(fs.readFileSync(process.argv[1], "utf8"), box);
(async () => {
  for (const [truncated, chunks] of [[true, [{ seq: 0, text: "a" }]], [false, [{ seq: 0, text: "a" }]], [true, []]]) {
    const t = box.CcxStreamSurface.createReadonlyTransport({ runId: "r", fetchFn: async () => ({ ok: true, json: async () =>
      ({ source: "events", cursor: 0, next_cursor: 9, eof: false, truncated, chunks }) }), autoStart: false });
    t.connect({});
    await t.pollOnce();
  }
  console.log(JSON.stringify(waits));
})();
"""
    r = subprocess.run(["node", "-e", script, str(Path(STATIC) / "stream_surface.js")], capture_output=True, text=True,
                       timeout=60)
    assert json.loads(r.stdout or "[]") == [50, 2000, 2000], r.stderr
