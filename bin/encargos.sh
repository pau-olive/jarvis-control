#!/usr/bin/env bash
# Encargos de Pau con ESTADO. Para que ninguna tarea se pierda en silencio.
#
# El problema que resuelve: Jarvis cogia un encargo, algo fallaba a mitad y no
# quedaba rastro. Pau no podia preguntar "¿en que estas?" y a Jarvis se le
# olvidaba. Aqui cada encargo queda escrito con su estado y su evidencia.
#
# Estados:  en-curso | hecho | imposible
#
# Uso:
#   encargos.sh nuevo '<lo que ha pedido Pau>'        -> devuelve el ID (usalo despues)
#   encargos.sh paso <id> '<lo que acabas de hacer>'  -> deja constancia de un paso
#   encargos.sh fallo <id> '<lo que NO funciono y por que>' -> callejon sin salida
#   encargos.sh hecho <id> '<COMO lo has comprobado>' -> exige la prueba objetiva
#   encargos.sh imposible <id> '<por que + hasta donde llegaste>'
#   encargos.sh abiertos                              -> lo que sigue en curso
#   encargos.sh lista [n]                             -> los ultimos n (por defecto 15)
#   encargos.sh ver <id>                              -> el historial de uno
#   encargos.sh olvidados [minutos]                   -> en curso desde hace demasiado
#
# El fichero es texto plano (JSON por lineas), asi que se puede leer con grep.
set -uo pipefail
JC=${JC_HOME:-$HOME/jarvis-control}
DIR="$JC/state"; F="$DIR/encargos.jsonl"
mkdir -p "$DIR"; touch "$F"

ahora() { date '+%Y-%m-%d %H:%M:%S'; }

apunta() { # apunta <id> <evento> <estado> <texto>
  python3 - "$F" "$1" "$2" "$3" "$4" "$(ahora)" <<'PY'
import json,sys
f,i,ev,est,txt,ts = sys.argv[1:7]
with open(f,"a",encoding="utf-8") as fh:
    fh.write(json.dumps({"id":i,"ts":ts,"evento":ev,"estado":est,"texto":txt},ensure_ascii=False)+"\n")
PY
}

estado_de() { # ultimo estado conocido de un id
  python3 - "$F" "$1" <<'PY'
import json,sys
f,i=sys.argv[1],sys.argv[2]; est=""
for l in open(f,encoding="utf-8"):
    try: d=json.loads(l)
    except: continue
    if d.get("id")==i and d.get("estado"): est=d["estado"]
print(est)
PY
}

