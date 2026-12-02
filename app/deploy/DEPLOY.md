# Despliegue en el NAS con Cloudflare Tunnel + Access

Orden obligatorio (SPEC §10): **primero la protección (Access), después la ruta pública (túnel)**. El dominio no debe
quedar nunca abierto. Cada paso marcado con **⚠** sale hacia fuera: hazlo solo cuando el anterior esté comprobado.

Necesitas: Docker con `docker compose` en el NAS, un dominio gestionado en Cloudflare y acceso a Cloudflare Zero Trust
(el plan gratuito basta para una persona).

---

## 1 · Preparar el NAS (local, reversible)

```bash
git clone <tu-repo> planificador && cd planificador/app
docker build -t planificador:latest .
```

Carpetas (datos en un disco, copias en **otro**):

```bash
sudo mkdir -p /RUTA/DATOS/planificador /RUTA/OTRO-DISCO/planificador-copias
sudo chown 10001:10001 /RUTA/DATOS/planificador /RUTA/OTRO-DISCO/planificador-copias
sudo chmod 700 /RUTA/DATOS/planificador /RUTA/OTRO-DISCO/planificador-copias
```

Configuración sin secretos:

```bash
cd deploy
cp .env.example .env
nano .env        # PLANNER_DATA_PATH, PLANNER_BACKUP_PATH; el dominio y Access se rellenan en el paso 2
```

Secretos (fuera de git, 600). El correo permitido:

```bash
mkdir -p secrets && chmod 700 secrets
nano secrets/allowed_emails          # una línea con tu correo
chmod 600 secrets/allowed_emails && sudo chown 10001:10001 secrets/allowed_emails
```

## 2 · ⚠ Crear la aplicación de Access (protección)

En **Cloudflare Zero Trust → Access → Applications → Add an application → Self-hosted**:

1. **Application domain**: el subdominio que vas a usar (p. ej. `plan.tudominio.es`), ruta vacía (todo el dominio).
2. **Session duration**: la que prefieras (p. ej. 1 mes, para no pedir el código cada día en el iPhone).
3. **Policy**: *Allow* · *Include* · **Emails** = tu correo (el mismo de `secrets/allowed_emails`). Nada más.
4. **Login methods**: *One-time PIN* (código por correo).
5. Guarda y copia:
   - el **Application Audience (AUD) Tag** → `PLANNER_ACCESS_AUD` en `.env`;
   - tu **team domain** (`<equipo>.cloudflareaccess.com`, en *Settings → Custom Pages* o en la URL del login)
     → `PLANNER_ACCESS_TEAM_DOMAIN`;
   - pon `PLANNER_PUBLIC_ORIGIN=https://plan.tudominio.es`.

Todavía **no** hay ruta pública: el dominio no apunta a nada.

## 3 · Arrancar web y job (sin túnel)

```bash
./preflight.sh          # fallará solo por cloudflared.env: es lo siguiente
docker compose up -d web job
docker compose ps        # web y job «healthy»
docker compose logs --tail 20
```

Los logs nunca llevan títulos ni contenido (`[http] … path=/api/tasks/{id}`).

## 4 · ⚠ Crear el túnel (todavía sin ruta pública)

**Zero Trust → Networks → Tunnels → Create a tunnel → Cloudflared**, nombre `planificador`. Copia el **token**
(la cadena larga del comando `cloudflared … run --token …`) y guárdalo **solo** en el NAS:

```bash
printf 'TUNNEL_TOKEN=%s\n' 'PEGA_AQUI_EL_TOKEN' > secrets/cloudflared.env
chmod 600 secrets/cloudflared.env
./preflight.sh          # ahora todo «ok»
docker compose up -d cloudflared
docker compose logs cloudflared --tail 20     # «Registered tunnel connection»
```

En Cloudflare el túnel aparece como *Healthy*. Sin «Public Hostname» todavía no publica nada.

## 5 · ⚠ Publicar la ruta (solo con Access ya creado)

En el túnel → **Public Hostname → Add**: subdominio `plan`, dominio `tudominio.es`, servicio **HTTP** · `web:8000`.

Comprueba **desde fuera** (con los datos del móvil, no desde tu wifi) que sin sesión no se entra:

```bash
./check-public.sh https://plan.tudominio.es
```

Debe decir «Protegido». Si algo responde 200 sin sesión: **borra la Public Hostname** y revisa el paso 2.

## 6 · Entrar

Abre `https://plan.tudominio.es` en el iPhone → código por correo → la app. Añádela a la pantalla de inicio
(Compartir → «Añadir a pantalla de inicio»).

---

## Operación

| Qué | Cómo |
|---|---|
| Estado | `docker compose ps` · `docker compose logs --tail 50 web job` |
| Rehacer el día | `docker compose exec job planner-job --rerun-today` |
| Copia ahora | `docker compose exec job planner-backup --force` |
| Informe de uso | `docker compose exec job ux-report --days 7` |
| Actualizar | `git pull && docker build -t planificador:latest .. && docker compose up -d` |
| Avisos (P13) | crear `secrets/alert.json` (`{"kind":"ntfy","url":"https://…","token":"…"}`, 600, propietario 10001) y descomentar `alert` en `docker-compose.yml` |

La copia diaria se hace sola a partir de las 00:30 (una por día, se guardan 30) en `PLANNER_BACKUP_PATH`:
`planner-AAAA-MM-DD/planner.db` (copia en caliente con `integrity_check`), `settings.json` y `state.json`.

## Recuperación

```bash
docker compose stop web job
# 1. Guardar aparte el estado actual (no se pisa nada sin copia)
sudo cp -a /RUTA/DATOS/planificador /RUTA/OTRO-DISCO/planificador-antes-de-restaurar-$(date +%F-%H%M)
# 2. Restaurar la copia elegida
sudo cp /RUTA/OTRO-DISCO/planificador-copias/planner-AAAA-MM-DD/* /RUTA/DATOS/planificador/
sudo rm -f /RUTA/DATOS/planificador/planner.db-wal /RUTA/DATOS/planificador/planner.db-shm
sudo chown 10001:10001 /RUTA/DATOS/planificador/* && sudo chmod 600 /RUTA/DATOS/planificador/*
docker compose start web job
```
