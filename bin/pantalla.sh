#!/usr/bin/env bash
# ===========================================================================
#  pantalla.sh — Jarvis MIRA la pantalla y ACTUA sobre ella, en el PC de casa
#  o en el portatil.
#
#  *** LA PANTALLA ES EL ULTIMO RECURSO ***
#  Cada captura son ~1.100 tokens de entrada (unos 1.900 con el razonamiento).
#  Por eso `haz` NO empieza mirando: primero intenta resolverlo con un COMANDO
#  exacto y gratis (foco, app, teclas, cierra), usando la lista de ventanas, que
#  no cuesta nada. Solo baja a mirar la pantalla y hacer clics si no hay comando
#  que sirva: una app sin API, un instalador, un dialogo, un lienzo.
#
#  Uso:
#    pantalla.sh [--pc|--portatil] mira ['<pregunta>']
#        Captura y te la describe (o responde a tu pregunta). NO toca nada.
#
#    pantalla.sh [--pc|--portatil] haz '<objetivo>' [--pasos N] [--seco]
#        Fase 1 (gratis): lista de ventanas -> comando exacto -> comprueba con
#        la lista de ventanas y la ventana en primer plano, sin capturar nada.
#        Fase 2 (cara): solo si la 1 no sirve. mira -> clica -> vuelve a mirar,
#        arrastrando lo que ya fallo para NO repetir el mismo plan.
#        --seco dice lo que haria sin tocar nada.
#
#    pantalla.sh [--pc|--portatil] captura [destino.jpg]
#        Solo la captura reducida, sin gastar un token de modelo.
#
#  No duplica nada: la captura, el raton, el teclado, el foco y la lista de
#  ventanas los hacen pc-ctl.sh / portatil-ctl.sh. Aqui esta el ojo y el criterio.
# ===========================================================================
set -uo pipefail
JC=${JC_HOME:-$HOME/jarvis-control}
source "$JC/config.env"

MAQUINA=pc
ANCHO="${PANTALLA_ANCHO:-1280}"
CALIDAD="${PANTALLA_CALIDAD:-70}"
PASOS=4
SECO=0

# Las opciones valen en cualquier sitio, antes o despues del objetivo.
POS=()
while [ $# -gt 0 ]; do
  case "$1" in
    --pc)        MAQUINA=pc; shift ;;
    --portatil)  MAQUINA=portatil; shift ;;
    --pasos)     PASOS="${2:?Falta el numero de pasos}"; shift 2 ;;
    --seco|-n)   SECO=1; shift ;;
    *)           POS+=("$1"); shift ;;
  esac
done
set -- "${POS[@]:-}"

ACCION="${1:-mira}"; shift || true

case "$MAQUINA" in
  pc)       CTL="$JC/bin/pc-ctl.sh";       QUIEN="el PC" ;;
  portatil) CTL="$JC/bin/portatil-ctl.sh"; QUIEN="el portatil" ;;
esac

PRUEBAS="$JC/logs/pruebas"
TMP=$(mktemp -d /tmp/pantalla.XXXXXX); trap 'rm -rf "$TMP"' EXIT

# =========================================================================
#  LO GRATIS: ventanas abiertas y ventana en primer plano
# =========================================================================

# Lista de ventanas en texto plano, una por linea: "proceso — titulo".
ventanas_texto() {
  "$CTL" ventanas 2>/dev/null | python3 -c '
import sys, json
crudo = sys.stdin.buffer.read()
for cod in ("utf-8-sig", "utf-8", "cp850", "latin-1"):
    try:
        txt = crudo.decode(cod); break
    except Exception:
        continue
else:
    txt = ""
txt = txt.strip().lstrip("﻿")
try:
    d = json.loads(txt)
except Exception:
    print(txt[:1500]); raise SystemExit
if isinstance(d, dict): d = [d]
for v in d:
    t = (v.get("MainWindowTitle") or "").strip()
    if t:
        print("%s — %s" % (v.get("ProcessName", "?"), t))
'
}

