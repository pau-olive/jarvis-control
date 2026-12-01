#!/usr/bin/env bash
# Control del PORTATIL de Pau (WSL2 Ubuntu sobre Windows) desde el servidor.
#
# Hermano de pc-ctl.sh, pero el camino es al reves: el portatil esta fuera de
# casa y detras de NAT, asi que es EL quien abre el tunel inverso hacia aqui
# (jarvis-portatil-relay.service, en el portatil) y publica su sshd en
# 127.0.0.1:2242 de este servidor. Si el portatil esta apagado, no hay puerto:
# `status` dice "offline" y eso NO es una averia.
#
# Dos mundos en la misma maquina:
#   - Linux  (WSL): `exec`, `procesos`, `busca`  -> ahi vive la copia de Jarvis.
#   - Windows (anfitrion): todo lo demas, via interop (powershell.exe desde WSL).
#     Las ventanas SI se ven en su pantalla (no hace falta el truco de tareas
#     programadas del PC de casa, que ssh mete en la sesion 0).
#
# Uso:
#   portatil-ctl.sh status                    -> offline | ready
#   portatil-ctl.sh exec '<bash>'             -> comando Linux dentro de la WSL
#   portatil-ctl.sh ps   '<powershell>'       -> PowerShell en el Windows del portatil
#   portatil-ctl.sh run  '<ruta.exe>' [args]  -> lanza un programa
#   portatil-ctl.sh show '<url|ruta>'         -> lo ABRE EN SU PANTALLA
#   portatil-ctl.sh app  '<nombre>'           -> abre un programa por su nombre
#   portatil-ctl.sh msg  '<texto>'            -> ventana de aviso en su pantalla
#   portatil-ctl.sh screenshot [destino.png]  -> captura su pantalla y la trae aqui
#   portatil-ctl.sh ventanas                  -> ventanas abiertas (JSON)
#   portatil-ctl.sh procesos                  -> 20 procesos que mas memoria usan
#   portatil-ctl.sh foco '<titulo>'           -> trae esa ventana al frente
#   portatil-ctl.sh cierra '<proceso>'        -> cierra un programa
#   portatil-ctl.sh escribe '<texto>'         -> teclea en la ventana con foco
#   portatil-ctl.sh teclas '<^s|%{F4}>'       -> teclas (formato SendKeys)
#   portatil-ctl.sh raton <x> <y> [click|dobleclick|derecho]  -> mueve y pulsa
#   portatil-ctl.sh vol subir|bajar|silencio
#   portatil-ctl.sh media play|siguiente|anterior|parar
#   portatil-ctl.sh busca '<patron>' [carpeta]
#   portatil-ctl.sh idle                      -> segundos sin tocar el teclado
#   portatil-ctl.sh bateria                   -> % y si esta enchufado
#   portatil-ctl.sh hud '<texto>' [segs] [accion] -> lo ensena en la RUEDITA del
#                                             portatil (misma burbuja que la del PC)
#   portatil-ctl.sh hud-img <fichero> ['<pie>'] [segs] -> imagen en la ruedita
#   portatil-ctl.sh hud-estado dormido|escuchando|pensando|hablando [nivel]
#   portatil-ctl.sh hud-vivo                  -> arranca la ruedita si se cayo
#   portatil-ctl.sh navegador <orden>         -> SU Chrome (open|tabs|util|click|
#                                             toca <x> <y>|instalar|estado)
#   portatil-ctl.sh pantalla mira|haz '<...>'  -> mira su pantalla / clica en ella
#   portatil-ctl.sh jarvis '<mensaje>'        -> pregunta a la copia LOCAL de Jarvis
#   portatil-ctl.sh lock | sleep | shutdown [segs] | cancel-shutdown
#   portatil-ctl.sh wsl-arrancar | wsl-parar | wsl-estado -> WSL a demanda (8/10/2026; sin WSL va nativo: bloque HP NATIVO)
#   portatil-ctl.sh wsl-arrancar | wsl-parar | wsl-estado -> WSL a demanda (8/10/2026; sin WSL va nativo, ver bloque HP NATIVO)
set -uo pipefail
source ${JC_HOME:-$HOME/jarvis-control}/config.env
# 8/10/2026: el ASUS reutiliza este mismo script para lo que va por win.sh
# (hud, show, app, screenshot...). portatil-nuevo-ctl.sh lo llama con
# JC_PORTATIL_OVERRIDE apuntando a un .env que cambia puerto/nombre (2243).
# Sin esa variable (el caso de siempre, el HP) no cambia NADA.
[ -n "${JC_PORTATIL_OVERRIDE:-}" ] && [ -r "$JC_PORTATIL_OVERRIDE" ] && source "$JC_PORTATIL_OVERRIDE"

