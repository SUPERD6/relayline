"""ccx/events.py: the append-only stream of a run, events.jsonl."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ccx import __version__, events as ev  # noqa: E402


@pytest.fixture
def run(tmp_path):
    d = tmp_path / "运行 1"
    d.mkdir()
    return d


def add(run, *names):
    for x in names:
        ev.append(run, "snapshot", "ccx", {"x": x})


def xs(run):
    return [r["data"]["x"] for r in ev.read(run)[0]]


def test_a_line_and_its_header(run):
    (run / "run.json").write_text('{"task_id": "the job"}', encoding="utf-8")
    assert ev.append(run, "snapshot", "line", {"x": "中文 名字.txt"}) == 1
    head, row = [json.loads(x) for x in (run / ev.NAME).read_bytes().decode("utf-8").splitlines()]
    assert {k: head[k] for k in ("fmt", "kind", "run", "job", "n", "who", "ccx")} == {
        "fmt": 1, "kind": "header", "run": "运行 1", "job": "the job", "n": 0, "who": "ccx", "ccx": __version__}
    assert (row["n"], row["kind"], row["who"], row["ccx"]) == (1, "snapshot", "line", __version__)
    assert row["at"].endswith("Z") and len(row["at"]) == 24
    assert ev.read(run) == ([row], 0) and ev.trouble(run) is None


def test_no_file_is_no_trouble(run):
    assert ev.read(run) == ([], 0) and ev.trouble(run) is None and not (run / ev.NAME).exists()


@pytest.mark.parametrize("cut", [1, 2, 30, 60])
def test_a_line_that_was_cut_off_costs_only_itself(run, cut):
    add(run, "一", "二", "三")
    f = run / ev.NAME
    was = f.read_bytes()[:-cut]
    f.write_bytes(was)
    add(run, "a", "b", "c")
    whole = cut == 1                                # only its end of line is missing
    assert xs(run) == ["一", "二", *(["三"] if whole else []), "a", "b", "c"]
    assert ev.read(run)[1] == (0 if whole else 1)
    assert (ev.trouble(run) is None) is whole
    assert f.read_bytes().startswith(was)           # nothing that was there is changed


def test_two_processes_at_once(run):
    code = ("import sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]); from ccx import events\n"
            "for i in range(1000): events.append(Path(sys.argv[2]), 'k', 'ccx', {'x': i}, wait=60)")
    both = [subprocess.Popen([sys.executable, "-c", code, str(ROOT), str(run)]) for _ in range(2)]
    assert [x.wait(300) for x in both] == [0, 0]
    rows, bad = ev.read(run)
    assert [r["n"] for r in rows] == list(range(1, 2001)) and bad == 0
    assert sorted(xs(run)) == sorted([*range(1000)] * 2)


@pytest.mark.parametrize("head", [b'{"fmt":2,"kind":"header","n":0}\n', b'{"fmt":1,"kind":"hea\n', b"\xff\xfe\n"])
def test_a_file_this_ccx_does_not_know_is_only_read(run, head):
    row = b'{"n":1,"kind":"k","data":{"x":"y"}}\n'
    (run / ev.NAME).write_bytes(head + row)
    with pytest.raises(ev.Refused, match="newer ccx" if b"2" in head else "cannot be read"):
        add(run, "z")
    assert (run / ev.NAME).read_bytes() == head + row
    assert xs(run) == ["y"] and ev.trouble(run)


def test_what_is_not_known_is_read_past(run):
    add(run, "a")
    with (run / ev.NAME).open("ab") as f:
        f.write(b'{"n":2,"kind":"not yet thought of","more":[1],"data":{"x":"b"}}\n')
        f.write(b'{"n":true,"kind":"k"}\n[1]\n{"kind":"k"}\n')
    add(run, "c")
    rows, bad = ev.read(run)
    assert [r["n"] for r in rows] == [1, 2, 3] and xs(run) == ["a", "b", "c"] and bad == 3


def test_a_number_that_is_missing_or_there_twice_is_said(run):
    add(run, "a")
    with (run / ev.NAME).open("ab") as f:
        f.write(b'{"n":1,"kind":"k","data":{"x":"b"}}\n')
    assert xs(run) == ["a", "b"] and "twice" in ev.trouble(run)


def test_who_is_one_of_five(run):
    with pytest.raises(ValueError):
        ev.append(run, "k", "me", {})
    assert not (run / ev.NAME).exists()


def test_a_line_has_an_end(run):
    with pytest.raises(ev.Refused, match="over 65536"):
        add(run, "x" * ev.LINE_MAX)
    assert not (run / ev.NAME).exists()
    big = ev.capped({"short": [1], "names": ["n" * 4000] * 5000, "x": "y"})
    assert big["short"] == [1] and "short_more" not in big
    assert len(big["names"]) + big["names_more"] == 5000 and big["names"]
    ev.append(run, "k", "ccx", big)
    assert ev.capped({"names": list(range(200))}) == {"names": list(range(200))}
    assert ev.capped({"names": list(range(201))})["names_more"] == 1


def test_while_another_holds_it_nothing_is_written(run):
    from ccx import oslock
    lock = oslock.take(run / "events.lock", 0, lambda: AssertionError())
    try:
        with pytest.raises(ev.Refused, match="another ccx"):
            ev.append(run, "k", "ccx", {}, wait=0.1)
    finally:
        oslock.let_go(lock)
    assert not (run / ev.NAME).exists()


def test_adding_stays_quick(run):
    add(run, "a")
    with (run / ev.NAME).open("ab") as f:
        for n in range(2, 5001):
            f.write(json.dumps({"n": n, "kind": "k", "data": {"x": "y" * 300}}).encode() + b"\n")
    took = []
    for _ in range(5):
        t = time.perf_counter()
        add(run, "b")
        took.append(time.perf_counter() - t)
    assert ev.read(run)[0][-1]["n"] == 5005
    if not os.environ.get("CI"):                    # a shared machine says nothing about 20 ms
        assert min(took) < 0.02, took


def test_doctor_says_which_one_is_damaged(tmp_path):
    from ccx import doctor
    from ccx.config import Paths
    p = Paths(tmp_path)
    assert doctor.events_row(p)[0] == "ok"
    for name in ("20261201-000000-0001", "20261202-000000-0002"):
        (p.runs / name).mkdir(parents=True)
        add(p.runs / name, "a")
    assert doctor.events_row(p)[0] == "ok"
    with (p.runs / name / ev.NAME).open("ab") as f:
        f.write(b'{"n":2,"ki')
    state, said = doctor.events_row(p)
    assert state == "WARN" and said.startswith(f"{name}: ") and "0001" not in said
