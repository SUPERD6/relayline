"""The one interface (docs/api.md): it is written soundly, its samples fit it, its pages are up to date, and it does not
change without a new version."""
import copy
import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

from ccx import apispec, assessment, mcp_jobs

ROOT = Path(__file__).resolve().parent.parent
SPEC = apispec.load()
SAMPLES = {f.name: json.loads(f.read_text(encoding="utf-8")) for f in sorted((ROOT / "docs/api/examples").glob("*.json"))}
# version: what its calls, fields and words come to (sha256 of apispec.shape). A new version adds a line; a line that is on
# main stays as it is, because somebody may have written against it.
SETTLED = {
    "1.0": "17037df1651bf68df8f18f8fdcdeed7c31620cee38d37c87eeff543e6e2b3acf",
}


def _sha(spec):
    return hashlib.sha256(json.dumps(apispec.shape(spec), sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _rules():
    for name, o in SPEC["objects"].items():
        yield from ((f"{name}.{f}", r) for f, r in o["fields"].items())
    for name, c in SPEC["calls"].items():
        yield from ((f"{name}.{side}.{f}", r) for side in ("in", "out") for f, r in c[side].items())


def test_it_does_not_change_without_a_new_version():
    assert _sha(SPEC) == SETTLED.get(SPEC["version"]), (
        f"ccx/data/api.json changed. When {SPEC['version']} is on main already, raise its `version` (1.x may only add) and add "
        f"that version to SETTLED: {_sha(SPEC)}")
    assert SPEC["version"] == max(SETTLED, key=apispec.number)


def test_every_type_exists_and_everything_is_explained_in_both_languages():
    for where, rule in _rules():
        kind = rule["type"].removeprefix("list:")
        known = kind in apispec.PLAIN or kind == "out" or kind in SPEC["objects"] or kind.removeprefix("word:") in SPEC["words"]
        assert known and rule["en"] and rule["zh"] and set(rule) <= {"type", "optional", "en", "zh"}, where
    used = {r["type"].removeprefix("list:").removeprefix("word:") for _, r in _rules()}
    assert not (set(SPEC["words"]) | set(SPEC["objects"])) - used - {"envelope", "asked"}
    for part in ("words", "objects", "calls"):
        assert all(x["en"] and x["zh"] for x in SPEC[part].values())
    assert all(w["en"] and w["zh"] for x in SPEC["words"].values() for w in x["words"].values())


def test_what_does_something_can_be_sent_twice():
    for name, c in SPEC["calls"].items():
        assert c["kind"] in ("read", "write") and c["who"] in ("anyone", "person"), name
        once = "token" if name == "confirm" else "request_id"
        assert c["kind"] == "read" or not c["in"][once].get("optional"), name


def test_its_words_are_those_ccx_uses_already():
    assert set(mcp_jobs.STATES) <= set(SPEC["words"]["state"]["words"])
    for word in ("missing", "passed", "not-independent", "issues", "skipped", "not-run", "unknown"):
        assert f'"{word}"' in assessment.__doc__ and word in SPEC["words"]["review"]["words"]
    for word in SPEC["words"]["check"]["words"]:
        assert f'"{word}"' in assessment.__doc__


@pytest.mark.parametrize("name", SAMPLES)
def test_a_sample_fits(name):
    d = SAMPLES[name]
    assert name.startswith(d["call"]) and d["answer"]["made_up"] is True
    assert apispec.asked_faults(SPEC, d["call"], d["asked"]) == []
    assert apispec.answer_faults(SPEC, d["call"], d["answer"]) == []


def test_the_samples_show_every_call_and_every_field():
    seen = set()

    def walk(kind, value, out):
        if kind.startswith("list:"):
            for v in value:
                walk(kind[5:], v, out)
        elif kind == "out" or kind in SPEC["objects"]:
            fields(kind, out if kind == "out" else SPEC["objects"][kind]["fields"], value, out)

    def fields(at, rules, value, out):
        for k, v in value.items():
            seen.add(f"{at}.{k}")
            walk(rules[k]["type"], v, out)

    for d in SAMPLES.values():
        c = SPEC["calls"][d["call"]]
        fields(f"{d['call']}.in", {**SPEC["objects"]["asked"]["fields"], **c["in"]}, d["asked"], None)
        walk("envelope", d["answer"], c["out"])
        seen |= {f"{d['call']}.out.{k}" for k in d["answer"].get("data", {})}
    missing = {w for w, _ in _rules()} - seen
    assert missing - {"asked.lang", "stop.in.job", "stop.in.all", "go_on.in.to"} == set()


def test_the_pages_are_up_to_date():
    done = subprocess.run([sys.executable, str(ROOT / "scripts/api_docs.py"), "--check"], capture_output=True, text=True,
                          encoding="utf-8", timeout=60)
    assert done.returncode == 0, done.stdout + done.stderr
    for page in ("api.md", "api.zh.md"):
        assert SPEC["version"] in (ROOT / "docs" / page).read_text(encoding="utf-8")[:300]


@pytest.mark.parametrize("value, why", [
    ({"usd": True}, "not a usd"), ({"usd": "1"}, "not a usd"), ({"usd": float("nan")}, "not a usd"), ({"eur": 1}, "not in the spec"),
    ([], "not an object"), ({"usd": 1, "unpriced": 2}, None), ({}, None)])
def test_what_does_not_fit_is_named(value, why):
    got = apispec.faults(SPEC, "money", value)
    assert bool(got) == bool(why) and (not why or why in got[0])


def test_an_answer_has_data_or_an_error():
    d = copy.deepcopy(SAMPLES["stop.json"]["answer"])
    assert apispec.answer_faults(SPEC, "stop", {**d, "ok": False})
    assert apispec.answer_faults(SPEC, "stop", {k: v for k, v in d.items() if k != "data"})
    assert "is missing" in apispec.asked_faults(SPEC, "stop", {})[0].replace(": missing", " is missing")
    assert apispec.asked_faults(SPEC, "nothing", {}) == ["nothing: no such call"]


def _changed(change, version=None):
    new = copy.deepcopy(SPEC)
    change(new)
    new["version"] = version or new["version"]
    return apispec.verdict(SPEC, new)


NEW = {"type": "text", "optional": True, "en": "x", "zh": "x"}
MUST = {"type": "text", "en": "x", "zh": "x"}
ADDS = {
    "a field sent": lambda s: s["objects"]["job"]["fields"].update(more=MUST),
    "a word": lambda s: s["words"]["state"]["words"].update(asleep={"en": "x", "zh": "x"}),
    "an argument that may be left out": lambda s: s["calls"]["jobs"]["in"].update(sort=NEW),
    "a call": lambda s: s["calls"].update(more=s["calls"]["needs"]),
}
BREAKS = {
    "a field gone": lambda s: s["objects"]["job"]["fields"].pop("proof"),
    "a field renamed in a call": lambda s: s["calls"]["jobs"]["out"].update(rows=s["calls"]["jobs"]["out"].pop("jobs")),
    "another type": lambda s: s["objects"]["quota"]["fields"]["left_pct"].update(type="text"),
    "may be missing now": lambda s: s["objects"]["job"]["fields"]["state"].update(optional=True),
    "a word gone": lambda s: s["words"]["proof"]["words"].pop("own word"),
    "one more argument asked for": lambda s: s["calls"]["jobs"]["in"].update(sort=MUST),
    "an argument asked for now": lambda s: s["calls"]["jobs"]["in"]["limit"].pop("optional"),
    "more asked for inside an argument": lambda s: s["objects"]["wish"]["fields"].update(sort=MUST),
    "a call gone": lambda s: s["calls"].pop("map"),
    "only the person may now": lambda s: s["calls"]["stop"].update(who="person"),
}


@pytest.mark.parametrize("name", [*ADDS, *BREAKS])
def test_a_change_needs_its_version(name):
    change = {**ADDS, **BREAKS}[name]
    assert "still 1.0" in _changed(change)
    assert "went back" in _changed(change, "0.9")
    assert bool(_changed(change, "1.1")) == (name in BREAKS)
    assert _changed(change, "2.0") is None


def test_other_words_for_the_same_need_no_version():
    assert _changed(lambda s: s["objects"]["job"]["fields"]["state"].update(en="said better")) is None


def test_the_check_of_a_pull_request_compares_with_its_base(tmp_path):
    """scripts/api_docs.py --base, in a copy of the few files it needs."""
    for f in ("ccx/__init__.py", "ccx/winproc.py", "ccx/apispec.py", "ccx/data/api.json", "scripts/api_docs.py"):
        (tmp_path / f).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / f).write_bytes((ROOT / f).read_bytes())

    def git(*args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args], cwd=tmp_path, check=True,
                       capture_output=True)

    def check(base="HEAD"):
        got = subprocess.run([sys.executable, str(tmp_path / "scripts/api_docs.py"), "--base", base], capture_output=True, text=True,
                             encoding="utf-8", timeout=60)
        return got.returncode, got.stdout + got.stderr

    file = tmp_path / "ccx/data/api.json"
    git("init", "-q")
    git("add", "ccx/__init__.py", "ccx/winproc.py", "ccx/apispec.py", "scripts/api_docs.py")
    git("commit", "-q", "-m", "before there was one")
    assert check() == (0, "ccx/data/api.json: the version fits\n")
    git("add", "ccx/data/api.json")
    git("commit", "-q", "-m", "1.0")
    assert check()[0] == 0
    new = copy.deepcopy(SPEC)
    new["objects"]["job"]["fields"]["more"] = NEW
    file.write_text(json.dumps(new), encoding="utf-8")
    code, said = check()
    assert code == 1 and "still 1.0" in said
    file.write_text(json.dumps({**new, "version": "1.1"}), encoding="utf-8")
    assert check()[0] == 0
    code, said = check("no-such-commit")
    assert code == 1 and "nothing was compared" in said