# Ventana en primer plano: "ClaseDeVentana|Titulo".
# Solo es fiable en el portatil: alli el PowerShell cae en la sesion del
# usuario. En el PC de casa ssh cae en la sesion 0 y contestaria cualquier cosa,
# asi que se devuelve vacio y quien llame lo trata como "no lo se".
FG_FIRMA='[DllImport("user32.dll")] public static extern System.IntPtr GetForegroundWindow(); [DllImport("user32.dll")] public static extern int GetWindowText(System.IntPtr h, System.Text.StringBuilder s, int m); [DllImport("user32.dll")] public static extern int GetClassName(System.IntPtr h, System.Text.StringBuilder s, int m);'
primerplano() {
  [ "$MAQUINA" = portatil ] || return 0
  local ps="Add-Type -Name FG -Namespace P -MemberDefinition '$FG_FIRMA' -EA SilentlyContinue; \$h=[P.FG]::GetForegroundWindow(); \$t=New-Object System.Text.StringBuilder 512; [P.FG]::GetWindowText(\$h,\$t,512)|Out-Null; \$c=New-Object System.Text.StringBuilder 256; [P.FG]::GetClassName(\$h,\$c,256)|Out-Null; \$c.ToString()+'|'+\$t.ToString()"
  "$CTL" ps "$ps" 2>/dev/null | tr -d '\r' | head -1
}

# =========================================================================
#  LA CAPTURA
# =========================================================================
# Imprime: "<ancho_real> <alto_real> <ancho_img> <alto_img> OK|NEGRA"
capturar() {
  local png="$TMP/full-$RANDOM.png" jpg="$1"
  "$CTL" screenshot "$png" >/dev/null 2>&1 || { echo "ERROR: no he podido capturar la pantalla de $QUIEN (¿sesion bloqueada o apagado?)" >&2; return 1; }
  [ -s "$png" ] || { echo "ERROR: la captura de $QUIEN vino vacia" >&2; return 1; }
  python3 - "$png" "$jpg" "$ANCHO" "$CALIDAD" <<'PY'
import sys
from PIL import Image
src, dst, ancho, calidad = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
im = Image.open(src).convert("RGB")
W, H = im.size
if W > ancho:
    im = im.resize((ancho, max(1, round(H * ancho / W))), Image.LANCZOS)
im.save(dst, "JPEG", quality=calidad)
w, h = im.size
# Si la captura sale entera en negro, la sesion esta bloqueada o los monitores
# apagados: no tiene sentido gastar tokens preguntandole al modelo.
lo, hi = im.convert("L").getextrema()
print("%d %d %d %d %s" % (W, H, w, h, "NEGRA" if hi == 0 else "OK"))
PY
}

# ¿Ha cambiado algo en la pantalla entre dos capturas? (gratis, y es la senal
# mas util para no repetir un clic que no hizo nada)
difiere() {
  python3 - "$1" "$2" <<'PY'
import sys
from PIL import Image, ImageChops
try:
    a = Image.open(sys.argv[1]).convert("L").resize((160, 120))
    b = Image.open(sys.argv[2]).convert("L").resize((160, 120))
except Exception:
    print("NOSE"); raise SystemExit
d = ImageChops.difference(a, b)
media = sum(i * n for i, n in enumerate(d.histogram())) / (160 * 120)
print("CAMBIO" if media > 1.5 else "IGUAL")
PY
}

