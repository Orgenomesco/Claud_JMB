"""Job nocturno (SPEC §7): mismo código que la web, otro punto de entrada.

``planner-job``                bucle (contenedor «job»)
``planner-job --once``         una vuelta y sale
``planner-job --rerun-today``  rehace el día de hoy (también pasadas las 12:00)
"""

from __future__ import annotations

import argparse
import os
import time as _time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from planner import rules as R
from planner.clock import Calendar, Clock, SystemClock
from planner.config import AppConfig, SettingsFile
from planner.backup import DEFAULT_KEEP, backup
from planner.events import EventLog
from planner.fsutil import atomic_write_text
from planner.log import log
from planner.model import Task
from planner.notify import Notifier, NullNotifier, load_notifier
from planner.state import StateFile, WriteLock, add_id, ids_for
from planner.store.base import Store, StoreError

ALERT_DOWN_MIN = 30


def retry_delay_min(attempts: int, rejected: bool) -> int:
    """5, 5, 5, 15, 15, 30, 30… minutos; siempre 30 si el almacén rechazó la petición (4xx)."""
    if rejected:
        return 30
    if attempts <= 3:
        return 5
    if attempts <= 5:
        return 15
    return 30


@dataclass
class Job:
    store: Store
    config: AppConfig
    clock: Clock
    state: StateFile
    settings_file: SettingsFile
    lock: WriteLock
    notifier: Notifier = field(default_factory=NullNotifier)
    events: EventLog | None = None
    heartbeat_path: Path | None = None
    backup_dir: Path | None = None
    backup_keep: int = DEFAULT_KEEP
    _store_down_since: datetime | None = field(default=None, init=False)

    # --- utilidades -------------------------------------------------------------------

    def calendar(self) -> Calendar:
        return Calendar(self.config, self.settings_file.load())

    def heartbeat(self) -> None:
        if self.heartbeat_path is not None:
            atomic_write_text(self.heartbeat_path, self.clock.now().isoformat())

    def _tasks(self) -> list[Task]:
        return [Task.from_row(r) for r in self.store.query("tasks", {"field": "status", "op": "ne",
                                                                     "value": "archived"})]

    def _apply(self, ops) -> int:
        for tid, changes in ops:
            self.store.update(tid, changes)
            self.heartbeat()
        return len(ops)

    # --- pasos ------------------------------------------------------------------------------

    def _run_step(self, step: str, ctx: R.DayCtx) -> int:
        with self.lock():
            tasks = self._tasks()
            st = self.state.load()
            if step == "a":
                carried = st.get("carried") or {}
                if carried.get("date") == ctx.today.isoformat() and carried.get("done"):
                    return 0  # ya actuó hoy: repetirlo sacaría de Hoy lo que el paso b acaba de subir
                if carried.get("date") != ctx.today.isoformat():
                    self.state.update(lambda s: s.__setitem__(
                        "carried", {"date": ctx.today.isoformat(), "ids": [], "done": False}))
                ops = R.step_a(tasks, ctx, _d(st.get("closed")))
                for tid, changes in ops:  # cada id se apunta justo después de moverlo
                    self.store.update(tid, changes)
                    self.state.update(lambda s, i=tid: add_id(s, "carried", ctx.today, i))
                    self.heartbeat()
                self.state.update(lambda s: s["carried"].__setitem__("done", True))
                return len(ops)
            if step == "b":
                return self._apply(R.step_b(tasks, ctx, keep=ids_for(st, "auto_tomorrow", ctx.today)))
            if step == "c":
                return self._apply(R.step_c(tasks, ctx))
            if step == "d":
                return self._apply(R.step_d(tasks, ctx))
            if step == "e":
                return self._apply(R.step_e(tasks, ctx))
            if step == "f":
                ops = R.step_f(tasks, ctx)
                for tid, changes in ops:
                    self.store.update(tid, changes)
                    self.state.update(lambda s, i=tid: add_id(s, "auto_tomorrow", ctx.today, i))
                    self.heartbeat()
                return len(ops)
            if step == "r":
                templates = self.settings_file.load().recurring
                recur = st.get("recur") or {}
                today_iso = ctx.today.isoformat()
                n = 0
                for tpl_id, fields in R.step_r(tasks, ctx, templates, recur):
                    last = recur.get(tpl_id) or {}
                    existing = None
                    if last.get("pending") and last.get("date") == today_iso:
                        # Un intento anterior se cortó entre apuntar y confirmar: ¿llegó a crearla?
                        existing = next(
                            (t for t in tasks if t.is_open and t.title == fields["title"]
                             and t.created is not None and ctx.cal.logical_day(t.created) == ctx.today),
                            None,
                        )
                    if existing is None:
                        self.state.update(lambda s, t=tpl_id: s.setdefault("recur", {}).__setitem__(
                            t, {"task": None, "date": today_iso, "pending": True}))
                        tid = self.store.create("tasks", fields)["id"]
                        n += 1
                    else:
                        tid = existing.id
                    self.state.update(lambda s, i=tid, t=tpl_id: s.setdefault("recur", {}).__setitem__(
                        t, {"task": i, "date": today_iso}))
                    self.heartbeat()
                return n
            if step == "h":
                return self._apply(R.step_h(tasks, ctx))
        raise ValueError(step)

    # --- una vuelta -------------------------------------------------------------------------

    def tick(self, rerun: bool = False) -> str:
        """Ejecuta (o continúa) el día si toca. Devuelve qué ha pasado (para logs y pruebas)."""
        now = self.clock.now()
        cal = self.calendar()
        today = cal.logical_day(now)
        self.heartbeat()
        if not cal.is_workday(today):
            return "off"
        if now < cal.job_time(today) and not rerun:
            return "early"
        st = self.state.ensure_installed(today)
        if st.get("installed") == today.isoformat() and not rerun:
            return "install_day"
        job = st.get("job") or {}
        if job.get("date") != today.isoformat() or rerun:
            job = {"date": today.isoformat(), "steps": [], "attempts": 0, "error": None,
                   "expired": False, "done": False, "next_retry": None, "rerun": rerun}
        elif job.get("done"):
            return "done"
        elif job.get("expired"):
            return "expired"
        if not rerun and now > cal.catchup_deadline(today):
            job["expired"] = True
            self._save_job(job)
            log("job_expired", date=today)
            return "expired"
        if job.get("next_retry") and now < datetime.fromisoformat(job["next_retry"]) and not rerun:
            return "waiting_retry"

        ctx = R.DayCtx.of(cal, today)
        self._save_job(job)
        for step in R.JOB_STEPS:
            if step in job["steps"]:
                continue
            try:
                changed = self._run_step(step, ctx)
            except StoreError as e:
                job["attempts"] += 1
                job["error"] = e.code
                delay = retry_delay_min(job["attempts"], e.rejected)
                job["next_retry"] = (now + timedelta(minutes=delay)).isoformat()
                self._save_job(job)
                log("job_failed", date=today, step=step, status=e.status, code=e.code,
                    attempt=job["attempts"], retry_min=delay)
                return "failed"
            job["steps"].append(step)
            self._save_job(job)
            log("job_step", date=today, step=step, changed=changed)
        job.update(done=True, error=None, next_retry=None, finished_at=self.clock.now().isoformat())
        self._save_job(job)
        log("job_done", date=today, rerun=rerun)
        return "done"

    def _save_job(self, job: dict[str, Any]) -> None:
        self.state.update(lambda s: s.__setitem__("job", dict(job)))

    # --- avisos ------------------------------------------------------------------------------

    def _alert(self, key: str, failing: bool) -> None:
        new = "fail" if failing else "ok"
        st = self.state.load()
        old = (st.get("alerts") or {}).get(key, "ok")
        if old == new:
            return
        sent = self.notifier.send(key, new)
        log("alert", key=key, state=new, sent=sent)
        # Si el canal está activo y el envío falló, no se da por avisado: se reintenta en la próxima vuelta.
        if sent or not getattr(self.notifier, "enabled", True):
            self.state.update(lambda s: s.setdefault("alerts", {}).__setitem__(key, new))

    def check_alerts(self) -> None:
        now = self.clock.now()
        cal = self.calendar()
        today = cal.logical_day(now)
        st = self.state.load()
        # job: a las 00:30 (cambio de día + 30 min) de un laborable no ha terminado, o caducó.
        if cal.is_workday(today) and st.get("installed") not in (None, today.isoformat()) \
                and now >= cal.alert_time(today):
            job = st.get("job") or {}
            ok = job.get("date") == today.isoformat() and bool(job.get("done"))
            self._alert("job", not ok)
        # store: sin almacén 30 min.
        if self.store.health() == "ok":
            self._store_down_since = None
            self._alert("store", False)
        else:
            self._store_down_since = self._store_down_since or now
            if now - self._store_down_since >= timedelta(minutes=ALERT_DOWN_MIN):
                self._alert("store", True)
        # auth: la web apunta desde cuándo no consigue las claves.
        since = st.get("auth_down_since")
        if since:
            if now - datetime.fromisoformat(since) >= timedelta(minutes=ALERT_DOWN_MIN):
                self._alert("auth", True)
        else:
            self._alert("auth", False)

    def housekeeping(self) -> None:
        cal = self.calendar()
        now = self.clock.now()
        today = cal.logical_day(now)
        if self.events is not None:
            for name in self.events.purge(today):
                log("events_purged", file=name)
        # Copia diaria, cuando el job del día ya ha tenido su oportunidad (00:30 con cambio a 00:00).
        if self.backup_dir is not None and now >= cal.alert_time(today):
            try:
                backup(self.config.data_dir, self.backup_dir, today, keep=self.backup_keep)
                self._alert("backup", False)
            except Exception as e:
                log("backup_failed", error=type(e).__name__)
                self._alert("backup", True)

    def loop(self, sleep: Callable[[float], None] = _time.sleep, interval_s: float = 30) -> None:
        while True:
            try:
                self.tick()
                self.check_alerts()
                self.housekeeping()
            except Exception as e:  # el bucle no muere: se registra y se sigue
                log("job_loop_error", error=type(e).__name__)
            sleep(interval_s)


