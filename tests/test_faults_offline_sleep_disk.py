"""The computer sleeps in the middle, has no network, or has almost no disk left: limits do not run while it sleeps, no
other tool is tried that would fail the same way, and nothing starts that could not be written down. Fake CLIs, made-up
clocks, local sockets: no real service, no real sleep, no disk filled."""
import json
import os
import shutil
import socket
import ssl
import sys
import threading
import time
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from test_full_disk_1876 import TestFullDisk as _Disk  # noqa: E402

from ccx import awake, delegate, diskroom, envfail, needsyou, netlook, runners, workspace  # noqa: E402
from ccx.agents import get  # noqa: E402
from ccx.commands import workqueue  # noqa: E402
from ccx.cliparts import Invocation, Outcome  # noqa: E402
from ccx.config import load_config  # noqa: E402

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


def sleeps_once(there: Path, clock):
    """The computer sleeps for a night once the program wrote that file (so its limits are already running)."""
    def wait():
        end = time.monotonic() + 60
        while not there.exists() and time.monotonic() < end:
            time.sleep(0.05)
        time.sleep(1.5)
        clock.jumped += NIGHT
    threading.Thread(target=wait, daemon=True).start()


STARTED = "import time; open('started', 'w').close(); print('{}', flush=True); "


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
    sleeps_once(tmp_path / "started", clock)
    oc, _ = execute(tmp_path, STARTED + "time.sleep(5)", timeout=60, stall=30)
    assert oc.kind != "timeout" and not oc.stalled
    assert abs(oc.slept_s - NIGHT) <= 3


@pytest.mark.serial
def test_the_time_limit_still_ends_it_after_a_night(tmp_path, clock):
    sleeps_once(tmp_path / "started", clock)
    oc, took = execute(tmp_path, STARTED + "time.sleep(60)", timeout=8)
    assert oc.kind == "timeout" and 7 < took < 30 and oc.slept_s > NIGHT - 5


@pytest.mark.serial
def test_a_hung_one_is_still_stopped_after_a_night(tmp_path, clock):
    sleeps_once(tmp_path / "started", clock)
    oc, took = execute(tmp_path, STARTED + "time.sleep(60)", timeout=300, stall=6)
    assert oc.kind == "timeout" and oc.stalled and took < 30 and oc.slept_s > NIGHT - 5


def test_a_check_is_not_cut_off_by_a_night(tmp_path, clock):
    sleeps_once(tmp_path / "started", clock)
    (tmp_path / "check.py").write_text(STARTED + "time.sleep(5)", encoding="utf-8")
    out = workspace.run_check(f'"{sys.executable}" check.py', tmp_path, timeout=60)
    assert out["passed"], out
    assert abs(out["slept"] - NIGHT) <= 5
    assert 3 < out["seconds"] - out["slept"] < 45                  # `seconds` has the sleep in it, on every system


def test_a_check_with_no_sleep_says_nothing_of_it(tmp_path):
    assert "slept" not in workspace.run_check(f'"{sys.executable}" -c "pass"', tmp_path, timeout=60)


# ---------------------------------------------------------------- is anybody there
@pytest.fixture
def looks(monkeypatch):
    """`looks([port, ...], proxy)` -> offline()? The services are on this computer. The TLS part is a made-up one: it
    sends a word and holds when it gets one back."""
    class Tls:
        def wrap_socket(self, s, server_hostname):
            s.sendall(b"hello")
            if s.recv(16) != b"hi":
                raise OSError("not what a service says")
            return s
    monkeypatch.delenv("CCX_NO_NET_LOOK", raising=False)
    monkeypatch.setattr(netlook, "AGAIN", 0.1)
    monkeypatch.setattr(ssl, "create_default_context", Tls)

    def go(*ports, proxy=None, env=None, cli="claude"):
        monkeypatch.setattr(netlook, "services", lambda: [f"https://127.0.0.1:{n}" for n in ports])
        monkeypatch.setattr(urllib.request, "getproxies", lambda: {"https": proxy} if proxy else {})
        return netlook.offline(cli, env or {})
    return go


class Server:
    """Takes connections on this computer; each thing it gets is answered with the next of `says` (one per packet)."""
    def __init__(self, says):
        self.s = socket.create_server(("127.0.0.1", 0))
        self.port, self.says, self.taken = self.s.getsockname()[1], says, 0
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while True:
            try:
                c, _ = self.s.accept()
            except OSError:
                return
            self.taken += 1
            with c:
                try:
                    for packets in self.says:
                        c.recv(4096)
                        for one in packets:
                            c.sendall(one)
                            time.sleep(0.05)
                except OSError:
                    pass


@pytest.fixture
def server():
    made = []

    def make(*says):
        made.append(Server(says))
        return made[-1]
    yield make
    for m in made:
        m.s.close()


def nobody():
    with socket.create_server(("127.0.0.1", 0)) as s:
        return s.getsockname()[1]


HI = [b"hi"]


