#!/usr/bin/env python3
"""Is a new model as good as the one it would replace? Both do the same five small tasks through `ccx run`, one try
each, and each task's own hidden tests decide.

    python bench/try_model.py --to codex --model gpt-7-sol --for gpt-6.1-sol              # what it would do and cost
    python bench/try_model.py --to codex --model gpt-7-sol --for gpt-6.1-sol --budget 4   # do it: SPENDS QUOTA

It uses the ccx of this checkout with your own hub and logins: a model your security.allowed_models lacks is refused.
Its runs carry the label eval-try:..., so a pick by difficulty learns nothing from how they went. Nothing is put in
use: when the new one did no worse, the last line says which command would. The tasks (tasks/) are old commits of this
repository, so the clone needs its full history. Experimental: only run with fake CLIs so far."""
from __future__ import annotations

import argparse
import io
import json
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "bench" / "runs"                              # git-ignored
sys.path[:0] = [str(ROOT), str(ROOT / "scripts" / "eval"), str(ROOT / "bench")]
import run as bench  # noqa: E402  (bench/run.py)
from ccx import allowlist, learn, ledger, modeltable, newmodels  # noqa: E402
from ccx.config import load_config, paths  # noqa: E402

# median $ the published rows spent on gpt-6-luna low (bench/results: `direct`, and `ccx_usd` of hc1's ccx2; some of
# them paid for a review too, which these runs do not have, so it is rather too high)
TASKS = {"batch-review-risk": 0.015, "waiting-evals": 0.011, "codex-hook-text": 0.017, "doctor-codex-sandbox": 0.019,
         "undo-not-verdict": 0.020}
LUNA_INPUT = 0.1           # its $ per million input tokens: another model's estimate is scaled by its own price


def own_cost(p, a, model: str, usage: dict) -> tuple[float | None, str]:
    """($ at list price, which price that is when it is not the one ccx has for this very model)."""
    usd, tr = learn.price_usd(p, a.to, model, usage), learn.module(p, "routing")
    pri = learn._priors(p, tr)                  # ccx prices a name it does not know as one it knows that is part of it
    # `agent_prices`: what `ccx models` once put in use and ccx itself has no price for; it can go by the old one's
    exact = {r["model"] for r in pri["rungs"] if r["agent"] == a.to} - {*(pri.get("agent_prices") or {}).get(a.to, ())}
    if usd is not None and (model in exact or model in (pri.get("model_prices") or {})):
        return usd, ""
    wrote = learn._own_prices(p)(a.to, model)
    if pub := wrote or tr.published_prices().get(model):
        n = {k: usage.get(f"{k}_tokens") or 0 for k in ("input", "cache_write", "cached_input", "output")}
        n["input"] += 1.25 * n["cache_write"] + 0.75 * (usage.get("cache_write_1h_tokens") or 0)     # 1.25x, 1 hour 2x
        usd = sum(n[k] * pub[at] for k, at in (("input", "input"), ("cached_input", "cached"), ("output", "output")))
        return usd / 1e6, "at the price in tiers.toml" if wrote else "at the price models.dev publishes"
    return usd, "no price of its own known: counted at a similar name's, it may really cost more"


def cost(p, a, model: str, usage: dict) -> tuple[float | None, str]:
    """As `own_cost`; a model without any price counts at the other one's, so that --budget counts it too."""
    usd, why = own_cost(p, a, model, usage)
    if usd is None:
        other = a.old if model != a.old else a.model
        usd, why = own_cost(p, a, other, usage)[0], f"no price known: counted at {other}'s, it may really cost more"
    return usd, why


def estimate(p, a, model: str, tasks=tuple(TASKS)) -> float | None:
    """$ the tasks would roughly cost on `model`; None when neither model has a price."""
    price = cost(p, a, model, {"input_tokens": 1_000_000})[0]
    return None if price is None else sum(TASKS[t] for t in tasks) * price / LUNA_INPUT


def newest(name: str) -> bool:
    """A name without a version, which its tool points at its newest model: opus, opus[1m], flash."""
    return not any(c.isdigit() for c in name.partition("[")[0])


def names(p, cfg: dict, a) -> tuple[str | None, list[str]]:
    """(the name `ccx models use` takes for the old model, or None; what to know about the two names)."""
    tr, out = learn.module(p, "routing"), []
    has = modeltable._named(p, cfg).get(a.to, ())
    also = (a.old, tr.family(tr.load_priors(), a.to, a.old))
    use = next((m for m in also if m in has), None)
    runs = modeltable.in_use(p).get(a.to, {})
    if on := next((m for m in also if m and runs.get(m) == a.model), None):
        return a.model, [f"ccx already runs {a.model} in place of {on}; to undo that: "
                         f"{newmodels.undo(modeltable.read(p), a.to, on)}"]
    if use == a.model:                                # `--model opus --for claude-opus-5-5`
        out.append(f"ccx's tables already name {use} for this work")
    elif not use:
        out.append(f"no table of ccx names {a.old} for {a.to}: check the name; `ccx models use` would not replace it")
    for m in (a.model, a.old):
        if newest(m):
            out.append(f"{m} is a name the tool points at its newest model, so both may be one model: name the exact "
                       "version to compare")
    return use, out


