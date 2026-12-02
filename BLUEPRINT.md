Versión del kit: 0.1.0

# BLUEPRINT · Planificador diario

Documento vivo del proyecto (`es/AGENTS.md`, regla 8). Sin secretos.

## Arquitectura

- Almacén: **SQLite** local (`data/planner.db`, fuera de git), modo WAL, claves foráneas activas, fichero 600 en carpeta 700.
- Código en `app/` (Python 3.12). Web y job compartirán imagen y base (fases 3 y 5).

## Esquema (Fase 1)

Migraciones en `app/planner/store/migrations/`; versión en `PRAGMA user_version`. Cada migración se aplica completa o
nada bajo `BEGIN IMMEDIATE`; web y job llaman a `open_store_db()` al arrancar. Si la base es más nueva que el código,
se niega a arrancar.

| Tabla | Campos | Restricciones |
|---|---|---|
| `tasks` | SPEC §3.1 (`id` UUID, `title`, `status`, `day`, `waiting_since`, `mit_of`, `due`, `effort`, `delegated_to`, `follow_up`, `inbox_source`, `created`, `completed_on`, `postponed`, `last_edited`) | `STRICT`; listas cerradas en `status`/`day`/`effort`; título 1–500; persona 1–100; fechas `AAAA-MM-DD` válidas; `postponed ≥ 0`; **MIT única por fecha** (índice parcial, sin archivadas); `inbox_source` → `inbox` (no se puede borrar una nota con tareas); trigger que actualiza `last_edited`. |
| `inbox` | SPEC §3.2 (`id`, `title`, `notes`, `status`, `created`) | `status` vacío, `to_triage` o `archived`; notas ≤ 10 000. La relación inversa es `tasks.inbox_source`. |

Fechas-hora en UTC ISO 8601 con milisegundos (`…Z`); fechas lógicas en la zona del usuario (`Europe/Madrid`).

## Horarios (derivados de P9)

Cambio de día 00:00 → job 00:05, aviso en la web 00:20, aviso externo 00:30; ponerse al día hasta las 12:00.
(Propuesto al usuario; pendiente de confirmar.)

## Decisiones

| Fecha | Decisión | Motivo | Alternativa |
|---|---|---|---|
| 2026-12-02 | Restricciones de dominio también en SQLite (`CHECK`, `STRICT`) | Defensa en profundidad además de la validación de la API | Validar solo en la app |
| 2026-12-02 | MIT única por índice parcial | Garantiza la prueba 41 aunque falle el cerrojo | Solo cerrojo de escrituras |
| 2026-12-02 | Versión del esquema en `PRAGMA user_version` | Atómica con la migración, sin tabla extra | Tabla `schema_migrations` |

## Registro de cambios

- 2026-12-02 · Fase 0: onboarding (`DECISIONS.md`).
- 2026-12-02 · Fase 1: esquema SQLite 001 y aplicador de migraciones; 33 pruebas en verde dos veces.
