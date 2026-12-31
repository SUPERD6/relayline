"""#2327: a Codex session file can hold a second session header. What was used before it belongs to the first session and
its parent, what comes after it to the second; the reader of a parent's children and the reader of a time window agree."""
import json
import os
import time

import pytest

from ccx import rolloutcache, usage
from test_zstd_usage_904 import UUID, fake, iso, sessions_dir, text  # noqa: F401 (a fixture)

START = time.time() - 1000
A, B, C, P, Q = (UUID.format(n) for n in range(1, 6))
BAD = {"input_tokens": 5, "completion_tokens": 1}          # usage in a form ccx does not know


def head(sid, parent, at, name="session_meta"):
    source = {"source": {"subagent": {"thread_spawn": {"parent_thread_id": parent}}}} if parent else {}
    return {"timestamp": iso(START + at), "type": name, "payload": {"id": sid, "timestamp": iso(START + at), **source}}


def request(at, n, **other):
    return {"timestamp": iso(START + at), "type": "token_usage_record", "payload": {
        "usage": other or {"input_tokens": n, "cached_input_tokens": 0, "output_tokens": 0}}}


def total(at, n=None, last=None):
    info = {name: {"input_tokens": k, "cached_input_tokens": 0, "output_tokens": 0}
            for name, k in (("total_token_usage", n), ("last_token_usage", last)) if k is not None}
    return {"timestamp": iso(START + at), "type": "event_msg", "payload": {"type": "token_count", "info": info}}


def lost(at):
    return {"timestamp": iso(START + at), "type": "event_msg", "payload": {"type": "token_count", "info": {"total_token_usage": BAD}}}


def put(*rows, name="both", ext=""):
    sessions_dir().mkdir(parents=True, exist_ok=True)
    f = sessions_dir() / f"rollout-{name}.jsonl{ext}"
    f.write_text(text(rows), encoding="utf-8")
    return f


def children(*parents):
    """{session: input tokens} of what each parent's children used."""
    return {p: {sid: own["input"] for sid, own in usage.codex_children(p, 0).items()} for p in parents}


def window(since=0.0, exclude=(), compressed=False):
    """{(session, parent): input tokens} since then."""
    rolloutcache.forget()
    out: dict = {}
    for e in usage.codex_events(START + since, set(exclude), compressed=compressed)[0]:
        who = e["session"], e.get("parent")
        out[who] = out.get(who, 0) + e["usage"]["input_tokens"]
    return out


TWO = (head(A, P, 0), request(1, 5), head(B, Q, 10), request(11, 7))


@pytest.mark.parametrize("ext", ["", ".zst"])
def test_each_session_keeps_its_usage_and_its_parent(fake, ext):  # noqa: F811
    put(*TWO, ext=ext)
    for _ in range(2):                                                  # decoded, then from the cache
        assert window(compressed=bool(ext)) == {(A, P): 5, (B, Q): 7}
    assert window(5, compressed=bool(ext)) == {(B, Q): 7}
    assert window(exclude=[Q], compressed=bool(ext)) == {(A, P): 5}
    assert window(exclude=[A], compressed=bool(ext)) == {(B, Q): 7}
    if not ext:                                                         # compressed files are not asked for children
        assert children(P, Q, C) == {P: {A: 5}, Q: {B: 7}, C: {}}


def test_two_children_of_one_parent(fake):  # noqa: F811
    put(head(A, P, 0), request(1, 5), head(B, P, 10), request(11, 7))
    assert children(P) == {P: {A: 5, B: 7}}


def test_a_session_that_comes_back_and_one_whose_header_is_written_again(fake):  # noqa: F811
    put(head(A, P, 0), request(1, 5), head(A, P, 3), request(4, 1), head(B, Q, 10), request(11, 7), head(A, P, 20), request(21, 2))
    assert children(P, Q) == {P: {A: 8}, Q: {B: 7}}
    assert window() == {(A, P): 8, (B, Q): 7}


