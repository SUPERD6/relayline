"""The one interface (docs/api.md): it is written soundly, its samples fit it, its pages are up to date, and a settled
call does not break without a new version."""
import copy
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from ccx import __version__, apijobs, apispec, assessment, mcp_jobs

ROOT = Path(__file__).resolve().parent.parent
SPEC = apispec.load()
SAMPLES = {f.name: json.loads(f.read_text(encoding="utf-8")) for f in sorted((ROOT / "docs/api/examples").glob("*.json"))}

def _rules():
    for name, o in SPEC["objects"].items():
        yield from ((f"{name}.{f}", r) for f, r in o["fields"].items())
    for name, c in SPEC["calls"].items():
        yield from ((f"{name}.{side}.{f}", r) for side in ("in", "out") for f, r in c[side].items())


def test_no_translation_is_kept_past_its_date():
    assert apispec.overdue(SPEC, __version__) == []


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
        assert c["stage"] in ("trial", "settled"), name
        assert set(c["confirm"]) <= set(SPEC["words"]["confirm"]["words"]) and set(c["errors"]) <= set(SPEC["words"]["error"]["words"]), name
        assert not (c["kind"] == "read" and c["confirm"]), name
        once = "token" if name == "confirm" else "request_id"
        assert c["kind"] == "read" or not c["in"][once].get("optional"), name


def test_its_words_are_those_ccx_uses_already():
    assert set(map(apijobs.state_word, mcp_jobs.STATES)) <= set(SPEC["words"]["state"]["words"])
    for word in ("missing", "passed", "not-independent", "issues", "skipped", "not-run", "unknown"):
        assert f'"{word}"' in assessment.__doc__ and apijobs.word(word) in SPEC["words"]["review"]["words"]
    for word in set(SPEC["words"]["check"]["words"]) - {"not_yet"}:
        assert f'"{word}"' in assessment.__doc__
    assert set(SPEC["words"]["action"]["words"]) - {"bring_back"} <= set(SPEC["calls"])
    assert set(SPEC["words"]["list"]["words"]) <= set(SPEC["calls"]["look"]["out"])
    assert set(SPEC["words"]["lane"]["words"]) == set(SPEC["objects"]["counts"]["fields"])


def test_every_name_is_spelled_the_same_way():
    names = {w for x in SPEC["words"].values() for w in x["words"]} | {w.split(".")[-1] for w, _ in _rules()} | set(SPEC["calls"])
    assert [n for n in names if not re.fullmatch("[a-z]+(_[a-z]+)*", n)] == []


@pytest.mark.parametrize("name", SAMPLES)
def test_a_sample_fits(name):
    d = SAMPLES[name]
    assert name.startswith(d["call"]) and d["answer"]["version"] == SPEC["version"] and d["answer"]["made_up"] is True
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
    assert missing - {"asked.lang", "asked.trial", "stop.in.job", "stop.in.all"} == set()


def test_the_pages_are_up_to_date():
    done = subprocess.run([sys.executable, str(ROOT / "scripts/api_docs.py"), "--check"], capture_output=True, text=True,
                          encoding="utf-8", timeout=60)
    assert done.returncode == 0, done.stdout + done.stderr
    for page in ("api.md", "api.zh.md"):
        first = (ROOT / "docs" / page).read_text(encoding="utf-8")[:200]
        assert f"Version {SPEC['version']}." in first or f"第 {SPEC['version']} 版" in first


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
    no = {**{k: v for k, v in d.items() if k != "data"}, "ok": False, "error": {"code": "secret", "say": "x"}}
    assert apispec.answer_faults(SPEC, "stop", no) == ["stop: secret is not among its errors"]
    undo = copy.deepcopy(SAMPLES["undo.json"]["answer"])
    undo["data"]["done"]["confirm"]["kind"] = "tap"
    assert apispec.answer_faults(SPEC, "undo", undo) == []
    assert apispec.answer_faults(SPEC, "accept", undo) == ["accept: no yes of the kind tap is written with it"]
    assert apispec.asked_faults(SPEC, "stop", {}) == ["stop.request_id: missing"]
    assert apispec.asked_faults(SPEC, "nothing", {}) == ["nothing: no such call"]


def _settled(*names):
    """The interface with these calls settled (all of them without names)."""
    spec = copy.deepcopy(SPEC)
    for name in names or spec["calls"]:
        spec["calls"][name]["stage"] = "settled"
    return spec


def _changed(change, version=1, old=None, was=None):
    was = was or _settled()
    new = {**copy.deepcopy(was), "version": version, "old": old or {}}
    change(new)
    return apispec.verdict(was, new, "0.9.0")


