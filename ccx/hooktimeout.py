"""L4: a session hook (`ccx mem delta`, `ccx turn`, `ccx lead --hint`) preserves complete hints at its time limit and
exits 0, so a slow disk or a big journal never holds up the lead's start or its turn. The command runs in a worker
thread with its output caught; past the limit the process leaves with os._exit(0) (works the same on Windows,
no signals) and the hub gets one line in ccx/hook-timeouts.jsonl: the command, for which tool, how long it had run, the step it
was in and the parts it left out. A hook that notices by itself that its time is over (hookbudget.check) prints what it
has and gets the same line, with "by_itself" (#2017). `[hooks] timeout_s` sets the limit (0 = no limit); `ccx doctor` shows the recent count.

#971: a step of one of these hooks that failed and was swallowed, or damaged records it skipped, get one line in
ccx/hook-errors.jsonl (`note`): time, command, step, exception type name, count. Never the exception's words, the
record or a path. `ccx doctor` shows the last 7 days."""
from __future__ import annotations

import io
import json
import os
import sys
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from . import hookbudget, oslock
from .hookbudget import Budget, Exhausted, using
from .logfile import loads_line, log_lines, read_log_text

DEFAULT_S = 2.0
LOG_DAYS = 7              # what `ccx doctor` counts; a full error log last written before this starts again
ERROR_LOG_CAP = 1_000_000                       # bytes of hook-errors.jsonl: full, it takes no more lines
_hook: tuple | None = None                      # (command, Paths) while run() runs a hook command, for note()


def hook_name(argv: list[str]) -> str | None:
    """The hook command in this argv, or None for any other command."""
    a = [x for x in argv if x]
    if a[:1] == ["turn"]:
        return "turn"
    if a[:2] == ["mem", "delta"]:
        return "mem delta"
    if a[:1] == ["lead"] and "--hint" in a:
        return "lead --hint"
    return None


def log_file(p):
    return p.state / "hook-timeouts.jsonl"


def error_log(p):
    return p.state / "hook-errors.jsonl"


def limit(p) -> float:
    if (env := os.environ.get("CCX_HOOK_TIMEOUT_S")) is not None:     # tests, and a quick check by hand
        try:
            return float(env)
        except ValueError:
            pass
    try:
        from .config import load_config
        own = float(((load_config(p).get("hooks") or {}).get("timeout_s", DEFAULT_S)))
        # with less than a second a start is over before it said anything, and no wait takes `inf`
        return own if own <= 0 else min(max(1.0, own), 3600.0)
    except Exception:  # noqa: BLE001 — a broken config must not break the hook either
        return DEFAULT_S


def _step(thread: threading.Thread) -> str:
    """Where the worker was when time ran out: its innermost ccx frame (module:function:line)."""
    frame = sys._current_frames().get(thread.ident)
    where = ""
    while frame is not None:
        mod = frame.f_globals.get("__name__", "")
        if mod.startswith("ccx.") and mod != __name__:
            where = f"{mod}:{frame.f_code.co_name}:{frame.f_lineno}"
            break
        frame = frame.f_back
    return where or "?"


def _where(error: BaseException) -> str:
    """The innermost ccx frame `error` passed through (module:function), for a handler that cannot name the step."""
    tb, found = error.__traceback__, "?"
    while tb is not None:
        mod = tb.tb_frame.f_globals.get("__name__", "")
        if isinstance(mod, str) and mod.startswith("ccx.") and mod not in (__name__, hookbudget.__name__):
            name = tb.tb_frame.f_code.co_name
            if name != "<lambda>" or found == "?":          # a lambda says nothing about the step it is in
                found = f"{mod}:{name}"
        tb = tb.tb_next
    return found


def note(error: BaseException | str, step: str = "", n: int = 1, *, prefix: str = "") -> None:
    """One line in hook-errors.jsonl: `step` of the running hook failed, or `n` damaged records were skipped
    (`error`: the exception, or its type name). Does nothing outside a hook command. `step` is written in the code,
    or else `prefix` and the frame it was raised in: the exception's words, a record or a path never go in. Raises
    no Exception."""
    if _hook is None:
        return
    cmd, p = _hook
    try:
        kind = error if isinstance(error, str) else type(error).__name__
        line = json.dumps({"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "cmd": cmd,
                           "step": step or prefix + _where(error), "type": kind, "n": n}) + "\n"
        with oslock.wait_lock(p, name="hook-errors.lock", timeout=0.2):     # unlocked appends lose lines on Windows
            f = error_log(p)
            try:
                st = f.stat()
            except FileNotFoundError:
                st = None
            mode = "a"
            if st is not None and st.st_size >= ERROR_LOG_CAP:
                # a write time in the future (a restored or synced file) keeps it full until the clock gets there
                if time.time() - st.st_mtime <= LOG_DAYS * 86400:
                    return
                mode = "w"                              # every line is older than doctor counts: start again
            with open(f, mode, encoding="utf-8") as out:
                out.write(line)
    except Exception:  # noqa: BLE001 — recording never changes what the hook does; Exhausted still passes
        pass


