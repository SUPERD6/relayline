"""A model put in use (`ccx models use`) that does worse than the one it replaced: said, never taken back by itself."""
import json
import time

import pytest

from ccx import cli, learn, ledger, modeltable, newmodels
from ccx.commands.models import cmd_models
from ccx.config import load_config, paths
from test_find_models import Args

OLD, NEW, DAY = "gpt-6.1-sol", "gpt-7-sol", 86400


def did(model, right, wrong, days_ago, *, effort="medium", kind="code", judged=True, **extra):
    """Finished runs of `model`, `right` + `wrong` of them, that long ago; the wrong ones first."""
    p = paths()
    for i in range(right + wrong):
        rid = f"r{len(list(p.runs.iterdir())) if p.runs.exists() else 0}"
        (p.runs / rid).mkdir(parents=True)
        ts = time.time() - days_ago * DAY + i
        (p.runs / rid / "run.json").write_text(json.dumps({
            "run_id": rid, "to": "codex", "mode": "write", "state": "finished", "kind": "ok", "ok": True, "ts": ts,
            "route": {"kind": kind}, "result": {"status": "done"},
            "attempts": [{"agent": "codex", "model": model, "effort": effort, "ok": True, "kind": "ok",
                          "rung": f"codex:{model}:{effort}"}], **extra}), encoding="utf-8")
        if judged:
            ledger.append_event(p, {"type": "verify", "run_id": rid, "ok": i >= wrong, "ts": ts})
    return rid


@pytest.fixture
def swapped():
    p = paths()
    modeltable.use(p, load_config(p), NEW, OLD, now=time.time() - 10 * DAY)


def compared():
    p = paths()
    return newmodels.compare(p, modeltable.read(p), "codex", OLD)


def shown(capsys):
    assert cmd_models(Args()) == 0
    return capsys.readouterr().out


def judge(rid, ok, capsys):
    capsys.readouterr()
    assert cli.main(["verify", rid, "--ok", ok]) == 0
    return json.loads(capsys.readouterr().out).get("model_note")


def test_a_clearly_worse_model_is_said_once_and_stays_in_use(swapped, capsys):
    did(OLD, 36, 4, 30)
    did(NEW, 5, 4, 5)
    assert compared()["worse"] is None and "compared with the one before it after 10 judged pieces of work like it did" in shown(capsys)
    last = did(NEW, 1, 0, 1, judged=False)
    note = judge(last, "0", capsys)
    assert note == (f"{NEW} looks worse than {OLD}. Not right the first time: 5 of 10 pieces, {OLD} before it 4 of "
                    "40; of two equally good models it would be about 1.8 of those 10. Go back: ccx models back --agent codex")
    assert note.removeprefix(f"{NEW} ") in shown(capsys)
    assert modeltable.in_use(paths()) == {"codex": {OLD: NEW}}
    assert judge(did(NEW, 1, 0, 1, judged=False), "0", capsys) is None                # the same look: not again
    did(NEW, 4, 4, 0.5)
    assert judge(did(NEW, 1, 0, 0.1, judged=False), "1", capsys) is None             # 10 of 20: no worse than was said
    assert "10 of 20" in shown(capsys)
    did(NEW, 0, 9, 0.05)
    assert "19 of 30" in judge(did(NEW, 1, 0, 0.01, judged=False), "1", capsys)      # worse than what was said


def test_as_good_as_the_old_one_or_only_a_little_worse_is_not_a_warning(swapped, capsys):
    did(OLD, 18, 4, 30)
    did(NEW, 6, 3, 5)
    assert judge(did(NEW, 1, 0, 4, judged=False), "1", capsys) is None and compared()["worse"] is False
    out = shown(capsys)
    assert f"not right the first time: 3 of 10 pieces, {OLD} before it 4 of 22; of two equally" in out
    assert "looks worse" not in out


