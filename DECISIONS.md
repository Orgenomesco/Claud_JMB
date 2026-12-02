Versión del kit: 0.1.0

# DECISIONS · Planificador diario

Resultado del cuestionario de `es/ONBOARDING.md` (2026-12-02). Sin secretos.

| # | Tema | Decisión |
|---|---|---|
| P1 | Almacén | **SQLite local** (tablas `tasks` e `inbox`, WAL, migraciones versionadas). Inbox con formulario `POST /api/inbox`. El paso h del job no aplica. |
| P1b | Importación | **No**; se empieza de cero. |
| P2 | Alojamiento | **Servidor propio / NAS con Docker**: una imagen, dos contenedores (web y job) con `docker compose`. |
| P3 | Acceso externo | **Solo red local** (cambio del 2026-12-02): sin Cloudflare, sin túnel ni puertos abiertos en el router. HTTP simple en `http://IP-del-NAS:8080`. Desde fuera de casa no se accede. |
| P4 | Autenticación | **Usuario y contraseña propios** (cambio del 2026-12-02): hash Argon2id, cookie de sesión `HttpOnly` + `SameSite`, 10 fallos → IP bloqueada 15 min. Sin correo. |
| P5 | Usuarios | **Uno**: usuario `yo`. La contraseña la pone el usuario en el NAS con un comando; nunca pasa por el chat ni por git. |
| P6 | Idioma de la interfaz | **Español**. |
| P7 | Festivos | **España + Comunidad de Madrid** (librería `holidays`, `ES`, subdivisión `MD`). Festivos locales que falten → días libres en Ajustes. |
| P8 | Zona horaria | **Europe/Madrid**. |
| P9 | Laborables / cambio de día | **Lunes a viernes**; cambio de día a las **00:00** (job a las 00:05). |
| P10 | Dispositivos | **iPhone/iPad (Safari)**: aviso «Tenla como app», icono 180×180, E2E con WebKit (se mantienen ambos diseños). |
| P11 | Paleta | **Grafito**. |
| P12 | Tema | **Automático** (según el sistema). |
| P13 | Avisos de fallo | **Pendiente** (sin respuesta). Hasta decidir: solo visibles en la web. |
| P14 | Copias de seguridad | **Otro disco del NAS**: copia diaria consistente (`sqlite3 .backup` / `VACUUM INTO`). Ruta concreta pendiente. |

## Pila

Python 3.12 + FastAPI + uvicorn · `holidays` · HTML/CSS/JS sin framework, SortableJS alojado en el repo ·
pytest + Playwright (WebKit + Chromium) · Docker + `docker compose`. El código va en `app/`.

## Pendientes

- P13: canal de avisos (ntfy, Telegram, correo o ninguno).
- P14: ruta del disco de copias en el NAS.
- Fase 5: IP del NAS y puerto (por defecto 8080).
