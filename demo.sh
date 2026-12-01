#!/usr/bin/env bash
# demo.sh - Recorrido por las piezas de jarvis-control que funcionan sin hardware,
# sin claves y sin red. Usa una copia temporal como JC_HOME: no toca nada tuyo.
#
#   ./demo.sh            -> todas las demos
#   ./demo.sh router     -> solo una: router | peticiones | secretos | wake | hub
set -uo pipefail
RAIZ="$(cd "$(dirname "$0")" && pwd)"
PY="${PYTHON:-python3}"
TMP="$(mktemp -d)"
HUB_PID=""
trap '[ -n "$HUB_PID" ] && kill "$HUB_PID" 2>/dev/null; rm -rf "$TMP"' EXIT
cp "$RAIZ/config.env.example" "$TMP/config.env"
mkdir -p "$TMP/logs" "$TMP/state"
export JC_HOME="$TMP"

titulo() { printf '\n\033[1;36m== %s\033[0m\n' "$*"; }
cmd()    { printf '\033[2m$ %s\033[0m\n' "$*"; }

demo_router() {
  titulo "1. Router multi-modelo con relevo (ai/router.py, JARVIS_DEMO=1)"
  echo "Proveedores simulados: groq y codex 'sin cuota', el resto responde."
  cmd "JARVIS_DEMO=1 ai/router.py --status"
  JARVIS_DEMO=1 "$PY" "$RAIZ/ai/router.py" --status
  cmd "JARVIS_DEMO=1 ai/router.py --json \"hola\""
  JARVIS_DEMO=1 "$PY" "$RAIZ/ai/router.py" --json "hola"
  cmd "JARVIS_DEMO=1 JARVIS_DEMO_FALLAN=codex,gemini,groq,openrouter,nvidia ai/router.py \"hola\""
  JARVIS_DEMO=1 JARVIS_DEMO_FALLAN=codex,gemini,groq,openrouter,nvidia "$PY" "$RAIZ/ai/router.py" "hola" || echo "(salida $?: todos caidos, error controlado)"
}

demo_peticiones() {
  titulo "2. Router de peticiones: quien atiende cada mensaje (bin/router-peticion.py)"
  echo "Capa lexica sin modelo; Ollama apunta a un puerto cerrado para demostrar que degrada sin romper."
  for t in "sube el volumen" "apaga el PC" "para la música" "resúmeme los correos nuevos de hoy"; do
    cmd "bin/router-peticion.py \"$t\""
    ROUTER_OLLAMA="http://127.0.0.1:9/api/chat" ROUTER_ESTADO="$TMP" \
      "$PY" "$RAIZ/bin/router-peticion.py" "$t" | "$PY" -c 'import json,sys; d=json.load(sys.stdin); print("  clase=%-8s comando=%s" % (d["clase"], d.get("comando")))'
  done
}

demo_secretos() {
  titulo "3. El RAG nunca indexa secretos (rag/rag.py redact)"
  local txt="token del bot 123456789:AA$(printf 'd%.0s' $(seq 33)) y password=hunter2xyz; el PC va por Wake-on-LAN"
  cmd "echo '<texto con un token y una contrasena>' | rag/rag.py redact"
  printf '%s\n' "$txt" | "$PY" "$RAIZ/rag/rag.py" redact
}

demo_wake() {
  titulo "4. Encendido seguro del PC (bin/wake-pc.sh --simulacro)"
  echo "Simula que ninguna senal responde: manda WoL (simulado), espera y solo entonces 'pulsaria' la placa Tuya."
  cmd "WAKE_SIM_APAGADAS=todas WOL_ESPERA=2 bin/wake-pc.sh --simulacro"
  WAKE_SIM_APAGADAS=todas WOL_ESPERA=2 WAKE_PING_IP=192.0.2.254 bash "$RAIZ/bin/wake-pc.sh" --simulacro 2>&1 | sed 's/^\[[0-9: -]*\] //'
}

demo_hub() {
  titulo "5. Hub del movil (movil-hub/movil-hub.py): HTTP + WebSocket solo con stdlib"
  echo "token-demo" > "$TMP/state/voice-token"
  local puerto; puerto=$("$PY" -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])')
  MOVIL_HUB_PORT=$puerto "$PY" "$RAIZ/movil-hub/movil-hub.py" >/dev/null 2>&1 & HUB_PID=$!
  for _ in $(seq 50); do curl -s "http://127.0.0.1:$puerto/health" >/dev/null && break; sleep 0.1; done
  cmd "curl /health";                 curl -s "http://127.0.0.1:$puerto/health"; echo
  cmd "curl /devices (con token)";    curl -s -H "Authorization: Bearer $(cat "$TMP/state/voice-token")" "http://127.0.0.1:$puerto/devices" \
    | "$PY" -c 'import json,sys; [print("  %-9s %-14s %-32s %s" % (d["id"], d["nombre"], d["meta"], "online" if d["online"] else "offline")) for d in json.load(sys.stdin)["dispositivos"]]' 
  echo "(desde localhost no pide token; desde fuera exige 'Authorization: Bearer', lo cubren los tests)"
  kill "$HUB_PID" 2>/dev/null; wait "$HUB_PID" 2>/dev/null; HUB_PID=""
}

case "${1:-todo}" in
  router) demo_router ;; peticiones) demo_peticiones ;; secretos) demo_secretos ;;
  wake) demo_wake ;; hub) demo_hub ;;
  todo) demo_router; demo_peticiones; demo_secretos; demo_wake; demo_hub ;;
  *) echo "uso: $0 [router|peticiones|secretos|wake|hub]"; exit 2 ;;
esac
