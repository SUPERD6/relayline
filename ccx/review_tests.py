"""Experimental task-derived test review. Evidence lives outside the working tree.

The reviewer writes unittest files, not a claimed test result. ccx executes those
files and asks the reviewer to check scope and test correctness before blocking.
"""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from typing import TYPE_CHECKING

from . import pictures
from .fixrounds import fix_rounds
from .keyfiles import is_key
from .paidreview import cannot_review, limits, per_token
from .printed import file_name
from .request import Request
from .review_task import inputs, normalized_quote, task_quote
from .transcript import without_keys
from .writers import UNKNOWN_WRITERS_NOTE, implementation_writers, review_overlap, reviewer_receipt, writer_vendor

if TYPE_CHECKING:
    from collections.abc import Callable

    from .config import Paths
    from .writers import Writer


def mode(rc: dict) -> str:
    return "tests" if rc.get("mode") == "tests" else "read"


def trigger(rc: dict) -> str:
    # mode historically meant auto/on/off. Preserve all three as aliases.
    value = rc.get("mode", "read")
    return value if value in ("auto", "on", "off") else "auto"


def unknown(cause: str, **extra) -> dict:
    return {"verdict": "unknown", "issues": [], "review_mode": "tests",
            "tests_written": 0, "tests_run": 0, "tests_failed": 0,
            "unknown_reasons": [cause], **extra}


def task_text(p, req, record: dict) -> str:
    from .review_task import assigned_task
    return assigned_task(p, req, record)[0]


def copy_source(cwd: Path, dest: Path) -> list[str]:
    """Tracked source + new source only: no builder tests, history or ccx data. Returns the files that stayed behind
    because by their name or folder they may hold a key: a test can fail for want of one, so they are told."""
    from .changed import _git, is_test_file
    names = _git(cwd, "-c", "core.quotepath=off", "ls-files", "--cached", "--others", "--exclude-standard", "--full-name").splitlines()
    # git paths are relative to the repository root, even for a subdirectory cwd.
    root = Path(_git(cwd, "rev-parse", "--show-toplevel").strip() or cwd)
    dest.mkdir(parents=True, exist_ok=True)
    left_out = []
    for name in names:
        rel = Path(name)
        if (rel.is_absolute() or ".." in rel.parts or any(x.startswith(".") for x in rel.parts)
                or is_test_file(name) or rel.name in ("AGENTS.md", "CLAUDE.md", "conftest.py", "hidden-pytest.txt")):
            continue
        src = root / rel
        if src.is_file() and not src.is_symlink() and root.resolve() in src.resolve().parents:
            if is_key(name):
                left_out.append(name)
                continue
            target = dest / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, target)
    return sorted(left_out)


def _named(files: list[str], most: int) -> str:
    return ", ".join(f"`{file_name(f)}`" for f in files[:most]) + (f" and {len(files) - most} more" if len(files) > most else "")


LEFT_OUT = """
## Not in this folder
{names}: by their names or folders these may hold a key or a password, so they were not copied. Do not look for them
anywhere else. A test that needs one cannot work here: do not write it, name it as uncovered. A failure that comes only
from a missing one is an environment error, not an issue.
"""

WRITE = """[ccx test review] Independently test this implementation against the task.
## Task sources (saved original wording first, then assigned user_task or brief)
{task}

## Original interface constraints (before the implementation changed)
{contract}

Start with the task and these original interfaces, BEFORE reading the implementation.
First write ./behaviors.json: a list of required behaviours, each with exact task_quote,
interface assumptions, expected return type/shape/units, a planned test, and any Unknown
or uncovered requirement. Then read source and write tests for that list. Do not copy
the implementation's choices into expected values. Check every public operation and
each stated error/message; include interactions and task boundary cases. Derive expected
values independently. Do not convert return values to hide a type/shape mismatch.
If the original material does not define an interface detail, record Unknown rather
than inventing it or treating the implementation as the specification.

This folder contains source only. Do not seek hidden tests or the implementer's tests.
Do not change source. Write independent Python unittest tests in checks/test_*.py.
Use only behaviours explicitly stated in the task. Do not invent robustness requirements.
Write ./manifest.json at the workspace root (outside checks/) as
{{"cases": [{{"file": "test_name.py", "task_quote": "exact task words"}}]}}.
List every test file. Copy task words; only whitespace and punctuation differences are accepted.
Markdown link labels may be quoted without their URLs. A file can cover several behaviours;
repeat it with different exact quotes if needed (ccx executes it once).
Each listed file must contain unittest.TestCase tests. ccx will really execute each file.
Do not run tests yourself or ask for execution approval: ccx executes them after you finish.
If tests cannot be written or dependencies are unavailable, leave cases empty and put
the reason in summary. Do not claim pass. Do not put test source in your JSON answer,
only filenames and a short summary. Do not run the implementation's tests.
"""

