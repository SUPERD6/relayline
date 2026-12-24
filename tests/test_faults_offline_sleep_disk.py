"""The computer sleeps in the middle, has no network, or has almost no disk left: limits do not run while it sleeps, no
other tool is tried that would fail the same way, and nothing starts that could not be written down. Fake CLIs, made-up
clocks, local sockets: no real service, no real sleep, no disk filled."""
import json
import os
import shutil
import socket
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from test_full_disk_1876 import TestFullDisk as _Disk  # noqa: E402

from ccx import awake, diskroom, needsyou, netlook, runners, workspace  # noqa: E402
from ccx.agents import get  # noqa: E402
from ccx.cliparts import Invocation  # noqa: E402

NIGHT = 8 * 3600


class Clock:
    """The computer's clock, which can jump as it does over a sleep."""
    def __init__(self):
        self.jumped = 0.0

    def __call__(self):
        return time.monotonic() + self.jumped


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(awake, "_clock", c)
    return c


def after(seconds, do):
    t = threading.Timer(seconds, do)
    t.daemon = True
    t.start()


def test_awake_counts_a_late_look_as_sleep(clock):
    a = awake.Awake()
    clock.jumped += 5
    assert 5 <= a.now() < 6 and a.slept() == 0                 # a slow moment is still time awake
    clock.jumped += NIGHT
    assert a.now() < 6 and a.slept() == NIGHT


def test_a_clock_going_back_takes_nothing_away(clock):
    a = awake.Awake()
    clock.jumped += 5
    a.now()
    clock.jumped -= 100
    assert a.now() >= 5


# ---------------------------------------------------------------- a sub-agent over a night's sleep
def execute(tmp_path, code, timeout, stall=0.0):
    prog = tmp_path / "p.py"
    prog.write_text(code, encoding="utf-8")
    t0 = time.monotonic()
    oc = runners.execute("claude", Invocation([sys.executable, str(prog)], "", tmp_path), timeout, dict(os.environ),
                         stall_sec=stall)[0]
    return oc, time.monotonic() - t0


def test_a_night_does_not_use_up_the_time_limit(tmp_path, clock):
    after(1.5, lambda: setattr(clock, "jumped", NIGHT))
    oc, _ = execute(tmp_path, "import time; time.sleep(4)", timeout=60, stall=30)
    assert oc.kind != "timeout" and not oc.stalled
    assert abs(oc.slept_s - NIGHT) <= 3


@pytest.mark.serial
def test_the_time_limit_still_ends_it_after_a_night(tmp_path, clock):
    after(1, lambda: setattr(clock, "jumped", NIGHT))
    oc, took = execute(tmp_path, "import time; time.sleep(60)", timeout=5)
    assert oc.kind == "timeout" and 4 < took < 25


@pytest.mark.serial
def test_a_hung_one_is_still_stopped_after_a_night(tmp_path, clock):
    after(1, lambda: setattr(clock, "jumped", NIGHT))
    oc, took = execute(tmp_path, "import time; print('{}', flush=True); time.sleep(60)", timeout=300, stall=4)
    assert oc.kind == "timeout" and oc.stalled and took < 25


def test_a_check_is_not_cut_off_by_a_night(tmp_path, clock):
    after(1.5, lambda: setattr(clock, "jumped", NIGHT))
    r = workspace._run_tree([sys.executable, "-c", "import time; time.sleep(4); print('done')"], timeout=60, text=True)
    assert r.returncode == 0 and r.stdout.strip() == "done" and abs(r.slept_s - NIGHT) <= 3


# ---------------------------------------------------------------- is anybody there
@pytest.fixture
def looks(monkeypatch):
    """netlook on made-up services: `looks(urls, proxy)` -> offline()?"""
    monkeypatch.delenv("CCX_NO_NET_LOOK", raising=False)

    def go(*urls, proxy=None):
        monkeypatch.setattr(netlook, "services", lambda env: list(urls))
        monkeypatch.setattr(netlook, "_proxy", lambda scheme: proxy)
        return netlook.offline()
    return go


