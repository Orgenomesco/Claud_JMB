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

## API y job (Fase 3)

| Módulo | Qué hace |
|---|---|
| `planner/web.py` | FastAPI: rutas de SPEC §8. Middleware: cabeceras (CSP `default-src 'self'` sin inline, `X-Frame-Options`, `nosniff`, `Referrer-Policy`, `Permissions-Policy`, COOP/CORP, HSTS), `Cache-Control: no-store` en `/api`, `/health` y `/livez`; anti-CSRF en POST/PUT/PATCH/DELETE de `/api` (solo `application/json` y mismo origen por `Origin` y/o `Sec-Fetch-Site`; sin ninguna de las dos → 403); log de acceso sin `/livez` ni `/health` y con los ids sustituidos por `{id}`. Cuerpo ≤ 256 KB. |
| `planner/auth.py` | JWT de Cloudflare Access (cabecera `Cf-Access-Jwt-Assertion` o cookie `CF_Authorization`): solo RS256, `kid` conocido, `aud`, `iss = https://<equipo>`, `exp`/`iat` obligatorios, correo en la lista permitida. Claves cacheadas 1 h; `kid` desconocido → una recarga como mucho por minuto; sin claves → 503. |
| `planner/service.py` | Casos de uso: tablero, acciones, lote (≤ 50, en orden, `tmp`), abrir/cerrar el día (409 si cambió el día lógico; relectura consistente antes de mover), hechas esta semana, historial (§8.1), Inbox (captura propia con SQLite), ajustes, eventos y salud (cache 60 s). |
| `planner/job.py` | Job: espera a las 00:05 de un laborable, pasos a–h con estado en `state.json`, reanuda desde el paso que falló, reintentos 5·5·5·15·15·30… min (30 si 4xx), pone al día hasta las 12:00 y después `expired`, no corre el día de la instalación, `--rerun-today`. Avisos solo al cambiar de estado (`job`, `store`, `auth`). Borra eventos de más de 6 meses. Escribe `heartbeat`. |
| `planner/state.py` | `state.json` (lectura-modificación-escritura atómica con `flock`) y `WriteLock` (cerrojo de escrituras entre web y job). |
| `planner/events.py`, `ux_report.py` | Registro de uso: lista cerrada de campos, textos solo `[A-Za-z0-9_:.-]` (no cabe un título) y sin nada con forma de id (UUID, `tmp-…`, hexadecimal largo salvo en `sid`), ≤ 200 por envío, 600; informe `ux-report --days 7`. |
| `planner/notify.py` | Webhook genérico/ntfy desde un fichero secreto (`PLANNER_ALERT_FILE`); sin fichero, desactivado. |
| `planner/log.py` | `[evento] clave=valor`; cualquier valor que no sea un identificador corto se escribe como `?`. |

### Operación

- Web: `uvicorn planner.main:app --no-access-log` (variables en `planner/main.py`: `PLANNER_ACCESS_TEAM_DOMAIN`, `PLANNER_ACCESS_AUD`, `PLANNER_ALLOWED_EMAILS_FILE`, `PLANNER_PUBLIC_ORIGIN`, `PLANNER_DATA_DIR`).
- Job: `planner-job` (bucle), `planner-job --once`, `planner-job --rerun-today`.
- Informe de uso: `ux-report --days 7`.
- Secretos (fuera de git, 600): fichero de correos permitidos y, si se activa, fichero del canal de avisos.

### Recuperación

- Job caducado o fallido: `planner-job --rerun-today` (seguro de repetir: el paso a solo actúa una vez por día; b no sube lo que f metió hoy en Mañana; r no duplica).
- `state.json` o `settings.json` corruptos: se usan valores por defecto (se registra `state_corrupt` / se ignora el fichero); el contenido de las tareas está solo en SQLite.

## Interfaz (Fase 4)

| Fichero | Qué hace |
|---|---|
| `static/index.html` | Esqueleto: pestañas (arriba en PC, abajo en móvil), `main`, barra inferior (avisos, deshacer, estado) y región viva. Sin scripts ni estilos en línea (CSP). |
| `static/css/app.css` | Tokens de la paleta Grafito (claro/oscuro, `prefers-color-scheme` + `data-theme`), componentes de DESIGN §5, diseño adaptable (900 px), zonas seguras de iOS, `prefers-reduced-motion`. |
| `static/js/app.js` | Pantallas Hoy (orden de SPEC §4), Mañana, Inbox (dos paneles / hoja), Historial (rejilla / lista con Próximas arriba), Ajustes; cerrar el día (3 pasos en móvil, 3 columnas + zona de borrar en PC); menú de tarjeta, diálogos, arrastre, atajos H/M/N/C/I, foco devuelto, aviso «Tenla como app». |
| `static/js/api.js` | `request` (20 s) y `Sync`: cada acción se ve al instante, se envía a los 2 s si no se deshace, en serie y en orden; ids `tmp-…`; lote con `keepalive` al ocultar; lo no confirmado en 15 s se descarta al volver. |
| `static/js/model.js` | Las reglas de `rules.py` en el navegador para pintar al instante (el servidor manda tras recargar). |
| `static/js/track.js` | Registro de uso sin contenido (identificadores `data-ev`, nunca títulos ni ids). |
| `planner/testserver.py` | Modo de prueba para las E2E: almacén falso que apunta las escrituras, reloj controlable, claves generadas, rutas `/_ctl/*`. |
| `e2e/` | Playwright 1.63 (TESTS §2) con axe-core 4.10; perfiles iPhone y PC. |

