#!/usr/bin/env bash
# El Chrome DEL PORTATIL, conducido por Jarvis.
#
# Hermano de navegador.sh (que maneja el Chrome del PC de casa), pero por otro
# camino, y la diferencia importa:
#
#   PC de casa : gateway del SERVIDOR -> relay 18799 -> tunel inverso -> Chrome
#   Portatil   : gateway PROPIO del portatil (18889) -> relay 18899 (loopback de
#                su WSL, que Windows ve como 127.0.0.1) -> Chrome
#
# Se hace asi a proposito: el portatil esta detras de NAT y va y viene de casa,
# de modo que meterlo en el relay del servidor obligaria a un segundo tunel
# permanente y a compartir el puerto con el sobremesa (una extension pisaria a
# la otra). Con su propio gateway, su navegador funciona incluso sin casa.
#
# Uso:
#   navegador-portatil.sh open "https://..."     abrir en una pestana nueva
#   navegador-portatil.sh tabs                   pestanas
#   navegador-portatil.sh util                   snapshot filtrado a lo accionable
#   navegador-portatil.sh snapshot|click|fill|navigate|press|screenshot ...
#   navegador-portatil.sh toca <x> <y>           CLIC POR COORDENADAS del viewport
#   navegador-portatil.sh instalar               extension + emparejamiento + politica
#   navegador-portatil.sh pair                   imprime la cadena de emparejamiento
#   navegador-portatil.sh estado                 relay + extension + pestanas
set -uo pipefail
[ -f "${JC_HOME:-$HOME/jarvis-control}/config.env" ] && . "${JC_HOME:-$HOME/jarvis-control}/config.env"
# 17/09/2026 - CAMINO CDP POR DEFECTO. La extension NUNCA llego a instalarse en el
# Chrome de Pau: Chrome en un Windows no unido a dominio ignora la politica
# ExtensionInstallForcelist para extensiones que no son de la Web Store, asi que
# el relay 18899 escuchaba sin nadie al otro lado ("extension is not connected").
# Ahora, igual que en el PC de casa: Chrome PROPIO de Jarvis en el portatil
# (C:\Jarvis\chrome-jarvis, CDP 127.0.0.1:19222), que Windows publica en la WSL con
# ssh.exe -R (C:\Jarvis\cdp\Jarvis-CDP-Vigia.ps1 + jarvis-portatil-cdp.service).
# Perfil OpenClaw del gateway del portatil: "portatil". `--suyo` = extension (legado).
# 8/10/2026 (tarde) - CAMINO NATIVO, SIN WSL (WSL a demanda en HP y ASUS). El CDP del Chrome de Jarvis
# (C:\Jarvis\chrome-jarvis, 127.0.0.1:19222 de Windows) llega al servidor por el tunel NATIVO de
# Windows \Jarvis\TunelCasa (ssh.exe -R): HP -> 127.0.0.1:19223, ASUS -> 127.0.0.1:19224. Lo conduce el
# gateway del SERVIDOR (perfiles OpenClaw "portatil" y "asus", attachOnly), igual que el PC (perfil "pc",
# 19222). Ya no se usa el gateway de la WSL ni Jarvis-CDP-Vigia.ps1 (retirado) ni jarvis-portatil-cdp.
# Si el CDP no responde, se lanza A DEMANDA la tarea \Jarvis\ChromeJarvis (Pau, sin PowerShell: abre
# chrome.exe minimizado) por el sshd de Windows (HP 2247 / ASUS 2244) o, si no, por la WSL.
#   navegador-portatil.sh [--asus] <orden>     (--asus = el ASUS; sin el = el HP; tambien con
#                                               JC_PORTATIL_OVERRIDE=.../asus.env, como portatil-ctl.sh)
#   navegador-portatil.sh [--asus] lanzar      (solo arranca el Chrome de Jarvis y espera el CDP)
#   navegador-portatil.sh --suyo <orden>       (LEGADO: extension en el Chrome de Pau, gateway de la WSL del HP)
MAQ=hp
case "${JC_PORTATIL_OVERRIDE:-}" in *asus*) MAQ=asus ;; esac
if [ "${1:-}" = "--asus" ]; then MAQ=asus; shift; fi
if [ "${1:-}" = "--hp" ]; then MAQ=hp; shift; fi
# 8/10/2026 noche: --defecto = EL NAVEGADOR POR DEFECTO DE JARVIS (navegador.sh sin bandera viene aqui).
# Perfil OpenClaw "jarvis" -> proxy jarvis-cdp-defecto.service (bin/cdp-defecto.py, 127.0.0.1:19230), que
# elige ASUS 19224 (y lo reanima solo) -> Chromium del servidor 19225 -> Chrome de Jarvis del PC 19222 -> HP 19223.
if [ "${1:-}" = "--defecto" ]; then MAQ=defecto; shift; fi
PERFIL=portatil; PUERTO_CDP=19223
[ "$MAQ" = asus ] && { PERFIL=asus; PUERTO_CDP=19224; }
[ "$MAQ" = defecto ] && { PERFIL=jarvis; PUERTO_CDP=19230; }
SUYO=0
if [ "${1:-}" = "--suyo" ]; then SUYO=1; PERFIL=chrome; MAQ=hp; shift; fi
JC=${JC_HOME:-$HOME/jarvis-control}
CTL="$JC/bin/portatil-ctl.sh"
CTL_ASUS="$JC/bin/portatil-nuevo-ctl.sh"
EXT_LOCAL="$JC/windows/chrome-extension-portatil"
EXT_REMOTA=/mnt/c/Jarvis/chrome-extension
LOG="$JC/logs/navegador-portatil.log"
mkdir -p "$(dirname "$LOG")"
log() { echo "[$(date '+%F %T')] [$MAQ] $*" >> "$LOG"; }
export PATH="$HOME/.local/node24/bin:$PATH"
OPENCLAW=$HOME/.local/bin/openclaw
# quita el ruido de avisos de config de OpenClaw
limpio() { grep -a -v -E '^Config warnings:|^- plugins\.|^[│◇├╮╯]|plugin disabled|but config is present' ; }

