#!/usr/bin/env bash
# Reinicia servicios de Jarvis SIN llevarse por delante una pregunta de Pau.
#
# NACE EL 10/09/2026. Ese dia se reinicio `jarvis-voice-bridge` para desplegar
# un arreglo mientras Pau tenia un turno en marcha: el proceso `openclaw agent`
# murio con el, el chat recibio un "RemoteDisconnected" y el mensaje se quedo
# sin respuesta para siempre. Desde fuera eso se ve como "no me contesta".
# El puente ya publica lo que esta atendiendo en /health; esto lo mira antes.
#
#   reiniciar-seguro.sh jarvis-voice-bridge [otra-unidad ...]
#   reiniciar-seguro.sh --espera 600 jarvis-gemini-proxy
#   reiniciar-seguro.sh --forzar jarvis-voice-bridge   # reinicia igualmente
#
# Devuelve 0 si reinicio, 1 si no lo hizo por haber trabajo en marcha.
set -uo pipefail
BASE=${JC_HOME:-$HOME/jarvis-control}
PUENTE="${JARVIS_PUENTE:-http://127.0.0.1:18830}"
ESPERA=300            # cuanto se aguanta a que termine el turno
FORZAR=0
UNIDADES=()

while [ $# -gt 0 ]; do
  case "$1" in
    --espera) ESPERA="${2:?}"; shift 2 ;;
    --forzar) FORZAR=1; shift ;;
    -*) echo "opcion desconocida: $1" >&2; exit 2 ;;
    *) UNIDADES+=("$1"); shift ;;
  esac
done
[ ${#UNIDADES[@]} -gt 0 ] || { echo "uso: reiniciar-seguro.sh <unidad> [...]" >&2; exit 2; }

# Que hay en marcha ahora mismo. Si el puente no contesta no hay turno que
# proteger (o ya esta caido), asi que se sigue.
en_curso() {
  curl -s -m 5 "$PUENTE/health" 2>/dev/null \
    | python3 -c "
import json,sys
try:
    d=json.load(sys.stdin)
except Exception:
    print(''); raise SystemExit
c=d.get('en_curso') or []
print(' | '.join(f\"{x.get('sesion')}: {x.get('texto','')[:60]} ({x.get('segundos')}s)\" for x in c))
" 2>/dev/null
}

t0=$(date +%s)
while :; do
  QUE=$(en_curso)
  [ -n "$QUE" ] || break
  if [ "$FORZAR" = 1 ]; then
    echo "AVISO: hay un turno en marcha y se reinicia igualmente ($QUE)"
    break
  fi
  AHORA=$(date +%s)
  if [ $((AHORA - t0)) -ge "$ESPERA" ]; then
    echo "NO reinicio: sigue habiendo trabajo en marcha tras ${ESPERA}s -> $QUE" >&2
    echo "   (usa --forzar si de verdad hace falta, o --espera <segundos>)" >&2
    exit 1
  fi
  echo "esperando a que termine el turno de Pau ($QUE)..."
  sleep 5
done

for u in "${UNIDADES[@]}"; do
  systemctl --user restart "$u" && echo "reiniciado: $u" || {
    echo "ERROR reiniciando $u" >&2; exit 1; }
done

# Que quede constancia: si algo se rompe despues, esta linea dice quien lo toco.
mkdir -p "$BASE/logs"
echo "[$(date '+%F %T')] reinicio seguro: ${UNIDADES[*]}" >> "$BASE/logs/reinicios.log"
