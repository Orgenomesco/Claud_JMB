"""Prueba 52 (SQLite): migraciones desde cero y desde la versión anterior, y restricciones del esquema."""

from __future__ import annotations

import sqlite3
import stat
import uuid

import pytest

from planner.store.sqlite_schema import (
    Migration,
    SchemaError,
    connect,
    load_migrations,
    migrate,
    open_store_db,
    schema_version,
)


def uid() -> str:
    return str(uuid.uuid4())


@pytest.fixture
def db(tmp_path):
    conn = open_store_db(tmp_path / "data" / "planner.db")
    yield conn
    conn.close()


def add_task(conn, **fields):
    fields.setdefault("id", uid())
    fields.setdefault("title", "t")
    cols = ", ".join(fields)
    marks = ", ".join("?" for _ in fields)
    conn.execute(f"INSERT INTO tasks ({cols}) VALUES ({marks})", list(fields.values()))
    return fields["id"]


# --- Migraciones ---------------------------------------------------------------


def test_migrations_are_contiguous():
    migs = load_migrations()
    assert [m.version for m in migs] == list(range(1, len(migs) + 1))


def test_migrate_from_scratch(tmp_path):
    path = tmp_path / "data" / "planner.db"
    conn = connect(path)
    assert schema_version(conn) == 0
    assert migrate(conn) == [m.version for m in load_migrations()]
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"tasks", "inbox"} <= tables
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    conn.close()


def test_new_db_file_is_private(tmp_path):
    path = tmp_path / "data" / "planner.db"
    open_store_db(path).close()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700


def test_migrate_twice_is_noop(tmp_path):
    path = tmp_path / "planner.db"
    conn = open_store_db(path)
    tid = add_task(conn, title="sigue aquí")
    conn.close()
    conn = connect(path)
    assert migrate(conn) == []
    assert conn.execute("SELECT title FROM tasks WHERE id=?", (tid,)).fetchone()[0] == "sigue aquí"


def test_migrate_from_previous_version_keeps_data(tmp_path):
    base = load_migrations()
    nxt = Migration(len(base) + 1, "999_extra.sql", "ALTER TABLE tasks ADD COLUMN extra TEXT;")
    conn = connect(tmp_path / "planner.db")
    migrate(conn, base)
    tid = add_task(conn, title="antes")
    assert migrate(conn, base + [nxt]) == [nxt.version]
    row = conn.execute("SELECT title, extra FROM tasks WHERE id=?", (tid,)).fetchone()
    assert (row["title"], row["extra"]) == ("antes", None)
    assert schema_version(conn) == nxt.version


def test_failed_migration_rolls_back_entirely(tmp_path):
    base = load_migrations()
    bad = Migration(
        len(base) + 1,
        "999_bad.sql",
        "ALTER TABLE tasks ADD COLUMN half TEXT;\nTHIS IS NOT SQL;\n",
    )
    conn = connect(tmp_path / "planner.db")
    migrate(conn, base)
    with pytest.raises(sqlite3.OperationalError):
        migrate(conn, base + [bad])
    assert schema_version(conn) == len(base)
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(tasks)")}
    assert "half" not in cols
    assert not conn.in_transaction


def test_newer_db_than_code_is_refused(tmp_path):
    conn = connect(tmp_path / "planner.db")
    migrate(conn)
    conn.execute(f"PRAGMA user_version = {len(load_migrations()) + 1}")
    with pytest.raises(SchemaError):
        migrate(conn)


def test_trigger_body_with_semicolons_is_one_statement():
    from planner.store.sqlite_schema import _statements

    sql = "CREATE TABLE a (x);\nCREATE TRIGGER t AFTER INSERT ON a BEGIN\n  SELECT 1;\n  SELECT 2;\nEND;\n-- fin\n"
    assert len(_statements(sql)) == 2


# --- Esquema -------------------------------------------------------------------


def test_task_defaults(db):
    tid = add_task(db)
    row = db.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()
    assert row["status"] == "not_started"
    assert row["postponed"] == 0
    assert row["day"] is None
    assert row["created"].endswith("Z") and row["last_edited"].endswith("Z")


@pytest.mark.parametrize(
    "fields",
    [
        {"title": ""},
        {"title": "x" * 501},
        {"status": "done"},
        {"day": "yesterday"},
        {"effort": "XL"},
        {"delegated_to": "x" * 101},
        {"due": "2026-13-01"},
        {"due": "02/12/2026"},
        {"mit_of": "2026-12-2"},
        {"follow_up": "mañana"},
        {"waiting_since": "2026-02-30"},
        {"completed_on": 20261202},
        {"postponed": -1},
        {"id": "corto"},
    ],
)
def test_invalid_task_values_are_rejected(db, fields):
    with pytest.raises(sqlite3.IntegrityError):
        add_task(db, **fields)


def test_valid_task_values_are_accepted(db):
    add_task(
        db,
        title="x" * 500,
        status="blocked",
        day="waiting",
        effort="L",
        delegated_to="y" * 100,
        due="2026-12-31",
        follow_up="2027-01-04",
        waiting_since="2026-12-02",
        postponed=3,
    )


def test_one_mit_per_date(db):
    add_task(db, mit_of="2026-12-02")
    with pytest.raises(sqlite3.IntegrityError):
        add_task(db, mit_of="2026-12-02")
    add_task(db, mit_of="2026-12-03")


def test_archived_task_does_not_hold_mit(db):
    old = add_task(db, mit_of="2026-12-02")
    db.execute("UPDATE tasks SET status='archived' WHERE id=?", (old,))
    add_task(db, mit_of="2026-12-02")


def test_last_edited_is_touched_on_update(db):
    tid = add_task(db, last_edited="2000-01-01T00:00:00.000Z")
    db.execute("UPDATE tasks SET title='nuevo' WHERE id=?", (tid,))
    assert db.execute("SELECT last_edited FROM tasks WHERE id=?", (tid,)).fetchone()[0] > "2026"


def test_explicit_last_edited_is_respected(db):
    tid = add_task(db)
    db.execute(
        "UPDATE tasks SET title='x', last_edited='2030-01-01T00:00:00.000Z' WHERE id=?", (tid,)
    )
    assert db.execute("SELECT last_edited FROM tasks WHERE id=?", (tid,)).fetchone()[0] == (
        "2030-01-01T00:00:00.000Z"
    )


def test_inbox_relation(db):
    nid = uid()
    db.execute("INSERT INTO inbox (id, title) VALUES (?, ?)", (nid, "nota"))
    add_task(db, title="a", inbox_source=nid)
    add_task(db, title="b", inbox_source=nid)
    linked = db.execute("SELECT count(*) FROM tasks WHERE inbox_source=?", (nid,)).fetchone()[0]
    assert linked == 2
    with pytest.raises(sqlite3.IntegrityError):
        add_task(db, inbox_source=uid())
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("DELETE FROM inbox WHERE id=?", (nid,))


@pytest.mark.parametrize("fields", [{"title": ""}, {"status": "new"}, {"notes": "x" * 10001}])
def test_invalid_inbox_values_are_rejected(db, fields):
    fields = {"id": uid(), "title": "n", **fields}
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            f"INSERT INTO inbox ({', '.join(fields)}) VALUES ({', '.join('?' for _ in fields)})",
            list(fields.values()),
        )


def test_inbox_status_may_be_empty(db):
    db.execute("INSERT INTO inbox (id, title) VALUES (?, 'n')", (uid(),))
    db.execute("INSERT INTO inbox (id, title, status) VALUES (?, 'n', 'to_triage')", (uid(),))