SHAPES = {
    "requests": lambda t, n: [request(t + 1, n), request(t + 2, 4)],
    "totals": lambda t, n: [total(t + 1, n, n), total(t + 2, n + 4, 4), total(t + 3, n + 4, 4)],
    "a smaller total": lambda t, n: [total(t + 1, 20), total(t + 2, 21)],
    "both": lambda t, n: [request(t + 1, n), total(t + 2, n, n), request(t + 3, 4), total(t + 4, n + 4, 4)],
    "cut short": lambda t, n: [request(t + 1, n), total(t + 2, n, n), request(t + 3, 4)],
    "older logs": lambda t, n: [total(t + 1, last=n), total(t + 2, last=n), total(t + 3, last=4)],
    "one of an older log": lambda t, n: [total(t + 1, last=4)],
    "with its parent's history": lambda t, n: [total(t - 5, 500, 500), total(t + 1, 500 + n, n)],
    "nothing": lambda t, n: [],
}


@pytest.mark.parametrize("ext", ["", ".zst"])
@pytest.mark.parametrize("second", SHAPES)
@pytest.mark.parametrize("first", SHAPES)
def test_one_file_reads_like_the_two_apart(fake, first, second, ext):  # noqa: F811
    a, b = [head(A, P, 0), *SHAPES[first](0, 30)], [head(B, Q, 100), *SHAPES[second](100, 31)]      # not the same numbers: see the next test
    if (first, second) in (("one of an older log", "a smaller total"), ("nothing", "nothing")):
        pytest.skip("the total does not say where it began; nothing to compare")
    files = [put(*a, name="a", ext=ext), put(*b, name="b", ext=ext)]
    apart, kids = window(compressed=bool(ext)), children(P, Q)
    for f in files:
        f.unlink()
    put(*a, *b, ext=ext)
    assert window(compressed=bool(ext)) == apart
    assert children(P, Q) == kids


def test_the_first_ones_total_written_once_more_is_not_the_second_ones(fake):  # noqa: F811
    put(head(A, P, 0), total(1, 30, 30), head(B, Q, 10), total(11, 30, 30), total(12, 34, 4))
    assert children(P, Q) == {P: {A: 30}, Q: {B: 4}}


@pytest.mark.parametrize("after", [12, 7])
def test_a_counter_that_goes_on_or_begins_again_counts_each_request_once(fake, after):  # noqa: F811
    """The first session's request was cut short, so no total of its own has it; the second's may."""
    put(head(A, P, 0), request(1, 5), head(B, Q, 10), request(11, 7), total(12, after, 7), total(13, after, 7))
    assert children(P, Q) == {P: {A: 5}, Q: {B: 7}}
    assert window() == {(A, P): 5, (B, Q): 7}


@pytest.mark.parametrize("rows, second", [
    ([request(11, 2), total(12, 102, 2)], 2),                       # goes on; the request cut short is not in it
    ([request(11, 2), total(12, 106, 2)], 2),                       # goes on; it is
    ([request(11, 2), total(12, 2, 2), request(13, 3), total(14, 5, 3)], 5),                 # begins at zero
    ([total(11, 100, 40), request(12, 2), total(13, 102, 2)], 2),   # the first one's total once more, then on
    ([total(11, 104, 4), request(12, 2), total(13, 106, 2)], 2),    # the first one's last total, written late
    ([total(11, 100, 40)], 0),
    ([total(12, 102)], 2), ([total(12, 106)], 2), ([total(12, 7)], 7),       # without the last request's own numbers
    ([total(12, 102, 2), total(13, 109, 7)], 9),
    ([request(11, 2), total(12, 102)], 2), ([request(11, 2), total(12, 300)], 2),
    ([request(11, 2), request(12, None, input_tokens=5), total(13, 115, 9)], 11),             # a request that cannot be read
    ([request(11, 2), request(12, None, input_tokens=5), total(13, 100, 40), total(14, 107, 5)], 7),      # it, then the old total again
    ([total(12, 30, 10), total(13, 31, 1)], 31),                    # its first request was never said by itself
])
def test_a_second_session_after_a_total_and_a_request_that_was_cut_short(fake, rows, second):  # noqa: F811
    put(head(A, P, 0), request(1, 60), request(2, 40), total(3, 100, 40), request(4, 4), head(B, Q, 10), *rows)
    want = {(A, P): 104, **({(B, Q): second} if second else {})}
    assert window() == want
    assert children(P, Q) == {P: {A: 104}, Q: {B: second} if second else {}}