def say_skipped(what: str, errors: list[str]) -> None:
    """One stderr line per error type for the damaged records of one batch: type names and counts, never content."""
    for name in dict.fromkeys(errors):
        n = errors.count(name)
        said = f"a damaged {what} was" if n == 1 else f"{n} damaged {what}s were"
        print(f"ccx: {said} skipped ({name})", file=sys.stderr)
        note(name, f"damaged {what}", n)


@contextmanager
def recording(name: str, p):
    """note() records under `name` here, without a time limit: `run` adds that. Alone for the start summary's own
    process (#1689), whose failures `ccx doctor` should see as it sees a hook's."""
    global _hook
    before = _hook, hookbudget._note
    _hook, hookbudget._note = (name, p), note
    try:
        yield
    finally:
        _hook, hookbudget._note = before


def busy(step: str, error: BaseException) -> None:
    """#1526: a hook step whose lock was busy (oslock.Busy) is skipped: one stderr line (the lock's own words: which
    lock, how long) and one hook-errors line (`ccx doctor`). The hook goes on with the rest."""
    print(f"ccx: {step} skipped this time ({error})", file=sys.stderr)
    note(error, step)


def run(name: str, fn, p, timeout: float | None = None, *, clock=time.monotonic, as_: str | None = None) -> int:
    """Run fn() (the command) under the hook limit; returns its exit code, or leaves the process after the limit.
    `as_`: the tool whose hook it is, for the log."""
    with recording(name, p):
        return _limited(name, fn, p, timeout, clock, as_)


