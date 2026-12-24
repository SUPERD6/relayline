"""ccx now — a read-only project card; ccx ui — the live page and manager's board or a static snapshot (--export);
ccx demo (or ccx ui --demo) — the same page on a throwaway hub of made-up data (ccx/demo.py)."""
from __future__ import annotations

import os
import sys
from pathlib import Path

from .. import desk_seen
from ..config import paths
from .common import _out


def _serve(p, project, days: float, a) -> int:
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
    srv = ui.UI(p, project, days, port=a.port, workbench=workbench, parse=getattr(a, "parse", None))
    print(f"ccx ui: {srv.url}", flush=True)
    print(f"next: open {srv.url} in a browser" + ("" if a.no_open else " (opening it now)"), file=sys.stderr,
          flush=True)
    print(("the workbench (experimental): a reply, an accept or a return is previewed and written on a second click; "
           "nothing starts an agent" if workbench else
           "buttons that change something show their ccx command and run it on a second click")
          + "; stops on its own about a minute after the page is closed, up to 5 minutes if it was a background tab (or Ctrl+C)", file=sys.stderr, flush=True)
    if not a.no_open:
        ui.open_browser(srv.url)
    try:
        why = srv.serve()
    except KeyboardInterrupt:
        why = "Ctrl+C"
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
    if getattr(a, "demo", False):
        return cmd_demo(a)
    p = paths()
    project = Path(a.project).resolve() if a.project else None
    if changes:
        return _changes(p, project, a.days, a)
    return _serve(p, project, a.days, a)


def _story() -> bool:
    """The short run `ccx demo` begins with (demo_story.py), in a process and a folder of its own. False: the person
    ended it (Ctrl+C), so no page either."""
    import subprocess
    import tempfile
    from .. import demo
    from ..osproc import group_flags, kill_tree
    from ..runners import which
    if not which("git"):
        print("ccx demo: no git here, so the short run of two pretend AIs is left out", file=sys.stderr, flush=True)
        return True
    folder, play = tempfile.mkdtemp(prefix="ccx-story-"), None
    try:
        with subprocess.Popen([sys.executable, str(Path(__file__).parents[1] / "demo_story.py"), folder], text=True, encoding="utf-8",
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, **group_flags()) as play:
            for line in play.stdout:
                print(line, end="", file=sys.stderr, flush=True)
        if play.returncode:
            print("ccx demo: the short run broke off here; the page follows", file=sys.stderr, flush=True)
        return True
    except KeyboardInterrupt:
        print("\nccx demo: ended", file=sys.stderr, flush=True)
        if play and play.poll() is None:
            kill_tree(play.pid)
            play.wait(10)
        return False
    finally:
        demo.remove(Path(folder), owned=True)


def cmd_demo(a) -> int:
    """U6: build the demo (made-up data in the temporary folder), point this process at it, serve the page. The
    real hub and the tools' own folders are never read or written; nothing is started but the page's server."""
    from .. import demo
    if not a.export and not getattr(a, "page_only", True) and not _story():
        return 0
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
    u = sub.add_parser("ui", help="a live page on this machine: who works on what across projects, what waits "
                       "for you, quota, this month's spend; buttons run ccx commands after a second click")
    u.add_argument("--project", help="only this project folder (default: every project with recent runs)")
    u.add_argument("--no-open", action="store_true", help="print the address, don't open a browser")
    u.add_argument("--workbench", action="store_true", help="experimental: one page of every project's tasks, what "
                   "waits for you and the conversations; reply, accept or return there after a preview (nothing "
                   "starts an agent)")
    u.add_argument("--port", type=int, default=0, help="default: a random free port")
    u.add_argument("--days", type=float, default=7, help="runs from the last N days")
    u.add_argument("--export", metavar="FILE", help="write a static snapshot page instead of serving")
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
    u.add_argument("--demo", action="store_true", help="the page on made-up data (same as `ccx demo`)")
    u.add_argument("--keep", action="store_true", help="with --demo: keep the demo folder after the page closes")
    u.set_defaults(fn=cmd_ui)
    d = sub.add_parser("demo", help="see ccx in 30 seconds, no account needed: a pretend AI runs out of quota and another "
                       "finishes its job, then ccx ui with made-up projects, runs, costs and conversations; works offline",
                       description="First a short run in the terminal: two pretend AIs, the real ccx; one runs out of quota "
                       "half way, the other finishes, ccx runs the check (needs git; --page-only leaves it out). Then "
                       "build made-up projects, runs, costs and agent conversations in a temporary "
                       "folder and open them in ccx ui, the same page your own work shows on. Nothing needs an "
                       "account or the network; your hub and your tools' settings are not read or written. Buttons "
                       "that would start an agent only show their command; the rest (a verdict, undo, a handoff) "
                       "act on the demo data. The folder is deleted when the page closes (--keep or --dir keep it).")
    d.add_argument("--no-open", action="store_true", help="print the address, don't open a browser")
    d.add_argument("--page-only", action="store_true", help="only the page, without the short run before it")
    d.add_argument("--workbench", action="store_true", help="experimental: the workbench on the demo data, with "
                   "pieces to reply to, accept and return (written to the demo folder only)")
    d.add_argument("--port", type=int, default=0, help="default: a random free port")
    d.add_argument("--export", metavar="FILE", help="write a static snapshot of the demo page instead of serving")
    d.add_argument("--dir", help="build the demo in this folder and keep it: a new or empty folder, or an earlier demo folder")
    d.add_argument("--keep", action="store_true", help="keep the temporary demo folder after the page closes")
    d.set_defaults(fn=cmd_demo)
