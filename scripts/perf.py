"""How fast and how heavy is ccx itself? One or more checkouts, measured in turn on this machine, side by side.

    python scripts/perf.py now=. before=../old-checkout [--history 30,1000,5000] [--repeat 9] [--json out.json] [--quick | --fast]

No AI is called: the fake CLIs of tests/fakes answer at once, in hubs and projects made in a temporary folder.
To see how much of a difference is chance, give the same commit twice (`a=. b=.`). `--fast` measures the steps and the
page only: for before and after one change.
Every checkout gets the same made-up history and the same commands, and the checkouts take turns within each round, so
a machine that slows down slows all of them. Times are medians; compare only columns of one report, never two reports.
Needs nothing but Python and git. `tiktoken`, when it is installed, counts the tokens (else: an estimate, and it says so);
`strace` (Linux) counts the programs each step starts. What one of them would give is left out without it.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import itertools
import json
import os
import queue
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import uuid
from collections import Counter
from contextlib import suppress
from pathlib import Path

from bench_hook_start import gen, git

FAKES = Path(__file__).resolve().parents[1] / "tests" / "fakes"
TASK = ("Goal: add a --since option to the report command so that only runs after a given day are listed.\n"
        "Done when: `report --since 2026-12-01` lists only later runs, a wrong date gives a one-line error, and both are tested.\n"
        "Do not touch: the ledger format, other commands, files outside src/report and tests.\n")
OFF = ("BENCH_REFRESH", "QUOTA_PROBE", "LOCATE", "START_SUMMARY", "SELF_CHECK", "NET_LOOK", "ALARM", "START_ARCHIVE")
AI_S = 2.0         # how long the fake AI works where several jobs run at the same time

_enc = None


def tokens(text: str) -> int:
    """Loaded when it is first needed: a program started here counts the memory of this one until it is itself."""
    global _enc
    if _enc is None:
        try:
            import tiktoken
            _enc = tiktoken.get_encoding("o200k_base")
        except Exception:               # not installed, or its table cannot be fetched
            _enc = False
    return len(_enc.encode(text, disallowed_special=())) if _enc else round(sum(1 if ord(c) > 0x2E7F else .25 for c in text))


class Used:
    """One finished command: wall and processor milliseconds (it and all it started), peak memory in MB, its answer."""
    def __init__(self, argv, env, cwd, stdin=None):
        with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
            t = time.perf_counter()
            p = subprocess.Popen(argv, env=env, cwd=cwd, stdin=subprocess.PIPE, stdout=out, stderr=err)
            p.stdin.write((stdin or "").encode())
            p.stdin.close()
            self.cpu = self.mb = None
            if hasattr(os, "wait4"):
                _, status, use = os.wait4(p.pid, 0)
                self.code = p.returncode = os.waitstatus_to_exitcode(status)
                self.cpu, self.mb = (use.ru_utime + use.ru_stime) * 1000, use.ru_maxrss / (2**20 if sys.platform == "darwin" else 1024)
            else:
                self.code = p.wait()
            self.ms = (time.perf_counter() - t) * 1000
            out.seek(0), err.seek(0)
            self.out, self.err = out.read().decode(errors="replace"), err.read().decode(errors="replace")


class Place:
    """One checkout with a hub and a project of its own."""
    git = None                                         # --git: the program ccx finds under that name
    under = None                                       # where its folder is made

    def __init__(self, name: str, repo: Path, history: int):
        self.name, self.repo, self.root = name, repo, Path(tempfile.mkdtemp(prefix=f"ccx-perf-{name}-", dir=self.under))
        self.hub, self.home, self.proj = gen(self.root, 0, "base")
        for f, text in {".gitignore": ".ccx/\n", "half.py": "x = 0\n", "test_half.py": "def test_a():\n    import half\n"}.items():
            (self.proj / f).write_text(text, encoding="utf-8", newline="")
        for args in (("config", "user.email", "perf@example.invalid"), ("config", "user.name", "perf"), ("add", "."), ("commit", "-qm", "start")):
            git(*args, cwd=self.proj)
        keep = {k: v for k, v in os.environ.items() if not re.match(r"CCX_|CLAUDE|CODEX|ANTHROPIC|OPENAI|AI_AGENT|DSH_|FAKE_", k) and not k.endswith("_API_KEY")}
        self.log = self.root / "calls.jsonl"
        self.env = keep | {f"CCX_NO_{k}": "1" for k in OFF} | {f"CCX_{k}_BIN": "none" for k in ("GEMINI", "ANTIGRAVITY", "DSH")} | {
            "CCX_HUB": str(self.hub), "HOME": str(self.home), "USERPROFILE": str(self.home), "CCX_CONFIG": str(self.root / "user.toml"),
            "CODEX_HOME": str(self.root / "codex"), "CODEX_SQLITE_HOME": str(self.root / "codex"), "CLAUDE_CONFIG_DIR": str(self.root / "claude"),
            "DSH_HOME": str(self.root / "dsh"), "CCX_AGY_HOME": str(self.root / "agy"), "CCX_AB_RATE": "0", "FAKE_LOG": str(self.log),
            "CCX_CODEX_BIN": str(FAKES / "fake_codex.py"), "CCX_CLAUDE_BIN": str(FAKES / "fake_claude.py")}
        for d in ("codex", "claude", "bin"):
            (self.root / d).mkdir()
        if self.git:
            os.symlink(self.git, self.root / "bin" / "git")
            self.env["PATH"] = f"{self.root / 'bin'}{os.pathsep}{self.env['PATH']}"
        # the yes of a person to AIs changing this made-up project, as tests/agreed gives it
        subprocess.run([sys.executable, "-c", "import sys; sys.path.insert(0, sys.argv[1]); from ccx import firstchange; firstchange.agree(sys.argv[2])",
                        str(repo), str(self.proj)], env=self.env, check=True)
        self.numbers = itertools.count(1)
        self.ccx("--version")                          # bytecode is written
        self.fill(history)

    def fill(self, n):
        """A past of n finished jobs from the last 30 days, in 21 projects, as this checkout itself records them: copies of
        a job that reads and one that writes and the review of that: both accepted, but one in 25 judged wrong, one in 50 not
        judged at all."""
        runs, ledger = self.hub / "ccx" / "runs", self.hub / "ccx" / "ledger.jsonl"
        for job in (self.read, self.write):
            self.ccx("verify", run_id(job()), "--ok", "1")
        rows = [json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines()]
        jobs = [r for r in rows if not r.get("type")]
        files = {r["run_id"]: {f.name: f.read_text(encoding="utf-8") for f in (runs / r["run_id"]).iterdir() if f.is_file()} for r in jobs}
        here, now, past = json.dumps(str(self.proj))[1:-1], time.time(), []
        for g in range(-(-n // len(jobs))):                 # one of each at a time: the review names the job it is of
            ts = now - 7200 - (1 - g * len(jobs) / n) * 30 * 86400
            day, where = time.strftime("%Y%m%d-%H%M%S", time.localtime(ts)), here if g % 21 == 0 else here.removesuffix("main") + f"p{g % 21 - 1}"
            new = {here: where, "--since option": f"--since-{g} option"} | {r["run_id"]: f"{day}-{g * len(jobs) + k:04x}" for k, r in enumerate(jobs)} | {
                r["session_id"]: str(uuid.UUID(int=g * len(jobs) + k + 1)) for k, r in enumerate(jobs)}

            def told(text):
                for was, now_ in new.items():
                    text = text.replace(was, now_)
                return text
            for row in rows:
                if row.get("type") == "verify" and g % 50 == 49:
                    continue
                wrong = {"ok": False} if row.get("type") == "verify" and g % 25 == 12 else {}
                past.append(told(json.dumps(row | wrong | {"ts": ts + (60 if row.get("type") else 0)})))
                if row.get("type"):
                    continue
                folder = runs / new[row["run_id"]]
                folder.mkdir()
                for name, text in files[row["run_id"]].items():
                    if name == "run.json":
                        record = json.loads(text) | {"ts": ts}
                        if g % 50 == 49:
                            record.pop("verdict", None)
                        elif g % 25 == 12 and record.get("verdict"):
                            record["verdict"]["ok"] = False
                        text = json.dumps(record)
                    (folder / name).write_text(told(text), encoding="utf-8", newline="")
                    os.utime(folder / name, (ts, ts))
        ledger.write_text("".join(x + "\n" for x in past) + ledger.read_text(encoding="utf-8"), encoding="utf-8", newline="")

    def argv(self, *args):
        return [sys.executable, "-X", "utf8", str(self.repo / "ccx.py"), *args]

    def ccx(self, *args, code=0, before=(), stdin=None, **env) -> Used:
        u = Used([*before, *self.argv(*args)], self.env | env, self.proj, stdin)
        if u.code != code:
            raise SystemExit(f"{self.name}: ccx {' '.join(args)[:200]} ended with {u.code}, not {code}\n{u.out[-1500:]}\n{u.err[-1500:]}")
        return u

    def task(self):
        self.count = count = next(self.numbers)        # never the same task twice: ccx would not start it again
        return f"{TASK}Piece {count}.\n"

    def read(self, before=(), **env):
        return self.ccx("run", "--from", "claude", "--to", "codex", "--tier", "T1", "--mode", "read", "--new", "--review", "off",
                        "-", stdin=self.task(), before=before, **env)

    def write(self, before=(), **env):
        """A change, its check, and a review by the other vendor."""
        self.ccx_wrote = f"half.py=x = {next(self.numbers)}"
        return self.ccx("run", "--from", "claude", "--to", "codex", "--tier", "T1", "--mode", "write", "--new", "--review", "on", "--reviewer", "claude",
                        "--check", f'"{sys.executable}" -c "import half"', "-", stdin=self.task(), before=before, **{"FAKE_WRITE": self.ccx_wrote} | env)

    def steps(self):
        """What a person or an AI waits for, in the order of a day's work. Each: a name and the command."""
        hook = json.dumps({"session_id": "perf", "cwd": str(self.proj), "prompt": "go on"})
        yield "ccx --version", lambda **k: self.ccx("--version", **k)
        yield "a conversation begins (hook)", lambda **k: self.ccx("mem", "delta", "--as", "claude", stdin=hook, **k)
        yield "the person says something (hook)", lambda **k: self.ccx("turn", "--as", "claude", stdin=hook, **k)
        yield "a job that only reads, sent and back", self.read
        yield "a job that writes, with check and review", self.write
        yield "look at that job", lambda **k: self.ccx("show", self.last(), **k)
        yield "accept it", lambda **k: self.ccx("verify", self.last(), "--ok", "1", **k)
        yield "ccx now", lambda **k: self.ccx("now", "--offline", **k)
        yield "the list of waiting pieces", lambda **k: self.ccx("q", "ls", **k)

    def last(self):
        return max((d for d in (self.hub / "ccx" / "runs").iterdir() if (d / "final.row").exists()), key=lambda d: d.stat().st_mtime).name

    def prompts(self, since=0):
        """What the fake AIs were sent; they are also started to say their version, without a word."""
        return [c for line in self.log.read_text(encoding="utf-8").splitlines() if (c := json.loads(line)).get("prompt")][since:]


