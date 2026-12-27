"""Run the same small task through each way ccx can drive an agent (its own headless flags, and ACP: [acp] agents in
tiers.toml, docs/acp.md) and put the numbers side by side, so the way is chosen by what it does on your machine.

  python scripts/compare_ways.py --yes                     Antigravity, account's own model, once per way
  python scripts/compare_ways.py --yes --only stop         only the part that cuts a run off
  python scripts/compare_ways.py --yes --runs 3 --json

It starts the real CLI on your account and spends quota: per way and per run one small task, and one longer task that is
stopped after a few seconds. Without --yes it says so and starts nothing. It works in empty temporary folders, changes
no setting and writes nothing to the hub, so these runs are not in ccx's own accounting. security.allowed_models holds.

Per way: did it finish and is the file right; seconds in all and until the session was open; tokens in (fresh and
cached) and out, as the CLI reports them: ccx sends both ways the same text, so what differs is what the way itself
carries; and after a stop: seconds until ccx had control back, and which of the run's processes were still there."""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ccx import allowlist, delegate, runners                                # noqa: E402
from ccx.agents import acp, command_name, get, own_model                                    # noqa: E402
from ccx.config import load_config                                          # noqa: E402

TEXT = "ok"
WAYS = ("headless", "acp")
LONGER = "Write a story of 3000 words into story.txt in the current folder, then read it and correct it twice."
STOP_AFTER_S = 3.0             # a run is stopped this long after its session opened
SETTLE_S = 5.0                 # how long its processes get to be gone


def family(pid: int) -> dict[int, str | None]:
    """{pid: start} of the run's process and everything below it (its process group; on Windows by parent, and only what
    began after that parent did: a process goes on naming one that has ended, whose number another can have by now)."""
    if os.name != "nt":
        pids = [pid, *runners.group_left(pid)]
    else:
        table, pids, began = runners._win_table() or {}, [pid], {pid: runners._win_start_int(pid)}
        for p in pids:
            for c, (parent, _) in table.items():
                if parent == p and c not in began and began[p] is not None:
                    began[c] = runners._win_start_int(c)
                    if began[c] is not None and began[c] >= began[p]:
                        pids.append(c)
    return {p: runners.proc_start(p) for p in pids}


def still_there(procs: dict[int, str | None]) -> list[int]:
    return [p for p, start in procs.items()
            if runners.pid_alive(p) and runners.same_process(p, start) and not runners.unreaped(p)]


def cleared(folder: tempfile.TemporaryDirectory) -> bool:
    """Remove the run's folder. On Windows a process that was just ended holds the folder it worked in a moment longer
    than its number shows it running, so a refusal is tried again until SETTLE_S is over."""
    until = time.monotonic() + SETTLE_S
    while True:
        folder.cleanup()
        if (gone := not os.path.exists(folder.name)) or time.monotonic() > until:
            return gone
        time.sleep(0.1)


def one(agent: str, way: str, model: str, effort: str, cfg: dict, stop: bool, timeout: int) -> dict:
    name = f"{command_name(agent)}.txt"
    task = LONGER if stop else f"Create a file {name} in the current folder that holds exactly this text: {TEXT}\n" \
                               "Do nothing else."
    folder, row = tempfile.TemporaryDirectory(prefix="ccx-compare-", ignore_cleanup_errors=True), {}
    try:
        work, state = Path(folder.name, "work"), Path(folder.name, "state")
        work.mkdir()
        state.mkdir()
        flag, pids, procs, pressed = state / "stop", [], {}, []
        with mock.patch.object(acp, "enabled", return_value=way == "acp"):
            inv = runners.BUILDERS[agent](model=model, effort=effort, perm=list(cfg["permissions"][agent]["write"]),
                                          cwd=work, prompt=task, run_dir=state)
        env = delegate._child_env(agent, "", cfg=cfg, agent=agent, argv=inv.argv)
        t0, opened = time.monotonic(), []

        def press():
            procs.update(family(pids[0]))
            pressed.append(time.monotonic())
            flag.write_text("", encoding="utf-8")

        def on_session(_sid):
            opened.append(time.monotonic() - t0)
            if stop:
                threading.Timer(STOP_AFTER_S, press).start()
        oc = runners.execute(agent, inv, timeout, env, on_session=on_session, on_start=pids.append,
                             stop_file=flag if stop else None)[0]
        end = time.monotonic()
        row |= {"way": way, "kind": oc.kind, "error": oc.error, "seconds": round(end - t0, 1),
                "session_open_s": round(opened[0], 1) if opened else None, "sent_chars": len(inv.stdin)}
        if stop:
            # one look is not enough to call a process left: one reaped in the middle of a look seems to be running
            while (left := still_there(procs)) and time.monotonic() - end < SETTLE_S:
                time.sleep(0.1)
            row |= {"stopped": oc.kind == "user_stopped", "processes": len(procs), "left": left,
                    "back_after_s": round(end - pressed[0], 1) if pressed else None}
        else:
            made = work / name
            row |= {"ok": oc.ok, "refused": oc.permission_denials or 0, "tokens": oc.usage,
                    "file_right": made.is_file() and made.read_text(encoding="utf-8", errors="replace").strip() == TEXT}
    finally:
        if not cleared(folder):
            row["folder_left"] = folder.name
            print(f"could not remove {folder.name}: something still uses it", file=sys.stderr)
    return row


