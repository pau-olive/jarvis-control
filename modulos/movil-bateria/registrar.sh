#!/bin/bash
# Registra batería + app en pantalla del móvil cada 30 s (CSV)
OUT=~/movil-bateria/registro.csv
[ -f "$OUT" ] || echo "ts,nivel,cargando,corriente_ma,voltaje_mv,temp_c,pantalla,app" > "$OUT"
FIN=$(( $(date +%s) + ${1:-86400} ))
while [ $(date +%s) -lt $FIN ]; do
  B=$(timeout 20 movil bateria 2>/dev/null); I=$(timeout 20 movil info 2>/dev/null)
  python3 - "$B" "$I" >> "$OUT" <<'PY'
import sys,json,time
try:
  b=json.loads(sys.argv[1]); i=json.loads(sys.argv[2])
  print(f'{int(time.time())},{b["nivel"]},{int(b["cargando"])},{b["corriente_ma"]},{b["voltaje_mv"]},{b["temperatura_c"]},{int(i.get("pantalla_encendida",0))},{i.get("app_en_pantalla","")}')
except Exception as e: pass
PY
  sleep 30
done
