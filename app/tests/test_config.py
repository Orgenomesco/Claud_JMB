"""Ajustes: validación (base de la prueba 45) y fichero corrupto → valores por defecto."""

from __future__ import annotations

import json
import stat
from datetime import time

import pytest

from planner.config import AppConfig, Settings, SettingsFile


def test_round_trip(tmp_path):
    data = {
        "tz": "Europe/Madrid",
        "calendars": [{"country": "ES", "subdiv": "MD"}, {"country": "PT", "subdiv": None}],
        "days_off": [{"from": "2027-08-02", "to": "2027-08-20", "label": "verano"}],
        "recurring": [
            {"id": "r1", "title": "Correo", "freq": "workday"},
            {"id": "r2", "title": "Informe", "freq": "weekly", "weekday": 4},
            {"id": "r3", "title": "Facturas", "freq": "monthly", "day": 31},
        ],
    }
    s = Settings.from_json(data)
    f = SettingsFile(tmp_path / "data" / "settings.json")
    f.save(s)
    assert f.load() == s
    assert stat.S_IMODE(f.path.stat().st_mode) == 0o600
    assert stat.S_IMODE(f.path.parent.stat().st_mode) == 0o700
    assert json.loads(f.path.read_text())["recurring"][1] == {
        "id": "r2", "title": "Informe", "freq": "weekly", "weekday": 4}


@pytest.mark.parametrize(
    "data",
    [
        {"tz": "Europa/Madrid"},
        {"tz": "../../etc/passwd"},
        {"calendars": [{"country": "XX"}]},
        {"calendars": [{"country": "ES", "subdiv": "ZZ"}]},
        {"days_off": [{"from": "2027-01-01", "to": "2027-04-03"}]},  # 93 días
        {"days_off": [{"from": "2027-02-01", "to": "2027-01-01"}]},
        {"days_off": [{"from": "ayer"}]},
        {"recurring": [{"id": "r", "title": "x", "freq": "daily"}]},
        {"recurring": [{"id": "r", "title": "x", "freq": "weekly", "weekday": 7}]},
        {"recurring": [{"id": "r", "title": "x", "freq": "monthly", "day": 0}]},
        {"recurring": [{"id": "r", "title": " ", "freq": "workday"}]},
        {"recurring": [{"id": "r", "title": "a", "freq": "workday"},
                       {"id": "r", "title": "b", "freq": "workday"}]},
        [],
    ],
)
def test_invalid_settings(data):
    with pytest.raises(ValueError):
        Settings.from_json(data)


def test_92_day_range_allowed():
    Settings.from_json({"days_off": [{"from": "2027-01-01", "to": "2027-04-02"}]})


@pytest.mark.parametrize("content", ["{no es json", '{"tz": "Marte/Base"}', "[]"])
def test_corrupt_file_gives_defaults(tmp_path, content):
    p = tmp_path / "settings.json"
    p.write_text(content)
    f = SettingsFile(p)
    assert f.load() == Settings()
    assert f.errors == ["settings_corrupt"]


def test_missing_file_gives_defaults(tmp_path):
    assert SettingsFile(tmp_path / "nope.json").load() == Settings()


def test_app_config_from_env(tmp_path):
    cfg = AppConfig.from_env({"PLANNER_DAY_CHANGE": "04:00", "PLANNER_TZ": "Europe/Lisbon",
                              "PLANNER_WORKDAYS": "0,1,2,3,4,5", "PLANNER_DATA_DIR": str(tmp_path)})
    assert cfg.day_change == time(4, 0) and cfg.default_tz == "Europe/Lisbon"
    assert cfg.workdays == frozenset(range(6)) and cfg.data_dir == tmp_path
    default = AppConfig.from_env({})
    assert default.day_change == time(0, 0) and default.default_tz == "Europe/Madrid"
    for bad in ({"PLANNER_DAY_CHANGE": "25:00"}, {"PLANNER_TZ": "Nada"}, {"PLANNER_WORKDAYS": "9"}):
        with pytest.raises(ValueError):
            AppConfig.from_env(bad)
