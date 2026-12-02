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

## Interfaz (`static/`)

HTML, CSS y JavaScript sin framework ni paso de compilación; todo servido desde el propio servidor (sin CDN).
SortableJS 1.15.6 (MIT) está en `static/vendor/` con su licencia.

## Modo de prueba y E2E

```bash
PLANNER_TEST_MODE=1 .venv/bin/python -m planner.testserver --port 8799
```

Almacén falso, reloj controlable y rutas `/_ctl/*` solo de prueba. Se niega a arrancar sin
`PLANNER_TEST_MODE=1` o con `PLANNER_ENV=production`.

```bash
cd e2e
npm ci
npx playwright test --trace off
```

Perfiles: `iphone` (390×844, táctil) y `pc` (Chromium 1280×800). El perfil iPhone usa WebKit real con
`E2E_WEBKIT=1` (hace falta `npx playwright install webkit`); sin esa variable, emula el iPhone con Chromium.
Las capturas quedan en `e2e/screenshots/` (no se versionan).
