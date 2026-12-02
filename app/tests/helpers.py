from __future__ import annotations

import uuid
from datetime import date, datetime, time, timezone
from zoneinfo import ZoneInfo

from planner.clock import Calendar
from planner.config import AppConfig, CalendarRef, DayOff, Settings
from planner.model import Task
from planner.rules import DayCtx

MADRID = ZoneInfo("Europe/Madrid")

# Semana de referencia sin festivos: lunes 2027-01-11 … viernes 2027-01-15.
MON, TUE, WED, THU, FRI, SAT, SUN = (date(2027, 1, d) for d in range(11, 18))
NEXT_MON = date(2027, 1, 18)


def local(d: date, h: int = 12, m: int = 0, tz: ZoneInfo = MADRID) -> datetime:
    return datetime.combine(d, time(h, m), tzinfo=tz)


def make_cal(
    *,
    day_change: str = "04:00",
    calendars: tuple[CalendarRef, ...] = (),
    days_off: tuple[DayOff, ...] = (),
    tz: str | None = None,
) -> Calendar:
    h, m = (int(x) for x in day_change.split(":"))
    cfg = AppConfig(day_change=time(h, m))
    return Calendar(cfg, Settings(tz=tz, calendars=calendars, days_off=days_off))


def ctx_on(d: date, cal: Calendar | None = None) -> DayCtx:
    return DayCtx.of(cal or make_cal(), d)


def task(title: str = "t", **kw) -> Task:
    kw.setdefault("id", str(uuid.uuid4()))
    kw.setdefault("created", datetime(2027, 1, 1, 9, tzinfo=timezone.utc))
    return Task(title=title, **kw)

