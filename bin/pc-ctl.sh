#!/usr/bin/env bash
# Control nativo del PC Windows desde Debian, vía OpenSSH (PowerShell remoto).
#
# Uso:
#   pc-ctl.sh status                      -> offline | online | ready
#   pc-ctl.sh exec '<powershell>'         -> ejecuta PowerShell en Windows
#   pc-ctl.sh run  '<ruta.exe>' [args]    -> lanza un programa
#   pc-ctl.sh screenshot [destino.png] [--ancho N]
#                                         -> captura la pantalla ENTERA a resolucion
#                                            nativa y sin perdidas (6400x1440 hoy)
#   pc-ctl.sh show '<url|programa|ruta>'  -> lo ABRE EN LA PANTALLA de Pau
#   pc-ctl.sh msg  '<texto>'              -> ventana de aviso en la pantalla de Pau
#   pc-ctl.sh escribe '<texto>'           -> teclea el texto en la ventana activa
#   pc-ctl.sh app '<nombre>'              -> ABRE cualquier programa por su nombre
#                                            (lo busca solo: menu Inicio, Store, rutas)
#   pc-ctl.sh nota '<texto>'              -> escribe en una nota NUEVA del Bloc de notas
#   pc-ctl.sh escribe-en '<ventana>' '<texto>' -> enfoca esa ventana Y escribe
#   pc-ctl.sh teclas '<^s|%{F4}|...>'     -> combinacion de teclas (formato SendKeys)
#   pc-ctl.sh vol subir|bajar|silencio    -> volumen del PC
#   pc-ctl.sh media play|siguiente|anterior|parar
#   pc-ctl.sh ventanas                    -> ventanas abiertas (JSON)
#   pc-ctl.sh ui ventanas                 -> ventanas UIA del escritorio (JSON)
#   pc-ctl.sh ui inspeccion '<app>' [selector] [profundidad]
#   pc-ctl.sh ui busca '<app>' '<texto>' [maximo]
#   pc-ctl.sh ui invoca|lee|foco|click '<app>' '<selector>'
#   pc-ctl.sh ui establece '<app>' '<selector>' '<valor>'
#   pc-ctl.sh ui espera '<app>' '<selector>' [milisegundos]
#   pc-ctl.sh foco '<titulo>'             -> trae esa ventana al frente
#   pc-ctl.sh cierra '<proceso>'          -> cierra un programa
#   pc-ctl.sh busca '<patron>' [carpeta]  -> busca ficheros en el PC
#   pc-ctl.sh hud '<texto>' [segs] [accion]  -> lo ensena en la ruedita; si se pasa
#                                            "accion" (url/programa/ruta), al
#                                            pulsar la ruedita se abre eso
#   pc-ctl.sh hud-img <fichero> ['<texto>'] [segs]  -> ensena una imagen en la ruedita
#                                            (vista de 1100 px; al pulsarla se
#                                             abre el original a tamano completo)
#   pc-ctl.sh hud-modelo '<modelo>' [1|0]   -> que modelo esta pensando; sale al
#                                            pie del anillo, en ambar si NO es
#                                            el primario (se quedo sin cuota)
#   pc-ctl.sh hud-limpiar                   -> apaga la ruedita (fin del turno)
#   pc-ctl.sh abrir '<icono>'          -> ABRE de verdad un icono del escritorio
#                                        (carpeta, programa o Papelera) POR SU NOMBRE.
#                                        Es lo unico que funciona con ventanas encima;
#                                        `ui invoca` solo SELECCIONA y `raton` hace clic
#                                        DENTRO de la ventana que tape el icono.
#   pc-ctl.sh raton <x> <y> [click|dobleclick|derecho]
#   pc-ctl.sh idle                        -> segundos de inactividad del usuario
#   pc-ctl.sh lock                        -> bloquea la sesión
#   pc-ctl.sh sleep                       -> suspende el PC
#   pc-ctl.sh shutdown [segundos]         -> apaga (por defecto inmediato)
#   pc-ctl.sh cancel-shutdown             -> aborta un apagado programado
#   pc-ctl.sh wsl-arrancar|wsl-parar|wsl-estado -> WSL (Ubuntu) a demanda (8/10/2026)
set -euo pipefail
source ${JC_HOME:-$HOME/jarvis-control}/config.env

# MULTIPLEXADO SSH (5/09/2026). Medido: abrir un programa tardaba 23,5 s, y no
# era Windows: `app` abre ~26 conexiones SSH (escribir la peticion, lanzar la
# tarea, 20 sondeos del resultado, 6 de la ventana, el foco) y cada handshake
# cuesta ~500 ms. Con ControlMaster la PRIMERA conexion abre el tunel y las
# demas viajan por el mismo socket en ~30 ms. Afecta a TODO el control del PC,
# no solo a `app`. ControlPersist mantiene el tunel 5 min tras la ultima orden,
# que es justo el patron de Jarvis: rafagas de ordenes seguidas.
MUX=$HOME/.ssh/jarvis-mux
mkdir -p "$MUX" 2>/dev/null; chmod 700 "$MUX" 2>/dev/null
# KEEPALIVES (01/10/2026). Misma trampa que tumbo al portatil hoy: si la maquina
# se va a mitad de una orden, el ssh del multiplexor se queda esperando sin
# plazo (ConnectTimeout solo cubre el connect, no lo que pasa despues). Con
# ServerAlive, si el PC deja de contestar 2 sondeos de 5 s, el ssh se cae solo.
SSH_OPTS="-i $HOME/.ssh/jarvis_pc -o IdentitiesOnly=yes -o ConnectTimeout=8 -o ServerAliveInterval=5 -o ServerAliveCountMax=2 -o StrictHostKeyChecking=accept-new -o BatchMode=yes -p $PC_SSH_PORT -o ControlMaster=auto -o ControlPath=$MUX/%r@%h:%p -o ControlPersist=300"
TARGET="${PC_USER}@${PC_IP}"

# Antes de mirar la pantalla o de tocar ventanas, la pantalla tiene que estar
# DESPIERTA. El 31/8 se perdio media tarde con esto: el salvapantallas negro de
# Windows (scrnsave.scr, 60 s de espera) dejaba las capturas en negro y
# GetForegroundWindow() a 0, y parecia una averia del control remoto.
# Se hace una sola vez por arbol de llamadas (JARVIS_PANTALLA_LISTA).
asegurar_pantalla() {
  [ "${JARVIS_PANTALLA_LISTA:-0}" = 1 ] && return 0
  export JARVIS_PANTALLA_LISTA=1
  # CACHE ENTRE LLAMADAS (5/09/2026). La marca de arriba solo vale dentro de UNA
  # ejecucion, y cada orden de Jarvis es un proceso nuevo: en la practica esta
  # comprobacion se pagaba entera cada vez. Medido: 2.727 ms fijos en CADA orden,
  # mas que muchas ordenes en si. Como Jarvis manda rafagas seguidas, con
  # recordar 30 s que la pantalla estaba despierta se ahorra ese coste en todas
  # menos la primera. 30 s es corto a proposito: si la pantalla se duerme, la
  # siguiente orden lo vuelve a comprobar y no se llega a sacar una captura negra.
  local sello="$JC_HOME/state/pantalla-lista"
  if [ -f "$sello" ]; then
    local edad=$(( $(date +%s) - $(stat -c %Y "$sello" 2>/dev/null || echo 0) ))
    [ "$edad" -lt 30 ] && return 0
  fi
  # Si el PC esta apagado, se enciende: Jarvis no puede depender de que alguien
  # haya tocado la maquina. wake-pc.sh manda WoL (el PC va por CABLE, Realtek 2.5GbE)
  # y SOLO pulsa la placa Tuya si todas las senales dicen que esta apagado.
  if ! ping -c1 -W2 "$PC_IP" >/dev/null 2>&1; then
    echo "el PC estaba apagado: lo enciendo y espero a que arranque Windows..." >&2
    "$JC_HOME/bin/wake-pc.sh" --quiet >/dev/null 2>&1 || true
    for _ in $(seq 1 40); do
      sleep 3
      ping -c1 -W2 "$PC_IP" >/dev/null 2>&1 && break
    done
    if ! ping -c1 -W2 "$PC_IP" >/dev/null 2>&1; then
      echo "NO he podido encender el PC (la placa Tuya no respondio o Windows no arranco)." >&2
      return 1
    fi
    sleep 20   # margen para que Windows levante sesion, sshd y las tareas
  fi
  local est; est=$("$0" estado_sesion 2>/dev/null)
  case "$est" in
    *BLOQUEADA=True*)
      echo "SESION BLOQUEADA: la pantalla esta bloqueada y no puedo verla ni manejarla sin la contrasena de Pau. Esto no se arregla por software." >&2
      return 1 ;;
  esac
  case "$est" in
    *SALVAPANTALLAS=True*|*FOREGROUND=0*) "$0" despertar >/dev/null 2>&1; sleep 1 ;;
  esac
  touch "$JC_HOME/state/pantalla-lista" 2>/dev/null || true
  return 0
}

