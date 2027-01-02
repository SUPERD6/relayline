"""What only the person decides: landing work in the project's own branch, raising what may be spent, letting ccx change a
project's files, and clearing files or records away.

A sub-agent ccx started can type any ccx command. The ones in TABLE are not done for it: what it asked for is kept in
`<hub>/ccx/only-person/<id>.json`, and ccx/waiting.py shows it to the person with the line to type if they agree. A leading
AI at the person's own terminal cannot be told from the person for certain, so it is not stopped: what it did is written to
`done.jsonl` there, and the next session's start tells the person (`to_tell`). What it asks for and ccx never does for it, a merge
into a protected branch by `ccx autonomy merge`, waits on the same list (`leave`). None of this holds a program that sets out
to pass ccx by (docs/threat-model.md).

"yes" is a word said for the person or for the lead who judges the work: it is not kept, and only a sub-agent that is
known to be one is refused, since a lead says it all day."""
from __future__ import annotations

import contextlib
import json
import os
import re
import time
from pathlib import Path
from types import SimpleNamespace

from . import printed
from .tailread import write_json

FOLDER = "only-person"
DAYS = 3                    # an answer that did not come in this time is a no, as for a job put off (putoff.DAYS)
LOOKED = -1                 # what a command of TABLE returns that only showed something: nothing is done, and it ends with 0
MOST = 50                   # requests kept: an AI that asks without end does not fill the list
WORDS = {"merge": "land work in the project's branch", "cap": "change what may be spent",
         "write": "change what AIs may do in a project", "settings": "change ccx's settings",
         "delete": "clear files or records away", "publish": "put something of yours on GitHub"}
# Settings that are a yes of the person. Money: how much, and whether past the plan. policy.picked, review.late: work
# starts unasked. quota.: also how full a window may get before other tools are asked, and how fresh the reading of it is.
CAPS = ("run.", "billing.", "policy.", "review.late", "routing.auto_paid", "quota.", "defaults.max_escalations",
        "defaults.tradeoff", "board.max_machine_turns")
# What an AI may do or start, who looks at its work, what leaves this machine for GitHub, and what a start says.
RIGHTS = ("autonomy.", "security.", "routing.mode", "relay.enabled", "check.", "review.", "escalate.on_self_checked",
          "codex_subagent.", "claude_subagent.", "modules.", "acp.agents", "defaults.crash_fallback",
          "defaults.capacity_fallback", "wake.trust_socket", "ui.agent_friendly", "hooks.antigravity_start",
          "hooks.timeout_s", "lead.slim_context", "board.github", "intake.github", "report.publish_dir")
# Of these the next start tells too, and yet they come back with a backup as any other: they loosen no limit and no right,
# and do not decide who reviews or what counts. Every other one, a new one too, is held to what is set here (`a_yes`).
TOLD_ONLY = {"defaults.tradeoff", "ui.agent_friendly", "hooks.antigravity_start", "hooks.timeout_s", "lead.slim_context",
             "review.cache_ttl", "review.contract_diag"}


def _setting(a) -> str:
    return "cap" if a.key.startswith(CAPS) else "write" if a.key.startswith(RIGHTS) else "settings"


def a_yes(key: str) -> bool:
    """Is a backup put back held to what is set here? `providers.<name>.daily_usd`: by hand only."""
    return key.startswith((*CAPS, *RIGHTS)) and key not in TOLD_ONLY or key.endswith("_usd")


def _hub(a) -> bool:
    """Would `ccx init` make this machine use other settings than now: another hub, with other limits?"""
    return bool(a.hub or a.snapshot or a.external_sync or a.force)


def _yes(*flags):
    return lambda a: any(getattr(a, x, None) for x in flags) and "yes"


_said_yes = _yes("approved", "autonomy", "proposal", "rules_ok", "no_copy")     # no_copy: it cannot be undone then


TOLD = "told"               # the person is told of it, and the Windows Hello window does not ask: people do this every day

