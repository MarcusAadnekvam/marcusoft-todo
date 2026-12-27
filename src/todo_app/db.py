"""Storage and sync.

Clients send small changes ("ops") that set fields on a list or an item, and get
back everything that changed since the revision they last saw. The last op to
arrive wins, per field. Deleting only sets a flag, so other devices learn about
it, it can be undone, and bought items can be suggested again.
"""

import math
import re
import sqlite3
import uuid
from contextlib import closing
from datetime import date
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value);
CREATE TABLE IF NOT EXISTS lists (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    kind TEXT NOT NULL,
    pos REAL NOT NULL,
    deleted INTEGER NOT NULL DEFAULT 0,
    rev INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS items (
    id TEXT PRIMARY KEY,
    list_id TEXT NOT NULL REFERENCES lists(id),
    text TEXT NOT NULL,
    done INTEGER NOT NULL DEFAULT 0,
    due TEXT,
    note TEXT,
    pos REAL NOT NULL,
    deleted INTEGER NOT NULL DEFAULT 0,
    rev INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS applied_ops (
    op_id TEXT PRIMARY KEY,
    at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS items_rev ON items(rev);
"""

DEFAULT_LISTS = [
    ("jobb", "Jobb", "todo", 1.0),
    ("personlig", "Personlig", "todo", 2.0),
    ("handleliste", "Handleliste", "shopping", 3.0),
]

ID = re.compile(r"[A-Za-z0-9-]{1,64}")


class Rejected(ValueError):
    """An op that can never succeed, so the client should drop it."""


def _text(limit):
    def check(value):
        if not isinstance(value, str) or not value.strip():
            raise Rejected("text is empty")
        value = value.strip()
        if len(value) > limit:
            raise Rejected(f"text is longer than {limit} characters")
        try:
            value.encode()
        except UnicodeEncodeError:
            raise Rejected("text has invalid characters") from None
        return value

    return check


def _id(value):
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise Rejected("invalid id")
    return value


def _flag(value):
    if not isinstance(value, bool):
        raise Rejected("expected true or false")
    return int(value)


def _pos(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise Rejected("invalid position")
    try:
        value = float(value)
    except OverflowError:
        raise Rejected("invalid position") from None
    if not math.isfinite(value):
        raise Rejected("invalid position")
    return value


def _kind(value):
    if value not in ("todo", "shopping"):
        raise Rejected("invalid list type")
    return value


def _due(value):
    if value is None:
        return None
    try:
        if date.fromisoformat(value).isoformat() != value:
            raise ValueError
    except (TypeError, ValueError):
        raise Rejected("invalid date") from None
    return value


def _note(value):
    return None if value is None else _text(5000)(value)


# type -> (table, field checks, fields a new row must have)
TYPES = {
    "list": (
        "lists",
        {"name": _text(60), "kind": _kind, "pos": _pos, "deleted": _flag},
        {"name", "kind", "pos"},
    ),
    "item": (
        "items",
        {
            "list_id": _id,
            "text": _text(500),
            "done": _flag,
            "due": _due,
            "note": _note,
            "pos": _pos,
            "deleted": _flag,
        },
        {"list_id", "text", "pos"},
    ),
}


def connect(path):
    conn = sqlite3.connect(path, isolation_level=None, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init(path):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with closing(connect(path)) as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(SCHEMA)
        conn.execute("BEGIN IMMEDIATE")
        # Databases made before items could have notes.
        if "note" not in {c["name"] for c in conn.execute("PRAGMA table_info(items)")}:
            conn.execute("ALTER TABLE items ADD COLUMN note TEXT")
        if not conn.execute("SELECT 1 FROM meta WHERE key = 'epoch'").fetchone():
            conn.execute("INSERT INTO meta VALUES ('epoch', ?)", (uuid.uuid4().hex,))
            conn.execute("INSERT INTO meta VALUES ('rev', 1)")
            conn.executemany(
                "INSERT INTO lists (id, name, kind, pos, rev) VALUES (?, ?, ?, ?, 1)",
                DEFAULT_LISTS,
            )
        conn.execute("COMMIT")


def _apply(conn, op, rev):
    if not isinstance(op.get("type"), str) or op["type"] not in TYPES:
        raise Rejected("unknown type")
    table, checks, required = TYPES[op["type"]]
    row_id = _id(op.get("id"))
    fields = op.get("fields")
    if not isinstance(fields, dict) or not fields:
        raise Rejected("no fields")
    if unknown := fields.keys() - checks.keys():
        raise Rejected(f"unknown field: {sorted(unknown)[0]}")
    values = {name: checks[name](value) for name, value in fields.items()}

    if "list_id" in values and not conn.execute(
        "SELECT 1 FROM lists WHERE id = ?", (values["list_id"],)
    ).fetchone():
        raise Rejected("the list does not exist")

    # Column names below come from TYPES, never from the request.
    values["rev"] = rev
    exists = conn.execute(f"SELECT 1 FROM {table} WHERE id = ?", (row_id,)).fetchone()
    if exists:
        sets = ", ".join(f"{name} = ?" for name in values)
        conn.execute(f"UPDATE {table} SET {sets} WHERE id = ?", (*values.values(), row_id))
        return
    if required - values.keys():
        raise Rejected("it no longer exists")
    names = ", ".join(["id", *values])
    marks = ", ".join("?" * (len(values) + 1))
    conn.execute(f"INSERT INTO {table} ({names}) VALUES ({marks})", (row_id, *values.values()))
    if op["type"] == "item":
        # Added offline to a list another device deleted: bring the list back
        # rather than lose the new item.
        conn.execute(
            "UPDATE lists SET deleted = 0, rev = ? WHERE id = ? AND deleted = 1",
            (rev, values["list_id"]),
        )


def _public(row):
    data = dict(row)
    del data["rev"]
    for flag in ("done", "deleted"):
        if flag in data:
            data[flag] = bool(data[flag])
    return data


def sync(path, epoch, since, ops):
    """Apply ops, then return every row changed after revision `since`."""
    rejected = []
    with closing(connect(path)) as conn:
        conn.execute("BEGIN IMMEDIATE" if ops else "BEGIN")
        meta = dict(conn.execute("SELECT key, value FROM meta").fetchall())
        rev = meta["rev"]
        # Another database, or an older copy restored from backup.
        reset = epoch != meta["epoch"] or since > rev

        for op in ops:
            op_id = op.get("op_id") if isinstance(op, dict) else None
            try:
                _id(op_id)
                # A retry after a lost response must not undo newer changes.
                if conn.execute(
                    "SELECT 1 FROM applied_ops WHERE op_id = ?", (op_id,)
                ).fetchone():
                    continue
                _apply(conn, op, rev + 1)
                rev += 1
                conn.execute("INSERT INTO applied_ops (op_id) VALUES (?)", (op_id,))
            except Rejected as error:
                rejected.append({"op_id": op_id, "reason": str(error)})

        if ops:
            conn.execute("UPDATE meta SET value = ? WHERE key = 'rev'", (rev,))
        start = 0 if reset else since
        lists, items = (
            [_public(r) for r in conn.execute(f"SELECT * FROM {t} WHERE rev > ?", (start,))]
            for t in ("lists", "items")
        )
        conn.execute("COMMIT")
    return {
        "epoch": meta["epoch"],
        "rev": rev,
        "reset": reset,
        "lists": lists,
        "items": items,
        "rejected": rejected,
    }
