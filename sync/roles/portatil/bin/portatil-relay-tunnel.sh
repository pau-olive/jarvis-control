#!/usr/bin/env bash
# Tunel inverso PORTATIL -> SERVIDOR.
#
# El portatil (WSL2, detras del NAT de donde este) no es alcanzable desde el
# servidor de casa: la conexion la tiene que abrir siempre este lado. Aqui se
# publica el sshd local (127.0.0.1:2222) en el loopback del servidor como
# 127.0.0.1:2242, de modo que alli `ssh -p 2242 root@127.0.0.1` entra aqui.
#
# Mismo patron que jarvis-pc-relay.service en el servidor: bucle infinito con
# reconexion, keepalives y ExitOnForwardFailure para no dejar tuneles zombis.
# 8/10/2026 (tarde): la WSL del HP va A DEMANDA (apagada si Pau no la usa). 18830 y 18811 ya NO
# salen de aqui: los trae el tunel NATIVO de Windows (\\Jarvis\\TunelCasa, ssh.exe -L) para que la
# ruedita/voz funcionen sin WSL. Si se volvieran a poner aqui, wslrelay ocuparia 127.0.0.1:18830 en
# Windows y TunelCasa (ExitOnForwardFailure) no levantaria. Este tunel (2242) solo sirve la WSL encendida.
set -u
KEY=/root/.ssh/jarvis_tunel
SRV_HOST=servidor.example.com
SRV_PORT=222
SRV_USER="${JS_SRV_USER:-jarvis}"
PUERTO_REMOTO=2242     # puerto en el loopback del SERVIDOR
PUERTO_LOCAL=2222      # sshd del portatil

# Ademas del tunel inverso, se traen HACIA AQUI los cerebros del servidor, para
# no duplicar credenciales: el pool de claves de Gemini (18820) y el proxy de
# Claude Code (18821) viven alli y aqui se ven en el mismo loopback.
PROXY_GEMINI=18820
PROXY_CLAUDE=18821
# Y el puente de VOZ (bridge.py del servidor: STT Groq + agente + TTS Edge).
# Se ata a 0.0.0.0 dentro de la WSL a proposito: asi Windows lo ve tambien en su
# 127.0.0.1:18830 (reenvio de localhost de WSL2) y jarvis_voice.py, que corre en
# Windows porque es quien tiene microfono y altavoz, puede hablar con el.
PUENTE_VOZ=18830
# Y el HUB del movil (18811), que es de donde el chat de la ruedita se baja el
# HILO de la conversacion. Sin esto, en el portatil el chat se quedaba ciego:
# /historial daba error, solo se veian los mensajes sueltos de la sesion y el
# "hola" de Pau aparecia DEBAJO de la respuesta (7/09/2026, lo vio el).
HUB_MOVIL=18811
CDP_HP=19223      # 8/10/2026: CDP del Chrome de Jarvis del HP, publicado en el servidor por \\Jarvis\\TunelCasa (-R 19223). Se trae
                   # aqui a 127.0.0.1:19223 (NO 19222: wslrelay lo ocuparia en Windows y Chrome no podria escuchar) para la replica local.
IA_ASUS=11435      # 8/10/2026: Ollama del ASUS (IA local de respaldo), publicado en el servidor por \Jarvis\TunelCasa

while true; do
  # Si el sshd local se ha caido, el tunel no sirve de nada: lo levantamos.
  ss -ltn 2>/dev/null | grep -q '127.0.0.1:'"$PUERTO_LOCAL" || systemctl start ssh

  ssh -N \
    -i "$KEY" -o IdentitiesOnly=yes -o BatchMode=yes \
    -o ExitOnForwardFailure=yes -o ServerAliveInterval=15 -o ServerAliveCountMax=3 \
    -o ConnectTimeout=15 -o StrictHostKeyChecking=accept-new \
    -R 127.0.0.1:${PUERTO_REMOTO}:127.0.0.1:${PUERTO_LOCAL} \
    -L 127.0.0.1:${PROXY_GEMINI}:127.0.0.1:${PROXY_GEMINI} \
    -L 127.0.0.1:${PROXY_CLAUDE}:127.0.0.1:${PROXY_CLAUDE} \
    -L 127.0.0.1:${IA_ASUS}:127.0.0.1:${IA_ASUS} \
    -L 127.0.0.1:${CDP_HP}:127.0.0.1:${CDP_HP} \
    -p "$SRV_PORT" "${SRV_USER}@${SRV_HOST}"
  echo "[$(date '+%F %T')] tunel caido, reintento en 15s" >&2
  sleep 15
done