case "${1:-abiertos}" in
  nuevo)
    TXT="${2:?Falta el encargo}"
    # Dos encargos en el mismo segundo compartian ID y se pisaban: sufijo corto.
    ID="e$(date +%y%m%d-%H%M%S)-$(tr -dc a-z0-9 </dev/urandom | head -c3)"
    apunta "$ID" abierto en-curso "$TXT"
    echo "$ID"
    ;;

  paso)
    ID="${2:?Falta el id}"; TXT="${3:?Falta lo que has hecho}"
    grep -q "\"$ID\"" "$F" || { echo "ERROR: no existe el encargo $ID" >&2; exit 1; }
    apunta "$ID" paso "" "$TXT"; echo "apuntado en $ID"
    ;;

  fallo)
    # Un callejon sin salida a mitad de tarea. Se apunta para que la receta final
    # lo recoja y no se vuelva a probar la proxima vez.
    ID="${2:?Falta el id}"; TXT="${3:?Falta que ha fallado y por que}"
    grep -q "\"$ID\"" "$F" || { echo "ERROR: no existe el encargo $ID" >&2; exit 1; }
    apunta "$ID" fallo "" "$TXT"; echo "callejon apuntado en $ID"
    ;;

  hecho)
    # A proposito exige la prueba: "hecho" sin decir COMO se ha comprobado es
    # justo la mentira que queremos evitar.
    ID="${2:?Falta el id}"; PRUEBA="${3:?Falta la comprobacion objetiva: di COMO lo has verificado}"
    grep -q "\"$ID\"" "$F" || { echo "ERROR: no existe el encargo $ID" >&2; exit 1; }
    apunta "$ID" hecho hecho "$PRUEBA"
    # receta guardada sola: el camino que ha funcionado queda aprendido, con los
    # pasos que se dieron y lo que fallo por el camino (si se apunto alguno).
    ENC=$(python3 - "$F" "$ID" <<'PY'
import json,sys
f,i=sys.argv[1],sys.argv[2]
for l in open(f,encoding="utf-8"):
    try: d=json.loads(l)
    except: continue
    if d.get("id")==i and d.get("evento")=="abierto": print(d["texto"]); break
PY
)
    PASOS=$(python3 - "$F" "$ID" <<'PY'
import json,sys
f,i=sys.argv[1],sys.argv[2]; p=[]
for l in open(f,encoding="utf-8"):
    try: d=json.loads(l)
    except: continue
    if d.get("id")==i and d.get("evento")=="paso": p.append(d["texto"])
print(" ; ".join(p))
PY
)
    FALLOS=$(python3 - "$F" "$ID" <<'PY'
import json,sys
f,i=sys.argv[1],sys.argv[2]; p=[]
for l in open(f,encoding="utf-8"):
    try: d=json.loads(l)
    except: continue
    if d.get("id")==i and d.get("evento")=="fallo": p.append(d["texto"])
print(" ; ".join(p))
PY
)
    [ -n "$ENC" ] && "$(dirname "$0")/recetas.sh" guarda "$ENC" "${PASOS:-$PRUEBA} | comprobado asi: $PRUEBA" "$FALLOS" >/dev/null 2>&1
    echo "$ID marcado HECHO (prueba: $PRUEBA)"
    ;;

  imposible)
    ID="${2:?Falta el id}"; POR="${3:?Falta explicar por que y hasta donde llegaste}"
    grep -q "\"$ID\"" "$F" || { echo "ERROR: no existe el encargo $ID" >&2; exit 1; }
    apunta "$ID" imposible imposible "$POR"
    # Lo que NO se pudo tambien se aprende: asi no se vuelve al mismo callejon.
    ENC=$(python3 - "$F" "$ID" <<'PY'
import json,sys
f,i=sys.argv[1],sys.argv[2]
for l in open(f,encoding="utf-8"):
    try: d=json.loads(l)
    except: continue
    if d.get("id")==i and d.get("evento")=="abierto": print(d["texto"]); break
PY
)
    [ -n "$ENC" ] && "$(dirname "$0")/recetas.sh" guarda "$ENC" "" "$POR" >/dev/null 2>&1
    echo "$ID marcado IMPOSIBLE ($POR)"
    ;;

  abiertos|olvidados|lista|ver)
    python3 - "$F" "$1" "${2:-}" <<'PY'
import json,sys,datetime
f,acc,arg = sys.argv[1],sys.argv[2],sys.argv[3]
enc={}
for l in open(f,encoding="utf-8"):
    try: d=json.loads(l)
    except: continue
    i=d["id"]
    e=enc.setdefault(i,{"id":i,"abierto":d["ts"],"texto":"","estado":"en-curso","pasos":[],"ult":d["ts"]})
    if d["evento"]=="abierto": e["texto"]=d["texto"]
    if d.get("estado"): e["estado"]=d["estado"]
    e["ult"]=d["ts"]
    e["pasos"].append((d["ts"],d["evento"],d["texto"]))
orden=sorted(enc.values(), key=lambda x: x["abierto"])
if acc=="ver":
    e=enc.get(arg)
    if not e: print("no existe:",arg); sys.exit(1)
    print(f"{e['id']}  [{e['estado']}]  {e['texto']}")
    for ts,ev,tx in e["pasos"]: print(f"   {ts}  {ev:10s} {tx}")
elif acc=="lista":
    n=int(arg) if arg.isdigit() else 15
    for e in orden[-n:]:
        print(f"{e['id']}  [{e['estado']:9s}] {e['texto'][:80]}")
else:
    lim=int(arg) if arg.isdigit() else 60
    ahora=datetime.datetime.now()
    hay=False
    for e in orden:
        if e["estado"]!="en-curso": continue
        t=datetime.datetime.strptime(e["abierto"],"%Y-%m-%d %H:%M:%S")
        mins=int((ahora-t).total_seconds()//60)
        if acc=="olvidados" and mins<lim: continue
        hay=True
        print(f"{e['id']}  hace {mins} min  {e['texto'][:80]}")
        if e["pasos"][-1][1]=="paso": print(f"     ultimo paso: {e['pasos'][-1][2][:80]}")
    if not hay: print("nada en curso" if acc=="abiertos" else f"nada olvidado (mas de {lim} min)")
PY
    ;;

  *) sed -n '2,25p' "$0" >&2; exit 64 ;;
esac
