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

## Núcleo (Fase 2)

| Módulo | Qué hace |
|---|---|
| `planner/config.py` | `AppConfig` (despliegue; variables `PLANNER_TZ`, `PLANNER_DAY_CHANGE`, `PLANNER_WORKDAYS`, `PLANNER_CATCHUP_UNTIL`, `PLANNER_DATA_DIR`) y `Settings` (zona, calendarios, días libres ≤ 92 días, repetitivas) con validación. `settings.json` corrupto o ausente → valores por defecto. |
| `planner/fsutil.py` | Escritura atómica (temporal + `fsync` + renombrar), 600/700, cerrojo entre procesos (`flock`). |
| `planner/clock.py` | Reloj inyectable (`SystemClock`, `FixedClock`) y `Calendar`: día lógico, laborables, festivos (`holidays`, cualquiera de los calendarios), días libres, horas del job y avisos con cambio de hora. |
| `planner/model.py` | `Task`, `InboxNote`, campos escribibles y `apply_ops`. |
| `planner/rules.py` | Reglas puras: columnas, Decidir, orden de En espera, secciones de Hoy, acciones de §5, cerrar el día, abrir el cierre y pasos a–f, r, h del job. Devuelven `(id, {campo: valor})`. |
| `planner/store/base.py` | Interfaz `Store`, `StoreError`, filtros (`and`/`or`; `eq`, `ne`, `empty`, `not_empty`, `gte`) con lista cerrada de campos, orden con vacíos al final, `RetryingStore` (429 con `Retry-After`, 5xx y red con espera exponencial; `create` solo en 429 o fallo al conectar) y `RateLimiter`. |
| `planner/store/sqlite.py` | Adaptador SQLite: traduce tipos (fechas `AAAA-MM-DD`, fechas-hora UTC), filtros a SQL parametrizado, errores a `StoreError` (MIT duplicada → 409), escrituras en serie. |
| `planner/store/memory.py` | Almacén falso con el mismo contrato, fallos inyectables y consultas desfasadas (`freeze_queries`). |

## Horarios (derivados de P9)

Cambio de día 00:00 → job 00:05, aviso en la web 00:20, aviso externo 00:30; ponerse al día hasta las 12:00.
(Propuesto al usuario; pendiente de confirmar.)

## Decisiones

| Fecha | Decisión | Motivo | Alternativa |
|---|---|---|---|
| 2026-12-02 | Restricciones de dominio también en SQLite (`CHECK`, `STRICT`) | Defensa en profundidad además de la validación de la API | Validar solo en la app |
| 2026-12-02 | MIT única por índice parcial | Garantiza la prueba 41 aunque falle el cerrojo | Solo cerrojo de escrituras |
| 2026-12-02 | Versión del esquema en `PRAGMA user_version` | Atómica con la migración, sin tabla extra | Tabla `schema_migrations` |
| 2026-12-02 | El paso b no sube a Hoy lo que el paso f o abrir el cierre metieron en Mañana ese mismo día (`keep`) | Si no, `--rerun-today` tras un job completo subiría a Hoy lo preparado para el siguiente laborable | Repetir b sin filtro |
| 2026-12-02 | Una delegada movida a mano fuera de Hoy a cualquier columna pasa a `not_started` | SPEC §5 «mover a mano una delegada»; también desde la columna Delegadas | Solo cuando estaba en Hoy |
| 2026-12-02 | `holidays` y `tzdata` como únicas dependencias del núcleo | Festivos offline y zonas horarias también en la imagen mínima | `date-holidays` en el navegador |

## Registro de cambios

- 2026-12-02 · Fase 0: onboarding (`DECISIONS.md`).
- 2026-12-02 · Fase 1: esquema SQLite 001 y aplicador de migraciones; 33 pruebas en verde dos veces.
- 2026-12-02 · Fase 2: núcleo (configuración, calendario, modelo, reglas, adaptador SQLite + almacén falso, reintentos); TESTS 1.1, 1.2, 1.3 (19–25) y 1.6; 162 pruebas en verde dos veces.