# ---- speed, processor, memory ----
def speed(places, repeat):
    seen = {p.name: {} for p in places}
    for n in range(repeat + 1):
        for p in places if n % 2 else places[::-1]:
            for step, run in p.steps():
                u = run()
                if n:                                  # the first round fills the caches
                    seen[p.name].setdefault(step, []).append(u)
    return {name: {step: {"ms": med(u.ms for u in us), "worst_ms": max(u.ms for u in us), "cpu_ms": med(u.cpu for u in us), "mb": med(u.mb for u in us)}
                   for step, us in steps.items()} for name, steps in seen.items()}


def med(values):
    values = [v for v in values if v is not None]
    return round(statistics.median(values), 1) if values else None


def started(p):
    """The programs each step starts, itself not counted: on Windows each one costs far more than on Linux."""
    if not shutil.which("strace"):
        return {}
    out = {}
    for step, run in p.steps():
        trace = p.root / "trace"
        run(before=("strace", "-f", "-qq", "-e", "trace=execve", "-e", "signal=none", "-o", str(trace)))
        ran = re.findall(r'execve\("([^"]+)", \[(.*?)\].*?(?:= 0|<unfinished)', trace.read_text(errors="replace"))[1:]
        names = Counter("git" if Path(f).name.startswith("git") else "fake AI" if "fake_c" in argv else Path(f).name for f, argv in ran)
        out[step] = {"programs": sum(names.values()), "which": dict(names.most_common())}
    return out


