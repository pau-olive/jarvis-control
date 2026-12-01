#!/usr/bin/env bash
# Despierta el PC de Windows y espera a que esté operativo.
#
# Uso: wake-pc.sh [--quiet] [--no-wait] [--simulacro]
#
# RED (14/09/2026): el PC va por CABLE (Realtek 2.5GbE) con Wake-on-LAN por
# Magic Packet. NO va por Wi-Fi (eso era un error antiguo de este script).
#
# ORDEN DE ENCENDIDO (14/09/2026, "no pulsar con Pau delante"):
#   1. Si CUALQUIER señal dice que el PC está encendido -> no se hace nada.
#   2. Magic Packet (WoL) y se espera WOL_ESPERA s (tras una suspensión despierta
#      en ~16 s).
#   3. Se vuelven a mirar TODAS las señales independientes: varios pings
#      espaciados, puerto sshd, túnel CDP 19222, `pc-ctl.sh status`, ARP y el
#      estado de la placa Tuya.
#   4. SOLO si todas dicen "apagado/dormido" se pulsa la placa Tuya (que aprieta
#      el botón de power: con el PC encendido lo APAGARÍA o lo suspendería).
#      Nunca dos pulsaciones en menos de PULSO_ENFRIAMIENTO s.
#   Cada decisión queda en logs/wake.log.
#
# --no-wait   : solo manda el WoL (nunca pulsa: sin esperar no hay certeza).
# --simulacro : no manda WoL ni pulsa; solo dice qué haría. Para pruebas:
#     WAKE_PING_IP=192.0.2.254     pings contra otra IP (simula "falla el ping")
#     WAKE_SIM_APAGADAS=todas      o lista "ping,ssh,cdp,pcctl,arp,tuya": fuerza
#                                  esas señales a "no responde"
#     WOL_ESPERA=5                 acorta la espera
set -uo pipefail
source ${JC_HOME:-$HOME/jarvis-control}/config.env

QUIET=0; WAIT=1; SIM=0
for a in "$@"; do
  case "$a" in
    --quiet)     QUIET=1 ;;
    --no-wait)   WAIT=0 ;;
    --simulacro) SIM=1 ;;
  esac
done

WOL_ESPERA="${WOL_ESPERA:-45}"
PULSO_ENFRIAMIENTO="${PULSO_ENFRIAMIENTO:-600}"
PING_IP="$PC_IP"; SIM_APAGADAS=""
if [ "$SIM" = 1 ]; then
  PING_IP="${WAKE_PING_IP:-$PC_IP}"
  SIM_APAGADAS="${WAKE_SIM_APAGADAS:-}"
fi
SELLO_PULSO="$JC_HOME/state/wake-ultimo-pulso"
PFX=""; [ "$SIM" = 1 ] && PFX="[SIMULACRO] "

log() { local l="[$(date '+%F %T')] ${PFX}$*"; echo "$l" >> "$JC_HOME/logs/wake.log"; echo "$l" >&2; }
avisa_fallo() {
  [ "$QUIET" = "1" ] && return 0
  [ "$SIM" = "1" ] && { log "(avisaria: $1)"; return 0; }
  "$JC_HOME/bin/avisar.sh" maquina "$1" --clave "${2:-wake-pc}" --forzar >/dev/null 2>&1 || true
}

# Un solo wake-pc a la vez: dos llamadas seguidas (ya pasó el 9/9) podían pulsar
# dos veces, y la segunda pulsación apaga el PC que la primera acababa de encender.
if [ "$SIM" = 0 ]; then
  exec 9>"$JC_HOME/state/wake-pc.lock"
  flock -w 400 9 || { log "Otro wake-pc lleva 400 s; no hago nada."; echo "BUSY"; exit 4; }
fi

forzada() { case ",$SIM_APAGADAS," in *",todas,"*|*",$1,"*) return 0 ;; esac; return 1; }