# Marca de actividad: el watchdog no apaga el PC si Jarvis lo tocó hace poco.
touch "$JC_HOME/state/last-jarvis-activity" 2>/dev/null || true

ps_exec() {
  # Codificamos en base64 UTF-16LE para evitar cualquier problema de comillas/escapes.
  # $ProgressPreference silencia el stream CLIXML "Preparando modulos" que va a stderr.
  local enc2; enc2=$(printf '$ProgressPreference=%s;%s' "'SilentlyContinue'" "$1" | iconv -f UTF-8 -t UTF-16LE | base64 -w0)
  # Antes esto era `2>/dev/null` a secas: si el PC estaba apagado, la clave no
  # valia o el PowerShell reventaba, la salida venia VACIA y el codigo de salida
  # era 0. Quien llamaba lo leia como "hecho". Ahora un fallo se ve y se propaga.
  local err rc=0 sal
  err=$(mktemp)
  sal=$(ssh $SSH_OPTS "$TARGET" "powershell -NoProfile -NonInteractive -EncodedCommand $enc2" 2>"$err") || rc=$?
  if [ $rc -ne 0 ]; then
    echo "ERROR: el PC no ha podido ejecutar el comando (salida $rc): $(head -c 300 "$err" | tr -d '\r' | tr '\n' ' ')" >&2
    rm -f "$err"; return $rc
  fi
  rm -f "$err"
  printf '%s\n' "$sal"
}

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

# Ejecuta WinApp CLI en la SESION INTERACTIVA. Por SSH directo, UI Automation
# ve la sesion 0 y devuelve cero ventanas. Jarvis-UIA es una tarea programada
# de tipo Interactive que recoge el JSON, ejecuta winapp y devuelve un sobre
# con el mismo id; comprobar el id evita aceptar una respuesta vieja.
uia_request() {
  local json="$1" id="$2" bruto="" listo=""
  # Peticion y respuesta usan ficheros compartidos en Windows. Serializar evita
  # que dos ordenes simultaneas mezclen sus ids o disparen una tarea ya activa.
  exec 9>"$JC_HOME/state/uia.lock"
  flock -w 45 9 || { echo "ERROR: otra operacion UIA lleva demasiado tiempo bloqueando la cola" >&2; return 1; }
  asegurar_pantalla || return 1
  ssh $SSH_OPTS "$TARGET" "powershell -NoProfile -Command \"Remove-Item C:\\Jarvis\\uia-out.json -EA SilentlyContinue; exit 0\"" >/dev/null 2>&1 || return 1
  printf '%s' "$json" | ssh $SSH_OPTS "$TARGET" "powershell -NoProfile -Command \"\$i=[Console]::In.ReadToEnd(); Set-Content -Path C:\\Jarvis\\uia-request.json -Value \$i -Encoding UTF8 -NoNewline\"" >/dev/null 2>&1 || return 1
  ssh $SSH_OPTS "$TARGET" "schtasks /run /tn Jarvis-UIA" >/dev/null 2>&1 || {
    echo "ERROR: no he podido iniciar la tarea interactiva Jarvis-UIA" >&2; return 1;
  }
  for _ in $(seq 1 120); do
    bruto=$(ssh $SSH_OPTS "$TARGET" "type C:\\Jarvis\\uia-out.json" 2>/dev/null | sin_bom) || bruto=""
    if [ -n "$bruto" ]; then
      listo=$(printf '%s' "$bruto" | python3 -c 'import json,sys
try:
 d=json.load(sys.stdin)
 print("1" if str(d.get("id", "")) == sys.argv[1] else "0")
except Exception: print("0")' "$id")
      [ "$listo" = 1 ] && break
    fi
    sleep 0.3
  done
  [ "$listo" = 1 ] || { echo "ERROR: Jarvis-UIA no ha contestado a tiempo" >&2; return 1; }
  printf '%s' "$bruto" | python3 -c 'import json,sys
d=json.load(sys.stdin)
out=d.get("output", "")
if out: print(out)
if not d.get("ok", False):
 if not out: print("ERROR: WinApp CLI fallo sin detalle", file=sys.stderr)
 raise SystemExit(1)'
}


# UNA ACCION DE ESCRITORIO = UNA CONEXION SSH (28/09/2026).
# Antes cada accion eran TRES conexiones SSH (borrar la salida, dejar el
# encargo, encolar la tarea) y luego un sondeo que EMPEZABA durmiendo un
# segundo entero. Medido con el tunel ya abierto: `ventanas` tardaba 1.370 ms,
# de los cuales 1.030 ms eran el sondeo... pero la tarea Jarvis-Action solo
# tarda ~740 ms en contestar. O sea que el `sleep 1` regalaba ~300 ms en el
# mejor caso, y 1.000 ms ENTEROS en cuanto la tarea pasaba de un segundo (el
# siguiente sondeo no llegaba hasta los 2 s: 1.370 -> 2.370 ms de golpe).
# Ahora Windows hace las tres cosas y ESPERA alli mismo: una sola ida y
# vuelta, 858 ms medidos (-38%).
#
# Tres detalles que NO son adorno:
#  1. La espera abre el fichero con FileShare::None, o sea SOLO cuando quien lo
#     escribe ya lo ha cerrado. Sondear cada 20 ms sin esto acaba leyendo un
#     action-out.txt a medio escribir (el JSON de `ventanas` son ~1,5 KB); con
#     el `sleep 1` esa carrera no se veia nunca porque se llegaba tardisimo.
#  2. El resultado viaja en base64. Medido: hoy `type` ya devuelve UTF-8 bueno,
#     asi que esto NO arregla nada que se viera roto; es para que no dependa de
#     la pagina de codigos de la consola de Windows, que cambia sola.
#  3. flock. action.json y action-out.txt son UN solo par de ficheros
#     compartidos y no habia cerrojo. Visto EN VIVO el 28/09 midiendo: con dos
#     agentes mandando ordenes a la vez, `pc-ctl.sh ventanas` devolvio
#     "foco en: ApplicationFrameHost Calculadora" -la respuesta de OTRA orden-
#     y salio con codigo 0, o sea que quien preguntaba se lo creia. 2 de cada
#     25 pasadas. uia_request ya se serializaba asi; esto no.
sin_bom() {
  # Quita el BOM de UTF-8 (EF BB BF) SOLO si esta al principio, y los retornos
  # de carro de Windows.
  #
  # Antes era `sin_bom`, que borra esos tres bytes EN
  # CUALQUIER POSICION -- y son parte de caracteres espanoles legitimos:
  #     «  = C2 AB      »  = C2 BB      ¿  = C2 BF
  # Resultado medido el 28/09/2026: "«Mods» ¿abierto?" llegaba como
  # "«Mods? ?abierto?". Afectaba a TODAS las respuestas del PC, no solo a una.
  sed -e '1s/^\xEF\xBB\xBF//' -e 's/\r$//'
}

accion_pc() {
  local acc="$1" arg="${2:-}" lim="${3:-20}"
  local json
  json=$(python3 -c 'import json,sys; print(json.dumps({"accion":sys.argv[1],"arg":sys.argv[2]}))' "$acc" "$arg") || return 1
  exec 8>"$JC_HOME/state/accion.lock" || { echo "ERROR: no puedo crear el cerrojo $JC_HOME/state/accion.lock" >&2; return 1; }
  # 25 s y no 45: el peor caso de una accion pasa a ser 25 (cola) + 28 (ssh) =
  # 53 s, contra los ~21 s de antes. Se paga a cambio de no contestar mentiras
  # cuando hay dos agentes a la vez (ver el punto 3 de arriba). Si algun dia un
  # `timeout N pc-ctl.sh ...` se queda corto, es ESTE numero el que hay que
  # bajar, no quitar el cerrojo.
  flock -w 25 8 || { echo "ERROR: otra orden al PC lleva mas de 25 s bloqueando la cola" >&2; return 1; }
  local guion enc rc=0 b64
  guion='$i=[Console]::In.ReadToEnd()
$o="C:\Jarvis\action-out.txt"
Remove-Item $o -EA SilentlyContinue
Set-Content -Path C:\Jarvis\action.json -Value $i -Encoding UTF8 -NoNewline
$null = & schtasks /run /tn Jarvis-Action 2>&1
if ($LASTEXITCODE -ne 0) { exit 3 }
$fin = (Get-Date).AddSeconds(LIMITE)
while ((Get-Date) -lt $fin) {
  if (Test-Path $o) {
    try {
      $fs = [IO.File]::Open($o, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::None)
      $sr = New-Object IO.StreamReader($fs, [Text.Encoding]::UTF8, $true)
      $t = $sr.ReadToEnd(); $sr.Close(); $fs.Close()
      if ($t.Trim().Length -gt 0) {
        [Console]::Out.Write([Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($t.Trim())))
        exit 0
      }
    } catch { }
  }
  Start-Sleep -Milliseconds 20
}
exit 4'
  guion="${guion//LIMITE/$lim}"
  enc=$(printf '%s' "$guion" | iconv -f UTF-8 -t UTF-16LE | base64 -w0)
  b64=$(printf '%s' "$json" | timeout $((lim + 8)) ssh $SSH_OPTS "$TARGET" \
          "powershell -NoProfile -NonInteractive -EncodedCommand $enc" 2>/dev/null) || rc=$?
  exec 8>&-
  case "$rc" in
    0) : ;;
    3) echo "ERROR: el PC no ha aceptado la orden '$acc': la tarea Jarvis-Action no arranca (parada, borrada o caida)" >&2; return 1 ;;
    4) echo "ERROR: el PC no ha contestado a '$acc' en ${lim}s (¿sesion cerrada o Jarvis-Action colgada?)" >&2; return 1 ;;
    *) echo "ERROR: el PC no responde a '$acc' (ssh salio $rc)" >&2; return 1 ;;
  esac
  [ -n "$b64" ] || { echo "ERROR: el PC ha contestado vacio a '$acc'" >&2; return 1; }
  printf '%s' "$b64" | tr -d '\r\n' | base64 -d | sin_bom
  echo
}

