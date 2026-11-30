"""The baseline comparison's frozen mixed task file (#631; preregistration docs/research/prereg/2026-11-28-baseline.zh.md,
section 2).

`p4_long_session.py --split baseline --tasks-file F --tasks-sha256 H` reads one frozen JSON file of stratified tasks:

    {"schema": "relayline-baseline-tasks/1",
     "accepted": [{"id", "repo", "commit", "brief", "tests", "code", "stratum", "source", ...}, ...]}

  stratum  S1 small, S2 medium (both upstream commits), S3 a bundle of mechanical changes (newly written).
  source   "upstream" (S1, S2) or "authored" (S3); the two always go together.
  cluster  the resampling cluster, derived and never free: an upstream task's repository (across layers, so one
           repository in S1 and S2 is one cluster), "authored" for every newly written task. A file that carries a
           `cluster` key must agree with the derived one.

Task order is the file's order and nothing sorts it, so both arms see the same order. Who runs first comes from the
schedule (it alternates by task, starting from the order of --arms), so the dry run's plan, which records both, is what
reproduces it. The file's SHA-256 must equal --tasks-sha256 before anything is
parsed, and the bytes that were hashed are the bytes that are parsed.

Only opt-in: nothing here is used unless `--split baseline` is given. This module generates no tasks and ships none.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

SPLIT = "baseline"
SCHEMA = "relayline-baseline-tasks/1"
STRATA = ("S1", "S2", "S3")
SOURCES = ("upstream", "authored")
AUTHORED_CLUSTER = "authored"
TASK_FIELDS = ("id", "repo", "commit", "brief", "tests", "code", "stratum", "source")
# a layer and the source that belongs to it (preregistration 2.3: S1, S2 upstream commits; S3 newly written)
SOURCE_OF = {"S1": "upstream", "S2": "upstream", "S3": "authored"}


def cluster_key(task: dict) -> str:
    """An upstream task clusters by its repository, a newly written one into the single cluster "authored"."""
    return AUTHORED_CLUSTER if task["source"] == "authored" else task["repo"]


def _fail(message: str):
    raise SystemExit(f"--tasks-file (baseline): {message}; no model called")


def load(path: Path, sha256: str, split: str = SPLIT) -> list[dict]:
    """The frozen tasks, in file order, each with `stratum`, `source` and `cluster`. Exits (no model called) on a SHA
    mismatch or any schema problem; the first problem found is the one reported."""
    data = Path(path).read_bytes()
    actual = hashlib.sha256(data).hexdigest()
    if not re.fullmatch(r"[0-9a-f]{64}", (sha256 or "").lower()) or actual != sha256.lower():
        raise SystemExit(f"--tasks-file SHA-256 mismatch: expected {sha256} actual {actual}; no model called")
    try:
        doc = json.loads(data.decode("utf-8"))
    except ValueError as exc:
        _fail(f"not valid UTF-8 JSON ({exc})")
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA:
        _fail(f"top level must be an object with \"schema\": \"{SCHEMA}\" (got "
              f"{doc.get('schema') if isinstance(doc, dict) else type(doc).__name__!r})")
    rows = doc.get("accepted")
    if not isinstance(rows, list) or not rows:
        _fail("\"accepted\" must be a non-empty list of tasks")
    tasks, seen_ids, seen_upstream = [], set(), set()
    for i, row in enumerate(rows):
        if not isinstance(row, dict):
            _fail(f"task {i} is not an object")
        text = {k: row.get(k) for k in ("id", "repo", "brief")}
        bad = [k for k, v in text.items() if not isinstance(v, str) or not v.strip() or v != v.strip()]
        if bad:
            _fail(f"task {i}: {', '.join(bad)} must be non-empty strings without leading or trailing spaces")
        missing = [k for k in TASK_FIELDS if not row.get(k)]
        if missing:
            _fail(f"task {i} ({row['id']}): missing {missing}")
        if not (isinstance(row["commit"], str) and re.fullmatch(r"[0-9a-f]{40}", row["commit"])):
            _fail(f"task {i} ({row['id']}): commit must be the full 40-hex SHA")
        for key in ("tests", "code"):
            if not isinstance(row[key], list) or not all(isinstance(x, str) and x for x in row[key]):
                _fail(f"task {i} ({row['id']}): {key} must be a non-empty list of paths")
        if row["stratum"] not in STRATA:
            _fail(f"task {i} ({row['id']}): stratum must be one of {', '.join(STRATA)}, got {row['stratum']!r}")
        if row["source"] not in SOURCES:
            _fail(f"task {i} ({row['id']}): source must be one of {', '.join(SOURCES)}, got {row['source']!r}")
        if SOURCE_OF[row["stratum"]] != row["source"]:
            _fail(f"task {i} ({row['id']}): stratum {row['stratum']} comes from source {SOURCE_OF[row['stratum']]}, "
                  f"not {row['source']}")
        task = {**row, "split": split}
        task["cluster"] = cluster_key(task)
        if "cluster" in row and row["cluster"] != task["cluster"]:
            _fail(f"task {i} ({row['id']}): cluster {row['cluster']!r} disagrees with the rule "
                  f"({task['cluster']!r}: an upstream task's repository, \"authored\" for a newly written one)")
        if row["id"] in seen_ids:
            _fail(f"duplicate task id {row['id']!r}")
        seen_ids.add(row["id"])
        if row["source"] == "upstream":
            if (row["repo"], row["commit"]) in seen_upstream:
                _fail(f"task {i} ({row['id']}): the same upstream repository and commit appears twice")
            seen_upstream.add((row["repo"], row["commit"]))
        tasks.append(task)
    absent = [s for s in STRATA if not any(t["stratum"] == s for t in tasks)]
    if absent:
        _fail(f"no task in layer {', '.join(absent)}; the mixed file needs every layer")
    return tasks


def row_fields(task: dict) -> dict:
    """What a result row carries about its task (the names unified_summary's --baseline reads: stratum, source, repo;
    `repo` is already in the row, `cluster` is the key the bootstrap resamples)."""
    return {"stratum": task["stratum"], "source": task["source"], "cluster": task["cluster"]}


def plan_facts(tasks: list[dict], digest: str, units: list[dict]) -> dict:
    """The dry run's report: the file's SHA-256, tasks per layer, clusters, and who runs first on every task."""
    per_layer = {s: sum(t["stratum"] == s for t in tasks) for s in STRATA}
    clusters: dict[str, int] = {}
    for t in tasks:
        clusters[t["cluster"]] = clusters.get(t["cluster"], 0) + 1
    by_id = {t["id"]: t for t in tasks}
    first: dict[tuple[int, str], str] = {}
    for u in units:                                  # the schedule's own order: the first unit of a task goes first
        first.setdefault((u["round"], u["task"]), u["arm"])
    return {"tasks_file_sha256": digest, "tasks": len(tasks), "per_stratum": per_layer,
            "per_source": {s: sum(t["source"] == s for t in tasks) for s in SOURCES},
            "clusters": len(clusters), "tasks_per_cluster": dict(sorted(clusters.items())),
            "order": [{"round": rd, "task": tid, "stratum": by_id[tid]["stratum"], "cluster": by_id[tid]["cluster"],
                       "first_arm": arm} for (rd, tid), arm in first.items()]}
