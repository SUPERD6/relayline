"""#2307: a line of a session file ends at a line feed. U+2028, U+2029 and U+0085 may stand as they are inside a JSON
string, and the record around them still counts, in the plain file as in a compressed copy of it."""
import json
import os
import time
from pathlib import Path

import pytest

from ccx import usage
from test_usage_escaped_2305 import FIRST, META, SECOND, START, TOTAL, UUID, read, write_session  # noqa: F401 (a fixture)
from test_zstd_usage_904 import iso

MARKS = {"U+2028": "\u2028", "U+2029": "\u2029", "U+0085": "\u0085"}
separators = pytest.mark.parametrize("sep", MARKS.values(), ids=MARKS)


def noted(line: str, words: str) -> str:
    """The record with `words` in a string of it, written as they are; its counts come after them."""
    return '{"note":' + json.dumps(words, ensure_ascii=False) + "," + line[1:]


def one_json_a_line(raw: bytes, since: float = 0) -> list[tuple]:
    """Another reader, made of nothing of ccx: (time, fresh input, cached, output) of each request in the file."""
    out = []
    for line in raw.split(b"\n"):
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e["type"] == "token_usage_record":
            u, at = e["payload"]["usage"], usage._ts(e["timestamp"]) - START
            if at >= since:
                out.append((at, u["input_tokens"] - u["cached_input_tokens"], u["cached_input_tokens"], u["output_tokens"]))
    return out


@separators
@pytest.mark.parametrize("end", ["\n", "\r\n"], ids=["LF", "CRLF"])
def test_a_record_with_a_separator_in_its_text_counts(write_session, sep, end):  # noqa: F811
    message = noted('{"type":"message","text":"\\"token_usage_record\\""}\n', f"one{sep}two")
    body = (META + message + noted(FIRST, f"a{sep}b") + message + noted(SECOND, f"{sep}")).replace("\n", end)
    path = write_session(body)
    want = one_json_a_line(body.encode())
    assert want == [(1, 80, 40, 12), (3, 70, 10, 8)]
    assert read() == want
    assert read(2) == one_json_a_line(body.encode(), 2) == want[1:]
    assert path.exists()


@separators
def test_the_escaped_spelling_reads_the_same(write_session, sep):  # noqa: F811
    escaped = "\\u%04x" % ord(sep)
    write_session(META + noted(FIRST, sep).replace(sep, escaped) + noted(SECOND, sep) + noted(TOTAL, sep))
    assert read() == [(1, 80, 40, 12), (3, 70, 10, 8)]


@separators
def test_a_header_and_a_model_with_a_separator_are_read(write_session, sep):  # noqa: F811
    header, turn = META.splitlines(keepends=True)
    write_session(noted(header, sep) + noted(turn, sep) + FIRST)
    assert read() == [(1, 80, 40, 12)]                              # `read` also checks the session and the model


def test_an_unfinished_last_line_takes_nothing_with_it(write_session):  # noqa: F811
    write_session(META + noted(FIRST, "a\u2028b") + noted(SECOND, "a\u2028b")[:-20])
    assert read() == [(1, 80, 40, 12)]


@separators
def test_a_claude_line_with_a_separator_counts(sep):
    folder = Path(os.environ["CLAUDE_CONFIG_DIR"]) / "projects" / "made-up"
    folder.mkdir(parents=True, exist_ok=True)
    lines = [{"type": "assistant", "timestamp": iso(START + n), "sessionId": "s", "uuid": f"u{n}", "message": {
        "id": f"m{n}", "model": "m", "content": [{"type": "text", "text": f"a{sep}b" if n == 2 else "a"}],
        "usage": {"input_tokens": n, "output_tokens": 1}}} for n in (1, 2, 3)]
    (folder / "s.jsonl").write_bytes("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in lines).encode())
    assert [(e["ts"] - START, e["usage"]["input_tokens"]) for e in usage.claude_events(START, set())] == [(1, 1), (2, 2), (3, 3)]


@separators
def test_a_person_who_just_pasted_one_is_still_working(sep):
    now = time.time()
    folder = Path(os.environ["CODEX_HOME"]) / "sessions"
    folder.mkdir(parents=True, exist_ok=True)
    said = {"timestamp": iso(now - 5), "type": "event_msg", "payload": {"type": "user_message", "message": f"a{sep}b"}}
    (folder / f"rollout-{UUID.format(1)}.jsonl").write_bytes((json.dumps(said, ensure_ascii=False) + "\n").encode())
    assert usage.thread_activity(UUID.format(1), now=now)["busy"]
