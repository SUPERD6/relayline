"""What each piece of a queue answers, try by try (tests/test_nod.py): FAKE_LIST names a JSON file {word: [answer, ...]}. A
prompt that has the word takes the next answer of its list, the last one again and again; a file beside the plan counts.
A message without a word belongs to the piece its conversation began with.
An answer is the fields of the receipt it changes, or "late" (seconds before all else), "hang" (seconds), "beside" ([word, n]: until that piece was asked n times), "write" ({path: text}), "then" (the same, after the hang), "leave" (a program
it starts and leaves behind, for so many seconds), "apart" ([file, path]: one in a session of its own that writes to path once the file is there), "quota" (the limit is back in so many seconds; null: it does not say when), "vanish": the program ends without an answer."""
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path


def answer(prompt: str, sid: str, resuming: bool) -> dict | None:
    plan = os.environ.get("FAKE_LIST")
    if not plan or "[ccx review" in prompt:
        return None
    every = json.loads(Path(plan).read_text(encoding="utf-8"))
    for word, answers in every.items():
        calls = Path(f"{plan}.{re.sub('[^A-Za-z0-9]', '', word)}")
        if word not in prompt and not (resuming and not any(w in prompt for w in every) and calls.exists() and sid in calls.read_text(encoding="utf-8")):
            continue
        # Start before publishing the call. On Windows 3.11 monotonic_ns can miss an entire short answer.
        start_ns = time.perf_counter_ns()
        with open(calls, "a", encoding="utf-8") as f:
            f.write(json.dumps({"sid": sid, "resuming": resuming, "prompt": prompt}) + "\n")
        n = len(Path(f.name).read_text(encoding="utf-8").splitlines()) - 1
        got = dict(answers[min(n, len(answers) - 1)])
        time.sleep(got.pop("late", 0))
        for path, text in got.pop("write", {}).items():
            Path(path).write_text(text, encoding="utf-8", newline="")
        if "leave" in got:
            subprocess.Popen([sys.executable, "-c", f"import time; time.sleep({got.pop('leave')})"], stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if "apart" in got:
            go, path = got.pop("apart")
            subprocess.Popen([sys.executable, "-c", "import pathlib, sys, time\nfor _ in range(1500):\n if pathlib.Path(sys.argv[1]).exists() or not pathlib.Path(sys.argv[1]).parent.exists(): break\n"
                              " time.sleep(0.2)\npathlib.Path(sys.argv[2]).write_text('late = 1\\n')", go, path],
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        time.sleep(got.pop("hang", 0))
        beside = got.pop("beside", None)
        if beside:
            other, times = beside
            seen, end = Path(f"{plan}.{re.sub('[^A-Za-z0-9]', '', other)}"), time.monotonic() + 60
            while not seen.exists() or len(seen.read_text(encoding="utf-8").splitlines()) < times:
                if time.monotonic() > end:
                    sys.exit(f"{other} was not asked {times} times within a minute")
                time.sleep(0.05)
        for path, text in got.pop("then", {}).items():
            Path(path).write_text(text, encoding="utf-8", newline="")
        if got.pop("vanish", False):
            sys.exit(1)
        if "quota" in got:
            back = {"resetsAt": int(time.time() + got["quota"])} if got["quota"] else {}
            print(json.dumps({"type": "rate_limit_event", "session_id": sid, "rate_limit_info": {"status": "rejected", **back}}))
            print(json.dumps({"type": "result", "subtype": "error", "is_error": True, "session_id": sid, "result":
                              "Claude usage limit reached.", "usage": {"input_tokens": 5, "output_tokens": 0}, "total_cost_usd": 0.0}))
            sys.exit(1)
        if beside:
            end_ns = time.perf_counter_ns()
            from fake_receipt import receipt
            row = {"start_ns": start_ns, "end_ns": end_ns, "call": n + 1, "dispatch_id": receipt(prompt).get("dispatch_id")}
            Path(f"{calls}.interval").write_text(json.dumps(row), encoding="utf-8")
        return got
    return None
