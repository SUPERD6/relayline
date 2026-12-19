"""Local intent and explicit references. Evidence belongs to the original records."""
from __future__ import annotations

import json
import os
import sqlite3
import uuid
from contextlib import closing, contextmanager
from datetime import date, datetime, timezone
from pathlib import Path

from . import ui

STATUSES = ("open", "active", "waiting", "waiting-for-you", "done", "cancelled")
KINDS = ("run", "queue", "task", "session", "pr")
TIMEOUT = 1.0
SCHEMA_VERSION = 1
SCHEMA = (
    """CREATE TABLE metadata(schema_version INTEGER NOT NULL)""",
    """CREATE TABLE projects(id TEXT PRIMARY KEY, name TEXT NOT NULL,
                             issue_generation INTEGER NOT NULL DEFAULT 0)""",
    """CREATE TABLE project_paths(path TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects)""",
    f"""CREATE TABLE items(project_id TEXT NOT NULL REFERENCES projects, id TEXT NOT NULL,
            title TEXT NOT NULL, done_when TEXT NOT NULL, status TEXT NOT NULL CHECK(status IN {STATUSES}),
            next TEXT NOT NULL DEFAULT '', waiting_for TEXT NOT NULL DEFAULT '', version INTEGER NOT NULL,
            created TEXT NOT NULL, updated TEXT NOT NULL, PRIMARY KEY(project_id,id))""",
    f"""CREATE TABLE links(project_id TEXT NOT NULL, item_id TEXT NOT NULL,
            kind TEXT NOT NULL CHECK(kind IN {KINDS}), ref TEXT NOT NULL,
            confirmed INTEGER NOT NULL CHECK(confirmed IN (0,1)),
            PRIMARY KEY(project_id,item_id,kind,ref), FOREIGN KEY(project_id,item_id) REFERENCES items)""",
    # Refused changes may refer to an item that does not exist.
    """CREATE TABLE changes(seq INTEGER PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects,
            item_id TEXT NOT NULL, who TEXT NOT NULL, at TEXT NOT NULL, action TEXT NOT NULL,
            fields TEXT NOT NULL, version_read INTEGER NOT NULL, expected INTEGER,
            accepted INTEGER NOT NULL, reason TEXT)""",
)


class BookError(RuntimeError):
    pass


def _readonly(path):
    return sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True, timeout=TIMEOUT)


def _backup(path, *, schema=False):
    """Writer already holds BEGIN IMMEDIATE. A second reader sees the last commit.

    Never run backup on the connection with a write transaction: it would wait on itself.
    Publish only a closed, complete snapshot.
    """
    folder = path.parent / "backups"
    stamp = date.today().strftime("%Y%m%d")
    target = folder / (f"progress-before-v{SCHEMA_VERSION}.sqlite3" if schema else f"progress-{stamp}.sqlite3")
    if target.is_file():
        return
    folder.mkdir(exist_ok=True)
    temp = folder / f".{uuid.uuid4().hex}.tmp"
    try:
        with closing(_readonly(path)) as source, closing(sqlite3.connect(temp, timeout=TIMEOUT)) as dest:
            source.backup(dest)
        temp.replace(target)
    finally:
        temp.unlink(missing_ok=True)
    for old in sorted(folder.glob("progress-" + "[0-9]" * 8 + ".sqlite3"))[:-7]:
        old.unlink()


def _schema(db, path, write):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table'").fetchone():
        if not write:
            raise BookError("uninitialized item book")
        # Bootstrap the empty schema before making the first daily, restorable snapshot.
        for statement in SCHEMA:
            db.execute(statement)
        db.execute("INSERT INTO metadata VALUES (?)", (SCHEMA_VERSION,))
        db.commit()
        db.execute("BEGIN IMMEDIATE")
    version = db.execute("SELECT schema_version FROM metadata").fetchone()
    if version is None or version[0] != SCHEMA_VERSION:
        if write and version and version[0] < SCHEMA_VERSION:
            _backup(path, schema=True)  # before any future migration
        raise BookError("unsupported item book schema")