# command, subcommand (None: it has none) -> (what it would do: one of WORDS or "yes", or None when these arguments do
# nothing of the kind; is it one that the person is told of when a leading AI does it, and that is refused also when it is
# unclear who types). tests/test_onlyperson.py names every other command.
TABLE = {
    ("autonomy", "merge"): (lambda a: a.apply and "merge", False),          # never into a protected branch (automerge.py)
    ("autonomy", "set"): (lambda a: "write", True),
    ("q", "accept"): (lambda a: not a.dry_run and "merge", lambda a: a.into_protected),
    ("q", "budget"): (lambda a: not a.lower_only and "cap", lambda a: _raises(a)),
    # the piece keeps the amount; both at once: `through` looks at the yes first
    **{("q", x): (lambda a: "cap" if a.max_usd is not None else _said_yes(a), lambda a: a.max_usd is not None and _lifts(a))
       for x in ("run", "resume")},
    # a pipeline: the same. Another job asks for itself, where it starts (`raised_cap`): here only a sub-agent's is kept
    ("resume", None): (lambda a: "cap" if a.run_id.startswith("w-") and a.max_usd is not None or _over(a) else _said_yes(a),
                       lambda a: a.run_id.startswith("w-") and _above(a)),
    ("relay", "continue"): (lambda a: a.launch and "write", False),         # a lead of its own, that may write
    ("report", None): (lambda a: a.publish and "publish", False),
    ("discuss", None): (lambda a: a.confirmed and not (a.dry_run or a.show or a.list) and "cap", False),
    ("config", "set"): (_setting, lambda a: _setting(a) != "settings"),
    # who does the work and who reviews it
    **{x: (lambda a: "settings", TOLD) for x in (("roles", "set"), ("roles", "unset"), ("models", "use"), ("models", "back"))},
    ("setup", None): (lambda a: "settings", lambda a: a.hub or a.restore),      # what it asks at the end: setup.ask_paid
    ("init", None): (lambda a: _hub(a) and "settings", True),
    **{("skills", x): (lambda a: a.apply and "settings", False) for x in ("install", "antigravity")},
    ("mcp", "add"): (lambda a: a.apply and _connects(a), lambda a: _connects(a) != "settings"),
    ("mcp", "remove"): (lambda a: a.apply and "settings", False),
    ("undo", None): (lambda a: a.apply and "delete", False),                # it is never the sub-agent's own run
    ("project", "prepare"): (lambda a: bool(a.command or a.off) and "settings", True),          # it runs by itself from then on
    ("project", "prune"): (lambda a: a.apply and "delete", False),          # these keep a copy or can be undone
    ("project", "close"): (lambda a: a.apply and "delete", False),
    ("archive", None): (lambda a: a.apply and "delete", False),
    ("repair", None): (lambda a: a.apply and "delete", False),
    ("uninstall", None): (lambda a: a.apply and "delete", False),
    ("fresh", None): (lambda a: a.launch and "write", False),               # the same
    ("run", None): (lambda a: "cap" if _over(a) else _said_yes(a), False),
    ("batch", None): (_yes("approved"), False),
    ("way", None): (lambda a: _over(a) and "cap", False),
    ("q", "add"): (_yes("check"), False),                   # a check typed there runs as given, one from a plan does not
    ("q", "done"): (lambda a: "yes", False),
    ("q", "decide"): (lambda a: "yes", False),
    ("q", "nod"): (lambda a: "yes", False),                 # to take it back too: a piece added later would need no yes
    ("verify", None): (lambda a: (a.ok or a.dismiss or a.sample and not a.list) and "yes", False),     # --ok 0 says no
    ("mem", "accept"): (lambda a: "yes", False),            # it waits on their list by itself
    ("held", None): (_yes("ok"), False),
    ("ui", None): (lambda a: a.icon and "settings", False),       # on their desktop; what a page does goes by who opened it
}


def _connects(a) -> str:
    """What `ccx mcp add` does for the AI that is connected: look only, or start work, or work at another cap."""
    return "cap" if a.max_usd is not None else "write" if a.jobs in ("read", "write") or a.check else "settings"


def _raises(a) -> bool:
    """Does `ccx q budget` lift a limit that is there? Setting the first one, or a lower one, does not."""
    from . import queue, queuerules
    try:
        now = queue.current_budget(queuerules.root_of(a))
    except (OSError, ValueError):
        return True                                         # what is there cannot be read: rather say it once too often
    a.no_raise = now is None or a.usd <= now                 # it is held to that when it is written (`ccx q budget`)
    return not a.no_raise