def test_a_session_that_comes_back_goes_on_from_its_own_total(fake):  # noqa: F811
    put(head(A, P, 0), total(1, 34, 34), head(B, Q, 10), total(11, 7, 7), head(A, P, 20), total(21, 36, 2), total(22, 40, 4))
    assert children(P, Q) == {P: {A: 40}, Q: {B: 7}}


def test_a_session_that_comes_back_with_a_request_that_cannot_be_read(fake):  # noqa: F811
    put(head(A, P, 0), total(1, 34, 34), head(B, Q, 10), total(11, 7, 7), head(A, P, 20), request(21, None, input_tokens=5),
        total(22, 41, 2))
    assert children(P, Q) == {P: {A: 41}, Q: {B: 7}}


@pytest.mark.parametrize("rows, who", [
    ([head(A, P, 0), total(1, 30, 30), lost(2), head(B, Q, 10), total(11, 30, 30), total(12, 34, 4)], {(A, P): 30, (B, Q): 4}),
    ([head(B, Q, 0), total(-9, 30, 30), lost(-8), total(11, 30, 30), total(12, 34, 4)], {(B, Q): 4}),
], ids=["of a session before it", "of its parent's history"])
def test_an_old_total_written_once_more_after_lost_usage_is_not_new(fake, rows, who):  # noqa: F811
    put(*rows)
    assert window() == who
    unread: list = []
    assert {sid: own["input"] for sid, own in usage.codex_children(Q, 0, unread=unread).items()} == {B: 4} and unread == [B]


def test_a_header_written_again_without_its_parent(fake):  # noqa: F811
    put(head(A, P, 0), request(1, 5), head(A, None, 10), request(11, 7))
    assert children(P) == {P: {A: 12}} and window() == {(A, P): 12}


@pytest.mark.parametrize("ext", ["", ".zst"])
def test_usage_that_cannot_be_read_is_said_of_its_own_session(fake, ext):  # noqa: F811
    """The second session's total does not make up for what the first one lost."""
    def said(exclude=(), session=None):
        rolloutcache.forget()
        unread: list = []
        usage.codex_events(START, set(exclude), unread=unread, compressed=bool(ext))
        gone = usage.codex_lost(START, time.time(), set(exclude), session, compressed=bool(ext))
        return len(unread), len(gone)
    f = put(head(A, P, 0), request(1, 5), lost(2), head(B, Q, 10), request(11, 7), total(12, 7, 7), ext=ext)
    assert said() == said([Q]) == (1, 1) and said([P]) == (0, 0)
    assert (said(session=P)[1], said(session=Q)[1]) == (1, 0)
    if not ext:
        for parent, want in ((P, [A]), (Q, [])):
            unread: list = []
            usage.codex_children(parent, 0, unread=unread)
            assert unread == want
    f.unlink()
    put(head(A, P, 0), request(1, 5), head(B, Q, 10), request(11, 7), lost(12), ext=ext)
    assert said() == said([P]) == (1, 1) and said([Q]) == (0, 0)


def test_a_total_that_may_hold_the_lost_part_is_not_charged(fake):  # noqa: F811
    """Nothing says whether the second session's counter went on from what could not be read before it."""
    put(head(A, P, 0), lost(2), head(B, Q, 10), total(12, 900), total(13, 903))
    for parent, sid in ((P, A), (Q, B)):
        unread: list = []
        usage.codex_children(parent, 0, unread=unread)
        assert unread == [sid]
    assert children(P, Q) == {P: {}, Q: {B: 3}}


