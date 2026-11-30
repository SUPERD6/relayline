"""The baseline comparison's frozen mixed task file (#631): `--split baseline --tasks-file F --tasks-sha256 H`.
Fake files in a temp directory and the fake CLIs only: no real task file, no real CLI, no paid request."""
import hashlib
import json
from pathlib import Path
import sys

import pytest

from test_p4_baseline import FLAGS, baseline_engine, run_script  # noqa: F401
from test_p4_long_session import fake_engine  # noqa: F401  (fixture)
from test_p4_round2 import dry, task_file

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "eval"))
import baseline_tasks as BT
import p4_long_session as P

# layer, source, repository for six tasks: S1 and S2 share a repository (one cluster across layers), S3 is authored
LAYOUT = [("S1", "upstream", "own/alpha"), ("S2", "upstream", "own/beta"), ("S3", "authored", "scaffold"),
          ("S1", "upstream", "own/beta"), ("S2", "upstream", "own/gamma"), ("S3", "authored", "scaffold")]


def rows(layout=LAYOUT):
    return [{"id": f"r2-{i}", "repo": repo, "commit": hashlib.sha1(str(i).encode()).hexdigest(), "brief": f"Task {i}.",
             "tests": ["tests/test_new.py"], "code": ["pkg/mod.py"], "stratum": s, "source": src}
            for i, (s, src, repo) in enumerate(layout, 1)]


def write(tmp_path, accepted=None, name="baseline.json", **top):
    doc = {"schema": BT.SCHEMA, "accepted": rows() if accepted is None else accepted, **top}
    doc = {k: v for k, v in doc.items() if v is not None}
    f = tmp_path / name
    f.write_text(json.dumps(doc), encoding="utf-8", newline="")
    return f, hashlib.sha256(f.read_bytes()).hexdigest()


def args(f, sha, *extra):
    return ["--split", "baseline", "--tasks-file", str(f), "--tasks-sha256", sha, *extra]


# ------------------------------------------------------------------ the loader

def test_the_loader_keeps_file_order_and_derives_stratum_source_and_cluster(tmp_path):
    f, sha = write(tmp_path)
    tasks = BT.load(f, sha)
    assert [t["id"] for t in tasks] == [f"r2-{i}" for i in range(1, 7)]               # the file's order, not sorted
    assert [(t["stratum"], t["source"], t["cluster"]) for t in tasks] == [
        ("S1", "upstream", "own/alpha"), ("S2", "upstream", "own/beta"), ("S3", "authored", "authored"),
        ("S1", "upstream", "own/beta"), ("S2", "upstream", "own/gamma"), ("S3", "authored", "authored")]
    assert all(t["split"] == "baseline" for t in tasks)
    # a repository in two layers is one cluster; every authored task shares the one cluster "authored"
    assert {t["cluster"] for t in tasks} == {"own/alpha", "own/beta", "own/gamma", "authored"}
    assert BT.row_fields(tasks[2]) == {"stratum": "S3", "source": "authored", "cluster": "authored"}


def test_a_matching_cluster_key_in_the_file_is_accepted(tmp_path):
    accepted = rows()
    accepted[0]["cluster"] = "own/alpha"
    accepted[2]["cluster"] = "authored"
    f, sha = write(tmp_path, accepted)
    assert len(BT.load(f, sha)) == 6


def test_a_wrong_sha_is_refused_with_expected_and_actual_before_anything_is_parsed(tmp_path):
    f, sha = write(tmp_path)
    for bad in ("0" * 64, sha.upper()[:-1] + "Z", "", sha[:-1], None):
        with pytest.raises(SystemExit) as e:
            BT.load(f, bad)
        text = str(e.value)
        assert "SHA-256 mismatch" in text and f"expected {bad}" in text and f"actual {sha}" in text
        assert "no model called" in text
    f.write_bytes(f.read_bytes() + b"\n")                  # a file edited after freezing no longer matches its SHA
    with pytest.raises(SystemExit, match="SHA-256 mismatch"):
        BT.load(f, sha)
    garbage = tmp_path / "garbage.json"                    # the SHA is checked first, so a bad file with a bad SHA says so
    garbage.write_bytes(b"\xff\xfe not json")
    with pytest.raises(SystemExit, match="SHA-256 mismatch"):
        BT.load(garbage, "0" * 64)


def test_an_uppercase_sha_that_is_the_right_value_is_accepted(tmp_path):
    f, sha = write(tmp_path)
    assert len(BT.load(f, sha.upper())) == 6


def mutate(fn):
    accepted = rows()
    fn(accepted)
    return accepted