def test_one_that_answers_is_enough(looks, server):
    assert looks(nobody(), server(HI).port) is False


def test_nobody_answers_twice(looks):
    assert looks(nobody(), nobody()) is True


def test_back_on_the_network_at_the_second_look(looks, monkeypatch):
    seen = []
    monkeypatch.setattr(netlook, "_nobody", lambda: not seen.append(1) and len(seen) == 1)
    assert looks() is False and len(seen) == 2


def test_a_connection_closed_at_once_is_nobody(looks, server):
    assert looks(server().port) is True                     # a proxy program that is up while the network is not


@pytest.mark.parametrize("says, off", [
    ([[b"HTTP/1.1 200 ok\r\nX: 1\r\n\r\n"], HI], False),
    ([[b"HTTP/1.1 200 ok\r\n", b"X: 1\r\n", b"\r\n"], HI], False),         # its answer in several packets
    ([[b"HTTP/1.1 200 ok\r\n\r\n"]], True),                                # says yes to everything, leads nowhere
    ([[b"HTTP/1.1 407 login\r\n\r\n"]], False), ([[b"HTTP/1.1 503 nowhere\r\n\r\n"]], True), ([[b"what?"]], True)])
def test_through_a_proxy(looks, server, says, off):
    assert looks(nobody(), proxy=f"http://127.0.0.1:{server(*says).port}") is off


@pytest.mark.parametrize("proxy", ["socks5://127.0.0.1:1", "https://127.0.0.1:1", "http://[::1"])
def test_a_proxy_it_cannot_look_through_is_not_called_offline(looks, proxy):
    assert looks(nobody(), proxy=proxy) is False


@pytest.mark.parametrize("cli, name, value", [
    ("claude", "ANTHROPIC_BASE_URL", "https://gate.example"), ("claude", "CLAUDE_CODE_USE_BEDROCK", "1"),
    ("codex", "OPENAI_BASE_URL", "http://localhost:1"), ("codex", "openai_base_url", "http://[")])
def test_an_attempt_that_went_elsewhere_is_not_judged_by_the_tools_own_services(looks, cli, name, value):
    assert looks(nobody(), cli=cli, env={name: value}) is False
    assert looks(nobody(), cli=cli, env={name: ""}) is True


@pytest.mark.parametrize("cli, env", [
    ("claude", {"OPENAI_BASE_URL": "http://localhost:1"}), ("claude", {"ANTHROPIC_BASE_URL": "https://api.anthropic.com"}),
    ("codex", {"ANTHROPIC_BASE_URL": "https://gate.example"}), ("codex", {"OPENAI_BASE_URL": "https://api.openai.com/v1"}),
    ("claude", {"DASHSCOPE_ANTHROPIC_BASE_URL": "https://gate.example"}), ("antigravity", {"OPENAI_BASE_URL": "http://x"})])
def test_an_address_this_attempt_did_not_go_to_changes_nothing(looks, cli, env):
    assert looks(nobody(), cli=cli, env=env) is True


def test_services_of_every_tool():
    urls = netlook.services()
    assert {"https://api.anthropic.com", "https://chatgpt.com"} <= set(urls)
    assert all(get(name).services for name in ("claude", "codex", "antigravity"))


def test_the_words_real_tools_ended_with():
    assert netlook.sounds_offline("API Error: No internet route: check your connection or VPN (ENETUNREACH)")
    assert netlook.sounds_offline(None, '{"message":"Reconnecting... waiting for network (Connection failed: error)"}')
    assert not netlook.sounds_offline("unexpected status 400 Bad Request", None, "")


@pytest.mark.parametrize("total, free, refused", [(0, 0, False), (10**9, 10**6, True), (10**9, 10**9, False)])
def test_a_folder_that_cannot_say_its_size_is_not_a_full_disk(tmp_path, monkeypatch, total, free, refused):
    usage = type(shutil.disk_usage(tmp_path))(total, total - free, free)
    monkeypatch.setattr(diskroom.shutil, "disk_usage", lambda d: usage)
    room = diskroom.Room(tmp_path, tmp_path)
    assert room.again() is True                                       # 1 MB is enough to have run a check
    room.give()
    if refused:
        with pytest.raises(diskroom.DiskFull, match="99 MB more must be free"):
            diskroom.enough({"run": {"min_free_mb": 100}}, tmp_path)
    else:
        diskroom.enough({"run": {"min_free_mb": 100}}, tmp_path)


