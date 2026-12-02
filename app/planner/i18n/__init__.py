"""Textos que necesita el servidor (la interfaz completa tendrá su fichero de cadenas en la Fase 4)."""

from __future__ import annotations

_WEEKDAYS = {
    "es": ("Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"),
    "en": ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"),
    "pt": ("Segunda", "Terça", "Quarta", "Quinta", "Sexta", "Sábado", "Domingo"),
}
_WORDS = {
    "es": {"tomorrow": "Mañana"},
    "en": {"tomorrow": "Tomorrow"},
    "pt": {"tomorrow": "Amanhã"},
}


def _lang(lang: str) -> str:
    base = lang.split("-")[0].lower()
    return base if base in _WEEKDAYS else "es"


def weekday_name(lang: str, weekday: int) -> str:
    return _WEEKDAYS[_lang(lang)][weekday]


def word(lang: str, key: str) -> str:
    return _WORDS[_lang(lang)][key]
