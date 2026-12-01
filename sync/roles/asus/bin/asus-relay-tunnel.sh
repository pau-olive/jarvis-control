#!/usr/bin/env bash
# Tunel inverso ASUS -> SERVIDOR (8/10/2026). Hermano de portatil-relay-tunnel.sh
# (el del HP), con la identidad PROPIA del ASUS:
#   - publica el sshd de esta WSL (127.0.0.1:2222) en 127.0.0.1:2243 del servidor
#     (el HP usa 2242; el Windows del ASUS, 2244);
#   - entra con su propia llave (JS_SRV_KEY de /etc/jarvis-sync.conf, por defecto
#     /root/.ssh/jarvis_tunel_asus), autorizada en el servidor con
#     permitlisten="127.0.0.1:2243": no puede quitarle el puerto a nadie.
# De vuelta se trae lo mismo que el HP: cerebros 18820/18821, puente de voz 18830
# y hub del movil 18811 (estos dos atados a 0.0.0.0 para que Windows los vea).
# 8/10/2026 (tarde): la WSL del ASUS va APAGADA por defecto. 18830 y 18811 ya NO salen de
# aqui: los trae el tunel NATIVO de Windows (\\Jarvis\\TunelCasa, ssh.exe -L) para que la
# ruedita/voz funcionen sin WSL. Si se volvieran a poner aqui, wslrelay ocuparia
# 127.0.0.1:18830 en Windows y TunelCasa (ExitOnForwardFailure) dejaria de levantar el 2244.
set -u
[ -r /etc/jarvis-sync.conf ] && . /etc/jarvis-sync.conf
KEY="${JS_SRV_KEY:-/root/.ssh/jarvis_tunel_asus}"
SRV_HOST="${JS_SRV_HOST:-servidor.example.com}"
SRV_PORT="${JS_SRV_PORT:-222}"
SRV_USER="${JS_SRV_USER:-jarvis}"
PUERTO_REMOTO=2243
PUERTO_LOCAL=2222
PROXY_GEMINI=18820
PROXY_CLAUDE=18821
PUENTE_VOZ=18830
HUB_MOVIL=18811
IA_ASUS=11435      # 8/10/2026: Ollama del ASUS (IA local de respaldo), publicado en el servidor por \Jarvis\TunelCasa

while true; do
  ss -ltn 2>/dev/null | grep -q '127.0.0.1:'"$PUERTO_LOCAL" || systemctl start ssh
  ssh -N \
    -i "$KEY" -o IdentitiesOnly=yes -o BatchMode=yes \
    -o ExitOnForwardFailure=yes -o ServerAliveInterval=15 -o ServerAliveCountMax=3 \
    -o ConnectTimeout=15 -o StrictHostKeyChecking=accept-new \
    -R 127.0.0.1:${PUERTO_REMOTO}:127.0.0.1:${PUERTO_LOCAL} \
    -L 127.0.0.1:${PROXY_GEMINI}:127.0.0.1:${PROXY_GEMINI} \
    -L 127.0.0.1:${PROXY_CLAUDE}:127.0.0.1:${PROXY_CLAUDE} \
    -L 127.0.0.1:${IA_ASUS}:127.0.0.1:${IA_ASUS} \
    -p "$SRV_PORT" "${SRV_USER}@${SRV_HOST}"
  echo "[$(date '+%F %T')] tunel caido, reintento en 15s" >&2
  sleep 15
done
