"""Reloj inyectable y calendario: día lógico, laborables, festivos y días libres (SPEC §2, §7.2)."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
from typing import Iterable, Protocol
from zoneinfo import ZoneInfo

import holidays

from planner.config import AppConfig, CalendarRef, Settings
from planner.i18n import weekday_name, word

_SEARCH_LIMIT = 400  # días; más que suficiente aunque haya días libres largos


class Clock(Protocol):
    def now(self) -> datetime:
        """Instante actual, con zona horaria (UTC)."""


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(timezone.utc)


class FixedClock:
    """Reloj congelado para las pruebas. Acepta una fecha-hora con zona."""

    def __init__(self, at: datetime):
        if at.tzinfo is None:
            raise ValueError("FixedClock necesita una fecha-hora con zona")
        self._now = at.astimezone(timezone.utc)

    def now(self) -> datetime:
        return self._now

    def set(self, at: datetime) -> None:
        self.__init__(at)

    def advance(self, **kw: float) -> None:
        self._now += timedelta(**kw)


@lru_cache(maxsize=256)
def _holiday_dates(country: str, subdiv: str | None, year: int) -> frozenset[date]:
    return frozenset(holidays.country_holidays(country, subdiv=subdiv, years=year).keys())


def holiday_names(cal: CalendarRef, year: int) -> dict[date, str]:
    return dict(holidays.country_holidays(cal.country, subdiv=cal.subdiv, years=year, language="es"))


class Calendar:
    def __init__(self, config: AppConfig, settings: Settings | None = None):
        settings = settings or Settings()
        self.config = config
        self.settings = settings
        self.tz_name = settings.tz or config.default_tz
        self.tz = ZoneInfo(self.tz_name)
        self.calendars: tuple[CalendarRef, ...] = (
            settings.calendars
            if settings.calendars is not None
            else tuple(CalendarRef(c, s) for c, s in config.default_calendars)
        )
        self.days_off = settings.days_off

    # --- tipos de día ------------------------------------------------------------

    def is_holiday(self, d: date) -> bool:
        return any(d in _holiday_dates(c.country, c.subdiv, d.year) for c in self.calendars)

    def is_day_off(self, d: date) -> bool:
        return any(o.contains(d) for o in self.days_off)

    def is_off(self, d: date) -> bool:
        """Festivo o día libre (los fines de semana no cuentan aquí)."""
        return self.is_holiday(d) or self.is_day_off(d)

    def is_workday(self, d: date) -> bool:
        return d.weekday() in self.config.workdays and not self.is_off(d)

    def next_workday(self, d: date) -> date:
        for i in range(1, _SEARCH_LIMIT):
            c = d + timedelta(days=i)
            if self.is_workday(c):
                return c
        raise RuntimeError("no hay laborables en el próximo año")

    def prev_workday(self, d: date) -> date:
        for i in range(1, _SEARCH_LIMIT):
            c = d - timedelta(days=i)
            if self.is_workday(c):
                return c
        raise RuntimeError("no hay laborables en el último año")

    def off_dates(self, start: date, end: date) -> list[date]:
        """Festivos y días libres en [start, end] (para que el navegador descuente lo mismo)."""
        out, d = [], start
        while d <= end:
            if self.is_off(d):
                out.append(d)
            d += timedelta(days=1)
        return out

    def count_counted_days(self, after: date, until: date) -> int:
        """Días en (after, until] que no son festivo ni día libre (los fines de semana sí cuentan)."""
        n, d = 0, after + timedelta(days=1)
        while d <= until:
            if not self.is_off(d):
                n += 1
            d += timedelta(days=1)
        return n

    # --- tiempo ------------------------------------------------------------------

    def local(self, now: datetime) -> datetime:
        return now.astimezone(self.tz)

    def logical_day(self, now: datetime) -> date:
        """Antes de la hora de cambio de día, sigue siendo el día anterior."""
        loc = self.local(now)
        d = loc.date()
        if loc.time() < self.config.day_change:
            d -= timedelta(days=1)
        return d

    def at(self, d: date, t: time, plus_min: int = 0) -> datetime:
        """Instante (UTC) de la hora local ``t`` (+ minutos) del día lógico ``d``.

        Si la hora de cambio de día es posterior a ``t`` (p. ej. cambio 04:00 y las 02:00),
        se refiere a la madrugada del día natural siguiente.
        """
        wall = datetime.combine(d, t) + timedelta(minutes=plus_min)
        if t < self.config.day_change:
            wall += timedelta(days=1)
        return wall.replace(tzinfo=self.tz).astimezone(timezone.utc)

    def day_start(self, d: date) -> datetime:
        return self.at(d, self.config.day_change)

    def job_time(self, d: date) -> datetime:
        return self.at(d, self.config.day_change, self.config.job_delay_min)

    def web_alert_time(self, d: date) -> datetime:
        return self.at(d, self.config.day_change, self.config.web_alert_delay_min)

    def alert_time(self, d: date) -> datetime:
        return self.at(d, self.config.day_change, self.config.alert_delay_min)

    def catchup_deadline(self, d: date) -> datetime:
        return self.at(d, self.config.catchup_until)

    def local_date_of(self, instant: datetime) -> date:
        """Día lógico de una marca de tiempo del almacén (``created``, ``last_edited``)."""
        return self.logical_day(instant)

    # --- textos --------------------------------------------------------------------

    def next_label(self, today: date) -> str:
        nxt = self.next_workday(today)
        if nxt == today + timedelta(days=1):
            return word(self.config.lang, "tomorrow")
        return weekday_name(self.config.lang, nxt.weekday())

    def week_monday(self, d: date) -> date:
        return d - timedelta(days=d.weekday())

    def iter_days(self, start: date, end: date) -> Iterable[date]:
        d = start
        while d <= end:
            yield d
            d += timedelta(days=1)
