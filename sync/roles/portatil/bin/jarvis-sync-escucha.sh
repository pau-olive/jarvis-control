#!/usr/bin/env bash
# jarvis-sync-escucha.sh — actualizacion INMEDIATA desde el servidor.
#
# El servidor no puede llamar a la puerta del portatil (esta detras de NAT). Asi
# que es esta maquina la que abre y MANTIENE un canal hacia el servidor: por SSH
# lanza alli un `inotifywait -m` (modo monitor, continuo) sobre jarvis-control.
# Ese proceso remoto se queda vivo y va escupiendo una linea por cada cambio;
# aqui las leemos y disparamos jarvis-sync.sh en el acto.
#
# Por que -m y no una espera de un solo evento: si el inotifywait muriera tras
# cada aviso, mientras nosotros sincronizamos (unos segundos) NADIE estaria
# mirando el servidor y se perderian los cambios de esa ventana (medido: hasta
# 35 s de retraso). Con -m el vigilante remoto nunca se baja; los eventos que
# lleguen mientras sincronizamos se quedan en la tuberia y se atienden despues.
#
# No es sondeo: sin cambios no hay trafico. Si se cae la red, el bucle reabre el
# canal, y cada reapertura empieza por una sincronizacion completa: asi la
# maquina que estuvo apagada se pone al dia sola, sin que nadie la toque.
#
# El timer jarvis-sync.timer sigue existiendo, pero solo como RED DE SEGURIDAD.
set -u

# systemd NO define HOME en los servicios de sistema. Sin esto, con `set -u` el
# script moria en la primera ruta que usara ~ (y la sincronizacion no ocurria).
if [ -z "${HOME:-}" ]; then
  HOME="$(getent passwd "$(id -u)" 2>/dev/null | cut -d: -f6)"
  [ -n "$HOME" ] || HOME=/root
  export HOME
fi

CONF=/etc/jarvis-sync.conf
# shellcheck disable=SC1090
. "$CONF"

JS_SRV_PORT="${JS_SRV_PORT:-222}"
JS_SRV_USER="${JS_SRV_USER:-jarvis}"
JS_SRV_HOME="${JS_SRV_HOME:-${JC_HOME:-$HOME/jarvis-control}}"
JS_LOG="${JS_LOG:-$HOME/jarvis-sync.log}"
SYNC="${JS_SYNC_BIN:-$(dirname "$0")/jarvis-sync.sh}"

log() { printf '[%s] escucha: %s\n' "$(date '+%F %T')" "$*" >>"$JS_LOG"; }

SSH_OPTS=(-i "$JS_SRV_KEY" -o IdentitiesOnly=yes -o BatchMode=yes
          -o ConnectTimeout=15 -o StrictHostKeyChecking=accept-new
          -o ServerAliveInterval=20 -o ServerAliveCountMax=3)

# Carpetas que no se sincronizan y que por tanto no deben despertar a nadie.
# Excluir sync/estado/ es IMPRESCINDIBLE: ahi deja cada maquina su latido y, sin
# esta exclusion, cada sincronizacion dispararia la siguiente en bucle infinito.
EXCLUIR='(/state/|/logs/|/\.git/|/sync/estado/|/__pycache__/|/\.venv|\.bak|\.pyc$|~$|\.swp$|/4913$)'

# Lanza el sincronizador y deja constancia de como fue.
disparar() {
  local motivo="$1" salida rc
  salida="$("$SYNC" 2>&1)"; rc=$?
  case $rc in
    0) : ;;
    2) log "($motivo) el servidor no responde; la maquina se queda como estaba" ;;
    *) log "($motivo) el sincronizador fallo rc=$rc :: $(echo "$salida" | tail -3 | tr '\n' ' ')" ;;
  esac
}

while true; do
  # Cada vez que se abre (o reabre) el canal, primero ponerse al dia: cubre el
  # arranque de la maquina y todo lo que cambiara mientras estuvo desconectada.
  disparar "puesta al dia"

  ssh "${SSH_OPTS[@]}" -p "$JS_SRV_PORT" "${JS_SRV_USER}@${JS_SRV_HOST}" \
    "inotifywait -m -q -r -e close_write,create,move,moved_to,delete \
       --exclude '$EXCLUIR' --format '%w%f (%e)' '$JS_SRV_HOME'" 2>/dev/null \
  | while IFS= read -r evento; do
      sleep 1                                   # margen para que acabe la escritura
      while read -r -t 0.3 _extra; do :; done   # agrupa la rafaga en un solo pase
      log "cambio en el servidor: $evento -> sincronizando ya"
      disparar "cambio"
    done

  log "canal con el servidor cerrado; se reabre en 10 s"
  sleep 10
done