# --- origen de la pantalla virtual ---------------------------------------
# CUIDADO: con varios monitores, la esquina superior izquierda de la CAPTURA no
# es el (0,0) de Windows. En el portatil de Pau los dos monitores estan
# apilados y la pantalla virtual empieza en Y=-1080: un clic en "y=1044 de la
# imagen" hay que mandarlo a y=-36 de Windows. Sin esto los clics caen fuera.
ORIGEN_PS='Add-Type -AssemblyName System.Windows.Forms; [System.Windows.Forms.SystemInformation]::VirtualScreen.ToString()'
origen() {   # $1=ancho_img $2=alto_img -> "OX OY ANCHO_REAL ALTO_REAL"
  # La captura llega REDUCIDA desde Windows (el scp de este enlace corta a
  # 200 KB), asi que su tamano NO es el de la pantalla. Para que un clic caiga
  # donde toca hay que saber el tamano REAL y el origen de la pantalla virtual:
  # con varios monitores la esquina de la captura no es el (0,0) de Windows (en
  # el portatil los monitores estan apilados y empieza en Y=-1080).
  local out
  case "$MAQUINA" in
    portatil) out=$("$CTL" ps "$ORIGEN_PS" 2>/dev/null) ;;
    pc)       out=$("$CTL" estado_sesion 2>/dev/null) ;;   # sesion INTERACTIVA: el `exec` cae en la sesion 0 y miente (dice 1024x768)
  esac
  python3 - "$out" "$1" "$2" <<'PY'
import re, sys
txt, iw, ih = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
m = re.search(r"PANTALLA=(-?\d+),(-?\d+),(\d+),(\d+)", txt) \
    or re.search(r"X=(-?\d+),Y=(-?\d+),Width=(\d+),Height=(\d+)", txt.replace(" ", ""))
if m:
    ox, oy, w, h = (int(g) for g in m.groups())
    # se valida por PROPORCION: la captura viene reducida, pero conserva la forma
    if h and ih and abs((w / h) - (iw / ih)) < 0.05:
        print("%d %d %d %d" % (ox, oy, w, h)); raise SystemExit
print("0 0 %d %d" % (iw, ih))   # sin confirmar: se asume la propia imagen
PY
}

# =========================================================================
#  EJECUTAR UNA ACCION
# =========================================================================
hacer() {
  local acc="$1" x="$2" y="$3" texto="$4"
  case "$acc" in
    click|dobleclick|derecho) "$CTL" raton "$x" "$y" "$acc" ;;
    escribe)                  "$CTL" escribe "$texto" ;;
    teclas)                   "$CTL" teclas  "$texto" ;;
    foco)                     "$CTL" foco    "$texto" ;;
    app)                      "$CTL" app     "$texto" ;;
    cierra)                   "$CTL" cierra  "$texto" ;;
    nada)                     echo "(sin accion)" ;;
    *)                        echo "accion desconocida del modelo: $acc" >&2; return 1 ;;
  esac
}

# Saca un campo del JSON que devuelve el modelo, tolerando que venga con basura.
campo() { printf '%s' "$2" | jq -r ".$1 // empty" 2>/dev/null; }

limpia_json() {
  python3 -c '
import sys, json, re
t = sys.stdin.read()
m = re.search(r"\{.*\}", t, re.S)
if not m:
    print(json.dumps({"accion": "nada", "motivo": "el modelo no devolvio JSON: " + t[:200]})); raise SystemExit
try:
    print(json.dumps(json.loads(m.group(0)), ensure_ascii=False))
except Exception as e:
    print(json.dumps({"accion": "nada", "motivo": "JSON invalido (%s)" % e}, ensure_ascii=False))
'
}

# Reduce la salida JSON de WinApp a los campos que sirven para decidir. Un
# arbol UIA completo puede costar tantos tokens como una captura; se aplana y
# limita a 60 controles, conservando selectores, estados y nombres.
compacta_uia() {
  python3 -c '
import json, sys
raw = sys.stdin.read()
try:
    data = json.loads(raw)
except Exception:
    print(raw[:4000]); raise SystemExit
items = []
def walk(x):
    if isinstance(x, dict):
        if x.get("selector"):
            keep = {k:x[k] for k in ("type","name","automationId","selector","isEnabled","isOffscreen","isInvokable","toggleState","expandState","value","text") if k in x}
            items.append(keep)
        for v in x.values(): walk(v)
    elif isinstance(x, list):
        for v in x: walk(v)
walk(data)
if items:
    print(json.dumps({"controls":items[:60],"truncated":len(items)>60}, ensure_ascii=False, separators=(",",":")))
else:
    print(json.dumps(data, ensure_ascii=False, separators=(",",":"))[:4000])
'
}

