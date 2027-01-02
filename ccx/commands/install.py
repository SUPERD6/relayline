"""Setting up and wiring: init, sync, skills, uninstall, doctor, setup, selftest, improve."""
from __future__ import annotations

import json
import os
import shutil
import time

from pathlib import Path

from .. import __version__, memory
from ..config import DELEGATE_AGENTS, Paths, data_dir, keep_hub_words, load_config, no_hub, paths
from ..inplace import read, rewrite
from ..tiermodels import tier_spec_safe
from ..assessment import exit_ok
from ..delegate import Request, run
from ..receipt import compact
from ..agents import find_bin
from ..jsonfile import atomic_json
from ..printed import folder
from .common import _caller, _out, auto_agents, installed_agents


def cmd_selftest(a) -> int:
    """Smoke test against the REAL installed CLIs: one tiny read-only task per agent on its cheapest
    model. Shows login problems, start-up token cost and whether parsing works on this machine."""
    import tempfile
    p = paths()
    cfg = load_config(p)
    agents = [x.strip() for x in a.agents.split(",")] if a.agents else auto_agents(cfg, installed_agents(), tier="T1")
    from ..agents import get, own_model
    cheapest = {ag: tier_spec_safe(cfg, "T1", ag) or own_model(ag) for ag in agents}
    jobs = [(ag, cheapest[ag], None) for ag in agents]
    if a.provider:              # every model of that provider, through its agent CLI, instead of the agents' own
        pv = (cfg.get("providers") or {}).get(a.provider) or {}
        ag = pv.get("agent", "claude")
        jobs = [(ag, {"model": m, "effort": "low"}, a.provider) for m in pv.get("models") or []] or             [(ag, None, a.provider)]
    results = []
    with tempfile.TemporaryDirectory() as d:
        Path(d, "hello.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
        for ag, spec, provider in jobs:
            if not spec or not find_bin(ag):
                from ..agents import model_hint
                results.append({"agent": ag, "ok": False, "error": "not installed / no T1 model" + model_hint(ag)})
                continue
            req = Request(to=ag, brief="Read hello.py and report in one sentence what add() returns. "
                          "Do not edit anything.", mode="read", cwd=Path(d), caller="user", escalate=False,
                          fallback=False, label=f"selftest-{ag}", model=spec["model"], effort=spec["effort"],
                          ephemeral=True, provider=provider)     # leaves no session in the tools' history, unless a cap needs it
            t0 = time.time()
            try:
                rec = run(req, p)
            except Exception as e:  # noqa: BLE001
                results.append({"agent": ag, "ok": False, "error": str(e)})
                continue
            c = compact(rec)
            results.append({"agent": ag, **({"provider": provider} if provider else {}), "model": c["model"], "ok": c["ok"], "exit_ok": exit_ok(rec), "kind": rec.get("kind"),
                            "session": bool(rec.get("session_id")), "tokens": c["tokens"],
                            "ae_usd": (rec["attempts"][-1] or {}).get("ae_usd"),
                            "seconds": round(time.time() - t0, 1), "summary": (c.get("summary") or "")[:160]})
    # one billed per token works only when a person names it
    left_out = [] if a.agents or a.provider else [x for x in installed_agents() if get(x).pay_per_token]
    hint = {"left_out": left_out, "hint": f"billed per token, tried only when named: ccx selftest --agents {','.join(left_out)}"} if left_out else {}
    _out({"selftest": results, "all_ok": bool(results) and all(r["ok"] for r in results), **hint})
    if not results:
        return 2
    # the exit code keeps its old rule (a blocked answer still exits 0); "ok" above is the same as `ccx run`'s
    return 0 if all(r.get("exit_ok", r["ok"]) for r in results) else 2


def cmd_sync(a) -> int:
    from ..sync import sync_all
    parts = a.only.split(",") if a.only else ["skills", "memory", "hooks", "mcp", "command"]
    if a.apply:
        keep_hub_words()
    return _show_plan(sync_all(paths(), apply=a.apply, parts=parts))


def _show_plan(plan) -> int:
    for x in plan.actions:
        print(x)
    for w in plan.warnings:
        print("WARN", w)
    if not plan.actions:
        print("nothing to do")
    if not plan.apply and plan.actions:
        print("\n(dry run — re-run with --apply to make these changes)")
    return 0


def _migrate_hub(p) -> list[str]:
    """Bring an older hub up to HUB_FORMAT. Each step is idempotent and only adds/renames ccx's own files."""
    from .. import backup
    from ..doctor import HUB_FORMAT, hub_format
    vf, cur, done = p.state / "version.json", hub_format(p), []
    if type(cur) is not int or cur > HUB_FORMAT:        # not an older ccx's: putting the number back would hide it
        return done
    if cur < HUB_FORMAT and (vf.exists() or p.ledger.exists()):
        try:
            backup.whole(p, "format", since=cur, to=HUB_FORMAT)
        except Exception as e:  # noqa: BLE001 — whatever it was: no way back, no way on
            raise RuntimeError(f"the data stays in format {cur}: ccx could not back it up first ({e}). Run this again "
                               "when that is put right") from e
    if cur < 2:
        # format 2 (v0.2): ccx-owned settings.toml + learned skill state live under <hub>/ccx/
        p.state.mkdir(parents=True, exist_ok=True)
        done.append("1->2: settings.toml / routing-state.json / split-state.json now live in <hub>/ccx")
    atomic_json(vf, {"hub_format": HUB_FORMAT, "ccx": __version__})
    return done


def _skills_install(p, replace: bool, apply: bool = False) -> int:
    """Link the repo's bundled skills into the hub's skills folder, so `git pull` upgrades them in place.
    Existing real folders (e.g. older copies) are kept unless --replace, which backs them up first.
    Dry run unless apply, like `ccx sync`."""
    from ..sync import _is_link, link_noted
    src_root = data_dir("skills")
    if apply:
        keep_hub_words(p)
        p.skills.mkdir(parents=True, exist_ok=True)
    rows = []
    will = "" if apply else "[dry-run] "
    for src in sorted(d for d in src_root.iterdir() if (d / "SKILL.md").exists()):
        dst = p.skills / src.name
        if _is_link(dst):
            ok = dst.resolve() == src.resolve()
            rows.append({"skill": src.name, "action": "already linked" if ok else "linked elsewhere: left alone"})
            continue
        if dst.exists():
            if not replace:
                rows.append({"skill": src.name, "action": "real folder exists: kept (use --replace to back it up and link)"})
                continue
            # outside the skills folder: a hub sync that links every folder with a SKILL.md would
            # otherwise install the backup as a second copy of the skill
            bak = p.state / "skill-backups" / f"{dst.name}-{time.strftime('%Y%m%d%H%M%S')}"
            rows.append({"skill": src.name, "action": f"{will}backed up to {bak}, then linked"})
            if apply:
                bak.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(dst), str(bak))
        else:
            rows.append({"skill": src.name, "action": f"{will}linked"})
        if apply:
            link_noted(p, src, dst)
    _out({"hub_skills": str(p.skills), "skills": rows, "applied": apply,
          "note": ("your sync (ccx sync, or your own external sync) links the hub skills into both tools"
                   if apply else "dry run: add --apply")})
    return 0


