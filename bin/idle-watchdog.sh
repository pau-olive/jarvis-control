#!/usr/bin/env bash
# Vigilante de inactividad: si el PC Windows lleva demasiado tiempo sin uso,
# avisa por Telegram y lo apaga tras un margen de gracia.
#
# Pensado para ejecutarse cada 5 minutos (systemd timer).
# El aviso solo se manda UNA vez por ciclo de encendido; el estado vive en state/.
set -euo pipefail
source ${JC_HOME:-$HOME/jarvis-control}/config.env

STATE="$JC_HOME/state/idle-warned"
LOG="$JC_HOME/logs/idle.log"
log() { echo "[$(date '+%F %T')] $*" >> "$LOG"; }

# 1. Si el PC está apagado, limpiamos estado y salimos.
if [ "$("$JC_HOME/bin/pc-ctl.sh" status)" != "ready" ]; then
  [ -f "$STATE" ] && rm -f "$STATE" && log "PC apagado/inaccesible: estado de aviso reiniciado."
  exit 0
fi

# 2. Consultamos inactividad real del usuario en Windows.
IDLE_SECS=$("$JC_HOME/bin/pc-ctl.sh" idle 2>/dev/null | tr -dc '0-9') || true
if [ -z "${IDLE_SECS:-}" ]; then
  log "No se pudo leer la inactividad del PC. Sin acción."
  exit 0
fi
IDLE_MINS=$(( IDLE_SECS / 60 ))

# 3. Si hay actividad reciente, cancelamos cualquier apagado pendiente.
if [ "$IDLE_MINS" -lt "$IDLE_MINUTES" ]; then
  if [ -f "$STATE" ]; then
    "$JC_HOME/bin/pc-ctl.sh" cancel-shutdown >/dev/null 2>&1 || true
    rm -f "$STATE"
    # 13/09/2026: ya no se avisa de esto. Que Pau mueva el raton y se cancele un
    # apagado que el no llego a ver es fontaneria: no hay nada que contarle.
    log "Actividad detectada (${IDLE_MINS}min). Apagado cancelado."
  fi
  exit 0
fi

# 3.5. Si Jarvis ha operado el PC en los últimos 15 min, no lo apagamos: puede
# estar en mitad de una tarea remota aunque el usuario no toque teclado/ratón.
ACT="$JC_HOME/state/last-jarvis-activity"
if [ -f "$ACT" ] && [ $(( $(date +%s) - $(stat -c %Y "$ACT") )) -lt 900 ]; then
  log "Actividad reciente de Jarvis (<15min). No se apaga."
  exit 0
fi

# 4. Inactividad superada.
if [ ! -f "$STATE" ]; then
  # Primer aviso: programamos apagado con margen de gracia.
  GRACE_SECS=$(( IDLE_GRACE_MINUTES * 60 ))
  "$JC_HOME/bin/pc-ctl.sh" shutdown "$GRACE_SECS" >/dev/null 2>&1 || true
  date +%s > "$STATE"
  log "Inactividad de ${IDLE_MINS}min. Apagado programado en ${IDLE_GRACE_MINUTES}min."
  # Este SI se queda: le vamos a apagar el PC y tiene 5 minutos para impedirlo.
  # Desde el 13/09/2026 va por avisar.sh, o sea que sale por los TRES canales
  # (Telegram, bolita y movil) igual que cualquier otro aviso.
  "$JC_HOME/bin/avisar.sh" maquina "$PC_NAME lleva ${IDLE_MINS} min sin uso: lo apago en ${IDLE_GRACE_MINUTES} min. Mueve el raton para cancelarlo, o pideme que lo cancele." \
    --clave pc-apagado-por-inactividad --forzar >/dev/null 2>&1 || true
else
  log "Apagado ya programado (inactivo ${IDLE_MINS}min). Esperando."
fi