# MULTIPLEXADO SSH (25/09/2026). Lo mismo que pc-ctl.sh lleva desde el 5/09 y
# que aqui faltaba. Medido contra el portatil: `exec echo ok` costaba 1,11-1,32 s
# y de eso casi todo era el apreton de manos de SSH, que ademas viaja por el
# tunel inverso (el portatil esta detras de NAT, la vuelta es larga). Con
# ControlMaster la primera orden abre el socket y las siguientes entran por el.
# Importa mas aqui que en el PC: el reflejo manda rafagas de ordenes cortas y
# pagaba el apreton en cada una.
MUX=$HOME/.ssh/jarvis-mux
mkdir -p "$MUX" 2>/dev/null; chmod 700 "$MUX" 2>/dev/null
SSH_OPTS="-i $PORTATIL_KEY -o IdentitiesOnly=yes -o ConnectTimeout=8 -o ServerAliveInterval=5 -o ServerAliveCountMax=2 -o StrictHostKeyChecking=accept-new -o BatchMode=yes -p $PORTATIL_SSH_PORT -o ControlMaster=auto -o ControlPath=$MUX/portatil-%r@%h:%p -o ControlPersist=300"
TARGET="${PORTATIL_USER}@${PORTATIL_HOST}"
WIN=/root/jarvis-portatil/bin/win.sh

touch "$JC_HOME/state/last-jarvis-activity" 2>/dev/null || true

# ¿Hay una VENTANA utilizable de este programa? (no vale con que haya proceso:
# el 31/8 `app spotify` dio exito con 6 procesos de Spotify y CERO ventanas, asi
# que no habia forma ni de darle al play). Imprime el titulo y sale 0 si la hay.
hay_ventana() {
  "$0" ventanas 2>/dev/null | python3 -c '
import sys, json
crudo = sys.stdin.buffer.read()
for cod in ("utf-8-sig", "utf-8", "cp850", "latin-1"):
    try:
        txt = crudo.decode(cod); break
    except Exception:
        continue
else:
    sys.exit(1)
try:
    d = json.loads(txt.strip().lstrip("﻿"))
except Exception:
    sys.exit(1)
if isinstance(d, dict):
    d = [d]
q = sys.argv[1].lower().strip()
for v in d:
    t = (v.get("MainWindowTitle") or "").strip()
    p = (v.get("ProcessName") or "").strip().lower()
    if not t:
        continue
    if q in t.lower() or (p and (q in p or p in q)):
        print(t); sys.exit(0)
sys.exit(1)' "$1"
}

# COLGADO ETERNO (01/10/2026). `conectado` se quedaba clavado PARA SIEMPRE, y
# con el se colgaba jarvis-salud ENTERO: 13 min parado sin revisar nada -- ni
# gateway, ni proxy de Gemini, ni voz, ni navegador, ni reflejo. O sea que la
# auto-reparacion de Jarvis llevaba horas muerta sin que lo dijera ningun log.
# Causa: cuando el portatil se va, el listener del tunel inverso (127.0.0.1:2242)
# SIGUE abierto en sshd y queda un socket de ControlMaster muerto en jarvis-mux.
# ConnectTimeout NO protege ahi: solo cubre el connect TCP y el apreton, no la
# espera por el socket del multiplexor, que no tiene plazo ninguno.
# Medido hoy: con el socket zombi, `ssh ... true` = infinito (>13 min);
# saltandose el mux = "Connection timed out during banner exchange" a los 8 s.
# Ahora: plazo duro de 12 s y, si falla, se tira el socket zombi para que la
# llamada siguiente no herede el cuelgue.
conectado() {
  timeout 12 ssh $SSH_OPTS "$TARGET" true >/dev/null 2>&1 && return 0
  rm -f "$MUX/portatil-${PORTATIL_USER}@${PORTATIL_HOST}:${PORTATIL_SSH_PORT}" 2>/dev/null
  return 1
}
remoto()    { ssh $SSH_OPTS "$TARGET" "$@"; }

# --- CDP NATIVO (8/10/2026 tarde): navegador y jarvis SIN WSL (HP y, via JC_PORTATIL_OVERRIDE, ASUS) ---
# El Chrome de Jarvis (CDP 19222 de Windows) llega al servidor por \Jarvis\TunelCasa (-R: HP 19223, ASUS
# 19224) y lo conduce el gateway del SERVIDOR (perfiles "portatil"/"asus"): no hace falta la WSL ni el
# tunel 2242/2243. `jarvis` con la WSL apagada -> contesta el Jarvis del SERVIDOR (sesion mando-hp /
# mando-asus, con la etiqueta [Le hablo desde: HP|ASUS]), que maneja ese Chrome con navegador.sh.
if [ "${1:-}" = navegador ]; then
  shift; exec ${JC_HOME:-$HOME/jarvis-control}/bin/navegador-portatil.sh "$@"
fi
if [ "${1:-}" = jarvis ] && ! conectado; then
  case "${JC_PORTATIL_OVERRIDE:-}" in *asus*) _eq=ASUS; _nav="navegador.sh --asus" ;; *) _eq=HP; _nav="navegador.sh --portatil" ;; esac
  echo "(WSL del $_eq apagada: contesta el Jarvis del SERVIDOR; su Chrome de Jarvis va con $_nav)" >&2
  PATH="$HOME/.local/node24/bin:$PATH" timeout 200 $HOME/.local/bin/openclaw agent \
    --session-key "mando-$(echo "$_eq" | tr 'A-Z' 'a-z')" -m "[Le hablo desde: $_eq] ${2:?Falta el mensaje}" --timeout 180 2>&1 \
    | grep -a -v -E '^Config warnings:|^- plugins\.|^[│◇├╮╯]|plugin disabled|but config is present'
  exit "${PIPESTATUS[0]}"
