"""Experimental local item book and hub-wide JSON Lines export."""
import json
from pathlib import Path

from .. import printed, progress, ui
from ..config import paths
from .common import lead_identity


def _print(item, *, details=False):
    print(printed.spaced(f"{item['id']} · version {item['version']} · {item['status']} · {item['title']}"))
    if details:
        for field in ("done_when", "next", "waiting_for", "created", "updated"):
            if item[field]:
                print(f"  {field}: {printed.spaced(item[field])}")
        for link in item["links"]:
            print(f"  {link['kind']} {printed.spaced(link['ref'])}" + ("" if link["confirmed"] else " (unconfirmed)"))


def cmd_item(a):
    p, cwd = paths(), Path.cwd()
    if a.action in ("list", "show"):
        rows = progress.items(p, ui.project_root(str(cwd)), a.item_id)
        if a.action == "show" and not rows:
            raise ValueError(f"unknown item {a.item_id}")
        for row in rows:
            if a.action == "show" or a.all or row["status"] not in ("done", "cancelled"):
                _print(row, details=a.action == "show")
        return 0
    if a.action == "add":
        fields = {"title": a.title, "done_when": a.done_when}
    elif a.action == "next":
        fields = {"next": a.text}
    elif a.action == "status":
        fields = {"status": a.status, "waiting_for": a.waiting_for}
    else:
        kind = next(k for k in progress.KINDS if getattr(a, k) is not None)
        fields = {"kind": kind, "ref": getattr(a, kind)}
    row = progress.change(p, cwd, a.action, a.item_id, fields, who=a.by or lead_identity(), expect=a.expect)
    _print(row)
    return 0


def cmd_dump(a):
    for record in progress.dump(paths()):
        print(json.dumps(record, sort_keys=True))
    return 0


def writer_options(parser):
    parser.add_argument("--expect", type=int, metavar="VERSION", help="refuse a stale item version (0 for add)")
    parser.add_argument("--by", metavar="NAME", help="item change author (default: current lead)")


def register(sub):
    item = sub.add_parser("item", help="experimental: record project intent and explicit links")
    item.set_defaults(fn=cmd_item, item_id=None)
    actions = item.add_subparsers(dest="action", required=True)
    actions.add_parser("list").add_argument("--all", action="store_true", help="include done and cancelled")
    actions.add_parser("show").add_argument("item_id", metavar="ID")
    add = actions.add_parser("add")
    add.add_argument("title")
    add.add_argument("--done-when", default="")
    writer_options(add)
    for action in ("next", "status", "link", "unlink"):
        parser = actions.add_parser(action)
        parser.add_argument("item_id", metavar="ID")
        writer_options(parser)
        if action == "next":
            parser.add_argument("text")
        elif action == "status":
            parser.add_argument("status", choices=progress.STATUSES)
            parser.add_argument("--waiting-for", default="")
        else:
            group = parser.add_mutually_exclusive_group(required=True)
            for kind in progress.KINDS:
                group.add_argument("--" + kind)
    export = sub.add_parser("progress", help="experimental: export the local item book")
    export.add_subparsers(dest="action", required=True).add_parser("dump").set_defaults(fn=cmd_dump)
