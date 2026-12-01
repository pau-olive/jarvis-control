#!/usr/bin/env bash
# Cua Driver en los equipos de Pau, por linea de comandos (24/11/2026).
# Un daemon `cua-driver serve` corre EN LA SESION de Pau en cada Windows
# (tarea programada cua-driver-serve); aqui solo le pasamos llamadas.
#
# Uso:
#   cua.sh <pc|hp|asus> <herramienta> ['<json>'] [--img /ruta/local.png]
#   cua.sh <pc|hp|asus> estado          -> daemon vivo? (y lo arranca si no)
#   cua.sh <pc|hp|asus> guia [tema]     -> get_guide (overview, windows, workflow...)
#   cua.sh <pc|hp|asus> herramientas    -> lista de herramientas
#   cua.sh <pc|hp|asus> describe <herramienta>  -> esquema de una herramienta
#
# Por defecto devuelve el TEXTO de la herramienta (compacto); --json da la
# respuesta estructurada entera (mucho mas larga).
# --img: si la respuesta trae imagen (get_window_state, get_desktop_state,
# zoom...), la guarda en el servidor en esa ruta. Sin --img la imagen NO se
# trae (ahorra tokens).
#
# Caminos:
#   pc   -> ssh $PC_USER@PC (mismo usuario que la sesion, la pipe le deja entrar)
#   hp   -> ssh a la WSL del HP; el .exe corre por interop como Pau
#   asus -> tarea \Jarvis\EnSesion (portatil-nuevo-ctl.sh sesion): el SSH del
#           ASUS entra como `jarvis` y la pipe solo acepta al usuario de Pau.
set -uo pipefail
source ${JC_HOME:-$HOME/jarvis-control}/config.env
BIN=${JC_HOME:-$HOME/jarvis-control}/bin
MUX=$HOME/.ssh/jarvis-mux

equipo="${1:-}"; herr="${2:-}"
if [ -z "$equipo" ] || [ -z "$herr" ]; then sed -n '2,20p' "$0" | sed 's/^# \{0,1\}//'; exit 2; fi
shift 2
json='{}'; img=''; modo=--text
while [ $# -gt 0 ]; do
  case "$1" in
    --json) modo=''; shift ;;
    --img) img="${2:?Falta la ruta de --img}"; shift 2 ;;
    *) json="$1"; shift ;;
  esac
done

extra=()
case "$herr" in
  estado) ;;
  guia) json="{\"topic\":\"${json:-overview}\"}"; [ "$json" = '{"topic":"{}"}' ] && json='{"topic":"overview"}'; herr=get_guide ;;
  herramientas) herr=__list ;;
  describe) herr=__describe ;;
esac

PC_SSH="-i $HOME/.ssh/jarvis_pc -o IdentitiesOnly=yes -o ConnectTimeout=8 -o ServerAliveInterval=5 -o ServerAliveCountMax=2 -o BatchMode=yes -p 22 -o ControlMaster=auto -o ControlPath=$MUX/%r@%h:%p -o ControlPersist=300"
HP_SSH="-i $PORTATIL_KEY -o IdentitiesOnly=yes -o ConnectTimeout=8 -o ServerAliveInterval=5 -o ServerAliveCountMax=2 -o BatchMode=yes -p $PORTATIL_SSH_PORT -o ControlMaster=auto -o ControlPath=$MUX/portatil-%r@%h:%p -o ControlPersist=300"
HP_EXE=/mnt/c/Users/${HP_WIN_USER:-$PC_USER}/AppData/Local/Programs/Cua/cua-driver/bin/cua-driver.exe
WIN_IMG='C:\Users\Public\cua-img.png'

# PowerShell que se ejecuta en Windows. $1 = argumentos de cua-driver (ya en
# sintaxis PS), el JSON va en el fichero $env:TEMP\cua-in.json.
ps_cuerpo() {
  local args="$1" b64
  b64=$(printf '%s' "$json" | base64 -w0)
  cat <<EOF
\$ErrorActionPreference='Continue'
\$c="\$env:LOCALAPPDATA\Programs\Cua\cua-driver\bin\cua-driver.exe"
\$f="\$env:TEMP\cua-in-\$PID.json"
[IO.File]::WriteAllText(\$f, [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('$b64')))
cmd /c "\`"\$c\`" $args < \`"\$f\`" 2>&1"
Remove-Item \$f -EA 0
EOF
}

case "$herr" in
  estado) args='status' ;;
  __list) args='list-tools' ;;
  __describe) args="describe $json"; json='{}' ;;
  *) args="call $modo $herr"; [ -n "$img" ] && args="$args --screenshot-out-file $WIN_IMG" ;;
esac

correr_ps() {  # PowerShell -> equipo
  local ps="$1"
  case "$equipo" in
    pc)   printf '%s' "$ps" | ssh $PC_SSH "${PC_USER}@${PC_IP}" "powershell -NoProfile -Command -" ;;
    hp)   printf '%s' "$ps" | ssh $HP_SSH "${PORTATIL_USER}@${PORTATIL_HOST}" "cd /mnt/c/Users/Public && /mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe -NoProfile -Command -" ;;
    asus) "$BIN/portatil-nuevo-ctl.sh" sesion "$ps" 90 ;;
    *) echo "Equipo desconocido: $equipo (pc|hp|asus)" >&2; exit 2 ;;
  esac
}

traer_img() {
  case "$equipo" in
    pc)   ssh $PC_SSH "${PC_USER}@${PC_IP}" "type $WIN_IMG" > "$img" ;;
    hp)   ssh $HP_SSH "${PORTATIL_USER}@${PORTATIL_HOST}" "cat /mnt/c/Users/Public/cua-img.png" > "$img" ;;
    asus) "$BIN/portatil-nuevo-ctl.sh" sesion "[Convert]::ToBase64String([IO.File]::ReadAllBytes('$WIN_IMG'))" 60 | tr -d '\r\n' | base64 -d > "$img" ;;
  esac
  [ -s "$img" ] && echo "[imagen guardada en $img]" || echo "[no habia imagen]"
}

salida=$(correr_ps "$(ps_cuerpo "$args")" 2>&1 | tr -d '\r'); rc=$?

# Daemon caido -> lo arranca (tarea de la sesion) y reintenta una vez
if printf '%s' "$salida" | grep -qiE 'not running|no daemon|cannot connect|could not connect|pipe.*not found|No se encuentra'; then
  correr_ps 'schtasks /Run /TN cua-driver-serve | Out-Null; Start-Sleep 5; "relanzado"' >/dev/null 2>&1
  salida=$(correr_ps "$(ps_cuerpo "$args")" 2>&1 | tr -d '\r'); rc=$?
fi
printf '%s\n' "$salida"
[ -n "$img" ] && traer_img
exit $rc