# ---- several jobs at the same time, and what waiting costs ----
def together(p, how_many):
    def one(_):
        return p.read(FAKE_STATUS="hang", FAKE_HANG_S=str(AI_S))
    rows = len(rowsof(p))
    t = time.perf_counter()
    with concurrent.futures.ThreadPoolExecutor(how_many) as pool:
        done = list(pool.map(one, range(how_many)))
    wall = (time.perf_counter() - t) * 1000
    kept = [r for r in rowsof(p)[rows:] if r.get("ok")]
    return {"over_ms": round(wall - AI_S * 1000), "slowest_ms": round(max(u.ms for u in done) - AI_S * 1000), "recorded": len(kept)}


def rowsof(p):
    return [r for line in (p.hub / "ccx" / "ledger.jsonl").read_text(encoding="utf-8").splitlines() if (r := json.loads(line)).get("type") in (None, "run")]


def waiting(p, seconds=5):
    """Processor milliseconds ccx itself takes in a minute in which an AI works. Linux only."""
    if not Path("/proc/self/stat").exists():
        return None
    ccx = subprocess.Popen(p.argv("run", "--from", "claude", "--to", "codex", "--tier", "T1", "--mode", "read", "--new", "--review", "off", p.task()),
                           env=p.env | {"FAKE_STATUS": "hang", "FAKE_HANG_S": str(seconds + 3)}, cwd=p.proj, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)

    def used():
        ticks = Path(f"/proc/{ccx.pid}/stat").read_text().rpartition(")")[2].split()[11:15]        # its own and what it waited for
        return sum(map(int, ticks)) * 1000 / os.sysconf("SC_CLK_TCK")
    time.sleep(1.5)                                    # it has started the AI
    was = used()
    time.sleep(seconds)
    took = used() - was
    ccx.wait(timeout=60)
    return round(took * 60 / seconds)


