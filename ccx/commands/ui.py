"""ccx now — a read-only project card; ccx ui — the chat page, or the overview and manager's board (--overview, --export);
ccx demo (or ccx ui --demo) — that overview on a throwaway hub of made-up data (ccx/demo.py)."""
from __future__ import annotations

import os
import sys
import threading
from importlib.util import find_spec
from pathlib import Path

from .. import desk_seen
from ..config import paths
from .common import _out


def _interface(p, inside: str | None, here=None):
    from .. import onlyperson
    from ..api import Api, Caller
    # a page that a sub-agent opened is that sub-agent, not the person
    who = onlyperson.who_types()
    return Api(p, here=here).at(Caller("ai", "subagent", Path.cwd()) if inside else Caller("person", opened_by="" if who == "user" else who))


def _opened_in(folder: str | None) -> Path | None:
    """The project the chat page is about when nothing else is said: --project, else the folder it was opened in. The icon on the
    desktop opens it in the home folder, so without --project only a folder with a mark of a project counts."""
    from .. import projects, viewdata
    root = viewdata.shown_root(folder or str(Path.cwd()))
    if folder or not root:
        return root
    marked = projects.is_one(root) and root != Path.home().resolve()
    return root if marked else None


def _chat(p, made_up: bool, inside: str | None, here=None):
    """What the chat page asks: it hears the sentence itself and passes the rest on."""
    from ..chatdesk import Page
    if made_up:
        from ..chatdesk_sample import Sample
        return Page(Sample())
    return Page(_interface(p, inside, here))


def _window(url: str) -> bool:
    from ..chatdesk_window import open_window
    return open_window(url)


def _icon() -> int:
    if find_spec("ccx.chatdesk_window") is None:
        return _not_here()
    from ..chatdesk_window import make_icon
    try:
        made = make_icon()
    except OSError as e:
        print(f"ccx ui: no icon was made: {e}", file=sys.stderr)
        return 1
    _out({"icon": str(made)})
    print("next: double-click it; delete it like any other icon", file=sys.stderr)
    return 0


def _not_here() -> int:
    """The pages can be taken out; every other command goes on without them."""
    print("ccx ui: the pages are not in this copy of ccx. Every other command works without them: ccx -h", file=sys.stderr)
    return 2


def _serve(p, project, days: float, a) -> int:
    if find_spec("ccx.ui") is None:
        return _not_here()
    from ..nested import inside_job
    from .. import ui            # the web UI (http.server, email, ssl): only for the page, not to register (#1686)
    workbench = getattr(a, "workbench", False)
    if workbench and a.export:
        print("--workbench is a live page only: use --export without it for a snapshot", file=sys.stderr)
        return 2
    if a.export:
        out = ui.export(p, Path(a.export), project, days)
        _out({"snapshot": str(out)})
        print(f"next: open {out} in a browser", file=sys.stderr, flush=True)
        return 0
    chat, made_up = getattr(a, "chat", False), getattr(a, "demo", False)          # `ccx demo` has no --chat
    here = _opened_in(getattr(a, "project", None)) if chat and not made_up else None
    quiet = sys.stderr is None            # opened from the desktop icon: no terminal to say anything in
    if quiet:
        try:
            p.state.mkdir(parents=True, exist_ok=True)
            sys.stdout = sys.stderr = open(p.state / "ui-window.log", "w", encoding="utf-8", buffering=1)
        except OSError:
            pass
    inside = None if chat and made_up else inside_job(p, sure=True)         # asked now: later whoever opened it may be gone
    parse = getattr(a, "parse", None)

    def overview():
        return ui.UI(p, project, days, parse=parse, inside=inside, api=lambda: _interface(p, inside))
    srv = ui.UI(p, project, days, port=a.port, workbench=workbench, chat=chat, parse=parse, inside=inside, made_up=made_up,
                api=lambda: _chat(p, made_up, inside, here) if chat else _interface(p, inside), overview=overview if chat and not made_up else None)
    at = srv.url.partition("#")[0] if quiet else srv.url      # a file that stays gets the bare address: the page is opened from here
    print(f"ccx ui: {at}", flush=True)
    kind = "" if chat else " --workbench" if workbench else " --overview"
    print(f"next: if no window opened, click the icon again, or type ccx ui{kind} in a terminal" if quiet else
          f"next: open {at} in a browser" + ("" if a.no_open else " (opening it now)"), file=sys.stderr, flush=True)
    print(("the chat page on made-up data: nothing there starts an AI or costs anything" if chat and made_up else
           "the chat page (experimental): a job starts, and uses your quota, once you have seen who would do it and clicked; "
           "the page with every project and number is behind its Overview button, or ccx ui --overview" if chat else
           "the workbench (experimental): a reply, an accept or a return is previewed and written on a second click; "
           "nothing starts an agent" if workbench else
           "buttons that change something show their ccx command and run it on a second click")
          + "; stops on its own about a minute after the page is closed, up to 5 minutes if it was a background tab (or Ctrl+C)", file=sys.stderr, flush=True)
    if not a.no_open and not (getattr(a, "window", False) and _window(srv.once())):
        ui.open_browser(srv.once())
    over = threading.Event()
    if not made_up and not inside:
        from ..listwake import while_open
        threading.Thread(target=while_open, args=(p, over), name="ccx-listwake", daemon=True).start()
    try:
        why = srv.serve()
    except KeyboardInterrupt:
        why = "Ctrl+C"
    over.set()
    print(f"ccx ui: stopped ({why})", file=sys.stderr, flush=True)
    return 0