case "$ACCION" in

  captura)
    DEST="${1:-$JC/logs/pantalla-$MAQUINA-$(date +%Y%m%d-%H%M%S).jpg}"
    DIMS=$(capturar "$DEST") || exit 1
    set -- $DIMS
    read -r OX OY RW RH < <(origen "$3" "$4")
    echo "$DEST  (pantalla real ${RW}x${RH} desde ($OX,$OY), imagen ${3}x${4}, ${5})"
    ;;

  ventanas)   # atajo gratis, para no tener que acordarse de dos scripts
    ventanas_texto
    ;;

  prueba)
    # Captura GUARDADA COMO PRUEBA, con fecha. Guardar el fichero es GRATIS:
    # solo cuesta tokens pasarselo al modelo (~1.100 de entrada). Asi que
    # despues de una accion que cambia la pantalla, se guarda la prueba y se
    # puede decir "lo he comprobado, captura en tal sitio" sin gastar nada.
    NOTA=$(printf '%s' "${1:-}" | tr -c 'a-zA-Z0-9' '-' | sed 's/-\+/-/g; s/^-//; s/-$//' | cut -c1-40)
    mkdir -p "$PRUEBAS"
    # limpieza: las pruebas de mas de 5 dias se borran solas, que si no se llena
    find "$PRUEBAS" -maxdepth 1 -name '*.jpg' -mtime +5 -delete 2>/dev/null || true
    DEST="$PRUEBAS/$(date +%Y%m%d-%H%M%S)-$MAQUINA${NOTA:+-$NOTA}.jpg"
    DIMS=$(capturar "$DEST") || exit 1
    set -- $DIMS
    if [ "${5:-OK}" = NEGRA ]; then
      echo "La pantalla de $QUIEN sigue en negro despues de intentar despertarla: la prueba no vale. ¿Sesion bloqueada?"
      exit 4
    fi
    echo "$DEST"
    ;;

  comprueba)
    # Comprobacion VISUAL de una accion: guarda la prueba Y se la enseña al
    # modelo para que responda. Esto SI gasta (~1.100 tokens la imagen), asi que
    # usalo solo cuando lo barato no puede responder: si lo que quieres saber
    # sale de `ventanas`, `audio` o de leer un fichero, usa eso.
    PREGUNTA="${1:?Falta que hay que comprobar}"
    RUTA=$("$0" ${MAQUINA:+--$MAQUINA} prueba "$PREGUNTA") || exit $?
    RESP=$(python3 "$JC/bin/vision.py" "$RUTA" "$PREGUNTA
Responde en 1 o 2 frases, y si no se ve con claridad dilo en vez de suponer.") || exit 1
    echo "$RESP"
    echo "(comprobado con captura: $RUTA)"
    ;;

  mira|ver)
    PREGUNTA="${1:-Describe en pocas frases lo que se ve en esta pantalla: que programas hay abiertos, que esta haciendo el usuario y cualquier cosa llamativa.}"
    DIMS=$(capturar "$TMP/v.jpg") || exit 1
    set -- $DIMS
    [ "${5:-OK}" = NEGRA ] && { echo "La pantalla de $QUIEN esta EN NEGRO: sesion bloqueada o monitores apagados. No gasto tokens en mirarla."; exit 4; }
    python3 "$JC/bin/vision.py" "$TMP/v.jpg" "$PREGUNTA"
    ;;

  haz|actua)
    OBJETIVO="${1:?Falta el objetivo, p.ej. pantalla.sh haz 'acepta el aviso'}"
    HIST=""          # lo que ya se ha intentado y como acabo

    # ---------------------------------------------------------------------
    # FASE 1 — GRATIS: resolverlo con un comando exacto
    # ---------------------------------------------------------------------
    VENT=$(ventanas_texto)
    FG=$(primerplano)
    echo "── fase 1 (gratis): ${VENT:+$(printf '%s' "$VENT" | wc -l) ventanas abiertas}${FG:+, en primer plano: $FG}"
    if [ "$MAQUINA" = pc ]; then
      UIA_OPCION="B) UI AUTOMATION, semantica y sin captura: usa uia con texto '<app>|<nombre corto del control>'. Sirve para pulsar botones, leer o cambiar campos dentro de una aplicacion. <app> debe coincidir con su proceso o titulo en la lista; la consulta debe ser el texto visible mas probable del control, por ejemplo 'Calculadora|Siete' o 'Bloc de notas|Guardar'."
    else
      UIA_OPCION="B) UI Automation no esta disponible en este equipo; no elijas uia."
    fi

    P1="Eres el cerebro de un asistente que maneja $QUIEN de Pau (Windows).