NEW = {"type": "text", "optional": True, "en": "x", "zh": "x"}
MUST = {"type": "text", "en": "x", "zh": "x"}
ADDS = {
    "nothing": lambda s: None,
    "a field sent": lambda s: s["objects"]["job"]["fields"].update(more=MUST),
    "a word": lambda s: s["words"]["state"]["words"].update(asleep={"en": "x", "zh": "x"}),
    "an argument that may be left out": lambda s: s["calls"]["look"]["in"].update(sort=NEW),
    "a call": lambda s: s["calls"].update(more=s["calls"]["changes"]),
    "said better": lambda s: s["objects"]["job"]["fields"]["state"].update(en="said better"),
}
BREAKS = {
    "a field gone": lambda s: s["objects"]["job"]["fields"].pop("proof"),
    "a field renamed in a call": lambda s: s["calls"]["look"]["out"].update(rows=s["calls"]["look"]["out"].pop("jobs")),
    "another type": lambda s: s["objects"]["quota"]["fields"]["resets_at"].update(type="text"),
    "may be missing now": lambda s: s["objects"]["job"]["fields"]["state"].update(optional=True),
    "a word gone": lambda s: s["words"]["proof"]["words"].pop("own_word"),
    "one more argument asked for": lambda s: s["calls"]["look"]["in"].update(sort=MUST),
    "an argument asked for now": lambda s: s["calls"]["look"]["in"]["limit"].pop("optional"),
    "more asked for inside an argument": lambda s: s["objects"]["wish"]["fields"].update(sort=MUST),
    "an object gone": lambda s: s["objects"].pop("handover"),
    "the envelope": lambda s: s["objects"]["envelope"]["fields"].pop("at"),
    "a call gone": lambda s: s["calls"].pop("text"),
    "on trial again": lambda s: s["calls"]["stop"].update(stage="trial"),
    "one more yes": lambda s: s["calls"]["stop"]["confirm"].append("tap"),
    "a word in a closed list": lambda s: s["words"]["lane"]["words"].update(asleep={"en": "x", "zh": "x"}),
    "a closed list opened": lambda s: s["words"]["lane"].pop("closed"),
    "only the person may now": lambda s: s["calls"]["stop"].update(who="person"),
}
UNTIL = {"1": {"until": "99.0.0"}}


@pytest.mark.parametrize("name", ADDS)
def test_what_is_added_needs_no_version(name):
    assert _changed(ADDS[name]) is None


@pytest.mark.parametrize("name", BREAKS)
def test_what_breaks_a_settled_call_needs_a_version_and_a_date(name):
    assert "still 1" in _changed(BREAKS[name])
    assert "version 1 is still in use" in _changed(BREAKS[name], 2)
    assert _changed(BREAKS[name], 2, UNTIL) is None
    assert "went back" in _changed(BREAKS[name], 0) and "one at a time" in _changed(BREAKS[name], 3, UNTIL)


@pytest.mark.parametrize("name", BREAKS)
def test_a_call_on_trial_may_change(name):
    trial = copy.deepcopy(SPEC)
    for c in trial["calls"].values():
        c["stage"] = "trial"
    assert _changed(BREAKS[name], was=trial) is None


@pytest.mark.parametrize("old, why", [({}, "was promised"), ({"1": {"until": "0.9.5"}}, "was promised"),
                                      ({"1": {"until": "0.10.0rc1"}}, None), ({"1": {"until": "0.11.0"}}, None)])
def test_a_translation_is_not_taken_away_early(old, why):
    was = {**_settled(), "version": 2, "old": {"1": {"until": "0.10.0"}}}
    assert (why in _changed(ADDS["nothing"], 2, old, was)) if why else _changed(ADDS["nothing"], 2, old, was) is None
    assert apispec.verdict(was, {**was, "old": {}}, "0.10.0") is None


def test_only_what_a_settled_call_uses_is_held():
    stop = _settled("stop")
    assert _changed(BREAKS["a field gone"], was=stop) is None            # `stop` sends no job
    assert "cannot_stop.why is gone" in _changed(lambda s: s["objects"]["cannot_stop"]["fields"].pop("why"), was=stop)


@pytest.mark.parametrize("version, old, release, why", [
    (1, {}, "0.9.0", None), (2, {"1": {"until": "0.10.0"}}, "0.9.9", None),
    (2, {"1": {"until": "0.10.0"}}, "0.10.0", "take its translation out"),
    (3, {"1": {"until": "0.10.0"}, "2": {"until": "0.10.0"}}, "0.9.0", "only the one before 3")])
def test_one_version_back_and_not_for_ever(version, old, release, why):
    got = apispec.overdue({**SPEC, "version": version, "old": old}, release)
    assert len(got) == bool(why) and (not why or why in got[0])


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

    def write(spec):
        (tmp_path / "ccx/data/api.json").write_text(json.dumps(spec), encoding="utf-8")

    git("init", "-q", "-b", "main")
    git("add", "ccx/__init__.py", "ccx/winproc.py", "ccx/apispec.py", "scripts/api_docs.py")
    git("commit", "-q", "-m", "before there was one")
    assert check() == (0, "ccx/data/api.json: the version fits\n")
    was = _settled()
    write(was)
    git("add", "ccx/data/api.json")
    git("commit", "-q", "-m", "settled")
    git("switch", "-q", "-c", "work")
    new = copy.deepcopy(was)
    new["objects"]["job"]["fields"].pop("proof")
    write(new)
    code, said = check("main")
    assert code == 1 and "job.proof is gone" in said
    write({**new, "version": 2, "old": UNTIL})
    assert check("main")[0] == 0
    code, said = check("no-such-commit")
    assert code == 1 and "nothing was compared" in said

    # What main gets after the branch left it is not a change of the branch.
    write(was)
    git("commit", "-q", "--allow-empty", "-m", "on the branch")
    git("switch", "-q", "main")
    more = copy.deepcopy(was)
    more["objects"]["job"]["fields"]["later"] = MUST
    write(more)
    git("commit", "-q", "-am", "main goes on")
    git("switch", "-q", "work")
    assert check("main")[0] == 0
