#!/usr/bin/env bash
# Pone las pantallas del PC como deben estar, despues de que Sunshine las mueva.
#
# 15/09/2026. Pau: "siempre se me cambia la resolucion". Culpable: Sunshine.
# Al conectar el movil/portatil por Moonlight crea una pantalla virtual, la
# pone de PRIMARIA y adopta la resolucion del cliente; al desconectar la quita
# pero NO devuelve los monitores a su sitio (su propio log: "removal WITHOUT
# DISPLAY RESTORE", "database_restore_applied=false"). Pau quiere que siga
# haciendolo -le va mejor para jugar-, asi que esto no toca Sunshine: solo
# recoloca las pantallas cuando termina.
#
# Uso:
#   pantallas-pc.sh ver                  -> como estan ahora (incluidas las apagadas)
#   pantallas-pc.sh guardar [nombre]     -> guarda el estado actual como perfil
#                                           (hazlo con las pantallas BIEN puestas)
#   pantallas-pc.sh restaurar [nombre]   -> vuelve a ese perfil
#   pantallas-pc.sh extender             -> reactiva las pantallas que Windows dejo fuera
#   pantallas-pc.sh perfiles             -> perfiles guardados
#   pantallas-pc.sh spacedesk [x y]      -> coloca la pantalla que trae el portatil
#                                           ASUS (spacedesk) y la fija en el perfil
#                                           bueno. Por defecto (-1920,1080): debajo
#                                           del Samsung. Ver bin/asus-monitor.sh.
# Sin nombre, el perfil es "bueno".
set -euo pipefail
source ${JC_HOME:-$HOME/jarvis-control}/config.env

MUX=$HOME/.ssh/jarvis-mux
mkdir -p "$MUX" 2>/dev/null; chmod 700 "$MUX" 2>/dev/null
SSH_OPTS="-i $HOME/.ssh/jarvis_pc -o IdentitiesOnly=yes -o ConnectTimeout=8 -o StrictHostKeyChecking=accept-new -o BatchMode=yes -p $PC_SSH_PORT -o ControlMaster=auto -o ControlPath=$MUX/%r@%h:%p -o ControlPersist=300"
TARGET="${PC_USER}@${PC_IP}"

ORDEN="${1:-ver}"
# "spacedesk" lleva dos numeros (x y), el resto como mucho un nombre de perfil.
ARG="${2:-}"
[ -n "${3:-}" ] && ARG="$ARG ${3}"
case "$ORDEN" in
  ver|guardar|restaurar|perfiles|extender|encender|encender-crudo|caminos|detalle|spacedesk) ;;
  *) echo "Uso: pantallas-pc.sh ver|guardar [nombre]|restaurar [nombre]|perfiles|spacedesk [x y]" >&2; exit 2 ;;
esac

# El cambio de pantallas TIENE que ir en la sesion de Pau: por SSH se entra en
# la sesion 0, que tiene su propio escritorio de 1024x768, y ahi se cambiaria
# una pantalla fantasma. De eso se encarga la tarea programada Jarvis-Pantallas.
ssh $SSH_OPTS "$TARGET" "powershell -NoProfile -Command \"Remove-Item C:\\Jarvis\\pantallas-out.txt -EA SilentlyContinue; Set-Content -Path C:\\Jarvis\\pantallas-cmd.txt -Value '$ORDEN $ARG'.Trim() -Encoding UTF8 -NoNewline\"" >/dev/null 2>&1 \
  || { echo "ERROR: no he podido dejarle el encargo al PC (¿apagado?)" >&2; exit 1; }

ssh $SSH_OPTS "$TARGET" "schtasks /run /tn Jarvis-Pantallas" >/dev/null 2>&1 \
  || { echo "ERROR: el PC no ha aceptado la orden (¿falta la tarea Jarvis-Pantallas?)" >&2; exit 1; }

RES=""
for _ in $(seq 1 25); do
  sleep 1
  RES=$(ssh $SSH_OPTS "$TARGET" "type C:\\Jarvis\\pantallas-out.txt" 2>/dev/null | tr -d "\r\357\273\277") || RES=""
  [ -n "$RES" ] && break
done
[ -n "$RES" ] || { echo "ERROR: el PC no ha contestado (¿sesion cerrada?)" >&2; exit 1; }
echo "$RES"
case "$RES" in *ERROR*) exit 1 ;; esac
