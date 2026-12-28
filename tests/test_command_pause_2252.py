"""One actual paused worker with no shell or model, plus races on the host side (#2252)."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
import subprocess
import sys
import threading

import pytest

from ccx import command_pause as pauses
from ccx.agents import NAMES

CHECK = ("fixture", "check")
LIST = ("fixture", "list")
WORKER = Path(__file__).with_name("fakes") / "paused_fixture.py"


def stub(job="r1", project="shop", allowed=lambda argv: True):
    return pauses.Channel("fixture", project=project, job=job, allowed=allowed, trial=True)


def test_default_and_normal_adapters_refuse_before_start():
    with pytest.raises(ValueError, match="trial"):
        pauses.Channel("fixture", project="shop", job="r", allowed=lambda _: True)
    for name in (*NAMES, "unknown"):
        assert not pauses.supported(name)
        with pytest.raises(ValueError, match="does not support"):
            pauses.Channel(name, project="shop", job="r", allowed=lambda _: True, trial=True)


@pytest.mark.parametrize("answer", ["accept", "refuse", "cancel", "disconnect", "timeout"])
def test_real_pipe_blocks_until_the_one_answer(tmp_path, answer):
    gate = stub()
    with subprocess.Popen([sys.executable, "-I", "-B", str(WORKER)], cwd=tmp_path, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8") as child:
        try:
            assert child.stdout.readline().strip() == "fixture check"
            with ThreadPoolExecutor(1) as pool:
                result = pool.submit(gate.request, "p1", CHECK, timeout=0.75 if answer == "timeout" else 10)
                question = gate.next(timeout=4)
                assert question and (question.project, question.job, question.argv) == ("shop", "r1", CHECK)
                assert not result.done() and child.poll() is None and not (tmp_path / "checked").exists()
                if answer == "disconnect":
                    gate.close()
                elif answer == "cancel":
                    assert gate.cancel(question)
                elif answer != "timeout":
                    assert gate.answer(question, allow=answer == "accept")
                allowed = result.result(timeout=4)
                assert allowed is (answer == "accept")
                assert not gate.answer(question, allow=True)
            child.stdin.write("once\n" if allowed else "no\n")
            child.stdin.flush()
            assert child.wait(timeout=8) == (0 if allowed else 3)
            assert (tmp_path / "checked").is_file() is allowed
            assert not gate.request("p1", CHECK, timeout=0.01)
        finally:
            gate.close()
            if child.poll() is None:
                child.kill()


def test_two_jobs_can_have_the_same_request_and_cannot_answer_each_other():
    a, b = stub(), stub("r2", "other")
    with ThreadPoolExecutor(2) as pool:
        x, y = (pool.submit(q.request, "same", CHECK, timeout=6) for q in (a, b))
        first, second = (q.next(timeout=3) for q in (a, b))
        assert first and second and first != second
        assert not a.answer(second, allow=True)
        assert not b.answer(first, allow=True)
        for changed in (replace(first, project="other"), replace(first, job="r2"), replace(first, argv=LIST)):
            assert not a.answer(changed, allow=True)
        assert not a.answer(first, allow="yes")
        assert a.answer(first, allow=True) and not a.answer(first, allow=True)
        assert x.result(timeout=3) and not y.done()
        assert b.answer(second, allow=False) and not y.result(timeout=3)


def test_disconnect_and_new_session_drop_the_old_answer_and_later_commands_need_a_new_yes():
    with ThreadPoolExecutor(1) as pool:
        old = stub()
        x = pool.submit(old.request, "same", CHECK, timeout=6)
        stale = old.next(timeout=3)
        old.close()
        assert not x.result(timeout=3)
        assert not old.request("new", CHECK, timeout=1)
        fresh = stub()
        y = pool.submit(fresh.request, "same", CHECK, timeout=6)
        now = fresh.next(timeout=3)
        assert stale and now and now != stale and not fresh.answer(stale, allow=True)
        assert fresh.answer(now, allow=True) and y.result(timeout=3)
        assert not fresh.request("same", LIST, timeout=1)
        z = pool.submit(fresh.request, "next", CHECK, timeout=6)
        another = fresh.next(timeout=3)
        assert another and another != now and not fresh.answer(now, allow=True)
        assert fresh.cancel(another) and not z.result(timeout=3)


def test_ordinary_questions_and_private_arguments_never_become_a_confirmation():
    gate = stub()
    assert not gate.request("interaction_1", CHECK, timeout=1)
    for i, command in enumerate((("interaction", "check"), "fixture check", ("fixture", "check", "secret"),
                                 ("fixture", "check\n"), (), ["fixture", "check"])):
        assert not gate.request(str(i), command, timeout=0.02)
    assert gate.next(timeout=0) is None
    with ThreadPoolExecutor(1) as pool:
        task = pool.submit(gate.request, "not-for-the-preview", CHECK, timeout=5)
        q = gate.next(timeout=3)
        assert "not-for-the-preview" not in repr(q)
        assert gate.cancel(q) and not task.result(timeout=3)


def test_the_same_job_can_never_open_two_active_prompts_or_recycle_a_denial():
    with ThreadPoolExecutor(1) as pool:
        gate = stub()
        a = pool.submit(gate.request, "first", CHECK, timeout=8)
        prompt = gate.next(timeout=3)
        assert prompt and gate.next(timeout=0) is None
        assert not gate.request("first", LIST, timeout=1)
        assert not gate.request("parallel", LIST, timeout=1)
        assert gate.answer(prompt, allow=False)
        assert not a.result(timeout=3)
        assert not gate.request("first", LIST, timeout=1)
        assert not gate.request("parallel", LIST, timeout=1)


def test_uncertain_policy_or_an_exception_cannot_grant():
    def unavailable(argv):
        raise OSError("unavailable")

    for guard in (unavailable, lambda argv: "yes", lambda argv: 1):
        gate = stub(allowed=guard)
        assert not gate.request("one", CHECK, timeout=2)
        assert gate.next(timeout=0) is None


def test_the_worker_loses_the_channel_before_an_answer(tmp_path):
    gate = stub()
    with subprocess.Popen([sys.executable, "-I", "-B", str(WORKER)], cwd=tmp_path, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8") as child:
        try:
            assert child.stdout.readline().strip() == "fixture check"
            with ThreadPoolExecutor(1) as pool:
                task = pool.submit(gate.request, "one", CHECK, timeout=8)
                preview = gate.next(timeout=3)
                child.stdin.close()
                assert child.wait(timeout=5) == 3
                gate.close()
                assert not gate.answer(preview, allow=True)
                assert not task.result(timeout=3) and not (tmp_path / "checked").exists()
        finally:
            gate.close()
            if child.poll() is None:
                child.kill()


def test_policy_is_checked_again_before_allowing():
    allowed = {CHECK}
    gate = stub(allowed=allowed.__contains__)
    assert not gate.request("denied", LIST, timeout=1)
    assert gate.next(timeout=0) is None
    with ThreadPoolExecutor(1) as pool:
        work = pool.submit(gate.request, "pending", CHECK, timeout=6)
        q = gate.next(timeout=3)
        allowed.clear()
        assert gate.answer(q, allow=True)
        assert not work.result(timeout=3)


@pytest.mark.parametrize("closing", ["cancel", "close"])
def test_cancel_can_win_during_policy_recheck(closing):
    entered, done = threading.Event(), threading.Event()
    checks = []

    def check(command):
        checks.append(command)
        if len(checks) > 1:
            entered.set()
            return done.wait(timeout=5)
        return True

    gate = stub(allowed=check)
    with ThreadPoolExecutor(1) as pool:
        task = pool.submit(gate.request, "one", CHECK, timeout=8)
        q = gate.next(timeout=3)
        assert gate.answer(q, allow=True) and entered.wait(timeout=3)
        if closing == "cancel":
            assert gate.cancel(q)
        else:
            gate.close()
        done.set()
        assert not task.result(timeout=3)


@pytest.mark.parametrize("limit", [0, -1, True, float("inf"), float("nan"), "1"])
def test_bad_timeout_never_blocks(limit):
    gate = stub()
    assert not gate.request("bad", CHECK, timeout=limit)
    assert gate.next(timeout=0) is None
