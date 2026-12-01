#!/usr/bin/env bash
# Envía un mensaje por el bot de Telegram de Jarvis (token en openclaw.json).
# Uso: notify.sh "texto del mensaje"
# 27/10/2026: si Telegram rechazaba el HTML (p.ej. "De: Nombre <correo@x.com>" o
# "Cloud & AI"), el aviso se perdía en silencio (HTTP 400 y exit 0). Ahora:
#   1) se intenta tal cual con parse_mode=HTML;
#   2) si da 400, se reintenta escapando & < > pero respetando <b><i><u><s><code><pre>;
#   3) si aún falla, se manda en texto plano sin parse_mode.
# Imprime el código HTTP final y sale con 1 si no se pudo entregar.
# Backup de la versión anterior: notify.sh.bak-20261027-html
set -euo pipefail
source ${JC_HOME:-$HOME/jarvis-control}/config.env

MSG="${1:?Falta el texto del mensaje}"

TOKEN=$(python3 -c "
import json,sys
try:
    print(json.load(open('$OPENCLAW_CONFIG'))['channels']['telegram']['botToken'])
except Exception:
    sys.exit(1)
")

if [ -z "$TOKEN" ]; then
  echo "ERROR: no se pudo leer el token de Telegram de $OPENCLAW_CONFIG" >&2
  exit 1
fi

RESP=$(mktemp)
trap 'rm -f "$RESP"' EXIT

enviar() {  # $1 = texto, $2 = parse_mode ("" = sin formato)
  local args=(-s --max-time 15 -X POST "https://api.telegram.org/bot${TOKEN}/sendMessage"
              -d "chat_id=${TELEGRAM_CHAT_ID}" --data-urlencode "text=$1" -o "$RESP" -w "%{http_code}")
  if [ -n "$2" ]; then args+=(-d "parse_mode=$2"); fi
  curl "${args[@]}" || echo 000
}

CODE=$(enviar "$MSG" HTML)
if [ "$CODE" = "400" ]; then
  echo "notify.sh: HTML rechazado ($(head -c 200 "$RESP")); reintento escapado" >&2
  SEGURO=$(MSG="$MSG" python3 - <<'PY'
import os, re, html
t = html.escape(os.environ["MSG"], quote=False)
t = re.sub(r"&lt;(/?)(b|i|u|s|code|pre)&gt;", r"<\1\2>", t)
print(t, end="")
PY
)
  CODE=$(enviar "$SEGURO" HTML)
  if [ "$CODE" = "400" ]; then
    PLANO=$(MSG="$MSG" python3 - <<'PY'
import os, re
print(re.sub(r"</?(b|i|u|s|code|pre)>", "", os.environ["MSG"]), end="")
PY
)
    CODE=$(enviar "$PLANO" "")
  fi
fi

echo "$CODE"
if [ "$CODE" != "200" ]; then
  echo "notify.sh: Telegram no aceptó el mensaje (HTTP $CODE): $(head -c 300 "$RESP")" >&2
  exit 1
fi
# 15/09/2026: lo que sale por Telegram sale TAMBIEN en el chat de la bolita
# (mismo hilo). Ver bin/espejo-chat.py y historial() en movil-hub.py.
python3 ${JC_HOME:-$HOME/jarvis-control}/bin/espejo-chat.py "$MSG" --via notify >/dev/null 2>&1 || true