# --- WSL A DEMANDA (8/10/2026) ---------------------------------------------------------------
# Jarvis del PC va nativo en Windows; la WSL (Ubuntu) solo se enciende cuando Pau trabaja con
# Claude. Dentro, wsl-guardia.service la apaga sola 10 min despues de dejarla (sube antes lo
# pendiente al hub). Tareas \Jarvis\WSLArrancar / \Jarvis\WSLParar (como el usuario, en su sesion)
# -> C:\Jarvis\wsl\wsl-control.ps1. Arrancar = "a mano": no se apaga sola hasta wsl-parar.
#   pc-ctl.sh wsl-arrancar | wsl-parar | wsl-estado
case "${1:-}" in
  wsl-arrancar|wsl-parar|wsl-estado)
    timeout 3 bash -c "echo > /dev/tcp/$PC_IP/$PC_SSH_PORT" 2>/dev/null || { echo "offline: el PC no acepta SSH (apagado o arrancando)" >&2; exit 3; }
    case "$1" in
      wsl-arrancar) ps_exec 'schtasks /run /tn \Jarvis\WSLArrancar | Out-Null; Start-Sleep 15; Get-Content C:\Jarvis\wsl\wsl-control.log -Tail 2' ;;
      wsl-parar)    ps_exec 'schtasks /run /tn \Jarvis\WSLParar | Out-Null; $f=(Get-Date).AddMinutes(5); do { Start-Sleep 5; $t=Get-Content C:\Jarvis\wsl\wsl-control.log -Tail 1 } until ($t -match "WSL parada" -or (Get-Date) -gt $f); Get-Content C:\Jarvis\wsl\wsl-control.log -Tail 4' ;;
      wsl-estado)   ps_exec '$env:WSL_UTF8=1; $on=[bool]((wsl.exe -l --running -q) -match "^Ubuntu"); $m=@(Get-Process vmmemWSL,vmmem -EA 0); "WSL Ubuntu: " + $(if($on){"ENCENDIDA"}else{"APAGADA"}) + (" (vmmem {0:N1} GB)" -f (($m | Measure-Object WorkingSet64 -Sum).Sum/1GB)); if($on){ wsl.exe -d Ubuntu -u root --exec /root/bin/wsl-guardia.sh estado }; Get-Content C:\Jarvis\wsl\wsl-control.log -Tail 3 -EA 0; exit 0' ;;
    esac
    exit $? ;;
