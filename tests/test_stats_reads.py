"""#844: what one `ccx stats --summary` reads. A trial's runs share one read of each session file, the price table is
parsed once, and lines that cannot count are not decoded, with every number as before. Fake data only."""
import contextlib
import io
import json
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from test_ccx import Env
from ccx import cli, learn, trial, usage
from ccx.agents import rollout_codex
from ccx.config import paths


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def turn(t, mid, sid="c1", **extra):
    return {"type": "assistant", "timestamp": iso(t), "sessionId": sid, "uuid": mid, **extra,
            "message": {"id": mid, "model": "claude-sonnet-5-5", "content": [{"type": "text", "text": "中文 x"}],
                        "usage": {"input_tokens": 7, "cache_read_input_tokens": 9000, "output_tokens": 30}}}


def rollout(sid, start, times, limits=None):
    lines = [{"timestamp": iso(start), "type": "session_meta", "payload": {"id": sid, "timestamp": iso(start)}},
             {"timestamp": iso(start), "type": "turn_context", "payload": {"model": "gpt-6.1-sol"}},
             {"timestamp": iso(start), "type": "response_item", "payload": {"type": "message", "text": "说明"}}]
    for i, t in enumerate(times, 1):
        lines.append({"timestamp": iso(t), "type": "event_msg", "payload": {
            "type": "token_count", "rate_limits": limits or {"primary": {"used_percent": i, "window_minutes": 300}},
            "info": {"total_token_usage": {"input_tokens": 1000 * i, "cached_input_tokens": 400 * i,
                                           "output_tokens": 50 * i}}}})
    return lines


def put(f: Path, lines, tail: bytes = b""):
    """One record a line as the tools write them, plus a damaged line, a CRLF one and whatever `tail` adds."""
    f.parent.mkdir(parents=True, exist_ok=True)
    body = [json.dumps(x, ensure_ascii=False).encode("utf-8") for x in lines]
    body.insert(1, b'{"type":"assistant","usage": broken \xff')
    f.write_bytes(b"\r\n".join(body[:2]) + b"\n" + b"\n".join(body[2:]) + b"\n" + tail)