def _lifts(a) -> bool:
    """Is the cap typed here (0: none) above the one that a piece it may start has now?"""
    from . import queue, queuerules
    from .config import load_config, paths
    a.no_lift = False
    try:
        items = (q := queue.load(queuerules.root_of(a)))["items"]
        one = items.get(queue.norm_id(a.retry, items)) if getattr(a, "retry", None) is not None else None
        a.no_lift = not lifts(q, [one] if one else [x for x in items.values() if queue.is_capped(x)],
                              a.max_usd, load_config(paths()), alone=bool(one))
        return not a.no_lift                                # each piece is held to that when it starts (`ccx q run`)
    except (OSError, ValueError, TypeError, AttributeError, RecursionError):
        return True                                         # as above


def _above(a) -> bool:
    """Is the cap typed here (0: none) above the one this pipeline has now?"""
    from .config import paths
    try:
        f = paths().state / "ways" / Path(a.run_id).name / "pipeline.json"          # the command itself checks the rest of it
        have = json.loads(f.read_text(encoding="utf-8"))["progress"].get("max_usd")
        a.no_lift = not have or 0 < a.max_usd <= have
        return not a.no_lift
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return True                                         # as above


def _usual(a) -> bool:
    """Does `ccx config set` lift a cap that every job here has? Pieces of a queue, and jobs that never had one named, go on with it."""
    from .config import load_config, paid_total, paths, usual_cap
    try:
        cfg = load_config(paths())
        # One that cannot be read blocks the work it holds. Restoring it needs the same agreement as raising a cap.
        have = paid_total(cfg) if a.key == "run.paid_daily_usd" else usual_cap(cfg, a.key[4:])
        return bool(have) and not 0 < float(a.value) <= have
    except (OSError, ValueError, TypeError, AttributeError):
        return True                                         # as above


USUAL = ("run.max_usd", "run.max_tokens", "run.paid_daily_usd")


def _theirs(a, what: str) -> bool:
    """Is this line, which the person is told of, one that no AI does for them, also where the person check is off: a higher
    cap for work that goes on? They are not told of that afterwards, it waits for them."""
    return what == "cap" and (a.cmd in ("q", "resume") or a.cmd == "config" and a.key in USUAL and _usual(a))


def an_ai() -> str:
    """The AI that typed this, or that is behind it as far as ccx can tell; "" for none."""
    from .lead import by_connection
    who = who_types()
    return who if who != "user" else "ai" if by_connection() else ""


NOT_YOURS = ("only the person may let work that goes on spend more than it may now, and an AI typed this ({}). An AI does not try "
             "another way and tells the person, who types it in a terminal of their own")


def _over(a) -> bool:
    """Is a cap typed for this job (0: none) above the one the job has, or for a new one above the usual one?"""
    typed = {k: v for k in ("max_usd", "max_tokens") if isinstance(v := getattr(a, k, None), (int, float))}
    if not typed or getattr(a, "dry_run", False):
        return False
    from . import ledger
    from .config import LimitWrong, load_config, paths, usual_cap
    on = getattr(a, "run_id", None) or getattr(a, "after", None)
    job_caps = a.job_caps if on else None                   # jobcost.caps_now, from where the command's options are
    try:
        p = paths()
        have = job_caps(p, ledger.load_run(p, on))[2] if on else {k: usual_cap(load_config(p), k) for k in typed}
        return any((cap := have.get(k)) and not 0 < v <= cap for k, v in typed.items())
    except LimitWrong:
        return not on                                       # nobody can tell; a job that goes on does not start with it
    except (OSError, ValueError, TypeError, AttributeError):
        return False                                        # the command itself says what is wrong there


def _later(a) -> bool:
    """Does this start a list that has the person's yes, and so may go on by itself with the same line?"""
    if a.cmd != "q" or a.q_cmd not in ("run", "resume") or a.approved or a.once or getattr(a, "retry", None) is not None:
        return False
    from . import nod, queue, queuerules
    from .config import load_config, paths
    with contextlib.suppress(OSError, ValueError):
        return ((load_config(paths()).get("run") or {}).get("go_on") in (True, "lists")
                and bool((yes := nod.standing(queue.load(queuerules.root_of(a)))) and yes.covered))
    return False