fi
# --- fin CDP NATIVO ---

# --- HP NATIVO / WSL A DEMANDA (8/10/2026 tarde, mismo esquema que el ASUS) ------------------------
# La WSL del HP va APAGADA si Pau no la usa (dentro, wsl-guardia la apaga 10 min despues de dejarla,
# tras subir lo pendiente al hub). Lo que tiene que estar siempre va NATIVO en Windows:
#   - tunel \Jarvis\TunelCasa (ssh.exe directo): 127.0.0.1:2247 de aqui -> sshd de Windows del HP
#     (cuenta de Windows, llave jarvis_pc), y -L 18830/18811 para la ruedita/voz.
#   - con la WSL apagada: `exec` -> PowerShell de Windows; la ruedita (hud*) escribe directo en
#     C:\Jarvis\voice; lo de pantalla (show/app/ventanas/foco/teclas/screenshot...) va por la tarea
#     \Jarvis\EnSesion (sesion de Pau, solo bajo demanda) -> C:\Jarvis\ensesion\win.ps1.
#   - con la WSL encendida todo sigue yendo por la WSL (2242) como siempre.
#   - `pantalla`/`ui`/`audio` solo con la WSL encendida; `navegador` y `jarvis` van SIN WSL (bloque CDP NATIVO).
#   portatil-ctl.sh wsl-arrancar | wsl-parar | wsl-estado
# Solo para el HP: el ASUS (JC_PORTATIL_OVERRIDE) tiene lo suyo en portatil-nuevo-ctl.sh.
if [ -z "${JC_PORTATIL_OVERRIDE:-}" ]; then
WIN_PUERTO=2247
WIN_OPTS="-i $HOME/.ssh/jarvis_pc -o IdentitiesOnly=yes -o ConnectTimeout=10 -o ServerAliveInterval=5 -o ServerAliveCountMax=3 -o HostKeyAlias=portatil-hp-win -o StrictHostKeyChecking=accept-new -o BatchMode=yes -p $WIN_PUERTO -o ControlMaster=auto -o ControlPath=$MUX/hp-win-%r@%h:%p -o ControlPersist=300"
WIN_TARGET="${HP_WIN_USER:-$PC_USER}@127.0.0.1"
hay_win() { ss -ltn 2>/dev/null | grep -q "127.0.0.1:${WIN_PUERTO} "; }
win_vivo() {
  hay_win || return 1
  timeout 15 ssh $WIN_OPTS "$WIN_TARGET" "exit 0" >/dev/null 2>&1 && return 0
  rm -f "$MUX/hp-win-${HP_WIN_USER:-$PC_USER}@127.0.0.1:$WIN_PUERTO" 2>/dev/null   # socket zombi
  return 1
}
ps_win() {  # PowerShell 5.1 en el Windows del HP por su sshd (sesion 0: nada se ve en pantalla)
  local enc rc=0 err sal
  enc=$(printf '$ProgressPreference=%s;[Console]::OutputEncoding=[Text.Encoding]::UTF8;%s' "'SilentlyContinue'" "$1" | iconv -f UTF-8 -t UTF-16LE | base64 -w0)
  err=$(mktemp)
  sal=$(ssh $WIN_OPTS "$WIN_TARGET" "powershell -NoProfile -NonInteractive -EncodedCommand $enc" 2>"$err") || rc=$?
  if [ $rc -ne 0 ]; then
    echo "ERROR: el Windows del HP no ha podido ejecutar el comando (salida $rc): $(head -c 300 "$err" | tr -d '\r' | tr '\n' ' ')" >&2
    rm -f "$err"; return $rc
  fi
  rm -f "$err"; printf '%s\n' "$sal" | tr -d '\r'
}
en_sesion() {  # $1 = PowerShell a ejecutar EN LA SESION DE PAU (tarea \Jarvis\EnSesion); $2 = espera max (s)
  local id b64 seg=${2:-25}
  id=$(date +%s%N); b64=$(printf '%s' "$1" | base64 -w0)
  ps_win "\$d='C:\Jarvis\ensesion'; \$id='$id'; [IO.File]::WriteAllText(\"\$d\orden-\$id.ps1\", [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('$b64')), (New-Object Text.UTF8Encoding \$true)); schtasks /run /tn \Jarvis\EnSesion | Out-Null; \$f=\"\$d\salida-\$id.txt\"; for(\$i=0; \$i -lt $((seg*4)) -and -not (Test-Path \$f); \$i++){ Start-Sleep -m 250 }; if(Test-Path \$f){ Start-Sleep -m 150; Get-Content \$f -Encoding UTF8; Remove-Item \$f -Force } else { Remove-Item \"\$d\orden-\$id.ps1\" -Force -EA 0; 'ERROR: la sesion de Pau no ha contestado (sin sesion iniciada o la tarea \Jarvis\EnSesion no arranca)' }"
}
win_ps() {  # accion [args] -> C:\Jarvis\ensesion\win.ps1 en la sesion de Pau
  local a="& 'C:\Jarvis\ensesion\win.ps1'" x
  for x in "$@"; do a="$a '$(printf '%s' "$x" | sed "s/'/''/g")'"; done
  en_sesion "$a"
}
hud_fichero() {  # $1 = fichero de C:\Jarvis\voice (lo vigila hud.py), $2 = contenido (UTF-8 sin BOM)
  local b64; b64=$(printf '%s' "$2" | base64 -w0)
  ps_win "[IO.File]::WriteAllText('C:\Jarvis\voice\\$1', [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('$b64')), (New-Object Text.UTF8Encoding \$false))"
}
_orden="${1:-status}"
case "$_orden" in
  status)
    w=offline; l=offline
    win_vivo && w=ready
    conectado && l=ready
    if [ $w = ready ] || [ $l = ready ]; then
      [ $w = ready ] && [ $l = ready ] && echo ready
      [ $w = ready ] && [ $l != ready ] && echo "ready (Windows; WSL apagada)"
      [ $w != ready ] && [ $l = ready ] && echo "ready (solo WSL; Windows nativo sin sshd/tunel 2247)"
      exit 0
    fi
    echo offline; exit 1 ;;
  wsl-arrancar|wsl-parar|wsl-estado)
    if win_vivo; then
      case "$_orden" in
        wsl-arrancar) ps_win 'schtasks /run /tn \Jarvis\WSLArrancar | Out-Null; Start-Sleep 15; Get-Content C:\Jarvis\wsl\wsl-control.log -Tail 2 -EA 0; exit 0'
                      for _ in $(seq 20); do conectado && break; sleep 3; done
                      conectado && echo "WSL encendida (2242 ready; a mano: no se apaga sola hasta wsl-parar)" || echo "WSL arrancando (el 2242 aun no responde)" ;;
        wsl-parar)    ps_win 'schtasks /run /tn \Jarvis\WSLParar | Out-Null; $f=(Get-Date).AddMinutes(5); do { Start-Sleep 5; $t=Get-Content C:\Jarvis\wsl\wsl-control.log -Tail 1 } until ($t -match "WSL parada" -or (Get-Date) -gt $f); Get-Content C:\Jarvis\wsl\wsl-control.log -Tail 4; exit 0'
                      rm -f "$MUX/portatil-${PORTATIL_USER}@${PORTATIL_HOST}:${PORTATIL_SSH_PORT}" 2>/dev/null ;;
        wsl-estado)   ps_win '$env:WSL_UTF8=1; $on=[bool]((wsl.exe -l --running -q) -match "^Ubuntu"); $m=@(Get-Process vmmemWSL,vmmem -EA 0); "WSL Ubuntu: " + $(if($on){"ENCENDIDA"}else{"APAGADA"}) + (" (vmmem {0:N1} GB)" -f (($m | Measure-Object WorkingSet64 -Sum).Sum/1GB)); Get-Content C:\Jarvis\wsl\wsl-control.log -Tail 3 -EA 0; exit 0'
                      conectado && remoto "/root/bin/wsl-guardia.sh estado" ;;
      esac
    elif conectado; then
      # sin sshd de Windows (aun no instalado o tunel 2247 caido): lo que se pueda, por la WSL
      case "$_orden" in
        wsl-estado)   echo "WSL Ubuntu: ENCENDIDA (Windows nativo sin sshd/tunel 2247)"; remoto "/root/bin/wsl-guardia.sh estado" ;;
        wsl-parar)    remoto "cd /mnt/c && /mnt/c/Windows/System32/schtasks.exe /run /tn '\\Jarvis\\WSLParar'" ; echo "parada lanzada (sube lo pendiente y apaga; ~1-5 min)" ;;
        wsl-arrancar) echo "WSL ya encendida"; remoto "/root/bin/wsl-guardia.sh a-mano on" ;;
      esac
    else echo "offline: ni el Windows (2247) ni la WSL (2242) del HP responden" >&2; exit 3; fi
    exit ;;
  hud|hud-img|hud-estado|hud-limpiar|hud-modelo|hud-vivo|exec|ps|powershell|run|show|open|msg|app|screenshot|ventanas|foco|cierra|escribe|teclas|raton|vol|media|idle|bateria|lock|sleep|shutdown|cancel-shutdown|procesos|listo|jarvis|navegador|pantalla|ui|audio|busca|despertar|estado_sesion)
    if conectado; then :   # WSL encendida: el camino de siempre (abajo)
    elif win_vivo; then
      shift
      case "$_orden" in
        exec) echo "(WSL del HP apagada: lo ejecuto en PowerShell de Windows; para Linux: portatil-ctl.sh wsl-arrancar)" >&2; ps_win "${1:?Falta el comando}"; exit ;;
        ps|powershell) en_sesion "${1:?Falta el comando PowerShell}" 60; exit ;;
        hud)
          j=$(python3 -c 'import json,sys
d={"texto":sys.argv[1],"segundos":float(sys.argv[2])}
if sys.argv[3]: d["accion"]=sys.argv[3]
print(json.dumps(d,ensure_ascii=False))' "${1:?Falta el texto}" "${2:-12}" "${3:-}") || exit 1
          hud_fichero mensaje.json "$j" >/dev/null && echo "mostrado en la ruedita ${2:-12}s: $1"; exit ;;
        hud-estado) hud_fichero estado.json "{\"estado\":\"${1:?Falta el estado}\",\"nivel\":${2:-0}}" >/dev/null && echo "ruedita: $1"; exit ;;
        hud-modelo)
          j=$(python3 -c 'import json,sys; print(json.dumps({"modelo":sys.argv[1],"es_primario":sys.argv[2] not in ("0","false","no")},ensure_ascii=False))' "${1:?Falta el modelo}" "${2:-1}")
          hud_fichero modelo.json "$j" >/dev/null && echo "ruedita: piensa $1"; exit ;;
        hud-limpiar)
          ps_win "\$u=New-Object Text.UTF8Encoding \$false; [IO.File]::WriteAllText('C:\Jarvis\voice\mensaje.json','{\"texto\":\"\",\"segundos\":0}',\$u); [IO.File]::WriteAllText('C:\Jarvis\voice\estado.json','{\"estado\":\"dormido\",\"nivel\":0.0}',\$u); [IO.File]::WriteAllText('C:\Jarvis\voice\modelo.json','{}',\$u); 'ruedita apagada'"; exit ;;
        hud-vivo) ps_win 'if(Get-Process | ? { $_.Name -like "pythonw*" }){ "la ruedita ya estaba viva" } else { schtasks /run /tn Jarvis-Hud-KeepAlive | Out-Null; "ruedita lanzada (tarea Jarvis-Hud-KeepAlive)" }'; exit ;;
        hud-img)
          IMG="${1:?Falta el fichero de imagen}"; TXT="${2:-}"; SEGS="${3:-25}"
          [ -f "$IMG" ] || { echo "ERROR: no existe $IMG" >&2; exit 1; }
          TMPV=$(mktemp /tmp/jarvis-hud-XXXXXX.png)
          python3 ${JC_HOME:-$HOME/jarvis-control}/bin/imagen-entrega.py para-bolita "$IMG" "$TMPV" >/dev/null 2>&1
          [ -s "$TMPV" ] || cp "$IMG" "$TMPV"
          scp -q $(printf '%s' "$WIN_OPTS" | sed 's/-p 2247/-P 2247/') "$TMPV" "$WIN_TARGET:C:/Jarvis/voice/hud-img.png" || { rm -f "$TMPV"; echo "ERROR: no se pudo subir la imagen" >&2; exit 1; }
          rm -f "$TMPV"
          j=$(python3 -c 'import json,sys
d={"imagen":"C:\\Jarvis\\voice\\hud-img.png","segundos":float(sys.argv[2])}
if sys.argv[1]: d["texto"]=sys.argv[1]
print(json.dumps(d,ensure_ascii=False))' "$TXT" "$SEGS")
          hud_fichero mensaje.json "$j" >/dev/null && echo "imagen mostrada en la ruedita ${SEGS}s"; exit ;;
        screenshot)
          DEST="${1:-$JC_HOME/logs/portatil-$(date +%Y%m%d-%H%M%S).png}"
          r=$(win_ps screenshot)
          case "$r" in *pantalla.png*) ;; *) echo "ERROR: no se pudo capturar: $r" >&2; exit 1 ;; esac
          scp -q $(printf '%s' "$WIN_OPTS" | sed 's/-p 2247/-P 2247/') "$WIN_TARGET:C:/Jarvis/ensesion/pantalla.png" "$DEST" && echo "$DEST" || { echo "ERROR: no se pudo traer la captura" >&2; exit 1; }
          exit ;;
        listo)
          r=$(win_ps idle 2>&1 | tr -d ' \r' | grep -E '^[0-9]+$' | tail -1)
          if [ -n "$r" ]; then echo "LISTO: el HP esta controlable (sesion de Pau activa, ${r}s sin tocar el teclado; WSL apagada)"; exit 0
          else echo "NO LISTO: el Windows del HP responde pero la sesion de Pau no (sin sesion iniciada?)"; exit 1; fi ;;
        bateria) ps_win '$b=Get-CimInstance Win32_Battery; if($b){"{0}% enchufado={1}" -f $b.EstimatedChargeRemaining,($b.BatteryStatus -eq 2)}else{"sin bateria"}'; exit ;;
        sleep)    ps_win 'Add-Type -AssemblyName System.Windows.Forms; [System.Windows.Forms.Application]::SetSuspendState("Suspend",$false,$false) | Out-Null; "portatil suspendido"'; exit ;;
        shutdown) ps_win "shutdown.exe /s /t ${1:-0}; 'apagado programado (${1:-0}s)'"; exit ;;
        cancel-shutdown) ps_win "shutdown.exe /a; 'apagado cancelado'"; exit ;;
        open|msg) [ "$_orden" = msg ] && { en_sesion "msg.exe * /TIME:600 '$(printf '%s' "${1:-}" | sed "s/'/''/g")'; 'aviso mostrado'"; exit; }; win_ps show "$@"; exit ;;
        run) win_ps show "$@"; exit ;;
        pantalla|ui|audio|busca|despertar|estado_sesion)
          echo "no disponible con la WSL del HP apagada (estas herramientas viven en la WSL; navegador y jarvis SI van sin WSL). Encender: portatil-ctl.sh wsl-arrancar" >&2; exit 3 ;;
        *) win_ps "$_orden" "$@"; exit ;;
      esac
    fi ;;