SCHEMA_CASES = [
    ("no schema", dict(schema=None), None, "schema"),
    ("other schema", dict(schema="relayline-baseline-tasks/2"), None, "schema"),
    ("empty list", {}, [], "non-empty list"),
    ("unknown stratum", {}, mutate(lambda a: a[0].update(stratum="S4")), "stratum must be one of"),
    ("unknown source", {}, mutate(lambda a: a[0].update(source="scraped")), "source must be one of"),
    ("S3 from upstream", {}, mutate(lambda a: a[2].update(source="upstream")), "comes from source authored"),
    ("S1 authored", {}, mutate(lambda a: a[0].update(source="authored")), "comes from source upstream"),
    ("cluster disagrees", {}, mutate(lambda a: a[0].update(cluster="own/other")), "disagrees with the rule"),
    ("authored with a repo cluster", {}, mutate(lambda a: a[2].update(cluster="scaffold")), "disagrees with the rule"),
    ("duplicate id", {}, mutate(lambda a: a[1].update(id="r2-1")), "duplicate task id"),
    ("no id", {}, mutate(lambda a: a[0].pop("id")), "id"),
    ("blank repo", {}, mutate(lambda a: a[0].update(repo="  ")), "repo"),
    ("repo with trailing space", {}, mutate(lambda a: a[0].update(repo="own/alpha ")), "repo"),
    ("short commit", {}, mutate(lambda a: a[0].update(commit="abc")), "40-hex"),
    ("upper-case commit", {}, mutate(lambda a: a[0].update(commit="A" * 40)), "40-hex"),
    ("tests not a list", {}, mutate(lambda a: a[0].update(tests="tests/x.py")), "tests must be"),
    ("empty code", {}, mutate(lambda a: a[0].update(code=[])), "code"),
    ("same upstream commit twice", {}, mutate(lambda a: a[3].update(repo="own/alpha", commit=a[0]["commit"])),
     "appears twice"),
    ("task not an object", {}, mutate(lambda a: a.__setitem__(0, "x")), "not an object"),
    ("a layer is missing", {}, [r for r in rows() if r["stratum"] != "S3"], "no task in layer S3"),
]


@pytest.mark.parametrize("why,top,accepted,message", SCHEMA_CASES, ids=[c[0] for c in SCHEMA_CASES])
def test_schema_problems_are_refused_even_with_the_right_sha(tmp_path, why, top, accepted, message):
    f, sha = write(tmp_path, accepted, **top)
    with pytest.raises(SystemExit) as e:
        BT.load(f, sha)
    assert message in str(e.value) and "no model called" in str(e.value)


def test_a_non_object_top_level_and_invalid_json_are_refused(tmp_path):
    for body in (b"[]", b"not json", b"\xff\xfe\x00"):
        f = tmp_path / "x.json"
        f.write_bytes(body)
        with pytest.raises(SystemExit, match="no model called"):
            BT.load(f, hashlib.sha256(body).hexdigest())


def test_a_round_2_file_is_not_a_baseline_file(tmp_path):
    f, sha = task_file(tmp_path, 3)                          # {"accepted": [...]}, no schema, no stratum
    with pytest.raises(SystemExit, match="schema"):
        BT.load(f, sha)


# ------------------------------------------------------------------ the script: dry run and refusals

def test_dry_run_prints_sha_layer_counts_clusters_and_who_goes_first(tmp_path):
    f, sha = write(tmp_path)
    r = run_script(args(f, sha, "--arms", "self,ccxroute", *FLAGS), tmp_path)
    assert r.returncode == 0, r.stderr
    plan = json.loads(r.stdout)
    facts = plan["baseline_tasks"]
    assert facts["tasks_file_sha256"] == sha == plan["tasks_file_sha256"]
    assert facts["tasks"] == 6 and facts["per_stratum"] == {"S1": 2, "S2": 2, "S3": 2}
    assert facts["per_source"] == {"upstream": 4, "authored": 2}
    assert facts["clusters"] == 4 and facts["tasks_per_cluster"] == {"authored": 2, "own/alpha": 1, "own/beta": 2,
                                                                     "own/gamma": 1}
    # the order in the dry run is the schedule's: the file's task order, the arms alternating from the first task
    expected = P.schedule(BT.load(f, sha), 1, ("self", "ccxroute"), 1)
    assert plan["units"] == expected
    assert [(o["task"], o["first_arm"]) for o in facts["order"]] == [
        (f"r2-{i}", "self" if i % 2 else "ccxroute") for i in range(1, 7)]
    assert [o["stratum"] for o in facts["order"]] == [s for s, _, _ in LAYOUT]
    again = run_script(args(f, sha, "--arms", "self,ccxroute", *FLAGS), tmp_path)
    assert json.loads(again.stdout)["baseline_tasks"] == facts and json.loads(again.stdout)["units"] == plan["units"]
    assert plan["isolation"] and "arm_settings" in plan                         # inherits the round-2 behaviour


def test_dry_run_with_a_wrong_sha_refuses_and_says_expected_and_actual(tmp_path):
    f, sha = write(tmp_path)
    r = dry(args(f, "f" * 64, "--arms", "self,ccxlong", "--episode-size", "1", "--budget", "10"), tmp_path)
    assert r.returncode != 0 and r.stdout == ""
    assert f"expected {'f' * 64}" in r.stderr and f"actual {sha}" in r.stderr and "no model called" in r.stderr