def cmd_antigravity_skill(a) -> int:
    from ..sync import Plan, sync_antigravity_skill
    p, plan = paths(), Plan(apply=a.apply)
    if a.apply:
        keep_hub_words(p)
    sync_antigravity_skill(p, plan, on=a.switch == "on")
    return _show_plan(plan)


def cmd_skills(a) -> int:
    """Find a skill in the shared library before writing a new one (names + descriptions only: cheap)."""
    p = paths()
    if a.skills_cmd == "install":
        return _skills_install(p, a.replace, a.apply)
    if a.skills_cmd == "stats":
        from .. import skillstats
        from ..config import claude_home, codex_home
        s = skillstats.stats([p.skills, data_dir("skills")], claude_home(), codex_home(), a.days)
        if a.json:
            _out(s)
        else:
            print(skillstats.render(s))
        return 0
    roots = [p.skills, data_dir("skills")]
    words = [w.lower() for w in a.query]
    seen, hits = set(), []
    for root in roots:
        for f in sorted(root.glob("*/SKILL.md")) if root.exists() else []:
            name = f.parent.name
            if name in seen:
                continue
            seen.add(name)
            head = f.read_text(encoding="utf-8", errors="replace")[:1500]
            desc = next((l.split(":", 1)[1].strip() for l in head.splitlines() if l.startswith("description:")), "")
            hay = (name + " " + desc).lower()
            score = sum(hay.count(w) for w in words) if words else 1
            if score:
                hits.append({"skill": name, "score": score, "description": desc[:200], "path": str(f.parent)})
    _out(sorted(hits, key=lambda h: -h["score"])[:a.limit])
    return 0


