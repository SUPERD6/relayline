"""scripts/eval/baseline_mix.py (#633): the real-use S1/S2/S3 mix from a fake ledger and fake run records. Read only;
nothing real is touched."""
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "eval"))
import pytest  # noqa: E402
import baseline_mix as BM  # noqa: E402
from ccx.config import Paths  # noqa: E402

CUT = BM.parse_cutoff("2026-12-13T23:59:59Z")


def at(day, hh=12):
    y, m, d = map(int, day.split("-"))
    return datetime(y, m, d, hh, tzinfo=timezone.utc).timestamp()


class Hub:
    def __init__(self, tmp):
        self.p = Paths(tmp / "hub")
        self.p.state.mkdir(parents=True)
        self.n = 0
        self.lines = []

    def run(self, rid=None, day="2026-12-01", stat="1 file changed, 10 insertions(+)", files=("a.py",), record=True, **row):
        self.n += 1
        rid = rid or f"r{self.n}"
        r = {"run_id": rid, "ts": at(day), "label": "work", "status": "done", "ok": True}
        r.update(row)
        self.lines.append(json.dumps(r))
        if record:
            rec = {"run_id": rid}
            if stat is not None:
                rec["diffstat"] = stat
            if files is not None:
                rec["result"] = {"files_changed": files if isinstance(files, str) else list(files)}
            d = self.p.runs / rid
            d.mkdir(parents=True, exist_ok=True)
            (d / "run.json").write_text(json.dumps(rec), encoding="utf-8")
        return rid

    def event(self, **row):
        self.lines.append(json.dumps(row))

    def build(self):
        self.p.ledger.write_text("\n".join(self.lines) + "\n", encoding="utf-8")
        return BM.build(self.p, CUT)


@pytest.fixture
def hub(tmp_path):
    return Hub(tmp_path)


def many(hub, n, **kw):
    for _ in range(n):
        hub.run(**kw)


def test_layers_and_unclassifiable(hub):
    hub.run(stat="1 file changed, 30 insertions(+), 10 deletions(-)", files=["a.py"])                   # S1 (T=40)
    hub.run(stat="no changes", files=[])                                                               # S1 (T=0)
    hub.run(stat="4 files changed, 90 insertions(+)", files=["a.py", "b.py", "c.py"])                 # S2
    hub.run(stat="5 files changed, 10 insertions(+)", files=["a.py", "b.py", "c.py", "d.py", "e.py"])  # out of scope
    hub.run(stat="2 files changed, 80 insertions(+)", files=["a.py", "b.py"])                         # F<3, T>=60
    hub.run(stat="4 files changed, 200 insertions(+)", files=["a.py", "b.py", "c.py", "d.py"])         # T>=150, F<5
    hub.run(stat="1 file changed, 5 insertions(+); 2 new untracked files", files=["a.py"])             # T not final
    d = hub.build()
    assert d["counts"] == {"S1": 2, "S2": 1, "S3": 0, "out_of_scope": 1, "unclassified": 3}
    assert d["runs_deduped"] == 7 and d["classified"] == 3


def test_boundaries(hub):
    hub.run(stat="1 file changed, 59 insertions(+)", files=["a.py"])                                   # S1
    hub.run(stat="1 file changed, 60 insertions(+)", files=["a.py"])                                   # unclassified
    hub.run(stat="3 files changed, 149 insertions(+)", files=["a.py", "b.py", "c.py"])                 # S2
    hub.run(stat="3 files changed, 150 insertions(+)", files=["a.py", "b.py", "c.py"])                 # unclassified
    hub.run(stat="2 files changed, 20 insertions(+)", files=["a.py", "b.py", "c.pyi"])                 # .pyi not counted
    c = hub.build()["counts"]
    assert (c["S1"], c["S2"], c["unclassified"]) == (2, 1, 2)


def test_tests_and_docs_are_not_code_files(hub):
    files = ["src/a.py", "tests/test_a.py", "docs/guide.md", "README.md", "src/test_b.py", "conftest.py", "x/types.pyi",
             "src\\c.py", "src/c.py"]
    assert BM.code_files(files) == 2                    # a.py and c.py (the backslash form is the same file)
    hub.run(stat="2 files changed, 20 insertions(+)", files=files)
    assert hub.build()["counts"]["S1"] == 1


def test_missing_fields_are_not_guessed(hub):
    hub.run(stat=None, files=["a.py"])                  # no diffstat
    hub.run(stat="1 file changed, 5 insertions(+)", files=None)   # no files_changed
    hub.run(record=False)                               # no run record at all
    hub.run(stat="garbled", files=["a.py"])             # unreadable diffstat
    hub.run(stat="1 file changed, 5 insertions(+)", files="a.py")  # wrong type
    hub.run(stat=None, files=["a.py", "b.py", "c.py", "d.py", "e.py"])   # F>=5 but no diffstat: still not guessed
    hub.lines.append(json.dumps({"ts": at("2026-12-01"), "label": "x", "status": "done"}))   # a run row without run_id
    d = hub.build()
    assert d["counts"]["unclassified"] == 7 and d["classified"] == 0
    assert d["counts"]["S1"] == d["counts"]["out_of_scope"] == 0


def test_dedupe_by_run_id_last_row_wins(hub):
    hub.run("same")
    hub.run("same")                                     # an escalation or resume of the same run
    hub.run("other")
    assert hub.build()["runs_deduped"] == 2
    hub.run("late", status="running")                   # last row is still running: not comparable
    hub.run("late", status="running", state="running")
    assert hub.build()["runs_deduped"] == 2