esac
fi
# --- fin HP NATIVO ---

# Todo lo que no sea `status` exige que el tunel este arriba.
case "${1:-status}" in
  status) : ;;
  *) conectado || { echo "offline: el portatil no esta conectado (apagado o sin red)" >&2; exit 1; } ;;
esac

case "${1:-status}" in
  status)
    conectado && { echo "ready"; exit 0; }
    echo "offline"; exit 1
    ;;

  exec)
    remoto "${2:?Falta el comando}"
    ;;

  ps|powershell)
    remoto "$WIN ps $(printf '%q' "${2:?Falta el comando PowerShell}")"
    ;;

  run)
    shift
    EXE="${1:?Falta la ruta del ejecutable}"; shift
    remoto "$WIN run $(printf '%q' "$EXE") $(printf '%q' "$*")"
    ;;

  screenshot)
    DEST="${2:-$JC_HOME/logs/portatil-$(date +%Y%m%d-%H%M%S).png}"
    REM=$(remoto "$WIN screenshot" 2>/dev/null) || { echo "ERROR: no se pudo capturar" >&2; exit 1; }
    scp -i "$PORTATIL_KEY" -o IdentitiesOnly=yes -o BatchMode=yes -P "$PORTATIL_SSH_PORT" \
        "$TARGET:$REM" "$DEST" >/dev/null 2>&1 \
      && echo "$DEST" || { echo "ERROR: no se pudo traer la captura" >&2; exit 1; }
    ;;

  raton)
    # El raton no lo trae win.sh: se resuelve con un PowerShell corto a traves
    # de `ps`, que en el portatil SI cae en la sesion interactiva del usuario.
    X="${2:?Falta la X}"; Y="${3:?Falta la Y}"; ACC="${4:-click}"
    case "$ACC" in
      click)      EVENTOS='[J.W]::mouse_event(2,0,0,0,0);[J.W]::mouse_event(4,0,0,0,0)' ;;
      dobleclick) EVENTOS='[J.W]::mouse_event(2,0,0,0,0);[J.W]::mouse_event(4,0,0,0,0);Start-Sleep -m 80;[J.W]::mouse_event(2,0,0,0,0);[J.W]::mouse_event(4,0,0,0,0)' ;;
      derecho)    EVENTOS='[J.W]::mouse_event(8,0,0,0,0);[J.W]::mouse_event(16,0,0,0,0)' ;;
      mover)      EVENTOS='' ;;
      *) echo "accion de raton desconocida: $ACC (click|dobleclick|derecho|mover)" >&2; exit 1 ;;
    esac
    FIRMA='[DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y); [DllImport("user32.dll")] public static extern void mouse_event(uint f, uint x, uint y, uint d, int e);'
    PSCMD="Add-Type -Name W -Namespace J -MemberDefinition '$FIRMA' -ErrorAction SilentlyContinue; [J.W]::SetCursorPos($X,$Y) | Out-Null; Start-Sleep -m 120; $EVENTOS"
    remoto "$WIN ps $(printf '%q' "$PSCMD")" >/dev/null
    echo "raton en $X,$Y ($ACC)"
    ;;

  hud-img)
    # La imagen hay que subirla antes al portatil: vive en su C:\\Jarvis\\voice.
    IMG="${2:?Falta el fichero de imagen}"; TXT="${3:-}"; SEGS="${4:-25}"
    [ -f "$IMG" ] || { echo "ERROR: no existe $IMG" >&2; exit 1; }
    REM="/mnt/c/Jarvis/voice/hud-origen.$(basename "$IMG" | sed 's/.*\.//')"
    scp -i "$PORTATIL_KEY" -o IdentitiesOnly=yes -o BatchMode=yes -P "$PORTATIL_SSH_PORT" \
        "$IMG" "$TARGET:$REM" >/dev/null 2>&1 || { echo "ERROR: no se pudo subir la imagen" >&2; exit 1; }
    remoto "$WIN hud-img $(printf '%q' "$REM") $(printf '%q' "$TXT") $(printf '%q' "$SEGS")"
    ;;

  hud|hud-estado|hud-limpiar|hud-vivo)
    ACC="$1"; shift
    ARGS=""
    for a in "$@"; do ARGS="$ARGS $(printf '%q' "$a")"; done
    remoto "$WIN $ACC$ARGS"
    ;;

  jarvis)
    # Pregunta a la REPLICA de Jarvis que vive en el portatil (su propio gateway).
    remoto "/root/jarvis-portatil/bin/jarvis-local.sh $(printf '%q' "${2:?Falta el mensaje}")"
    ;;

  app)
    NOMBRE="${2:?Falta el nombre del programa}"
    RES=$(remoto "$WIN app $(printf '%q' "$NOMBRE")" 2>&1)
    # PROGRAMAS DE LA STORE (25/09/2026). `win.sh app` solo mira accesos directos
    # del menu Inicio y los .exe de WindowsApps, asi que la Calculadora de
    # Windows 11 -- que no tiene ni una cosa ni la otra, solo una entrada de
    # AppsFolder -- contestaba "no encuentro 'calculadora' instalado" aunque
    # Get-StartApps la lista. Aqui se reintenta por AppID antes de rendirse.
    case "$RES" in
      *ERROR*)
        NOMPS=$(printf '%s' "$NOMBRE" | sed "s/'/''/g")
        APPID=$(remoto "$WIN ps $(printf '%q' "\$n = '$NOMPS'
\$a = Get-StartApps | Where-Object { \$_.Name -like \"*\$n*\" } | Select-Object -First 1
if (\$a) { \$a.AppID }")" 2>/dev/null | tr -d '\r' | grep -a -v '^$' | tail -1)
        if [ -z "$APPID" ]; then echo "$RES" >&2; exit 1; fi
        remoto "$WIN ps $(printf '%q' "Start-Process 'explorer.exe' -ArgumentList 'shell:AppsFolder\\$APPID'")" >/dev/null 2>&1 \
          || { echo "$RES" >&2; exit 1; }
        RES="abierto por AppsFolder ($APPID)"
        ;;
    esac
    # Un programa "abierto" que no tiene VENTANA no le sirve a Pau para nada.
    # Se comprueba LA VENTANA, no el proceso, y si no aparece se dice tal cual.
    VENTANA=""
    for _ in 1 2 3 4 5 6; do
      sleep 2
      if VENTANA=$(hay_ventana "$NOMBRE"); then break; fi
      VENTANA=""
    done
    if [ -z "$VENTANA" ]; then
      echo "${RES:-abierto} — PERO abierto sin ventana utilizable: hay proceso y no hay ventana, asi que Pau no lo ve ni se puede manejar (¿se ha ido a la bandeja del sistema?)" >&2
      exit 1
    fi
    if FOCO=$("$0" foco "$NOMBRE" 2>&1); then
      echo "${RES:-abierto} — ventana lista y traida al frente ($FOCO)"
      exit 0
    fi
    # El foco ha fallado. Puede ser que la ventana ya no exista: hay programas
    # (Spotify) que ensenan una ventana un instante y se esconden en la bandeja,
    # y entonces decir "ventana abierta" es mentir. Se vuelve a mirar.
    if SIGUE=$("$0" ventanas >/dev/null 2>&1; hay_ventana "$NOMBRE"); then
      echo "${RES:-abierto} — ventana «$SIGUE» abierta PERO no he podido traerla al frente ($FOCO): Pau NO la esta viendo" >&2
      exit 1
    fi
    echo "${RES:-abierto} — PERO abierto sin ventana utilizable: aparecio un instante y ya no esta (se habra escondido en la bandeja del sistema). No se puede manejar." >&2
    exit 1
    ;;

  audio)
    # ¿SUENA algo? Pico real de Core Audio. Que un reproductor este abierto no
    # significa que suene: esto es lo unico que lo demuestra.
    SEGS="${2:-3}"
    PSAUDIO="\$segs = $SEGS