def test_only_the_persons_own_settings_count(tmp_path, monkeypatch):
    """A file in the project a sub-agent works in switches none of the three off."""
    said = "[run]\noffline_stop = false\nmin_free_mb = 0\n[routing]\nself_check = false\n"
    for name in ("tiers.toml", "settings.toml", "config.toml", "ccx.toml"):
        for at in (tmp_path, tmp_path / ".ccx", tmp_path / "config", tmp_path / "ccx"):
            at.mkdir(exist_ok=True)
            (at / name).write_text(said, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    cfg = load_config()
    assert (cfg["run"]["offline_stop"], cfg["run"]["min_free_mb"], cfg["routing"]["self_check"]) == (True, 100, True)


def test_a_queue_stops_at_a_run_that_waited_for_the_network():
    rec = {"run_id": "r1", "kind": "timeout", "offline": envfail.OFFLINE, "attempts": [{"kind": "timeout"}]}
    assert workqueue._pressure(rec) == "env"
    assert "no network" in workqueue._backpressure("env", rec)["ask"]


# ---------------------------------------------------------------- whole runs
class TestFaults(_Disk):
    """`_Disk` for its helpers; its own tests are not run again here."""
    def go_(self, *argv, off=True, **env):
        os.environ.update(env)
        with self.net(off):
            return self.ccx_here("run", "--from", "user", "--mode", "write", *argv, "write b.py")

    def net(self, off=True):
        self.asked = []
        return mock.patch.object(netlook, "offline", lambda cli, env: self.asked.append((cli, env)) or off)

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
        (cli, env), = self.asked
        self.assertEqual((cli, env["CCX_PARENT_RUN"]), ("claude", out["run_id"]))      # the attempt's own variables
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
        self.assertGreater(len(rec["attempts"]), 1)          # another one is tried: what offline above did not do

    def test_a_provider_may_be_a_server_in_the_house(self):
        oc = Outcome(ok=False, kind="error", error="ECONNREFUSED")
        with self.net():
            self.assertFalse(delegate._offline_stop(oc, {}, {}, None, {}))
            self.assertEqual((self.asked, oc.kind), ([], "error"))
        _, out = self.go_("--to", "deepseek", "--model", "deepseek-flash", "--review", "off", DEEPSEEK_API_KEY="sk-test",
                          FAKE_STATUS_CLAUDE="offline")
        self.assertEqual(self.record(out)["attempts"][0]["agent"], "deepseek")
        self.assertEqual([cli for cli, _ in self.asked if cli != "codex"], [])

    def test_a_batch_starts_nothing_more(self):
        plan = self.work / "plan.json"
        plan.write_text(json.dumps({"tasks": [{"id": f"t{i}", "brief": f"look at {i}", "mode": "read", "to": "claude",
                                               "tier": "T1", "review": "off"} for i in range(4)]}), encoding="utf-8")
        (self.hub / "ccx").mkdir(exist_ok=True)
        (self.hub / "ccx" / "tiers.toml").write_text("[defaults]\nmax_parallel = 1\n", encoding="utf-8")
        os.environ["FAKE_STATUS_CLAUDE"] = "offline"
        for how in ((), ("--lanes", "1"), ("--merge",)):
            with self.subTest(how=how), self.net():
                before = len(self.calls())
                rc, out = self.ccx_here("batch", str(plan), "--from", "user", *how)
                self.assertEqual((rc, len(self.calls()) - before), (2, 1), out)
                self.assertEqual([r["label"] for r in out["results"] if r.get("skipped")], ["t1", "t2", "t3"])

    def test_the_switch_puts_it_back_as_it_was(self):
        (self.hub / "ccx").mkdir(exist_ok=True)
        (self.hub / "ccx" / "tiers.toml").write_text("[run]\noffline_stop = false\n", encoding="utf-8")
        _, out = self.go_("--to", "claude", "--review", "off", FAKE_STATUS_CLAUDE="offline")
        self.assertNotIn("offline", self.record(out))

    @pytest.mark.serial
    def test_one_that_waits_for_the_network_until_its_limit(self):
        (self.hub / "ccx").mkdir(exist_ok=True)
        (self.hub / "ccx" / "tiers.toml").write_text("[defaults]\ntimeout_sec = 10\n", encoding="utf-8")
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
        self.assertIn("70 MB more must be free", out["error"])
        self.assertEqual((self.calls(), list(self.hub.glob("ccx/runs/*/run.json"))), ([], []))

    def test_resume_without_the_fix_is_refused(self):
        _, out = self.go_("--to", "claude", "--review", "off", FAKE_STATUS_CLAUDE="offline")
        before = len(self.calls())
        rc, again = self.ccx_here("resume", out["run_id"], "go on")
        self.assertEqual((rc != 0, again["resumed"], len(self.calls())), (True, False, before))
        self.assertIn("no network", again["needs_lead"])

    def test_a_review_that_met_it_asks_no_other_reviewer(self):
        _, out = self.go_("--to", "codex", "--review", "on", FAKE_STATUS_CLAUDE="offline", FAKE_STATUS_CODEX="done")
        rec = self.record(out)
        self.assertEqual(rec["review"]["verdict"], "not-run")
        reviews = [json.loads(f.read_text(encoding="utf-8")) for f in self.hub.glob("ccx/runs/*/run.json")]
        self.assertEqual(len([r for r in reviews if str(r.get("label")).startswith("review:")]), 1)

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
