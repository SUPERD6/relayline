"""#1564, #1769: what a person or a lead reads after a run whose usage could not be read says so: never 0 tokens, never
$0. A fake Codex that calls a usage field something else goes through the real commands."""
import json
import re
import time
from pathlib import Path

import pytest

from ccx import ledger, metering, receipt, report, tokenflow, ui
from ccx.config import Paths
from test_ccx import Env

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
    assert all({"tok_unread", "tok_unread_n"} <= set(strings[lang]) for lang in ("zh", "en"))
    assert len(re.findall(r"tok_unread", (folder / "app.js").read_text(encoding="utf-8"))) >= 3