# Igual que en navegador.sh: un tope global, porque quien llama suele ser el
# agente y su turno muere a los 120 s.
TOPE="${JARVIS_NAV_TOPE:-70}"
if [ "$TOPE" -gt 0 ] 2>/dev/null; then
  # Mismo cuidado que en navegador.sh: el vigilante NO puede heredar la salida
  # del script ni dejar su `sleep` huerfano, o quien lea el resultado espera el
  # tope entero aunque el comando haya terminado en dos segundos.
  trap 'echo "NAVEGADOR DEL PORTATIL NO DISPONIBLE: no ha contestado en '"${TOPE}"'s. Dilo y prueba otra via." >&2; exit 124' TERM
  ( sleep "$TOPE" && kill -TERM $$ 2>/dev/null ) >/dev/null 2>&1 &
  VIG=$!
  trap 'pkill -P $VIG >/dev/null 2>&1; kill $VIG >/dev/null 2>&1' EXIT
fi

# Todo lo que corre EN el portatil necesita este preambulo (node vive en nvm).
PRE='export HOME=/root; export PATH=/root/.nvm/versions/node/v24.16.0/bin:$PATH;'
en_portatil() { "$CTL" exec "$PRE $1"; }

relay_vivo() { en_portatil 'ss -ltn 2>/dev/null | grep -q 127.0.0.1:18899' >/dev/null 2>&1; }

