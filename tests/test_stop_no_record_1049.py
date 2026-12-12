"""#1049: `ccx stop` on a run whose folder exists but whose run.json is not written yet. The run id is handed out
before that (`ccx run --bg` / `ccx resume --bg` print it, `ccx q ls` shows it as `live`), so the stop must leave the
request the run reads before it starts the sub-agent, not answer "no ccx run". No real process is started or ended."""
import json
import os
from unittest import mock

import pytest

from test_stop import StopEnv

from ccx import cli, delegate, ledger
from ccx import stop as stop_mod
from ccx.commands import common
from ccx.config import Paths
from ccx.stop import stop

RID = "20261211-120000-r1049"


@pytest.fixture
def hub(tmp_path):
    return Paths(hub=tmp_path / "hub")


def rows(p, rid):
    return [r for r in ledger.rows(p) if r.get("run_id") == rid and not r.get("type")]


def test_a_folder_without_a_record_gets_the_request_and_nothing_is_closed(hub):
    d = hub.runs / RID
    d.mkdir(parents=True)
    with mock.patch.object(stop_mod, "kill_tree") as kt:
        out = stop(hub, RID, wait=1)
    assert (out["run_id"], out["requested"], out["stopped"], out["killed"]) == (RID, True, False, False)
    assert out["state"] == "running" and "has just started" in out["why"] and "resume" not in out
    assert f"ccx show {RID} --wait" in out["why"]                       # plain `ccx show` needs the record
    kt.assert_not_called()
    assert (d / "stop.request").exists()
    assert sorted(f.name for f in d.iterdir()) == ["stop.request"]       # no record, no final.lock
    assert rows(hub, RID) == []


@pytest.mark.parametrize("rid", [RID, "", ".", "..", "...", ".. ", "sub/.."])
def test_what_is_not_a_run_folder_is_still_no_run(hub, rid):
    hub.runs.mkdir(parents=True)
    with pytest.raises(FileNotFoundError, match="no ccx run"):
        stop(hub, rid, wait=1)
    assert list(hub.hub.rglob("stop.request")) == []


@pytest.mark.parametrize("rid", [RID + ".", RID + " ", RID + ":x"])
def test_another_spelling_of_an_existing_run_folder_is_no_run(hub, rid):
    d = hub.runs / RID                   # Windows drops a trailing dot or space: these would open this folder
    d.mkdir(parents=True)
    with pytest.raises(FileNotFoundError, match="no ccx run"):
        stop(hub, rid, wait=1)
    assert not (d / "stop.request").exists()


def printed_run(lines):
    """The one printed line that is a JSON object with a run_id (a command may print other lines too)."""
    found = []
    for line in lines:
        try:
            value = json.loads(line)
        except ValueError:
            continue
        if isinstance(value, dict) and "run_id" in value:
            found.append(value)
    assert len(found) == 1, lines
    return found[0]


def test_a_record_written_while_the_request_goes_in_is_handled_as_a_record(hub):
    d = hub.runs / RID
    d.mkdir(parents=True)
    real = stop_mod._request

    def request(run_dir, host):                   # the run writes its record right as `ccx stop` asks
        real(run_dir, host)
        ledger.write_record(run_dir, {"run_id": RID, "to": "codex", "state": "finished", "kind": "refused",
                                      "attempts": []})
    with mock.patch.object(stop_mod, "_request", request):
        out = stop(hub, RID, wait=1)
    assert (out["stopped"], out["state"], out["kind"]) == (False, "finished", "refused")
    assert "requested" not in out and "nothing to stop" in out["why"]


class TestStopBeforeTheRecord(StopEnv):
    def test_the_id_a_bg_run_printed_can_be_stopped_before_its_record_is_written(self):
        out = []
        with mock.patch.dict(os.environ, {**self.env, "FAKE_LOG": str(self.log)}), \
                mock.patch.object(common, "detach") as detach, \
                mock.patch("builtins.print",
                           lambda *a, **k: out.append(" ".join(map(str, a))) if not k.get("file") else None):
            self.assertEqual(cli.main(["run", "--from", "claude", "--to", "codex", "--model", "gpt-6-luna",
                                       "--effort", "low", "--no-ab", "--bg", "implement x"]), 0)
            run_id = printed_run(out)["run_id"]
            out.clear()
            self.assertFalse((self.run_dir(run_id) / "run.json").exists())     # the detached child writes it later
            code = cli.main(["stop", run_id])
        detach.assert_called_once()
        answer = printed_run(out)
        self.assertEqual((code, answer.get("requested")), (0, True), answer)
        self.assertTrue((self.run_dir(run_id) / "stop.request").exists())

    def test_the_run_honours_that_request_and_starts_no_sub_agent(self):
        real = delegate._project_context
        seen = {}

        def context(cwd):                     # after the run folder is made, before run.json
            live = [d for d in (self.hub / "ccx" / "runs").iterdir() if not (d / "run.json").exists()]
            self.assertEqual(len(live), 1)
            seen["run_id"] = live[0].name
            seen["stop"] = stop(Paths(self.hub), live[0].name, wait=0.2)
            return real(cwd)
        with mock.patch.dict(os.environ, {**self.env, "FAKE_LOG": str(self.log)}), \
                mock.patch.object(delegate, "_project_context", context):
            rec = delegate.run(delegate.Request(to="codex", caller="claude", brief="change x", cwd=self.work,
                                                tier="T1", mode="write", review="off", fallback=False,
                                                escalate=False), Paths(self.hub))
        run_id = seen["run_id"]
        self.assertTrue(seen["stop"]["requested"])
        self.assertEqual(self.calls(), [])                                 # the fake CLI was never started
        stored = self.record(run_id)
        self.assertEqual((rec["run_id"], stored["state"], stored["kind"]), (run_id, "stopped", "user_stopped"))
        self.assertEqual([x["kind"] for x in self.ledger_rows(run_id)], ["user_stopped"])