# --- Señales. Cada una devuelve 0 = "dice encendido" ------------------------- #
s_ping() { forzada ping && return 1; ping -c1 -W2 "$PING_IP" >/dev/null 2>&1; }
s_pings() {  # 3 pings espaciados; basta uno
  forzada ping && return 1
  local i; for i in 1 2 3; do
    ping -c1 -W2 "$PING_IP" >/dev/null 2>&1 && return 0
    [ "$i" -lt 3 ] && sleep 3
  done; return 1
}
s_ssh()   { forzada ssh && return 1; timeout 4 bash -c "echo > /dev/tcp/$PC_IP/$PC_SSH_PORT" 2>/dev/null; }
s_cdp()   { forzada cdp && return 1; curl -sf --max-time 4 http://127.0.0.1:19222/json/version 2>/dev/null | grep -q webSocketDebuggerUrl; }
s_pcctl() { forzada pcctl && return 1; local r; r=$(timeout 15 "$JC_HOME/bin/pc-ctl.sh" status 2>/dev/null | tail -1 | tr -d '\r'); [ "$r" = ready ] || [ "$r" = online ]; }
s_arp() {   # contesta a ARP aunque el cortafuegos se coma el ping
  forzada arp && return 1
  sudo -n ip neigh del "$PC_IP" dev "$LAN_IFACE" >/dev/null 2>&1 || true
  ping -c1 -W2 "$PC_IP" >/dev/null 2>&1 || true
  sleep 1
  ip neigh show "$PC_IP" dev "$LAN_IFACE" 2>/dev/null | grep -Eq 'REACHABLE|DELAY|PROBE|STALE' \
    && ! ip neigh show "$PC_IP" dev "$LAN_IFACE" | grep -q FAILED
}
TUYA_PY=$HOME/.local/pipx/venvs/tinytuya/bin/python
TUYA_BIN="$JC_HOME/bin/pc-power-tuya.py"
TUYA_ESTADO="?"
s_tuya() {  # la placa solo expone ON/OFF (no consumo); desconocido no cuenta
  forzada tuya && { TUYA_ESTADO="OFF(forzado)"; return 1; }
  [ -x "$TUYA_PY" ] || { TUYA_ESTADO="sin-placa"; return 1; }
  local r; r=$(timeout 25 "$TUYA_PY" "$TUYA_BIN" status PC 2>/dev/null | tail -1)
  case "$r" in
    *"= ON"*)  TUYA_ESTADO=ON;  return 0 ;;
    *"= OFF"*) TUYA_ESTADO=OFF; return 1 ;;
    *)         TUYA_ESTADO="desconocido"; return 1 ;;
  esac
}

# Mira todas las señales y deja ENCENDIDO_POR con las que dicen "encendido".
revisar_todo() {
  ENCENDIDO_POR=""; local d=""
  s_pings && ENCENDIDO_POR+=" ping";  d+=" ping=$(s_ping && echo si || echo no)"
  s_ssh   && ENCENDIDO_POR+=" sshd";  d+=" sshd=$(s_ssh && echo si || echo no)"
  s_cdp   && ENCENDIDO_POR+=" cdp19222"; d+=" cdp=$(s_cdp && echo si || echo no)"
  s_pcctl && ENCENDIDO_POR+=" pc-ctl"
  s_arp   && ENCENDIDO_POR+=" arp"
  s_tuya  && ENCENDIDO_POR+=" tuya"
  log "Señales:${d} -> encendido según:[${ENCENDIDO_POR# }] (tuya=$TUYA_ESTADO)"
}

enviar_wol() {
  if [ "$SIM" = 1 ]; then log "(no mando el Magic Packet: simulacro)"; return; fi
  wakeonlan -i "$LAN_BROADCAST" "$PC_MAC" >/dev/null 2>&1 || true
  wakeonlan "$PC_MAC"                     >/dev/null 2>&1 || true
  sudo /usr/sbin/etherwake -i "$LAN_IFACE" "$PC_MAC" >/dev/null 2>&1 || true
}

# --- 1. ¿Ya está encendido? ------------------------------------------------- #
if s_ping; then
  log "El PC ya está encendido ($PC_IP)."
  echo "ONLINE"; exit 0
fi
log "El ping a $PING_IP falla. Compruebo el resto de señales antes de nada."
if s_ssh || s_cdp; then
  log "DECISIÓN: NO pulso. Falla el ping pero sshd/CDP responden: el PC está encendido."
  echo "ONLINE"; exit 0
fi