def test_the_split_needs_both_options_and_other_splits_still_refuse_them(tmp_path):
    f, sha = write(tmp_path)
    for extra in ([], ["--tasks-file", str(f)], ["--tasks-sha256", sha]):
        r = dry(["--split", "baseline", *extra, "--budget", "10"], tmp_path)
        assert r.returncode != 0 and "requires --tasks-file and --tasks-sha256" in r.stderr
    r = dry(["--split", "dev", "--tasks-file", str(f), "--tasks-sha256", sha, "--budget", "10"], tmp_path)
    assert r.returncode != 0 and "only for --split r2b / r2c / baseline" in r.stderr


def test_existing_splits_keep_their_plan_and_never_print_the_baseline_tasks_block(tmp_path):
    f, sha = task_file(tmp_path, 4)
    plain = dry(["--split", "dev", "--budget", "10"], tmp_path)
    r2 = dry(["--split", "r2b", "--tasks-file", str(f), "--tasks-sha256", sha, "--arms", "self,ccxcheapfirst2",
              "--budget", "10"], tmp_path)
    assert plain.returncode == r2.returncode == 0
    for plan in (json.loads(plain.stdout), json.loads(r2.stdout)):
        assert "baseline_tasks" not in plan and "baseline" not in plan
    assert "isolation" in json.loads(r2.stdout) and "isolation" not in json.loads(plain.stdout)
    # a round-2 file under the baseline split is refused: the two formats are never mixed up
    wrong = dry(args(f, sha, "--arms", "self,ccxlong", "--episode-size", "1", "--budget", "10"), tmp_path)
    assert wrong.returncode != 0 and "schema" in wrong.stderr
    # and the split choices only grew by baseline
    assert set(next(x for x in P.parser()._actions if x.dest == "split").choices) == {
        "dev", "final", "all", "p5", "dispatch", "r2b", "r2c", "baseline"}


# ------------------------------------------------------------------ result rows

def test_a_fake_run_writes_stratum_source_repo_and_cluster_into_every_row(fake_engine, monkeypatch, tmp_path):  # noqa: F811
    a, ts, log = baseline_engine(fake_engine, monkeypatch, tmp_path, n=6)
    f, sha = write(tmp_path)
    a.split, a.tasks_file, a.tasks_sha256 = "baseline", f, sha
    ts = P.load_tasks(a)
    assert len(ts) == 6
    assert P.run_experiment(a, ts, P.schedule(ts, 1, ("self", "ccxroute"), 1)) == 0
    out = P.read_jsonl(a.out)
    assert len(out) == 12
    want = {t["id"]: t for t in ts}
    for row in out:
        t = want[row["task"]]
        assert (row["stratum"], row["source"], row["repo"], row["cluster"]) == (
            t["stratum"], t["source"], t["repo"], t["cluster"])
    # the names the baseline summary reads (stratum, source, repo): the row of an authored task has source authored
    assert {r["source"] for r in out if r["stratum"] == "S3"} == {"authored"}
    assert {r["cluster"] for r in out if r["source"] == "authored"} == {"authored"}
    # both arms of a task carry the same task facts, in the same task order
    assert [r["task"] for r in out if r["arm"] == "self"] == [r["task"] for r in out if r["arm"] == "ccxroute"]


def test_a_round_2_run_keeps_its_rows_without_the_new_fields(fake_engine, monkeypatch, tmp_path):  # noqa: F811
    a, ts, log = baseline_engine(fake_engine, monkeypatch, tmp_path, n=2)
    a.split = "r2b"
    assert P.run_experiment(a, ts, P.schedule(ts, 1, ("self", "ccxroute"), 1)) == 0
    for row in P.read_jsonl(a.out):
        assert not {"stratum", "cluster"} & set(row)
        assert row.get("source") is None                         # round 2 sets it from the task, as before


def test_a_failed_row_still_carries_layer_source_and_cluster(fake_engine, monkeypatch, tmp_path):  # noqa: F811
    a, ts, log = baseline_engine(fake_engine, monkeypatch, tmp_path, n=3)
    f, sha = write(tmp_path)
    a.split, a.tasks_file, a.tasks_sha256 = "baseline", f, sha
    ts = P.load_tasks(a)

    def boom(*_a, **_k):
        raise RuntimeError("material broke")
    monkeypatch.setattr(P.Episode, "step", boom)
    P.run_experiment(a, ts, P.schedule(ts, 1, ("self", "ccxroute"), 1))
    out = P.read_jsonl(a.out)
    assert out and all(r["environment_error"] for r in out)
    want = {t["id"]: t for t in ts}
    for row in out:
        t = want[row["task"]]
        assert (row["stratum"], row["source"], row["repo"], row["cluster"]) == (
            t["stratum"], t["source"], t["repo"], t["cluster"])