def lifts(q: dict, items: list[dict], usd: float, cfg: dict, since: float | None = None, alone: bool = False) -> bool:
    """Is the cap `usd` (0: none), said at `since` if not now, above the one that one of these pieces of `q` has?"""
    from . import queue
    from .config import usual_cap
    usual = usual_cap(cfg, "max_usd")

    def caps(it: dict) -> tuple:
        if it.get("part"):                                  # typed for the list: for all that use the same cap
            return (queue.may_cost(q, it, usual), usd) if alone else (
                queue.shared_cap(q, it, usual), queue.shared_cap(q, it, usual, usd, since))
        return usual if it.get("max_usd") is None else it["max_usd"], queue.named_cap(it, usd, since)
    have = [caps(it) for it in items]
    return any(cap and not 0 < typed <= cap for cap, typed in have)


def who_types() -> str:
    """Who typed this: CCX_LEAD can say that an AI did, not that none did (as in lead.a_person)."""
    from .lead import lead_identity
    who = lead_identity()
    return who if who != "user" else lead_identity({k: v for k, v in os.environ.items() if k != "CCX_LEAD"})


def first_change(cwd) -> None:
    """At a terminal, before a job that may be the first to change files in this project: ask whoever sits there, if it is the
    person (ccx/firstchange.py). Raises holds.Held without a yes."""
    from . import firstchange, holds, nested
    from .config import paths
    from .lead import a_person
    if not firstchange.needed(cwd):
        return
    here = a_person()
    said = None if not here and nested.inside_job(paths()) else firstchange.window(cwd)
    typed = firstchange.yes_typed(cwd) if said is None and here else None
    if said is None and typed is None:
        raise holds.Held(firstchange.stop(cwd))
    if typed is False:
        raise holds.Held("nothing was started: you did not agree that AIs change files in this project")
    if said:
        raise holds.Held(f"{firstchange.stop(cwd)}. The Windows Hello window gave no yes: {said}")
    firstchange.settle(cwd)


CAP_BG = "CCX_CAP_BG"       # to the detached half of `--bg`: the word personcheck.hand_on gave for its line


class NoAnswer(ValueError):
    """The person could not be asked, or did not answer. That is no yes, and no no either: it waits for them (`through`)."""


def ask_cap(line: str, amounts: str, goes_on: bool = False) -> None:
    """A job is to go on with a higher cap than it had, or to begin with one above what is set: the Windows Hello window asks
    first, as for the commands of TABLE, where it is switched on. ValueError without a yes. `line`: what it says there;
    `amounts`: the caps in it. `goes_on`: the job had a lower one; an AI does not lift that where no window asks."""
    from . import personcheck
    folder = os.getcwd()
    answer, why = personcheck.check("cap", line.split()[1:], folder)
    if answer not in ("off", "ok"):
        raise (ValueError if answer == "no" else NoAnswer)(
            f"nothing was started: to {WORDS['cap']} (`{line}`), the person has to agree in the Windows Hello window, and "
            + ("they did not" if answer == "no" else "they could not be asked, or nobody answered") + f" ({why}). An AI tells the "
            "person and does not try another way")
    if answer == "off" and goes_on and (who := an_ai()):
        raise NoAnswer(f"nothing was started (`{line}`): {NOT_YOURS.format(who)}")
    personcheck.passed([CAP_BG], folder, answer == "ok", amounts=amounts)


def raised_cap(p, line: str, amounts: str, goes_on: bool = False) -> None:
    """The same where the job starts (jobcost.take_over, over_usual), unless the half of the command that started this one has
    asked; and told as the commands above are. A sub-agent never gets there, it can start no work."""
    from . import personcheck
    before = personcheck.handed_on(p, [CAP_BG], os.getcwd(), CAP_BG)
    # A background --carry-on may only now know it continues a job. Letting an AI start a new one was no yes to a raise.
    if not before or before.get("amounts") != amounts or (goes_on and not before["agreed"] and an_ai()):
        ask_cap(line, amounts, goes_on)
    if (who := who_types()) != "user":
        _note(p, {"what": "cap", "short": line}, who, True)


def asked(a) -> tuple[str, bool | str] | None:
    """(which of WORDS, or "yes", this command line would do, is it one to tell the person of: also TOLD), or None: anyone
    may do it."""
    sub = getattr(a, f"{a.cmd}_cmd", None)
    does, tell = TABLE.get((a.cmd, sub)) or (lambda a: None, False)
    what = does(a)
    return (what, tell if tell == TOLD else bool(tell(a) if callable(tell) else tell)) if what else None


