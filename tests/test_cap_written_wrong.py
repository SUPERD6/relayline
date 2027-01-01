"""A cap in the settings that is no amount (`max_usd = "$5"`, `[]`, `true`) was read as "no limit": the job ran with none and
nobody said so. It stops the job like a negative one, and `ccx doctor` names it. Fake CLIs only."""
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ccx import doctor, jobcost, onlyperson  # noqa: E402
from ccx import queue as wq  # noqa: E402
from ccx.commands.delegation import max_tokens, max_usd  # noqa: E402
from ccx.config import LimitWrong, Paths, load_config, usual_cap  # noqa: E402
from ccx.request import Request  # noqa: E402
from test_ccx import Env  # noqa: E402
from test_mcp_jobs import PATIENT, JobsEnv  # noqa: E402

WRONG_USD = ("$5", "5 USD", "5,00", "", [], [5], {}, {"a": 1}, True, False, -1, float("nan"), float("inf"), 10 ** 400)
WRONG_TOKENS = ("200000", "200k", "", [], {}, True, False, -1, 5.0, float("nan"))
SAID = r"must be 0 \(no limit\) or a positive"


@pytest.mark.parametrize("key, bad", [*(("max_usd", x) for x in WRONG_USD), *(("max_tokens", x) for x in WRONG_TOKENS)], ids=repr)
def test_what_is_no_amount_is_an_error(key, bad):
    with pytest.raises(LimitWrong, match=SAID) as e:
        usual_cap({"run": {key: bad}}, key)
    assert f"[run] {key}" in str(e.value)


def test_what_is_an_amount_is_read_as_before():
    assert [usual_cap({"run": {"max_usd": x}}, "max_usd") for x in (None, 0, 0.0, "0", 5, 0.5, "5")] == [None, None, None, None, 5, 0.5, 5]
    assert [usual_cap({"run": {"max_tokens": x}}, "max_tokens") for x in (None, 0, 200000)] == [None, None, 200000]
    assert usual_cap({}, "max_usd") is None and usual_cap({"run": None}, "max_tokens") is None
    assert jobcost.from_settings({"run": {"max_usd": 0}}, connection=True) == jobcost.CONNECTION_USD


def test_every_reader_goes_by_it():
    cfg, none = {"run": {"max_usd": "$5", "max_tokens": []}}, SimpleNamespace(max_usd=None, max_tokens=None)
    for read in (lambda: max_usd(none, cfg), lambda: max_tokens(none, cfg), lambda: jobcost.from_settings(cfg, connection=True),
                 lambda: jobcost.usual(Request(to="codex", brief="x"), cfg)):
        with pytest.raises(LimitWrong, match=SAID):
            read()
    own = SimpleNamespace(max_usd=2.0, max_tokens=300)          # what is typed for the job holds
    assert (max_usd(own, cfg), max_tokens(own, cfg)) == (2, 300)