# ---- the page ----
def page(p, repeat):
    t = time.perf_counter()
    ui = subprocess.Popen(p.argv("ui", "--no-open"), env=p.env, cwd=p.proj, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8")
    try:
        said = ""
        while not (found := re.search(r"(http://127\.0\.0\.1:\d+)/#k=(\S+)", said)):
            line = ui.stdout.readline()
            if not line:
                raise SystemExit(f"{p.name}: ccx ui ended: {said}")
            said += line
        up = (time.perf_counter() - t) * 1000
        address, key = found.groups()
        direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))

        def look():
            t = time.perf_counter()
            ask = urllib.request.Request(address + "/api/v1/look", data=json.dumps({"lang": "en", "trial": True, "limit": 40}).encode(),
                                         headers={"X-CCX-Token": key, "Origin": address, "Content-Type": "application/json"})
            with direct.open(ask, timeout=60) as r:
                size = len(r.read())
            return (time.perf_counter() - t) * 1000, size
        first, size = look()
        again = [look()[0] for _ in range(repeat)]
        mb = None
        if (status := Path(f"/proc/{ui.pid}/status")).exists():
            mb = round(int(re.search(r"VmHWM:\s+(\d+)", status.read_text())[1]) / 1024)
        return {"up_ms": round(up), "first_ms": round(first), "again_ms": med(again), "kb": round(size / 1024), "mb": mb}
    finally:
        ui.terminate()
        ui.wait(timeout=20)
        ui.stdout.close()


