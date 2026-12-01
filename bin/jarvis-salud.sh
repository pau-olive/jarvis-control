#!/bin/bash
[ -f "${JC_HOME:-$HOME/jarvis-control}/config.env" ] && . "${JC_HOME:-$HOME/jarvis-control}/config.env"
export PATH="${NODE_BIN_DIR:+$NODE_BIN_DIR:}$PATH"   # openclaw exige node >=22.22.3 (31/8)
# Comprobacion de salud FUNCIONAL de Jarvis.
#
# `Restart=always` solo actua si el proceso muere. Un servicio COLGADO sigue
# "active" para siempre: el 2026-08-31 el proxy de Gemini llevaba 8h "active
# (running)" dando timeout en cada llamada. Esto prueba que cada pieza RESPONDE,
# no que exista, y repara la que falle.
#
# Exige 2 fallos seguidos antes de reparar, para no reiniciar por un hipo.
set -u
BASE=${JC_HOME:-$HOME/jarvis-control}
LOG=$BASE/logs/salud.log
EST=$BASE/state/salud.json
OPENCLAW=$HOME/.local/bin/openclaw
mkdir -p "$(dirname "$LOG")" "$(dirname "$EST")"

log() { echo "[$(date '+%F %T')] $*" >> "$LOG"; }

