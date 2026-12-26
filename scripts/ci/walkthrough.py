"""Newcomer walkthrough for CI (issue #621): install relayline from a built wheel the way a new user does, with fake
agent CLIs only, and get the first receipt. Standard library only; runs the same on a laptop.

Steps (each timed): venv -> build wheel -> install wheel (not editable) -> fake CLIs on PATH -> `ccx setup` (preview,
then the default path, no terminal) -> `ccx doctor` -> a tiny git repo -> the README's first-screen `ccx run ... --check`
-> receipt and ledger row -> `ccx show`.

What it proves: the package installs and the first run works on this OS with stand-in CLIs. What it does not: real
claude/codex logins, quota or model behaviour (the human walkthrough is #555).

It reuses the isolation of scripts/walkthrough.py (allowlisted environment, temporary HOME/hub, private PATH) and
never calls a real agent CLI. A step known to fail for a product reason is listed in KNOWN with its issue: it is
reported as "Known issue", visibly, instead of being worked around.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve()
ROOT = HERE.parents[2]
_spec = importlib.util.spec_from_file_location("ccx_walkthrough_base", ROOT / "scripts" / "walkthrough.py")
base_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(base_mod)

# step name -> "#issue": the product problem behind a failure. Empty: nothing known fails.
KNOWN: dict[str, str] = {}

AGENT_TOOLS = ("claude", "codex", "dsh", "gemini")


def readme_first_command(readme: Path) -> list[str]:
    """The `ccx run ...` line of README's Quick start, as an argv without the leading `ccx`. Failing to find it is a
    failure of this script: the walkthrough must follow what the README tells a newcomer."""
    text = readme.read_text(encoding="utf-8")
    if "## Quick start" not in text:
        raise SystemExit("README has no '## Quick start' section")
    found = re.search(r"```bash\n(.*?)```", text.split("## Quick start", 1)[1], re.S)
    if not found:
        raise SystemExit("README's Quick start has no bash block")
    block = found.group(1)
    for line in block.splitlines():
        if line.startswith("ccx run "):
            argv = shlex.split(line)
            if "--check" not in argv:
                raise SystemExit("README's first `ccx run` has no --check; update this walkthrough with it")
            return argv[1:]
    raise SystemExit("README's Quick start has no `ccx run` line")


class Walk:
    def __init__(self, base: Path, wheelhouse: Path | None, allow_download: bool):
        self.base, self.wheelhouse, self.allow_download = base, wheelhouse, allow_download
        self.env = base_mod.environment(base)
        self.python = base / "venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        self.records: list[dict] = []
        self.work = base / "work"

    # ---- one timed step
    def record(self, name: str, ok: bool, seconds: float, detail: str = "", rc: int | None = None) -> dict:
        verdict = "Pass" if ok else ("Known issue" if name in KNOWN else "Fail")
        row = {"step": name, "verdict": verdict, "seconds": round(seconds, 1), "exit_code": rc, "detail": detail}
        if verdict == "Known issue":
            row["issue"] = KNOWN[name]
        self.records.append(row)
        extra = f" ({KNOWN[name]})" if verdict == "Known issue" else ""
        print(f"[{row['seconds']:6.1f}s] {name}: {verdict}{extra}{' - ' + detail if detail else ''}", flush=True)
        return row

    def run(self, name: str, argv: list[str], *, cwd: Path | None = None, expect=None, accepts=(0,)):
        """Run argv in the isolated environment. `expect(stdout, stderr)` returns an error string or ''."""
        t0 = time.perf_counter()
        try:
            proc = subprocess.run(argv, cwd=cwd or self.work, env=self.env, input="", capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", timeout=300)
            rc, out, err = proc.returncode, proc.stdout, proc.stderr
        except (OSError, subprocess.TimeoutExpired) as exc:
            def text(x):
                return x.decode("utf-8", "replace") if isinstance(x, bytes) else (x or "")
            rc, out, err = None, text(getattr(exc, "stdout", None)), \
                f"{type(exc).__name__}: {exc}\n" + text(getattr(exc, "stderr", None))
        seconds = time.perf_counter() - t0
        base_mod.write(self.base / "logs" / (name + ".stdout.txt"), out)
        base_mod.write(self.base / "logs" / (name + ".stderr.txt"), err)
        problem = "" if rc in accepts else f"exit code {rc}"
        if not problem and expect:
            problem = expect(out, err)
        row = self.record(name, not problem, seconds, problem, rc)
        if row["verdict"] != "Pass":                       # make the log say where it stuck
            print(f"--- {name}: stdout tail ---\n{out[-1500:]}\n--- stderr tail ---\n{err[-1500:]}\n---", flush=True)
        return row, out

    def timed(self, name: str, fn):
        """A step done in this process: fn() returns an error string or ''."""
        t0 = time.perf_counter()
        try:
            problem = fn()
        except Exception as exc:                          # a broken step is a failed step, not a crash
            problem = f"{type(exc).__name__}: {exc}"
        return self.record(name, not problem, time.perf_counter() - t0, problem or "")

    # ---- the walkthrough
    def go(self) -> dict:
        base_mod.prepare(self.base, self.python)
        self.guard_path()
        steps = [self.step_venv, self.step_wheel, self.step_install, self.step_not_source, self.step_fake_clis,
                 self.step_setup, self.step_doctor, self.step_repo, self.step_first_run]
        for step in steps:
            if not step():
                break
        return self.finish()

    def guard_path(self) -> None:
        """git is the one real tool the README's --check needs; add only its folder, after our shims."""
        git = shutil.which("git")
        if git:
            self.env["PATH"] = os.pathsep.join([self.env["PATH"], str(Path(git).parent)])

    def ok(self) -> bool:
        return self.records[-1]["verdict"] in ("Pass", "Known issue")

    def step_venv(self) -> bool:
        self.run("venv", [sys.executable, "-m", "venv", str(self.base / "venv")], cwd=self.base)
        return self.ok()

    def pip_sources(self) -> list[str]:
        src = ["--index-url", "https://pypi.org/simple", "--retries", "2", "--timeout", "30"] if self.allow_download \
            else ["--no-index"]
        return src + (["--find-links", str(self.wheelhouse)] if self.wheelhouse else [])

    def step_wheel(self) -> bool:
        def one_wheel(_o, _e):
            return "" if len(list((self.base / "wheels").glob("relayline-*.whl"))) == 1 else "no single relayline wheel built"
        self.run("build-wheel", [str(self.python), "-m", "pip", "wheel", "--no-deps", *self.pip_sources(),
                                 "--wheel-dir", str(self.base / "wheels"), str(self.base / "source")], expect=one_wheel)
        return self.ok()

    def step_install(self) -> bool:
        wheel = sorted((self.base / "wheels").glob("relayline-*.whl"))[0]
        self.run("install-wheel", [str(self.python), "-m", "pip", "install", "--no-index", "--no-deps", str(wheel)])
        self.ccx = str(self.python.parent / ("ccx.exe" if os.name == "nt" else "ccx"))
        return self.ok()

    def step_not_source(self) -> bool:
        """The installed package, not the copied source tree, is what runs (an editable or fallback run would hide
        packaging mistakes such as a data file missing from the wheel)."""
        def check(out, _err):
            where = Path(out.strip()).resolve()
            return "" if (self.base / "venv") in where.parents else f"ccx imported from {where}, not the venv"
        self.run("installed-not-source", [str(self.python), "-I", "-c", "import ccx; print(ccx.__file__)"], expect=check)
        return self.ok()

    def step_fake_clis(self) -> bool:
        """The stand-in claude/codex are what the PATH finds, and they can be executed (POSIX needs the exec bit)."""
        def check() -> str:
            for tool in AGENT_TOOLS:
                found = shutil.which(tool, path=self.env["PATH"])
                if tool in ("claude", "codex"):
                    if not found or (self.base / "bin") not in Path(found).resolve().parents:
                        return f"{tool} resolves to {found!r}, not the stand-in in {self.base / 'bin'}"
                elif found:
                    return f"a real {tool} is on the walkthrough PATH: {found}"
            for tool in ("claude", "codex"):
                r = subprocess.run([shutil.which(tool, path=self.env["PATH"]), "--version"], env=self.env,
                                   capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, input="")
                if r.returncode != 0 or "fake" not in r.stdout:
                    return f"{tool} --version: exit {r.returncode}, {r.stdout.strip()!r} {r.stderr.strip()[-200:]!r}"
            return ""
        self.timed("fake-clis-on-path", check)
        return self.ok()

    def step_setup(self) -> bool:
        """`ccx setup` with no terminal: first the preview (changes nothing), then the default path (`--yes`)."""
        def preview(out, _err):
            if "Nothing was changed." not in out:
                return "the preview did not say Nothing was changed."
            return "the preview wrote the config" if Path(self.env["CCX_CONFIG"]).exists() else ""
        self.run("setup-preview", [self.ccx, "setup"], expect=preview)
        if not self.ok():
            return False

        def applied(out, _err):
            bad = [ln for ln in out.splitlines() if "FAIL" in ln]
            if bad:
                return "setup printed: " + bad[0].strip()
            return "" if Path(self.env["CCX_CONFIG"]).is_file() else "setup --yes wrote no config file"
        # named: a hub that only CCX_HUB lends is not saved (#2107)
        self.run("setup-apply", [self.ccx, "setup", "--yes", "--hub", self.env["CCX_HUB"]], expect=applied)
        return self.ok()

    def step_doctor(self) -> bool:
        def clean(out, _err):
            bad = [ln for ln in out.splitlines() if "FAIL" in ln]
            return ("doctor printed: " + bad[0].strip()) if bad else ""
        self.run("doctor", [self.ccx, "doctor"], expect=clean)
        return self.ok()

    def step_repo(self) -> bool:
        """A tiny repository holding README.md: the README's `--check` is `git diff --quiet -- README.md`."""
        def make() -> str:
            for argv in (["git", "init", "-q"], ["git", "add", "README.md"],
                         ["git", "-c", "user.name=walkthrough", "-c", "user.email=walkthrough@example.invalid",
                          "commit", "-q", "-m", "walkthrough"]):
                r = subprocess.run(argv, cwd=self.work, env=self.env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
                if r.returncode != 0:
                    return f"{' '.join(argv[:2])}: {r.stderr.strip()[-300:]}"
            return ""
        self.timed("make-repo", make)
        return self.ok()

    def step_first_run(self) -> bool:
        argv = readme_first_command(ROOT / "README.md")
        holder: dict = {}

        def receipt(out, _err):
            try:
                result = json.loads(out)
            except ValueError:
                return "stdout is not the JSON result"
            holder["result"] = result
            if result.get("status") != "done" or not result.get("run_id"):
                return f"status={result.get('status')!r}, run_id={result.get('run_id')!r}"
            run_json = Path(self.env["CCX_HUB"]) / "ccx" / "runs" / result["run_id"] / "run.json"
            if not run_json.is_file():
                return f"no receipt file at {run_json}"
            record = json.loads(run_json.read_text(encoding="utf-8"))
            holder["record"] = record
            chk = record.get("check") or {}
            if not chk.get("passed") or chk.get("exit") != 0:
                return f"the README's --check did not pass in the receipt: {chk}"
            if chk.get("cmd") != argv[argv.index("--check") + 1]:
                return f"the receipt's check is {chk.get('cmd')!r}, not the README's"
            if record.get("kind") not in (None, "ok") or result.get("ok") is not True:
                return f"receipt kind={record.get('kind')!r}, ok={result.get('ok')!r}"
            if not str(result.get("summary") or "").strip():
                return "the run's answer (summary) is empty"
            return ""
        self.run("readme-first-run", [self.ccx, *argv], expect=receipt)
        if not self.ok() or "record" not in holder:
            return False

        def ledger() -> str:
            path = Path(self.env["CCX_HUB"]) / "ccx" / "ledger.jsonl"
            rows = [json.loads(ln) for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()] \
                if path.is_file() else []
            mine = [r for r in rows if r.get("run_id") == holder["result"]["run_id"]]
            if not mine:
                return f"no ledger row for {holder['result']['run_id']} in {path}"
            return "" if mine[-1].get("ok") else f"ledger row says ok={mine[-1].get('ok')!r}"
        self.timed("ledger-row", ledger)
        self.run("show", [self.ccx, "show", holder["result"]["run_id"]])
        calls = base_mod_calls(self.base)
        self.timed("fake-only", lambda: "" if calls and all(
            c.get("agent") in ("codex", "claude") and not c.get("credential_vars") for c in calls)
            else "agent log is empty or shows a credential variable")
        return True

    def finish(self) -> dict:
        bad = [r for r in self.records if r["verdict"] == "Fail"]
        result = {"evidence": "engineering check, fake CLIs", "verdict": "Fail" if bad else "Pass",
                  "known_issues": sorted({r["issue"] for r in self.records if r["verdict"] == "Known issue"}),
                  "steps": self.records, "real_models": "not run", "artifacts": str(self.base),
                  "python": sys.version.split()[0], "platform": sys.platform}
        base_mod.write(self.base / "result.json", json.dumps(result, indent=2))
        return result


def base_mod_calls(base: Path) -> list[dict]:
    log = base / "calls.jsonl"
    return [json.loads(ln) for ln in log.read_text(encoding="utf-8").splitlines() if ln.strip()] if log.exists() else []


def summary_markdown(result: dict, title: str) -> str:
    total = sum(r["seconds"] for r in result["steps"])
    known = f", known issue {', '.join(result['known_issues'])}" if result["known_issues"] else ""
    lines = [f"### {title}: {result['verdict']}{known} ({total / 60:.1f} min)", "",
             "| Step | Result | Minutes | Seconds | Note |", "|---|---|---:|---:|---|"]
    for r in result["steps"]:
        mark = {"Pass": "pass", "Fail": "**FAIL**", "Known issue": f"known issue {r.get('issue', '')}"}[r["verdict"]]
        lines.append(f"| {r['step']} | {mark} | {r['seconds'] / 60:.2f} | {r['seconds']:.1f} | {r['detail']} |")
    lines += ["", "Fake claude/codex CLIs only: this does not prove real logins, quota or model behaviour "
                  "(the human walkthrough is #555). Logs and `result.json`: " + result["artifacts"], ""]
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--wheelhouse", type=Path, help="folder with setuptools>=77 and wheel (offline build dependencies)")
    ap.add_argument("--allow-download", action="store_true", help="take build dependencies from public PyPI")
    ap.add_argument("--out", type=Path, help="work folder (must not exist); default: a new temporary one")
    ap.add_argument("--summary", type=Path, default=os.environ.get("GITHUB_STEP_SUMMARY"),
                    help="append a Markdown table here (default: $GITHUB_STEP_SUMMARY)")
    ap.add_argument("--title", default=f"Newcomer walkthrough ({sys.platform}, Python {sys.version.split()[0]})")
    args = ap.parse_args()
    if args.out:
        if args.out.exists():
            raise SystemExit(f"{args.out} already exists")
        args.out.mkdir(parents=True)
        base = args.out.resolve()
    else:
        base = Path(tempfile.mkdtemp(prefix="ccx-walkthrough-")).resolve()
    print(f"Artifacts (retained): {base}", flush=True)
    result = Walk(base, args.wheelhouse.resolve() if args.wheelhouse else None, args.allow_download).go()
    md = summary_markdown(result, args.title)
    print(md, flush=True)
    if args.summary:
        with open(args.summary, "a", encoding="utf-8", newline="") as fh:
            fh.write(md + "\n")
    return 0 if result["verdict"] == "Pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
