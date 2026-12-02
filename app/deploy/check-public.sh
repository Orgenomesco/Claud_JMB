#!/usr/bin/env bash
# Comprueba DESDE FUERA (p. ej. con los datos del móvil) que sin sesión no se entra.
# Uso: ./check-public.sh https://plan.tudominio.es
# Correcto: cada ruta responde 302/303 hacia *.cloudflareaccess.com o 401/403; nunca 200 con la app.
set -u
base="${1:?uso: $0 https://plan.tudominio.es}"
fail=0
for path in / /api/board /api/me /health /livez /index.html /js/app.js; do
  out="$(curl -s -o /dev/null -w '%{http_code} %{redirect_url}' --max-time 15 "$base$path")"
  code="${out%% *}"; loc="${out#* }"
  case "$code" in
    301|302|303|307|308)
      if [[ "$loc" == https://*.cloudflareaccess.com/* ]]; then echo "  ok    $path → login de Access";
      else echo "  FALLO $path → redirige a $loc"; fail=1; fi ;;
    401|403) echo "  ok    $path → $code" ;;
    *) echo "  FALLO $path → $code (¡la app responde sin sesión!)"; fail=1 ;;
  esac
done
[ $fail = 0 ] && echo "Protegido: sin sesión no se entra." || { echo "NO publiques hasta corregirlo."; exit 1; }
