"""Configuración fija (despliegue) y ajustes del usuario (`data/settings.json`, SPEC §3.3 y §7.2)."""

from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass, field
from datetime import date, time
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import holidays

from planner.fsutil import atomic_write_text

MAX_DAYS_OFF_RANGE = 92
MAX_LABEL = 100
MAX_RECURRING = 100
FREQS = ("workday", "weekly", "monthly")
_TIME = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


def parse_hhmm(value: str) -> time:
    m = _TIME.match(value)
    if not m:
        raise ValueError(f"hora no válida: {value!r} (formato HH:MM)")
    return time(int(m.group(1)), int(m.group(2)))


@dataclass(frozen=True)
class AppConfig:
    """Lo que decide el despliegue (DECISIONS.md P8–P9); no se cambia desde la web."""

    default_tz: str = "Europe/Madrid"
    default_calendars: tuple[tuple[str, str | None], ...] = (("ES", "MD"),)
    workdays: frozenset[int] = frozenset({0, 1, 2, 3, 4})  # lunes = 0
    day_change: time = time(0, 0)
    job_delay_min: int = 5
    web_alert_delay_min: int = 20
    alert_delay_min: int = 30
    catchup_until: time = time(12, 0)
    lang: str = "es"
    data_dir: Path = Path("data")

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> "AppConfig":
        env = dict(os.environ if env is None else env)
        kw: dict[str, Any] = {}
        if "PLANNER_TZ" in env:
            kw["default_tz"] = validate_tz(env["PLANNER_TZ"])
        if "PLANNER_DAY_CHANGE" in env:
            kw["day_change"] = parse_hhmm(env["PLANNER_DAY_CHANGE"])
        if "PLANNER_CATCHUP_UNTIL" in env:
            kw["catchup_until"] = parse_hhmm(env["PLANNER_CATCHUP_UNTIL"])
        if "PLANNER_WORKDAYS" in env:  # p. ej. "0,1,2,3,4"
            days = frozenset(int(x) for x in env["PLANNER_WORKDAYS"].split(",") if x.strip())
            if not days or not days <= set(range(7)):
                raise ValueError("PLANNER_WORKDAYS no válido")
            kw["workdays"] = days
        if "PLANNER_DATA_DIR" in env:
            kw["data_dir"] = Path(env["PLANNER_DATA_DIR"])
        return cls(**kw)


@dataclass(frozen=True)
class CalendarRef:
    country: str
    subdiv: str | None = None


@dataclass(frozen=True)
class DayOff:
    start: date
    end: date
    label: str = ""

    def contains(self, d: date) -> bool:
        return self.start <= d <= self.end


@dataclass(frozen=True)
class Recurring:
    id: str
    title: str
    freq: str
    weekday: int | None = None  # weekly: lunes = 0
    day: int | None = None  # monthly: 1..31 (31 = último día)


@dataclass(frozen=True)
class Settings:
    tz: str | None = None  # None = la de AppConfig
    calendars: tuple[CalendarRef, ...] | None = None  # None = los de AppConfig
    days_off: tuple[DayOff, ...] = ()
    recurring: tuple[Recurring, ...] = ()

    # --- (de)serialización -----------------------------------------------------

    def to_json(self) -> dict[str, Any]:
        return {
            "tz": self.tz,
            "calendars": None
            if self.calendars is None
            else [{"country": c.country, "subdiv": c.subdiv} for c in self.calendars],
            "days_off": [
                {"from": d.start.isoformat(), "to": d.end.isoformat(), "label": d.label}
                for d in self.days_off
            ],
            "recurring": [
                {k: v for k, v in asdict(r).items() if v is not None} for r in self.recurring
            ],
        }

    @classmethod
    def from_json(cls, data: Any) -> "Settings":
        """Valida y construye. Lanza ``ValueError`` con un mensaje sin datos personales."""
        if not isinstance(data, dict):
            raise ValueError("ajustes: se esperaba un objeto")
        tz = data.get("tz")
        if tz is not None:
            tz = validate_tz(tz)
        cals = data.get("calendars")
        calendars = None
        if cals is not None:
            if not isinstance(cals, list) or len(cals) > 10:
                raise ValueError("calendars: lista de 0 a 10")
            calendars = tuple(validate_calendar(c) for c in cals)
        offs = data.get("days_off") or []
        if not isinstance(offs, list) or len(offs) > 200:
            raise ValueError("days_off: lista de 0 a 200")
        days_off = tuple(validate_day_off(d) for d in offs)
        recs = data.get("recurring") or []
        if not isinstance(recs, list) or len(recs) > MAX_RECURRING:
            raise ValueError(f"recurring: lista de 0 a {MAX_RECURRING}")
        recurring = tuple(validate_recurring(r) for r in recs)
        if len({r.id for r in recurring}) != len(recurring):
            raise ValueError("recurring: ids repetidos")
        return cls(tz=tz, calendars=calendars, days_off=days_off, recurring=recurring)