def _d(v: Any) -> date | None:
    return date.fromisoformat(v) if isinstance(v, str) and v else None


def build(config: AppConfig, store: Store | None = None, clock: Clock | None = None) -> Job:
    from planner.store.sqlite import SqliteStore

    data = config.data_dir
    return Job(
        store=store or SqliteStore(data / "planner.db"),
        config=config,
        clock=clock or SystemClock(),
        state=StateFile(data),
        settings_file=SettingsFile(data / "settings.json"),
        lock=WriteLock(data),
        notifier=load_notifier(_secret_path("PLANNER_ALERT_FILE")),
        events=EventLog(data),
        heartbeat_path=data / "heartbeat",
        backup_dir=_secret_path("PLANNER_BACKUP_DIR"),
        backup_keep=int(os.environ.get("PLANNER_BACKUP_KEEP", DEFAULT_KEEP)),
    )


def _secret_path(var: str) -> Path | None:
    import os

    v = os.environ.get(var)
    return Path(v) if v else None


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Job nocturno del planificador")
    ap.add_argument("--once", action="store_true", help="una vuelta y salir")
    ap.add_argument("--rerun-today", action="store_true", help="rehacer el día de hoy")
    args = ap.parse_args(argv)
    job = build(AppConfig.from_env())
    if args.rerun_today:
        print(job.tick(rerun=True))
        return
    if args.once:
        print(job.tick())
        job.check_alerts()
        job.housekeeping()
        return
    log("job_start")
    job.loop()


if __name__ == "__main__":
    main()
