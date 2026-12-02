"""Informe de uso por consola (SPEC §9): ``ux-report --days 7``."""

from __future__ import annotations

import argparse
import statistics
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from planner.config import AppConfig
from planner.events import EventLog

CLOSE_TARGET_MS = 5 * 60 * 1000


def report(events: list[dict[str, Any]]) -> str:
    by = Counter(e["ev"] for e in events)
    lines = [f"Eventos: {len(events)} · sesiones: {len({e.get('sid') for e in events if e.get('sid')})}"]

    closes = [e["dur_ms"] for e in events if e["ev"] == "close_done" and "dur_ms" in e]
    if closes:
        med = statistics.median(closes)
        within = sum(1 for d in closes if d <= CLOSE_TARGET_MS)
        lines.append(
            f"Cerrar el día: {len(closes)} cierres · mediana {med / 60000:.1f} min · "
            f"≤ 5 min: {within}/{len(closes)} · abandonados: {by['close_abandon']}"
        )
    else:
        lines.append(f"Cerrar el día: sin cierres completos · abandonados: {by['close_abandon']}")

    actions = [e for e in events if e["ev"] == "action"]
    via = Counter(e.get("via", "?") for e in actions)
    lines.append(
        f"Acciones: {len(actions)} · arrastre {via['drag']} · menú {via['menu']} · casilla {via['check']}"
        f" · decidir {via['decide']} · rápido {via['quick']} · inbox {via['inbox']}"
    )
    undo_rate = by["undo"] / len(actions) if actions else 0
    lines.append(f"Deshacer: {by['undo']} ({undo_rate:.0%} de las acciones)")
    lines.append(
        f"Errores: guardar {by['save_fail']} · mostrados {by['error_shown']} · sincronizar {by['sync_fail']}"
    )
    clicks = Counter(e.get("el", "?") for e in events if e["ev"] == "click" and e.get("el") != "none")
    if clicks:
        lines.append("Controles más usados: " + ", ".join(f"{k} ({v})" for k, v in clicks.most_common(10)))
    dead = [e for e in events if e["ev"] == "click" and e.get("el") == "none"]
    if dead:
        zones = Counter((int(e.get("x", 0)) // 25 * 25, int(e.get("y", 0)) // 25 * 25) for e in dead)
        lines.append(
            "Toques en zona muerta (x%, y%): "
            + ", ".join(f"{x}-{x + 25}/{y}-{y + 25} ({n})" for (x, y), n in zones.most_common(5))
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Informe del registro de uso (sin contenido)")
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--data-dir", type=Path, default=None)
    args = ap.parse_args(argv)
    data_dir = args.data_dir or AppConfig.from_env().data_dir
    since = datetime.now(timezone.utc) - timedelta(days=args.days)
    print(report(EventLog(data_dir).read(int(since.timestamp() * 1000))))


if __name__ == "__main__":
    main()