def table(rows: list[dict]) -> str:
    def mid(way, key):
        got = [key(r) for r in rows if r["way"] == way and key(r) is not None]
        return f"{statistics.median(got):g}" if got else "-"

    def count(way, key, among):
        mine = [r for r in rows if r["way"] == way and among in r]
        return f"{sum(bool(key(r)) for r in mine)}/{len(mine)}" if mine else "-"

    def tokens(k):
        return lambda r: r["tokens"].get(k) if r.get("ok") else None
    lines = [("finished, file right", lambda w: count(w, lambda r: r["ok"] and r["file_right"], "ok")),
             ("seconds in all", lambda w: mid(w, lambda r: r["seconds"] if r.get("ok") else None)),
             ("seconds until the session was open", lambda w: mid(w, lambda r: r["session_open_s"])),
             ("characters ccx sent", lambda w: mid(w, lambda r: r["sent_chars"] if "ok" in r else None)),
             ("tokens in, fresh", lambda w: mid(w, tokens("input_tokens"))),
             ("tokens in, cached", lambda w: mid(w, tokens("cached_input_tokens"))),
             ("tokens out", lambda w: mid(w, tokens("output_tokens"))),
             ("requests refused", lambda w: mid(w, lambda r: r.get("refused"))),
             ("stopped, nothing left running", lambda w: count(w, lambda r: r["stopped"] and not r["left"], "stopped")),
             ("seconds from stop to control back", lambda w: mid(w, lambda r: r.get("back_after_s")))]
    out = [f"{'(median of the runs)':<36}" + "".join(f"{w:>12}" for w in WAYS)]
    out += [f"{label:<36}" + "".join(f"{f(w):>12}" for w in WAYS) for label, f in lines]
    out += [f"{r['way']}: {r['kind']}: {r['error']}" for r in rows if not r.get("ok") and not r.get("stopped")]
    out += [f"{r['way']}: still running after the stop: {r['left']}" for r in rows if r.get("left")]
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--to", default="antigravity", help="the agent (one that can be driven both ways)")
    ap.add_argument("--model", help="default: the account's own model")
    ap.add_argument("--effort", default="default")
    ap.add_argument("--runs", type=int, default=1)
    ap.add_argument("--only", choices=("task", "stop"))
    ap.add_argument("--timeout", type=int, default=300, help="seconds per run")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--yes", action="store_true", help="start the real CLI and spend quota")
    a = ap.parse_args(argv)
    adapter = get(a.to)
    if adapter is None or not adapter.over_acp:
        ap.error(f"{a.to} has only one way")
    if a.runs < 1:
        ap.error("--runs must be at least 1")
    model = a.model or (own_model(a.to) or {}).get("model") or ap.error(f"{a.to} needs --model")
    parts = [a.only] if a.only else ["task", "stop"]
    if not a.yes:
        print(f"This would start {a.to} {len(WAYS) * a.runs * len(parts)} times on your account ({', '.join(parts)}; "
              f"model: {model}) and spend quota. Nothing was started; add --yes to do it.")
        return 2
    cfg = load_config()
    allow = allowlist.predicate(cfg)
    if allow is not None and not allow(a.to, model):
        print(f"{a.to}:{model} is not in security.allowed_models; nothing was started.")
        return 3
    hand = allowlist.handwritten(cfg, a.to, [(f"[permissions].{a.to}.write", cfg["permissions"][a.to]["write"])],
                                 adapter.model_args)
    if not hand["allowed"]:
        print(hand["why"])
        return 3
    # the two ways take turns, so a slow minute at the vendor does not land on one of them
    rows = [one(a.to, way, model, a.effort, cfg, part == "stop", a.timeout)
            for _ in range(a.runs) for part in parts for way in WAYS]
    print(json.dumps(rows, indent=2, ensure_ascii=False) if a.json else table(rows))
    return 0 if all(r.get("ok") and r["file_right"] or r.get("stopped") and not r["left"] for r in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