def through(a, argv: list[str], run) -> int:
    """`run(a)`, unless this command is the person's and a sub-agent typed it: then it is kept for them and not done."""
    typed = SimpleNamespace(**vars(a))                   # the command may fill in more, which is not part of its line
    try:
        code = _through(a, argv, run)
        if code == 0 and a.cmd in ("run", "resume"):        # its cap was asked about where the job started, if at all
            from .config import paths
            with contextlib.suppress(OSError, ValueError):
                _file(paths(), _request(typed, argv, "cap")["id"]).unlink(missing_ok=True)
        return code
    except NoAnswer:                                        # from where the job would have started (`ask_cap`)
        from .config import paths
        with contextlib.suppress(OSError):
            _keep(paths(), _request(typed, argv, "cap"), "", an_ai() or "user")
        raise


def _through(a, argv: list[str], run) -> int:
    # a grant is the person's yes: grant_actions.py checks it, against this very line (`asked` notes things in it)
    said = asked(a) if getattr(a, "grant", None) is None else None
    if not said:
        return run(a)
    from . import nested                                    # not for every command (#1686)
    from .config import paths
    from .lead import a_person
    what, tell = said
    try:
        p = paths()
    except (OSError, ValueError):                           # `ccx init --hub X --force` goes on past a config nobody can read
        if os.environ.get("CCX_DEPTH"):
            raise
        p = None
    if what == "yes" or a.cmd in ("q", "run", "resume") and _said_yes(a):
        if why := nested.inside_job(p, sure=True) if p else None:
            print(json.dumps({"ok": False, "refused": "only the person", "why": "only the person, or the AI that leads "
                              f"for them, may say yes to work or judge it, and {why}", "next": "do not try another way: "
                              "say in your result what they should decide, and why"}, ensure_ascii=False, indent=2))
            return 2
        if what == "yes":
            return run(a)
    row = _request(a, argv, what)
    why = nested.inside_job(p) if p else None
    unclear = bool(why) and why.startswith("ccx cannot tell")       # a damaged record of any job is enough for that
    again = None                                            # the detached half of `q run --bg`: the first one came through here
    if tell or getattr(a, "no_lift", False) or os.environ.get("CCX_QUEUE_BG"):      # used up also where nothing has to be asked
        from . import personcheck
        # a cap lowered since then stays. Of anything else that word says nothing
        if os.environ.get("CCX_QUEUE_BG") == personcheck.KEPT and a.cmd == "q" and a.q_cmd in ("run", "resume") and a.max_usd is not None:
            a.no_lift, tell = True, False
        if getattr(a, "no_lift", False):
            personcheck.passed(argv, row["folder"], False, no_lift=True)
        again = personcheck.handed_on(p, argv, row["folder"])
    if why and not (unclear and (again or not tell or a_person())):
        kept = _keep(p, row, why)
        print(json.dumps({
            "ok": False, "refused": "only the person", "why": f"only the person may {WORDS[what]}, and {why}",
            "kept_for_the_person": kept,
            "next": "do not try another way: go on without it, and " + (
                "say in your result that this waits for the person; `ccx now` shows it to them" if kept else
                "say in your result what you asked for and why: ccx could not write it down")}, ensure_ascii=False, indent=2))
        return 2
    if tell and tell != TOLD:                               # off unless the person has switched it on
        later = _later(a) if not again else again.get("later") is True
        answer, why = ("ok", "") if again and again["agreed"] else personcheck.check(what, argv, row["folder"], later)
        if answer not in ("off", "ok"):
            if answer != "no" and p:                        # they were not there: it waits for them
                with contextlib.suppress(OSError):
                    _keep(p, row, "", who_types())
            print(json.dumps({"ok": False, "refused": "person check", "answer": answer, "why": f"nothing was done: to {WORDS[what]}, "
                              "the person has to agree in the Windows Hello window, and " + (
                                  "they did not" if answer == "no" else "they could not be asked, or nobody answered")
                              + f" ({why})", "next": "an AI does not try another way and tells the person. The person: type it again and "
                              "agree in that window; `ccx doctor --person-check check` says what is missing; the switch is "
                              "`hello_verifier` under [security] in " + (str(p.user_tiers) if p else "the hub's tiers.toml")},
                             ensure_ascii=False, indent=2))
            return 2
        if answer == "off" and not again and _theirs(a, what) and (who := an_ai()):
            kept = False
            if p:
                with contextlib.suppress(OSError):
                    kept = _keep(p, row, "", who)
            print(json.dumps({"ok": False, "refused": "only the person", "why": f"nothing was done: {NOT_YOURS.format(who)}",
                              "kept_for_the_person": kept, "next": "tell the person what it is for" + (
                                  "; `ccx now` shows them the line to type" if kept else "")}, ensure_ascii=False, indent=2))
            return 2
        personcheck.passed(argv, row["folder"], answer == "ok", later=later)
        # for a list that goes on by itself with the same line; when it does, the yes is the one its entry has
        a.person_agreed = answer == "ok" and not (again or {}).get("by_itself")
        a.agreed_later = later                              # the window said so
    who = who_types() if tell and not again else "user"
    # now: it may be stopped by force. Not into a hub that is not there yet: `ccx init --hub X` may be about to make another
    begun = _note(p, row, who, None) if who != "user" and p and p.state.is_dir() else ""
    code = None
    try:
        code = run(a)
    finally:                                                # also when it stopped halfway: a part may be done
        if code == 0 and p:
            with contextlib.suppress(OSError):              # what waited for the person's own hand is done now
                _file(p, row["id"]).unlink(missing_ok=True)
        if who != "user":
            # nothing was done: what was written before it is not told. Where this line cannot be written, or as long as
            # a look waits for an answer ("Put it back?"), it is told as one that had not ended: once too often, not too rarely
            looked = code == LOOKED
            told_here = begun and _add(p, {"ended": begun, "ok": code == 0, "looked": looked})
            now = p
            with contextlib.suppress(OSError, ValueError):
                now = paths()                               # another hub now, after `ccx init --hub`: starts read that one
            if now and not looked and not (told_here and now.state == p.state):
                _note(now, row, who, code == 0, begun)
    return 0 if code == LOOKED else code