esac
# --- fin WSL A DEMANDA ---
case "${1:-status}" in
  status)
    if ! ping -c1 -W2 "$PC_IP" >/dev/null 2>&1; then echo "offline"; exit 1; fi
    if timeout 3 bash -c "echo > /dev/tcp/$PC_IP/$PC_SSH_PORT" 2>/dev/null; then echo "ready"; exit 0; fi
    echo "online"; exit 0
    ;;

  exec)
    # El codigo de salida es el de verdad (ver ps_exec): si sale 1, el comando
    # NO se ha ejecutado. No lo interpretes como "hecho sin respuesta".
    ps_exec "${2:?Falta el comando PowerShell}"
    ;;

  run)
    # DOS avisos que antes no se daban y hacian quedar mal a Jarvis:
    #  1. Esto arranca en la SESION 0 (la de ssh), asi que la ventana NO se ve
    #     en la pantalla de Pau. Para que la VEA: `app` o `show`.
    #  2. Antes decia que si aunque Start-Process no lanzara nada. Ahora se
    #     comprueba que el proceso exista de verdad y, si no, se dice.
    shift
    EXE="${1:?Falta la ruta del ejecutable}"; shift
    BASE=$(basename "$EXE"); BASE="${BASE%.*}"
    ARGS=""; [ $# -gt 0 ] && ARGS=" -ArgumentList '$*'"
    RES=$(ps_exec "try { Start-Process -FilePath '$EXE'$ARGS -EA Stop } catch { 'ERROR: no se pudo lanzar $EXE: ' + \$_.Exception.Message; exit }
Start-Sleep -Seconds 2
\$p=@(Get-Process -Name '$BASE' -EA SilentlyContinue)
if (\$p.Count -gt 0) { 'lanzado: $EXE (' + \$p.Count + ' proceso(s)). OJO: va en la sesion 0, Pau NO lo ve en su pantalla; para que lo vea usa app o show' }
else { 'NO CONFIRMADO: he lanzado $EXE pero no encuentro el proceso despues; puede que no haya arrancado' }" ) || { echo "ERROR: no he podido lanzar $EXE (el PC no responde)" >&2; exit 1; }
    RES=$(printf '%s' "$RES" | sin_bom)
    echo "${RES:-NO CONFIRMADO: el PC no ha contestado al lanzar $EXE}"
    case "$RES" in *ERROR*|*"NO CONFIRMADO"*) exit 1 ;; esac
    [ -n "$RES" ] || exit 1
    ;;

  screenshot)
    # 13/09/2026 - LA CAPTURA SALIA ILEGIBLE, Y ESTE ERA EL MOTIVO.
    # El escritorio de Pau es de 6400x1440 (tres pantallas en fila). Esta orden
    # la reducia a 1600 px de ancho -o sea 1600x360, una CUARTA parte- y encima
    # la pasaba por JPEG de calidad 70 antes de traerla. Con eso el texto de una
    # ventana ocupa dos pixeles de alto: no se lee nada. Y si el destino era
    # .png se volvia a guardar como PNG, asi que quedaba un PNG con los
    # cuadraditos del JPEG dentro: lo peor de los dos formatos.
    #
    # El motivo de aquel apanio era real: el scp de este enlace CORTA a 200 KB
    # exactos y una captura entera pesa mas. La solucion buena ya estaba
    # inventada en hud-cap.sh: traerla en base64 por la salida estandar de ssh,
    # que no tiene ese tope. Asi que ahora la captura viaja ENTERA y SIN TOCAR,
    # a resolucion nativa y sin perdidas.
    #
    #   pc-ctl.sh screenshot [destino] [--ancho N]
    #     --ancho N   la reduce a N px de ancho A PROPOSITO (vista rapida, o un
    #                 canal con tope). Sin esto, nativa.
    DEST=""; ANCHO=""; MONITOR=""
    shift
    while [ $# -gt 0 ]; do
      case "$1" in
        --ancho)   ANCHO="${2:?--ancho necesita un numero}"; shift 2;;
        --monitor) MONITOR="${2:?--monitor necesita 1|2|3|primaria|todos}"; shift 2;;
        *)         DEST="$1"; shift;;
      esac
    done
    [ -n "$DEST" ] || DEST="$JC_HOME/logs/screenshot-$(date +%Y%m%d-%H%M%S).png"
    # La captura debe correr en la sesion interactiva del usuario (SSH corre en
    # sesion 0, sin escritorio). Disparamos la tarea programada que si esta en
    # la sesion del usuario y esperamos al PNG.
    asegurar_pantalla || exit 1
    # Se BORRA la captura anterior: si no, la espera de abajo media el PNG viejo
    # (ya estable), se daba por bueno enseguida y se traia el nuevo a medio
    # escribir -> "image file is truncated".
    ssh $SSH_OPTS "$TARGET" "powershell -NoProfile -Command \"Remove-Item C:\\Jarvis\\last-screenshot.png -EA SilentlyContinue; exit 0\"" >/dev/null 2>&1
    ssh $SSH_OPTS "$TARGET" "schtasks /run /tn Jarvis-Screenshot" >/dev/null 2>&1
    # El PNG se trae cuando esta ENTERO: antes se dormia 3 s y a veces llegaba a
    # medias ("image file is truncated"). Se espera a que el tamano se estabilice.
    ANT=""; IGUALES=0
    for _ in $(seq 1 20); do
      sleep 1
      TAM=$(ssh $SSH_OPTS "$TARGET" "powershell -NoProfile -Command \"(Get-Item C:\\Jarvis\\last-screenshot.png -EA SilentlyContinue).Length\"" 2>/dev/null | tr -d "\r") || TAM=""
      [ -z "$TAM" ] && continue
      if [ "$TAM" = "$ANT" ]; then IGUALES=$((IGUALES+1)); else IGUALES=0; fi
      ANT="$TAM"
      [ "$IGUALES" -ge 2 ] && break
    done
    [ -n "$ANT" ] || { echo "ERROR: el PC no ha llegado a escribir la captura (sesion bloqueada?)" >&2; exit 1; }
    # AQUI ESTA EL CAMBIO: el PNG nativo, en base64, por la salida estandar.
    TMPP=$(mktemp /tmp/jarvis-cap-XXXXXX.png)
    ssh $SSH_OPTS "$TARGET" "powershell -NoProfile -Command \"[Convert]::ToBase64String([IO.File]::ReadAllBytes('C:\\Jarvis\\last-screenshot.png'))\"" 2>/dev/null \
      | tr -d '\r\n' | base64 -d > "$TMPP"
    [ -s "$TMPP" ] || { rm -f "$TMPP"; echo "ERROR: no se pudo traer la captura" >&2; exit 1; }
    # Se entrega en el formato que pida la extension del destino. PNG = sin
    # perdidas (lo que hace falta para leer texto); JPEG solo si lo piden, y a
    # calidad alta con croma sin diezmar, no a 70.
    #
    # RECORTE POR MONITOR (28/09/2026). Pau: "las capturas me las esta mandando
    # raras". No salian mal: salian LAS TRES PANTALLAS PEGADAS, 5760x1197, una
    # tira de casi 5:1 donde cada monitor es un tercio ilegible en el movil o en
    # un chat. Con --monitor se manda solo una. Sin la opcion, todo como antes.
    if [ -n "$MONITOR" ] && [ "$MONITOR" != "todos" ]; then
      GEO=$(bash "$JC_HOME/bin/pantallas-pc.sh" ver 2>/dev/null)
      RECORTE=$(printf '%s' "$GEO" | python3 -c "
import re,sys
mons=[]
for l in sys.stdin:
    m=re.search(r'DISPLAY(\\d+).*?(\\d+)x(\\d+)@.*?en \\((-?\\d+),(-?\\d+)\\)', l)
    if m:
        mons.append({'n':int(m.group(1)),'w':int(m.group(2)),'h':int(m.group(3)),
                     'x':int(m.group(4)),'y':int(m.group(5)),'prim':l.lstrip().startswith('*')})
if not mons: sys.exit(1)
q='$MONITOR'
el=None
if q=='primaria': el=next((m for m in mons if m['prim']), mons[0])
elif q.isdigit(): el=next((m for m in mons if m['n']==int(q)), None)
if not el: sys.exit(1)
# El PNG empieza en la esquina del escritorio VIRTUAL, que puede tener x/y negativos.
ox=min(m['x'] for m in mons); oy=min(m['y'] for m in mons)
print(f\"{el['x']-ox} {el['y']-oy} {el['w']} {el['h']}\")
" 2>/dev/null)
      if [ -n "$RECORTE" ]; then
        set -- $RECORTE
        python3 -c "
from PIL import Image
im = Image.open('$TMPP')
im.crop(($1, $2, $1+$3, $2+$4)).save('$TMPP')
" 2>/dev/null || echo "aviso: no se pudo recortar al monitor $MONITOR, va entera" >&2
      else
        echo "aviso: no encuentro el monitor '$MONITOR', va entera" >&2
      fi
    fi
    python3 "$JC_HOME/bin/imagen-entrega.py" convertir "$TMPP" "$DEST" "${ANCHO:-0}" >/dev/null
    rm -f "$TMPP"
    [ -s "$DEST" ] && echo "$DEST" || { echo "ERROR: no se pudo capturar (sesion bloqueada?)" >&2; exit 1; }
    ;;

  show|open)
    # Lo abre en la sesion interactiva: un Start-Process por SSH (sesion 0) se
    # abriria invisible. Se deja el objetivo en un fichero y se dispara la tarea.
    OBJ="${2:?Falta que mostrar (url, programa o ruta)}"
    # `schtasks /run` devuelve 0 en cuanto ENCOLA la tarea, aunque luego la tarea
    # no abra nada (ruta mala, programa inexistente, sesion cerrada). Por eso
    # antes esto decia SIEMPRE "mostrado en la pantalla de Pau" y era mentira.
    # Ahora se mira el resultado real, que Jarvis-Show deja en C:\Jarvis\show.log.
    ANTES=$(ssh $SSH_OPTS "$TARGET" "powershell -NoProfile -Command \"(Get-Content C:\\Jarvis\\show.log -EA SilentlyContinue | Measure-Object -Line).Lines\"" 2>/dev/null | tr -d '\r' | tr -dc '0-9')
    ANTES=${ANTES:-0}
    printf '%s' "$OBJ" | ssh $SSH_OPTS "$TARGET" "powershell -NoProfile -Command \"\$i=[Console]::In.ReadToEnd(); Set-Content -Path C:\\Jarvis\\show.txt -Value \$i -Encoding UTF8 -NoNewline\"" >/dev/null 2>&1 \
      || { echo "ERROR: no he podido dejarle el encargo al PC (¿apagado?)" >&2; exit 1; }
    ssh $SSH_OPTS "$TARGET" "schtasks /run /tn Jarvis-Show" >/dev/null 2>&1 \
      || { echo "ERROR: el PC no ha aceptado la orden de mostrar (¿sesion cerrada?)" >&2; exit 1; }
    NUEVAS=""
    for _ in $(seq 1 15); do
      sleep 1
      TOTAL=$(ssh $SSH_OPTS "$TARGET" "powershell -NoProfile -Command \"(Get-Content C:\\Jarvis\\show.log -EA SilentlyContinue | Measure-Object -Line).Lines\"" 2>/dev/null | tr -d '\r' | tr -dc '0-9')
      TOTAL=${TOTAL:-0}
      if [ "$TOTAL" -gt "$ANTES" ]; then
        NUEVAS=$(ssh $SSH_OPTS "$TARGET" "powershell -NoProfile -Command \"Get-Content C:\\Jarvis\\show.log -Tail $((TOTAL-ANTES))\"" 2>/dev/null | tr -d '\r')
        break
      fi
    done
    if [ -z "$NUEVAS" ]; then
      echo "NO CONFIRMADO: le he mandado abrir '$OBJ' al PC pero no me ha contestado en 15 s; NO puedo asegurar que Pau lo vea" >&2
      exit 1
    fi
    case "$NUEVAS" in
      *ERROR*|*error*) echo "ERROR: el PC no pudo abrir '$OBJ': $(printf '%s' "$NUEVAS" | tr '\n' ' ')" >&2; exit 1 ;;
    esac
    echo "abierto en la pantalla de Pau: $OBJ"
    ;;

  msg)
    TXT="${2:?Falta el texto}"
    "$0" show "msg:$TXT"
    ;;

  listo)
    # ¿Esta el PC controlable AHORA MISMO, de verdad? Una linea, y si no, que
    # falta exactamente.
    if ! ping -c1 -W2 "$PC_IP" >/dev/null 2>&1; then
      echo "NO LISTO: el PC esta apagado. Falta: encenderlo con $JC_HOME/bin/wake-pc.sh (tarda ~1 min en arrancar Windows)."
      exit 1
    fi
    if ! timeout 3 bash -c "echo > /dev/tcp/$PC_IP/$PC_SSH_PORT" 2>/dev/null; then
      echo "NO LISTO: el PC responde a la red pero no acepta SSH todavia. Falta: esperar a que termine de arrancar Windows."
      exit 1
    fi
    EST=$("$0" estado_sesion 2>/dev/null)
    case "$EST" in
      *BLOQUEADA=True*)
        echo "NO LISTO: el PC esta encendido pero con la SESION BLOQUEADA. Falta: que Pau la desbloquee (su contrasena; no se puede por software)."
        exit 1 ;;
    esac
    case "$EST" in
      *SALVAPANTALLAS=True*|*FOREGROUND=0*)
        "$0" despertar >/dev/null 2>&1
        EST=$("$0" estado_sesion 2>/dev/null) ;;
    esac
    case "$EST" in
      "") echo "NO LISTO: el PC no contesta a la tarea interactiva (Jarvis-Action). Falta: revisar las tareas programadas de C:\\Jarvis."; exit 1 ;;
      *FOREGROUND=0*) echo "MEDIO LISTO: le llegan las ordenes, pero la pantalla no responde (sin ventana en primer plano): capturas y foco pueden fallar. [$EST]"; exit 1 ;;
    esac
    echo "LISTO: el PC esta controlable (encendido, sesion activa, pantalla despierta). [$EST]"
    ;;

  foco|ventanas|despertar|estado_sesion|inactividad|chrome_jarvis_delante)
    # Van aparte del bloque de abajo por dos motivos, y los dos eran mentiras:
    #  1. Antes se dormia 2 s y se leia action-out.txt a pelo: si la tarea aun
    #     no habia escrito, se leia LA RESPUESTA DE LA ACCION ANTERIOR y se daba
    #     por buena. Ahora se borra la salida antes de disparar y se ESPERA a
    #     que aparezca.
    #  2. `foco` devolvia 0 aunque dijera ERROR, asi que quien lo llamaba creia
    #     que la ventana habia subido. Ahora ERROR = salida 1.
    ACC="$1"; ARG="${2:-}"
    # `foco` sobre una pantalla dormida no puede funcionar: se despierta antes.
    [ "$ACC" = foco ] && { asegurar_pantalla || exit 1; }
    RES=$(accion_pc "$ACC" "$ARG") || exit 1
    echo "$RES"
    case "$RES" in *ERROR*) exit 1 ;; esac
    ;;

  escribe|teclas|vol|audio|media)
    # Acciones que necesitan escritorio (teclado, ventanas, teclas de medios):
    # se dejan en un JSON y las ejecuta la tarea interactiva Jarvis-Action.
    case "$1" in
      escribe)  ACC=escribir ;;
      teclas)   ACC=teclas ;;
      vol)      ACC=volumen ;;
      audio)    ACC=audio ;;
      media)    ACC=media ;;
    esac
    ARG="${2:-}"
    RES=$(accion_pc "$ACC" "$ARG") || { echo "NO CONFIRMADO: el PC no ha ejecutado '$1'" >&2; exit 1; }
    echo "$RES"
    case "$RES" in *ERROR*) exit 1 ;; esac
    ;;

  hud)
    TXT="${2:?Falta el texto a mostrar}"
    SEGS="${3:-12}"
    ACCION="${4:-}"
    # duracion relativa: el reloj del PC va desfasado respecto al del servidor
    JSON=$(python3 -c 'import json,sys; d={"texto":sys.argv[1],"segundos":float(sys.argv[2])};
if len(sys.argv)>3 and sys.argv[3]: d["accion"]=sys.argv[3]
print(json.dumps(d))' "$TXT" "$SEGS" "$ACCION")
    printf '%s' "$JSON" | ssh $SSH_OPTS "$TARGET" "powershell -NoProfile -Command \"\$i=[Console]::In.ReadToEnd(); Set-Content -Path C:\\Jarvis\\voice\\mensaje.json -Value \$i -Encoding UTF8 -NoNewline\"" >/dev/null 2>&1 \
      && echo "mostrado en la ruedita ${SEGS}s: $TXT" \
      || { echo "ERROR: no se pudo escribir el mensaje" >&2; exit 1; }
    ;;

  hud-img)
    # 13/09/2026 - LA IMAGEN EN LA BOLITA, LEGIBLE.
    # Antes esto pasaba el fichero por ffmpeg a 420 px de ancho y lo subia por
    # scp. Dos problemas: 420 px es un sello de correos (una captura de la
    # pantalla ahi dentro no se ve), y el scp de este enlace CORTA a 200 KB, asi
    # que cualquier imagen con contenido llegaba partida y el HUD no la abria.
    # Ahora: vista previa de 1100 px hecha con LANCZOS (bin/imagen-entrega.py),
    # subida en base64 por la salida estandar -sin el tope de los 200 KB-, y
    # ADEMAS se sube el ORIGINAL entero: al pulsar la bolita se abre a tamano
    # completo con el visor de Windows. Asi se ve de un vistazo y se puede leer
    # de cerca.
    #
    #   pc-ctl.sh hud-img <fichero> ['<texto>'] [segs]
    IMG="${2:?Falta el fichero de imagen}"
    TXT="${3:-}"; SEGS="${4:-25}"
    # 5o arg opcional: el fichero que se ABRE al pulsar la bolita. Por defecto es
    # la propia imagen; para un PDF se pasa la portada como IMG (vista previa) y
    # el PDF entero aqui, para que el clic abra el documento. (02/10/2026)
    ORIG="${5:-$IMG}"
    [ -f "$IMG" ] || { echo "ERROR: no existe $IMG" >&2; exit 1; }
    TMPV=$(mktemp /tmp/jarvis-hud-XXXXXX.png)
    MEDIDA=$(python3 "$JC_HOME/bin/imagen-entrega.py" para-bolita "$IMG" "$TMPV" 2>/dev/null | awk '{print $2}')
    [ -s "$TMPV" ] || { rm -f "$TMPV"; echo "ERROR: no he podido preparar la vista previa" >&2; exit 1; }
    subir_a_windows() {   # $1=fichero local  $2=ruta destino en Windows
      base64 -w0 "$1" | ssh $SSH_OPTS "$TARGET" \
        "powershell -NoProfile -Command \"\$b=[Console]::In.ReadToEnd(); [IO.File]::WriteAllBytes('$2',[Convert]::FromBase64String(\$b))\"" >/dev/null 2>&1
    }
    subir_a_windows "$TMPV" "C:\\Jarvis\\voice\\hud-img.png" \
      || { rm -f "$TMPV"; echo "ERROR: no se pudo subir la vista previa" >&2; exit 1; }
    rm -f "$TMPV"
    # PARA MIRARLA DE CERCA: al pulsar la bolita se abre el original a tamano
    # completo. NO se sube el fichero entero al PC: se probo y una captura de
    # 4 MB atasca el PowerShell que la recibe por la entrada estandar (la vista
    # previa, de 220 KB, tarda 0,2 s; el original se quedaba colgado minutos).
    # En su lugar se le pasa el ENLACE FIRMADO del hub, que el HUD abre en el
    # navegador del propio PC: la imagen viaja por HTTP, que es lo suyo, y no
    # sale de casa (ver movil-hub.py, firma_media).
    ACCION=""
    COLA_HUB=$(curl -s -m 8 --get --data-urlencode "ruta=$(readlink -f "$ORIG")"                  "http://127.0.0.1:${MOVIL_HUB_PORT:-18811}/enlace" 2>/dev/null                | python3 -c "import json,sys
try: print(json.load(sys.stdin).get('cola',''))
except Exception: print('')" 2>/dev/null)
    [ -n "$COLA_HUB" ] && ACCION="${JARVIS_HUB_PUBLICO:-https://hub.example.com/jh}${COLA_HUB}"
    # ACENTOS (29/09/2026). El JSON viaja por el stdin de `powershell` sobre SSH,
    # que lo lee con la pagina de codigos de la consola de Windows: en UTF-8 crudo,
    # "Master" llegaba como "M|ster" y se escribia asi en la pagina. Con el JSON en
    # ASCII puro (\uXXXX, que es JSON valido) no viaja ni un byte >127 y el lado de
    # Windows lo desescapa bien. Por eso NO se pone ensure_ascii=False.
    JSON=$(python3 -c 'import json,sys
d={"imagen":"C:\\Jarvis\\voice\\hud-img.png","segundos":float(sys.argv[2])}
if sys.argv[1]: d["texto"]=sys.argv[1]
if len(sys.argv)>3 and sys.argv[3]: d["accion"]=sys.argv[3]
print(json.dumps(d))' "$TXT" "$SEGS" "$ACCION")
    printf '%s' "$JSON" | ssh $SSH_OPTS "$TARGET" "powershell -NoProfile -Command \"\$i=[Console]::In.ReadToEnd(); Set-Content -Path C:\\Jarvis\\voice\\mensaje.json -Value \$i -Encoding UTF8 -NoNewline\"" >/dev/null 2>&1 \
      && echo "imagen en la ruedita ${SEGS}s (vista ${MEDIDA:-?}, pulsa para verla entera)" \
      || { echo "ERROR: no se pudo mostrar la imagen" >&2; exit 1; }
    ;;

  hud-modelo)
    # Lo que el vigia (jarvis-modelo-vigia) deja en state/modelo-actual.json,
    # puesto al alcance del HUD. Se refresca durante el turno, no solo al abrir.
    MOD="${2:?Falta el modelo}"; PRIM="${3:-1}"
    JSON=$(python3 -c 'import json,sys
print(json.dumps({"modelo": sys.argv[1],
                  "es_primario": sys.argv[2] not in ("0","false","no")}))' "$MOD" "$PRIM")
    printf '%s' "$JSON" | ssh $SSH_OPTS "$TARGET" "powershell -NoProfile -Command \"\$i=[Console]::In.ReadToEnd(); Set-Content -Path C:\\Jarvis\\voice\\modelo.json -Value \$i -Encoding UTF8 -NoNewline\"" >/dev/null 2>&1 \
      && echo "ruedita: piensa $MOD" \
      || { echo "ERROR: no se pudo escribir el modelo" >&2; exit 1; }
    ;;

  hud-limpiar)
    # La ruedita SOLO debe verse mientras Jarvis trabaja: al acabar, se apaga.
    printf '%s' '{"texto":"","segundos":0}' | ssh $SSH_OPTS "$TARGET" "powershell -NoProfile -Command \"\$i=[Console]::In.ReadToEnd(); Set-Content -Path C:\\Jarvis\\voice\\mensaje.json -Value \$i -Encoding UTF8 -NoNewline\"" >/dev/null 2>&1
    printf '%s' '{}' | ssh $SSH_OPTS "$TARGET" "powershell -NoProfile -Command \"\$i=[Console]::In.ReadToEnd(); Set-Content -Path C:\\Jarvis\\voice\\modelo.json -Value \$i -Encoding UTF8 -NoNewline\"" >/dev/null 2>&1
    echo "ruedita apagada"
    ;;

  ui)
    SUB="${2:-ayuda}"
    case "$SUB" in
      ventanas|windows|list-windows) OP=windows ;;
      estado|status)                 OP=status ;;
      inspeccion|inspect)            OP=inspect ;;
      busca|search)                  OP=search ;;
      propiedad|get-property)        OP=get-property ;;
      lee|get|get-value)             OP=get-value ;;
      invoca|invoke)                 OP=invoke ;;
      click)                         OP=click ;;
      establece|set|set-value)       OP=set-value ;;
      foco|focus)                    OP=focus ;;
      espera|wait|wait-for)          OP=wait-for ;;
      teclas|send-keys)              OP=send-keys ;;
      ayuda|help|-h|--help)
        sed -n '18,28p' "$0"; exit 0 ;;
      *) echo "ERROR: operacion UIA desconocida: $SUB" >&2; exit 1 ;;
    esac
    APP="${3:-}"; SELECTOR="${4:-}"; VALUE="${5:-}"
    case "$OP" in
      windows) APP="" ;;
      status) [ -n "$APP" ] || { echo "ERROR: falta la aplicacion" >&2; exit 1; } ;;
      inspect) [ -n "$APP" ] || { echo "ERROR: falta la aplicacion" >&2; exit 1; } ;;
      search|get-property|get-value|invoke|click|set-value|focus|wait-for)
        [ -n "$APP" ] && [ -n "$SELECTOR" ] || { echo "ERROR: faltan aplicacion y selector" >&2; exit 1; } ;;
      send-keys)
        [ -n "$APP" ] && [ -n "$SELECTOR" ] || { echo "ERROR: faltan aplicacion y teclas" >&2; exit 1; }
        VALUE="$SELECTOR"; SELECTOR="" ;;
    esac
    ID="$(date +%s%N)-$$"
    DEPTH=4; MAX=10; TIMEOUT=5000; PROPERTY=""
    [ "$OP" = inspect ] && DEPTH="${5:-4}"
    [ "$OP" = search ] && MAX="${5:-10}"
    [ "$OP" = get-property ] && PROPERTY="${5:-}"
    [ "$OP" = wait-for ] && TIMEOUT="${5:-5000}"
    JSON=$(python3 -c 'import json,sys
print(json.dumps({"id":sys.argv[1],"operation":sys.argv[2],"app":sys.argv[3],"selector":sys.argv[4],"value":sys.argv[5],"depth":int(sys.argv[6]),"max":int(sys.argv[7]),"timeout":int(sys.argv[8]),"property":sys.argv[9]}))' \
      "$ID" "$OP" "$APP" "$SELECTOR" "$VALUE" "$DEPTH" "$MAX" "$TIMEOUT" "$PROPERTY") || exit 1
    if [ "$OP" = invoke ]; then
      # LA MENTIRA QUE SE TAPA AQUI (28/09/2026). `ui invoca` sobre un icono
      # del escritorio devolvia {"pattern":"SelectionItemPattern"} y codigo 0:
      # o sea "hecho". Medido 15 veces: NO abre nada, solo SELECCIONA el icono.
      # Cuando WinApp no encuentra InvokePattern cae a SelectionItemPattern, y
      # eso no es pulsar: es marcar. Se dice tal cual y se sale con 1.
      RES=$(uia_request "$JSON" "$ID") || { [ -n "$RES" ] && printf '%s\n' "$RES"; exit 1; }
      printf '%s\n' "$RES"
      case "$RES" in
        *'"SelectionItemPattern"'*)
          echo "SELECCIONADO, no abierto — usa \`abrir\`: '$SELECTOR' solo se ha marcado (SelectionItemPattern), no se ha pulsado. Si es un icono del escritorio: ./bin/pc-ctl.sh abrir '<nombre del icono>'" >&2
          exit 1 ;;
      esac
      exit 0
    fi
    uia_request "$JSON" "$ID"
    ;;

  abrir)
    # ABRIR UN ICONO DEL ESCRITORIO POR SU NOMBRE (28/09/2026).
    # Medido ese dia con el efecto comprobado POR FUERA (exito = ventana nueva
    # en `ventanas`, NUNCA el codigo de salida): `ui invoca` 0/15, `raton
    # dobleclick` 0/5, SendInput 0/3, `winapp ui click --double` 0/3, y
    # Shell.Application + InvokeVerb() 15/15 en 361-466 ms. La causa de que
    # todo lo de raton falle: los 257 iconos estaban TAPADOS por tres ventanas
    # maximizadas (0 de 257 clicables), asi que el doble clic caia dentro del
    # Bloc de notas de Pau. Shell.Application no toca raton, ni foco, ni
    # teclado: le da igual lo que haya encima.
    NOMBRE="${2:?Falta el nombre del icono del escritorio}"
    asegurar_pantalla || exit 1
    # 25 s: la accion espera hasta 8 s a que aparezca la ventana antes de
    # contestar, asi que los 20 de por defecto se quedaban justos.
    RES=$(accion_pc abrir_icono "$NOMBRE" 25) || { echo "NO CONFIRMADO: el PC no ha contestado a abrir '$NOMBRE'" >&2; exit 1; }
    echo "$RES"
    case "$RES" in *ERROR*) exit 1 ;; esac
    ;;

  raton)
    X="${2:?Falta la coordenada X}"; Y="${3:?Falta la coordenada Y}"; ACCION="${4:-}"
    RES=$(accion_pc raton "$X,$Y,$ACCION") || { echo "NO CONFIRMADO: el PC no ha contestado al clic en $X,$Y" >&2; exit 1; }
    echo "$RES"
    case "$RES" in *ERROR*) exit 1 ;; esac
    ;;

  app)
    # Abre un programa por su NOMBRE, sin saber donde esta instalado.
    NOMBRE="${2:?Falta el nombre del programa}"
    asegurar_pantalla || exit 1
    ssh $SSH_OPTS "$TARGET" "powershell -NoProfile -Command \"Remove-Item C:\\Jarvis\\app-out.txt -EA SilentlyContinue; exit 0\"" >/dev/null 2>&1
    printf '%s' "$NOMBRE" | ssh $SSH_OPTS "$TARGET" "powershell -NoProfile -Command \"\$i=[Console]::In.ReadToEnd(); Set-Content -Path C:\\Jarvis\\app.txt -Value \$i -Encoding UTF8 -NoNewline\"" >/dev/null 2>&1
    ssh $SSH_OPTS "$TARGET" "schtasks /run /tn Jarvis-App" >/dev/null 2>&1
    # Se borra la salida anterior y se ESPERA a la nueva. Antes se dormia 4 s y
    # se leia lo que hubiera: si la tarea tardaba, se devolvia el resultado de
    # la peticion ANTERIOR (se vio en vivo: pedi 'calculadora' y contesto sobre
    # 'zzz-noexiste-2', que era la prueba de otro).
    # Se sondea YA y con esperas cortas, no con `sleep 1` a ciegas: el propio
    # sondeo ya cuesta ~300 ms de SSH, asi que dormir un segundo entre vueltas
    # multiplicaba por tres el tiempo de respuesta. Medido el 5/09: abrir el
    # Bloc de notas pasaba de 19,7 s a ~3 s solo por esto. El tope total se
    # mantiene (~25 s) por si el programa tarda de verdad en arrancar.
    RES=""
    for _ in $(seq 1 40); do
      RES=$(ssh $SSH_OPTS "$TARGET" "type C:\\Jarvis\\app-out.txt" 2>/dev/null | sin_bom) || RES=""
      if [ -n "$RES" ]; then break; fi
      sleep 0.3
    done
    case "$RES" in *ERROR*) echo "${RES:-sin respuesta}"; exit 1 ;; esac
    # Un programa "abierto" que no tiene VENTANA no le sirve a Pau para nada.
    # Se comprueba LA VENTANA, no el proceso, y si no aparece se dice tal cual.
    VENTANA=""
    for _ in $(seq 1 24); do
      if VENTANA=$(hay_ventana "$NOMBRE"); then break; fi
      VENTANA=""
      sleep 0.5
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
    # ¿SUENA algo? Pico real de Core Audio (funciona desde la sesion 0: el
    # medidor es del dispositivo, no de la sesion; comprobado el 31/8).
    SEGS="${2:-3}"
    ps_exec "\$segs = $SEGS
