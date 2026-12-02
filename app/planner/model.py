"""Modelo interno (SPEC §3). Los adaptadores traducen sus filas a estos tipos."""

from __future__ import annotations

from dataclasses import dataclass, field, fields, replace
from datetime import date, datetime
from typing import Any

STATUSES = ("not_started", "doing", "blocked", "completed", "archived")
DAYS = ("today", "tomorrow", "waiting")
EFFORTS = ("S", "M", "L")
EFFORT_HOURS = {"S": 0.5, "M": 1.5, "L": 3.0}

# Campos de tarea que la app puede escribir (``id``, ``created`` y ``last_edited`` los pone el almacén).
TASK_WRITABLE = (
    "title",
    "status",
    "day",
    "waiting_since",
    "mit_of",
    "due",
    "effort",
    "delegated_to",
    "follow_up",
    "inbox_source",
    "completed_on",
    "postponed",
)
TASK_DATE_FIELDS = ("waiting_since", "mit_of", "due", "follow_up", "completed_on")
TASK_DATETIME_FIELDS = ("created", "last_edited")
INBOX_WRITABLE = ("title", "notes", "status")

Fields = dict[str, Any]
Op = tuple[str, Fields]  # (id, {campo: valor})


@dataclass(frozen=True)
class Task:
    id: str
    title: str
    status: str = "not_started"
    day: str | None = None
    waiting_since: date | None = None
    mit_of: date | None = None
    due: date | None = None
    effort: str | None = None
    delegated_to: str | None = None
    follow_up: date | None = None
    inbox_source: str | None = None
    created: datetime | None = None
    completed_on: date | None = None
    postponed: int = 0
    last_edited: datetime | None = None

    # --- estado derivado ---------------------------------------------------------

    @property
    def is_open(self) -> bool:
        return self.status not in ("completed", "archived")

    @property
    def is_completed(self) -> bool:
        return self.status == "completed"

    @property
    def is_archived(self) -> bool:
        return self.status == "archived"

    @property
    def is_delegated(self) -> bool:
        return self.status == "blocked" and self.follow_up is not None

    @property
    def in_waiting_day(self) -> bool:
        """``waiting`` y vacío significan lo mismo (En espera / sin columna)."""
        return self.day in (None, "waiting")

    def apply(self, changes: Fields) -> "Task":
        return replace(self, **changes)

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> "Task":
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in row.items() if k in names})


@dataclass(frozen=True)
class InboxNote:
    id: str
    title: str
    notes: str | None = None
    status: str | None = None
    created: datetime | None = None
    tasks: tuple[str, ...] = field(default_factory=tuple)

    @property
    def visible(self) -> bool:
        return self.status in (None, "to_triage")

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> "InboxNote":
        return cls(
            id=row["id"],
            title=row["title"],
            notes=row.get("notes"),
            status=row.get("status"),
            created=row.get("created"),
            tasks=tuple(row.get("tasks") or ()),
        )


def apply_ops(tasks: list[Task], ops: list[Op]) -> list[Task]:
    """Aplica operaciones en memoria (pruebas y vistas previas)."""
    by_id = {t.id: t for t in tasks}
    for tid, changes in ops:
        by_id[tid] = by_id[tid].apply(changes)
    return [by_id[t.id] for t in tasks]