# CDP del Chrome de Jarvis, visto en el loopback de ESTE servidor (tunel nativo).
# (--defecto: el proxy puede tardar ~20 s en reanimar el ASUS y ~12 s mas en pasar a la reserva)
cdp_vivo() { local t=5; [ "$MAQ" = defecto ] && t=45; curl -s -m $t "http://127.0.0.1:${PUERTO_CDP}/json/version" 2>/dev/null | grep -q webSocketDebuggerUrl; }
# Que navegador hay detras del proxy ahora mismo (asus|servidor|pc|hp|None)
detras() { python3 -c "import json;print(json.load(open('$JC/state/cdp-defecto.json')).get('actual'))" 2>/dev/null; }
nota_reserva() {
  [ "$MAQ" = defecto ] || return 0
  case "$(detras)" in
    asus) ;;
    servidor) echo "(aviso: el ASUS no responde; esta orden ha ido al navegador de RESERVA del servidor, sin las sesiones del ASUS)" ;;
    pc) echo "(aviso: el ASUS no responde; esta orden ha ido al Chrome de Jarvis del PC, de reserva)" ;;
    hp) echo "(aviso: el ASUS no responde; esta orden ha ido al Chrome de Jarvis del HP, de reserva)" ;;
  esac
}
hay_puerto() { ss -ltn 2>/dev/null | grep "127.0.0.1:$1 " >/dev/null; }

# Lanza \Jarvis\ChromeJarvis en el equipo (tarea de Pau, chrome.exe directo y minimizado).
lanzar_chrome() {
  if [ "$MAQ" = asus ]; then
    "$CTL_ASUS" ps 'schtasks /run /tn \Jarvis\ChromeJarvis | Out-Null; "ok"' 2>&1 | tail -1
    return
  fi
  local o="-i $HOME/.ssh/jarvis_pc -o IdentitiesOnly=yes -o ConnectTimeout=10 -o HostKeyAlias=portatil-hp-win -o StrictHostKeyChecking=accept-new -o BatchMode=yes -o ControlMaster=auto -o ControlPath=$HOME/.ssh/jarvis-mux/hp-win-%r@%h:%p -o ControlPersist=300 -p 2247"
  if hay_puerto 2247 && timeout 20 ssh $o "${HP_WIN_USER:-$PC_USER}@127.0.0.1" 'schtasks /run /tn \Jarvis\ChromeJarvis' >/dev/null 2>&1; then echo "ok (Windows)"; return; fi
  if hay_puerto "${PORTATIL_SSH_PORT:-2242}"; then
    timeout 25 "$CTL" exec "cd /mnt/c && /mnt/c/Windows/System32/schtasks.exe /run /tn '\\Jarvis\\ChromeJarvis'" >/dev/null 2>&1 && { echo "ok (WSL)"; return; }
  fi
  echo "sin camino: ni el sshd de Windows (2247) ni la WSL (2242) del HP responden"
}

despertar_relay() {
  if [ "$MAQ" = defecto ]; then
    cdp_vivo && return 0
    systemctl --user is-active -q jarvis-cdp-defecto.service || { systemctl --user restart jarvis-cdp-defecto.service; sleep 1; }
    cdp_vivo && return 0
    log "defecto: ningun navegador responde (ni ASUS, ni servidor, ni PC, ni HP)"
    echo "aviso: ningun navegador de Jarvis responde (ASUS, servidor, PC, HP). Mira: navegador.sh doctor" >&2
    return 1
  fi
  if [ "$SUYO" = 0 ]; then
    cdp_vivo && return 0
    if ! hay_puerto "$PUERTO_CDP"; then
      echo "aviso: no hay tunel CDP en 127.0.0.1:${PUERTO_CDP} (\\Jarvis\\TunelCasa del $MAQ caido, equipo apagado/dormido o sin red)" >&2
      return 1
    fi
    log "CDP caido: lanzo \\Jarvis\\ChromeJarvis -> $(lanzar_chrome)"
    local i; for i in $(seq 1 20); do sleep 1.5; cdp_vivo && return 0; done
    echo "aviso: el Chrome de Jarvis del $MAQ no responde por CDP (sesion de Pau sin iniciar?)" >&2
    return 1
  fi
  relay_vivo && return 0
  en_portatil 'timeout 40 openclaw browser --browser-profile chrome tabs >/dev/null 2>&1' >/dev/null 2>&1
  sleep 2
  relay_vivo
}