def test_only_work_that_compares_counts(swapped):
    did(OLD, 25, 0, 30)
    did(OLD, 0, 20, 200)                          # too long ago
    did(OLD, 0, 20, 3)                            # named with --model after the change
    did(NEW, 0, 20, 20)                           # tried before the change
    did(NEW, 0, 20, 5, kind="read")               # work and effort the old one was not judged on
    did(NEW, 0, 20, 5, effort="high")
    did(NEW, 0, 20, 5, judged=False)
    did(NEW, 0, 20, 5, label="eval-try:x")
    did(NEW, 0, 20, 5, attempts=[{"model": NEW, "effort": "medium", "kind": "quota", "ok": False},
                                 {"model": "gpt-6-luna", "effort": "low", "kind": "ok", "ok": True}])
    assert compared()["judged"] == 0
    did(NEW, 12, 0, 4)
    got = compared()
    assert [got[k] for k in ("judged", "n", "bad", "old_n", "expected", "worse")] == [12, 10, 0, 25, 0, False]


def test_a_failed_first_try_another_model_saved_counts_against_it(swapped):
    did(OLD, 25, 0, 30)
    did(NEW, 10, 0, 5, attempts=[{"model": NEW, "effort": "medium", "kind": "error", "ok": False},
                                 {"model": "gpt-6-astra", "effort": "high", "kind": "ok", "ok": True}])
    assert compared()["bad"] == 10 and compared()["worse"]


def test_a_failed_first_try_another_tool_saved_counts_and_is_said(swapped, capsys):
    did(OLD, 25, 0, 30)
    taken_over = {"to": "claude", "attempts": [
        {"agent": "codex", "model": NEW, "effort": "medium", "kind": "check_failed", "ok": False},
        {"agent": "claude", "model": "opus", "effort": "high", "kind": "ok", "ok": True}]}
    did(NEW, 9, 0, 5, **taken_over)
    assert "10 of 10" in judge(did(NEW, 1, 0, 4, judged=False, **taken_over), "1", capsys)


def test_it_waits_for_good_work_that_is_not_judged_yet(swapped, capsys):
    did(OLD, 36, 4, 30)
    did(NEW, 0, 4, 0.2)
    did(NEW, 30, 0, 0.1, judged=False)
    did(NEW, 6, 0, 0.05)
    p = paths()
    did(NEW, 1, 0, 0.3, judged=False, kind="read")             # not compared: nothing waits for it
    assert compared()["judged"] == 4
    later = newmodels.compare(p, modeltable.read(p), "codex", OLD, now=time.time() + DAY)
    assert (later["judged"], later["unjudged"]) == (10, 30)     # nobody judged those 30 in time


def test_good_work_no_session_start_has_judged_yet_counts_before_it_warns(swapped, capsys):
    did(OLD, 36, 4, 30)
    did(NEW, 0, 9, 2)
    good = {"judged": False, "check": {"cmd": "pytest -q tests/test_a.py", "passed": True}}
    p = paths()
    for i in range(30):
        rid = did(NEW, 1, 0, 1, **good)
        ledger.append_event(p, {"run_id": rid, "ok": True, "status": "done", "ts": time.time() - DAY})
    assert judge(did(NEW, 0, 1, 0.6, judged=False), "0", capsys) is None
    assert "10 of 40 pieces" in shown(capsys) and ledger.load_run(p, rid)["verdict"]["soft"]


def test_a_late_or_changed_verdict_is_not_one_more_look(swapped, capsys):
    did(OLD, 36, 4, 30)
    late = did(NEW, 1, 0, 6, judged=False)
    did(NEW, 6, 3, 5)
    right = did(NEW, 1, 0, 4, judged=False)
    assert judge(right, "1", capsys) is None and "3 of 10" in shown(capsys)
    assert judge(late, "0", capsys) is None and compared()["worse"]          # 4 of the first 10 now
    assert judge(right, "0", capsys) is None and "3 of 10" in shown(capsys)


def test_harder_work_is_not_a_worse_model(swapped):
    did(OLD, 40, 0, 30, kind="read", effort="low")
    did(OLD, 4, 4, 30)
    did(NEW, 2, 0, 5, kind="read", effort="low")
    did(NEW, 4, 4, 5)
    got = compared()
    assert (got["bad"], got["expected"], got["worse"]) == (4, 4, False)


def test_one_old_piece_of_a_kind_does_not_blur_the_rest(swapped):
    did(OLD, 0, 1, 30, kind="read")
    did(OLD, 38, 2, 30)
    did(NEW, 9, 1, 5, kind="read")
    did(NEW, 4, 6, 4)
    got = compared()                                           # read: 10 x 2/11, code: 10 x 8/50
    assert (got["bad"], got["n"], got["expected"], got["worse"]) == (7, 20, 3.4, True)


