#!/usr/bin/env bash
[ -f "${JC_HOME:-$HOME/jarvis-control}/config.env" ] && . "${JC_HOME:-$HOME/jarvis-control}/config.env"
# autorepara.sh - MARCO GENERICO DE AUTORREPARACION de Jarvis (29/10/2026).
#
# Catalogo de comprobaciones -> receta de reparacion, con:
#   - 2 fallos seguidos antes de actuar (no se repara por un hipo)
#   - reintentos con ESPERA CRECIENTE (2, 4, 8, 16 min) y TOPE de intentos (5): sin bucles
#   - tras cada reparacion se vuelve a comprobar; si pasa -> "recuperado" y contador a 0
#   - ESCALADO a Pau (Telegram+bolita+movil via avisar.sh) UNA sola vez, solo cuando se agotan
#     los intentos; y UN aviso de "recuperado" cuando vuelve (solo si antes se escalo)
#   - registro: logs/autorepara.log y state/recetas.jsonl (una linea por reparacion)
#   - idempotente (flock), cada sonda/reparacion con plazo duro (timeout)
#   - SIN acciones destructivas: solo reset-failed / start / restart de servicios de usuario y
#     scripts de revivir ya existentes. Nunca borra datos, apaga el PC ni escribe a terceros.
#
# INTERRUPTOR:  AUTOREPARA=0 en ~/jarvis-control/autorepara.conf  (o `touch state/autorepara.off`,
#               o `systemctl --user stop jarvis-autorepara.timer`).
#
# Uso:  autorepara.sh              ronda normal (la lanza el timer cada minuto)
#       autorepara.sh --estado     tabla de componentes y su estado
#       autorepara.sh --seco       ronda sin reparar ni avisar (solo muestra que haria)
#       autorepara.sh --olvida X   pone a cero el estado de X (tras arreglarlo a mano)
#
# SEGUNDO ESCALON (Claude): bin/autorepara-claude.sh; apagar con AUTOREPARA_CLAUDE=0 en autorepara.conf.
#
# Para ANADIR una comprobacion: una linea en bin/autorepara.catalogo.sh (no se toca este marco).
set -uo pipefail
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
export PATH="${NODE_BIN_DIR:+$NODE_BIN_DIR:}$HOME/.local/bin:$PATH"

BASE=${JC_HOME:-$HOME/jarvis-control}
LOG=$BASE/logs/autorepara.log
DIR=$BASE/state/autorepara
RECETAS=$BASE/state/recetas.jsonl
CATALOGO=${AUTOREPARA_CATALOGO:-$BASE/bin/autorepara.catalogo.sh}
mkdir -p "$DIR" "$BASE/logs"

# Parametros (se pueden pisar en autorepara.conf o por entorno).
AUTOREPARA=1
FALLOS_MIN=2          # fallos seguidos antes del primer intento
MAX_INTENTOS=5        # tope de reparaciones por averia
ESPERA_BASE=120       # s; espera entre intentos = ESPERA_BASE * 2^(intento-1)
ASENTAR=8             # s que se espera tras reparar antes de volver a comprobar (AUTOREPARA_ASENTAR)
T_PRUEBA=30           # plazo duro de cada sonda (s)
T_REPARA=120          # plazo duro de cada reparacion (s)
[ -f "$BASE/autorepara.conf" ] && . "$BASE/autorepara.conf"
FALLOS_MIN=${AUTOREPARA_FALLOS_MIN:-$FALLOS_MIN}
MAX_INTENTOS=${AUTOREPARA_MAX_INTENTOS:-$MAX_INTENTOS}
ESPERA_BASE=${AUTOREPARA_ESPERA_BASE:-$ESPERA_BASE}
ASENTAR=${AUTOREPARA_ASENTAR:-$ASENTAR}
AVISAR=${AUTOREPARA_AVISAR:-$BASE/bin/avisar.sh}

SECO=0; MODO=ronda; SOLO=""
case "${1:-}" in
  --estado) MODO=estado;;
  --seco) SECO=1;;
  --olvida) MODO=olvida; SOLO="${2:-}";;
  --solo) SOLO="${2:-}";;
esac

log() { echo "[$(date '+%F %T')] $*" >> "$LOG"; [ -n "${AUTOREPARA_VERBOSO:-}" ] && echo "$*"; return 0; }

# --- estado por componente: state/autorepara/<nombre>.env (clave=valor) -------
EST_fallos=0; EST_intentos=0; EST_ultimo=0; EST_escalado=0; EST_desde=0
cargar() { EST_fallos=0; EST_intentos=0; EST_ultimo=0; EST_escalado=0; EST_desde=0
  [ -f "$DIR/$1.env" ] && . "$DIR/$1.env"; }
guardar() { printf 'EST_fallos=%s\nEST_intentos=%s\nEST_ultimo=%s\nEST_escalado=%s\nEST_desde=%s\n' \
  "$EST_fallos" "$EST_intentos" "$EST_ultimo" "$EST_escalado" "$EST_desde" > "$DIR/$1.env.tmp" \
  && mv "$DIR/$1.env.tmp" "$DIR/$1.env"; }