def leave(p, what: str, folder, argv: list[str], about: list[str], against: list[str]) -> bool:
    """An AI in the lead wants what only the person's own `ccx *argv` in this folder does, with the runs `about`: put on their list,
    with what speaks `against` it. False: it could not be."""
    from .transcript import redact_agreed
    row = _request(SimpleNamespace(cmd=argv[0], cwd=str(folder)), argv, what)
    said = [printed.one_line(redact_agreed(x), 160) for x in against[:5]]
    said += [f"{len(against) - 5} more (`ccx autonomy merge {about[0]}`)"] if len(against) > 5 else []
    return _keep(p, {**row, "about": about, "against": "; ".join(said)}, "", who_types())


def settled(p, runs: set[str]) -> None:
    """These were taken in, whatever line did it: nothing about them waits any more (`leave`). A run that went on
    from one after it was asked for is not known here: that request goes by itself after DAYS."""
    for row in waiting(p)[0]:
        if isinstance(about := row.get("about"), list) and any(isinstance(x, str) and x in runs for x in about):
            with contextlib.suppress(OSError):
                _file(p, row["id"]).unlink(missing_ok=True)


def did(line: str, ok: bool = True) -> None:
    """For a command that knows only afterwards that more can be spent now. `ok` False: it ended with an error."""
    from .config import paths
    if (who := who_types()) != "user":
        _note(paths(), {"what": "cap", "short": line}, who, ok)


