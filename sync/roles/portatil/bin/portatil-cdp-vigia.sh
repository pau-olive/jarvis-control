#!/usr/bin/env bash
# Vigia (lado WSL) del camino CDP del navegador de Jarvis en el portatil. 17/09/2026.
#
# El gateway del portatil conduce el Chrome PROPIO de Jarvis (C:\Jarvis\chrome-jarvis)
# por CDP en 127.0.0.1:19222. Ese puerto lo publica aqui un ssh.exe que abre
# WINDOWS contra el sshd de esta WSL (C:\Jarvis\cdp\Jarvis-CDP-Vigia.ps1, que ademas
# mantiene vivo ese Chrome). Este bucle solo comprueba el puerto y, si cae, relanza
# el vigia de Windows (tiene mutex: relanzarlo de mas no duplica nada).
# Ya no se usa la extension: en un Windows no gestionado Chrome ignora la politica
# que la instalaba (ver cabecera de Jarvis-CDP-Vigia.ps1).
set -u
LOG=/root/jarvis-portatil/logs/cdp-vigia.log
mkdir -p "$(dirname "$LOG")"
log() { echo "[$(date '+%F %T')] $*" >> "$LOG"; }
vivo() { curl -s -m 5 http://127.0.0.1:19222/json/version 2>/dev/null | grep -q webSocketDebuggerUrl; }
lanzar() {
  local i
  for i in 1 2 3 4 5; do
    (cd /mnt/c && /mnt/c/Windows/System32/wscript.exe 'C:\Jarvis\cdp\oculto.vbs' 'C:\Jarvis\cdp\Jarvis-CDP-Vigia.ps1') >/dev/null 2>&1 && return 0
    sleep 3   # interop de WSL a veces falla (UtilAcceptVsock): reintento
  done
  return 1
}
fallos=0; estaba=1
log "arranco"
while true; do
  if vivo; then
    [ $estaba -eq 0 ] && log "CDP de nuevo operativo"
    fallos=0; estaba=1
  else
    fallos=$((fallos+1)); estaba=0
    if [ $fallos -eq 1 ] || [ $((fallos % 6)) -eq 0 ]; then
      if lanzar; then log "CDP caido ($fallos): vigia de Windows relanzado"; else log "CDP caido ($fallos): NO pude lanzar el vigia (interop)"; fi
    fi
  fi
  sleep 10
done
