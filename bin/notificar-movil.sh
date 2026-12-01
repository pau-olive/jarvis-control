#!/usr/bin/env bash
# Manda un AVISO PUSH al movil de Pau (Android) por ntfy.
#
#   notificar-movil.sh '<texto>' ['<titulo>'] ['<url a abrir al tocarlo>'] [prioridad] ['<botones>']
#
# prioridad: min|low|default|high|urgent  (urgent salta aunque el movil este en
# silencio/No molestar, uselo solo para cosas de verdad urgentes).
#
# BOTONES (el 5o argumento): lo que sale debajo del aviso para que Pau haga algo
# de un toque en vez de tener que abrir Telegram y escribir. Formato de ntfy,
# hasta tres, separados por punto y coma:
#
#     'view, Abrir el panel, http://127.0.0.1:18789'
#     'view, Ver la subasta, https://...; view, Abrir Jarvis, http://127.0.0.1:18789'
#
# Si no se pasa ninguno, se pone SIEMPRE uno: "Abrir Jarvis", que le lleva al
# panel del gateway por Tailscale (por eso hace falta que el movil tenga
# Tailscale encendido; si no, el boton simplemente no abrira nada).
#
# NO se ponen botones de tipo "http" (los que ejecutan algo con un toque): eso
# exigiria un endpoint publico que aceptase ordenes, y quien conozca el tema de
# ntfy podria pulsarlo. Para dar ordenes esta Telegram, que es el canal privado.
#
# Va por ntfy.sh (servidor publico, gratis, sin cuenta). El "tema" es una cadena
# larga y aleatoria que hace de contrasena: quien la sepa puede leer y escribir,
# asi que NO mandes por aqui contrasenas, tokens ni datos personales; para eso,
# Telegram.
#
# El movil solo recibe si Pau ha hecho los pasos de MOVIL.md (app ntfy + tema
# suscrito). Publicar SIEMPRE funciona: que llegue depende de eso.
set -euo pipefail
source ${JC_HOME:-$HOME/jarvis-control}/config.env
: "${NTFY_URL:?Falta NTFY_URL en config.env}"

TEXTO="${1:?Falta el texto del aviso}"
TITULO="${2:-Jarvis}"
CLICK="${3:-}"
PRIO="${4:-default}"
BOTONES="${5:-view, Abrir Jarvis, ${JARVIS_PANEL_URL:-http://127.0.0.1:18789}, clear=true}"

RESP=$(curl -sS -m 20 \
  -H "Title: $TITULO" \
  -H "Priority: $PRIO" \
  -H "Tags: robot" \
  ${BOTONES:+-H "Actions: $BOTONES"} \
  ${CLICK:+-H "Click: $CLICK"} \
  -d "$TEXTO" "$NTFY_URL") || { echo "ERROR: no he podido publicar el aviso" >&2; exit 1; }

if printf '%s' "$RESP" | grep -q '"id"'; then
  echo "aviso enviado al movil de Pau"
else
  echo "ERROR de ntfy: $RESP" >&2; exit 1
fi
