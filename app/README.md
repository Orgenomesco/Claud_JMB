# Planificador diario · app

Código de la aplicación construida con `daily-planner-kit` (versión en `../DECISIONS.md`).
Arquitectura, operación y decisiones: `../BLUEPRINT.md`.

## Desarrollo

```bash
python3.12 -m venv .venv
.venv/bin/pip install -e '.[dev]'
.venv/bin/pytest -q
```

## Estructura

- `planner/store/migrations/NNN_nombre.sql`: migraciones SQLite versionadas (sin huecos; nunca se editan una vez publicadas).
- `planner/store/sqlite_schema.py`: conexión (WAL, claves foráneas, fichero 600) y aplicador de migraciones.
- `tests/`: pruebas pytest.