## Despliegue (Fase 5)

| Fichero | Qué hace |
|---|---|
| `app/Dockerfile` | Imagen única (web y job) sobre `python:3.12-slim-bookworm`, dependencias fijadas en `requirements.lock`, usuario 10001 sin shell, healthcheck `/livez`, uvicorn sin log de acceso ni cabeceras de proxy. Un CA propio para construir se pasa como secreto de BuildKit (no queda en la imagen). |
| `app/deploy/docker-compose.yml` | `web`, `job` y `cloudflared`; sin puertos publicados; `read_only`, `cap_drop: ALL`, `no-new-privileges`, `pids_limit`, `init`, `/tmp` tmpfs `noexec`, límites de memoria, logs rotados; secretos en ficheros (`allowed_emails`, `cloudflared.env`, `alert.json` opcional). Healthcheck del job por la edad de `heartbeat`. |
| `app/deploy/preflight.sh` | Comprueba `.env`, propietario/permisos de carpetas y secretos, copias en otro disco y que `.env` y `secrets/` estén ignorados. No cambia nada ni enseña secretos. |
| `app/deploy/check-public.sh` | Desde fuera: cada ruta sin sesión debe redirigir al login de Access o dar 401/403. |
| `app/deploy/DEPLOY.md` | Pasos con el orden Access → túnel → ruta pública, operación y recuperación. |
| `planner/backup.py` | Copia en caliente diaria (API de copia de SQLite + `integrity_check`) con `settings.json` y `state.json`; la hace el job a partir de las 00:30; conserva 30; aviso `backup` si falla. |

### Inventario (sin secretos)

- Contenedores: `planificador-web-1`, `planificador-job-1`, `planificador-cloudflared-1`; red `planificador_planner`.
- Volúmenes: `PLANNER_DATA_PATH` → `/data` (base, estado, ajustes, eventos), `PLANNER_BACKUP_PATH` → `/backups` (solo job).
- Secretos en `app/deploy/secrets/` del NAS: `allowed_emails` (correo permitido), `cloudflared.env` (token del túnel), `alert.json` (si se activan avisos).
- Cloudflare: aplicación de Access (política: un correo, PIN por correo) y túnel con una ruta `https://<dominio>` → `http://web:8000`.

## Horarios (derivados de P9)

Cambio de día 00:00 → job 00:05, aviso en la web 00:20, aviso externo 00:30; ponerse al día hasta las 12:00.
(Propuesto al usuario; pendiente de confirmar. Configurables con `PLANNER_DAY_CHANGE` y `PLANNER_CATCHUP_UNTIL`.) La copia diaria va a partir de las 00:30.

## Decisiones

