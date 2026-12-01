#!/usr/bin/env bash
[ -f "${JC_HOME:-$HOME/jarvis-control}/config.env" ] && . "${JC_HOME:-$HOME/jarvis-control}/config.env"
# Jarvis MIRA la pantalla de Pau y describe lo que ve.
#
#   ver-pantalla.sh                              -> describe la pantalla
#   ver-pantalla.sh "¿el video esta en pausa?"   -> responde a esa pregunta
#
# Captura, la reduce (los modelos no necesitan 6400 px y asi viaja rapido, que
# el scp corta a 200 KB) y se la pasa a un modelo con vision. Sirve para que
# Jarvis no vaya a ciegas: puede ver si algo se abrio, si un video esta parado
# o que pone en un aviso de error.
set -euo pipefail
JC=${JC_HOME:-$HOME/jarvis-control}
PREGUNTA="${1:-Describe en pocas frases lo que se ve en esta pantalla: que programas hay abiertos, que esta haciendo el usuario y cualquier cosa llamativa.}"
MAX_ANCHO="${MAX_ANCHO:-1400}"
source "$JC/secrets.env"
TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT

"$JC/bin/pc-ctl.sh" exec "schtasks /run /tn Jarvis-Screenshot | Out-Null
  do { Start-Sleep -Seconds 2; \$a=(Get-Item C:\\Jarvis\\last-screenshot.png).Length
       Start-Sleep -Seconds 2; \$b=(Get-Item C:\\Jarvis\\last-screenshot.png).Length } while (\$a -ne \$b)
  Add-Type -AssemblyName System.Drawing
  \$src=[System.Drawing.Image]::FromFile('C:\\Jarvis\\last-screenshot.png')
  \$ancho=$MAX_ANCHO; \$alto=[int](\$src.Height * \$ancho / \$src.Width)
  \$dst=New-Object System.Drawing.Bitmap(\$ancho,\$alto)
  \$g=[System.Drawing.Graphics]::FromImage(\$dst)
  \$g.InterpolationMode='HighQualityBicubic'
  \$g.DrawImage(\$src,0,0,\$ancho,\$alto)
  \$cod=[System.Drawing.Imaging.ImageCodecInfo]::GetImageEncoders()|Where-Object {\$_.MimeType -eq 'image/jpeg'}
  \$par=New-Object System.Drawing.Imaging.EncoderParameters(1)
  \$par.Param[0]=New-Object System.Drawing.Imaging.EncoderParameter([System.Drawing.Imaging.Encoder]::Quality,70L)
  \$dst.Save('C:\\Jarvis\\vista.jpg',\$cod,\$par); \$g.Dispose();\$dst.Dispose();\$src.Dispose()" >/dev/null 2>&1

scp -i $HOME/.ssh/jarvis_pc -o IdentitiesOnly=yes -o BatchMode=yes \
    "$PC_USER@$PC_IP":C:/Jarvis/vista.jpg "$TMP/vista.jpg" >/dev/null 2>&1 \
  || { echo "No he podido capturar la pantalla." >&2; exit 1; }

python3 - "$TMP/vista.jpg" "$PREGUNTA" "$OPENROUTER_API_KEY" <<'PY'
import base64, json, sys, urllib.request, urllib.error
ruta, pregunta, clave = sys.argv[1], sys.argv[2], sys.argv[3]
img = base64.b64encode(open(ruta, "rb").read()).decode()
cuerpo = {"model": "minimax/minimax-m3:free",
          "messages": [{"role": "user", "content": [
              {"type": "text", "text": pregunta},
              {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{img}"}}]}],
          "max_tokens": 700}
req = urllib.request.Request("https://openrouter.ai/api/v1/chat/completions",
                             data=json.dumps(cuerpo).encode(),
                             headers={"Content-Type": "application/json",
                                      "Authorization": "Bearer " + clave,
                                      "User-Agent": "jarvis-vision/1.0"})
try:
    d = json.loads(urllib.request.urlopen(req, timeout=180).read().decode())
except urllib.error.HTTPError as e:
    print("No he podido mirar la pantalla:", e.read().decode()[:200], file=sys.stderr)
    sys.exit(1)
m = (d.get("choices") or [{}])[0].get("message", {}) or {}
print((m.get("content") or m.get("reasoning") or "(sin respuesta)").strip())
PY