def test_put_in_use_again_it_starts_anew(swapped, capsys):
    p = paths()
    did(OLD, 25, 0, 30)
    did(NEW, 0, 9, 5)
    assert judge(did(NEW, 0, 1, 4, judged=False), "0", capsys)
    before = modeltable.path(p).stat().st_mtime_ns
    assert judge(did(NEW, 0, 1, 3, judged=False), "0", capsys) is None
    assert modeltable.path(p).stat().st_mtime_ns == before         # nothing new to say: not written again
    assert learn.module(p, "routing").replacements()["use"] == {"codex": {OLD: NEW}}
    modeltable.back(p, load_config(p), "codex")
    modeltable.use(p, load_config(p), NEW, OLD)
    assert compared()["judged"] == 0 and "told" not in modeltable.read(p)["changes"][-1]


def test_too_little_known_of_the_old_one_says_so(swapped, capsys):
    did(OLD, 12, 0, 30)
    did(NEW, 0, 9, 5)
    assert judge(did(NEW, 1, 0, 4, judged=False), "0", capsys) is None and compared()["worse"] is None
    assert f"{OLD} was judged on 12 pieces of such work, 20 are needed" in shown(capsys)


def test_after_a_second_change_it_is_compared_with_the_one_before(capsys):
    p, cfg, now = paths(), load_config(paths()), time.time()
    modeltable.use(p, cfg, NEW, OLD, now=now - 40 * DAY)
    modeltable.use(p, load_config(p), "gpt-8-sol", NEW, now=now - 10 * DAY)
    modeltable.use(p, load_config(p), "gpt-7-luna", "gpt-6-luna", now=now - 5 * DAY)    # another one
    did(NEW, 20, 0, 20)
    did("gpt-8-sol", 0, 10, 8)
    got = compared()
    assert (got["new"], got["before"], got["worse"]) == ("gpt-8-sol", NEW, True)
    note = judge(did("gpt-8-sol", 0, 1, 7, judged=False), "0", capsys)
    go_back = note.split("Go back: ")[1]
    assert go_back == "ccx models back --agent codex, 2 times: takes back 1 later change of codex too"       # luna's
    assert go_back in shown(capsys)
    assert [cli.main(["models", "back", "--agent", "codex"]) for _ in range(2)] == [0, 0]
    assert modeltable.in_use(p)["codex"] == {OLD: NEW}


def test_the_way_back_gives_each_name_its_own_model_again():
    """One model in place of two, or one the tables name anyway: `use OLD --for NEW` would move the other names too."""
    p = paths()
    for new, old in ((NEW, OLD), (NEW, "gpt-6-astra"), ("gpt-6-terra", "gpt-6-luna")):
        modeltable.use(p, load_config(p), new, old)
    table = modeltable.read(p)
    for old, times in ((OLD, 3), ("gpt-6-astra", 2), ("gpt-6-luna", 1)):
        said = newmodels.undo(table, "codex", old)
        assert said.startswith("ccx models back --agent codex") and (f" {times} times" in said) == (times > 1), old
    for left in ({OLD: NEW, "gpt-6-astra": NEW}, {OLD: NEW}, {}):
        modeltable.back(p, load_config(p), "codex")
        assert modeltable.in_use(p).get("codex", {}) == left


def test_a_damaged_run_record_is_left_out(swapped, capsys):
    did(OLD, 36, 4, 30)
    did(NEW, 1, 0, 5, ts="yesterday")
    did(NEW, 0, 9, 5)
    did(NEW, 1, 0, 5, effort=["high"])
    assert "10 of 10" in judge(did(NEW, 1, 0, 4, judged=False), "0", capsys)


def test_nothing_replaced_reads_no_run(monkeypatch, capsys):
    rid = did(OLD, 1, 0, 1, judged=False)
    monkeypatch.setattr("ccx.ways.pieces", lambda *a, **k: pytest.fail("runs were read"))
    assert judge(rid, "1", capsys) is None
    shown(capsys)


def test_a_problem_here_never_costs_the_verdict(swapped, monkeypatch, capsys):
    rid = did(NEW, 1, 0, 1, judged=False)
    monkeypatch.setattr(newmodels, "compare", lambda *a: 1 / 0)
    assert judge(rid, "1", capsys) is None and ledger.load_run(paths(), rid)["verdict"]["ok"] is True