receta() {  # $1=nombre $2=ok|fallo $3=detalle
  python3 - "$RECETAS" "$1" "$2" "$3" <<'PY' 2>/dev/null || true
import json, sys, time
f, nombre, res, det = sys.argv[1:5]
ts = time.strftime("%Y-%m-%d %H:%M:%S")
e = {"id": "auto-%s-%s" % (time.strftime("%y%m%d%H%M%S"), nombre[:20] + "-" + str(__import__("os").getpid())),
     "encargo": "autorreparacion: " + nombre, "tipo": "autorepara",
     "funciona": [det] if res == "ok" else [], "falla": [det] if res != "ok" else [],
     "veces": 1, "ts": ts, "claves": ["autorepara", nombre]}
open(f, "a").write(json.dumps(e, ensure_ascii=False) + "\n")
PY
}

avisar() {  # $1=tipo $2=clave $3=texto
  [ "$SECO" = 1 ] && { log "(seco) aviso $1: $3"; return 0; }
  timeout 60 "$AVISAR" "$1" "$3" --clave "$2" >/dev/null 2>&1 \
    && log "aviso $1 enviado ($2)" || log "aviso $1 NO se pudo enviar ($2)"
}

hay_run_en_vuelo() {
  for p in $(pgrep -f 'openclaw.agent' 2>/dev/null); do
    c=$(tr '\0' ' ' < /proc/$p/cmdline 2>/dev/null) || continue
    case "$c" in *"bash -c"*|*grep*|*autorepara*|*jarvis-salud*) ;; *) [ -n "$c" ] && return 0;; esac
  done; return 1
}

# --- registro del catalogo ----------------------------------------------------
# comp <nombre> <sonda> <reparacion> [proteger=si|no] [condicion]
#   sonda:      comando; exit 0 = sano.   reparacion: comando que intenta arreglarlo.
#   proteger:   si => no reparar mientras haya un turno del agente en vuelo.
#   condicion:  comando; si falla, el componente se IGNORA (p.ej. "el PC esta apagado").
NOMBRES=(); declare -A SONDA REPARA PROTEGE CONDICION
comp() { NOMBRES+=("$1"); SONDA[$1]="$2"; REPARA[$1]="$3"; PROTEGE[$1]="${4:-no}"; CONDICION[$1]="${5:-}"; }
# helpers del catalogo
pc_encendido() { ping -c1 -W2 "$PC_IP" >/dev/null 2>&1; }
puerto() { ss -ltn 2>/dev/null | grep -q ":$1 "; }
export -f pc_encendido puerto
# shellcheck disable=SC1090
. "$CATALOGO"

# --- una comprobacion ---------------------------------------------------------
sonda_ok() { timeout "$T_PRUEBA" bash -c "${SONDA[$1]}" >/dev/null 2>&1; }