def _log_timeout(p, name: str, as_: str | None, budget, seconds: float, timeout: float, step: str, by_itself: bool):
    rec = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "cmd": name, "as": as_,
           "elapsed_s": round(seconds, 2), "limit_s": timeout, "step": step, "left_out": budget.left_out(),
           "by_itself": by_itself}
    try:
        log_file(p).parent.mkdir(parents=True, exist_ok=True)
        with open(log_file(p), "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _kept(e: BaseException, budget, out, to) -> bool:
    """A later step of the hook failed (#1555): what it had saved is printed and the hook ends well, as when time runs
    out, since a handoff in it is already marked as shown. False when nothing was saved, or something was printed."""
    if not isinstance(e, (Exception, SystemExit)) or out.getvalue() or not budget.ready:
        return False
    to.write(budget.ready)
    note(e)
    print(f"ccx: a step of this hook failed ({type(e).__name__}); what was ready before it is shown", file=sys.stderr)
    return True


def _limited(name: str, fn, p, timeout: float | None, clock, as_: str | None = None) -> int:
    timeout = limit(p) if timeout is None else timeout
    out, err = io.StringIO(), io.StringIO()
    result: dict = {}
    budget = Budget(timeout, clock)
    if timeout <= 0:                   # no limit; the output is still caught, for `_kept`
        real = sys.stdout
        sys.stdout = out
        try:
            with using(budget):
                rc = fn()
        except (Exception, SystemExit) as e:  # noqa: BLE001 - raised again unless something was saved
            sys.stdout = real
            if _kept(e, budget, out, real):
                return 0
            real.write(out.getvalue())
            raise
        finally:
            sys.stdout = real
        real.write(out.getvalue())
        return rc

    def work():
        try:
            with using(budget):
                result["rc"] = fn()
        except Exhausted as e:
            result["rc"] = 0
            result["exhausted"] = _where(e)
        except BaseException as e:  # noqa: BLE001 — carried back to the main thread
            result["exc"] = e

    real_out, real_err = sys.stdout, sys.stderr
    sys.stdout, sys.stderr = out, err
    t0 = time.monotonic()
    t = threading.Thread(target=work, name="ccx-hook", daemon=True)
    try:
        t.start()
        t.join(timeout)
        ran = time.monotonic() - t0
    except BaseException:
        sys.stdout, sys.stderr = real_out, real_err
        raise
    if t.is_alive():                   # output stays caught: whatever the worker prints now goes nowhere
        real_out.write(budget.take() or out.getvalue())
        real_out.flush()
        _log_timeout(p, name, as_, budget, time.monotonic() - t0, timeout, _step(t), False)
        os._exit(0)                    # the worker may sit in a read; nothing waits for it
    sys.stdout, sys.stderr = real_out, real_err
    if "exc" in result and _kept(result["exc"], budget, out, real_out):
        real_err.write(err.getvalue())
        return 0
    real_out.write(budget.ready if result.get("exhausted") else out.getvalue())
    real_err.write(err.getvalue())
    if "exc" in result:
        raise result["exc"]
    if "exhausted" in result:          # after the output: nothing waits for the log
        real_out.flush()
        _log_timeout(p, name, as_, budget, ran, timeout, result["exhausted"], True)
    return result.get("rc", 0)


def recent(p, days: int = LOG_DAYS) -> list[dict]:
    try:
        lines = log_lines(read_log_text(log_file(p)))
    except OSError:
        return []
    since = datetime.now(timezone.utc) - timedelta(days=days)
    out = []
    for line in lines:
        try:
            rec = loads_line(line)
            if datetime.fromisoformat(rec["at"]) >= since:
                out.append(rec)
        except (ValueError, KeyError, TypeError):
            continue
    return out


def _who(rec: dict) -> str:
    """The command of a line, with the tool whose hook it was where the line says."""
    return _label(rec.get("cmd")) + (f" --as {_label(rec['as'])}" if rec.get("as") else "")


def doctor_row(p, days: int = LOG_DAYS) -> tuple[str, str]:
    recs = recent(p, days)
    lim = limit(p)
    if not recs:
        return "ok", f"none in {days} days (limit {lim:g}s, [hooks] timeout_s)"
    by: dict[str, int] = {}
    for r in recs:
        by[_who(r)] = by.get(_who(r), 0) + 1
    last = recs[-1]
    left, out = "", last.get("left_out")           # a line of an older ccx does not say
    if isinstance(out, list):
        left = "; left out (if they had anything to say): " + ", ".join(map(_label, out[:3])) if out else \
            "; nothing left out"
        left += f", +{len(out) - 3} more" if len(out) > 3 else ""
    return "WARN", (f"{len(recs)} in {days} days (" + ", ".join(f"{k} {v}" for k, v in sorted(by.items()))
                    + f"); last {_who(last)} at {_label(last.get('step'))} after {last.get('elapsed_s')}s{left}. "
                    f"Limit {lim:g}s: `ccx config set hooks.timeout_s N`; log {log_file(p)}")


def _label(v) -> str:
    """A field of a read-back line, fit to print: a damaged file must not break `ccx doctor`."""
    if not isinstance(v, str):
        return "?"
    return " ".join(v.encode("utf-8", "replace").decode("utf-8").split())[:80] or "?"


def recent_errors(p, days: int = LOG_DAYS) -> list[dict]:
    try:
        lines = error_log(p).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    since = datetime.now(timezone.utc) - timedelta(days=days)
    out = []
    for line in lines:
        try:
            rec = json.loads(line)
            if datetime.fromisoformat(rec["at"]) < since:
                continue
        except (ValueError, KeyError, TypeError, RecursionError):
            continue
        n = rec.get("n")
        out.append({"at": _label(rec["at"]), "n": n if type(n) is int and n > 0 else 1,
                    **{k: _label(rec.get(k)) for k in ("cmd", "step", "type")}})
    return out


def errors_row(p, days: int = LOG_DAYS) -> tuple[str, str]:
    """The doctor row for hook-errors.jsonl: "info" (never a failure) when something was recorded, else "ok"."""
    recs = recent_errors(p, days)
    if not recs:
        return "ok", f"none in {days} days"
    cmds: dict[str, int] = {}
    what: dict[tuple[str, str], int] = {}
    for r in recs:
        cmds[r["cmd"]] = cmds.get(r["cmd"], 0) + r["n"]
        key = r["step"], r["type"]
        what[key] = what.get(key, 0) + r["n"]
    top = sorted(what.items(), key=lambda kv: (-kv[1], kv[0]))
    shown = ", ".join(f"{step} {kind} ×{n}" for (step, kind), n in top[:3])
    if len(top) > 3:
        shown += f", +{len(top) - 3} more"
    try:
        full = error_log(p).stat().st_size >= ERROR_LOG_CAP
    except OSError:
        full = False
    return "info", (f"{sum(cmds.values())} in {days} days ("
                    + ", ".join(f"{k} {v}" for k, v in sorted(cmds.items()))
                    + f"): {shown}; last recorded {recs[-1]['at']}. The step or record named was skipped and the hook "
                    "went on (`whole turn`: that turn got nothing from ccx). By hand: `ccx mem delta --as claude "
                    "--peek` (only some steps print a stderr line; a run by hand is counted too). "
                    + ("Log full: counts are a lower bound. " if full else "") + f"Log {error_log(p)}")