# Ejecuta una orden de `openclaw browser`: CDP -> gateway del SERVIDOR; --suyo -> gateway de la WSL del HP.
ocb() {
  if [ "$SUYO" = 0 ]; then
    local o; o=$(timeout 60 "$OPENCLAW" browser --browser-profile "$PERFIL" "$@" 2>&1 | limpio)
    # Mientras el gateway no haya cargado el perfil "jarvis" (necesita reinicio), va directo al ASUS.
    if [ "$PERFIL" = jarvis ] && printf '%s' "$o" | grep -q 'Profile "jarvis" not found'; then
      o=$(timeout 60 "$OPENCLAW" browser --browser-profile asus "$@" 2>&1 | limpio)
    fi
    printf '%s\n' "$o"
  else
    local a="" x; for x in "$@"; do a="$a $(printf '%q' "$x")"; done
    en_portatil "timeout 60 openclaw browser --browser-profile chrome$a 2>&1"
  fi
}

pair() { en_portatil 'timeout 40 openclaw browser extension pair 2>/dev/null | grep "^ws://"'; }

instalar() {
  despertar_relay || echo "aviso: el relay 18899 no responde; sigo igualmente" >&2
  local cadena url token tmp
  cadena=$(pair | tr -d '\r')
  [ -n "$cadena" ] || { echo "ERROR: no se pudo obtener el emparejamiento" >&2; return 1; }
  url="${cadena%%#*}"; token="${cadena#*#}"
  tmp=$(mktemp -d); trap 'rm -rf "$tmp"' RETURN
  cp -r "$EXT_LOCAL/." "$tmp/"
  sed -i "s|__RELAY_URL__|$url|; s|__RELAY_TOKEN__|$token|" "$tmp/background.js"
  grep -q "__RELAY_" "$tmp/background.js" && { echo "ERROR: no se sustituyo el emparejamiento" >&2; return 1; }
  "$CTL" exec "rm -rf $EXT_REMOTA && mkdir -p $EXT_REMOTA" >/dev/null
  scp -i $HOME/.ssh/jarvis_portatil -o IdentitiesOnly=yes -o BatchMode=yes -P 2242 \
      -r "$tmp/." "root@127.0.0.1:$EXT_REMOTA/" >/dev/null || {
      echo "ERROR: no se pudo copiar la extension" >&2; return 1; }
  echo "extension copiada en C:\\Jarvis\\chrome-extension (emparejada con $url)"
  # Chrome 152 ignora --load-extension: la extension entra por politica.
  "$JC/bin/navegador-portatil-politica.sh" --rehacer
  echo "Si Chrome esta abierto, entrara en su proximo arranque (o cargala a mano:"
  echo "chrome://extensions -> Modo desarrollador -> Cargar descomprimida -> C:\\Jarvis\\chrome-extension)"
}

estado() {
  echo -n "relay 18899: "; relay_vivo && echo "vivo" || echo "caido"
  echo -n "extension en disco: "; "$CTL" exec "test -f $EXT_REMOTA/manifest.json && echo si || echo no" 2>/dev/null | tr -d '\r'
  en_portatil 'timeout 40 openclaw browser profiles 2>&1 | head -8'
}