# ---- the other door: MCP ----
class Mcp:
    def __init__(self, p, entry):
        self.proc = subprocess.Popen([entry["command"], *entry["args"]], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                     env=p.env | entry.get("env", {}) | {"FAKE_WRITE": "half.py=x = 1000"}, cwd=p.proj)
        self.got, self.n = queue.Queue(), 0
        threading.Thread(target=lambda: [self.got.put(json.loads(line)) for line in self.proc.stdout], daemon=True).start()

    def ask(self, method, **params):
        self.n += 1
        self.tell(id=self.n, method=method, params=params)
        while (m := self.got.get(timeout=120)).get("id") != self.n:
            pass
        return m["result"]

    def tell(self, **m):
        self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", **m}).encode() + b"\n")
        self.proc.stdin.flush()

    def call(self, name, **args):
        t = time.perf_counter()
        r = self.ask("tools/call", name=name, arguments=args)
        text = r["content"][0]["text"]
        if r.get("isError"):
            raise SystemExit(f"{name}: {text}")
        return json.loads(text), {"ms": round((time.perf_counter() - t) * 1000), "tokens_in": tokens(json.dumps(args, ensure_ascii=False)), "tokens_out": tokens(text)}


def mcp(p):
    """One job from giving it out to accepting it, the way an AI does it, and how often it has to ask about a long one."""
    by_hand = [sys.executable, "-I", "-S", str(p.repo / "ccx" / "mcp_handoff.py")]
    state = str(p.root / "state")
    for args in (("init", "--project", str(p.proj), "--state", state, "--room", "perf", "--members", "claude", "codex"),
                 ("config", "--state", state, "--room", "perf", "--actor", "claude", "--jobs", "write", "--check", f'tests="{sys.executable}" -c "import half"')):
        u = Used([*by_hand, *args], p.env, p.proj)
    entry = next(iter(json.loads(u.out[u.out.index("{"):u.out.rindex("}") + 1])["mcpServers"].values()))
    t = time.perf_counter()
    c = Mcp(p, entry)
    try:
        hello = c.ask("initialize", protocolVersion="2025-11-25", capabilities={}, clientInfo={"name": "perf", "version": "1"})
        c.tell(method="notifications/initialized")
        tools = c.ask("tools/list")["tools"]
        out = {"connect_ms": round((time.perf_counter() - t) * 1000),
               "always_tokens": tokens(json.dumps(tools, ensure_ascii=False, separators=(",", ":"))) + tokens(hello.get("instructions", ""))}
        job, gave = c.call("ccx_run", task=p.task(), to="codex", reviewer="claude", check="tests", mode="write")
        calls = {"give out": gave}
        while job["state"] == "running":
            job, calls["wait for it"] = c.call("ccx_show", id=job["id"], wait=50)
        if job["state"] != "done":
            raise SystemExit(f"{p.name}: the job over MCP ended as {job}")
        calls["accept"] = c.call("ccx_decide", id=job["id"], decision="accept")[1]
        return out | {"calls": calls, "job_tokens": sum(v["tokens_in"] + v["tokens_out"] for v in calls.values())}
    finally:
        c.proc.stdin.close()
        c.proc.wait(timeout=20)
        c.proc.stdout.close()