def _request(a, argv: list[str], what: str) -> dict:
    """What was typed, as the person is shown it: `line` can be typed as it stands in bash, cmd and PowerShell, or is None."""
    from hashlib import sha256
    try:
        here = a.cmd == "mcp" and not getattr(a, "all", False) and a.project        # `ccx mcp` names its folder so
        folder = Path(here or getattr(a, "cwd", None) or os.getcwd()).resolve()
    except OSError:                                         # the folder it was typed in is gone
        folder = Path(".")
    words, rest = [], iter(argv)
    # the file with the task and its pictures, as they can be read from anywhere
    named = {v: str(Path(v).resolve()) if _from_here(v, True) or v[:1] == "~" else v
             for v in (*(getattr(a, k, None) for k in ("brief_file", "user_task_file", "user_words_file")), *(getattr(a, "image", None) or ()))
             if isinstance(v, str) and v != "-"}
    placed = hasattr(a, "cwd") and not (a.cmd == "run" and a.project)      # that names the folder itself
    connects = a.cmd == "mcp" and not getattr(a, "all", False)
    for x in rest:
        if (at := "--cwd" if hasattr(a, "cwd") else "--project" if a.cmd == "mcp" else "") and x.partition("=")[0] == at:
            if x == at:
                next(rest, None)
            continue
        # what the pack brings is shown to them first (argparse takes `--ye` for it too)
        if not (a.cmd == "setup" and a.restore and x.startswith("--y") and "--yes".startswith(x)):
            flag, eq, v = x.partition("=")
            if x in named and words and words[-1].startswith("--"):
                x = named[x]
            elif eq and v in named and flag.startswith("--"):
                words.append(flag)
                x = named[v]
            words += x.split("=") if re.fullmatch(r"--max-tokens=\d+", x) else [x]      # not taken for a token (`redact_agreed`)
    parts = [x if re.fullmatch(r"--?[a-z][a-z-]*(=[A-Za-z0-9._:/-]+)?", x) else printed.word(x) or (
        f'"{x}"' if x in named.values() and _same_everywhere(x) else None) for x in words]
    if placed:                                              # the person's terminal is somewhere else
        parts += ["--cwd", printed.folder(folder, "") or None]
    elif connects:
        parts += ["--project", printed.folder(folder, "") or None]
    elif any(_from_here(x.rpartition("=")[2]) for x in words) or any(
            _from_here(getattr(a, k, None) or "/", True) for k in ("hub", *(["restore"] if a.cmd == "setup" else []))):
        parts = [None]                                      # it means another place in the person's terminal
    if any(_from_here(v, True) for k in ("question_file", "context_file", "out") if (v := getattr(a, k, None))):
        parts = [None]                                      # `--cwd` does not say where these are
    if getattr(a, "brief", None) == ["-"] or getattr(a, "brief_file", None) == "-":
        parts = [None]                                      # what came with it is not in the line
    from .transcript import redact_agreed
    said = " ".join(["ccx", *words])
    shown = redact_agreed(said)
    # with a key in it, no line to copy: whole it would show the key, masked it would be another command
    line = None if None in parts or shown != said else " ".join(["ccx", *parts])
    short = [x if re.fullmatch(r"[A-Za-z0-9._:/=-]{1,60}", x) and x in shown.split() else "…" for x in words]
    return {"id": sha256(f"{said}\n{folder if placed or connects else ''}".encode("utf-8", "replace")).hexdigest()[:12], "what": what,
            "line": line, "said": printed.one_line(shown, 300), "short": " ".join(["ccx", *short[:8], *(
                ["…", *[x for x in short[8:] if x.startswith("--")][:8]] if len(short) > 8 else [])]),
            "folder": str(folder), "at": time.time()}


def _from_here(x: str, path: bool = False) -> bool:
    """Does `x` name a place by the folder it is typed in? `path`: it is one; else only what cannot be anything but that."""
    if path:
        return not re.match(r"[/\\~]|[A-Za-z]:[/\\]", x)
    return bool(re.match(r"\.\.?([/\\]|$)", x))


def _same_everywhere(name: str) -> bool:
    """Does every shell read this file's name, between double quotes, as it is written?"""
    return bool(re.fullmatch(r"[\w .,()+~=@#':/\\-]+", name)) and "\\\\" not in name and name[-1] != "\\"


def _whole(line: str) -> bool:
    """Is `line`, read back from a file, still one command as `_request` writes it?"""
    quoted = re.findall(r'"([^"]*)"', line)
    bare = re.sub(r'"[^"]*"', "", line)
    return line.startswith("ccx ") and line.count("%") < 2 and all(
        printed.inside_quotes(x) == x and not re.search("[&|<>^;]", x) and (len(x) - len(x.rstrip("\\"))) % 2 == 0 for x in quoted) and \
        all(c.isalnum() or c in " ._-/:=" for c in bare)


def _then(at) -> float:
    """A time out of a file, not one that is still to come."""
    if type(at) not in (int, float) or not 0 <= at <= time.time() + 60:
        raise ValueError("not a time")
    return at


def _file(p, rid: str) -> Path:
    return p.state / FOLDER / f"{rid}.json"