# --- ordenes de servicio del navegador por defecto (proxy 19230) ---
if [ "$MAQ" = defecto ]; then
  case "${1:-}" in
    --rapido)
      shift; exec "$JC/laya/venv/bin/python" "$JC/bin/navegador-cdp.py" --destino jarvis "$@" ;;
    --probar)
      # sonda SIN reparar: el proxy responde y la orden tabs funciona
      curl -s -m 8 http://127.0.0.1:19230/json/version 2>/dev/null | grep -q webSocketDebuggerUrl || exit 1
      o=$(ocb tabs); case "$o" in *Error*|*"not reachable"*|*"timed out"*|*ECONNREFUSED*) exit 1 ;; esac; exit 0 ;;
    --asegurar|--revivir|lanzar)
      despertar_relay && { echo "navegador listo ($(detras))"; exit 0; }; exit 1 ;;
    doctor|estado)
      echo "Navegador por defecto: perfil OpenClaw 'jarvis' -> proxy 127.0.0.1:19230 (jarvis-cdp-defecto.service)"
      echo -n "  proxy ........... "; systemctl --user is-active jarvis-cdp-defecto.service
      for par in "ASUS:19224" "servidor:19225" "PC:19222" "HP:19223"; do
        n=${par%%:*}; pt=${par##*:}
        printf '  %-16s' "$n ($pt)"; curl -s -m 4 "http://127.0.0.1:$pt/json/version" 2>/dev/null | grep -q webSocketDebuggerUrl && echo responde || echo "no responde"
      done
      echo "  detras ahora .... $(detras)"
      if despertar_relay && o=$(ocb tabs) && ! printf '%s' "$o" | grep -qiE 'Error|not reachable|timed out'; then
        echo "VEREDICTO: navegador OPERATIVO ($(detras))"; exit 0; fi
      echo "VEREDICTO: navegador NO OPERATIVO"; exit 1 ;;
    limpiar)
      echo "limpiar: no aplica al navegador por defecto (higiene apagada)"; exit 0 ;;
  esac
fi

case "${1:-estado}" in
  instalar) instalar ;;
  pair)     pair ;;
  lanzar)   despertar_relay && echo "Chrome de Jarvis del $MAQ listo (CDP 127.0.0.1:${PUERTO_CDP})" ;;
  estado)
    if [ "$SUYO" = 0 ]; then
      echo -n "tunel CDP 127.0.0.1:${PUERTO_CDP} ($MAQ): "; hay_puerto "$PUERTO_CDP" && echo "arriba" || echo "CAIDO"
      echo -n "Chrome de Jarvis: "; cdp_vivo && echo "responde" || echo "no responde (se lanza solo al usarlo)"
    else estado; fi ;;
  toca)
    X="${2:?Falta x}"; Y="${3:?Falta y}"
    despertar_relay >/dev/null 2>&1
    # OJO: click-coords toma las coordenadas POSICIONALES; con --x/--y contesta
    # 'OpenClaw does not recognize option "--x"'.
    ocb click-coords "$X" "$Y"
    ;;
  util)
    shift
    despertar_relay >/dev/null 2>&1
    # Mismo filtro que en el PC: el volcado crudo se come 20.000 tokens.
    ocb snapshot "$@" | python3 "$JC/bin/util-snapshot.py"
    ;;
  *)
    despertar_relay >/dev/null
    log "orden: $*"
    if [ "$MAQ" != defecto ]; then ocb "$@"; exit; fi
    # Por defecto: si la orden choca con un corte (Chrome muerto entre medias, tunel caido),
    # el proxy reanima o cambia a la reserva y se REPITE una vez. Errores de la orden no se repiten.
    salida=$(ocb "$@"); rc=$?
    if printf '%s' "$salida" | grep -qiE 'ECONNREFUSED|ECONNRESET|socket hang up|has been closed|disconnected|not reachable|not running|connectOverCDP|Target closed|browser closed|fetch failed|timed out'; then
      log "defecto: corte en '$1' ($(printf '%s' "$salida" | head -1 | cut -c1-90)): reanimo/cambio y repito"
      despertar_relay >/dev/null
      salida=$(ocb "$@"); rc=$?
    fi
    nota_reserva
    printf '%s\n' "$salida"
    exit $rc
    ;;
esac
