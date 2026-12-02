"""TESTS §1.1 · Reloj y calendario."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from tests.helpers import FRI, MADRID, MON, NEXT_MON, SAT, SUN, THU, TUE, WED, local, make_cal
from planner.clock import Calendar, FixedClock
from planner.config import AppConfig, CalendarRef, DayOff, Settings


# 1
def test_logical_day_changes_at_configured_hour():
    cal = make_cal(day_change="04:00")
    assert cal.logical_day(local(TUE, 3, 59)) == MON
    assert cal.logical_day(local(TUE, 4, 0)) == TUE


def test_logical_day_with_midnight_change_of_this_install():
    cal = Calendar(AppConfig())  # DECISIONS P9: 00:00, Europe/Madrid
    assert cal.config.day_change.hour == 0
    assert cal.logical_day(local(TUE, 0, 0)) == TUE
    assert cal.logical_day(local(TUE, 0, 0) - timedelta(minutes=1)) == MON
    assert cal.job_time(TUE) == local(TUE, 0, 5).astimezone(timezone.utc)


# 2
def test_friday_next_is_monday_with_label(cal):
    assert cal.next_workday(FRI) == NEXT_MON
    assert cal.next_label(FRI) == "Lunes"
    assert cal.next_label(THU) == "Mañana"


# 3
def test_monday_holiday_skipped():
    # 2026-12-07 (lunes) es festivo en Madrid; el 8 también: el siguiente laborable del viernes 4 es el miércoles 9.
    cal = make_cal(calendars=(CalendarRef("ES", "MD"),))
    assert cal.is_holiday(date(2026, 12, 7))
    assert cal.next_workday(date(2026, 12, 4)) == date(2026, 12, 9)
    assert cal.next_label(date(2026, 12, 4)) == "Miércoles"
    # Un solo lunes festivo → martes.
    cal2 = make_cal(calendars=(CalendarRef("ES", "MD"),))
    assert cal2.next_workday(date(2026, 10, 30)) == date(2026, 11, 3)  # 2 nov festivo en Madrid


# 4
def test_days_off_range_skipped_like_holiday():
    cal = make_cal(days_off=(DayOff(NEXT_MON, NEXT_MON + timedelta(days=2), "vacaciones"),))
    assert cal.next_workday(FRI) == NEXT_MON + timedelta(days=3)
    assert not cal.is_workday(NEXT_MON)


# 5
@pytest.mark.parametrize(
    "d, utc_hour",
    [
        (date(2027, 3, 26), 3),  # viernes antes del cambio: CET (UTC+1)
        (date(2027, 3, 29), 2),  # lunes después: CEST (UTC+2)
        (date(2027, 10, 29), 2),  # viernes antes del cambio de octubre: CEST
        (date(2027, 11, 1), 3),  # lunes después: CET
    ],
)
def test_job_time_across_dst(d, utc_hour):
    cal = make_cal(day_change="04:00")
    jt = cal.job_time(d)
    assert jt.tzinfo == timezone.utc
    assert (jt.hour, jt.minute) == (utc_hour, 5)
    assert jt.astimezone(MADRID).strftime("%H:%M") == "04:05"


@pytest.mark.parametrize("sunday", [date(2027, 3, 28), date(2027, 10, 31)])
def test_logical_day_on_dst_sundays(sunday):
    cal = make_cal(day_change="04:00")
    # 03:59 y 04:00 de hora local del domingo del cambio.
    before = datetime(sunday.year, sunday.month, sunday.day, 3, 59, tzinfo=MADRID)
    after = datetime(sunday.year, sunday.month, sunday.day, 4, 0, tzinfo=MADRID)
    assert cal.logical_day(before) == sunday - timedelta(days=1)
    assert cal.logical_day(after) == sunday
    # Con un reloj en UTC que avanza minuto a minuto, el cambio ocurre una sola vez.
    clock = FixedClock(before)
    seen = []
    for _ in range(3):
        seen.append(cal.logical_day(clock.now()))
        clock.advance(minutes=1)
    assert seen == [sunday - timedelta(days=1), sunday, sunday]


# 6
def test_prev_workday(cal):
    assert cal.prev_workday(MON) == date(2027, 1, 8)  # viernes anterior
    cal2 = make_cal(days_off=(DayOff(date(2027, 1, 8), date(2027, 1, 8)),))
    assert cal2.prev_workday(MON) == date(2027, 1, 7)


# 7
def test_holiday_in_any_calendar():
    md = make_cal(calendars=(CalendarRef("ES", "MD"),))
    ct = make_cal(calendars=(CalendarRef("ES", "CT"),))
    both = make_cal(calendars=(CalendarRef("ES", "MD"), CalendarRef("ES", "CT")))
    madrid_day = date(2026, 5, 2)  # Fiesta de la Comunidad de Madrid (sábado, pero es festivo)
    sant_esteve = date(2026, 12, 26)  # San Esteban, solo Cataluña
    san_juan = date(2026, 6, 24)  # San Juan, Cataluña
    assert md.is_holiday(madrid_day) and not ct.is_holiday(madrid_day)
    assert ct.is_holiday(san_juan) and not md.is_holiday(san_juan)
    assert both.is_holiday(madrid_day) and both.is_holiday(san_juan) and both.is_holiday(sant_esteve)


# 8
def test_other_timezone_moves_day_change_and_job():
    ny = make_cal(day_change="04:00", tz="America/New_York")
    nyz = ZoneInfo("America/New_York")
    # 09:30 en Madrid = 03:30 en Nueva York: en NY sigue siendo el día anterior.
    instant = local(TUE, 9, 30)
    assert make_cal().logical_day(instant) == TUE
    assert ny.logical_day(instant) == MON
    assert ny.job_time(TUE) == datetime(2027, 1, 12, 4, 5, tzinfo=nyz).astimezone(timezone.utc)


def test_weekends_are_not_workdays(cal):
    assert not cal.is_workday(SAT) and not cal.is_workday(SUN)
    assert cal.is_workday(WED)


def test_count_days_skips_holidays_not_weekends():
    cal = make_cal(days_off=(DayOff(WED, WED),))
    # (lun, dom]: mar, (mié libre), jue, vie, sáb, dom = 5
    assert cal.count_counted_days(MON, SUN) == 5
    assert cal.off_dates(MON, SUN) == [WED]


def test_fixed_clock_requires_tz():
    with pytest.raises(ValueError):
        FixedClock(datetime(2027, 1, 1))


def test_default_config_is_madrid_es_md():
    cal = Calendar(AppConfig(), Settings())
    assert cal.tz_name == "Europe/Madrid"
    assert cal.calendars == (CalendarRef("ES", "MD"),)
