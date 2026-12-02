"""Copias de seguridad (DECISIONS P14): copia diaria consistente de SQLite a otro disco.

Usa la API de copia en caliente de SQLite (equivalente a ``sqlite3 .backup``): no bloquea a la web
ni al job y la copia es coherente aunque haya escrituras. Junto a la base se copian ``settings.json``
y ``state.json``. Se conservan las últimas ``keep`` copias diarias.

``planner-backup``            hace la copia de hoy si falta
``planner-backup --force``    la rehace
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import sqlite3
from datetime import date
from pathlib import Path

from planner.config import AppConfig
from planner.fsutil import ensure_private_dir
from planner.log import log

_NAME = re.compile(r"^planner-(\d{4}-\d{2}-\d{2})$")
DEFAULT_KEEP = 30


def backup(data_dir: Path, dest_dir: Path, day: date, *, keep: int = DEFAULT_KEEP, force: bool = False) -> Path | None:
    """Copia de ``day`` en ``dest_dir/planner-AAAA-MM-DD/``. Devuelve la carpeta, o ``None`` si ya existía."""
    dest_dir = Path(dest_dir)
    ensure_private_dir(dest_dir)
    target = dest_dir / f"planner-{day.isoformat()}"
    if target.exists() and not force:
        return None
    tmp = dest_dir / f".tmp-planner-{day.isoformat()}"
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(mode=0o700)
    db = Path(data_dir) / "planner.db"
    if db.exists():
        out = tmp / "planner.db"
        fd = os.open(out, os.O_CREAT | os.O_WRONLY, 0o600)
        os.close(fd)
        src = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        dst = sqlite3.connect(out)
        try:
            src.backup(dst)
            ok = dst.execute("PRAGMA integrity_check").fetchone()[0]
            if ok != "ok":
                raise RuntimeError("la copia no pasa integrity_check")
        finally:
            dst.close()
            src.close()
    for name in ("settings.json", "state.json"):
        f = Path(data_dir) / name
        if f.exists():
            shutil.copyfile(f, tmp / name)
            os.chmod(tmp / name, 0o600)
    if target.exists():
        shutil.rmtree(target)
    tmp.rename(target)
    prune(dest_dir, keep)
    log("backup_done", date=day)
    return target


def prune(dest_dir: Path, keep: int) -> list[str]:
    copies = sorted(p.name for p in Path(dest_dir).iterdir() if p.is_dir() and _NAME.match(p.name))
    removed = copies[:-keep] if keep > 0 else []
    for name in removed:
        shutil.rmtree(Path(dest_dir) / name)
    return removed


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Copia de seguridad del planificador")
    ap.add_argument("--dest", type=Path, default=os.environ.get("PLANNER_BACKUP_DIR"))
    ap.add_argument("--keep", type=int, default=int(os.environ.get("PLANNER_BACKUP_KEEP", DEFAULT_KEEP)))
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args(argv)
    if not args.dest:
        raise SystemExit("falta --dest o PLANNER_BACKUP_DIR")
    config = AppConfig.from_env()
    from planner.clock import Calendar, SystemClock
    from planner.config import SettingsFile

    cal = Calendar(config, SettingsFile(config.data_dir / "settings.json").load())
    day = cal.logical_day(SystemClock().now())
    done = backup(config.data_dir, args.dest, day, keep=args.keep, force=args.force)
    print("hecha" if done else "ya existía")


if __name__ == "__main__":
    main()
