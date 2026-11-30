"""Baseline comparison (#556/#557): the real-use mix of S1/S2/S3 from the ledger, read only (#633, prereg section 2.1).

    python scripts/eval/baseline_mix.py --hub <hub> [--cutoff 2026-12-13T23:59:59Z] [--out FILE]

Reads `<hub>/ccx/ledger.jsonl` and, for the few fields the slim ledger row does not keep (`diffstat`,
`result.files_changed`), `<hub>/ccx/runs/<run_id>/run.json`. Nothing is written there or anywhere under the hub.
The output (stdout, or `--out`) holds counts, shares, the SHA-256 of the ledger bytes it read and whether the
equal-share fallback applies. It never holds paths, task text, labels or run ids.

Which runs count: the same "comparable real delegation" as `ccx report --daily --real-use`
(`ccx/daily.py` `_real_use`: not an evaluation, review or internal run, not still running), at most the cutoff,
one per `run_id` (the last row of a run up to the cutoff: an escalation, resume or fix is the same run).

How a run gets its layer (T = lines added + deleted in `diffstat`, tests and docs included, so an upper bound of the
code lines; F = files in `files_changed` that are not tests, docs or `.pyi`; Python-project convention, so `*.test.ts` or
`__tests__/` count as code; `files_changed` is the sub-agent's own list, so F larger than git's file count -> unclassified):

    missing / unreadable diffstat or files_changed, or untracked new files (their lines are not in T)  -> unclassified
    F >= 5                                      -> out_of_scope
    T < 60 and F < 3                            -> S1
    3 <= F < 5 and T < 150                      -> S2
    anything else (F < 3 and T >= 60, or F in 3..4 and T >= 150): the code lines cannot be told  -> unclassified
    S3: there is no batch-group field in the ledger, so it is counted 0 (`ccx batch --merge`'s `merge_of` is a
        follow-up link, not a batch size)

Fallback (three equal shares): fewer than 20 classified runs, or out_of_scope + unclassified more than half of the
snapshot. Nothing is guessed: a missing field is "unclassified".
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ccx import ledger                       # noqa: E402  (is_eval: the same evaluation test as daily.py)
from ccx.config import Paths, hub_dir        # noqa: E402
from ccx.ways import INTERNAL                # noqa: E402

DEFAULT_CUTOFF = "2026-12-13T23:59:59Z"
MIN_CLASSIFIED = 20                          # prereg 2.1 step 4 (and #541's bar)
LAYERS = ("S1", "S2", "S3")
TEST_DIRS = {"tests", "test", "testing"}
DOC_DIRS = {"docs", "doc"}
DOC_SUFFIXES = {".md", ".rst", ".txt", ".adoc"}

_SHORTSTAT = re.compile(r"(\d+) files? changed(?:, (\d+) insertions?\(\+\))?(?:, (\d+) deletions?\(-\))?$")
_UNTRACKED = re.compile(r"\d+ new untracked files?$")


def parse_cutoff(text: str) -> float:
    s = text.strip()
    if s.endswith(("Z", "z")):
        s = s[:-1] + "+00:00"
    d = datetime.fromisoformat(s)
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.timestamp()


def is_code_file(name: str) -> bool:
    parts = PurePosixPath(name.replace("\\", "/")).parts
    if not parts:
        return False
    base, dirs = parts[-1], set(parts[:-1])
    low = base.lower()
    if dirs & (TEST_DIRS | DOC_DIRS) or low == "conftest.py" or low.startswith("test_") or low.endswith(("_test.py", ".pyi")):
        return False
    return PurePosixPath(low).suffix not in DOC_SUFFIXES


def parse_diffstat(text) -> tuple[int | None, bool, int | None]:
    """(T, has untracked files, files in the tracked part) from a `diffstat` string; T is None when unreadable."""
    if not isinstance(text, str):
        return None, False, None
    total, untracked, seen, nfiles = 0, False, False, 0
    for part in (x.strip() for x in text.split(";")):
        if part == "no changes":
            seen = True
        elif _UNTRACKED.fullmatch(part):
            untracked = seen = True
        else:
            m = _SHORTSTAT.fullmatch(part)
            if not m:
                return None, untracked, None
            nfiles += int(m.group(1))
            total += int(m.group(2) or 0) + int(m.group(3) or 0)
            seen = True
    return (total if seen else None), untracked, nfiles


def code_files(value) -> int | None:
    if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
        return None
    return len({x.replace("\\", "/") for x in value if is_code_file(x)})


def stratum(t: int | None, untracked: bool, f: int | None, nfiles: int | None = None) -> str:
    """S1 / S2 / S3 never returned here (S3 needs a batch field); else out_of_scope or unclassified."""
    if t is None or f is None or untracked:
        return "unclassified"
    if nfiles is not None and f > nfiles:         # the sub-agent's own list names more code files than git saw
        return "unclassified"
    if f >= 5:
        return "out_of_scope"
    if t < 60 and f < 3:
        return "S1"
    if 3 <= f < 5 and t < 150:
        return "S2"
    return "unclassified"


def _valid_ts(ts) -> bool:
    return isinstance(ts, (int, float)) and not isinstance(ts, bool) and 0 < ts < 4e9


def comparable(r: dict) -> bool:
    label = str(r.get("label") or "")
    if ledger.is_eval(r) or label.startswith("review:") or r.get("ephemeral") or label.startswith(INTERNAL):
        return False
    return not (r.get("status") == "running" or r.get("state") == "running")


def load_record(p: Paths, run_id) -> dict | None:
    if not isinstance(run_id, str) or not re.fullmatch(r"[\w.-]+", run_id) or not run_id.strip("."):
        return None
    try:
        rec = json.loads((p.runs / run_id / "run.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return rec if isinstance(rec, dict) else None


def build(p: Paths, cutoff: float, cutoff_text: str = DEFAULT_CUTOFF) -> dict:
    raw = p.ledger.read_bytes() if p.ledger.exists() else b""
    sha = hashlib.sha256(raw).hexdigest()
    last: dict[str, dict] = {}
    anon = bad_ts = after = lines = 0
    for line in raw.decode("utf-8", "replace").splitlines():
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if not isinstance(r, dict) or r.get("type"):          # verdicts, dismissals and other events are not runs
            continue
        lines += 1
        if not _valid_ts(r.get("ts")):
            bad_ts += 1
        elif r["ts"] > cutoff:
            after += 1
        elif isinstance(r.get("run_id"), str) and r["run_id"]:
            if r["run_id"] not in last or r["ts"] >= last[r["run_id"]]["ts"]:
                last[r["run_id"]] = r                         # the latest row of a run wins (file order breaks ties)
        elif comparable(r):
            anon += 1                                         # a run row with no id cannot be de-duplicated or looked up
    counts = {k: 0 for k in (*LAYERS, "out_of_scope", "unclassified")}
    untracked_n = 0
    for r in last.values():
        if not comparable(r):
            continue
        rec = load_record(p, r["run_id"])
        if rec is None:
            counts["unclassified"] += 1
            continue
        t, untracked, nfiles = parse_diffstat(rec.get("diffstat"))
        res = rec.get("result")
        f = code_files(res.get("files_changed") if isinstance(res, dict) else None)
        layer = stratum(t, untracked, f, nfiles)
        counts[layer] += 1
        if layer == "unclassified" and untracked and t is not None:
            untracked_n += 1
    counts["unclassified"] += anon
    total = sum(counts.values())
    classified = sum(counts[k] for k in LAYERS)
    unusable = counts["out_of_scope"] + counts["unclassified"]
    reasons = []
    if classified < MIN_CLASSIFIED:
        reasons.append(f"classified runs {classified} < {MIN_CLASSIFIED}")
    if unusable * 2 > total:
        reasons.append(f"out_of_scope + unclassified {unusable} > half of {total}")
    fallback = bool(reasons)
    if fallback:
        shares = {k: 1 / 3 for k in LAYERS}
    else:
        shares = {k: counts[k] / classified for k in LAYERS}
    return {"cutoff": cutoff_text, "ledger_sha256": sha, "run_rows": lines, "rows_after_cutoff": after,
            "rows_bad_ts": bad_ts, "runs_deduped": total, "unclassified_untracked": untracked_n, "classified": classified, "counts": counts,
            "w_real": None if not classified else {k: counts[k] / classified for k in LAYERS},
            "w_s": shares, "equal_share_fallback": fallback, "fallback_reasons": reasons}


def render(d: dict) -> str:
    c = d["counts"]
    out = [f"cutoff {d['cutoff']}", f"ledger sha256 {d['ledger_sha256']}",
           f"run rows {d['run_rows']}; after cutoff {d['rows_after_cutoff']}; bad timestamp {d['rows_bad_ts']}",
           f"comparable runs after de-duplication by run_id: {d['runs_deduped']}",
           f"S1 {c['S1']}  S2 {c['S2']}  S3 {c['S3']}  out_of_scope {c['out_of_scope']}  unclassified {c['unclassified']}",
           f"  of which unclassified only because of untracked new files: {d['unclassified_untracked']}",
           f"classified {d['classified']}",
           "w_s " + "  ".join(f"{k} {v:.3f}" for k, v in d["w_s"].items()),
           f"equal-share fallback: {'YES' if d['equal_share_fallback'] else 'no'}"]
    out += [f"  reason: {x}" for x in d["fallback_reasons"]]
    return "\n".join(out) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--hub", help="the ccx hub (default: the one `ccx` uses)")
    ap.add_argument("--cutoff", default=DEFAULT_CUTOFF, help="ISO time, UTC unless it says otherwise")
    ap.add_argument("--json", action="store_true", help="JSON instead of text")
    ap.add_argument("--out", help="write the result to this file instead of stdout")
    a = ap.parse_args(argv)
    try:
        cutoff = parse_cutoff(a.cutoff)
    except ValueError:
        ap.error(f"--cutoff must be an ISO time like {DEFAULT_CUTOFF}")
    d = build(Paths(Path(a.hub).expanduser() if a.hub else hub_dir()), cutoff, a.cutoff)
    text = json.dumps(d, indent=2) + "\n" if a.json else render(d)
    if a.out:
        Path(a.out).write_text(text, encoding="utf-8", newline="")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
