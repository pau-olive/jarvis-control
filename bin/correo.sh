#!/bin/bash
# correo.sh - El correo de Pau, por la via buena (API de Gmail), no mirando la
# pantalla del navegador.
#
# POR QUE EXISTE (13/09/2026). Las dos cuentas ya estaban dadas de alta en `gog`
# desde febrero, y aun asi Jarvis "no leia el correo". El motivo no era el
# permiso: `gog` guarda los tokens en un llavero cifrado y, sin la contrasena en
# el entorno, contesta:
#     "no TTY available for keyring file backend password prompt"
# Jarvis corre sin terminal, asi que SIEMPRE fallaba. Aqui se carga la contrasena
# de ~/.config/gogcli/env antes de llamar a gog, y ya funciona desde cualquier
# sitio (agente, cron, systemd).
#
# Cuentas: alias cortos para no escribir el correo entero. Se definen en
# config.env, por ejemplo:
#   CORREO_CUENTAS="pau=yo@example.com cole=yo@instituto.example.org"
# La primera es la de por defecto.
#
# Uso:
#   correo.sh buzon [alias] [n]         ultimos n del INBOX (por defecto 10)
#   correo.sh nuevos [alias] [n]        solo los NO leidos
#   correo.sh busca [alias] "<consulta>"   consulta en sintaxis de Gmail
#   correo.sh lee [alias] <id>          el mensaje entero
#   correo.sh todas [n]                   los no leidos de TODAS las cuentas
#   correo.sh cuentas                     que cuentas estan vinculadas y desde cuando
#   correo.sh envia [cuenta] --to X --subject Y --body-file Z   ENVIA (lo de gog gmail send)
#   correo.sh gog [alias] <...>         lo que sea, tal cual, contra gog
#
# Si una cuenta deja de responder ("token expired/revoked"), se vuelve a
# vincular con:  bin/vincular-correo.sh <correo>
set -u
ENV_GOG=$HOME/.config/gogcli/env
GOG=$HOME/.local/bin/gog

[ -r "$ENV_GOG" ] || { echo "no encuentro $ENV_GOG (la contrasena del llavero de gog)" >&2; exit 1; }
# TRAMPA (13/09/2026, costo un rato): el fichero pone
#     export GOG_KEYRING_PASSWORD='xxx'
# y la contrasena de verdad del llavero INCLUYE las comillas simples. Si se hace
# `source` del fichero, bash se las come y la contrasena que llega a gog es otra:
# los tokens dejan de descifrarse con "aes.KeyUnwrap(): integrity check failed",
# que parece corrupcion pero es solo contrasena equivocada. Por eso se coge el
# texto EN CRUDO detras del '=' y no se sourcea nada.
GOG_KEYRING_PASSWORD=$(sed -n 's/^export GOG_KEYRING_PASSWORD=//p' "$ENV_GOG" | head -1)
export GOG_KEYRING_PASSWORD
[ -n "$GOG_KEYRING_PASSWORD" ] || { echo "no he podido leer la contrasena del llavero de gog" >&2; exit 1; }

[ -f "${JC_HOME:-$HOME/jarvis-control}/config.env" ] && . "${JC_HOME:-$HOME/jarvis-control}/config.env"
read -r -a PARES <<< "${CORREO_CUENTAS:-}"
[ ${#PARES[@]} -gt 0 ] || { echo "define CORREO_CUENTAS en config.env (alias=correo ...)" >&2; exit 1; }
TODAS=(); for par in "${PARES[@]}"; do TODAS+=("${par#*=}"); done
DEFECTO="${TODAS[0]}"

cuenta_de() {
  local a="${1:-}" par
  [ -z "$a" ] && { echo "$DEFECTO"; return; }
  for par in "${PARES[@]}"; do [ "${par%%=*}" = "$a" ] && { echo "${par#*=}"; return; }; done
  case "$a" in *@*) echo "$a" ;; *) echo "" ;; esac
}

CMD="${1:-buzon}"; shift || true
# el primer argumento puede ser la cuenta (o no): si lo es, se consume
CUENTA=$(cuenta_de "${1:-}")
if [ -n "$CUENTA" ] && [ $# -gt 0 ]; then shift; else CUENTA="$DEFECTO"; fi

case "$CMD" in
  buzon)   "$GOG" -a "$CUENTA" gmail search "in:inbox" --max "${1:-10}" ;;
  nuevos)  "$GOG" -a "$CUENTA" gmail search "in:inbox is:unread" --max "${1:-10}" ;;
  busca)   "$GOG" -a "$CUENTA" gmail search "${1:?falta la consulta, p.ej: from:banco}" --max "${2:-10}" ;;
  lee)     "$GOG" -a "$CUENTA" gmail get "${1:?falta el id del mensaje}" ;;
  todas)
    for c in "${TODAS[@]}"; do
      echo "=== $c"
      "$GOG" -a "$c" gmail search "in:inbox is:unread" --max "${1:-5}" 2>&1 | grep -v '^# Next page' | head -$(( ${1:-5} + 1 ))
      echo
    done ;;
  cuentas) "$GOG" auth list ;;
  envia)   [ $# -gt 0 ] || { echo 'uso: correo.sh envia [cuenta] --to X --subject Y --body-file Z (o --body)' >&2; exit 2; }
           "$GOG" -a "$CUENTA" gmail send "$@" ;;
  gog)     "$GOG" -a "$CUENTA" "$@" ;;
  *)       sed -n '2,27p' "$0" | sed 's/^# \{0,1\}//' ;;
esac