def test_cutoff(hub):
    hub.run("in1", day="2026-12-13")
    hub.run("edge")
    hub.lines[-1] = json.dumps({"run_id": "edge", "ts": CUT, "label": "w", "status": "done"})         # exactly at the cutoff
    hub.run("out1", day="2026-12-14")
    hub.run("same", day="2026-12-13")
    hub.run("same", day="2026-12-14")                   # a later row of the same run is after the snapshot: ignored
    hub.run("bad", ts=None)
    d = hub.build()
    assert d["runs_deduped"] == 3 and d["rows_after_cutoff"] == 2 and d["rows_bad_ts"] == 1


def test_excluded_kinds_are_not_counted(hub):
    hub.run(label="eval-x")
    hub.run(label="review:abc")
    hub.run(ephemeral=True)
    hub.run(no_ab=True)
    hub.run(dismissed=True)
    hub.run()
    hub.event(type="verify", run_id="r6", ok=True, ts=at("2026-12-01"))       # events are not runs
    assert hub.build()["runs_deduped"] == 1


def test_fallback_by_count(hub):
    many(hub, 19)
    d = hub.build()
    assert d["classified"] == 19 and d["equal_share_fallback"]
    assert d["w_s"] == {"S1": 1 / 3, "S2": 1 / 3, "S3": 1 / 3}
    hub.run()
    d = hub.build()
    assert d["classified"] == 20 and not d["equal_share_fallback"] and d["w_s"] == {"S1": 1.0, "S2": 0.0, "S3": 0.0}


def test_fallback_by_half(hub):
    many(hub, 20)
    many(hub, 10, stat=None)                            # unclassified = 10 of 30: not more than half
    assert not hub.build()["equal_share_fallback"]
    many(hub, 10, stat=None)                            # 20 of 40: exactly half is not "over half"
    assert not hub.build()["equal_share_fallback"]
    hub.run(stat=None)                                  # 21 of 41
    d = hub.build()
    assert d["equal_share_fallback"] and "half" in d["fallback_reasons"][0]
    assert d["w_real"]["S1"] == 1.0                     # the real share is still reported


def test_shares(hub):
    many(hub, 15)
    many(hub, 5, stat="3 files changed, 90 insertions(+)", files=["a.py", "b.py", "c.py"])
    d = hub.build()
    assert d["w_s"] == {"S1": 0.75, "S2": 0.25, "S3": 0.0}


def test_read_only_and_no_private_content(hub, tmp_path, capsys):
    hub.run(task="SECRET-TASK-TEXT", label="secret-label", cwd="/home/example/proj", files=["/home/example/proj/a.py"])
    hub.build()
    ledger_bytes = hub.p.ledger.read_bytes()
    before = {f: f.read_bytes() for f in (tmp_path / "hub").rglob("*") if f.is_file()}
    out = tmp_path / "out" / "mix.txt"
    out.parent.mkdir()
    assert BM.main(["--hub", str(tmp_path / "hub")]) == 0
    assert BM.main(["--hub", str(tmp_path / "hub"), "--json", "--out", str(out)]) == 0
    text = capsys.readouterr().out + out.read_text(encoding="utf-8")
    for private in ("SECRET", "secret", "example/proj", "r1", "a.py", str(tmp_path)):
        assert private not in text
    assert hashlib.sha256(ledger_bytes).hexdigest() in text
    after = {f: f.read_bytes() for f in (tmp_path / "hub").rglob("*") if f.is_file()}
    assert before == after


def test_empty_or_missing_ledger(tmp_path):
    p = Paths(tmp_path / "hub")
    d = BM.build(p, CUT)
    assert d["runs_deduped"] == 0 and d["equal_share_fallback"] and d["ledger_sha256"] == hashlib.sha256(b"").hexdigest()
    assert not p.state.exists()                         # looking did not create anything


def test_bad_cutoff():
    with pytest.raises(SystemExit):
        BM.main(["--cutoff", "tomorrow-ish"])


def test_files_changed_larger_than_git_count_is_unclassified(hub):
    hub.run(stat="1 file changed, 10 insertions(+)", files=["a.py", "b.py", "c.py"])
    hub.run(stat="1 file changed, 10 insertions(+); 2 new untracked files", files=["a.py"])
    d = hub.build()
    assert d["counts"]["unclassified"] == 2 and d["unclassified_untracked"] == 1


def test_latest_ts_wins_even_if_appended_out_of_order(hub):
    hub.run("x", day="2026-12-05", status="running")
    hub.lines.insert(0, hub.lines.pop())                # file order: the later row first ...
    hub.run("x", day="2026-12-02")                      # ... then an earlier done row
    assert hub.build()["runs_deduped"] == 0             # the latest row (running) decides


def test_same_comparable_count_as_daily(hub):
    from ccx import daily, ledger
    hub.run(); hub.run(label="eval-x"); hub.run(label="review:q"); hub.run(ephemeral=True); hub.run(status="running")
    hub.run()
    d = hub.build()
    rows = ledger.rows(hub.p)
    assert d["runs_deduped"] == daily._real_use(rows, [], {}, "2026-12-01", timezone.utc)["comparable"]


def test_dotdot_run_id_is_not_read(hub):
    hub.lines.append(json.dumps({"run_id": "..", "ts": at("2026-12-01"), "label": "w", "status": "done"}))
    assert hub.build()["counts"]["unclassified"] == 1