OBJETIVO: $OBJETIVO

Ventanas abiertas ahora mismo (proceso — titulo):
${VENT:-(no he podido leer la lista)}
Ventana en primer plano: ${FG:-(no lo se)}

Tienes TRES vias y SIEMPRE prefieres la primera que pueda cumplir el objetivo:
A) COMANDOS exactos, gratis y que no fallan:
   - foco '<titulo o un trozo del titulo>'  -> trae esa ventana al frente. Es LO CORRECTO para 'pon X en primer plano', 'cambia a X', 'ensename X'.
   - app '<nombre del programa>'            -> abre un programa por su nombre.
   - cierra '<nombre del proceso>'          -> cierra un programa.
   - teclas '<SendKeys>'                    -> ^s (Ctrl+S), %{F4} (Alt+F4), {ENTER}, {ESC}, ^{ESC} (menu Inicio), #(tecla Windows).
   - escribe '<texto>'                      -> teclea en la ventana que tenga el foco.
$UIA_OPCION
C) MIRAR la pantalla y hacer clic por coordenadas. Cuesta miles de tokens y falla con los iconos pequenos. SOLO si A y B no pueden servir.

Responde SOLO con un JSON de una linea, sin markdown:
{\"accion\":\"foco|app|cierra|teclas|escribe|uia|mirar|fin|nada\",\"texto\":\"<argumento del comando o app|control para uia>\",\"motivo\":\"<por que, 1 frase>\"}
- \"fin\" si por la lista de ventanas el objetivo YA esta cumplido.
- \"mirar\" solo si de verdad hace falta ver la pantalla (un dialogo, un instalador, algo dibujado).
- \"nada\" si es imposible; dilo en motivo."

    J1=$(python3 "$JC/bin/vision.py" - "$P1" | limpia_json)
    A1=$(campo accion "$J1"); T1=$(campo texto "$J1"); M1=$(campo motivo "$J1")
    echo "→ fase 1 propone: ${A1:-?} ${T1:+'$T1'} · $M1"

    case "$A1" in
      fin)
        echo "[OK] objetivo ya cumplido segun la lista de ventanas (0 capturas): $M1"; exit 0 ;;
      foco|app|cierra|teclas|escribe)
        if [ "$SECO" = 1 ]; then echo "(--seco: no ejecuto nada)"; exit 0; fi
        SAL=$(hacer "$A1" 0 0 "$T1" 2>&1); RC=$?
        echo "   ejecutado: $SAL"
        sleep 2
        FG2=$(primerplano)
        VENT2=$(ventanas_texto)
        # Comprobacion GRATIS y objetiva, sin volver a capturar la pantalla.
        if [ "$A1" = foco ] && [ $RC -eq 0 ] && printf '%s' "$SAL" | grep -qi "foco en"; then
          # `foco` ya comprueba EL SOLO que la ventana quedo delante (si no, da
          # ERROR y sale con 1). Asi que esto esta hecho, y sin una sola captura.
          echo "[OK] hecho y comprobado por el propio comando: $SAL (0 capturas)"
          # Si un segundo despues hay otra ventana delante NO es un fallo
          # nuestro: es que Pau ha seguido trabajando. Se avisa y ya.
          if [ -n "$FG2" ] && ! python3 -c "
