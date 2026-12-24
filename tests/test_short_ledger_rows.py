"""A run row of the ledger that lacks something, and a hub in the format of a newer ccx: said, never passed over (#1895)."""
import json
import time

import pytest

from ccx import cli, doctor, ledger, report, ui
from ccx.commands import install
from ccx.config import paths

WHOLE = {"run_id": "20261224-000000-aaaa", "label": "x", "to": "codex", "caller": "claude", "tier": "T2", "start_tier": "T2",
         "ok": True, "status": "done", "rungs": ["codex:m:high"], "sessions": ["s"], "attempts": 1, "seconds": 3.0,
         "usage": {"input": 10, "cached": 5, "output": 2}, "usage4": {"input_tokens": 10, "output_tokens": 2},
         "ae_usd": 0.1, "ae_by_agent": {"codex": 0.1}, "quota_by_agent": {"codex": 1.0}, "quota_units": 1.0, "cost_usd": None}
STATS = {"to", "usage"}                                  # what the table of `ccx stats` cannot do without
SUMMARY = {"to", "run_id"}                               # and `--summary` and the report


def _ledger(*rows):
    p = paths()
    p.ledger.parent.mkdir(parents=True, exist_ok=True)
    p.ledger.write_text("".join(r if isinstance(r, str) else json.dumps({"ts": time.time(), **r}) + "\n" for r in rows),
                        encoding="utf-8")
    return p


def _said(capsys, *argv):
    assert cli.main(list(argv)) == 0, argv
    return capsys.readouterr().out


@pytest.mark.parametrize("key", sorted(WHOLE))
def test_a_row_that_lacks_a_field_takes_no_other_row_with_it(capsys, key):
    lacking = {k: v for k, v in WHOLE.items() if k != key}
    for bad in (lacking, {**WHOLE, key: None}):
        p = _ledger(WHOLE | {"run_id": "20261224-000000-bbbb"}, bad, WHOLE | {"run_id": "20261224-000000-cccc"})
        left = key in STATS
        table = _said(capsys, "stats")
        assert sum(r["runs"] for r in ledger.stats(p)) == 3 - left and table.count("codex") == 1 + (key == "start_tier")
        assert ("1 ledger line(s) not counted here" in table) == left, table
        said = json.loads(_said(capsys, "stats", "--summary"))
        left = key in SUMMARY
        assert said["totals"]["runs"] == 3 - left and said.get("ledger_lines_left_out", 0) == left
        assert ("ledger_note" in said) == left
        page = report.render_html(report.summarize(p, report.collect(p, include_lead=False)))
        assert ("lack something every run has" in page) == left
        for argv in (["report", "--daily"], ["lead"], ["ability"]):
            assert cli.main(argv) == 0, argv
        capsys.readouterr()


@pytest.mark.parametrize("bad", [{"usage": {"input": None}, "usage4": {"input_tokens": None}}, {"usage": 3, "usage4": 3},
                                 {"usage": 3, "usage4": 3, "quota_units": None}, {"usage4": 3, "ae_usd": None},
                                 {"usage": {"input": "x"}, "usage4": None, "quota_units": None},
                                 {"ae_usd": "0.1"}, {"seconds": "3"}, {"ae_by_agent": {"codex": 0.1, "claude": None}},
                                 {"to": ["codex"]}])
def test_a_field_of_the_wrong_kind_is_left_out_and_said(capsys, bad):
    _ledger(WHOLE | {"run_id": "20261224-000000-bbbb"}, WHOLE | bad)
    assert "1 ledger line(s) not counted here" in _said(capsys, "stats")
    said = json.loads(_said(capsys, "stats", "--summary"))
    assert said["totals"]["runs"] == 1 and said["ledger_lines_left_out"] == 1


def test_sessions_of_another_kind_cost_the_run_nothing(capsys):
    for sessions in (5, "abc", [["x"], None, "s"]):
        p = _ledger(WHOLE | {"sessions": sessions})
        assert json.loads(_said(capsys, "stats", "--summary"))["totals"]["runs"] == 1
        assert ledger.run_sessions(ledger.rows(p)) == ({"s"} if isinstance(sessions, list) else set())