# ---- words: what an AI has to read because of ccx ----
def words(p):
    def front(f):
        return f.read_text(encoding="utf-8").split("---")[1]
    skills = sorted((p.repo / "skills").glob("*/SKILL.md"))
    out = {"always: names and descriptions of the skills": sum(tokens(front(f)) for f in skills)}
    for name in ("agent-delegate", "project-manager"):
        out[f"when used: the skill {name}"] = tokens((p.repo / "skills" / name / "SKILL.md").read_text(encoding="utf-8"))
    for step, run in list(p.steps())[1:3]:
        out["each time: " + step] = tokens(run().out)
    begun = len(p.prompts())
    out["the lead: answer to a job that reads"] = tokens(p.read().out)
    asked = p.prompts(begun)[-1]["prompt"]
    out["the AI at work: words of ccx around the task (reads)"] = tokens(asked) - tokens(f"{TASK}Piece {p.count}.\n")
    begun = len(p.prompts())
    out["the lead: answer to a job that writes"] = tokens(p.write().out)
    work, review = (next(c["prompt"] for c in p.prompts(begun) if ("[ccx review" in c["prompt"]) == r) for r in (False, True))
    out["the AI at work: words of ccx around the task (writes)"] = tokens(work) - tokens(f"{TASK}Piece {p.count}.\n")
    out["the reviewer: all it is sent for a change of one line"] = tokens(review)
    # a review that finds something: the fix, and the second review. What of it had been sent before?
    (p.root / "fake-review-count").unlink(missing_ok=True)
    begun = len(p.prompts())
    p.ccx("show", run_id(p.write(FAKE_REVIEW="issues,pass")), "--wait")
    sent, before, again = [c["prompt"] for c in p.prompts(begun)], set(), 0
    for text in sent:
        lines = [line for line in text.splitlines() if line.strip()]
        again += sum(tokens(line) for line in lines if line in before)
        before.update(lines)
    out["a job whose review finds something: times an AI is started"] = len(sent)
    out["a job whose review finds something: all that is sent"] = sum(map(tokens, sent))
    out["a job whose review finds something: of it sent before"] = again
    return out


def run_id(u):
    return json.loads(u.out)["run_id"]