import sys
pedido = sys.argv[1].lower(); fg = sys.argv[2].lower()
trozos = [t for t in pedido.replace(':', ' ').split() if len(t) > 3]
sys.exit(0 if (pedido in fg or any(t in fg for t in trozos)) else 1)" "$T1" "$FG2"; then
            echo "   (nota: un momento despues delante hay '$FG2'; Pau habra cambiado de ventana)"
          fi
          exit 0
        else
          # Para el resto de comandos, una comprobacion de texto (barata: ~300
          # tokens, una decima parte de lo que cuesta una captura).
          PV="OBJETIVO: $OBJETIVO
Se acaba de ejecutar el comando: $A1 '$T1' (salida: $SAL).
Ventanas abiertas AHORA:
${VENT2:-(no lo se)}
Ventana en primer plano AHORA: ${FG2:-(no lo se)}
¿Esta el objetivo cumplido? Responde SOLO un JSON: {\"cumplido\":true|false,\"motivo\":\"<1 frase>\"}"
          JV=$(python3 "$JC/bin/vision.py" - "$PV" | limpia_json)
          if [ "$(campo cumplido "$JV")" = "true" ]; then
            echo "[OK] comprobado sin mirar la pantalla: $(campo motivo "$JV") (0 capturas)"; exit 0
          fi
          HIST="$HIST- ya probe el comando '$A1 $T1' y NO cumplio el objetivo ($(campo motivo "$JV")).
"
        fi
        echo "   la via barata no ha bastado; bajo a mirar la pantalla"
        ;;
      uia)
        UIAPP="${T1%%|*}"; UIQUERY="${T1#*|}"
        if [ "$MAQUINA" != pc ]; then
          HIST="$HIST- UIA no esta instalada en $QUIEN.\n"
          echo "   UIA no esta disponible en $QUIEN; bajo a mirar"
        elif [ -z "$UIAPP" ] || [ -z "$UIQUERY" ] || [ "$UIAPP" = "$UIQUERY" ]; then
          HIST="$HIST- UIA no recibio app|control correctamente.\n"
          echo "   UIA no recibio app|control valido; bajo a mirar"
        else
          echo "── fase 2 (UIA, sin captura): busco '$UIQUERY' en '$UIAPP'"
          UI_RAW=$("$CTL" ui busca "$UIAPP" "$UIQUERY" 12 2>&1); UI_RC=$?
          UI_INFO=$(printf '%s' "$UI_RAW" | compacta_uia)
          if [ $UI_RC -ne 0 ] || printf '%s' "$UI_INFO" | grep -q '"matchCount":0'; then
            UI_RAW=$("$CTL" ui inspeccion "$UIAPP" '' 5 2>&1); UI_RC=$?
            UI_INFO=$(printf '%s' "$UI_RAW" | compacta_uia)
          fi
          P2="OBJETIVO: $OBJETIVO
Aplicacion: $UIAPP
Controles UI Automation disponibles (sin captura):
$UI_INFO

Elige una accion semantica. Usa exactamente un selector de la lista. 'invoca' es preferible; 'click' solo si isInvokable es false. Para establecer un campo usa 'establece'. Indica tambien un texto o selector cuya aparicion o valor permita verificar el resultado.
Responde SOLO JSON: {\"accion\":\"invoca|establece|foco|click|mirar|nada\",\"selector\":\"<selector exacto>\",\"valor\":\"<solo para establece>\",\"verificar\":\"<texto o selector esperado>\",\"motivo\":\"<1 frase>\"}"
          J2=$(python3 "$JC/bin/vision.py" - "$P2" | limpia_json)
          UA=$(campo accion "$J2"); USEL=$(campo selector "$J2"); UVAL=$(campo valor "$J2"); UVER=$(campo verificar "$J2"); UMOT=$(campo motivo "$J2")
          echo "→ UIA propone: ${UA:-?} '${USEL:-}' · $UMOT"
          if [ "$SECO" = 1 ]; then echo "(--seco: no ejecuto nada)"; exit 0; fi
          UOUT=""; URC=1
          case "$UA" in
            invoca|foco|click)
              if UOUT=$("$CTL" ui "$UA" "$UIAPP" "$USEL" 2>&1); then URC=0; fi ;;
            establece)
              if UOUT=$("$CTL" ui establece "$UIAPP" "$USEL" "$UVAL" 2>&1); then URC=0; fi ;;
            mirar) URC=1; UOUT="el analisis UIA pide vision" ;;
            *) URC=1; UOUT="UIA no encontro una accion segura" ;;
          esac
          if [ $URC -eq 0 ]; then
            sleep 0.5
            if [ "$UA" = establece ]; then
              UCHECK=$("$CTL" ui lee "$UIAPP" "$USEL" 2>&1 || true)
            elif [ -n "$UVER" ]; then
              UCHECK=$("$CTL" ui busca "$UIAPP" "$UVER" 8 2>&1 || true)
            else
              UCHECK=$("$CTL" ui propiedad "$UIAPP" "$USEL" 2>&1 || true)
            fi
            UCHECK=$(printf '%s' "$UCHECK" | compacta_uia)
            VENT2=$(ventanas_texto)
            P3="OBJETIVO: $OBJETIVO
