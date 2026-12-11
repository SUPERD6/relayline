"""A stand-in for `node -e SCRIPT` that speaks the protocol of ccx/zstdlines.py (#904), without decoding anything.

It reads the one request line from stdin. Each requested file is a small JSON "script" (the test writes it) saying
what to play for that file:
  lines     the lines to send as data (each gets its newline); chunks: list of line counts per @@data block
  end       the text after `@@end <i> `; default `ok <n> <n> 0` for n lines
  seq       send this sequence number instead of the real one
  claim_delta  announce this many bytes more than the data has, then exit 1 (a block header that lies)
  nozstd    say @@nozstd now (after the earlier files) and exit 3
  garble    send a line that is not protocol, after the data
  die       exit with code 1 after the data, no @@end (only the first time when `once` names a marker file)
  hang      sleep until killed after the data
Env: FAKE_NODE_LOG appends one JSON line per start (pid, files, the -e script, whether NODE_OPTIONS was set, the
request); FAKE_NODE_MODE = nozstd (print @@nozstd, exit 3) | silent (exit at once, no output, stdin unread).
Never a real Node."""
import json
import os
import sys
import time
from pathlib import Path

out = sys.stdout.buffer
mode = os.environ.get("FAKE_NODE_MODE", "")
if os.environ.get("FAKE_NODE_LOG"):                  # one line per process start, whatever mode it is in
    with open(os.environ["FAKE_NODE_LOG"] + ".started", "a", encoding="utf-8", newline="") as f:
        f.write(str(os.getpid()) + "\n")
if mode == "silent":
    sys.exit(0)
if mode == "nozstd":
    out.write(b"@@nozstd selfcheck\n")
    out.flush()
    sys.exit(3)

req = json.loads(sys.stdin.buffer.readline())
if os.environ.get("FAKE_NODE_LOG"):
    with open(os.environ["FAKE_NODE_LOG"], "a", encoding="utf-8", newline="") as f:
        f.write(json.dumps({"pid": os.getpid(), "files": [Path(x).name for x in req["files"]],
                            "script": sys.argv[2] if len(sys.argv) > 2 and sys.argv[1] == "-e" else None,
                            "node_options": "NODE_OPTIONS" in os.environ, "req": req}) + "\n")
out.write(b"@@hello\n")
out.flush()
for i, name in enumerate(req["files"]):
    spec = json.loads(Path(name).read_text(encoding="utf-8"))
    lines = [x.encode("utf-8") + b"\n" for x in spec.get("lines", [])]
    sizes = spec.get("chunks") or [len(lines)]
    seq = spec.get("seq", i)
    pos = 0
    for n in sizes:
        body = b"".join(lines[pos:pos + n])
        pos += n
        if body:
            out.write(b"@@data %d %d\n" % (seq, len(body) + spec.get("claim_delta", 0)) + body)
    out.flush()
    if spec.get("claim_delta") or spec.get("nozstd"):
        out.write(b"@@nozstd\n" if spec.get("nozstd") else b"")
        out.flush()
        sys.exit(3 if spec.get("nozstd") else 1)
    if spec.get("garble"):
        out.write(b"this is not the protocol\n")
        out.flush()
    if spec.get("die"):
        marker = spec.get("once")
        if not marker or not Path(marker).exists():
            if marker:
                Path(marker).write_text("died", encoding="utf-8")
            sys.exit(1)
    if spec.get("hang"):
        time.sleep(600)
    end = spec.get("end") or f"ok {len(lines)} {len(lines)} 0"
    out.write(b"@@end %d %s\n" % (seq, end.encode("ascii")))
    out.flush()
