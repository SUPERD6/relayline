"""#1564, #1769: what a person or a lead reads after a run whose usage could not be read says so: never 0 tokens, never
$0. A fake Codex that calls a usage field something else goes through the real commands."""
import json
import re
import time
from pathlib import Path

import pytest

from ccx import board, daily, learn, ledger, metering, queue, receipt, report, tokenflow, ui
from ccx.config import Paths
from test_ccx import Env

FAKES = Path(__file__).parent / "fakes"
RENAMED = {"FAKE_USAGE_RENAMED": "1"}
NONE_KNOWN = {"input": None, "cache_write": None, "cached": None, "output": None}


class TestThroughTheCommands(Env):
    def run_one(self, *args, env=RENAMED):
        r = self.ccx("run", "--from", "claude", "--to", "codex", "--tier", "T2", "--review", "off", *args, "x", env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_the_receipt(self):
        out = self.run_one("--max-tokens", "100000")
        self.assertEqual(out["tokens"], NONE_KNOWN)
        self.assertEqual(out["usage_unread"]["attempts"], 1)
        self.assertIn("not 0", out["usage_unread"]["note"])
        self.assertEqual(out["cap_used"]["unknown_attempts"], 1)                    # #1769
        self.assertIn("cost=unknown", out["recap"])
        self.assertNotIn("$0", out["recap"])

    def test_a_readable_run_is_as_before(self):
        out = self.run_one("--max-tokens", "100000", env={})
        self.assertGreater(out["tokens"]["input"], 0)
        self.assertNotIn("usage_unread", out)
        self.assertNotIn("unknown_attempts", out["cap_used"])
        self.assertRegex(out["recap"], r"cost=~\$0\.\d{4};")

    def test_stats_leaves_it_out_of_the_averages_and_counts_it(self):
        self.run_one(env={})
        [alone] = ledger.stats(Paths(self.hub))
        self.run_one()
        [both] = ledger.stats(Paths(self.hub))
        self.assertEqual([both[k] for k in ("avg_input", "avg_cached", "avg_output")],
                         [alone[k] for k in ("avg_input", "avg_cached", "avg_output")])
        self.assertEqual((alone["usage_unread_runs"], both["usage_unread_runs"]), (0, 1))
        self.assertIn("usage_unread_runs", self.ccx("stats").stdout)

    def test_stats_of_unread_runs_only_shows_unknown(self):
        self.run_one()
        row = self.ccx("stats").stdout.splitlines()[1]
        self.assertEqual(row.split()[5:8], ["unknown"] * 3)

    def test_the_report_makes_up_no_saving_and_no_average_from_it(self):
        self.run_one()
        p = Paths(self.hub)
        s = report.summarize(p, report.collect(p, include_lead=False))
        [row] = s["runs"]
        self.assertEqual((row["tokens"], row["saving"], s["totals"]["saving"], s["compare"]), (None, None, None, []))

    def test_the_pages(self):
        out = self.run_one()
        p = Paths(self.hub)
        d = tokenflow.Flow(p).tokens(ledger.rows(p), "all")
        self.assertEqual((d["totals"]["usage_unread"], d["totals"]["by_agent"]["codex"]["usage_unread"]), (1, 1))
        [item] = d["tasks"][0]["runs"]
        self.assertTrue(item["usage_unread"])
        rec = ledger.load_run(p, out["run_id"])
        piece = ui.piece_of_run(ui.Reader(p), rec, None, time.time(), "x")
        self.assertEqual((piece["tokens"], piece["usage_unread"]), (None, 1))


    def test_other_tools_whose_fields_changed(self):
        """Claude, Gemini and dsh: their readers give zeros, not nothing, for a field they do not know."""
        for to, renamed, known in (("claude", "usage=usage_v2,modelUsage=model_usage_v2", False),
                                   ("claude", "output_tokens=tokens_out,outputTokens=tokensOut", True),
                                   ("gemini", "stats=stats_v2", False), ("dsh", "usage=usage_v2", False)):
            with self.subTest(to=to, renamed=renamed):
                r = self.ccx("run", "--from", "user", "--to", to, "--tier", "T2", "--mode", "read", "--review", "off",
                             "--no-fallback", "--", "x",
                             env={f"CCX_{to.upper()}_BIN": str(FAKES / "renamed_usage.py"), "RENAME": renamed,
                                  "REAL_FAKE": str(FAKES / f"fake_{to}.py")})
                self.assertEqual(r.returncode, 0, r.stderr)
                out = json.loads(r.stdout)
                self.assertEqual(out["usage_unread"]["attempts"], 1)
                self.assertEqual(out["tokens"] == NONE_KNOWN, not known)
                self.assertRegex(out["recap"], r"cost=~\$0\.\d{4} \+ unknown" if known else "cost=unknown")

    def test_what_a_success_costs_comes_from_the_known_runs(self):
        self.run_one(env={})
        p = Paths(self.hub)

        def seen():
            t = report.summarize(p, report.collect(p, include_lead=False))["totals"]
            mine = tokenflow.Flow(p).tokens(ledger.rows(p), "all")["mine"]
            return t["cps"], t["quota_units_per_success"], mine["usd_per_ok"], mine["by_agent"]["codex"]["usd_per_ok"]
        alone = seen()
        self.assertGreater(alone[0], 0)
        self.run_one()
        self.run_one()
        self.assertEqual(seen(), alone)

    def test_unread_runs_only_have_no_cost_per_success(self):
        self.run_one()
        p = Paths(self.hub)
        s = report.summarize(p, report.collect(p, include_lead=False))
        self.assertIsNone(s["totals"]["cps"])
        self.assertEqual([x["runs_usage_unread"] for x in s["streams"] if "runs_usage_unread" in x], [1])
        page = report.render_html(s)
        self.assertEqual(page.count('<div class="v">unknown</div>'), 3)            # total spend, sub-agent spend, Codex credits
        self.assertEqual(page.count('<td class="r">unknown</td>'), 8)      # the run (2), its stream (4 kinds, dollars), the day
        self.assertNotIn("$0", page.split("</script>")[-1].split("Success rate")[0])
        day = daily.build(p, now=time.time())
        self.assertEqual((day["total"]["runs"], day["total"]["ae_known"]), (1, 0))
        said = daily.render(day)
        self.assertIn("API 等价 未知（0/1 次有记录）", said)
        self.assertEqual(said.count("| 未知 (0/1) |"), 2)                          # by project, by agent

    def test_the_run_pages_and_the_board(self):
        out = self.run_one()
        p = Paths(self.hub)
        rec = ledger.load_run(p, out["run_id"])
        self.assertEqual(ui._run_row(ui.Reader(p), rec)["usd_unknown"], 1)
        self.assertEqual(ui.full_run(ui.Reader(p), out["run_id"])["receipt"]["usd_unknown"], 1)
        said = board.post_run(self.work, rec, "finished")["text"]
        self.assertIn("ok, unknown", said)
        self.assertNotIn("$0", said)


@pytest.mark.parametrize("usage, gap", [
    ({}, "all"), (None, "all"), ({"input_tokens": 0, "output_tokens": 0}, "all"),
    ({"input_tokens": 9, "output_tokens": 0}, "part"), ({"input_tokens": 0, "output_tokens": 9}, "part"),
    ({"cached_input_tokens": 9, "output_tokens": 9}, ""), ({"input_tokens": 9, "output_tokens": 9}, ""),
])
def test_an_answer_is_never_made_of_no_tokens(usage, gap):
    assert metering.missing_usage(usage) == gap


def test_a_model_without_a_price_did_not_cost_nothing_on_the_tokens_page(tmp_path):
    """Its tokens were read, so it is no "usage not read"; the page's cost() goes by `usd_unknown`."""
    p = Paths(tmp_path / "hub")
    p.state.mkdir(parents=True)
    ledger.append(p, record({**GOOD, "ae_usd": None}, ts=time.time()))
    d = tokenflow.Flow(p).tokens(ledger.rows(p), "all")
    [task] = d["tasks"]
    for one in (d["totals"], d["totals"]["by_agent"]["codex"], task, task["runs"][0]):
        assert (one["usd_unknown"], bool(one.get("usage_unread")), one["usd"] or 0) == (1, False, 0)


def test_a_cost_the_cli_itself_gave_stays_in_the_recap():
    rec = {"attempts": [{**attempt(), "cost_usd": 0.0123}]}
    assert receipt._cli_cost_suffix(rec) == " (cli $0.0123)"


def test_a_discussion_says_which_turns_have_no_known_cost(tmp_path):
    from ccx import discuss
    p = Paths(tmp_path / "hub")
    p.state.mkdir(parents=True)

    def runner(agent, text, label, resume=None):
        one = attempt() if agent == "codex" else GOOD
        return {"ok": True, "run_id": "r", "attempts": [one], "result": {
            "status": "done", "summary": "CRITIQUE: agree", "key_facts": ["RECOMMENDATION: x"]}}
    d = discuss.run(p, "which one?", ["claude", "codex"], runner=runner, rounds=1)
    seen = discuss.view(d)
    assert seen["usd_unknown"] >= 1 and seen["usd"] > 0
    assert [bool(t.get("usd_unknown")) for t in seen["turns"]] == [t["agent"] == "codex" for t in seen["turns"]]


def test_the_report_in_quota_units_does_not_say_0_dollars_either(tmp_path):
    p = Paths(tmp_path / "hub")
    p.state.mkdir(parents=True)
    ledger.append(p, record(attempt(), ts=time.time()))
    s = report.summarize(p, report.collect(p, include_lead=False))
    s["billing"] = {"mode": "subscription"}
    page = report.render_html(s)
    assert "API-equivalent USD unknown" in page and "AE$ unknown" in page
    assert "1 runs (1 not read, not in units/success)" in page
    assert page.count('<div class="v">unknown</div>') == 3                      # the quota units: from the same tokens
    assert page.count('<td class="r">unknown</td>') == 10                       # ... of its day, stream and row too


def test_a_report_row_keeps_the_part_that_is_known(tmp_path):
    p = Paths(tmp_path / "hub")
    p.state.mkdir(parents=True)
    ledger.append(p, record(GOOD | {"rung": "codex:m:low"}, attempt(rung="codex:m:low"), ts=time.time()))
    s = report.summarize(p, report.collect(p, include_lead=False))
    [row] = s["runs"]
    assert (row["tokens"], row["usage_unread"], row["ae"], row["cost_unknown"]) == (15, True, 0.01, True)
    assert "15 + unknown" in report.render_html(s) and "$0.0100 + unknown" in report.render_html(s)


def test_a_chain_says_which_tokens_it_misses(tmp_path):
    p = Paths(tmp_path / "hub")
    p.state.mkdir(parents=True)
    ledger.append(p, {**record(attempt()), "run_id": "a"})
    out = ledger.chain_cost(p, ["a"])
    assert out["tokens"] == NONE_KNOWN and out["usage_unread_runs"] == 1
    ledger.append(p, {**record(GOOD), "run_id": "b"})
    out = ledger.chain_cost(p, ["a", "b"])
    assert out["tokens"]["input"] == 10 and out["usage_unread_runs"] == 1


def test_a_run_of_two_agents_is_one_run_not_read(tmp_path):
    p = Paths(tmp_path / "hub")
    p.state.mkdir(parents=True)
    ledger.append(p, record(attempt(), ts=time.time()))
    row = json.loads(p.ledger.read_text(encoding="utf-8"))
    p.ledger.write_text(json.dumps({**row, "ae_by_agent": {"codex": 0, "claude": 0}}) + "\n", encoding="utf-8")
    s = report.summarize(p, report.collect(p, include_lead=False))
    assert sum(x.get("runs_usage_unread", 0) for x in s["streams"]) == 2       # each agent's row says it
    s["billing"] = {"mode": "subscription"}
    assert "1 runs (1 not read, not in units/success)" in report.render_html(s)


def test_the_batch_a_person_approves_says_what_is_not_in_its_spending():
    from ccx import grant_actions
    op = {"kind": "dispatch", "executor": "q run", "project": "/p", "payload": {}}
    target = {"pieces": {"q1": {}}, "budget_usd": 1.0, "spent_usd": 0.0}
    said = grant_actions._describe(op, target, ready_count=1, spent_unknown=1)
    assert "limit $1.0, spent $0.0 + unknown (1 piece(s))" in said
    assert "unknown" not in grant_actions._describe(op, target, ready_count=1)


def test_a_cost_only_partly_known_teaches_no_price(monkeypatch, tmp_path):
    """What a model costs is learned from the runs whose cost is known: a floor would make it look cheap."""
    given = []

    class Skill:
        state_path = staticmethod(lambda: tmp_path / "state.json")
        load_state = staticmethod(dict)
        save_state = staticmethod(lambda *_a, **_k: None)

        @staticmethod
        def record(rung, b, ok, pri, st, cost_usd=None, seconds=None):
            given.append(cost_usd)
            return {}
    monkeypatch.setattr(learn, "module", lambda *_a: Skill)
    monkeypatch.setattr(learn, "_priors", lambda *_a: {})
    p = Paths(tmp_path / "hub")
    p.state.mkdir(parents=True)
    for one in (GOOD, attempt(), {**GOOD, "usage_partial": True}, {**GOOD, "usage_partial": True, "cost_usd": 0.5}):
        one = {"agent": "codex", "model": "m", "effort": "low", "kind": "ok", **one}
        learn.record_outcomes(p, {"route": {"b": 1.0}, "attempts": [one]}, final_ok=True)
    assert given == [0.01, None, None, 0.5]


def test_the_queue_says_its_spending_is_not_all_known():
    assert queue.spent_unknown({"items": {"q1": {"cost_usd": 0, "cost_unknown": True}, "q2": {}}}) == {
        "spent_usd": None, "spent_unknown_pieces": 1}
    assert queue.spent_unknown({"items": {"q1": {"cost_usd": 0.2, "cost_unknown": True}}}) == {"spent_unknown_pieces": 1}
    assert queue.spent_unknown({"items": {"q2": {}}}) == {}


def test_the_short_queue_list_says_it_too(tmp_path, monkeypatch):
    from ccx.commands import workqueue
    monkeypatch.setenv("CCX_HUB", str(tmp_path / "hub"))
    queue.add(tmp_path, "one", "do a")
    q = queue.load(tmp_path)
    q["budget_usd"] = 5
    for usd, said in ((0, "spent unknown of $5"), (0.2, "spent $0.200 + unknown of $5")):
        q["items"][q["order"][0]].update(cost_usd=usd, cost_unknown=True)
        assert said in workqueue.compact_ls(tmp_path, q)


def attempt(**kw):
    return {"agent": "codex", "ok": True, "kind": "ok", "started_at": "2026-12-23T00:00:00+00:00", "ae_usd": None,
            "usage": {}, **kw}


GOOD = attempt(ae_usd=0.01, usage={"input_tokens": 10, "output_tokens": 5})


@pytest.mark.parametrize("a, unread", [
    (attempt(), True),
    (attempt(usage=None), True),
    (attempt(usage=[1]), True),
    (attempt(usage_partial=True, ae_usd=0.01, usage={"input_tokens": 5}), True),       # only a floor
    (attempt(usage={"input_tokens": 10}), False),                                       # no price, but the tokens are known
    (attempt(kind="quota"), False),                                                     # refused on the spot
    (attempt(started_at=None), False),                                                  # never started
    (attempt(ae_usd=0.0, usage={"input_tokens": 0, "output_tokens": 0}), False),        # it says 0
    (GOOD, False),
    ("not an attempt", False),
])
def test_the_one_rule(a, unread):
    assert metering.usage_unread(a) is unread


def record(*atts, **kw):
    return {"run_id": "r1", "to": "codex", "tier": "T2", "cwd": "/nowhere", "state": "finished", "ok": True, "kind": "ok",
            "attempts": list(atts), "result": {"status": "done"}, **kw}


def test_a_known_part_is_shown_as_such():
    out = receipt.compact(record(GOOD, attempt()))
    assert out["tokens"]["input"] == 10 and out["usage_unread"]["attempts"] == 1
    assert "cost=~$0.0100 + unknown" in receipt.recap(record(GOOD, attempt()), out)


def test_a_review_that_could_not_be_read_counts_too():
    rec = record(GOOD, cap_chain={"usd": 0, "tokens": 0, "cache_reads": 0, "unknown_attempts": 1},
                 review={"verdict": "pass", "usd": 0, "usd_unknown": 1, "used": {"tokens": 0}, "used_unknown": 1})
    out = receipt.compact(rec)
    assert out["cap_used"]["unknown_attempts"] == 2                          # the one before it, and the review
    assert "+ unknown" in receipt.recap(rec, out)


def test_an_older_row_with_nothing_read_is_recognised():
    row = {"run_id": "r1", "to": "codex", "usage": {"input": 0}, "usage4": {}, "ae_usd": None, "ae_unknown": 1}
    assert ledger.row_usage_unread(row)
    assert not ledger.row_usage_unread({**row, "usage4": {"input_tokens": 4}})           # only its price is unknown


def test_the_page_has_words_for_it():
    folder = Path(ui.__file__).parent / "ui_static"
    strings = json.loads((folder / "strings.json").read_text(encoding="utf-8"))
    assert all({"tok_unread", "tok_unread_n", "cost_unknown"} <= set(strings[lang]) for lang in ("zh", "en"))
    app = (folder / "app.js").read_text(encoding="utf-8")
    for one in ("r", "b", "g", "T"):                # a run, an agent, a task, the total
        assert f"{one}.usage_unread" in app and f"cost({one})" in app
    assert not re.findall(r"usd\((?:x|tn|tk|T|c|g|b)\.(?:usd|spent)\b", app)        # talks, tasks, the tokens page
    # the places that show what runs cost go through cost(), which knows "unknown"
    assert not re.findall(r"usd\((?:w|d|r|s|p|receipt)\.usd\b", app)