class Server:
    """Takes connections on this computer and says `said` to each."""
    def __init__(self, said=b""):
        self.s = socket.create_server(("127.0.0.1", 0))
        self.port, self.said = self.s.getsockname()[1], said
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while True:
            try:
                c, _ = self.s.accept()
            except OSError:
                return
            if self.said:
                c.recv(4096)
                c.sendall(self.said)
            c.close()


@pytest.fixture
def server():
    made = []

    def make(said=b""):
        made.append(Server(said))
        return made[-1].port
    yield make
    for m in made:
        m.s.close()


def nobody():
    with socket.create_server(("127.0.0.1", 0)) as s:
        return s.getsockname()[1]


def test_one_that_answers_is_enough(looks, server):
    assert looks(f"http://127.0.0.1:{nobody()}", f"http://127.0.0.1:{server()}") is False


def test_nobody_answers(looks):
    assert looks(f"http://127.0.0.1:{nobody()}", f"https://127.0.0.1:{nobody()}") is True


def test_a_connection_closed_before_any_tls_is_nobody(looks, server):
    assert looks(f"https://127.0.0.1:{server()}") is True        # a local proxy program that is up while the network is not


@pytest.mark.parametrize("said, off", [(b"HTTP/1.1 200 ok\r\n\r\n", False), (b"HTTP/1.1 407 login\r\n\r\n", False),
                                       (b"HTTP/1.1 503 nowhere\r\n\r\n", True), (b"what?", True)])
def test_through_a_proxy(looks, server, said, off):
    assert looks(f"http://127.0.0.1:{nobody()}", proxy=f"http://127.0.0.1:{server(said)}") is off


def test_what_cannot_be_looked_at_is_not_called_offline(looks):
    assert looks("https://127.0.0.1:1", proxy="socks5://127.0.0.1:1") is False
    assert looks() is False


def test_services_of_every_tool_and_the_persons_own():
    urls = netlook.services({"ANTHROPIC_BASE_URL": "https://gate.example", "OPENAI_BASE_URL": "http://localhost:11434/v1"})
    assert {"https://api.anthropic.com", "https://gate.example"} <= set(urls)
    assert not [u for u in urls if "localhost" in u or "$" in u]
    assert all(get(name).services for name in ("claude", "codex", "antigravity"))


def test_the_words_real_tools_ended_with():
    assert netlook.sounds_offline("API Error: No internet route: check your connection or VPN (ENETUNREACH)")
    assert netlook.sounds_offline(None, '{"message":"Reconnecting... waiting for network (Connection failed: error)"}')
    assert not netlook.sounds_offline("unexpected status 400 Bad Request", None, "")