@contextmanager
def _book(p, *, write=False):
    path = p.state / "progress.sqlite3"
    if write:
        path.parent.mkdir(parents=True, exist_ok=True)
    else:
        try:
            # Even mode=ro may create -shm and -wal for a database switched
            # to WAL outside ccx. The SQLite header's read/write versions
            # (bytes 18 and 19) are both 1 for a rollback journal.
            with path.open("rb") as stream:
                if stream.read(20)[18:] != b"\x01\x01":
                    raise BookError("unsupported item book format")
        except FileNotFoundError:
            yield None
            return
    with closing(sqlite3.connect(path, timeout=TIMEOUT) if write else _readonly(path)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA temp_store=MEMORY")
        if write and db.execute("PRAGMA journal_mode").fetchone()[0] != "delete":
            raise BookError("expected a rollback journal")
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        _schema(db, path, write)
        if write:
            _backup(path)
        yield db
        if write:
            db.commit()


def _project(db, root, *, create=False):
    main = ui.shown_project(root)
    key = os.path.normcase(str(main))
    found = db.execute("SELECT project_id FROM project_paths WHERE path=?", (key,)).fetchone()
    if not create:
        return found[0] if found else None
    pid = found[0] if found else uuid.uuid4().hex
    if not found:
        db.execute("INSERT INTO projects(id,name) VALUES (?,?)", (pid, main.name or key))
        db.execute("INSERT INTO project_paths VALUES (?,?)", (key, pid))
    if root != main:
        db.execute("INSERT OR IGNORE INTO project_paths VALUES (?,?)", (os.path.normcase(str(root)), pid))
    return pid


def _items(db, pid, item_id=None):
    params = (pid,) if item_id is None else (pid, item_id)
    item_sql = """SELECT project_id,id,title,done_when,status,next,waiting_for,version,created,updated
                  FROM items WHERE project_id=?"""
    link_sql = "SELECT item_id,kind,ref,confirmed FROM links WHERE project_id=?"
    if item_id is not None:
        item_sql += " AND id=?"
        link_sql += " AND item_id=?"
    items = {}
    for row in db.execute(item_sql + " ORDER BY length(id),id", params):
        if row["status"] not in STATUSES or any(isinstance(v, bytes) for v in row):
            raise BookError("invalid item record")
        items[row["id"]] = dict(row, links=[])
    for row in db.execute(link_sql + " ORDER BY kind,ref", params):
        if row["kind"] not in KINDS or not isinstance(row["ref"], str) or row["confirmed"] not in (0, 1):
            raise BookError("invalid item link")
        items[row["item_id"]]["links"].append(
            {"kind": row["kind"], "ref": row["ref"], "confirmed": bool(row["confirmed"])})
    return list(items.values())


def items(p, root: Path, item_id=None):
    try:
        with _book(p) as db:
            if db is None or not (pid := _project(db, root)):
                return []
            return _items(db, pid, item_id)
    except (OSError, sqlite3.Error, KeyError, TypeError, ValueError) as exc:
        raise BookError("item book unreadable") from exc


def dump(p):
    """One consistent snapshot, including refusals and all projects in this hub."""
    order = {"metadata": "schema_version", "projects": "id", "project_paths": "path",
             "items": "project_id,length(id),id", "links": "project_id,item_id,kind,ref", "changes": "seq"}
    try:
        with _book(p) as db:
            if db is None:
                return
            for table, keys in order.items():
                for row in db.execute(f"SELECT * FROM {table} ORDER BY {keys}"):
                    record = dict(row, table=table)
                    if table == "changes":
                        record["fields"] = json.loads(record["fields"])
                    yield record
    except (OSError, sqlite3.Error, ValueError) as exc:
        raise BookError("item book unreadable") from exc


def _apply(db, pid, iid, action, fields, stamp):
    if action == "add":
        db.execute("""INSERT INTO items(project_id,id,title,done_when,status,version,created,updated)
                      VALUES (?,?,?,?,'open',1,?,?)""",
                   (pid, iid, fields["title"], fields["done_when"], stamp, stamp))
        return
    if action in ("link", "unlink"):
        key = (pid, iid, fields["kind"], fields["ref"])
        if action == "link":
            db.execute("""INSERT INTO links(project_id,item_id,kind,ref,confirmed) VALUES (?,?,?,?,1)
                          ON CONFLICT DO UPDATE SET confirmed=1""", key)
        else:
            db.execute("DELETE FROM links WHERE project_id=? AND item_id=? AND kind=? AND ref=?", key)
    elif action == "next":
        db.execute("UPDATE items SET next=? WHERE project_id=? AND id=?", (fields["next"], pid, iid))
    elif action == "status":
        db.execute("UPDATE items SET status=?,waiting_for=? WHERE project_id=? AND id=?",
                   (fields["status"], fields["waiting_for"], pid, iid))
    else:
        raise ValueError("unknown item action")
    db.execute("UPDATE items SET version=version+1,updated=? WHERE project_id=? AND id=?", (stamp, pid, iid))


def change(p, cwd, action, item_id, fields, *, who, expect=None):
    """One gate for every writer, including run --item. Commit a refusal before raising."""
    try:
        root = ui.project_root(str(cwd))
        with _book(p, write=True) as db:
            pid = _project(db, root, create=True)
            if action == "add":
                # No deletes: cancelled and done items retain their numbers.
                count = db.execute("SELECT count(*) FROM items WHERE project_id=?", (pid,)).fetchone()[0]
                item_id = f"i{count + 1}"
            row = db.execute("SELECT version FROM items WHERE project_id=? AND id=?", (pid, item_id)).fetchone()
            version = row[0] if row else 0
            stamp = datetime.now(timezone.utc).isoformat()
            reason = None
            if expect is not None and expect != version:
                reason = f"expected version {expect}, found {version}"
            elif not row and action != "add":
                reason = f"unknown item {item_id}"
            elif action == "add" and not fields["title"].strip():
                reason = "empty title"
            elif action in ("link", "unlink") and not fields["ref"].strip():
                reason = "empty reference"
            elif action in ("link", "unlink") and fields["kind"] == "pr" and not (
                    fields["ref"].isascii() and fields["ref"].isdecimal() and fields["ref"].strip("0")):
                reason = "expected a positive PR number"
            else:
                _apply(db, pid, item_id, action, fields, stamp)
                result, = _items(db, pid, item_id)
            db.execute("""INSERT INTO changes(project_id,item_id,who,at,action,fields,version_read,expected,accepted,reason)
                          VALUES (?,?,?,?,?,?,?,?,?,?)""",
                       (pid, item_id, who, stamp, action, json.dumps(fields), version, expect, reason is None, reason))
    except (OSError, sqlite3.Error, BookError, ValueError, OverflowError, TypeError, KeyError) as exc:
        raise BookError(f"not recorded: {exc}") from exc
    if reason:
        raise BookError(f"not recorded: {reason}")
    return result
