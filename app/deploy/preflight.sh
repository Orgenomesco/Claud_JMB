#!/usr/bin/env bash
# Comprobaciones antes de arrancar (no cambia nada). Uso: ./preflight.sh
set -u
cd "$(dirname "$0")"
fail=0
ok() { printf '  ok   %s\n' "$1"; }
ko() { printf '  FALLO %s\n' "$1"; fail=1; }

[ -f .env ] || { echo "Falta .env (cp .env.example .env)"; exit 1; }
# shellcheck disable=SC1091
set -a; . ./.env; set +a

echo "Configuración"
case "${PLANNER_PUBLIC_ORIGIN:-}" in
  https://*.*) [[ "$PLANNER_PUBLIC_ORIGIN" == *example.com* ]] && ko "PLANNER_PUBLIC_ORIGIN sigue siendo el de ejemplo" || ok "PLANNER_PUBLIC_ORIGIN" ;;
  *) ko "PLANNER_PUBLIC_ORIGIN debe ser https://dominio" ;;
esac
[[ "${PLANNER_ACCESS_TEAM_DOMAIN:-}" == *.cloudflareaccess.com && "$PLANNER_ACCESS_TEAM_DOMAIN" != tu-equipo.* ]] \
  && ok "PLANNER_ACCESS_TEAM_DOMAIN" || ko "PLANNER_ACCESS_TEAM_DOMAIN (equipo.cloudflareaccess.com)"
[[ ${#PLANNER_ACCESS_AUD} -ge 32 ]] && ok "PLANNER_ACCESS_AUD" || ko "PLANNER_ACCESS_AUD (cópialo de la aplicación de Access)"

echo "Carpetas"
for v in PLANNER_DATA_PATH PLANNER_BACKUP_PATH; do
  d="${!v:-}"
  if [ -z "$d" ] || [ ! -d "$d" ]; then ko "$v no existe: ${d:-vacío}"; continue; fi
  owner="$(stat -c '%u:%g' "$d")"; mode="$(stat -c '%a' "$d")"
  [ "$owner" = "10001:10001" ] && ok "$v propietario 10001" || ko "$v propietario $owner (sudo chown 10001:10001 \"$d\")"
  [ "$mode" = "700" ] && ok "$v permisos 700" || ko "$v permisos $mode (sudo chmod 700 \"$d\")"
done
if [ -n "${PLANNER_DATA_PATH:-}" ] && [ -n "${PLANNER_BACKUP_PATH:-}" ] && [ -d "$PLANNER_DATA_PATH" ] && [ -d "$PLANNER_BACKUP_PATH" ]; then
  [ "$(stat -c %d "$PLANNER_DATA_PATH")" != "$(stat -c %d "$PLANNER_BACKUP_PATH")" ] \
    && ok "las copias van a otro disco" || ko "las copias están en el mismo disco que los datos"
fi

echo "Secretos (sin enseñar su contenido)"
for f in secrets/allowed_emails secrets/cloudflared.env; do
  if [ ! -f "$f" ]; then ko "falta $f"; continue; fi
  mode="$(stat -c '%a' "$f")"
  [ "$mode" = "600" ] || [ "$mode" = "400" ] && ok "$f permisos $mode" || ko "$f permisos $mode (chmod 600)"
done
[ -f secrets/allowed_emails ] && { [ "$(stat -c '%u' secrets/allowed_emails)" = "10001" ] && ok "allowed_emails legible por la app" || ko "allowed_emails: sudo chown 10001:10001 secrets/allowed_emails"; }
[ -f secrets/cloudflared.env ] && { grep -q '^TUNNEL_TOKEN=.\{40,\}' secrets/cloudflared.env && ok "cloudflared.env tiene TUNNEL_TOKEN" || ko "cloudflared.env sin TUNNEL_TOKEN"; }
ignored=1
for p in deploy/.env deploy/secrets/allowed_emails deploy/secrets/cloudflared.env; do
  git -C .. check-ignore -q "$p" 2>/dev/null || ignored=0
done
[ $ignored = 1 ] && ok ".env y secrets/ ignorados por git" || ko "revisa que .env y secrets/ estén en .gitignore"

echo
[ $fail = 0 ] && echo "Todo listo." || { echo "Corrige los fallos antes de arrancar."; exit 1; }