class TestStarts(Env):
    def settings(self, text):
        f = Paths(self.hub).user_tiers
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")

    RUN = ("run", "--to", "codex", "--model", "gpt-6-luna", "--effort", "low", "--mode", "read", "--review", "off")

    def refused(self, *args, names="[run] max_usd"):
        r = self.ccx(*args)
        self.assertNotEqual(r.returncode, 0, args)
        self.assertIn(names, r.stdout + r.stderr, args)
        self.assertNotIn("Traceback", r.stdout + r.stderr, args)
        self.assertEqual(self.calls(), [], args)

    def test_nothing_starts_by_any_way(self):
        plan = self.work / "plan.json"
        plan.write_text(json.dumps({"tasks": [{"id": "a", "brief": "look at it", "to": "codex", "mode": "read"}]}), encoding="utf-8")
        self.assertEqual(self.ccx("q", "add", "one", "--brief", "one", "--to", "codex", "--mode", "read").returncode, 0)
        for text in ('max_usd = "$5"', "max_usd = []", 'max_usd = "5 USD"', "max_usd = true"):
            self.settings(f"[run]\n{text}\n")
            for args in ((*self.RUN, "x"), (*self.RUN, "--bg", "x"), (*self.RUN, "--dry-run", "x"), ("q", "run"), ("q", "run", "--max-usd", "1"),
                         ("batch", str(plan)), ("ask", "--to", "codex", "why"), ("way", "--preset", "code", "--yes", "change x")):
                self.refused(*args)
        piece = wq.load(self.work)["items"]["q1"]
        self.assertEqual((piece["status"], piece.get("failures") or 0), ("todo", 0))          # it did nothing wrong
        self.settings("[run]\nmax_tokens = []\n")
        self.refused(*self.RUN, "x", names="[run] max_tokens")
        self.settings("[run]\nmax_usd = 5\n")
        self.assertEqual(self.ccx(*self.RUN, "x").returncode, 0)
        self.assertEqual(len(self.calls()), 1)

    def test_a_job_does_not_go_on_either_and_one_with_its_own_cap_does(self):
        first = self.ccx(*self.RUN, "x")
        self.assertEqual(first.returncode, 0, first.stderr)
        rid, n = json.loads(first.stdout)["run_id"], len(self.calls())
        self.settings('[run]\nmax_usd = "$5"\n')
        r = self.ccx("resume", rid, "more")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("[run] max_usd", r.stdout + r.stderr)
        self.assertEqual(len(self.calls()), n)
        r = self.ccx("resume", rid, "--max-usd", "1", "more")           # what the job had as its cap cannot be told
        self.assertNotEqual(r.returncode, 0)
        r = self.ccx(*self.RUN, "--max-usd", "1", "y")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(json.loads((Paths(self.hub).runs / json.loads(r.stdout)["run_id"] / "run.json").read_text(encoding="utf-8"))["max_usd_cap"], 1)

    def test_a_run_table_that_is_none_hides_the_cap_in_it(self):
        for text in ("[[run]]\nmax_usd = 5\n", 'run = "max_usd = 5"\n'):
            self.settings(text)
            self.refused(*self.RUN, "x", names="[run] in tiers.toml must be a table")
        set_to = lambda key, n: self.assertEqual(self.ccx("config", "set", key, n).returncode, 0)     # in the file after it
        set_to("run.paid_daily_usd", "3")                                  # says nothing about the cap of a job
        self.refused(*self.RUN, "x", names="[run] in tiers.toml must be a table")
        for n in ("5", "0"):
            set_to("run.max_usd", n)
            self.assertEqual(self.ccx(*self.RUN, "x").returncode, 0, n)

    def test_a_cap_of_the_file_before_it_does_not_take_its_place(self):
        self.settings("[run]\nmax_usd = 50\n")
        Paths(self.hub).settings.write_text("[[run]]\nmax_usd = 5\n", encoding="utf-8")
        self.refused(*self.RUN, "x", names="[run] in settings.toml must be a table")

    def test_made_wrong_while_a_job_works_its_result_is_kept(self):
        g = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
        (self.work / "a.py").write_text("x = 1\n", encoding="utf-8")
        for args in (["init", "-q"], ["add", "a.py"], ["commit", "-qm", "init"]):
            subprocess.run([*g, *args], cwd=self.work, check=True)
        self.settings("")
        write = f"{self.work / 'a.py'}=x = 2\n;{Paths(self.hub).user_tiers}=[run]\nmax_usd = '$5'\n"       # the fake's way to do it meanwhile
        r = self.ccx("run", "--to", "codex", "--model", "gpt-6-luna", "--effort", "low", "--mode", "write", "--no-fallback", "--review", "on",
                     "change x to 2 in a.py", env={"FAKE_WRITE": write, "FAKE_REVIEW": "issues"})
        out = json.loads(r.stdout)
        rec = json.loads((Paths(self.hub).runs / out["run_id"] / "run.json").read_text(encoding="utf-8"))
        # whoever wrote it, ccx cannot tell: the person looks first, and no fix round starts
        self.assertEqual((out["kind"], out["files_changed"], rec["state"]), ("changed_outside", ["a.py"], "finished"))
        self.assertEqual(rec["review"]["verdict"], "issues")
        self.assertEqual([x["name"] for x in rec["outside"]["changed"]], [str(Paths(self.hub).user_tiers)])
        self.assertNotIn("fix_round_not_started", rec)                       # it was not even tried

    def test_made_wrong_just_before_the_fix_round_the_review_stands(self):
        from unittest import mock
        from ccx import delegate
        self.settings("[run]\nmax_usd = '$5'\n")
        p, record, side = Paths(self.hub), {"kind": "review_issues", "review": {"verdict": "issues"}}, mock.Mock()
        side.again.return_value = Request(to="codex", brief="fix it", mode="write", cwd=str(self.work))
        with mock.patch.multiple(delegate, fix_request=mock.Mock(), _write_record=mock.DEFAULT) as done:
            got = delegate._fix_round(mock.Mock(), p, load_config(p), record, self.work, self.work, side, mock.Mock(), None, mock.Mock())
        self.assertEqual(got["kind"], "review_issues")
        self.assertIn("[run] max_usd", got["fix_round_not_started"])
        done["_write_record"].assert_called_once_with(self.work, record)

    def test_made_wrong_between_two_of_a_batch_the_first_one_is_told(self):
        plan = self.work / "plan.json"
        plan.write_text(json.dumps({"tasks": [{"id": i, "brief": f"{i}: look at it", "to": "codex", "mode": "read"} for i in "ab"]}), encoding="utf-8")
        self.settings("[defaults]\nmax_parallel = 1\n")
        r = self.ccx("batch", str(plan),
                     env={"FAKE_WRITE": f"{Paths(self.hub).user_tiers}=[run]\nmax_usd = '$5'\n"})
        one, two = json.loads(r.stdout)["results"]
        self.assertEqual((r.returncode, one["ok"], two["ok"]), (2, True, False), r.stdout)
        self.assertIn("[run] max_usd", two["skipped"])

    def test_doctor_and_config_say_it(self):
        self.settings('[run]\nmax_usd = "$5"\n')
        out = self.ccx("doctor").stdout
        self.assertRegex(out, r"cap of a job +FAIL +\[run\] max_usd / --max-usd must be 0")
        r = self.ccx("config", "get", "run.max_usd")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("not '$5'", r.stdout + r.stderr)