| Fecha | Decisión | Motivo | Alternativa |
|---|---|---|---|
| 2026-12-02 | Restricciones de dominio también en SQLite (`CHECK`, `STRICT`) | Defensa en profundidad además de la validación de la API | Validar solo en la app |
| 2026-12-02 | MIT única por índice parcial | Garantiza la prueba 41 aunque falle el cerrojo | Solo cerrojo de escrituras |
| 2026-12-02 | Versión del esquema en `PRAGMA user_version` | Atómica con la migración, sin tabla extra | Tabla `schema_migrations` |
| 2026-12-02 | El paso b no sube a Hoy lo que el paso f o abrir el cierre metieron en Mañana ese mismo día (`keep`) | Si no, `--rerun-today` tras un job completo subiría a Hoy lo preparado para el siguiente laborable | Repetir b sin filtro |
| 2026-12-02 | Una delegada movida a mano fuera de Hoy a cualquier columna pasa a `not_started` | SPEC §5 «mover a mano una delegada»; también desde la columna Delegadas | Solo cuando estaba en Hoy |
| 2026-12-02 | El paso a del job solo actúa una vez por día (marca: `carried.date`) | Con `--rerun-today`, repetir a sacaba de Hoy lo que b acababa de subir | Marcar `closed = P` (mezclaría cierre manual y automático) |
| 2026-12-02 | Con candado, la API solo acepta completar/reabrir (resto → 409 `locked`) | SPEC §2; la regla «mover a mano una delegada» se aplica a las delegadas de su columna. Corrige la decisión anterior tras la revisión | Dejarlo solo a la interfaz |
| 2026-12-02 | Reabrir una tarea que no está hecha no cambia nada | Evita quitar una delegación por error | Forzar `not_started` |
| 2026-12-02 | Las claves de Access se intentan descargar como mucho una vez por minuto; si fallan se usan las de la caché | Una caída de Cloudflare no puede congelar la web ni tumbar el healthcheck | Reintentar en cada petición |
| 2026-12-02 | La autenticación y el almacén corren en el pool de hilos | Son E/S bloqueante (red, SQLite, `flock`) | Handlers `async` directos |
| 2026-12-02 | Los avisos solo se dan por enviados si el envío funciona | Un webhook caído no puede perder el aviso | Marcar antes de enviar |
| 2026-12-02 | Paso a, paso f y abrir el cierre apuntan cada id justo después de moverlo; la repetitiva se apunta como pendiente antes de crearla | Un fallo a mitad no deja movimientos sin registrar ni duplica tareas | Apuntar al final |
| 2026-12-02 | Tarea inexistente → 404; rechazo del almacén → 400; almacén caído → 502 | Códigos de SPEC §8 | Todo 502 |
| 2026-12-02 | Los textos del registro de uso solo admiten `[A-Za-z0-9_:.-]` | Imposible guardar un título o un nombre aunque el cliente se equivoque | Solo límite de longitud |
| 2026-12-02 | En táctil se arrastra desde un asa (`touch-action: none`) manteniendo pulsado 220 ms; con ratón, desde toda la tarjeta | Sin asa, el navegador convierte el gesto en desplazamiento y cancela el arrastre; DESIGN §5 ya prevé el asa | Toda la tarjeta en táctil |
| 2026-12-02 | No se repinta una lista desde que se pulsa una tarjeta hasta que se suelta | SortableJS pierde la tarjeta si se sustituye durante el arrastre | Repintar siempre |
| 2026-12-02 | El aviso de deshacer solo se pausa con ratón real encima o con foco | En táctil, el «hover» que deja un toque lo pausaba para siempre | `mouseenter` |
| 2026-12-02 | E2E del perfil iPhone con Chromium emulando el iPhone; WebKit real con `E2E_WEBKIT=1` | La descarga de WebKit está bloqueada en el entorno de desarrollo | Saltarse el perfil |
| 2026-12-02 | La conexión SQLite admite su uso desde varios hilos (`check_same_thread=False`), protegida por el cerrojo del adaptador | La web atiende desde el pool de hilos; sin esto todas las peticiones fallaban con la base real (detectado al probar el contenedor) | Una conexión por hilo |
| 2026-12-02 | `PLANNER_PUBLIC_ORIGIN` obligatorio y `https` en producción | El anti-CSRF no debe deducir el origen de cabeceras | Deducirlo de `Host` |
| 2026-12-02 | La copia la hace el job (no un contenedor aparte) | Mismo acceso a los datos y a los avisos, un servicio menos | `sqlite3 .backup` por cron del NAS |
| 2026-12-02 | `holidays` y `tzdata` como únicas dependencias del núcleo | Festivos offline y zonas horarias también en la imagen mínima | `date-holidays` en el navegador |

## Registro de cambios

- 2026-12-02 · Fase 0: onboarding (`DECISIONS.md`).
- 2026-12-02 · Fase 1: esquema SQLite 001 y aplicador de migraciones; 33 pruebas en verde dos veces.
- 2026-12-02 · Fase 5 (preparación): imagen, compose endurecido, copias, scripts y guía. Probado en local con Docker (web y job `healthy`, sin capacidades, solo lectura, `/tmp` sin ejecución, ficheros 600/700, copia diaria creada). Corregido: SQLite desde el pool de hilos y la app construida dos veces. Pendiente: pasos en Cloudflare y en el NAS (los hace el usuario).
- 2026-12-02 · Fase 4: interfaz completa y modo de prueba; 30 escenarios E2E de TESTS §2 en dos perfiles (62 en verde dos veces, 2 omitidos por perfil), axe-core sin errores. Corregido en la cola de envío: recargaba el tablero cada 250 ms.
- 2026-12-02 · Fase 3: API, autenticación, job, avisos y registro de uso. Revisión independiente de seguridad: sin fallos graves; 9 correcciones aplicadas (claves de Access sin bloquear la web, candado en la API, falsa alarma «auth», 500 sin cabeceras, avisos no enviados, duplicados en repetitivas, anotaciones a mitad, ids en eventos, detalles de validación). Pendiente para la Fase 5: `PLANNER_PUBLIC_ORIGIN` obligatorio y log de acceso de uvicorn apagado en la imagen. 257 pruebas en verde dos veces.
- 2026-12-02 · Fase 2: núcleo (configuración, calendario, modelo, reglas, adaptador SQLite + almacén falso, reintentos); TESTS 1.1, 1.2, 1.3 (19–25) y 1.6; 162 pruebas en verde dos veces.