CONFIRM = """[ccx test review] Check whether the observed failures (assertions, runtime exceptions, or a test marked
expectedFailure, whether it failed or succeeded: unittest prints OK for one that failed) justify a fix.
## Task
{task}
## Original interface constraints
{contract}
## Actual test execution
{evidence}

Read checks/ and source. First check each failing test (including a test method that raised) against the quoted task words:
only explicitly requested behaviour counts. Check the test itself is correct (imports,
fixtures, expectations and assumptions). Environment errors are Unknown, not issues.
`[redacted]` in the output stands for text that looks like a key; two of them may have been different.
Do not edit anything. For a genuine implementation failure, put one item in
open_questions as a JSON object encoded as a string:
{{"file":"test_name.py","task_quote":"exact task words","test_correct":true}}.
Omit tests that are wrong, out of scope, or uncertain. No test code in the answer.
"""

FINISH = ("Read the requested source and checks with file tools. Do not run tests or builds, or ask for execution "
          "approval: ccx owns test execution. Return filenames and a short summary; commands_run stays empty and "
          "verification is 'not-run'.")

# This controller is written AFTER the reviewer has finished. Test assertion
# failures/runtime errors and loading/environment errors are separate machine counts.
RUNNER = '''import importlib.util, json, sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path.cwd()))
report = {"run": 0, "failed": 0, "errors": 0, "load_errors": 0, "skipped": 0}
class Result(unittest.TextTestResult):
    def count(self, test, err):
        loading = issubclass(err[0], (ImportError, SyntaxError)) or isinstance(test, unittest.loader._FailedTest)
        report["load_errors" if loading else "errors"] += 1
    def addError(self, test, err):
        super().addError(test, err)
        self.count(test, err)
    def addSubTest(self, test, subtest, err):      # a subtest's exception does not come through addError
        super().addSubTest(test, subtest, err)
        if err is not None and not issubclass(err[0], test.failureException):
            self.count(subtest, err)
    def addExpectedFailure(self, test, err):       # it did fail: saying so beforehand does not make it a pass
        super().addExpectedFailure(test, err)
        if issubclass(err[0], test.failureException):
            report["failed"] += 1
        else:
            self.count(test, err)
try:
    spec = importlib.util.spec_from_file_location("independent_check", sys.argv[1])
    mod = sys.modules[spec.name] = importlib.util.module_from_spec(spec)     # setUpModule is looked up there
    spec.loader.exec_module(mod)
    result = unittest.TextTestRunner(verbosity=2, resultclass=Result).run(unittest.defaultTestLoader.loadTestsFromModule(mod))
    report["failed"] += len(result.failures) + len(result.unexpectedSuccesses)
    report.update(run=result.testsRun, skipped=len(result.skipped))
except BaseException as exc:
    import traceback
    traceback.print_exc()
    report["load_errors"] += 1
Path(sys.argv[2]).write_text(json.dumps(report), encoding="utf-8")
'''


def test_env() -> dict[str, str]:
    """Do not give model-generated checks the parent's API keys or tokens."""
    keep = {"PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "COMSPEC", "OS", "TEMP", "TMP", "TMPDIR",
            "LANG", "LC_ALL", "TZ"}
    return {**{k: v for k, v in os.environ.items() if k.upper() in keep}, "PYTHONDONTWRITEBYTECODE": "1"}