class TestConnection(JobsEnv):
    def test_a_connection_starts_nothing_either(self):
        f = Paths(self.hub).user_tiers
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text('[run]\nmax_usd = "$5"\n', encoding="utf-8")
        said = self.client("read").call("run", task="look at it", to="codex", mode="read")
        self.assertEqual(said["state"], "not started")
        self.assertIn("[run] max_usd / --max-usd must be 0 (no limit) or a positive amount, not '$5'", said["why"])
        self.assertEqual((self.calls(), self.runs()), ([], []))
        f.write_text("", encoding="utf-8")
        c = self.client("read", server=PATIENT)
        rid = c.call("run", task="look at it", to="codex", mode="read")["id"]
        self.done(c, rid)
        f.write_text('[run]\nmax_usd = "$5"\n', encoding="utf-8")
        self.assertIn("[run] max_usd", str(c.call("run", fail=True, task="more", after=rid)))


@pytest.fixture
def hub(tmp_path, monkeypatch):
    monkeypatch.setenv("CCX_HUB", str(tmp_path / "hub"))
    p = Paths(tmp_path / "hub")
    p.user_tiers.parent.mkdir(parents=True)
    return p


def test_doctor_names_it(hub):
    assert doctor.job_caps_row(hub) is None
    hub.user_tiers.write_text('[run]\nmax_usd = "$5"\nmax_tokens = "200k"\n', encoding="utf-8")
    status, said = doctor.job_caps_row(hub)
    assert status == "FAIL" and "[run] max_usd" in said and "'$5'" in said and "[run] max_tokens" in said and "'200k'" in said
    hub.user_tiers.write_text("[[run]]\nmax_usd = 5\n", encoding="utf-8")
    assert "[run] in tiers.toml must be a table" in doctor.job_caps_row(hub)[1]


@pytest.mark.parametrize("key, bad", [("max_usd", '"$5"'), ("max_usd", "[]"), ("max_usd", '""'), ("max_tokens", "[]"), ("max_tokens", '"200k"')])
def test_an_ai_does_not_take_the_unreadable_cap_away(hub, key, bad):
    """Nobody can tell what it was to hold: another one in its place, or none for a job, counts as a higher one."""
    hub.user_tiers.write_text(f"[run]\n{key} = {bad}\n", encoding="utf-8")
    assert onlyperson._usual(SimpleNamespace(key=f"run.{key}", value="0"))
    assert onlyperson._usual(SimpleNamespace(key=f"run.{key}", value="3"))
    assert onlyperson._over(SimpleNamespace(**{key: 0}))
    req = Request(to="codex", brief="x", caps_named=(key,))
    assert jobcost.over_usual(hub, req) == [f"--{key.replace('_', '-')} 0"]
    hub.user_tiers.write_text("", encoding="utf-8")
    assert not onlyperson._usual(SimpleNamespace(key=f"run.{key}", value="3")) and not onlyperson._over(SimpleNamespace(**{key: 0}))
    assert jobcost.over_usual(hub, req) == [] and load_config(hub)["run"][key] == 0


if __name__ == "__main__":
    pytest.main([__file__, "-q"])