# --- 2. Wake-on-LAN (cable, Realtek 2.5GbE) --------------------------------- #
log "Mando Magic Packet (WoL por cable)."
enviar_wol
if [ "$WAIT" = "0" ]; then
  log "DECISIÓN: --no-wait, solo WoL; sin esperar no hay certeza para pulsar."
  echo "SENT"; exit 0
fi

esperar_listo() {  # esperar_listo <segundos> -> 0 si hay ping o sshd
  local fin=$(( $(date +%s) + $1 ))
  while [ "$(date +%s)" -lt "$fin" ]; do
    { s_ping || s_ssh; } && return 0
    sleep 3
  done; return 1
}

INICIO=$(date +%s)
log "Espero ${WOL_ESPERA}s a que despierte por WoL..."
if ! esperar_listo "$WOL_ESPERA"; then
  # --- 3. Revisión completa antes de tocar el botón ------------------------- #
  revisar_todo
  if [ -n "$ENCENDIDO_POR" ]; then
    log "DECISIÓN: NO pulso la Tuya. Señales de encendido:${ENCENDIDO_POR}."
    if [ "$SIM" = 1 ]; then echo "SIMULACRO: NO PULSARIA (encendido según:${ENCENDIDO_POR})"; exit 0; fi
    # Si hay algo vivo, le damos el resto del margen a que conteste.
    if esperar_listo "$BOOT_TIMEOUT"; then :; else
      log "Tras ${BOOT_TIMEOUT}s sigue sin ping/sshd, pero hubo señal de encendido: no pulso."
      avisa_fallo "Tu $PC_NAME no contesta por red pero parece encendido (${ENCENDIDO_POR# }); no he pulsado el botón para no apagártelo." wake-pc-dudoso
      echo "TIMEOUT"; exit 1
    fi
  else
    ultimo=$(cat "$SELLO_PULSO" 2>/dev/null || echo 0)
    hace=$(( $(date +%s) - ${ultimo:-0} ))
    if [ "$hace" -lt "$PULSO_ENFRIAMIENTO" ]; then
      log "DECISIÓN: NO pulso. Ya se pulsó hace ${hace}s (< ${PULSO_ENFRIAMIENTO}s): otra pulsación podría apagarlo."
      [ "$SIM" = 1 ] && { echo "SIMULACRO: NO PULSARIA (enfriamiento)"; exit 0; }
    elif [ "$SIM" = 1 ]; then
      log "DECISIÓN: PULSARÍA la Tuya (ninguna señal de encendido tras WoL). Simulacro: no pulso."
      echo "SIMULACRO: PULSARIA"; exit 0
    else
      log "DECISIÓN: pulso la Tuya. Ninguna señal de encendido tras ${WOL_ESPERA}s de WoL."
      if [ -x "$TUYA_PY" ] && [ -f "$TUYA_BIN" ] && out=$("$TUYA_PY" "$TUYA_BIN" on PC 2>&1); then
        date +%s > "$SELLO_PULSO"
        log "Orden Tuya enviada: $out"
      else
        log "Tuya falló o no disponible: ${out:-}"
      fi
    fi
    if ! esperar_listo "$BOOT_TIMEOUT"; then
      log "TIMEOUT: el PC no arrancó en $(( $(date +%s) - INICIO ))s."
      avisa_fallo "No he conseguido encender tu $PC_NAME: ${BOOT_TIMEOUT}s esperando y no ha arrancado." wake-pc-no-arranca
      echo "TIMEOUT"; exit 1
    fi
  fi
fi

[ "$SIM" = 1 ] && { log "El PC contesta: no haría falta pulsar."; echo "SIMULACRO: NO PULSARIA (contesta)"; exit 0; }
ELAPSED=$(( $(date +%s) - INICIO ))
log "PC en red tras ${ELAPSED}s."
# Esperamos también al servicio SSH, que indica sesión de Windows lista.
for _ in $(seq 1 30); do
  if s_ssh; then
    log "SSH disponible. PC operativo."
    echo "READY"; exit 0
  fi
  sleep 2
done
log "PC responde a ping pero SSH no está disponible."
avisa_fallo "Tu $PC_NAME responde a la red pero no arranca el SSH: no puedo manejarlo. Habria que mirar el OpenSSH Server de Windows." wake-pc-sin-ssh
echo "PING_ONLY"; exit 2
