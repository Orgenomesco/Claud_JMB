"""Fase 5: copias de seguridad y arranque de producción."""

from __future__ import annotations

import sqlite3
import stat
from datetime import date

import pytest

from planner.backup import backup, prune
from planner.main import public_origin
from planner.store.sqlite import SqliteStore
from tests.helpers import SAT, TUE, local
from tests.test_job import Recorder, make_job

D = date(2027, 1, 13)


def seed_db(data):
    s = SqliteStore(data / "planner.db")
    s.create("tasks", {"title": "Una tarea", "day": "today"})
    s.close()
    (data / "settings.json").write_text('{"tz": "Europe/Madrid"}')


def test_backup_is_consistent_and_private(tmp_path):
    data, dest = tmp_path / "data", tmp_path / "copias"
    data.mkdir()
    seed_db(data)
    out = backup(data, dest, D)
    assert out.name == "planner-2027-01-13"
    con = sqlite3.connect(out / "planner.db")
    assert con.execute("SELECT title FROM tasks").fetchone()[0] == "Una tarea"
    assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    con.close()
    assert (out / "settings.json").read_text() == '{"tz": "Europe/Madrid"}'
    assert stat.S_IMODE((out / "planner.db").stat().st_mode) == 0o600
    assert stat.S_IMODE(dest.stat().st_mode) == 0o700
    assert backup(data, dest, D) is None  # una al día
    assert backup(data, dest, D, force=True) is not None


def test_backup_while_writing(tmp_path):
    """La copia en caliente es coherente aunque la web tenga la base abierta en WAL."""
    data, dest = tmp_path / "data", tmp_path / "copias"
    data.mkdir()
    s = SqliteStore(data / "planner.db")
    for i in range(50):
        s.create("tasks", {"title": f"t{i}"})
    out = backup(data, dest, D)
    s.create("tasks", {"title": "después"})
    s.close()
    con = sqlite3.connect(out / "planner.db")
    assert con.execute("SELECT count(*) FROM tasks").fetchone()[0] == 50
    con.close()


def test_prune_keeps_last_n(tmp_path):
    for d in ("2027-01-01", "2027-01-02", "2027-01-03", "2027-01-04"):
        (tmp_path / f"planner-{d}").mkdir()
    (tmp_path / "otra-cosa").mkdir()
    assert prune(tmp_path, 2) == ["planner-2027-01-01", "planner-2027-01-02"]
    assert sorted(p.name for p in tmp_path.iterdir()) == ["otra-cosa", "planner-2027-01-03", "planner-2027-01-04"]


def test_job_makes_daily_backup_after_alert_time(tmp_path):
    data = tmp_path / "data"
    job, store, clock = make_job(data, local(TUE, 0, 10))
    seed_db(data)
    job.backup_dir = tmp_path / "copias"
    job.housekeeping()
    assert not (tmp_path / "copias").exists()  # antes de las 00:30
    clock.set(local(TUE, 0, 31))
    job.housekeeping()
    assert (tmp_path / "copias" / f"planner-{TUE.isoformat()}" / "planner.db").exists()
    clock.set(local(SAT, 12))  # también los fines de semana
    job.housekeeping()
    assert (tmp_path / "copias" / f"planner-{SAT.isoformat()}").exists()


def test_job_backup_failure_alerts(tmp_path):
    data = tmp_path / "data"
    job, store, clock = make_job(data, local(TUE, 1, 0))
    blocker = tmp_path / "copias"
    blocker.write_text("no soy una carpeta")
    job.backup_dir = blocker
    job.notifier = Recorder()
    job.housekeeping()
    assert job.notifier.sent == [("backup", "fail")]


@pytest.mark.parametrize("value", ["", "http://plan.example.org", "https://plan.example.org/app", "plan.example.org"])
def test_public_origin_required_and_https(value):
    with pytest.raises(RuntimeError):
        public_origin({"PLANNER_PUBLIC_ORIGIN": value})


def test_public_origin_ok():
    assert public_origin({"PLANNER_PUBLIC_ORIGIN": "https://plan.example.org/"}) == "https://plan.example.org"