def execute(tree: Path, evidence: Path, task: str | tuple[str, ...], timeout: float = 60) -> dict:
    out = unknown("no executable task-derived tests")
    evidence.mkdir(parents=True, exist_ok=True)
    # The original prompt left the manifest's directory ambiguous. Accept the
    # checks-local spelling as well, but never replace a malformed root manifest.
    manifest_path = tree / "manifest.json"
    if not manifest_path.exists():
        manifest_path = tree / "checks" / "manifest.json"
    try:
        raw_manifest = manifest_path.read_text(encoding="utf-8")
        (evidence / "manifest.json").write_text(raw_manifest, encoding="utf-8", newline="")
        out["manifest_path"] = str(evidence / "manifest.json")
        manifest = json.loads(raw_manifest)
        cases = manifest["cases"]
        if not isinstance(cases, list):
            raise ValueError("cases must be a list")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        out["manifest_error"] = f"{manifest_path.relative_to(tree)}: {type(exc).__name__}"
        return out
    controller = evidence / "runner.py"
    controller.write_text(RUNNER, encoding="utf-8", newline="")
    out.update(unknown_reasons=[], evidence=[], tests_written=0, manifest_path=str(evidence / "manifest.json"),
               manifest_rejections=[])
    files = {}
    for case in cases:
        if not isinstance(case, dict):
            out["unknown_reasons"].append("invalid test manifest entry")
            continue
        name, quote = case.get("file"), case.get("task_quote")
        valid_name = (isinstance(name, str) and Path(name).name == name and name.startswith("test_")
                      and "\\" not in name and "/" not in name and name.endswith(".py"))
        if not valid_name or not task_quote(quote, task):
            out["unknown_reasons"].append("test missing a valid filename or exact task quote")
            out["manifest_rejections"].append({"file": name, "reason": "invalid filename" if not valid_name else "non-task quote"})
            continue
        # Several task quotes may legitimately refer to one suite. Validate every
        # quote, then execute the file once; duplicates are not missing evidence.
        files.setdefault(name, [])
        if quote not in files[name]:
            files[name].append(quote)
    for name, quotes in files.items():
        quote = quotes[0]
        source = tree / "checks" / name
        if not source.is_file() or source.is_symlink():
            out["unknown_reasons"].append(f"{name}: test file missing")
            continue
        shutil.copyfile(source, evidence / name)
        counts = evidence / (name + ".json")
        output = evidence / (name + ".txt")
        try:
            env = test_env()
            proc = subprocess.run([sys.executable, "-I", str(controller), str(source), str(counts)],
                                  cwd=tree, env=env, capture_output=True, text=True, encoding="utf-8",
                                  errors="replace", timeout=timeout)
            output.write_text(without_keys(proc.stdout + proc.stderr), encoding="utf-8", newline="")
            n = json.loads(counts.read_text(encoding="utf-8"))
            if not all(type(n.get(k)) is int and n[k] >= 0 for k in ("run", "failed", "errors", "load_errors", "skipped")):
                raise ValueError("invalid execution counts")
            out["tests_written"] += n["run"]
            out["tests_run"] += max(0, n["run"] - n["skipped"])
            failed = n["failed"] + n["errors"]
            out["tests_failed"] += failed
            out["evidence"].append({"file": str(evidence / name), "output": str(output),
                                    "task_quote": quote, "task_quotes": quotes, "failed": failed, "exit": proc.returncode})
            if proc.returncode or n["load_errors"] or n["skipped"] or not n["run"]:
                out["unknown_reasons"].append(f"{name}: test error, skip, or no tests collected")
        except (OSError, ValueError, KeyError, subprocess.TimeoutExpired) as exc:
            output.write_text(without_keys(f"{type(exc).__name__}: {exc}"), encoding="utf-8", newline="")
            out["unknown_reasons"].append(f"{name}: execution unavailable ({type(exc).__name__})")
            # A timeout/lost result may have executed part of the suite. Zero
            # would assert that no tests ran; the counts are genuinely unknown.
            out.update(tests_written=None, tests_run=None, tests_failed=None)
            break
    if out["tests_run"] == 0:
        out["unknown_reasons"].append("no tests executed")
    return out