def _changes(p, project, days: float, a) -> int:
    """A named reader never reads or advances the person's last-look position."""
    from .. import desk_events, desk_reader
    if a.reader:
        out = desk_reader.report(p, project, days, reader=a.reader, seen=a.seen, ack=a.ack, offset=a.offset, limit=a.limit)
    else:
        index = desk_events.collect(p, project, days)
        out = desk_seen.report(p, index, days, seen=a.seen, offset=a.offset, limit=a.limit)
    try:
        _out(out)
    except UnicodeEncodeError:  # Unpaired surrogates can occur in the text of a question.
        import json
        print(json.dumps(out, indent=2))
    if out.get("mark_error") == "UnknownEvent":
        print("ccx ui: event_id is stale or outside this query; nothing was marked", file=sys.stderr)
        return 1
    if out.get("mark_error"):
        print(f"ccx ui: could not write the position of what was last seen ({out['mark_error']}); nothing was marked",
              file=sys.stderr)
        return 1
    return 0


def _for_agents() -> bool:
    """`ui.agent_friendly` is on: it changes the overview's home page, and the chat page takes no click then. So it opens that one."""
    from ..config import load_config
    try:
        return load_config(paths()).get("ui", {}).get("agent_friendly") is True
    except (OSError, ValueError, TypeError, AttributeError):
        return False