def validate_tz(value: Any) -> str:
    if not isinstance(value, str) or not value or len(value) > 64 or value.startswith("/"):
        raise ValueError("zona horaria no válida")
    try:
        ZoneInfo(value)
    except Exception:  # ZoneInfoNotFoundError, ValueError, IsADirectoryError ("Europe")…
        raise ValueError("zona horaria no válida") from None
    return value


def validate_calendar(c: Any) -> CalendarRef:
    if not isinstance(c, dict):
        raise ValueError("calendario no válido")
    country = c.get("country")
    subdiv = c.get("subdiv") or None
    supported = holidays.list_supported_countries()
    if not isinstance(country, str) or country not in supported:
        raise ValueError("país no admitido")
    if subdiv is not None and subdiv not in supported[country]:
        raise ValueError("región no admitida")
    return CalendarRef(country, subdiv)


def _iso_date(v: Any, what: str) -> date:
    if not isinstance(v, str):
        raise ValueError(f"{what}: fecha no válida")
    try:
        return date.fromisoformat(v)
    except ValueError:
        raise ValueError(f"{what}: fecha no válida") from None


def validate_day_off(d: Any) -> DayOff:
    if not isinstance(d, dict):
        raise ValueError("día libre no válido")
    start = _iso_date(d.get("from"), "from")
    end = _iso_date(d.get("to", d.get("from")), "to")
    label = d.get("label") or ""
    if not isinstance(label, str) or len(label) > MAX_LABEL:
        raise ValueError("día libre: etiqueta demasiado larga")
    if end < start:
        raise ValueError("día libre: el final es anterior al inicio")
    if (end - start).days + 1 > MAX_DAYS_OFF_RANGE:
        raise ValueError(f"día libre: más de {MAX_DAYS_OFF_RANGE} días")
    return DayOff(start, end, label)


def validate_recurring(r: Any) -> Recurring:
    if not isinstance(r, dict):
        raise ValueError("repetitiva no válida")
    rid, title, freq = r.get("id"), r.get("title"), r.get("freq")
    if not isinstance(rid, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", rid):
        raise ValueError("repetitiva: id no válido")
    if not isinstance(title, str) or not 1 <= len(title.strip()) <= 500:
        raise ValueError("repetitiva: título no válido")
    if freq not in FREQS:
        raise ValueError("repetitiva: frecuencia no válida")
    weekday = r.get("weekday")
    day = r.get("day")
    if freq == "weekly":
        if not isinstance(weekday, int) or isinstance(weekday, bool) or not 0 <= weekday <= 6:
            raise ValueError("repetitiva: día de la semana no válido")
        day = None
    elif freq == "monthly":
        if not isinstance(day, int) or isinstance(day, bool) or not 1 <= day <= 31:
            raise ValueError("repetitiva: día del mes no válido")
        weekday = None
    else:
        weekday = day = None
    return Recurring(rid, title.strip(), freq, weekday, day)


# --- Fichero settings.json ---------------------------------------------------------


@dataclass
class SettingsFile:
    path: Path
    errors: list[str] = field(default_factory=list)

    def load(self) -> Settings:
        """Lee los ajustes; si el fichero falta o está corrupto, devuelve los valores por defecto."""
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return Settings()
        except OSError:
            self.errors.append("settings_unreadable")
            return Settings()
        try:
            return Settings.from_json(json.loads(raw))
        except (ValueError, json.JSONDecodeError):
            self.errors.append("settings_corrupt")
            return Settings()

    def save(self, settings: Settings) -> None:
        atomic_write_text(self.path, json.dumps(settings.to_json(), ensure_ascii=False, indent=2))