$(cat ${JC_HOME:-$HOME/jarvis-control}/lib/audio-pico.ps1)" | tr -d '\r' | grep -a -v '^$'
    ;;

  nota)
    # Crea un FICHERO nuevo y lo abre. Nada de teclear dentro del Bloc de notas
    # que Pau tenga abierto: se intento con Ctrl+N y el texto acabo dos veces
    # dentro de su lista de certificaciones (hubo que deshacerlo con Ctrl+Z).
    # Ademas el Bloc de notas de Windows 11 aplica formato al pegar.
    TEXTO="${2:?Falta el texto de la nota}"
    NOMBRE="${3:-nota-$(date +%Y%m%d-%H%M%S)}"
    RUTA="C:\\Users\\$PC_USER\\Documents\\Jarvis\\${NOMBRE}.txt"
    printf '%s' "$TEXTO" | ssh $SSH_OPTS "$TARGET" "powershell -NoProfile -Command \"\$t=[Console]::In.ReadToEnd(); \$d='C:\\Users\\$PC_USER\\Documents\\Jarvis'; if (-not (Test-Path \$d)) { New-Item -ItemType Directory -Path \$d | Out-Null }; Set-Content -Path '$RUTA' -Value \$t -Encoding UTF8\"" >/dev/null 2>&1 \
      || { echo "ERROR: no se pudo crear la nota" >&2; exit 1; }
    # Comprobar que el fichero EXISTE y tiene el texto: antes se daba por hecho.
    LEIDO=$(ps_exec "if (Test-Path '$RUTA') { (Get-Content '$RUTA' -Raw -EA SilentlyContinue) } else { 'ERROR: la nota no existe' }" 2>/dev/null | sin_bom)
    case "$LEIDO" in
      *ERROR*|"") echo "ERROR: dije de crear la nota pero no la encuentro en $RUTA" >&2; exit 1 ;;
    esac
    # Abrirla es aparte: si falla, se dice, no se calla.
    if "$0" show "$RUTA" >/dev/null 2>&1; then
      echo "nota creada y abierta en su pantalla: $RUTA"
    else
      echo "nota creada en $RUTA, pero NO he podido abrirsela en pantalla (Pau no la ve hasta que la abra el)"
    fi
    ;;

  escribe-en)
    # Escribir sin enfocar antes no sirve de nada: el texto acaba en la ventana
    # que tuviera el foco. Esto hace las dos cosas de una vez.
    VENTANA="${2:?Falta el titulo de la ventana}"
    TEXTO="${3:?Falta el texto}"
    # Si el foco falla NO se escribe: pegar a ciegas mete el texto en la ventana
    # equivocada (paso de verdad: acabo en el navegador en vez del Bloc de notas).
    RES=$("$0" foco "$VENTANA" 2>&1 | sin_bom)
    case "$RES" in
      *ERROR*|"") echo "No se pudo enfocar '$VENTANA': $RES. No escribo nada." >&2; exit 1 ;;
    esac
    sleep 1
    "$0" escribe "$TEXTO"
    ;;

  cierra)
    PROC="${2:?Falta el nombre del proceso}"
    # Antes decia "cerrado: X" SIEMPRE, aunque X no existiera o no se dejara
    # matar: `pc-ctl.sh cierra proceso-que-no-existe` contestaba "cerrado" con
    # salida 0. Ahora se cuenta antes y despues, y se dice la verdad.
    # Se prueban tambien los nombres de proceso reales de los programas que Pau
    # nombra en cristiano (la calculadora NO se llama "calculadora").
    ALIAS="$PROC"
    case "$(printf '%s' "$PROC" | tr '[:upper:]' '[:lower:]')" in
      calculadora|calculator|calc) ALIAS="CalculatorApp" ;;
      "bloc de notas"|bloc|notas)  ALIAS="Notepad" ;;
      navegador)                   ALIAS="chrome" ;;
      explorador)                  ALIAS="explorer" ;;
    esac
    RES=$(ps_exec "\$n=@('$PROC','$ALIAS') | Select-Object -Unique
\$antes=@(); foreach (\$x in \$n) { \$antes += @(Get-Process -Name \$x -EA SilentlyContinue) }
if (\$antes.Count -eq 0) { \"ERROR: no hay ningun proceso llamado '$PROC' abierto en el PC (no habia nada que cerrar)\"; exit }
\$antes | Stop-Process -Force -EA SilentlyContinue
Start-Sleep -Seconds 2
\$queda=@(); foreach (\$x in \$n) { \$queda += @(Get-Process -Name \$x -EA SilentlyContinue) }
if (\$queda.Count -eq 0) { \"cerrado: $PROC (\" + \$antes.Count + \" proceso(s))\" }
else { \"ERROR: no he podido cerrar '$PROC': quedan \" + \$queda.Count + \" de \" + \$antes.Count }") || { echo "ERROR: el PC no responde, no he podido cerrar '$PROC'" >&2; exit 1; }
    RES=$(printf '%s' "$RES" | sin_bom)
    echo "${RES:-ERROR: el PC no ha contestado al cerrar '$PROC'}"
    case "$RES" in *ERROR*|"") exit 1 ;; esac
    ;;

  busca)
    PAT="${2:?Falta el patron}"
    CARPETA="${3:-C:\\Users\\$PC_USER}"
    ps_exec "Get-ChildItem -Path '$CARPETA' -Filter '*$PAT*' -Recurse -File -ErrorAction SilentlyContinue | Select-Object -First 20 FullName,@{n='MB';e={[math]::Round(\$_.Length/1MB,2)}} | Format-Table -Auto | Out-String"
    ;;

  idle)
    # Segundos desde la ultima interaccion de teclado/raton de Pau.
    # 14/09/2026: antes se preguntaba GetLastInputInfo por SSH, que corre en la
    # SESION 0 y no ve el teclado de Pau: devolvia 574414 s (6,6 dias) con Pau
    # delante. Ahora se pregunta desde su sesion (Jarvis-Action, `inactividad`).
    # Si no contesta, NO se inventa un numero: sale vacio y con error.
    R=$("$0" inactividad 2>/dev/null) || true
    V=$(printf "%s" "$R" | sed -n "s/.*IDLE=\\([0-9]*\\).*/\\1/p")
    [ -n "$V" ] || { echo "ERROR: no he podido leer la inactividad desde la sesion de Pau" >&2; exit 1; }
    echo "$V"
    ;;

  lock)     ps_exec 'rundll32.exe user32.dll,LockWorkStation' ;;
  sleep)    ps_exec 'Add-Type -AssemblyName System.Windows.Forms; [System.Windows.Forms.Application]::SetSuspendState("Suspend",$false,$false)' ;;

  shutdown)
    SECS="${2:-0}"
    ps_exec "shutdown /s /t $SECS /c 'Apagado gestionado por Jarvis'"
    ;;

  cancel-shutdown)
    ps_exec 'shutdown /a' || true
    ;;

  *)
    echo "Comando desconocido: $1" >&2
    sed -n '3,20p' "$0" >&2
    exit 64
    ;;
esac
