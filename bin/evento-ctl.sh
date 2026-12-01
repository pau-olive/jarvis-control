#!/usr/bin/env bash
# Control de los PC del evento desde el servidor, por sus tuneles inversos.
# Cada PC coge un puerto libre al enrolarse (windows/Enrolar-Evento.ps1) y queda
# apuntado en state/evento-pcs.tsv  (puerto  equipo  usuario  fecha).
#
# Uso:
#   evento-ctl.sh list                         -> lista los PC conectados
#   evento-ctl.sh <equipo|puerto> status
#   evento-ctl.sh <equipo|puerto> whoami
#   evento-ctl.sh <equipo|puerto> exec '<powershell>'
#   evento-ctl.sh <equipo|puerto> run '<ruta.exe>' [args]
#   evento-ctl.sh <equipo|puerto> show '<url|ruta>'
#   evento-ctl.sh <equipo|puerto> shell
# Si solo hay UN PC conectado, puedes omitir <equipo|puerto>.
set -euo pipefail
source ${JC_HOME:-$HOME/jarvis-control}/config.env
REG=${JC_HOME:-$HOME/jarvis-control}/state/evento-pcs.tsv
KEY="${EVENTO_KEY:-$HOME/.ssh/jarvis_pc}"
touch "$REG" 2>/dev/null || true

puerto_vivo() { ss -tlnH "sport = :$1" 2>/dev/null | grep -q 127.0.0.1; }

listar() {
  printf '%-16s %-7s %-14s %-19s %s\n' EQUIPO PUERTO USUARIO VISTO ESTADO
  while IFS=$'\t' read -r port host user fecha; do
    [ -z "$port" ] && continue
    puerto_vivo "$port" && est=online || est=offline
    printf '%-16s %-7s %-14s %-19s %s\n' "$host" "$port" "$user" "$fecha" "$est"
  done < "$REG"
}

# Resuelve <objetivo> (nombre de equipo o puerto) -> PUERTO y USUARIO vivos.
resolver() {
  local obj="${1:-}" linea=""
  if [ -z "$obj" ]; then
    # sin objetivo: si hay exactamente un puerto vivo, usarlo
    local vivos=(); while IFS=$'\t' read -r port host user _; do [ -n "$port" ] && puerto_vivo "$port" && vivos+=("$port|$user"); done < "$REG"
    [ "${#vivos[@]}" -eq 1 ] || { echo "Hay ${#vivos[@]} PC conectados; indica cual: evento-ctl.sh <equipo|puerto> ... (ver 'list')" >&2; return 1; }
    EP="${vivos[0]%%|*}"; EU="${vivos[0]##*|}"; return 0
  fi
  # por puerto exacto
  linea=$(awk -F'\t' -v o="$obj" '$1==o {print; exit}' "$REG")
  # si no, por nombre de equipo (coincidencia)
  [ -z "$linea" ] && linea=$(awk -F'\t' -v o="$obj" 'tolower($2)==tolower(o){print; exit}' "$REG")
  [ -z "$linea" ] && linea=$(awk -F'\t' -v o="$obj" 'tolower($2) ~ tolower(o){print; exit}' "$REG")
  [ -n "$linea" ] || { echo "No encuentro '$obj' en el registro (ver 'list')." >&2; return 1; }
  EP=$(printf '%s' "$linea" | cut -f1); EU=$(printf '%s' "$linea" | cut -f3); return 0
}

ssh_opts() { echo "-i $KEY -o IdentitiesOnly=yes -o ConnectTimeout=8 -o ServerAliveInterval=5 -o ServerAliveCountMax=2 -o StrictHostKeyChecking=accept-new -o BatchMode=yes -p $EP"; }
ps_exec() { local enc; enc=$(printf '$ProgressPreference=%s;%s' "'SilentlyContinue'" "$1" | iconv -f UTF-8 -t UTF-16LE | base64 -w0); ssh $(ssh_opts) "${EU}@127.0.0.1" "powershell -NoProfile -NonInteractive -EncodedCommand $enc"; }

# --- despacho ---
if [ "${1:-}" = "list" ] || [ "${1:-}" = "lista" ]; then listar; exit 0; fi

# ¿el primer argumento es un objetivo (equipo/puerto) o directamente una orden?
CMDS='status whoami exec run show shell'
if printf '%s ' $CMDS | grep -qw "${1:-status}"; then
  OBJ=""; cmd="${1:-status}"; shift || true
else
  OBJ="${1:-}"; cmd="${2:-status}"; shift 2 2>/dev/null || shift $#
fi
resolver "$OBJ" || exit 1

case "$cmd" in
  status)  puerto_vivo "$EP" && { ssh $(ssh_opts) "${EU}@127.0.0.1" exit 2>/dev/null && echo online || echo "offline (tunel sin SSH)"; } || echo offline ;;
  whoami)  ps_exec '"{0}\{1}" -f $env:COMPUTERNAME,$env:USERNAME; if ((([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent())).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {"ADMIN: si"} else {"ADMIN: no"}' ;;
  exec)    [ $# -ge 1 ] || { echo "falta el PowerShell" >&2; exit 2; }; ps_exec "$1" ;;
  run)     [ $# -ge 1 ] || { echo "falta la ruta" >&2; exit 2; }; exe="$1"; shift; ps_exec "Start-Process -FilePath '$exe' $([ $# -gt 0 ] && echo "-ArgumentList '$*'")" ;;
  show)    [ $# -ge 1 ] || { echo "falta url/ruta" >&2; exit 2; }; ps_exec "Start-Process '$1'" ;;
  shell)   exec ssh $(ssh_opts) "${EU}@127.0.0.1" ;;
  *) echo "orden desconocida: $cmd (list|status|whoami|exec|run|show|shell)" >&2; exit 2 ;;
esac
