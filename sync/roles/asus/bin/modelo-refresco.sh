#!/usr/bin/env bash
# (Copia del ASUS: llave propia, la de /etc/jarvis-sync.conf.)
# Mantiene al dia QUE MODELO esta trabajando, para que la ruedita lo pinte.
#
# El vigia (jarvis-modelo-vigia.service, en el servidor) escribe
# state/modelo-actual.json. Aqui se trae ese dato cada 30 s y se deja en
# C:\Jarvis\voice\modelo.json, que es lo que lee hud.py. Asi el nombre del
# modelo esta al dia venga la burbuja de donde venga: del comando `jarvis` o de
# la escucha por voz. Si el servidor no contesta, se deja lo ultimo que hubiera.
set -u
SRV="${JS_SRV_USER:-jarvis}@${JS_SRV_HOST:-servidor.example.com}"
[ -r /etc/jarvis-sync.conf ] && . /etc/jarvis-sync.conf
KEY="${JS_SRV_KEY:-/root/.ssh/jarvis_tunel_asus}"
DEST=/mnt/c/Jarvis/voice/modelo.json
SSH_OPTS="-p 222 -i $KEY -o IdentitiesOnly=yes -o BatchMode=yes -o ConnectTimeout=10 \
 -o StrictHostKeyChecking=accept-new -o ControlMaster=auto \
 -o ControlPath=/run/jarvis-modelo-%r@%h:%p -o ControlPersist=300"

while true; do
  json=$(ssh $SSH_OPTS "$SRV" 'cat ~/jarvis-control/state/modelo-actual.json' 2>/dev/null)
  if [ -n "$json" ]; then
    printf '%s' "$json" | python3 -c '
import json, sys
d = json.load(sys.stdin)
# hud.py solo necesita estas dos claves; se escriben en su carpeta de Windows.
salida = {"modelo": d.get("modelo", ""), "es_primario": bool(d.get("es_primario", True))}
open("/mnt/c/Jarvis/voice/modelo.json", "w", encoding="utf-8").write(json.dumps(salida, ensure_ascii=False))
' 2>/dev/null
  fi
  sleep 30
done