$(cat ${JC_HOME:-$HOME/jarvis-control}/lib/audio-pico.ps1)"
    remoto "$WIN ps $(printf '%q' "$PSAUDIO")" | tr -d '\r' | grep -a -v '^$'
    ;;

  ventanas)
    remoto "$WIN ps $(printf '%q' "\$accion = 'listar'
$(cat ${JC_HOME:-$HOME/jarvis-control}/lib/ventanas-foco.ps1)")" | tr -d '\r' | grep -a -v '^$'
    ;;

  despertar|estado_sesion)
    # Enciende la pantalla si esta dormida y cierra el salvapantallas. Sin esto,
    # las capturas salen negras y no se puede traer nada al frente.
    A=$([ "$1" = estado_sesion ] && echo estado || echo despertar)
    remoto "$WIN ps $(printf '%q' "\$accion = '$A'
$(cat ${JC_HOME:-$HOME/jarvis-control}/lib/despertar.ps1)")" | tr -d '\r' | grep -a -v '^$' | tail -1
    ;;

  listo)
    # ¿Esta esta maquina controlable AHORA MISMO, de verdad?
    if ! conectado; then
      echo "NO LISTO: el portatil no esta conectado (apagado, sin red, o su tunel inverso caido). Falta: que Pau lo encienda; el tunel lo abre el solo al arrancar."
      exit 1
    fi
    EST=$("$0" estado_sesion 2>/dev/null)
    case "$EST" in
      *BLOQUEADA=True*)
        echo "NO LISTO: el portatil esta encendido pero con la SESION BLOQUEADA. Falta: que Pau la desbloquee (su contrasena; no se puede por software)."
        exit 1 ;;
    esac
    case "$EST" in
      *SALVAPANTALLAS=True*|*FOREGROUND=0*)
        "$0" despertar >/dev/null 2>&1
        EST=$("$0" estado_sesion 2>/dev/null) ;;
    esac
    case "$EST" in
      *FOREGROUND=0*) echo "MEDIO LISTO: puedo mandarle ordenes, pero la pantalla no responde (sin ventana en primer plano). Las capturas y el foco pueden fallar. [$EST]"; exit 1 ;;
    esac
    echo "LISTO: el portatil esta controlable (encendido, sesion activa, pantalla despierta). [$EST]"
    ;;

  foco)
    # Misma lista que `ventanas` (enumeracion real del escritorio) y el baile
    # completo para traer al frente: restaurar + AttachThreadInput +
    # SwitchToThisWindow, COMPROBANDO el resultado. Antes decia "foco en: X" sin
    # que la ventana subiera, y eso mandaba a pantalla.sh a clicar a ciegas.
    TIT="${2:?Falta el titulo de la ventana}"
    TITPS=$(printf '%s' "$TIT" | sed "s/'/''/g")
    SAL=$(remoto "$WIN ps $(printf '%q' "\$accion = 'foco'
\$buscado = '$TITPS'
$(cat ${JC_HOME:-$HOME/jarvis-control}/lib/ventanas-foco.ps1)")" 2>/dev/null | tr -d '\r' | grep -a -v '^$' | tail -1)
    if [ -z "$SAL" ]; then
      echo "ERROR: el portatil no ha contestado al foco" >&2; exit 1
    fi
    echo "$SAL"
    case "$SAL" in ERROR*) exit 1 ;; esac
    ;;

  show|open|msg|procesos|cierra|escribe|teclas|vol|media|busca|idle|bateria|lock|sleep|shutdown|cancel-shutdown)
    ACC="$1"; shift
    ARGS=""
    for a in "$@"; do ARGS="$ARGS $(printf '%q' "$a")"; done
    remoto "$WIN $ACC$ARGS"
    ;;

  ui)
    # ARBOL DE ACCESIBILIDAD (UIA) del portatil, el mismo contrato que
    # `pc-ctl.sh ui` pero por otro camino: alli lo resuelve winapp.exe disparado
    # desde una tarea programada (ssh cae en la sesion 0 y UIA no ve el
    # escritorio); aqui la interop de la WSL YA entra en la sesion de Pau, asi
    # que basta con PowerShell. Y no hay winapp: el portatil no admite sideload
    # de MSIX (ver la cabecera de lib/uia-portatil.ps1).
    #
    #   portatil-ctl.sh ui ventanas
    #   portatil-ctl.sh ui inspeccion '<app>' ['<titulo>'] [profundidad]
    #   portatil-ctl.sh ui invoca|foco '<app>' '<selector>' ['<titulo>'] [prof]
    #   portatil-ctl.sh ui establece '<app>' '<selector>' '<valor>' ['<titulo>'] [prof]
    SUB="${2:-ayuda}"
    case "$SUB" in
      ventanas|windows|list-windows) OP=windows ;;
      inspeccion|inspect)            OP=inspect ;;
      invoca|invoke|click)           OP=invoke ;;
      establece|set|set-value)       OP=set-value ;;
      foco|focus)                    OP=focus ;;
      *) echo "ERROR: operacion UIA desconocida: $SUB (ventanas|inspeccion|invoca|establece|foco)" >&2; exit 1 ;;
    esac
    APP="${3:-}"; SEL=""; VAL=""; TIT=""; PROF=4
    case "$OP" in
      inspect)   TIT="${4:-}"; PROF="${5:-4}" ;;
      set-value) SEL="${4:?Falta el selector}"; VAL="${5:-}"; TIT="${6:-}"; PROF="${7:-4}" ;;
      invoke|focus) SEL="${4:?Falta el selector}"; TIT="${5:-}"; PROF="${6:-4}" ;;
    esac
    q() { printf '%s' "$1" | sed "s/'/''/g"; }
    remoto "$WIN ps $(printf '%q' "\$accion = '$OP'
\$app = '$(q "$APP")'
\$titulo = '$(q "$TIT")'
\$selector = '$(q "$SEL")'
\$valor = '$(q "$VAL")'
\$prof = $PROF
$(cat ${JC_HOME:-$HOME/jarvis-control}/lib/uia-portatil.ps1)")" | tr -d '\r' | grep -a -v '^$'
    ;;

  navegador)
    # SU Chrome (el del portatil), no el del sobremesa. Va por el gateway local
    # del portatil; el detalle esta en bin/navegador-portatil.sh.
    shift
    exec ${JC_HOME:-$HOME/jarvis-control}/bin/navegador-portatil.sh "$@"
    ;;

  pantalla)
    # Mirar su pantalla y clicar en ella (lo que no tiene DOM ni comando).
    shift
    exec ${JC_HOME:-$HOME/jarvis-control}/bin/pantalla.sh --portatil "$@"
    ;;

  *)
    echo "accion desconocida: $1 (mira la cabecera del script)" >&2; exit 1
    ;;
esac