def cmd_ui(a) -> int:
    from .. import desk_reader
    changes, seen = getattr(a, "changes", False), getattr(a, "seen", False)
    a.reader, a.ack = getattr(a, "reader", None), getattr(a, "ack", None)
    if a.reader is not None and (not changes or not desk_reader.NAME.fullmatch(a.reader)):
        print("--reader needs --changes and a name of 1-64 ASCII letters, digits, dots, dashes or underscores "
              "starting with a letter or digit", file=sys.stderr)
        return 2
    if a.ack is not None and (not a.reader or seen or not desk_reader.EVENT.fullmatch(a.ack)):
        print("--ack needs --changes --reader NAME and one event_id, without --seen", file=sys.stderr)
        return 2
    if seen and not changes:
        print("--seen goes with --changes", file=sys.stderr)
        return 2
    given = getattr(a, "offset", None) is not None or getattr(a, "limit", None) is not None
    if given and not changes:
        print("--offset and --limit go with --changes", file=sys.stderr)
        return 2
    a.offset = getattr(a, "offset", None) or 0
    a.limit = desk_seen.SHOWN if getattr(a, "limit", None) is None else a.limit
    if changes and (a.offset < 0 or a.limit < 0):
        print("--offset and --limit are not negative (--limit 0 lists all)", file=sys.stderr)
        return 2
    if changes and (a.export or getattr(a, "demo", False) or getattr(a, "workbench", False)):
        print("--changes only prints: it goes with --project and --days, not --export, --demo or --workbench",
              file=sys.stderr)
        return 2
    other = changes or a.export or getattr(a, "workbench", False) or getattr(a, "overview", False)
    if getattr(a, "chat", False) and other:
        print("--chat is a live page of its own: use it without --changes, --export, --workbench or --overview", file=sys.stderr)
        return 2
    if getattr(a, "overview", False) and (changes or getattr(a, "workbench", False)):
        print("--overview is a page of its own: use it without --changes or --workbench", file=sys.stderr)
        return 2
    alone = getattr(a, "window", False) or getattr(a, "icon", False)
    if alone and (other or getattr(a, "demo", False) and not getattr(a, "chat", False)):
        print("--window and --icon go with the chat page", file=sys.stderr)
        return 2
    a.chat = getattr(a, "chat", False) or bool(alone) or not (other or getattr(a, "demo", False) or isinstance(a.days, float) or _for_agents())          # the default is an int: 7 that was typed asks for the overview too
    if a.chat:
        if getattr(a, "project", None) and not Path(a.project).is_dir():
            print(f"--project: no such folder: {a.project} (add --overview to see what was done there)", file=sys.stderr)
            return 2
        if getattr(a, "icon", False):
            return _icon()
        project = Path(a.project).resolve() if a.project else None                # for the overview that is opened from it
        return _serve(paths(), project, a.days, a)       # with --demo its data is in memory: no demo folder, and the hub is not read
    if getattr(a, "demo", False):
        return cmd_demo(a)
    p = paths()
    project = Path(a.project).resolve() if a.project else None
    if changes:
        return _changes(p, project, a.days, a)
    return _serve(p, project, a.days, a)


def cmd_demo(a) -> int:
    """U6: build the demo (made-up data in the temporary folder), point this process at it, serve the page. The
    real hub and the tools' own folders are never read or written; nothing is started but the page's server."""
    from .. import demo
    given = getattr(a, "dir", None)
    base = Path(given).resolve() if given else demo.new_base()
    try:
        p = demo.build(base)
        if getattr(a, "workbench", False) and not a.export:
            demo.seed_workbench(p)             # two more pieces to practise accepting on; the plain demo is unchanged
        os.environ.update(demo.env(base))      # this process and the commands its buttons run stay in the demo
        print(f"ccx demo: made-up data in {base} (marked as demo data on the page; your hub and tools are untouched)",
              file=sys.stderr, flush=True)
        return _serve(p, None, 7, a)
    finally:                                   # an export needs no folder afterwards; a failed build leaves none
        if not given and not getattr(a, "keep", False):
            if not demo.remove(base, owned=True):
                print(f"ccx demo: could not delete {base}: delete it by hand", file=sys.stderr, flush=True)
        elif base.exists():
            print(f"ccx demo: kept {base}", file=sys.stderr, flush=True)


def cmd_notify(a) -> int:
    from .. import notify
    return notify.run(paths(), once=a.once)


def cmd_now(a) -> int:
    import json
    from .. import now
    card = now.collect(paths(), Path.cwd(), offline=a.offline, refresh=a.refresh)
    if a.json:
        print(json.dumps(card, indent=2))  # escape even a lone surrogate in an agent's text
    else:
        print(now.render(card, a.all))
    return 0


