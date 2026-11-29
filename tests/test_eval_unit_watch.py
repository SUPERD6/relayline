"""#519: with --jobs > 1, work started outside the run is written onto every unit that was running at the time
(scripts/eval/r5.py UnitWatch, used by r5 and batch). No process is listed or started: tests/fakes/fake_machine.py."""
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "eval"))
sys.path.insert(0, str(Path(__file__).resolve().parent / "fakes"))
import batch as BT  # noqa: E402
import preflight as PF  # noqa: E402
import r5  # noqa: E402
from fake_machine import FakeMachine  # noqa: E402

PYTEST = "pid 7076 python -m pytest -q tests"


def watch(monkeypatch):
    m = FakeMachine().install(monkeypatch, PF)
    return r5.UnitWatch(["x"]), m


def test_interference_during_overlap_marks_both_units(monkeypatch):
    w, m = watch(monkeypatch)
    a, b = w.begin(), w.begin()            # two units running side by side
    m.outside = [PYTEST]
    w._sample()                            # the watcher sees pytest while both run
    assert w.end(a) == [PYTEST]            # the unit that ends first has it ...
    assert w.end(b) == [PYTEST]            # ... and so has the one still running (before: it got nothing)


def test_a_sample_before_a_unit_began_is_not_written_to_it(monkeypatch):
    w, m = watch(monkeypatch)
    a = w.begin()
    m.outside = [PYTEST]
    w._sample()
    b = w.begin()                          # starts after the work was seen; the work is still there, the next sample adds it
    assert w.end(a) == [PYTEST] and w.end(b) == []
    w._sample()
    c = w.begin()
    w._sample()
    assert w.end(c) == [PYTEST]


def test_only_the_overlapping_unit_is_marked_when_the_other_is_over(monkeypatch):
    w, m = watch(monkeypatch)
    a = w.begin()
    assert w.end(a) == []                  # over before anything happened
    b = w.begin()
    m.outside = [PYTEST]
    w._sample()
    assert w.end(b) == [PYTEST] and w.end(a) == []


def test_share_gives_a_units_own_check_to_the_units_still_running(monkeypatch):
    w, _ = watch(monkeypatch)
    a, b = w.begin(), w.begin()
    w.share(a, ["pid 1 pytest"])           # unit a's end-of-unit check saw it busy right now
    assert w.end(a) == []                  # a already has it in its own between_units
    assert w.end(b) == ["pid 1 pytest"]
    assert r5.busy_now_of(["busy: pid 1 pytest", "task file changed", "busy (seen while running): z"]) == ["pid 1 pytest"]


def test_threads_two_units_overlapping_in_time(monkeypatch):
    w, m = watch(monkeypatch)
    started, seen, release = threading.Barrier(3), threading.Event(), threading.Event()
    got: dict[str, list[str]] = {}

    def unit(name):
        tok = w.begin()
        started.wait(5)
        seen.wait(5)
        if name == "late":
            release.wait(5)
        got[name] = w.end(tok)
        if name == "early":
            release.set()

    ts = [threading.Thread(target=unit, args=(n,)) for n in ("early", "late")]
    [t.start() for t in ts]
    started.wait(5)                        # both units are running
    m.outside = [PYTEST]
    w._sample()
    seen.set()
    [t.join(5) for t in ts]
    assert got == {"early": [PYTEST], "late": [PYTEST]}


def test_end_unit_marks_both_rows_the_way_one_does(monkeypatch):
    """The call the two scripts' one() makes: a unit's own 'busy now' check reaches the unit still running."""
    w, m = watch(monkeypatch)
    monkeypatch.setattr(PF, "between_units",
                        lambda rep, need, ours, seen=(): ([f"busy: {PYTEST}"] if m.outside else []) + [f"busy (seen while running): {x}" for x in seen])
    a, b = w.begin(), w.begin()
    m.outside = [PYTEST]
    ra = r5.end_unit(w, a, {}, False, ["x"])       # a ends while pytest is running; b has not been sampled yet
    m.outside = []                                  # pytest is gone before b ends and before any sample saw it
    rb = r5.end_unit(w, b, {}, False, ["x"])
    assert ra == [f"busy: {PYTEST}"]
    assert rb == [f"busy (seen while running): {PYTEST}"]    # before: b was clean


def test_take_is_not_used_on_a_unit_watch():
    import pytest
    with pytest.raises(NotImplementedError):
        r5.UnitWatch(["x"]).take()


def test_batch_uses_the_same_watch():
    assert BT.r5.UnitWatch is r5.UnitWatch and issubclass(r5.UnitWatch, PF.Watch)
    assert "take" in vars(PF.Watch)        # PF.Watch (P4, P13) is untouched: its take() still exists