def select_reviewer(p: Paths, cfg: dict, candidates: list, writers: tuple[Writer, ...],
                    incomplete: bool = False, *, no_candidate: str = ""
                    ) -> tuple[tuple[str, str, str] | None, list[str]]:
    """The requested test reviewer and any reasons it cannot start, for the page and the run alike."""
    from . import agents, allowlist
    from .review_contract import reviewer
    rc = cfg.get("review") or {}
    excluded = rc.get("takes_no_part") or ()
    excluded_note = f"asked to take no part in this job: {', '.join(excluded)}" if excluded else ""
    try:
        selected = reviewer(candidates, rc, providers=cfg.get("providers") or ())
    except ValueError as exc:
        return None, [str(exc)]
    if selected is None:
        reasons = [no_candidate or ("no test reviewer available from a vendor independent of all writers"
                                    if len(writers) > 1 or excluded else "no reviewer from another vendor installed")]
        if excluded_note:
            reasons.append(excluded_note)
        if incomplete:
            reasons.append(UNKNOWN_WRITERS_NOTE)
        return None, reasons
    agent, model, _ = selected
    reasons = []
    if writer_vendor(agent, writers, cfg) is not False:
        reasons.append("same vendor: review does not count as independent")
    if incomplete:
        reasons.append(UNKNOWN_WRITERS_NOTE)
    # tests_model can change both agent and model after the candidates were filtered.
    if agent in excluded:
        reasons.append(f"{agent} is to take no part in this job" if candidates else excluded_note)
    if not reasons and rc.get("tests_model"):
        choice = allowlist.verdict(cfg, agent, model)
        if not choice["allowed"]:
            reasons.append(choice["why"])
        # A subscription named with a model needs no T1. A metered agent must already qualify via "by" or "also".
        elif per_token(cfg, agent) and not any(a == agent for a, _, _ in candidates):
            reasons.append(f"{agent} is billed per token and is not an eligible test reviewer for this job")
        elif why := cannot_review(cfg, ":".join(selected), agents.find_bin, p):
            reasons.append(f"{agent} is not an eligible test reviewer: {why}")
    return selected, reasons