def _keep(p, row: dict, why: str, who: str = "") -> bool:
    """False: it could not be written, or too many wait already. `who`: the AI in the lead that asked; what the person typed
    needs no place in their list."""
    if who == "user":
        return False
    there = list((p.state / FOLDER).glob("*.json"))         # before reading: one that comes in meanwhile is not old
    have = waiting(p)[0]
    for f in there:
        if f.stem not in {x["id"] for x in have}:
            with contextlib.suppress(OSError):
                f.unlink()
    if len(have) >= MOST and row["id"] not in {x["id"] for x in have}:
        return False
    run = os.environ.get("CCX_PARENT_RUN") or next(iter(re.findall(r"ccx job ([\w-]+)", why)), "")
    agent = None
    if printed.plain_name(run) and "/" not in run and run.strip("."):
        from . import ledger
        with contextlib.suppress(OSError, ValueError, RecursionError, AttributeError):
            rec = ledger.read_record(p.runs / run / "run.json")
            agent = rec.get("agent") or rec.get("to")
    write_json(_file(p, row["id"]), {**row, "run": run, "who": agent if isinstance(agent, str) else who}, cache=False)
    return _file(p, row["id"]).is_file()


def waiting(p) -> tuple[list[dict], int]:
    """(what AIs asked for that waits for the person, how many files could not be read). Reads only."""
    out, bad = [], 0
    for f in sorted((p.state / FOLDER).glob("*.json")):
        try:
            row = json.loads(f.read_text(encoding="utf-8"))
            if not (row["what"] in WORDS and row["id"] == f.stem and isinstance(row["line"], str | None)
                    and (row["line"] is None or _whole(row["line"]))
                    and all(isinstance(row[k], str) for k in ("said", "folder", "who", "run"))
                    and isinstance(row.get("against", ""), str)):
                raise ValueError("not a request")
            if time.time() - _then(row["at"]) < DAYS * 86400:
                out.append(row)
        except FileNotFoundError:
            continue
        except (OSError, ValueError, KeyError, TypeError, RecursionError):
            bad += 1
    return out, bad


def _note(p, row: dict, who: str, ok: bool | None, note: str = "") -> str:
    """Its id, "" when it could not be written. `ok` None: it is about to be done; a line {"ended": id, "ok"} follows,
    with "looked" when it only showed something."""
    note = note or os.urandom(8).hex()
    done = _add(p, {"at": time.time(), "what": row["what"], "who": who, "ok": ok, "line": row["short"], "id": note})
    return note if done else ""


def _add(p, row: dict) -> bool:
    try:
        f = p.state / FOLDER / "done.jsonl"
        f.parent.mkdir(parents=True, exist_ok=True)
        with f.open("a", encoding="utf-8", newline="") as out:
            out.write(json.dumps(row) + "\n")
        return True
    except OSError:
        return False


def to_tell(p) -> list[dict]:
    """What leading AIs did in the person's place that no session's start has told yet (`told`), oldest first. This goes into
    a prompt: nothing but plain words of a command line and a tool's name. `ok` False: it ended with an error, and may have
    done a part (`ccx q accept` of two pieces, one of them refused). None: it had not ended, or was stopped by force."""
    try:
        lines = (p.state / FOLDER / "done.jsonl").read_text(encoding="utf-8", errors="replace").splitlines()
    except (OSError, ValueError):
        return []
    try:
        since = _then(json.loads((p.state / FOLDER / "told").read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError, RecursionError):
        since = 0.0
    out, ended, seen = [], {}, set()
    for x in reversed(lines):                               # how one ended is a line of its own, after it
        if len(out) == MOST:
            break
        with contextlib.suppress(ValueError, KeyError, TypeError, RecursionError):
            row = json.loads(x)
            if "ended" in row:
                ended[row["ended"]] = row["ok"] is True, row.get("looked") is True
                continue
            note = row["id"] if "id" in row else None           # an older ccx wrote none
            again = note in seen                                # how it ended could not be added at first
            if note:
                seen.add(note)
            how, looked = ended.get(note, (None, False))
            if not (again or looked) and _then(row["at"]) > since and re.fullmatch(
                    r"ccx( ([A-Za-z0-9._:/=-]{1,60}|…))+", row["line"]):
                who = row["who"] if re.fullmatch(r"[A-Za-z0-9_-]{1,30}", row["who"]) else "an AI"
                out.append({"at": row["at"], "line": row["line"], "who": who,
                            "ok": how if row["ok"] is None else row["ok"] is True})
    return out[::-1]


def told(p, rows: list[dict]) -> None:
    write_json(p.state / FOLDER / "told", max(x["at"] for x in rows))