# ------------------------------------------------------------------ a parent asked about again and again
@pytest.fixture
def opened(monkeypatch):
    """How many bytes the lookup of children has read, by file name."""
    seen: dict = {}

    def counting(path, *a, **k):
        fh = open(path, *a, **k)
        seen.setdefault(os.path.basename(path), 0)

        class Counting:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                fh.close()

            def __getattr__(self, name):
                return getattr(fh, name)

            def read(self, *n):
                return self._add(fh.read(*n))

            def readline(self, *n):
                return self._add(fh.readline(*n))

            @staticmethod
            def _add(data):
                seen[os.path.basename(path)] += len(data)
                return data
        return Counting()
    monkeypatch.setattr(usage, "open", counting, raising=False)
    return seen


def test_an_unrelated_file_is_read_once_and_then_only_what_is_added(fake, opened):  # noqa: F811
    noise = {"type": "response_item", "payload": {"text": "x" * 2000}}
    f = put(head(A, P, 0), *[noise] * 2000, request(1, 5), name="big")
    size = f.stat().st_size
    assert children(Q) == {Q: {}} and opened["rollout-big.jsonl"] <= size + 10
    for _ in range(3):
        opened.clear()
        assert children(Q, C) == {Q: {}, C: {}} and not opened           # nothing changed: not even opened
    more = text([noise, head(B, Q, 10), request(11, 7)])
    with f.open("a", encoding="utf-8") as fh:
        fh.write(more)
    assert children(Q) == {Q: {B: 7}} and 0 < opened["rollout-big.jsonl"] <= len(more) + 1000
    assert children(P) == {P: {A: 5}}


def test_a_header_that_was_half_written_when_it_was_looked_at(fake):  # noqa: F811
    f = put(head(A, P, 0), request(1, 5))
    more = text([head(B, Q, 10), request(11, 7)])
    for part in (more[:60], more[60:]):
        assert children(Q) == {Q: {}}
        with f.open("a", encoding="utf-8") as fh:
            fh.write(part)
    assert children(P, Q) == {P: {A: 5}, Q: {B: 7}}


def test_a_half_line_at_the_end_answers_the_same_each_time(fake):  # noqa: F811
    """Codex was killed while it wrote; the file does not change any more."""
    f = put(*TWO)
    with f.open("a", encoding="utf-8") as fh:
        fh.write('{"timestamp": "20')
    for _ in range(3):
        assert children(P, Q) == {P: {A: 5}, Q: {B: 7}}


def test_a_header_without_a_line_end_yet(fake):  # noqa: F811
    f = put(request(1, 1))
    with f.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(head(B, Q, 10)))
    for _ in range(2):
        assert children(Q) == {Q: {B: 1}}                                # what is before the only header is that session's
    with f.open("a", encoding="utf-8") as fh:
        fh.write("\n" + text([request(11, 7)]))
    assert children(Q) == {Q: {B: 8}}


@pytest.mark.parametrize("rows", [TWO, TWO[2:]], ids=["longer", "shorter"])
def test_a_file_that_was_written_anew_is_read_anew(fake, rows):  # noqa: F811
    put(head(C, C, 0), request(1, 3), request(2, 3))
    assert children(C, Q) == {C: {C: 6}, Q: {}}
    put(*rows)
    assert children(C, Q) == {C: {}, Q: {B: 7}}


def test_a_header_spelled_with_escapes_and_one_only_talked_about(fake):  # noqa: F811
    f = put(*TWO[:2], {"type": "message", "payload": {"text": json.dumps(head(C, C, 5))}}, *TWO[2:])
    raw = f.read_text(encoding="utf-8")
    at = raw.rindex("session_meta")
    f.write_text(raw[:at] + r"sess\u0069on_\u006Deta" + raw[at + 12:], encoding="utf-8")
    assert children(P, Q, C) == {P: {A: 5}, Q: {B: 7}, C: {}}
