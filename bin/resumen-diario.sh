#!/usr/bin/env bash
[ -f "${JC_HOME:-$HOME/jarvis-control}/config.env" ] && . "${JC_HOME:-$HOME/jarvis-control}/config.env"
# resumen-diario.sh — El parte de una vez al dia para Pau, por Telegram.
#
# Corto y util: que esta roto, que se recupero, con que esta pensando Jarvis,
# cuanta cuota queda y que maquinas hay vivas. Llega EN SILENCIO (sin sonido).
# Lo lanza avisos-vigia.sh a la hora que diga RESUMEN_HORA en avisos.conf.
#
#   resumen-diario.sh            manda el resumen
#   resumen-diario.sh --ver      lo enseña por pantalla, sin mandarlo

set -uo pipefail
BASE=${JC_HOME:-$HOME/jarvis-control}
SALUD=$BASE/state/salud.json
CLAVES=$BASE/state/gemini-claves-estado.json
MODELO=$BASE/state/modelo-actual.json
LOG=$BASE/logs/avisos.log

jq_py() { python3 -c "$1" 2>/dev/null; }

# --- que esta roto ------------------------------------------------------------
rotas=""; ok=0
if [ -f "$SALUD" ]; then
  while IFS='=' read -r pieza fallos; do
    [ -z "$pieza" ] && continue
    if [ "${fallos:-0}" -ge 2 ]; then rotas="$rotas
  [CAIDA] $pieza"; else ok=$(( ok + 1 )); fi
  done < <(jq_py "
import json
for k, v in json.load(open('$SALUD')).items():
    print(f'{k}={v}')")
fi

# --- cuota de claves ----------------------------------------------------------
claves_txt="(no lo se)"
if [ -f "$CLAVES" ]; then
  claves_txt=$(jq_py "
import json
d = json.load(open('$CLAVES'))
print(f\"{d.get('utiles_hoy','?')} útiles de {d.get('total','?')} \"
      f\"({d.get('disponibles_ahora','?')} listas ahora, {d.get('cuentas_vivas','?')} cuentas)\")")
fi

# --- con que esta pensando ----------------------------------------------------
modelo_txt="(no lo se)"
if [ -f "$MODELO" ]; then
  modelo_txt=$(jq_py "
import json
d = json.load(open('$MODELO'))
print(f\"{d.get('modelo','?')} — {d.get('estado','?')}\")")
fi

# --- maquinas -----------------------------------------------------------------
maquinas=""
ping -c1 -W2 "$PC_IP" >/dev/null 2>&1 && maquinas="$maquinas PC OK" || maquinas="$maquinas PC CAIDO"
ss -ltn 2>/dev/null | grep -q '127.0.0.1:2242' && maquinas="$maquinas portátil OK" || maquinas="$maquinas portátil CAIDO"
ss -ltn 2>/dev/null | grep -q '127.0.0.1:2243' && maquinas="$maquinas móvil OK" || maquinas="$maquinas móvil CAIDO"

# --- que ha pasado hoy --------------------------------------------------------
hoy=$(date +%F)
caidas_hoy=$(grep -c "^\[$hoy.*ENVIADO.*\[caida\]" "$LOG" 2>/dev/null || :)
recup_hoy=$(grep -c "^\[$hoy.*ENVIADO.*\[recuperado\]" "$LOG" 2>/dev/null || :)
tareas_hoy=$(grep "^\[$hoy.*ENVIADO.*\[tarea\]" "$LOG" 2>/dev/null | sed 's/.*\[tarea\] //' | tail -5)
callados=$(grep -c "^\[$hoy.*\(REPETIDO\|DESCARTADO\)" "$LOG" 2>/dev/null || :)

# --- servidor -----------------------------------------------------------------
disco=$(df -h / 2>/dev/null | awk 'NR==2 {print $5" usado, "$4" libre"}')
carga=$(uptime | sed 's/.*load average: //')

# --- montar el mensaje --------------------------------------------------------
msg="<b>Parte del día — $(date '+%A %d/%m')</b>

<b>Cómo estoy</b>"
if [ -n "$rotas" ]; then
  msg="$msg
Hay cosas rotas:$rotas
($ok piezas bien)"
else
  msg="$msg
Todo en pie ($ok piezas revisadas, ninguna caída)."
fi

msg="$msg

<b>Cuota</b>: $claves_txt
<b>Pensando con</b>: $modelo_txt
<b>Tus máquinas</b>:$maquinas
<b>Servidor</b>: disco $disco · carga $carga

<b>Hoy</b>: $caidas_hoy caída(s), $recup_hoy recuperación(es)."
if [ -n "$tareas_hoy" ]; then
  msg="$msg
Terminé:"
  while IFS= read -r t; do msg="$msg
  [HECHO] $t"; done <<< "$tareas_hoy"
fi
if [ "${callados:-0}" -gt 0 ]; then
  msg="$msg
Me callé $callados aviso(s) repetidos para no darte la lata."
fi

if [ "${1:-}" = "--ver" ]; then
  printf '%s\n' "$msg" | sed 's/<[^>]*>//g'
  exit 0
fi

exec "$BASE/bin/avisar.sh" resumen "$msg" --clave "resumen-$hoy"
