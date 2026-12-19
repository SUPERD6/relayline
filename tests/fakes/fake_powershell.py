"""A fake powershell.exe for tests/test_hello_1358.py: never shows a Windows Hello prompt.

It reads the request the way the real fixed script does (one ASCII line on stdin: base64 of UTF-8 JSON with
mode, nonce, message, wait_s) and answers `ccx-hello <nonce> <word>`. FAKE_PS_ANSWER picks the word, FAKE_PS_HOW the
shape of the answer, FAKE_PS_LOG (a file) records argv and the decoded request."""
from __future__ import annotations

import base64
import json
import os
import sys
import time


def main() -> int:
    raw = sys.stdin.buffer.read()
    try:
        req = json.loads(base64.b64decode(raw.strip(), validate=True).decode("utf-8"))
    except Exception:
        req = None
    log = os.environ.get("FAKE_PS_LOG")
    if log:
        with open(log, "a", encoding="utf-8") as f:
            f.write(json.dumps({"argv": sys.argv[1:], "stdin": raw.decode("ascii", "replace"), "request": req},
                               ensure_ascii=False) + "\n")
    if req is None:
        print("bad request", file=sys.stderr)
        return 3
    how = os.environ.get("FAKE_PS_HOW", "ok")
    word = os.environ.get("FAKE_PS_ANSWER", "Verified")
    nonce = req.get("nonce", "")
    if how == "sleep":
        time.sleep(float(os.environ.get("FAKE_PS_SLEEP", "30")))
    if how == "wrong_nonce":
        nonce = "0" * len(nonce or "x")
    line = f"ccx-hello {nonce} {word}"
    if how == "extra_line":
        print("WARNING: something")
    if how == "garbage":
        line = "Verified"
    if how == "twice":
        print(line)
    print(line)
    if how == "exit1":
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