def test_the_page_says_what_this_month_leaves_out(capsys):
    p = _ledger(WHOLE, {k: v for k, v in WHOLE.items() if k != "to"})
    month = ui.month_view(ui.Reader(p))
    assert (month["runs"], month["left_out"]) == (1, 1)


def test_tokens_in_either_form_are_enough_for_the_summary(capsys):
    _ledger(WHOLE | {"usage": None}, WHOLE | {"usage4": None, "run_id": "20261224-000000-bbbb"},
            WHOLE | {"usage": None, "usage4": None, "run_id": "20261224-000000-cccc"})
    said = json.loads(_said(capsys, "stats", "--summary"))
    assert said["totals"]["runs"] == 2 and said["ledger_lines_left_out"] == 1


def test_damaged_lines_and_rows_without_a_date_are_counted_as_left_out(capsys):
    p = _ledger(WHOLE, "{damaged\n", WHOLE | {"ts": None})
    assert "1 ledger line(s) not counted here" in _said(capsys, "stats")           # this table asks for no date
    assert json.loads(_said(capsys, "stats", "--summary"))["ledger_lines_left_out"] == 2
    before = p.ledger.read_bytes()
    s = report.summarize(p, report.collect(p, include_lead=False))
    assert "1 damaged line(s) of the ledger" in report.render_html(s) and s["ledger_lines_damaged"] == 1
    assert ledger.left_out(p) == 1 and p.ledger.read_bytes() == before


def test_a_verdict_that_does_not_say_which_way_stops_nothing(capsys):
    _ledger(WHOLE, {"type": "verify", "run_id": WHOLE["run_id"]})
    assert json.loads(_said(capsys, "stats", "--summary"))["totals"]["runs"] == 1


def test_nothing_is_said_when_every_line_counts_and_no_runs_yet_only_when_there_are_none(capsys):
    _ledger(WHOLE)
    assert "not counted" not in _said(capsys, "stats")
    assert "ledger_note" not in json.loads(_said(capsys, "stats", "--summary"))
    _ledger({k: v for k, v in WHOLE.items() if k != "to"})
    out = _said(capsys, "stats")
    assert "no runs yet" not in out and "1 ledger line(s) not counted here" in out
    _ledger()
    assert _said(capsys, "stats").strip() == "no runs yet"


@pytest.mark.parametrize("text, says", [('{"hub_format": 3, "ccx": "9.1.0"}', "3, from a newer ccx (this one knows 2)"),
                                        ('{"hub_format": "x"}', "is damaged"), ("{", "is damaged"),
                                        ("[]", "is damaged")])
def test_init_leaves_a_hub_format_it_does_not_know(capsys, text, says):
    p = paths()
    p.state.mkdir(parents=True, exist_ok=True)
    f = p.state / "version.json"
    f.write_text(text, encoding="utf-8")
    out = json.loads(_said(capsys, "init"))
    assert out["migrated"] == [] and says in out["hub_format"] and f.read_text(encoding="utf-8") == text
    doctor.doctor(p)
    row = next(line for line in capsys.readouterr().out.splitlines() if "hub format" in line)
    assert says in row and "WARN" in row


def test_an_older_hub_is_still_brought_up(tmp_path):
    p = paths()
    p.state.mkdir(parents=True, exist_ok=True)
    f = p.state / "version.json"
    for old in ('{"ccx": "0.1"}', '{"hub_format": 1}'):
        f.write_text(old, encoding="utf-8")
        assert install._migrate_hub(p)[0].startswith("1->2")
        assert json.loads(f.read_text(encoding="utf-8"))["hub_format"] == doctor.HUB_FORMAT
        assert install._migrate_hub(p) == [] and "hub_format" not in install.init_hub()


def test_a_version_file_that_cannot_be_opened_is_not_called_damaged(monkeypatch):
    p = paths()
    monkeypatch.setattr("pathlib.Path.read_text", lambda self, **k: (_ for _ in ()).throw(PermissionError(13, "denied")))
    found = doctor.hub_format(p)
    monkeypatch.undo()
    assert "denied" in doctor.hub_format_note(found) and "Delete" not in doctor.hub_format_note(found)