def disk(p):
    """What one job leaves in the hub, in KB as the disk counts it."""
    def size():
        return sum(getattr(s := f.lstat(), "st_blocks", s.st_size // 512) * 512 for f in p.hub.rglob("*"))
    out = {}
    for name, run in (("a job that reads", p.read), ("a job that writes", p.write)):
        was = size()
        for _ in range(3):
            run()
        out[name] = round((size() - was) / 3 / 1024, 1)
    return out


# ---- the report ----
def table(title, rows, names, note=""):
    """rows: [(what, {name: value})]. With two checkouts the last column is the first against the second."""
    two = len(names) == 2
    print(f"\n## {title}\n" + (f"\n{note}\n" if note else ""))
    print("| | " + " | ".join(names) + (" | change |" if two else " |"))
    print("|---|" + "---:|" * (len(names) + two))
    for what, got in rows:
        values = [got.get(n) for n in names]
        shown = [("" if v is None else f"{v:,.0f}" if isinstance(v, (int, float)) else str(v)) for v in values]
        if two:
            a, b = values
            shown.append(f"{(a - b) / b:+.0%}" if b and isinstance(a, (int, float)) and isinstance(b, (int, float)) else "")
        print(f"| {what} | " + " | ".join(shown) + " |")


def away(folder):
    """The folder this made itself; on Windows git's own files in it can be read only, which would keep them there."""
    if os.name == "nt":
        for at, _, files in os.walk(folder):
            for f in files:
                with suppress(OSError):                # gone meanwhile
                    os.chmod(os.path.join(at, f), 0o600)
    shutil.rmtree(folder, ignore_errors=True)
    if os.path.exists(folder):
        print(f"could not delete all of {folder}", file=sys.stderr)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("checkout", nargs="+", help="NAME=FOLDER")
    ap.add_argument("--history", default="30,1000,5000", help="how many finished jobs the hub holds; the speed is measured with each")
    ap.add_argument("--repeat", type=int, default=9)
    ap.add_argument("--git", help="let ccx use this git, not the first on PATH (not on Windows). A shell of Claude Code in the cloud has a wrapper "
                                  "of its own there that takes a tenth of a second a call: give /usr/bin/git")
    ap.add_argument("--json", help="also write all numbers here")
    ap.add_argument("--quick", action="store_true", help="3 rounds with 30 jobs: does it work, and roughly how much")
    ap.add_argument("--fast", action="store_true", help="only how long the steps and the page take")
    a = ap.parse_args()
    if a.quick:
        a.history, a.repeat = "30", 3
    # no git setting of this shell or person counts: GIT_DIR, say, would have the made-up project written somewhere else
    for k in [k for k in os.environ if k.startswith("GIT_")]:
        del os.environ[k]
    os.environ |= {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
    Place.git = a.git and str(Path(a.git).resolve())
    repos = {n: Path(f).resolve() for n, f in (x.split("=", 1) for x in a.checkout)}
    names, sizes, got = list(repos), [int(x) for x in a.history.split(",")], {}
    commit = {n: subprocess.run(["git", "describe", "--always", "--dirty"], cwd=f, capture_output=True, text=True, encoding="utf-8", errors="replace").stdout.strip() or "unknown" for n, f in repos.items()}
    print(f"# ccx measured: {', '.join(f'{n} = {c}' for n, c in commit.items())}\n\n{time.strftime('%Y-%m-%d %H:%M')}, {sys.platform}, Python {sys.version.split()[0]}, "
          f"{os.cpu_count()} processors, {a.repeat} rounds, fake AIs")
    for size in sizes:
        Place.under = tempfile.mkdtemp(prefix="ccx-perf-")
        try:
            places = [Place(n, f, size) for n, f in repos.items()]
            here = got[size] = {"speed": speed(places, a.repeat), "page": {p.name: page(p, a.repeat) for p in places}}
            steps = list(here["speed"][names[0]])
            table(f"Milliseconds, {size} finished jobs in the hub", [(s, {n: here["speed"][n][s]["ms"] for n in names}) for s in steps], names,
                  "Starting the fake AIs is in it: one for a job that reads, two for one that writes.")
            table(f"The page, {size} finished jobs", [(what, {n: here["page"][n][k] for n in names}) for what, k in (
                ("ccx ui until it answers, ms", "up_ms"), ("first list, ms", "first_ms"), ("the list again, ms", "again_ms"), ("its list, KB", "kb"), ("memory at most, MB", "mb"))], names)
            if size == sizes[0] and not a.fast:
                for what, k in (("Processor time, ms", "cpu_ms"), ("Memory at most, MB (the largest single program)", "mb"), ("The slowest round, ms", "worst_ms")):
                    table(what, [(s, {n: here["speed"][n][s][k] for n in names}) for s in steps], names)
                here |= {"started": {p.name: started(p) for p in places}, "words": {p.name: words(p) for p in places}, "mcp": {p.name: mcp(p) for p in places},
                         "disk": {p.name: disk(p) for p in places}, "waiting": {p.name: waiting(p) for p in places},
                         "together": {p.name: {k: together(p, k) for k in (1, 4, 8)} for p in places}}
                if here["started"][names[0]]:
                    table("Programs started", [(s, {n: here["started"][n][s]["programs"] for n in names}) for s in steps], names)
                table("Jobs at the same time: ms on top of the AI's own time", [(f"{k}", {n: here["together"][n][k]["over_ms"] for n in names}) for k in (1, 4, 8)] + [
                    (f"{k}: in the ledger afterwards", {n: here["together"][n][k]["recorded"] for n in names}) for k in (4, 8)], names)
                table("Words, in tokens" + ("" if _enc else " (estimated: 4 letters or 1 Chinese character each)"), [(w, {n: here["words"][n].get(w) for n in names}) for w in here["words"][names[0]]], names)
                table("Over MCP", [(what, {n: read(here["mcp"][n]) for n in names}) for what, read in (
                    ("connect, ms", lambda m: m.get("connect_ms")), ("always there, tokens", lambda m: m.get("always_tokens")),
                    ("one job from giving it out to accepting it, tokens", lambda m: m.get("job_tokens")), ("calls for it", lambda m: len(m.get("calls", ())) or None),
                    *((f"{c}, ms", lambda m, c=c: m.get("calls", {}).get(c, {}).get("ms")) for c in ("give out", "accept")))], names)
                table("The rest", [(f"disk, KB: {w}", {n: here["disk"][n][w] for n in names}) for w in here["disk"][names[0]]] + [
                    ("processor ms a minute while an AI works", here["waiting"])], names)
        finally:
            away(Place.under)
        sys.stdout.flush()
        if a.json:
            Path(a.json).write_text(json.dumps({"commits": commit, "python": sys.version, "by_history": got}, indent=1), encoding="utf-8", newline="")


if __name__ == "__main__":
    main()
