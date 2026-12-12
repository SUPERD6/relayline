"""#1100: the offline eval scripts skip a run.json / result line that is valid JSON but not an object, and read the
other records as usual. Fake folders only; no real CLI, no model call."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "eval"))
import b1_skip_count as B1  # noqa: E402
import c4_must_filter as C4  # noqa: E402
import c3_check_reuse as C3  # noqa: E402
import common as eval_common  # noqa: E402
import fixround_replay as F  # noqa: E402
import offline_common as oc  # noqa: E402


def put_run(d: Path, content) -> Path:
    d.mkdir(parents=True)
    f = d / "run.json"
    f.write_text(content if isinstance(content, str) else json.dumps(content), encoding="utf-8")
    return f


@pytest.mark.parametrize("text", ["[]", "3", '"x"', "null"])
def test_offline_common_load_run_rejects_non_object(tmp_path, text):
    f = put_run(tmp_path / "a", text)
    with pytest.raises(ValueError):
        oc.load_run(f)
    assert oc.load_run(put_run(tmp_path / "b", {"run_id": "ok"})) == {"run_id": "ok"}


def test_offline_common_load_stays_generic(tmp_path):
    """load() is a plain JSON reader: c4_must_filter accepts a rows file that is a list."""
    assert oc.load(put_run(tmp_path / "a", "[1, 2]")) == [1, 2]


def test_c4_dry_run_accepts_list_shaped_rows_file(tmp_path):
    hub = tmp_path / "h-1-t-ccx2"
    for rid, rec in (("b", {"run_id": "b", "review": {"run_id": "rv", "verdict": "issues"}}),
                     ("rv", {"run_id": "rv", "caller": "ccx-review"})):
        put_run(hub / "ccx" / "runs" / rid, rec)
    (hub / "ccx" / "runs" / "rv" / "prompt.md").write_text("## The task it was given\nT\n\n## Answer\nx", "utf-8")
    rows = [{"hub": str(hub), "run": "b", "issues": ["[must] a", "[note] b"], "outcome": "pass->pass"}]
    f = tmp_path / "rows.json"
    f.write_text(json.dumps(rows), encoding="utf-8")
    out = C4.main(["--rows", str(f), "--dry-run"])
    assert out["rounds"] == 1 and out["by_outcome"] == {"pass->pass": 1}


def unit_runs(base: Path, tag: str, bad_text: str, good: dict) -> None:
    runs = base / tag / "h-1-task-arm" / "ccx" / "runs"
    put_run(runs / "bad", bad_text)
    put_run(runs / "good", good)


def test_b1_rows_skips_non_object_run_json(tmp_path):
    unit_runs(tmp_path, "r5c", "[]", {"run_id": "good", "caller": "ccx-review"})
    assert B1.rows(tmp_path, ["r5c"], None) == []      # no AttributeError; the good run is a review run, so no row


def test_b1_rows_keeps_other_records(tmp_path):
    unit_runs(tmp_path, "r5c", "3", {"run_id": "good", "review": {"run_id": "rv1", "verdict": "pass"}})
    rows = B1.rows(tmp_path, ["r5c"], None)
    assert [r["run_id"] for r in rows] == ["good"]


def test_c3_run_rows_skips_non_object_run_json(tmp_path):
    good = {"run_id": "good", "mode": "write", "check": {"cmd": "pytest", "passed": True, "seconds": 1}}
    unit_runs(tmp_path, "r5c", "[]", good)
    rows = C3.run_rows(tmp_path, ["r5c"])
    assert [r["run_id"] for r in rows] == ["good"]


def test_hub_runs_skips_non_object_run_json(tmp_path):
    runs = tmp_path / "ccx" / "runs"
    put_run(runs / "bad", "[]")
    put_run(runs / "good", {"run_id": "good"})
    assert list(oc.hub_runs(tmp_path)) == ["good"]


@pytest.mark.parametrize("text", ["[]", "3"])
def test_fixround_load_runs_skips_non_object(tmp_path, text):
    runs = tmp_path / "ccx" / "runs"
    put_run(runs / "bad", text)
    put_run(runs / "good", {"run_id": "good"})
    out = F.load_runs(tmp_path)
    assert list(out) == ["good"]
    assert out["good"]["_dir"].endswith("good")


def test_offline_common_read_jsonl_skips_non_object_lines(tmp_path):
    f = tmp_path / "results.jsonl"
    f.write_text('{"tag": "r5c", "label": "L1"}\n3\n[]\nnot json\n{"tag": "r5c", "label": "L2"}\n', encoding="utf-8")
    assert oc.read_jsonl(f) == [{"tag": "r5c", "label": "L1"}, {"tag": "r5c", "label": "L2"}]
    assert sorted(oc.results(f, ["r5c"])) == ["L1", "L2"]       # no AttributeError on `3`


def test_r3_rescore_refuses_to_rewrite_a_file_with_non_object_lines(tmp_path, capsys):
    import argparse
    import r3
    f = tmp_path / "results.jsonl"
    raw = b'3\r\n{"task": "t", "round": 1, "arm": "a", "ok": true, "error": "x"}\n'
    f.write_bytes(raw)
    rc = r3.cmd_rescore(argparse.Namespace(file=str(f), tasks="", workdir=str(tmp_path / "work")))
    assert rc != 0
    assert f.read_bytes() == raw
    assert "non-object" in capsys.readouterr().err


def test_common_read_jsonl_skips_non_object_lines(tmp_path, capsys):
    f = tmp_path / "results.jsonl"
    f.write_text('{"a": 1}\n3\n[]\n{"a": 2}\n', encoding="utf-8")
    assert eval_common.read_jsonl(f) == [{"a": 1}, {"a": 2}]
    assert "skipped 2" in capsys.readouterr().err