Accion UIA ejecutada: $UA '$USEL'${UVAL:+ valor '$UVAL'}
Resultado de WinApp: $UOUT
Comprobacion UIA posterior: $UCHECK
Ventanas posteriores: $VENT2
¿Esta cumplido? Responde SOLO JSON: {\"cumplido\":true|false,\"motivo\":\"<1 frase basada en las pruebas>\"}"
            J3=$(python3 "$JC/bin/vision.py" - "$P3" | limpia_json)
            if [ "$(campo cumplido "$J3")" = true ]; then
              echo "[OK] cumplido y comprobado con UI Automation, 0 capturas: $(campo motivo "$J3")"; exit 0
            fi
            HIST="$HIST- UIA ejecuto '$UA $USEL' pero la comprobacion no demostro el objetivo ($(campo motivo "$J3")).\n"
          else
            HIST="$HIST- UIA no pudo actuar: $UOUT.\n"
          fi
          echo "   UIA no ha bastado; bajo a la captura visual"
        fi
        ;;
      nada)
        echo "[X] me planto sin gastar una sola captura: $M1"; exit 2 ;;
      *)
        HIST=""; echo "   hace falta mirar la pantalla" ;;
    esac

    # ---------------------------------------------------------------------
    # FASE 2 — CARA: ver, decidir, clicar, comprobar. Con memoria.
    # ---------------------------------------------------------------------
    ANT=""
    for (( PASO=1; PASO<=PASOS; PASO++ )); do
      DIMS=$(capturar "$TMP/p$PASO.jpg") || exit 1
      set -- $DIMS; IW=$3; IH=$4
      [ -z "${OX:-}" ] && { read -r OX OY RW RH < <(origen "$IW" "$IH"); }
      [ "${5:-OK}" = NEGRA ] && { echo "La pantalla de $QUIEN esta EN NEGRO: sesion bloqueada o monitores apagados. No puedo actuar a ciegas."; exit 4; }

      # Senales gratis sobre lo que paso con el intento anterior.
      EFECTO=""
      if [ -n "$ANT" ]; then
        CAMBIO=$(difiere "$ANT" "$TMP/p$PASO.jpg")
        FGN=$(primerplano)
        [ "$CAMBIO" = IGUAL ] && EFECTO="Tras el ultimo intento la pantalla NO ha cambiado NADA: ese plan no funciona, prueba algo DISTINTO."
        [ "$CAMBIO" = CAMBIO ] && EFECTO="Tras el ultimo intento la pantalla si ha cambiado."
        [ -n "$FGN" ] && EFECTO="$EFECTO Ventana en primer plano ahora: $FGN."
      fi

      PROMPT="Eres el ojo y la mano de un asistente que maneja $QUIEN de Pau (Windows).
OBJETIVO: $OBJETIVO
Esta es la pantalla AHORA MISMO. La imagen mide ${IW}x${IH} px.
${HIST:+
LO QUE YA SE HA INTENTADO Y NO HA FUNCIONADO (NO lo repitas, cambia de estrategia):
$HIST}${EFECTO:+
$EFECTO}