# ---------------------------------------------------------------- whole runs
class TestFaults(_Disk):
    """`_Disk` for its helpers; its own tests are not run again here."""
    def go_(self, *argv, off=True, **env):
        os.environ.update(env)
        with mock.patch.object(netlook, "offline", lambda: off):
            return self.ccx_here("run", "--from", "user", "--mode", "write", *argv, "write b.py")

    def record(self, out):
        return json.loads((self.hub / "ccx" / "runs" / out["run_id"] / "run.json").read_text(encoding="utf-8"))

    def test_offline_stops_and_tries_nobody_else(self):
        rc, out = self.go_("--to", "claude", "--review", "off", FAKE_STATUS_CLAUDE="offline")
        self.assertEqual((rc != 0, out["kind"]), (True, "env"))
        self.assertIn("no network", out["needs_lead"])
        self.assertIn("could reach no AI tool's service", out["hint"])
        self.assertIn(f"ccx resume {out['run_id']} --env-fixed", out["hint"])
        rec = self.record(out)
        self.assertEqual([a["kind"] for a in rec["attempts"]], ["env"])
        self.assertTrue(rec["offline"])
        self.assertEqual(needsyou._act(rec, None, time.time(), None)["why"][0], "w_env_offline")

    def test_it_goes_on_once_the_network_is_back(self):
        _, out = self.go_("--to", "claude", "--review", "off", FAKE_STATUS_CLAUDE="offline")
        os.environ["FAKE_STATUS_CLAUDE"] = "done"
        rc, again = self.ccx_here("resume", out["run_id"], "--env-fixed", "go on")
        self.assertEqual((rc, again["status"]), (0, "done"))
        self.assertNotIn("offline", self.record(again))
        self.assertEqual(self.record(again)["session_id"], self.record(out)["session_id"])

    def test_only_one_service_down_goes_on_as_before(self):
        _, out = self.go_("--to", "claude", "--review", "off", off=False, FAKE_STATUS_CLAUDE="offline")
        rec = self.record(out)
        self.assertNotIn("offline", rec)
        self.assertNotEqual(rec["attempts"][0]["kind"], "env")

    def test_the_switch_puts_it_back_as_it_was(self):
        (self.hub / "ccx").mkdir(exist_ok=True)
        (self.hub / "ccx" / "tiers.toml").write_text("[run]\noffline_stop = false\n", encoding="utf-8")
        _, out = self.go_("--to", "claude", "--review", "off", FAKE_STATUS_CLAUDE="offline")
        self.assertNotIn("offline", self.record(out))

    def test_one_that_waits_for_the_network_until_its_limit(self):
        (self.hub / "ccx").mkdir(exist_ok=True)
        (self.hub / "ccx" / "tiers.toml").write_text("[defaults]\ntimeout_sec = 3\n", encoding="utf-8")
        _, out = self.go_("--to", "codex", "--review", "off", FAKE_STATUS_CODEX="offline")
        rec = self.record(out)
        self.assertEqual([a["kind"] for a in rec["attempts"]], ["timeout"])
        self.assertIn("network is back", out["offline"])

    def test_words_alone_do_not_stop_a_run_that_worked(self):
        rc, out = self.go_("--to", "claude", "--review", "off", FAKE_STATUS_CLAUDE="done",
                           FAKE_SUMMARY="fixed the ECONNREFUSED case")
        self.assertEqual((rc, out["kind"] if "kind" in out else "ok"), (0, "ok"))

    def disk_with(self, mb):
        usage = shutil.disk_usage(self.work)
        return mock.patch.object(diskroom.shutil, "disk_usage", lambda d: usage._replace(free=int(mb * 1e6)))

    def test_too_little_disk_starts_nothing_and_says_how_much(self):
        with self.disk_with(30):
            rc, out = self.go_("--to", "claude", "--review", "off")
        self.assertNotEqual(rc, 0)
        self.assertIn("only 30 MB are free", out["error"])
        self.assertIn("Free 70 MB more", out["error"])
        self.assertEqual((self.calls(), list(self.hub.glob("ccx/runs/*/run.json"))), ([], []))

    def test_enough_disk_or_not_looked_at_starts(self):
        with self.disk_with(130):
            rc, out = self.go_("--to", "claude", "--review", "off")
        self.assertEqual(rc, 0, out)
        (self.hub / "ccx" / "tiers.toml").write_text("[run]\nmin_free_mb = 0\n", encoding="utf-8")
        os.environ["FAKE_WRITE"] = "b.py=y = 2\n"
        with self.disk_with(30):
            rc, out = self.go_("--to", "claude", "--review", "off")
        self.assertEqual(rc, 0, out)

    def test_a_check_that_failed_on_a_full_temp_disk_is_no_verdict(self):
        fail = f'"{sys.executable}" -c "import sys; sys.exit(1)"'.replace("\\", "/")
        usage, real = shutil.disk_usage(self.work), diskroom.Room.again

        def again(room):
            with mock.patch.object(diskroom.shutil, "disk_usage", lambda d: usage._replace(free=0)):
                return real(room)
        with mock.patch.object(diskroom.Room, "again", again):
            _, out = self.go_("--to", "claude", "--review", "off", "--check", fail)
        self.assertEqual(out["kind"], "env")
        self.assertIn("disk was full", out["hint"])


for name in [n for n in dir(_Disk) if n.startswith("test_") and n not in TestFaults.__dict__]:
    setattr(TestFaults, name, None)
del _Disk

if __name__ == "__main__":
    unittest.main()