fallos_previos() { python3 -c "
import json,sys
try: print(json.load(open('$EST')).get('$1',0))
except Exception: print(0)"; }

set_fallos() { python3 -c "
import json
try: d=json.load(open('$EST'))
except Exception: d={}
d['$1']=$2
json.dump(d,open('$EST','w'))"; }

marca_previa() { python3 -c "
import json
try: print(json.load(open('$EST')).get('$1',''))
except Exception: print('')"; }

set_marca() { python3 - "$EST" "$1" "$2" <<'PY'
import json, sys
est, clave, valor = sys.argv[1], sys.argv[2], sys.argv[3]
try:
    d = json.load(open(est))
except Exception:
    d = {}
d[clave] = valor
json.dump(d, open(est, "w"))
PY
}

# Un turno del agente en vuelo: NO tocar el gateway (reiniciarlo mata la tarea).
hay_run_en_vuelo() {
  for p in $(pgrep -f 'openclaw.agent' 2>/dev/null); do
    c=$(tr '\0' ' ' < /proc/$p/cmdline 2>/dev/null) || continue
    case "$c" in *"bash -c"*|*grep*|*jarvis-salud*) ;; *) [ -n "$c" ] && return 0;; esac
  done
  return 1
}

# $1=nombre  $2=comando de prueba  $3=accion de reparacion  $4=proteger_si_hay_run
revisar() {
  local nombre="$1" prueba="$2" reparar="$3" proteger="${4:-no}"
  if eval "$prueba" >/dev/null 2>&1; then
    [ "$(fallos_previos "$nombre")" -gt 0 ] && log "$nombre: recuperado"
    set_fallos "$nombre" 0
    return 0
  fi
  local n=$(( $(fallos_previos "$nombre") + 1 ))
  set_fallos "$nombre" "$n"
  # 8/10/2026 - ESPERA CRECIENTE Y TOPE. Antes, tras cada reparacion se ponia el contador a 0
  # aunque la pieza siguiera rota: avisos-vigia leia ese 0 como «recuperado» y a los 4 min
  # volvia a avisar «se ha caido» (el navegador: 233 fallos el 7/10, ~20 avisos caida/recuperado
  # en dos dias y una reparacion de 70 s cada 6 min). Ahora el contador SOLO vuelve a 0 cuando la
  # prueba pasa, y se repara en los fallos 2,3,5,9,17,33 (cada vez el doble de espera, ~4 min ->
  # ~1 h); pasado ese tope (SALUD_TOPE_REPARAR=6 reparaciones) solo se vigila hasta que vuelva.
  if [ "$n" -ge 2 ]; then
    local k=$(( n - 1 )) tope=$(( 1 << (${SALUD_TOPE_REPARAR:-6} - 1) ))
    if [ $(( k & (k - 1) )) -ne 0 ]; then
      return 1                                     # entre reparaciones: esperar
    fi
    if [ "$k" -gt "$tope" ]; then
      [ "$k" -eq $(( tope * 2 )) ] && log "$nombre: TOPE de reparaciones alcanzado ($n fallos seguidos): solo vigilo hasta que vuelva"
      return 1
    fi
    if [ "$proteger" = "si" ] && hay_run_en_vuelo; then
      log "$nombre: hay un turno en vuelo, aplazo la reparacion"
      return 1
    fi
    log "$nombre: reparando ($n fallos seguidos) -> $reparar"
    eval "$reparar" >/dev/null 2>&1 && log "$nombre: reparacion lanzada" || log "$nombre: reparacion FALLO"
  fi
  return 1
}

# 1. Gateway: tiene que responder al endpoint de salud, no solo estar "active".
revisar gateway \
  "curl -sf --max-time 10 http://127.0.0.1:18789/health" \
  "systemctl --user restart openclaw-gateway.service" si

# 2. Proxy de Gemini: es el cerebro. Prueba REAL, no un ping al puerto.
#
# NO SE REINICIA CUANDO QUIEN FALLA ES GOOGLE (28/09/2026). La sonda pedia a
# gemini-3.5-flash-lite y, con Google devolviendo 503 "high demand" o el pool sin
# cupo, fallaba siempre: **33 reinicios en 3 horas**. Reiniciar el proxy no
# arregla un 503 ajeno ni crea cuota, y cada reinicio TIRA LAS PETICIONES EN
# VUELO -- o sea que el remedio le cortaba los turnos a Pau mientras Google
# estaba de capa caida.
#
# Ahora se mira QUE responde el proxy antes de culparle:
#   - contesta con choices            -> sano
#   - contesta 5xx / 429 / "sin cupo" -> el proxy VIVE y esta reportando lo de
#                                        fuera: no es su averia, no se toca
#   - no contesta nada (conexion rechazada, cuelgue) -> ahi si, reinicio
proxy_responde() {
  # 29/09/2026 (Pau): SIN TOKENS. Antes esto mandaba una completion real a
  # Gemini cada 2 minutos (~700 llamadas al dia) solo para tomar el pulso. Ahora
  # se pregunta por el endpoint de estado, que no toca el modelo. Se pierde el
  # matiz de "el proxy contesta pero Google esta caido": eso ya lo cuenta el
  # propio /estado, y una caida de Google no era motivo de reinicio de todos
  # modos. Para volver atras: bin/jarvis-salud.sh.bak-sintokens-*.
  curl -sf --max-time 10 -o /dev/null http://127.0.0.1:18820/estado
}

revisar proxy_gemini \
  "proxy_responde" \
  "systemctl --user restart jarvis-gemini-proxy.service"

# 3. Puente de voz.
revisar voz \
  "ss -ltn 2>/dev/null | grep -q ':18830'" \
  "systemctl --user restart jarvis-voice-bridge.service"

# 4. Navegador: FUNCIONAL, no "el puerto escucha". Que 18799 este escuchando no
#    significa nada: el 31/8 el puerto escuchaba, `doctor` decia "OK browser:
#    running" y `tabs` se colgaba, o sea que Jarvis no podia hacer NADA en el
#    navegador. La prueba es ENUMERAR PESTANAS. Solo si el PC esta encendido.
# 8/10/2026: el navegador por defecto ya no es el del PC sino el proxy 19230 (ASUS con
# reservas en servidor/PC/HP), asi que se prueba SIEMPRE, este o no encendido el PC. Si cae,
# se apunta la CAUSA (estado de cada navegador) para que el aviso la diga.
revisar navegador \
  "$BASE/bin/navegador.sh --probar" \
  "$BASE/bin/navegador.sh --asegurar"
if [ "$(fallos_previos navegador)" -eq 2 ]; then
  timeout 60 "$BASE/bin/navegador.sh" doctor 2>&1 | grep -E 'proxy|responde|VEREDICTO' | tr -s ' .' ' ' | paste -sd ';' \
    > "$BASE/state/salud-causa-navegador.txt" 2>/dev/null || true
fi

# 4b. CAUSA RAIZ (31/8): cada vez que se REINICIA EL GATEWAY, la extension de
#     Chrome se queda zombi — el WebSocket a /cdp conecta y nadie contesta —
#     hasta que se revive. Medido: sin reinicios aguanta perfecta (11 sondeos en
#     9 min, con huecos de 2 min, todos en ~2,5 s); justo despues de un reinicio
#     del gateway, muerta. Asi que en cuanto se detecta que el gateway ha
#     arrancado de nuevo, se revive la extension sin esperar a que falle.
GW_AHORA=$(systemctl --user show openclaw-gateway.service -p ActiveEnterTimestamp --value 2>/dev/null)
GW_ANTES=$(marca_previa gateway_arranque)
if [ -n "$GW_AHORA" ] && [ -n "$GW_ANTES" ] && [ "$GW_AHORA" != "$GW_ANTES" ]; then
  if ping -c1 -W2 "$PC_IP" >/dev/null 2>&1; then
    log "el gateway se ha reiniciado ($GW_ANTES -> $GW_AHORA): compruebo el navegador (CDP; ya no depende del relay)"
    "$BASE/bin/navegador.sh" --asegurar >/dev/null 2>&1 \
      && log "navegador: operativo tras el reinicio del gateway" \
      || log "navegador: NO operativo tras el reinicio del gateway"
  fi
fi
[ -n "$GW_AHORA" ] && set_marca gateway_arranque "$GW_AHORA"

# 4c. LA ESCUCHA DEL PC, de verdad. Que el proceso EXISTA no vale: del 3/09 al
#     5/09 Jarvis estuvo sordo con la escucha "arrancando" cada 14 s (7.691
#     crashes) porque el permiso de microfono de Windows estaba en Deny, y como
#     el proceso vivia y el puente respondia /health, ningun vigilante lo vio.
#     micro-pc.sh mira el LOG del cliente (errores de PortAudio en los ultimos
#     5 min) y el toggle de privacidad, y repara las dos cosas.
#     Solo se ejecuta si el PC esta encendido; el propio script tambien lo mira.
if ping -c1 -W2 "$PC_IP" >/dev/null 2>&1; then
  revisar micro_pc \
    "$BASE/bin/micro-pc.sh --probar" \
    "$BASE/bin/micro-pc.sh --reparar"
else
  set_fallos micro_pc 0
fi

# 5. Proxy de Claude Code (solo presencia: una llamada real gastaria cuota de Pau).
revisar proxy_claude \
  "ss -ltn 2>/dev/null | grep -q ':18821'" \
  "systemctl --user restart jarvis-claude-modelo.service"

# 5b. EL REFLEJO (modelo de decision System-1, puerto 18840). Prueba FUNCIONAL:
#     se le pide una DECISION REAL con respuesta conocida (cuatro controles, el
#     objetivo nombra uno literalmente) y se comprueba que ACIERTA. Que el puerto
#     escuche no vale: el servidor abre el puerto antes de que el checkpoint sea
#     util, y un modelo cargado a medias contesta 200 a todo con confianza 0,04.
#     Medido sano el 25/09/2026: siempre el 3 con p=0,97, deterministico.
#     Se protege como el gateway: si hay un turno en vuelo, reiniciar el reflejo
#     corta el bucle del agente a media tarea, asi que se aplaza.
revisar reflejo \
  "$BASE/bin/reflejo-probar.sh" \
  "systemctl --user restart reflejo-servidor.service" si

# 6. Portatil de Pau: SOLO si esta conectado. Que este apagado o fuera de casa
#    NO es una averia (el tunel inverso lo abre EL, no nosotros): en ese caso se
#    limpia el contador y no se toca nada.
#
#    NO SE CUENTA COMO AVERIA (01/10/2026). Antes se miraba si el puerto 2242
#    escuchaba y, si si, se exigia que el portatil contestara. Pero el listener
#    del tunel inverso SE QUEDA ABIERTO en sshd cuando el portatil se va, asi
#    que desde aqui "puerto abierto" no significa "portatil conectado": hoy
#    llevaba horas apagado y el vigia anotaba FALLO + "reparando -> true" cada
#    4 minutos, para siempre, sin reparar nada (la reparacion era literalmente
#    `true`). Un aviso que no se puede atender y que nunca para es ruido que
#    tapa los avisos de verdad. Ahora solo se deja constancia CUANDO CAMBIA de
#    estado, y el contador de fallos se queda siempre a cero: el tunel lo rehace
#    el portatil solo, aqui no hay nada que arreglar.
#
#    PLAZO DURO. Sin `timeout` esta sonda colgo el vigia entero 13 min (y
#    hubiera seguido): ssh esperando al socket zombi del multiplexor. Un vigia
#    colgado es PEOR que no tener vigia, porque ya no se revisa nada mas.
#    portatil-ctl.sh ya se protege solo; esto es el cinturon por si acaso.
set_fallos portatil 0
if timeout 25 "$BASE/bin/portatil-ctl.sh" status 2>/dev/null | grep -q ready; then
  PORTATIL_AHORA=conectado
else
  PORTATIL_AHORA=desconectado
fi
[ "$(marca_previa portatil_estado)" = "$PORTATIL_AHORA" ] || log "portatil: $PORTATIL_AHORA"
set_marca portatil_estado "$PORTATIL_AHORA"

# 7. El manual de Jarvis tiene que CABER. El gateway solo le inyecta los
#    primeros 20.000 CARACTERES de TOOLS.md (mide rawChars, no bytes: por eso
#    aqui se usa `wc -m` y no `wc -c`, que contaba de mas con las tildes).
#    Se avisa a partir de 19.000 para que dé tiempo a mover cosas a manual/
#    ANTES de que se pierda nada, no cuando ya se ha roto.
TOOLS=$HOME/.openclaw/workspace/AGENTS.md  # OpenClaw 9.x: TOOLS.md va dentro de AGENTS.md
TOOLS_TOPE=40000
TOOLS_AVISO=38000
if [ -f $HOME/.openclaw/workspace/TOOLS.md ]; then
  "$BASE/bin/avisar.sh" nota "Alguien ha vuelto a crear TOOLS.md: OpenClaw 9.x NO lo lee. Lo que haya ahi va a la seccion ## Tools de AGENTS.md (o a manual/)." --clave tools-md-resucitado >/dev/null 2>&1 || true
fi
if [ -f "$TOOLS" ]; then
  TAM=$(wc -m < "$TOOLS")
  if [ "$TAM" -gt "$TOOLS_TOPE" ]; then
    echo "AVISO: TOOLS.md mide $TAM caracteres y el tope de inyeccion son $TOOLS_TOPE:" \
         "a Jarvis le faltan $((TAM-TOOLS_TOPE)) de su manual. Mueve lo largo a" \
         "~/.openclaw/workspace/manual/ y deja aqui una linea de indice."
    "$BASE/bin/avisar.sh" nota "El manual de Jarvis (TOOLS.md) se ha PASADO del tope: $TAM caracteres de $TOOLS_TOPE. Hay parte del manual que ya no le llega." --clave tools-md-pasado >/dev/null 2>&1 || true
    set_fallos manual_cabe 1
  elif [ "$TAM" -gt "$TOOLS_AVISO" ]; then
    echo "OJO: TOOLS.md mide $TAM caracteres; el tope son $TOOLS_TOPE y quedan" \
         "$((TOOLS_TOPE-TAM)) de margen. Mueve algo a ~/.openclaw/workspace/manual/" \
         "antes de que se pierda."
    "$BASE/bin/avisar.sh" nota "El manual de Jarvis (TOOLS.md) va justo: $TAM caracteres de $TOOLS_TOPE, quedan $((TOOLS_TOPE-TAM)). Conviene mover algo a manual/ antes de que se rompa." --clave tools-md-justo >/dev/null 2>&1 || true
    set_fallos manual_cabe 0
  else
    set_fallos manual_cabe 0
  fi
fi

# 8. PARCHE DEL SUPLENTE CODEX (14/09). Vive en dist/run-attempt-*.js, que cambia
#    de nombre al actualizar OpenClaw o el plugin codex. parche-codex.sh lo
#    reaplica si falta (efecto al proximo arranque del gateway; aqui NO se
#    reinicia) y, si el codigo upstream ya no casa, avisa a Pau una sola vez.
"$BASE/bin/parche-codex.sh" >/dev/null 2>&1 || true

exit 0
