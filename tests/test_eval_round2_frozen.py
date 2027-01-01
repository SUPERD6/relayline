"""Round 2's frozen task files and what was recorded about them (#375): offline only, no agent CLI.

`strength_retest` and `p4_long_session` read these files. What built them (`scripts/eval/round2_a/`, `round2_a_tasks.py`
and `round2_bc/`) stands at the tag `archive/eval-round2`, with the tests that build them again.
"""
import hashlib
import json
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/eval"))
import round2_tasks as R  # noqa: E402
import strength_retest as SR  # noqa: E402

DATA = ROOT / "docs/research/data"
OUT = DATA / "round2-tasks"
GROUPS = {"a1-dev": ("context", True), "a2-dev": ("memory", True), "a1": ("context", False), "a2": ("memory", False)}
SHARED_NOTES = 3                        # the notes every A2 task has; its own on neighbouring topics come after them
MOVED = ("scripts/eval/round2_a/", "scripts/eval/round2_a_tasks.py", "scripts/eval/round2_bc/")


def raw(stem):
    return (OUT / f"{stem}.json").read_bytes()


def sha(stem):
    return hashlib.sha256(raw(stem)).hexdigest()


@pytest.mark.parametrize("stem", list(GROUPS))
def test_files_load_in_strength_retest_with_their_sha(stem):
    kind, dev = GROUPS[stem]
    tasks = SR.load_tasks(OUT / f"{stem}.json", sha(stem), kind)
    assert all(t["dev"] is dev and t["source"] == "authored" for t in tasks)
    assert b"\r\n" not in raw(stem)                        # the raw-byte SHA must not depend on the checkout
    with pytest.raises(ValueError):
        SR.load_tasks(OUT / f"{stem}.json", "0" * 64, kind)


def test_counts_follow_the_preregistration():
    a1 = json.loads(raw("a1"))["tasks"]
    a2 = json.loads(raw("a2"))["tasks"]
    settled = [t for t in a1 if not t["neutral"]]
    assert (len(settled), len(a1) - len(settled), len(a2)) == (48, 8, 48)
    assert len(json.loads(raw("a1-dev"))["tasks"]) == 4 and len(json.loads(raw("a2-dev"))["tasks"]) == 4
    assert sum(t["modified"] for t in settled) * 3 >= len(settled)          # (c) at least a third modified
    assert all(2 <= len(t["conventions"]) <= 3 for t in settled + a2)        # (b) two or three conventions
    assert all(not t["conventions"] and t["reversed"] is None for t in a1 if t["neutral"])
    assert all(t["distractors"][:SHARED_NOTES] == a2[0]["distractors"][:SHARED_NOTES] for t in a2)
    assert all(len(t["distractors"]) > SHARED_NOTES for t in a2)                  # (d) adjacent-topic notes
    assert all(t["distractor"] and R.normalize_brief(t["distractor"]) in R.normalize_brief(t["settle"])
               for t in settled)                                                   # (d) for A1 too (#407 review)
    for t in settled + a2:                                  # conventions only in the conversation / memory
        assert not any(R.normalize_brief(c) in R.normalize_brief(t["brief"]) for c in t["conventions"]), t["id"]


def test_ids_unique_across_files_and_new():
    ids = [t["id"] for stem in GROUPS for t in json.loads(raw(stem))["tasks"]]
    assert len(ids) == len(set(ids)) and all(i.startswith(("r2a1-", "r2a2-")) for i in ids)


def test_plans_for_the_preregistered_commands():
    a1 = SR.plan("context", 1, tasks=OUT / "a1.json", tasks_sha256=sha("a1"), agents=["claude"])
    assert a1["n"] == 112 and len(a1["neutral_tasks"]) == 8 and a1["cap_usd"] >= 5
    a2 = SR.plan("memory", 1, tasks=OUT / "a2.json", tasks_sha256=sha("a2"), agents=["claude"])
    assert a2["n"] == 192 and a2["cap_usd"] >= 8


@pytest.mark.parametrize("name, here, whole", [      # `whole`: as the preregistration states it
    ("round2-tasks/manifest.json", 4, "c7bc6a6d0977e89798d95c509db5999281c3d348e92591636c5abaf019dee0bb"),
    ("round2-bc/b-manifest.json", 24, "a522a2cf61c161d19f6afdc5ca0b311045f0d8b3678a7cf1624fd74b03f9a0de")])
def test_the_frozen_files_are_the_ones_of_the_manifest(name, here, whole):
    """The manifest also names the files that moved to the tag; every other one is here, as it was frozen."""
    data = json.loads((DATA / name).read_text(encoding="utf-8"))
    canon = json.dumps(data["files"], sort_keys=True, separators=(",", ":")).encode("utf-8")       # as R.manifest does
    assert hashlib.sha256(canon).hexdigest() == data["sha256"] == whole
    kept = [f for f in data["files"] if not f["path"].startswith(MOVED)]
    assert len(kept) == here
    assert [f["path"] for f in kept if R.file_digest(ROOT / f["path"]) != f["sha256"]] == []


def test_check_report_is_all_valid():
    report = json.loads((OUT / "check.json").read_text(encoding="utf-8"))
    assert report["valid"] and report["models_called"] is False
    for stem in GROUPS:
        assert report["files"][stem]["summary"]["sha256"] == sha(stem)