def register(sub) -> None:
    n = sub.add_parser("notify", help="experimental: silent local desktop notifications (off by default)",
                       description="Watch local records until Ctrl+C. Set enabled = true under [notify] in "
                       "<hub>/ccx/tiers.toml first. The first scan establishes a baseline.")
    n.add_argument("--once", action="store_true", help="scan once and exit, keeping held events for next time")
    n.set_defaults(fn=cmd_notify)
    n = sub.add_parser("now", help="experimental: show open work in this project, read-only")
    n.add_argument("--all", action="store_true", help="show every item without the short card's length limit")
    n.add_argument("--json", action="store_true", help="print all items as JSON")
    network = n.add_mutually_exclusive_group()
    network.add_argument("--offline", action="store_true", help="use only cached GitHub PRs, never start gh")
    network.add_argument("--refresh", action="store_true", help="refresh GitHub PRs before the five-minute cache expires")
    n.set_defaults(fn=cmd_now)
    u = sub.add_parser("ui", help="a page on this machine: say what you want done and see who is doing what; its Overview "
                       "button leads to every project, quota and spend",
                       description="Opens the chat page (experimental): one box to say what you want done, and one screen of who is doing what. "
                       "The overview (who works on what across projects, what waits for you, quota, this month's spend) is behind "
                       "its Overview button. --overview, --days, --demo and --export open or write the overview itself.")
    u.add_argument("--project", help="the project a new job goes to unless you name another; on the overview, only this "
                   "project folder (default: every project with recent runs)")
    u.add_argument("--no-open", action="store_true", help="print the address, don't open a browser")
    u.add_argument("--workbench", action="store_true", help="experimental: one page of every project's tasks, what "
                   "waits for you and the conversations; reply, accept or return there after a preview (nothing "
                   "starts an agent)")
    u.add_argument("--overview", action="store_true", help="open the overview instead of the chat page: who works on what across "
                   "projects, what waits for you, quota, this month's spend; buttons run ccx commands after a second click")
    u.add_argument("--chat", action="store_true", help="the chat page (experimental), which opens without it too; with --demo on made-up "
                   "data, where no AI starts")
    u.add_argument("--window", action="store_true", help="open the chat page as a window of its own (Chrome or Edge; without one, a tab)")
    u.add_argument("--icon", action="store_true", help="put an icon on the desktop that opens the chat page in that window, and stop (Windows)")
    u.add_argument("--port", type=int, default=0, help="default: a random free port")
    u.add_argument("--days", type=float, default=7, help="the overview with the runs of the last N days (default 7)")
    u.add_argument("--export", metavar="FILE", help="write a static snapshot of the overview instead of serving")
    u.add_argument("--changes", action="store_true", help="experimental: print as JSON what is new since this machine's last "
                   "look (a new piece, a changed check, files or verdict), 10 at a time (--offset for the next page); reads "
                   "only, serves nothing")
    u.add_argument("--offset", type=int, default=None, help="with --changes: skip the first N items (the next page; the "
                   "output says which --offset follows)")
    u.add_argument("--limit", type=int, default=None, help="with --changes: items per page (0 = all; "
                   f"default {desk_seen.SHOWN})")
    u.add_argument("--reader", metavar="NAME", help="experimental: with --changes, read this name's own feed on this "
                   "machine, separate from the person and other names. Only --seen or --ack writes receipts.")
    u.add_argument("--ack", metavar="EVENT_ID", help="with --changes --reader NAME: acknowledge just this current event "
                   "in the selected projects and days, even if on another page")
    u.add_argument("--seen", action="store_true", help="with --changes: after the list was shown to the person, move "
                   "this machine's last-look position for the items listed by this call (with --reader, only for that name)")
    u.add_argument("--demo", action="store_true", help="the overview on made-up data (same as `ccx demo`)")
    u.add_argument("--keep", action="store_true", help="with --demo: keep the demo folder after the page closes")
    u.set_defaults(fn=cmd_ui)
    d = sub.add_parser("demo", help="see ccx ui in 30 seconds, no account needed: made-up projects, runs, costs "
                       "and conversations in a temporary folder, shown on the same page; works offline",
                       description="Build made-up projects, runs, costs and agent conversations in a temporary "
                       "folder and open the overview on them, the page that ccx ui --overview shows of your own work. Nothing needs an "
                       "account or the network; your hub and your tools' settings are not read or written. Buttons "
                       "that would start an agent only show their command; the rest (a verdict, undo, a handoff) "
                       "act on the demo data. The folder is deleted when the page closes (--keep or --dir keep it).")
    d.add_argument("--no-open", action="store_true", help="print the address, don't open a browser")
    d.add_argument("--workbench", action="store_true", help="experimental: the workbench on the demo data, with "
                   "pieces to reply to, accept and return (written to the demo folder only)")
    d.add_argument("--port", type=int, default=0, help="default: a random free port")
    d.add_argument("--export", metavar="FILE", help="write a static snapshot of the demo page instead of serving")
    d.add_argument("--dir", help="build the demo in this folder and keep it: a new or empty folder, or an earlier demo folder")
    d.add_argument("--keep", action="store_true", help="keep the temporary demo folder after the page closes")
    d.set_defaults(fn=cmd_demo)