def barred(p, cfg: dict, a) -> str | None:
    if not hasattr(learn.module(p, "routing"), "family"):
        return "the hub's task-routing is older than `ccx models`: ccx skills install --replace --apply"
    for m in (a.model, a.old):
        if not (v := allowlist.verdict(cfg, a.to, m))["allowed"]:
            return f"{a.to}:{m} is not in security.allowed_models: {v['why']}"
        if estimate(p, a, m) is None:
            return f"no price is known for {a.to}:{m}, so --budget could not stop it"


def unfit(r5) -> str | None:
    """Why no run should start here: said before the first one is paid for. A task's tests must find its known answer
    right on this machine, else every model would be called wrong."""
    gone = [n for n in TASKS if subprocess.run(["git", "cat-file", "-e", r5.by_id(n)["commit"] + "^"], cwd=ROOT,
                                               capture_output=True).returncode]
    if gone:
        return f"this clone lacks the commits of {', '.join(gone)}: git fetch --unshallow"
    with tempfile.TemporaryDirectory(prefix="ccx-try-", ignore_cleanup_errors=True) as tmp:
        for i, name in enumerate(TASKS):
            task, repo = r5.by_id(name), Path(tmp) / str(i)
            r5.make_repo(task, repo, repo.parent)
            answer = subprocess.run(["git", "archive", task["commit"]], cwd=ROOT, capture_output=True, check=True)
            tarfile.open(fileobj=io.BytesIO(answer.stdout)).extractall(repo)
            sc = r5.score(repo, task, repo.parent)
            if not r5.PF.rmtree(repo):
                return f"the known answer could not be deleted, and a model could read it: delete {repo}"
            if not sc["ok"]:
                return (f"the tests of {name} do not pass here even with the right answer, so they cannot judge a "
                        f"model: {(sc.get('output') or sc.get('pytest') or '').strip()[-400:]}")
    return None


def spent(p, a, model: str, task: str, t: dict) -> float:
    """$ of one try. `ae_usd` is ccx's own figure, at its price for the model; where that is not the model's own, by the
    tokens; as estimated when the try told none."""
    usage = t.get("usage") or {}
    known = next((u for u in (t.get("ae_usd"), t.get("cost_usd")) if u is not None), None)
    if any(usage.values()):
        usd, why = cost(p, a, t["model"], usage)
        return known if known is not None and not why else usd or 0
    return known if known is not None else estimate(p, a, model, (task,)) or 0


def attempt(p, r5, a, model: str, task: dict, repo: Path, left: float) -> dict:
    """One model on one task, in a fresh copy of the repository. "ok": the hidden tests' answer; None when the run did
    not end normally on that very model (no quota, network down, ccx took another one, ...), which says nothing
    about it."""
    r5.make_repo(task, repo, repo.parent)
    argv = [sys.executable, str(ROOT / "ccx.py"), "run", "--to", a.to, "--model", model, "--effort", a.effort,
            "--mode", "write", "--new", "--no-ab", "--force", "--review", "off", "--context", "off", "--no-escalate",
            "--no-fallback", "--max-usd", repr(left), "--label", f"eval-try:{model}:{task['id']}", task["brief"]]
    t0 = time.monotonic()
    out = subprocess.run(argv, cwd=repo, capture_output=True, text=True, encoding="utf-8", errors="replace")
    row = {"tag": "try", "arm": f"{a.to} {model} {a.effort}", "task": task["id"], "model": model, "ok": None,
           "wall_s": round(time.monotonic() - t0, 1)}
    try:
        got = json.loads(out.stdout)
        rec = ledger.load_run(p, got["run_id"]) if got.get("run_id") else {}
    except (ValueError, OSError):
        got, rec = {}, {}
    tries = ledger.attempts_of(rec)
    row.update(run_id=rec.get("run_id"), usd=sum(spent(p, a, model, task["id"], t) for t in tries) if tries else None)
    others = {f"{t['model']} {t['effort']}" for t in tries
              if t["model"] != model or t.get("effort") not in (None, "", "default", a.effort)}
    bad = [t.get("kind") for t in tries[-1:] if t.get("kind") != "ok"]       # ccx itself may have tried once more
    if not tries or others or bad:
        said = got.get("error") or got.get("why") or out.stderr.strip()[-300:] or f"ccx run ended with {out.returncode}"
        return {**row, "why": f"ran on {', '.join(sorted(others))}" if others else bad[0] if bad else said}
    sc = r5.score(repo, task, repo.parent)
    return {**row, "ok": sc["ok"], "pytest": sc.get("pytest")}