def cmd_improve(a) -> int:
    """Log a CONCRETE problem met while working and what would fix it (no speculative reviews)."""
    p = paths()
    f = p.state / "improvements.jsonl"
    if a.improve_cmd == "add":
        row = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "by": a.by or _caller(None), "target": a.target,
               "problem": a.problem, "fix": a.fix or "", "status": "open"}
        f.parent.mkdir(parents=True, exist_ok=True)
        with open(f, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        _out(row)
        return 0
    rows, bad = [], []
    for line in memory.log_lines(memory.read_log_text(f)) if f.exists() else []:
        if not line.strip():
            continue
        try:
            row = memory.loads_line(line)
        except json.JSONDecodeError as e:      # a damaged line (or one with a non-UTF-8 byte) is skipped (#1000)
            bad.append(type(e).__name__)
            continue
        if isinstance(row, dict):
            rows.append(row)
        else:
            bad.append("NotAnObject")
    memory.say_skipped("improvement", bad)     # stderr only: counts and type names, never content
    _out([r for r in rows if a.all or r.get("status") == "open"])
    return 0


def cmd_init(a) -> int:
    try:
        _out(init_hub(a.hub, a.snapshot, a.external_sync, force=a.force))
    except HubInUse as e:
        _out(e.info)
        return 1
    return 0


class HubInUse(Exception):
    """`ccx init` would replace a setting already there: the hub this machine uses, or the hub's layout.toml."""
    def __init__(self, info: dict):
        super().__init__(info["error"])
        self.info = info


def _saved_hub() -> Path | None:
    """The hub ~/.ccx/config.toml names now ($CCX_HUB aside), or None. Raises ValueError when the file is there but
    does not parse (the hub it meant is unknown, so `init --hub` must not overwrite it unasked)."""
    from ..config import user_config
    try:
        hub = user_config().get("hub")
    except OSError:
        return None
    return Path(hub).expanduser().resolve() if isinstance(hub, str) and hub else None


def _same(a: Path, b: Path) -> bool:
    return os.path.normcase(str(a)) == os.path.normcase(str(b))      # Windows: C:\Hub and c:\hub are one folder


def init_hub(hub: str | None = None, snapshot: str | None = None, external_sync: str | None = None,
             force: bool = False) -> dict:
    """Create the hub skeleton (only new files; nothing existing is changed). Used by `init` and `setup`.
    Pointing this machine at another hub than the one ~/.ccx/config.toml names, or replacing a layout.toml that says
    something else, needs force (raises HubInUse before anything is written): both used to happen silently, and a
    walkthrough's `ccx init --hub <temp folder>` sent every later record into that temp folder."""
    from ..config import hub_dir, save_hub
    new = Path(hub).expanduser().resolve() if hub else None
    if not new:
        keep_hub_words()
    elif hub == folder(""):                      # a command was copied with the word that stands for a name in it
        raise ValueError(f"nothing was changed: write the folder of your hub in place of {hub} (or ./{hub}, if that is its name)")
    how = ("add --force (install scripts: .\\install.ps1 -Hub <path> -Force, ./install.sh <path> --force); nothing "
           "in the old hub is moved or deleted")
    try:
        old = _saved_hub() if new else None
    except ValueError as e:
        if not force:
            from ..config import user_config_file
            raise HubInUse({"error": f"{user_config_file()} does not parse ({e}), so the hub it names is unknown",
                            "asked": str(new), "ask": f"fix that file, or replace it with {new}: {how}"})
        old = None
    if new and old and not _same(old, new) and not force:
        raise HubInUse({"error": "this machine already uses another hub", "hub_now": str(old), "asked": str(new),
                        "ask": f"keep it: run without --hub; switch to {new}: {how}"})
    text = None
    if snapshot or external_sync:
        lines = ["# hub layout for ccx (personal; lives in your hub, not in the repo)", "[layout]"]
        if snapshot:
            lines += [f"snapshot = {json.dumps(snapshot)}", 'snapshot_mode = "external"']
        if external_sync:
            lines.append(f"external_sync = {json.dumps(external_sync)}")
        text = "\n".join(lines) + "\n"
    if text and not force:
        # the hub paths() will name once --hub is saved ($CCX_HUB still wins over the saved one)
        target = new if new and not os.environ.get("CCX_HUB") else hub_dir()
        lay = Paths(target).state / "layout.toml"
        try:
            was = lay.read_text(encoding="utf-8")
        except OSError:
            was = None
        if was is not None and was != text:
            raise HubInUse({"error": "the hub already has a different layout.toml", "layout": str(lay),
                            "ask": "edit that file, or add --force to replace it with these --snapshot / "
                                   "--external-sync values"})
    saved = None
    if new:
        new.mkdir(parents=True, exist_ok=True)           # first: a file that names a hub which is not there stops every start
        saved = save_hub(new)
    p = paths()
    lay = p.state / "layout.toml"
    if text:
        p.state.mkdir(parents=True, exist_ok=True)
        rewrite(lay, text.encode("utf-8"), read(lay))
    memory.ensure(p)
    seed = data_dir("hub-seed")
    reg = p.mcp_registry
    if not reg.exists():
        reg.parent.mkdir(parents=True, exist_ok=True)
        reg.write_text((seed / "mcp" / "servers.json").read_text(encoding="utf-8"), encoding="utf-8")
    p.skills.mkdir(parents=True, exist_ok=True)
    p.runs.mkdir(parents=True, exist_ok=True)
    readme = p.state / "README.md"
    if not readme.exists():
        readme.write_text((seed / "ccx-README.md").read_text(encoding="utf-8"), encoding="utf-8")
    migrated = _migrate_hub(p)
    from ..doctor import HUB_FORMAT, hub_format, hub_format_note
    now = hub_format(p)
    return {"hub": str(p.hub), "hub_saved_in": str(saved) if saved else None,
            "layout": {k: v for k, v in p.layout.items()},
            "memory": str(p.memory_index), "mcp_registry": str(reg), "migrated": migrated,
            **({"hub_format": "not migrated: the hub's format is " + hub_format_note(now)} if now != HUB_FORMAT else {}),
            "next": "ccx doctor, then ccx sync (dry run), then ccx sync --apply"}


def cmd_uninstall(a) -> int:
    from ..mcp_connect import remove
    from ..selfcheck import ended
    from ..sync import AGY_SKILL_ON, agy_skill_link, as_they_are, uninstall
    p = paths()
    before = as_they_are(a.apply)
    mcp = remove(p, None, apply=a.apply)                 # first: its commands need the tools' settings as they are
    plan = uninstall(p, a.apply, before)
    if why := no_hub(p):
        plan.warnings.append(f"{why}. What ccx put in for that hub (its skills, its MCP servers) may still be there: run this again then")
    for x in mcp.actions + [x for x in plan.actions if not (mcp.actions and x == "nothing to remove")]:
        print(x)
    for x in mcp.warnings + plan.warnings:
        print("WARN", x)
    for x in mcp.notes:
        print("note:", x)
    from ..leftover import left
    checked = not a.apply or ended(p, 60, lambda: print(         # else it writes in the hub the person is told how to delete
        "\nccx still looks whether your AI tools work with it; waiting for that, a minute at most", flush=True))
    print(f"\nWhat {'is still there' if a.apply else 'would stay, as things are now'}: yours to keep or to delete, ccx deletes none of it.")
    for x in left(p, checked):
        print("-", x)
    if not a.apply:
        print("\n(dry run — re-run with --apply to remove; your hub data is kept)")
    else:
        print("\nTo put it back: `ccx sync --apply` (hooks, memory, MCP), `ccx mcp add --apply` in each project you had "
              "connected, then `ccx skills install --replace --apply` "
              "(the ccx skills; your own copies restored above are backed up again), "
              + (f"`{AGY_SKILL_ON}`, " if any(str(agy_skill_link()) in x for x in plan.actions) else "") + "then `ccx doctor`.")
    return 1 if a.apply and mcp.warnings else 0


def cmd_doctor(a) -> int:
    from ..doctor import codex_lead_rule, doctor
    if a.codex_rule:
        print(codex_lead_rule(), end="")
        return 0
    if a.person_check:
        from .. import personcheck
        return personcheck.by_hand(a.person_check)
    if getattr(a, "backfill_kinds", False):
        from .. import learn
        r = learn.backfill_kinds(paths())
        if r.get("bad_state"):
            print("kind backfill: the routing state is damaged; nothing changed")
        elif r.get("unreadable_runs"):
            print("kind backfill: nothing changed, it is done only once and the records of these runs cannot be read "
                  "now: " + ", ".join(r["unreadable_runs"]))
        elif r["already"]:
            print(f"kind backfill: already done earlier ({r.get('added', 0)} outcome(s) counted then)")
        else:
            print(f"kind backfill: {r['added']} outcome(s) of {r['runs']} run(s) put under their kind; "
                  f"{r['skipped']} stay unknown" + ("" if r["done"] else " (no learned history yet: nothing marked)"))
        return 0
    if a.self_check:
        return _self_check(a.self_check)
    from .common import lead_identity
    ok = doctor(paths(), codex_lead=bool(getattr(a, "codex_lead", False)) or lead_identity() == "codex",
                verbose=bool(getattr(a, "verbose", False)))
    return 0 if ok else 1


def _self_check(only: str) -> int:
    from .. import agents, oslock, selfcheck
    p = paths()
    cfg = load_config(p)
    try:
        rows = selfcheck.look(p, cfg, only)
    except oslock.Busy as e:
        print(f"ccx: {e}")
        return 1
    for agent, row in rows.items():
        print(f"{agent}: {': '.join(selfcheck.line(row))}")
    if not rows:
        print("nothing to check: " + ("no tool changed" if only == "due" else "no tool ccx can check is installed"))
    bad = any(row["result"] == "broken" for row in rows.values())
    if bad:
        print("New work goes to the other tools until it passes." if agents.self_check_on(cfg) else
              "ccx still hands it work, only no read-only work when that limit does not hold: `ccx config set routing.self_check on` sends new work to the other tools.")
    return 1 if bad else 0


def register(sub) -> None:
    sk = sub.add_parser("skills", help="find a skill in the shared library: ccx skills find pdf table")
    sks = sk.add_subparsers(dest="skills_cmd", required=True)
    skf = sks.add_parser("find"); skf.add_argument("query", nargs="*"); skf.add_argument("--limit", type=int, default=8)
    ski = sks.add_parser("install", help="link this repo's skills into the hub (git pull = upgrade)")
    ski.add_argument("--replace", action="store_true", help="back up existing copies and link instead")
    ski.add_argument("--apply", action="store_true", help="make the changes (default: dry run)")
    ska = sks.add_parser("antigravity", help="experimental: on links the agent-delegate skill into Antigravity's own skills folder, so "
                         "that it gives work out with ccx when you say so there; off takes the link out")
    ska.add_argument("switch", choices=["on", "off"])
    ska.add_argument("--apply", action="store_true", help="make the change (default: dry run)")
    ska.set_defaults(fn=cmd_antigravity_skill)
    sks_ = sks.add_parser("stats", help="how often each shared skill was loaded in Claude Code and Codex, the ones "
                          "never loaded and the estimated tokens their descriptions take each turn (read only)")
    sks_.add_argument("--days", type=float, default=30)
    sks_.add_argument("--json", action="store_true")
    sk.set_defaults(fn=cmd_skills)
    hlp = ("not recommended (file a GitHub issue for an improvement instead): log a concrete problem + fix for a "
           "skill/tool (ccx improve add ...)")
    im = sub.add_parser("improve", help=hlp, description=hlp)
    ims = im.add_subparsers(dest="improve_cmd", required=True)
    ima = ims.add_parser("add"); ima.add_argument("target", help="skill or component name")
    ima.add_argument("problem"); ima.add_argument("--fix"); ima.add_argument("--by", choices=[*DELEGATE_AGENTS, "user"])
    iml = ims.add_parser("list"); iml.add_argument("--all", action="store_true")
    im.set_defaults(fn=cmd_improve)
    stt = sub.add_parser("selftest", help="tiny real run per installed agent (login, parsing, start-up tokens)")
    stt.add_argument("--agents", help="comma list, default: every installed agent that is not billed per token")
    stt.add_argument("--provider", help="test each model of this provider instead (e.g. deepseek; needs its key)")
    stt.set_defaults(fn=cmd_selftest)
    s = sub.add_parser("sync", help="link skills/memory/hooks/MCP into both tools (dry run unless --apply)")
    s.add_argument("--apply", action="store_true")
    s.add_argument("--only", help="comma list of: skills,memory,hooks,mcp,command")
    s.set_defaults(fn=cmd_sync)
    i = sub.add_parser("init", help="create the shared hub skeleton")
    i.add_argument("--hub", help="where your personal hub lives; remembered in ~/.ccx/config.toml")
    i.add_argument("--snapshot", help="use an existing file (relative to the hub) as the shared snapshot that "
                                      "both tools already load, e.g. AGENTS.md; ccx then never edits their instruction files")
    i.add_argument("--external-sync", help="command that already links skills/MCP into both tools; ccx defers to it")
    i.add_argument("--force", action="store_true", help="switch this machine to another hub than the one set before, "
                   "or replace the hub's layout.toml (without it ccx shows what is there and stops)")
    i.set_defaults(fn=cmd_init)
    stp = sub.add_parser("setup", help="guided first run: check, hub, init, sync (asks first), doctor, selftest")
    stp.add_argument("--yes", action="store_true", help="accept every step (scripts / CI)")
    stp.add_argument("--hub", help="hub folder (default: the one already set, or ~/.ccx-hub)")
    stp.add_argument("--advanced", action="store_true", help="ask every step-by-step question (hub location, each "
                     "change, notes from your sessions, selftest) instead of the one recommended-settings question")
    stp.add_argument("--restore", metavar="PACK", help="put ccx's data back from a backup (docs/backup.md), on this "
                     "computer or a new one; what is there now is kept aside")
    stp.set_defaults(fn=lambda a: getattr(__import__("ccx.setup", fromlist=["run"]), "restore" if a.restore else "run")(
        **({"pack": a.restore} if a.restore else {}), yes=a.yes, hub=a.hub, advanced=a.advanced))
    dr = sub.add_parser("doctor", help="check installs, logins and wiring")
    dr.add_argument("--codex-rule", action="store_true",
                    help="print a Codex rule (for ~/.codex/rules/ccx.rules) that lets a sandboxed Codex lead run this "
                         "ccx's run/ask/resume/discuss outside the sandbox; not yet checked on a real run")
    dr.add_argument("--person-check", choices=("check", "try"),
                    help="Windows Hello (experimental). check: is it switched on and can this machine ask; try: ask you "
                         "once, which allows nothing")
    dr.add_argument("--codex-lead", action="store_true",
                    help="show the 'Codex as lead (sandbox)' row in full: whether a Codex lead's sandbox lets it hand "
                         "work out, and how to set it up (shown in full anyway when Codex runs this)")
    dr.add_argument("--backfill-kinds", action="store_true",
                    help="one-off: put learned outcomes from before the per-kind cold-start check under their kind "
                         "of work, rebuilt from old run records (adds only; repeating does nothing)")
    dr.add_argument("--self-check", nargs="?", const="all", choices=["all", "due", *DELEGATE_AGENTS], metavar="AGENT",
                    help="experimental: run Claude Code and Codex (or the one named) against a pretend service on this "
                         "computer: are ccx's options accepted, its answers readable, read-only work read-only? No login, "
                         "no quota; `due`: only those that changed since the last look")
    dr.add_argument("--verbose", "-v", action="store_true",
                    help="also the rows about ccx's own workings (routing prior, tier policy, hub layout, ...) "
                         "when they are ok")
    dr.set_defaults(fn=cmd_doctor)
    u = sub.add_parser("uninstall", help="remove ccx hooks/blocks/links from both tools (dry run unless --apply)")
    u.add_argument("--apply", action="store_true")
    u.set_defaults(fn=cmd_uninstall)