class TestStatsReads(Env):
    def setUp(self):
        super().setUp()
        self.p = paths()
        self.p.state.mkdir(parents=True, exist_ok=True)
        self.now = time.time()
        start = self.now - 5 * 86400
        times = [start + 3600 * k for k in range(1, 90, 4)]
        proj = self.home_claude / "projects" / "proj"
        put(proj / "c1.jsonl", [turn(t, f"m{i}") for i, t in enumerate(times)],
            tail=b'{"type":"assistant","message":{"usage":{"input_tokens":1')          # still being written
        # a resumed copy repeats a message id; a helper's file belongs to c1
        put(proj / "c2.jsonl", [turn(times[0], "m0", sid="c2"), turn(times[3], "n3", sid="c2")])
        put(proj / "c1" / "subagents" / "agent-1.jsonl", [turn(times[5], "h1", isSidechain=True)])
        day = self.home_codex / "sessions" / "2026" / "01" / "01"
        put(day / "rollout-x1.jsonl", rollout("x1", start, times))
        put(day / "rollout-x2.jsonl", rollout("x2", start + 7200, [start, *times[4:9]]))      # copied history first
        self.files = sorted([*self.home_claude.rglob("*.jsonl"), *day.glob("*.jsonl")])
        self.times = times

    def ledger(self, runs: int):
        rows = []
        for i in range(runs):
            caller = ("claude", "codex")[i % 2]
            rows.append({"run_id": f"20261101-000000-{i:04x}", "ts": self.times[i * 2] - 60, "to": "codex", "trial": "t1",
                         "caller": caller, "lead_session": {"claude": "c1", "codex": "x1"}[caller], "seconds": 9000,
                         "rungs": ["codex:gpt-6.1-sol:high"], "status": "done", "b": 3,
                         "usage": {"input": 2000, "cached": 500, "cache_write": 0, "output": 90}})
        self.p.ledger.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
        (self.p.state / "trial.json").write_text(json.dumps(
            {"id": "t1", "start": self.times[0] - 60, "end": self.now + 86400, "rate": 0.5, "note": "",
             "stopped": None}), encoding="utf-8")

    def summary(self):
        """-> (the printed JSON, reads of each session file, price table parses)."""
        reads = Counter()
        real = {n: getattr(Path, n) for n in ("read_text", "read_bytes")}

        def counted(name):
            def read(path, *a, **k):
                if path.suffix == ".jsonl" and path.name != self.p.ledger.name:
                    reads[path.name] += 1
                return real[name](path, *a, **k)
            return read
        tr = learn.module(self.p, "routing")
        out = io.StringIO()
        with mock.patch.object(Path, "read_text", counted("read_text")), \
                mock.patch.object(Path, "read_bytes", counted("read_bytes")), \
                mock.patch.object(tr, "load_priors", side_effect=tr.load_priors) as priors, \
                contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["stats", "--summary", "--days", "30"]), 0)
        return json.loads(out.getvalue()), reads, priors.call_count

    def test_reads_do_not_grow_with_the_trial_and_the_table_is_parsed_once(self):
        self.ledger(2)
        _, few, priors = self.summary()
        self.assertEqual(priors, 1)
        self.ledger(8)
        out, many, priors = self.summary()
        self.assertEqual(priors, 1)
        self.assertEqual(many, few)
        self.assertEqual(sorted(many), sorted(f.name for f in self.files))
        self.assertLessEqual(max(many.values()), 2)            # the window's read, and one shared by the trial's runs
        # the window's quota reading is the newest sample of the two files
        self.assertEqual([(q["agent"], q["window"], q["ts"], q["used_percent"]) for q in out["quota"]],
                         [("codex", "primary", usage._ts(iso(self.times[-1])), len(self.times))])
        real = trial._lead
        with mock.patch.object(trial, "_lead", lambda *a, **k: real(*a, **{**k, "memo": None})):
            alone, _, _ = self.summary()
        self.assertEqual(out, alone)                           # every printed number, without the shared read

    def test_a_trial_counts_the_same_with_and_without_the_shared_read(self):
        self.ledger(8)
        t = trial.active(self.p)
        shared = trial.samples(self.p, t)
        real = trial._lead
        with mock.patch.object(trial, "_lead", lambda *a, **k: real(*a, **{**k, "memo": None})):
            alone = trial.samples(self.p, t)
        self.assertEqual(shared, alone)
        self.assertEqual(len(shared), 8)
        self.assertEqual({s["agent"] for s in shared if s["lead_tokens"]}, {"claude", "codex"})   # not vacuous

    def test_an_unreadable_file_is_tried_again_not_remembered(self):
        memo: dict = {}
        real = Path.read_bytes

        def denied(path, *a, **k):
            if path.name == "c1.jsonl":
                raise PermissionError(13, "denied")
            return real(path, *a, **k)
        def c1(events):
            return sum(e["session"] == "c1" and e["role"] == "lead" for e in events)
        for _ in range(2):
            skipped: list = []
            with mock.patch.object(Path, "read_bytes", denied):
                without = usage.claude_events(0, set(), skipped=skipped, memo=memo)
            self.assertEqual([Path(f).name for f, _ in skipped], ["c1.jsonl"])
            self.assertEqual(c1(without), 0)
        again = usage.claude_events(0, set(), memo=memo)          # readable again: read now, nothing was kept of it
        self.assertEqual(again, usage.claude_events(0, set()))
        self.assertGreaterEqual(c1(again), len(self.times) - 1)   # m0 counts for whichever of c1, c2 is listed last

    def test_only_lines_that_can_count_are_decoded_and_they_read_as_before(self):
        marks = (b'"token_count"', b'"usage"')
        data = (b'\xef\xbb\xbf{"usage":1}\r\n{"other":"\xe4\xb8\xad"}\r{"usage":2}\n\n{"usage":"a\xe2\x80\xa8b"}\n'
                b'{"x":"\xff","token_count":3}\x0b{"y":1}\n{"usage":4\r\n"token_count"\xc2\x85"usage"\n{"usa')
        f = self.p.state / "lines.jsonl"
        f.write_bytes(data)

        def wanted(lines):
            return [x for x in lines if '"token_count"' in x or '"usage"' in x]
        self.assertEqual(wanted(usage._lines_holding(data, marks)),            # text mode turns \r\n and \r into \n (#2307)
                         wanted(f.read_text(encoding="utf-8", errors="replace").split("\n")))
        self.assertEqual(list(usage._lines_holding(b'{"a":1}\n{"b":2}\n', marks)), [])

    def test_every_event_is_what_the_whole_file_reader_gave(self):
        events, quota = usage.codex_events(0, set())
        want_events, want_quota = [], []
        for f in sorted(self.home_codex.rglob("*.jsonl")):
            folder = rollout_codex.RolloutFolder(f.stem, 0)
            for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
                folder.feed(line)
            usage._add_folded(want_events, want_quota, folder.events, folder.quota, 0, set())
        # two rollouts can hold a quota sample of the same moment; which is read first is up to the file system (#1282)
        key = lambda e: (e["ts"], e.get("session", ""), e.get("window", ""), e.get("used_percent", 0))  # noqa: E731
        self.assertEqual(sorted(events, key=key), sorted(want_events, key=key))
        self.assertEqual(sorted(quota, key=key), sorted(want_quota, key=key))
        self.assertTrue(events and quota)

    def test_every_claude_event_is_what_the_whole_file_reader_gave(self):
        """One line for each thing the reader looks at, so that a field the shared read drops shows."""
        at = [self.times[1] + k for k in range(1, 5)]
        proj = self.home_claude / "projects" / "proj"

        def line(t, uuid, message, **extra):
            return {"type": "assistant", "timestamp": iso(t), "sessionId": "c3", "uuid": uuid, "cwd": "x",
                    "message": message, **extra}
        full = {"input_tokens": 1, "cache_creation_input_tokens": 20, "cache_read_input_tokens": 300,
                "output_tokens": 2, "service_tier": "standard",
                "cache_creation": {"ephemeral_1h_input_tokens": 15, "ephemeral_5m_input_tokens": 5}}
        put(proj / "c3.jsonl", [
            line(at[0], "u1", {"usage": full, "content": "text"}, requestedModel="asked-model"),     # no id, no model
            line(at[1], "u2", {"id": "odd", "model": "m", "usage": {"service_tier": "standard"}}),   # nothing counted
            line(at[2], "u3", {"id": "side", "model": "m", "usage": {"output_tokens": 3}}, isSidechain=True),
            line(at[2], "u4", {"id": "empty", "model": "m", "usage": {}}),
            # a second line without an id, one message over two lines, and a session id that is not the file's name
            line(at[0] + 0.1, "u5", {"model": "m", "usage": {"output_tokens": 4}}),
            line(at[1] + 0.1, "u6", {"id": "twice", "model": "m", "usage": {"output_tokens": 5}}),
            line(at[1] + 0.2, "u7", {"id": "twice", "model": "m", "usage": {"output_tokens": 6}}),
            {**line(at[2] + 0.1, "u8", {"id": "far", "model": "m", "usage": {"output_tokens": 7}}),
             "sessionId": "resumed"}])
        put(proj / "c3" / "subagents" / "workflows" / "wf_1" / "agent-2.jsonl",
            [turn(at[3], "w1", sid="c3", isSidechain=True)])

        def whole(data, marks):
            return data.decode("utf-8", errors="replace").splitlines()
        with mock.patch.object(usage, "_lines_holding", whole):
            want = usage.claude_events(0, set())
        memo: dict = {}
        self.assertEqual(usage.claude_events(0, set()), want)                  # the marked lines only
        self.assertEqual(usage.claude_events(0, set(), memo=memo), want)       # cut down, as it is read
        self.assertEqual(usage.claude_events(0, set(), memo=memo), want)       # from what was kept
        self.assertEqual(len(want), len(self.times) + 2 + 7)     # c1, c2's own, the helper; c3's six and w1
        self.assertIn("resumed", {e["session"] for e in want})
        by = {e["ts"]: e for e in want}
        first, odd, side, flow = (by[usage._ts(iso(t))] for t in at)
        self.assertEqual(first["model"], "asked-model")
        self.assertEqual(first["usage"], usage.usage_dict(fresh=1, write=20, write_1h=15, cached=300, out=2))
        self.assertEqual(odd["usage"], usage.usage_dict())
        self.assertEqual((side["role"], side["usage"]["output_tokens"]), ("builtin", 3))
        self.assertEqual((flow["parent"], flow["workflow"]), ("c3", "wf_1"))
        self.assertNotIn("text", repr(memo))
        self.assertNotIn("cwd", repr(memo))

    def test_a_shared_read_takes_no_quota_samples_so_an_odd_rate_limits_does_not_stop_it(self):
        """Only the trial's shared read. The window's read still raises on such a line, as it did before (#1026)."""
        day = self.home_codex / "sessions" / "2026" / "01" / "01"
        lines = rollout("x3", self.times[0], [self.times[0]], limits="not a table")
        lines += rollout("x3", self.times[0], self.times[6:8])[3:]
        put(day / "rollout-x3.jsonl", lines)
        events, quota = usage.codex_events(self.times[5], set(), memo={})
        self.assertIn("x3", {e["session"] for e in events})
        self.assertEqual(quota, [])                                 # a shared read keeps usage only
