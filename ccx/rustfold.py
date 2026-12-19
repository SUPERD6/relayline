"""Optional ccx-rollouts fold v1 reader. Only an ordered, validated prefix is usable."""
from __future__ import annotations

import contextlib
import json
import math
import os
import queue
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Iterator

from . import config, winproc, zstdlines

SHIPPED = Path(__file__).resolve().parent / "_bin" / ("ccx-rollouts.exe" if os.name == "nt" else "ccx-rollouts")
TOTAL_S = zstdlines.Limits().total_s
_MAX_ROW = (8 << 20) + 4096          # Rust caps the two arrays together at 8 MiB
_IDENTIFIER = re.compile(r"[A-Za-z0-9_.:?-]{0,256}")


def _reader() -> tuple[bool, Path | None]:
    try:
        opts = config.load_config().get("usage")
        if not isinstance(opts, dict) or opts.get("rust_reader") != "on":
            return False, None
        raw = opts.get("rust_reader_path", "")
        if not isinstance(raw, str) or config.has_control_chars(raw):
            return True, None
        path = Path(raw) if raw else SHIPPED
        if (path.is_absolute() and (os.name != "nt" or path.suffix.lower() == ".exe")
                and path.is_file() and os.access(path, os.X_OK)):
            return True, path
        return True, None
    except (OSError, ValueError, RuntimeError):
        return False, None


def program() -> list[str] | None:
    """Configured argv only. rolloutcache also requires an available fallback decoder."""
    _, path = _reader()
    return [str(path)] if path else None


def describe() -> str:
    enabled, path = _reader()
    return "Rust reader " + ("off" if not enabled else "on, found" if path else "on, unavailable")


def _unique(pairs: list) -> dict:
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("duplicate field")
    return data


def _finite(s: str) -> float:
    x = float(s)
    if not math.isfinite(x):
        raise ValueError("non-finite number")
    return x


def _row(data: bytes) -> dict:
    if not data.endswith(b"\n") or len(data) > _MAX_ROW:
        raise ValueError("incomplete or oversized row")
    row = json.loads(data.decode("utf-8"), object_pairs_hook=_unique, parse_float=_finite, parse_constant=_finite)
    if not isinstance(row, dict):
        raise ValueError("expected an object")
    return row


def _record(row: dict, index: int) -> dict | None:
    from .rolloutcache import _well_formed

    if type(row.get("i")) is not int or row.pop("i") != index:
        raise ValueError("out of order")
    status, why = row["status"], row["why"]
    if status == "defer":
        if (not isinstance(why, str) or not re.fullmatch("[a-z_]{1,64}", why)
                or set(row) - {"status", "why", "events", "quota"}
                or row.get("events", []) != [] or row.get("quota", []) != []):
            raise ValueError("invalid defer")
        return None
    if set(row) != {"status", "why", "events", "quota"} or status != "ok" or why != "":
        raise ValueError("invalid status or fields")
    events, quota = row["events"], row["quota"]
    if (not isinstance(events, list) or not isinstance(quota, list)
            or not all(isinstance(x, list) for group in (events, quota) for x in group)
            or not _well_formed(row)
            or any(not e[1] or not e[3] or any(s is not None and not _IDENTIFIER.fullmatch(s) for s in e[1:4])
                   for e in events)
            or any(type(e[0]) is not float or any(type(n) is not int or n < 0 for n in e[4:]) for e in events)
            or any(type(q[0]) is not float or q[1] not in ("primary", "secondary") or q[3] is None for q in quota)):
        raise ValueError("invalid usage rows")
    return row


def read(argv: list[str], files: list[Path]) -> Iterator[dict | None]:
    """One record or None (defer) per valid row. EOF, timeout or any violation ends the prefix."""
    from . import runners

    if not argv or not Path(argv[0]).is_absolute():
        return
    limits = zstdlines.Limits()
    request = json.dumps({"v": 1, "files": [str(p) for p in files], "max_line": limits.max_line,
                          "file_timeout_ms": int(limits.file_s * 1000), "out_limit": limits.out_bytes}).encode("ascii")
    deadline = time.monotonic() + TOTAL_S
    try:
        proc = subprocess.Popen([*argv, "fold"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, cwd=Path(argv[0]).parent, **winproc.BACKGROUND)
    except (OSError, ValueError):
        return
    # Windows can also track descendants after the helper exits. A parent
    # that vanishes while a descendant holds stdout must not strand a reader.
    job = runners._tree_job_new()[0] if os.name == "nt" else None
    if job and runners._tree_job_add(job, proc.pid):
        runners._tree_job_close(job)
        job = None
    stop = threading.Event()
    lines: queue.Queue[bytes] = queue.Queue(maxsize=1)

    def end_tree() -> None:
        if job:
            runners._tree_job_end(job)
        if proc.returncode is None:          # not reaped: the pid, and on POSIX its group, are still ours even if it exited
            runners.kill_tree(proc.pid)
            with contextlib.suppress(OSError):
                proc.kill()

    def put(line: bytes) -> None:
        while not stop.is_set():
            try:
                lines.put(line, timeout=0.2)
                return
            except queue.Full:
                pass

    def exchange() -> None:
        # Even a helper that never reads a large request is subject to the deadline.
        try:
            with proc.stdin:
                proc.stdin.write(request)
            while not stop.is_set():
                line = proc.stdout.readline(_MAX_ROW + 1)
                if not line:
                    break
                put(line)
                if not line.endswith(b"\n"):
                    break
        except (OSError, ValueError):
            pass
        finally:
            put(b"")

    def get() -> dict:
        while (left := deadline - time.monotonic()) > 0:
            try:
                return _row(lines.get(timeout=min(1.0, left)))
            except queue.Empty:
                pass
        raise TimeoutError

    worker = threading.Thread(target=exchange, daemon=True)
    # The generator may be paused while the caller caches or retries another file.
    watchdog = threading.Timer(max(0, deadline - time.monotonic()), end_tree)
    watchdog.daemon = True
    try:
        watchdog.start()
        worker.start()
        hello = get()
        if (set(hello) != {"hello", "version", "protocol"} or hello["hello"] != "ccx-rollouts"
                or type(hello["protocol"]) is not int or hello["protocol"] != 1
                or not isinstance(hello["version"], str) or not hello["version"]):
            return
        for i in range(len(files)):
            yield _record(get(), i)
        end = get()
        # POSIX: not reaped here, so that end_tree can still end the group (a child left behind); Windows has the job
        if os.name == "nt" and type(end.get("done")) is int and end == {"done": len(files)}:
            proc.wait(timeout=max(0, min(2, deadline - time.monotonic())))
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.TimeoutExpired):
        return
    finally:
        stop.set()
        watchdog.cancel()
        if watchdog.ident is not None:
            watchdog.join()
        end_tree()
        if job:
            runners._tree_job_close(job)
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(timeout=5)
        if worker.ident is not None:
            worker.join(timeout=2)
        if not worker.is_alive():
            for stream in (proc.stdin, proc.stdout):
                with contextlib.suppress(OSError):
                    stream.close()