Decide UNA sola accion, la siguiente, y responde SOLO con un JSON de una linea, sin markdown:
{\"estado\":\"<que ves, 1 frase>\",\"accion\":\"click|dobleclick|derecho|escribe|teclas|foco|nada|fin\",\"x\":<entero>,\"y\":<entero>,\"texto\":\"<argumento de escribe/teclas/foco>\",\"motivo\":\"<por que, 1 frase>\"}
Reglas, por orden de importancia:
1. Si lo puedes resolver con \"teclas\" (SendKeys: ^s, %{F4}, {ENTER}, {ESC}, ^{ESC}) o con \"foco\" (nombre de la ventana), HAZLO: no falla nunca. El clic por coordenadas es el ultimo recurso.
2. NO repitas un intento que ya ha fallado arriba. Si clicaste en un sitio y no paso nada, el sitio estaba mal: cambia de sitio o de metodo.
3. x,y son coordenadas EN ESTA IMAGEN de ${IW}x${IH} px (0,0 arriba a la izquierda), en el CENTRO del elemento. Tienen que ser LAS DEL ELEMENTO QUE DESCRIBES en \"estado\": si dices que el icono esta en (562,535), clica en (562,535).
4. \"fin\" si el objetivo YA esta cumplido en esta pantalla. \"nada\" si no se puede; explicalo en motivo.
5. No inventes botones que no veas."

      RESP=$(python3 "$JC/bin/vision.py" "$TMP/p$PASO.jpg" "$PROMPT") || exit 1
      JSON=$(printf '%s' "$RESP" | limpia_json)

      ACC=$(campo accion "$JSON"); ACC="${ACC:-nada}"
      EST=$(campo estado "$JSON"); MOT=$(campo motivo "$JSON"); TXT=$(campo texto "$JSON")
      XI=$(campo x "$JSON"); XI="${XI:-0}"
      YI=$(campo y "$JSON"); YI="${YI:-0}"
      XR=$(python3 -c "print(round(float('$XI')*$RW/$IW)+$OX)" 2>/dev/null || echo 0)
      YR=$(python3 -c "print(round(float('$YI')*$RH/$IH)+$OY)" 2>/dev/null || echo 0)

      echo "── paso $PASO/$PASOS · $EST"
      case "$ACC" in
        fin)  echo "[OK] objetivo cumplido: $MOT"; exit 0 ;;
        nada) echo "[X] me planto: $MOT"; exit 2 ;;
      esac
      case "$ACC" in
        click|dobleclick|derecho) echo "→ $ACC en ($XR,$YR) · $MOT"
                                  HIST="$HIST- paso $PASO: $ACC en la imagen ($XI,$YI) para '$MOT'.
" ;;
        *)                        echo "→ $ACC '$TXT' · $MOT"
                                  HIST="$HIST- paso $PASO: $ACC '$TXT' para '$MOT'.
" ;;
      esac
      if [ "$SECO" = 1 ]; then echo "(--seco: no ejecuto nada)"; exit 0; fi
      # Que una accion falle NO tumba el ciclo: se apunta el fallo para que el
      # paso siguiente pruebe otra cosa (antes se salia sin decir ni por que).
      if SALIDA=$(hacer "$ACC" "$XR" "$YR" "$TXT" 2>&1); then
        [ -n "$SALIDA" ] && echo "   $SALIDA"
        if [ "$ACC" = foco ] && printf '%s' "$SALIDA" | grep -qi "foco en"; then
          echo "[OK] objetivo cumplido: $SALIDA"; exit 0
        fi
      else
        echo "   [X] ese intento fallo: $SALIDA"
        HIST="$HIST  -> y fallo: $SALIDA. Prueba algo distinto.
"
      fi
      ANT="$TMP/p$PASO.jpg"
      sleep 2
    done
    echo "[X] se acabaron los $PASOS pasos sin dar el objetivo por cumplido. Comprueba tu mismo (gratis) con: $0 --$MAQUINA ventanas"
    exit 3
    ;;

  *)
    sed -n '2,40p' "$0" >&2
    exit 1
    ;;
esac