revisar() {
  local n="$1" ahora; ahora=$(date +%s)
  if [ -n "${CONDICION[$n]}" ] && ! timeout 10 bash -c "${CONDICION[$n]}" >/dev/null 2>&1; then
    cargar "$n"; if [ "$EST_fallos" -gt 0 ]; then EST_fallos=0; EST_intentos=0; EST_escalado=0; guardar "$n"; fi
    return 0                                     # condicion no se cumple: no es averia
  fi
  cargar "$n"
  if sonda_ok "$n"; then
    if [ "$EST_fallos" -gt 0 ]; then
      local dur=$(( ahora - EST_desde ))
      log "$n: RECUPERADO (tras $EST_fallos fallos, $EST_intentos reparaciones, ${dur}s)"
      if [ "$EST_escalado" = 1 ]; then
        avisar recuperado "autorepara-$n" "Recuperado: $n vuelve a funcionar (estuvo caido unos $((dur/60)) min). Ya no hace falta que hagas nada."
        receta "$n" ok "volvio a funcionar solo/tras ${EST_intentos} intentos (${dur}s)"
      fi
    fi
    EST_fallos=0; EST_intentos=0; EST_ultimo=0; EST_escalado=0; EST_desde=0; guardar "$n"
    return 0
  fi
  # --- falla
  [ "$EST_fallos" -eq 0 ] && EST_desde=$ahora
  EST_fallos=$(( EST_fallos + 1 ))
  if [ "$SECO" = 1 ]; then echo "SECO $n: FALLA (fallos=$EST_fallos) -> haria: ${REPARA[$n]}"; return 0; fi
  if [ "$EST_fallos" -lt "$FALLOS_MIN" ]; then guardar "$n"; log "$n: fallo $EST_fallos (aun no se actua)"; return 0; fi
  if [ "$EST_intentos" -ge "$MAX_INTENTOS" ]; then
    if [ "$EST_escalado" = 3 ] && [ $(( ahora - EST_ultimo )) -gt 120 ] \
       && flock -n "$BASE/state/autorepara-claude/.lock" true 2>/dev/null; then
      # Claude estaba "en curso" pero ya no corre y no dejo resultado (murio): escalar a Pau como siempre
      EST_escalado=1; log "$n: la reparacion con Claude no dejo resultado; ESCALADO a Pau"
      avisar caida "autorepara-$n" "No consigo reparar solo: $n. Recetas fijas agotadas y la reparacion con Claude no terminó. Hace falta que lo mire alguien. Detalle: ~/jarvis-control/logs/autorepara.log. Te aviso cuando vuelva."
    fi
    guardar "$n"; return 0                        # tope agotado: ya se escalo; solo se vigila
  fi
  local espera=$(( ESPERA_BASE * (1 << (EST_intentos > 0 ? EST_intentos - 1 : 0)) ))
  if [ "$EST_intentos" -gt 0 ] && [ $(( ahora - EST_ultimo )) -lt "$espera" ]; then
    guardar "$n"; return 0                        # esperando el backoff
  fi
  if [ "${PROTEGE[$n]}" = si ] && hay_run_en_vuelo; then
    guardar "$n"; log "$n: hay un turno en vuelo, aplazo la reparacion"; return 0
  fi
  EST_intentos=$(( EST_intentos + 1 )); EST_ultimo=$ahora
  log "$n: REPARANDO intento $EST_intentos/$MAX_INTENTOS ($EST_fallos fallos) -> ${REPARA[$n]}"
  local salida; salida=$(timeout "$T_REPARA" bash -c "${REPARA[$n]}" 2>&1 | tail -c 300 | tr '\n' ' ')
  [ -n "$salida" ] && log "$n: salida reparacion: $salida"
  sleep "$ASENTAR"
  if sonda_ok "$n"; then
    log "$n: REPARADO en el intento $EST_intentos"
    receta "$n" ok "reparado en el intento $EST_intentos con: ${REPARA[$n]}"
    if [ "$EST_escalado" = 1 ]; then
      avisar recuperado "autorepara-$n" "Recuperado: $n vuelve a funcionar (lo he reparado yo solo)."
    fi
    EST_fallos=0; EST_intentos=0; EST_ultimo=0; EST_escalado=0; EST_desde=0; guardar "$n"
    return 0
  fi
  log "$n: sigue fallando tras el intento $EST_intentos"
  receta "$n" fallo "intento $EST_intentos con '${REPARA[$n]}' no lo arregla"
  if [ "$EST_intentos" -ge "$MAX_INTENTOS" ] && [ "$EST_escalado" = 0 ] && [ "${AUTOREPARA_CLAUDE:-1}" != 0 ] \
     && [ -x "$BASE/bin/autorepara-claude.sh" ]; then
    # SEGUNDO ESCALON: reparacion inteligente con Claude (en segundo plano; el avisa a Pau al terminar)
    local rc; rc=$("$BASE/bin/autorepara-claude.sh" "$n" --fondo 2>/dev/null | tail -1)
    log "$n: recetas fijas agotadas -> escalon Claude: ${rc:-?}"
    if [ "$rc" = lanzado ]; then
      EST_escalado=3; receta "$n" fallo "recetas fijas agotadas; se lanza reparacion con Claude"; guardar "$n"; return 0
    fi
  fi
  if [ "$EST_intentos" -ge "$MAX_INTENTOS" ] && [ "$EST_escalado" != 1 ] && [ "$EST_escalado" != 3 ]; then
    EST_escalado=1
    log "$n: ESCALADO a Pau tras $EST_intentos intentos fallidos"
    avisar caida "autorepara-$n" "No consigo reparar solo: $n. Lo he intentado $EST_intentos veces (reinicios con espera creciente) y sigue fallando. Hace falta que lo mire alguien. Detalle: ~/jarvis-control/logs/autorepara.log. Te aviso cuando vuelva."
  fi
  guardar "$n"
}

# --- modos --------------------------------------------------------------------
if [ "$MODO" = estado ]; then
  printf '%-26s %-6s %-9s %-8s %s\n' COMPONENTE FALLOS INTENTOS ESCALADO SONDA
  for n in "${NOMBRES[@]}"; do cargar "$n"
    sonda_ok "$n" && s=ok || s=FALLA
    printf '%-26s %-6s %-9s %-8s %s\n' "$n" "$EST_fallos" "$EST_intentos" "$EST_escalado" "$s"
  done; exit 0
fi
if [ "$MODO" = olvida ]; then rm -f "$DIR/${SOLO:?falta nombre}.env"; echo "estado de $SOLO a cero"; exit 0; fi

if [ "$AUTOREPARA" = 0 ] || [ "${AUTOREPARA_OFF:-}" = 1 ] || [ -e "$BASE/state/autorepara.off" ]; then
  [ -t 1 ] && echo "AUTOREPARA=0: apagado, no hago nada"; exit 0
fi

exec 9>"$DIR/.lock"
flock -n 9 || { log "ronda anterior aun en marcha, salgo"; exit 0; }

for n in "${NOMBRES[@]}"; do
  [ -n "$SOLO" ] && [ "$SOLO" != "$n" ] && continue
  revisar "$n"
done
exit 0