def run_review(req, p, cfg: dict, record: dict, cwd: Path, run_dir: Path,
               candidates: list, why: str, cancel=None, *,
               run_agent: Callable[[Request, Paths], dict], no_candidate: str = "") -> None:
    from . import learn
    from .livecap import tokens
    from .metering import attempts_of, usage_unread
    from .review_contract import before_change
    from .rungs import split_rung
    record["review_test_mode"] = "tests"
    task_display, task = inputs(p, req, record, run_dir)
    writers = implementation_writers(req, record, cfg)
    selected, reasons = select_reviewer(p, cfg, candidates, writers, bool(record.get("writer_history_incomplete")),
                                        no_candidate=no_candidate)
    out = unknown("test review not started", independent=not reasons, usd=0.0, native_usd=0.0,
                  reviewer_calls=[], reason=why)
    record["review"] = out
    if selected:
        out["by"] = ":".join(selected)
    if reasons or not selected:
        out["unknown_reasons"] = reasons
        return
    agent, model, effort = selected
    requested = out["by"]
    if cancel is not None and cancel.is_set():
        out["unknown_reasons"] = ["review cancelled"]
        return
    evidence = run_dir / "review-tests"
    evidence.mkdir(parents=True, exist_ok=True)
    contract = before_change(p, record, cwd)
    (evidence / "interface.md").write_text(contract, encoding="utf-8", newline="")
    out["interface_path"] = str(evidence / "interface.md")
    with tempfile.TemporaryDirectory(prefix="ccx-test-review-") as tmp:
        tree = Path(tmp)
        try:
            left_out = copy_source(cwd, tree)
            missing = LEFT_OUT.format(names=_named(left_out, 20)) if left_out else ""
            if left_out:
                out["left_out"] = left_out
            (tree / "checks").mkdir(exist_ok=True)
            before = {f.relative_to(tree): f.read_bytes() for f in tree.rglob("*") if f.is_file()}

            def ask(text, permission):
                within, nothing_left = limits(p, cfg, agent, model, req, record, out["usd"])
                if nothing_left:
                    return {"not_started": nothing_left, "error": nothing_left}
                rev = run_agent(Request(to=agent, model=model, effort=effort, tier="auto", mode=permission,
                                        cwd=tree, own_folder=True, brief=text, caller="ccx-test-review", escalate=False,
                                        fallback=False, review="off", allow_subagents=False, ephemeral=True,
                                        pinned=bool(req.reviewer), private=record.get("shared_notes") == "left out",
                                        pictures=pictures.of(p, record), share_context="off", finish_note=FINISH, **within, label=f"review:{record['run_id']}"), p)
                attempts = attempts_of(rev)
                out["usd"] = round(out["usd"] + sum(a.get("ae_usd") or 0 for a in attempts), 6)
                if req.max_usd is not None or req.max_tokens is not None:              # #1616: for the cap in tokens
                    was = out.get("used") or {}
                    out["used"] = {k: was.get(k, 0) + v for k, v in tokens([a.get("usage") for a in attempts]).items()}
                n_unpriced = sum(1 for a in attempts if learn.cost_unknown(a))
                if n_unpriced:                                      # #1060
                    out["usd_unknown"] = out.get("usd_unknown", 0) + n_unpriced
                if n_unread := sum(1 for a in attempts if usage_unread(a)):      # #1769
                    out["used_unknown"] = out.get("used_unknown", 0) + n_unread
                costs = [a.get("cost_usd") for a in attempts]
                native = sum(costs) if costs and all(type(c) in (int, float) and math.isfinite(c) and c >= 0
                                                   for c in costs) else None
                out["native_usd"] = (round(out["native_usd"] + native, 6)
                                     if native is not None and out["native_usd"] is not None else None)
                result = rev.get("result") or {}
                status = result.get("status")
                identity = reviewer_receipt(requested, rev)
                _, actual_model, actual_effort = split_rung(identity["by"])
                out["reviewer_calls"].append({"model": actual_model, "effort": actual_effort,
                                              "mode": permission, **identity, "status": status,
                                              "run_id": rev.get("run_id"), "ok": bool(rev.get("ok")),
                                              "error": rev.get("error"), "native_usd": native})
                out.pop("requested_by", None)
                out.update(identity, run_id=rev.get("run_id"))
                same, unknown = review_overlap(writers, rev, wrote_tests=permission == "write")
                if same or unknown:
                    reasons = ["same vendor: review does not count as independent"] if same else []
                    if unknown:
                        reasons.append(UNKNOWN_WRITERS_NOTE)
                    out.update(independent=False, unknown_reasons=reasons)
                if rev.get("ok") and "status" in result and status != "done":
                    unfinished.append(f"{'writing the tests' if permission == 'write' else 'confirming the failures'}"
                                      f" ({status})")
                return rev

            unfinished = []
            rev = ask(WRITE.format(task=task_display, contract=contract) + missing, "write")
            if not out["independent"]:
                return
            if not rev.get("ok"):
                out["unknown_reasons"] = [rev.get("not_started") or "reviewer could not write tests"]
                return
            if any(not (tree / f).is_file() or (tree / f).read_bytes() != data for f, data in before.items()):
                out["unknown_reasons"] = ["reviewer modified implementation; test result unusable"]
                return
            out.update(execute(tree, evidence, task))
            if (tree / "behaviors.json").is_file():
                shutil.copyfile(tree / "behaviors.json", evidence / "behaviors.json")
                out["behaviors_path"] = str(evidence / "behaviors.json")
            if out["tests_failed"]:
                ev = [{**e, "actual_output": Path(e["output"]).read_text(encoding="utf-8")[-12000:]}
                      for e in out["evidence"] if e["failed"]]
                rev = ask(CONFIRM.format(task=task_display, contract=contract, evidence=json.dumps(ev)) + missing, "read")
                if not out["independent"]:
                    return
                confirmed = []
                if rev.get("ok"):
                    for item in (rev.get("result") or {}).get("open_questions") or []:
                        try:
                            item = json.loads(item)
                            quote = item.get("task_quote")
                            if item.get("test_correct") is True and task_quote(quote, task):
                                confirmed.extend(e for e in ev if Path(e["file"]).name == item.get("file")
                                                 and any(normalized_quote(q) == normalized_quote(quote)
                                                         for q in e["task_quotes"]))
                        except (ValueError, TypeError, AttributeError):
                            continue
                else:
                    out["confirmation_error"] = rev.get("error") or rev.get("kind") or "reviewer unavailable"
                if confirmed:
                    out.update(verdict="issues", issues=[f"[must] {e['task_quote']} — {e['file']}; actual output: {e['output']}"
                                                         for e in confirmed])
                    record["kind"] = "review_issues" if req.review_round < fix_rounds(cfg.get("review") or {}) else "review_failed"
                else:
                    out["unknown_reasons"].append("assertion failures not confirmed as correct, in-scope tests")
            elif out["tests_run"] and not out["unknown_reasons"]:
                out["verdict"] = "pass"
            if unfinished and out["verdict"] == "pass":
                # #1055: a reviewer that did not finish cannot certify; a failure it confirmed still counts
                out["verdict"] = "unknown"
                out["unknown_reasons"].append("reviewer did not finish " + "; ".join(unfinished))
            if left_out and out["verdict"] == "unknown":
                out["unknown_reasons"].insert(0, f"left out of the reviewer's folder, as they may hold a key: {_named(left_out, 3)}; "
                                                 "a test may have needed one")
        except (OSError, ValueError, TypeError, RuntimeError, subprocess.SubprocessError) as exc:
            out["unknown_reasons"] = [f"test review unavailable ({type(exc).__name__})"]