def advice(rows: list[dict], a, use: str | None) -> str:
    right = {m: sum(r["ok"] is True for r in rows if r["model"] == m) for m in (a.model, a.old)}
    if sum(r["ok"] is not None for r in rows) < 2 * len(TASKS):
        return "Not every task was done by both, so this says nothing about which is better."
    stay = (f" ccx runs {use}, which the tool may already point at the new one; to stay: ccx models use {a.old} --for "
            f"{use} --agent {a.to}" if use and use != a.old and newest(use) and not newest(a.old) else
            f" ccx already runs {use}; `ccx models` says how to undo that." if use == a.model else "")
    if right[a.model] <= len(TASKS) / 2:
        return f"{a.model} got {right[a.model]} of {len(TASKS)} right: nothing speaks for using it.{stay}"
    if right[a.model] < right[a.old]:
        return (f"{a.model} got fewer right: stay with {a.old}" +
                (", or run this again: one task can be chance." if right[a.model] + 1 == right[a.old] else ".") + stay)
    put = "" if use in (None, a.model) else (f" Put it in use: ccx models use {a.model} --for {use} --agent {a.to}; undo: "
                                             f"ccx models back --agent {a.to}")
    return (f"{a.model} did no worse on these five (they are few and small: this finds a model that does not work, not "
            f"which of two good ones is better).{put}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--to", required=True, metavar="AGENT", help="codex, claude, antigravity, ...")
    ap.add_argument("--model", required=True, help="the new one")
    ap.add_argument("--for", dest="old", required=True, metavar="OLD", help="the one it would replace")
    ap.add_argument("--effort", default="low")
    ap.add_argument("--budget", type=float, metavar="USD",
                    help="really run it, up to about this much (one run may go over: see bench/README.md). "
                         "Without it: only the plan")
    a = ap.parse_args(argv)
    if a.budget is not None and not 0 < a.budget < float("inf"):        # nan too
        ap.error("--budget must be a positive amount")
    if a.model == a.old:
        ap.error("--model and --for are the same model")
    p = paths()
    cfg = load_config(p)
    if why := barred(p, cfg, a):
        print(why, file=sys.stderr)
        return 1
    print(f"{2 * len(TASKS)} runs, one after the other: " + ", ".join(TASKS))
    basis = {m: cost(p, a, m, {"input_tokens": 1})[1] for m in (a.model, a.old)}
    for m, why in basis.items():
        print(f"  {a.to} {m} {a.effort}: roughly ${estimate(p, a, m):.2f} ({why or 'at list price'})")
    use, notes = names(p, cfg, a)
    print(*(f"  note: {n}" for n in notes), sep="\n", end="\n" if notes else "")
    print("Scaled from runs of gpt-6-luna low; a higher effort costs more. On a subscription it is quota, not money.")
    if a.budget is not None and a.budget < sum(estimate(p, a, m) for m in basis):
        print("That is more than --budget: it may stop before both have done every task.")
    if a.budget is None:
        print("Nothing ran. Add --budget USD to run it.")
        return 0
    import r5
    if why := unfit(r5):
        print(why, file=sys.stderr)
        return 1
    rows, out = [], OUT / f"try-{time.strftime('%Y%m%d-%H%M%S')}.jsonl"
    out.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="ccx-try-", ignore_cleanup_errors=True) as tmp:
        # neither one always goes first
        for name, m in [(n, m) for i, n in enumerate(TASKS) for m in ((a.old, a.model) if i % 2 else (a.model, a.old))]:
            so_far = sum(r.get("usd") or 0 for r in rows)
            if so_far >= a.budget:
                print(f"stopped: ${so_far:.4g} spent")
                break
            r = attempt(p, r5, a, m, r5.by_id(name), Path(tmp) / str(len(rows)), a.budget - so_far)
            if not r5.PF.rmtree(Path(tmp) / str(len(rows))):        # the next one must not find this answer
                print("  (its folder could not be deleted: the next run could read this answer)")
            rows.append(r)
            with open(out, "a", encoding="utf-8", newline="") as fh:
                fh.write(json.dumps(r) + "\n")
            print(f"  {name}, {m}: " + {True: "right", False: "wrong", None: f"not counted ({r.get('why')})"}[r["ok"]],
                  flush=True)
            if r["ok"] is None:             # no quota, no login, a name the tool refuses: the next would end the same
                print("stopped: the budget ran out during that run" if r.get("why") == "max_usd" else
                      "stopped: that run did not end normally, so it counts for neither. Out of time or without an "
                      f"answer can be the model's own doing: ccx show {r.get('run_id') or 'RUN'}")
                break
    told = [r for r in rows if r["ok"] is not None]
    print(f"\n{bench.table(told)}\n" + "".join(f"\n{m}: {why}" for m, why in basis.items() if why)
          + f"\nrows: {out}\n{advice(rows, a, use)}")
    return 0 if len(told) == 2 * len(TASKS) else 1


if __name__ == "__main__":
    sys.exit(main())
