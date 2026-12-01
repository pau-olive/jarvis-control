#!/bin/bash
# Envoltorio que GARANTIZA la conexion con el Chrome de Pau antes de ejecutar.
#
# La conexion depende de una cadena de 5 eslabones y cualquiera puede caerse:
#   PC encendido -> Chrome abierto -> tunel SSH -> relay 18799 -> extension
# Sin esto, Jarvis recibe "No tabs", cree que no hay navegador y abandona la
# tarea (paso el 2026-08-30 con las certificaciones). Aqui se repara lo que
# falte y se reintenta, en vez de fallar.
#
# 14/09/2026: el camino por defecto ya NO es la extension, es el Chrome de Jarvis
# por CDP (ver "¿POR QUE CAMINO?" y "CAMINO CDP" mas abajo). La extension queda
# para `--suyo` y como respaldo automatico.
#
# Uso:  navegador.sh open "https://..."   |   navegador.sh snapshot   | etc.
#       navegador.sh --asegurar           (solo prepara la cadena, no ejecuta)
#       navegador.sh doctor               (estado eslabon a eslabon)
#       navegador.sh --suyo <orden>       (Chrome personal de Pau, por la extension)
#       navegador.sh [--suyo] --rapido leer|evaluar|navegar|tabs
#                                         (CDP directo: 10-30 veces mas rapido,
#                                          solo lectura/navegacion; ver abajo)
#       JARVIS_NAV_CDP_ACCIONES=1 navegador.sh --rapido pulsar|escribir|rellenar
#                                         (30-58x, APLICADO Y APAGADO: sin esa
#                                          variable no se usa; ver abajo)
#       JARVIS_NAV_HIGIENE=1 navegador.sh limpiar
#                                         (deja el Chrome de Jarvis en about:blank
#                                          al cerrar tarea/subagente; APLICADO Y
#                                          APAGADO, ver "HIGIENE DE CONTEXTO")
#       navegador.sh abrir-para-login     (Pau inicia sesion UNA vez en el Chrome de Jarvis; SOLO con el delante)
set -u
BASE=${JC_HOME:-$HOME/jarvis-control}
source "$BASE/config.env"
export PATH="$HOME/.local/node24/bin:$PATH"
OPENCLAW=$HOME/.local/bin/openclaw

# --- TOPE GLOBAL --------------------------------------------------------
# Poner topes rama a rama no basta: `asegurar` tiene esperas propias de hasta
# 180 s (arrancar el PC, levantar Chrome, revivir la extension), asi que el
# script podia tardar minutos aunque el `timeout` de la llamada fuera corto.
# Y quien llama a esto suele ser el agente, cuyo turno muere a los 120 s.
# Medido el 1/09: `open` colgado 2m52s dejo al agente en bucle, 30 llamadas sin
# un solo resultado. Aqui se corta SIEMPRE, venga por donde venga.
# JARVIS_NAV_TOPE=0 lo desactiva (para reparaciones a mano desde la terminal).
TOPE_GLOBAL="${JARVIS_NAV_TOPE:-70}"
if [ "$TOPE_GLOBAL" -gt 0 ] 2>/dev/null; then
  # 7/09/2026 - POR QUE EL VIGILANTE VA MUDO Y SE MATA A SI MISMO.
  # Antes el subshell heredaba la salida del script, y su `sleep` quedaba
  # huerfano al matarlo. Consecuencia medida: quien leyera la salida esperando
  # el final (un `tail`, o el agente al recoger el resultado de la herramienta)
  # se quedaba **70 s en TODAS las ordenes**, aunque el trabajo real durara 2,5.
  # Eso es lo que hacia que conducir el navegador pareciera lentisimo. Ahora el
  # vigilante no toca ninguna salida (asi el flujo se cierra en cuanto termina
  # el comando), el aviso lo da el propio script al recibir la senal, y al salir
  # se lleva por delante tambien a su `sleep`.
  trap 'echo "NAVEGADOR NO DISPONIBLE: no ha contestado en '"${TOPE_GLOBAL}"'s. No insistas con el navegador: dilo y prueba otra via (web_search, o pedirselo a Pau)." >&2; exit 124' TERM
  # El `&&` es esencial: al salir normalmente, el trap mata el sleep. Con `;`
  # el subshell continuaba y enviaba TERM al proceso que ya habia terminado,
  # convirtiendo respuestas correctas en un falso timeout 124.
  ( sleep "$TOPE_GLOBAL" && kill -TERM $$ 2>/dev/null ) >/dev/null 2>&1 &
  VIGILANTE=$!
  trap 'pkill -P $VIGILANTE >/dev/null 2>&1; kill $VIGILANTE >/dev/null 2>&1' EXIT
fi
# ------------------------------------------------------------------------

# --- ¿QUE navegador? ------------------------------------------------------
# Pau tiene dos Chrome. Este script conduce el del PC de casa; el del portatil
# tiene su propio camino (gateway local, relay 18899) y vive en
# navegador-portatil.sh. Se acepta aqui `--portatil` para que solo haya UN
# nombre que recordar: si te hablan desde el portatil, `navegador.sh --portatil
# open ...` y ya. Lo demas sigue yendo al sobremesa.
if [ "${1:-}" = "--portatil" ]; then
  shift
  exec "$BASE/bin/navegador-portatil.sh" "$@"
fi
# 8/10/2026: el Chrome de Jarvis del ASUS (CDP nativo por \Jarvis\TunelCasa -> 127.0.0.1:19224).
if [ "${1:-}" = "--asus" ]; then
  shift
  exec "$BASE/bin/navegador-portatil.sh" --asus "$@"
fi

# --- ¿POR QUE CAMINO? (14/09/2026) ---------------------------------------
# Por defecto: el CHROME DE JARVIS por CDP (perfil "pc" de OpenClaw). Es un
# Chrome aparte en el PC (C:\Jarvis\chrome-jarvis, puerto 19222) que se habla por
# el protocolo DevTools a traves del tunel jarvis-pc-cdp.service. No depende de
# ningun service worker, ni de emparejamientos, ni del relay 18799 que muere con
# cada reinicio del gateway. Si esta caido, se levanta y se reintenta SOLO.
#
# 02/10/2026 - SIEMPRE EL CHROME DE PAU. Pau: "quita el de jarvis, siempre ha de
# tirar con el mio". Hasta hoy el camino por defecto era el Chrome de JARVIS
# (perfil "pc", CDP en C:\Jarvis\chrome-jarvis) y el suyo habia que pedirlo con
# `--suyo`. Eso le abria en la cara una ventana `about:blank` cada vez que la
# cadena CDP se caia (tarea Jarvis-ChromeCDP), y le dejaba a Jarvis trabajando en
# un navegador sin ninguna de sus sesiones. Invertido: por defecto el SUYO.
# El de Jarvis solo si se pide a proposito con `--jarvis` (o JARVIS_NAV_MODO=pc),
# y la tarea de Windows que lo abria esta DESHABILITADA.
#
# 08/10/2026 - POR DEFECTO, EL CHROME DE JARVIS DEL ASUS. Pau: «estoy harto de "se ha
# caido el navegador"; ponselo al portatil». Desde el 7/10 01:00 la extension del Chrome
# de Pau no enganchaba (y el Chrome de Jarvis del PC estaba apagado desde el 2/10), asi que
# CADA orden sin bandera fallaba. Ahora el camino por defecto es el perfil OpenClaw
# "jarvis" = proxy jarvis-cdp-defecto.service (bin/cdp-defecto.py, 127.0.0.1:19230):
# ASUS 19224 (lo REANIMA solo lanzando \Jarvis\ChromeJarvis) -> Chromium headless del
# servidor 19225 -> Chrome de Jarvis del PC 19222 -> HP 19223. Lo conduce
# navegador-portatil.sh --defecto. El Chrome de Pau sigue con `--suyo`; el de Jarvis del
# PC con `--jarvis`/`--cdp`/`--pc` (o JARVIS_NAV_MODO=pc). JARVIS_NAV_MODO=suyo tambien vale.
# 08/10/2026 noche - `--suyo` = EL CHROME DE JARVIS DEL ASUS. Pau: «el navegador de Jarvis tiene que ser
# el mismo del PC, con todo lo mio», pero viviendo en el ASUS. Ese Chrome (C:\Jarvis\chrome-jarvis) es ya
# el de Pau en contenido (sesion de Google con sincronizacion + sus webs), visible en su sesion, asi que
# `--suyo` (las tareas que usan sus sesiones) va por el camino por
# defecto (ASUS con reanimacion y reservas). La extension del Chrome de Pau en el PC (LEGADO, no engancha
# desde el 7/10) solo con `--extension` o JARVIS_SUYO_LEGADO=1.
MODO=defecto
case "${1:-}" in
  --suyo) shift; if [ "${JARVIS_SUYO_LEGADO:-0}" = "1" ]; then MODO=suyo; else MODO=defecto; fi ;;
  --extension) MODO=suyo; shift ;;
  --cdp|--jarvis|--pc) MODO=pc; shift ;;
  --defecto) MODO=defecto; shift ;;
esac
[ "${JARVIS_NAV_MODO:-}" = "suyo" ] && MODO=suyo
[ "${JARVIS_NAV_MODO:-}" = "pc" ] && MODO=pc
if [ "$MODO" = "defecto" ]; then
  exec "$BASE/bin/navegador-portatil.sh" --defecto "$@"
fi

# =========================================================================
# HIGIENE DE CONTEXTO DEL NAVEGADOR (28/09/2026) - APLICADA Y APAGADA
# =========================================================================
# EL FALLO QUE ARREGLA: lo que un agente deja abierto en el Chrome de Jarvis,
# el turno siguiente se lo cree. Asi le llego a Pau una imagen de Jupiter que
# no venia a cuento (28/09) y un resumen de un documento del trabajo cuando
# preguntaba por el dosier de su academia (15/09). Hoy un
# `snapshot` sobre una pestana ajena entrega el contenido SIN url, SIN titulo y
# SIN aviso: el modelo no tiene forma de saber que no es lo que ha pedido.
#
# DOS PIEZAS, las dos medidas (var/mejoras/verificador-higiene-navegador-2026-09-28.md):
#  1) `navegador.sh limpiar` -> deja el Chrome de JARVIS en about:blank y cierra
#     lo demas. Se llama AL CERRAR TAREA O SUBAGENTE (bin/tarea-gorda.sh), nunca
#     por turno ni tras cada orden.
#  2) toda lectura (tabs/snapshot/util/leer/evaluate) dice DE QUE URL viene, y
#     si esa pestana no la abrio este mismo turno, antepone un aviso.
#
# LO QUE NO SE APLICA, PORQUE SE MIDIO QUE ROMPE: "limpiar al terminar cada
# orden que abrio algo". Con eso, el `snapshot` del propio agente devuelve
# about:blank y la tarea NO ve su pagina ni una sola vez (0 de 3, frente a 3 de
# 3 con solo el subcomando). Esa mitad se queda fuera a proposito: si alguien la
# echa de menos, que lea el paragrafo 4 del informe antes de volver a ponerla.
#
# INTERRUPTOR: APAGADO por defecto, a peticion de Pau (aplicar si, desplegar
# no). Sin JARVIS_NAV_HIGIENE=1 en el entorno este fichero se comporta EXACTA-
# MENTE igual que antes: ni avisa, ni apunta, ni conoce el subcomando `limpiar`.
#   encender (una orden suelta): JARVIS_NAV_HIGIENE=1 navegador.sh limpiar
#   encender del todo:  echo 'export JARVIS_NAV_HIGIENE=1' >> config.env
#   apagar:             sed -i '/JARVIS_NAV_HIGIENE/d' config.env
# A PROPOSITO no se ha escrito en config.env: un cambio "listo pero no activo"
# con el nombre que el sistema ya lee NO esta inactivo (hoy mismo un drop-in de
# systemd se desplego solo porque un tercero reinicio el servicio).
#
# El apunte de "lo que he abierto yo en este turno" vive en un fichero por
# turno. El identificador sale de JARVIS_NAV_TURNO (o JARVIS_TAREA_ID); si no
# hay ninguno se usa el PID del padre, que en la practica es el proceso de la
# tarea.
HIG_ON="${JARVIS_NAV_HIGIENE:-0}"
HIG_DIR="${JARVIS_NAV_HIG_DIR:-$BASE/state/nav-higiene}"
HIG_TURNO="${JARVIS_NAV_TURNO:-${JARVIS_TAREA_ID:-$PPID}}"
HIG_APUNTE="$HIG_DIR/turno-$HIG_TURNO.abiertas"
# El camino rapido (navegador-cdp.py) es un hijo: sin esto veria otro $PPID y
# escribiria el apunte en otro fichero, asi que avisaria de lo que abrio el mismo.
[ "$HIG_ON" = 1 ] && export JARVIS_NAV_TURNO="$HIG_TURNO"
HIG_PY="$BASE/bin/higiene-cdp.py"
HIG_AVISO=""
HIG_CABECERA=""
HIG_SUB=""

hig_norm()    { printf '%s\n' "$1" | sed -e 's/[#?].*$//' -e 's#/$##'; }
hig_apuntar() { [ "$HIG_ON" = 1 ] || return 0; mkdir -p "$HIG_DIR" 2>/dev/null; hig_norm "$1" >> "$HIG_APUNTE" 2>/dev/null || true; }
hig_conoce()  { [ -s "$HIG_APUNTE" ] && grep -qxF "$(hig_norm "$1")" "$HIG_APUNTE"; }
hig_paginas() { python3 "$HIG_PY" paginas 2>/dev/null; }

# Se calcula ANTES de ejecutar la lectura, porque despues la pagina ya puede
# haber cambiado. Es una consulta HTTP al /json/list del propio Chrome: 49 ms
# medidos desde bash, el 1,9 % de una orden que ya cuesta 3 s por la CLI.
hig_calcular_aviso() {   # <subcomando> <hay --tab explicito>
  [ "$HIG_ON" = 1 ] || return 0
  local sub="$1" contab="$2" id url tit n=0 ajenas=0 lista=""
  case "$sub" in tabs|snapshot|util|leer|read|screenshot|evaluate|evaluar) ;; *) return 0 ;; esac
  while IFS=$'\t' read -r id url tit; do
    [ -n "$url" ] || continue
    n=$((n+1))
    if [ "$sub" != tabs ] && [ "$contab" = 0 ] && [ "$n" != 1 ]; then continue; fi
    if [ "$sub" != tabs ] && [ "$n" = 1 ]; then HIG_CABECERA="[pestana leida: $url${tit:+ - $tit}]"; fi
    case "$url" in about:blank|chrome://newtab/) continue ;; esac
    hig_conoce "$url" && continue
    ajenas=$((ajenas+1)); lista="$lista${lista:+, }$url"
  done <<< "$(hig_paginas)"
  [ "$ajenas" -gt 0 ] || return 0
  HIG_AVISO="[ATENCION: esta pestana ya estaba abierta, no la has abierto tu en esta tarea: $lista]
[ Lo que leas ahi NO es necesariamente lo que te han pedido: puede ser de otra tarea o de otro agente. Navega tu a lo que buscas antes de creertelo. ]"
}

# `navegador.sh limpiar`: el estado en que hay que dejar el navegador al cerrar
# tarea o subagente. NUNCA toca el Chrome personal de Pau.
if [ "$HIG_ON" = 1 ] && [ "${1:-}" = "limpiar" ]; then
  if [ "$MODO" = "suyo" ]; then
    echo "limpiar NO se usa en el Chrome personal de Pau: sus pestanas no se tocan." >&2; exit 2
  fi
  python3 "$HIG_PY" limpiar; hig_rc=$?
  rm -f "$HIG_APUNTE" 2>/dev/null
  exit $hig_rc
fi

# --- CAMINO RAPIDO (28/09/2026) -------------------------------------------
# `navegador.sh [--suyo] --rapido leer|evaluar|navegar|tabs`
#
# Todo lo de arriba pasa por `openclaw browser ...`, y esa CLI cuesta ~5 s POR
# ORDEN. Medido hoy en el PC de Pau: `tabs` tardo 4,0-5,0 s tanto en su Chrome
# como en el de Jarvis. O sea que el peaje NO es su navegador: es la CLI. Con
# CDP directo, en su Chrome y sobre la misma pagina, leer el arbol baja de
# 5.222 ms a 462 ms, `evaluate` de 5.664 a 206 y navegar de 6.020 a 385.
#
# Se llega a su Chrome porque el relay de la extension (127.0.0.1:18799) publica
# un endpoint CDP de navegador completo, autenticado con el secreto de
# ~/.openclaw/credentials/browser-extension-relay.secret. Es la misma forma que
# el 19222 del Chrome de Jarvis, solo que con llave. Lo explica entero la
# cabecera de bin/navegador-cdp.py.
#
# Ojo: el camino rapido, TAL Y COMO ESTA ENCENDIDO, solo sabe leer, evaluar,
# navegar y listar. Y solo ve las pestanas COMPARTIDAS con OpenClaw (el grupo
# naranja); una pagina nueva se abre antes con `navegador.sh --suyo open <url>`.
#
# --- PULSAR / ESCRIBIR / RELLENAR POR CDP: APLICADO Y APAGADO (28/09/2026) ---
# Verificado hoy (var/mejoras/verificado-cdp-pulsar-escribir-2026-09-28.md):
# pulsar 6.023 -> 198 ms (30x), escribir 6.350 -> 220 ms (29x), rellenar
# 12.494 -> 214 ms (58x), con 30/30 aciertos de elemento frente a 23/30 del
# camino de la CLI (cuyas `ref` caducan solas y cuesta 12,6 s renovarlas) y
# CERO llamadas a openclaw: el mapa (rol, nombre, nth) -> backendDOMNodeId sale
# entero de `Accessibility.getFullAXTree`.
#
# Pau pidio APLICAR SIN DESPLEGAR, asi que el codigo esta puesto pero el
# interruptor esta APAGADO: sin JARVIS_NAV_CDP_ACCIONES=1 en el entorno,
# pulsar/escribir/rellenar no van por aqui y todo se comporta como ayer.
#   encender (una orden suelta): JARVIS_NAV_CDP_ACCIONES=1 navegador.sh --rapido pulsar --nombre "Aceptar"
#   apagar:                      quitar la variable (no hay nada que revertir)
if [ "${1:-}" = "--rapido" ]; then
  shift
  DEST=pc; [ "$MODO" = "suyo" ] && DEST=suyo
  PY_CDP="$BASE/laya/venv/bin/python"
  case "${1:-}" in
    pulsar|escribir|rellenar)
      if [ "${JARVIS_NAV_CDP_ACCIONES:-0}" != "1" ]; then
        echo "el camino rapido no sabe '$1': las acciones por CDP estan APAGADAS (aplicadas, sin desplegar). Usa el camino de siempre (util + click/type/fill) o enciendelo con JARVIS_NAV_CDP_ACCIONES=1." >&2
        exit 2
      fi
      ARG_MODO=""; [ "$MODO" = "suyo" ] && ARG_MODO="--suyo"
      salida_cdp=$("$PY_CDP" "$BASE/bin/navegador-cdp.py" --destino "$DEST" "$@" 2>&1); rc=$?
      if [ "$rc" -ne 3 ]; then
        printf '%s\n' "$salida_cdp"
        exit "$rc"
      fi
      # REPLIEGUE. El codigo 3 significa exactamente "no he encontrado el
      # elemento y NO he tocado la pagina": por eso es seguro repetir la orden
      # por el camino de siempre. Best-effort, como manda la tecnica; nunca
      # romper. Cualquier otro fallo (ya actuado) sale con otro codigo y NO se
      # repite, que pulsar dos veces el mismo boton es peor que no pulsarlo.
      objetivos=$(printf '%s\n' "$salida_cdp" | sed -n 's/^REPLIEGUE //p' | tail -1)
      printf '%s\n' "$salida_cdp" | grep -v '^REPLIEGUE ' >&2
      [ -n "$objetivos" ] || exit "$rc"
      # `log()` todavia no existe en este punto del script (se define mas
      # abajo, con el resto de la maquinaria de reparacion): se deja la huella
      # a mano, que el repliegue hay que poder verlo en el historico.
      echo "[$(date '+%F %T')] acciones CDP: repliegue al camino de la CLI ($objetivos)" \
        >> "$BASE/logs/navegador.log" 2>/dev/null || true
      echo "(repliegue al camino de siempre: el mapa AX no ha dado con el elemento)" >&2
      snap=$("$0" $ARG_MODO snapshot 2>&1) || true
      ordenes=$(printf '%s' "$snap" | "$PY_CDP" "$BASE/bin/navegador-cdp.py" refs "$objetivos"); rc2=$?
      if [ "$rc2" -ne 0 ] || [ -z "$ordenes" ]; then
        echo "no encontrado ni por CDP ni en el snapshot de la CLI" >&2
        exit 4
      fi
      est=0
      while IFS= read -r linea; do
        [ -n "$linea" ] || continue
        IFS=$'\t' read -r -a orden <<< "$linea"
        "$0" $ARG_MODO "${orden[@]}" || est=$?
      done <<< "$ordenes"
      exit "$est"
      ;;
  esac
  # Sin `exec`: asi se dispara el trap EXIT de arriba y se lleva por delante al
  # vigilante de los 70 s. Con `exec` el vigilante quedaba huerfano mandando un
  # TERM a un PID que ya no existe.
  "$PY_CDP" "$BASE/bin/navegador-cdp.py" --destino "$DEST" "$@"
  exit $?
fi

# `toca <x> <y>` = clic por COORDENADAS del viewport, para lo que no tiene
# elemento al que agarrarse (un lienzo, un mapa, un visor de PDF). Es el mismo
# `click-coords`, con nombre en cristiano y coordenadas posicionales (con
# --x/--y contesta 'does not recognize option "--x"').
if [ "${1:-}" = "toca" ]; then
  shift
  set -- click-coords "$@"
fi

PERFIL="--browser-profile chrome"
[ "$MODO" = "pc" ] && PERFIL="--browser-profile pc"
JC_HOME_BIN=${JC_HOME:-$HOME/jarvis-control}/bin
# `util` = snapshot filtrado a lo accionable (ver el bloque MODO_UTIL del final)
if [ "${1:-}" = "util" ]; then
  MODO_UTIL=1; export MODO_UTIL
  set -- snapshot "${@:2}"
fi
LOG=$BASE/logs/navegador.log
mkdir -p "$(dirname "$LOG")"
log() { echo "[$(date '+%F %T')] $*" >> "$LOG"; }

pc_vivo()    { ping -c1 -W2 "$PC_IP" >/dev/null 2>&1; }
relay_vivo() { ss -ltn 2>/dev/null | grep -q '127.0.0.1:18799'; }
ssh_pc()     { timeout 25 ssh -i $HOME/.ssh/jarvis_pc -o IdentitiesOnly=yes \
                 -o BatchMode=yes -o ConnectTimeout=8 -o StrictHostKeyChecking=accept-new \
                 -p "$PC_SSH_PORT" "${PC_USER}@${PC_IP}" "$@" 2>/dev/null; }
# 17/09/2026 - EL CHROME DE PAU, NO "UN" CHROME. Desde el 14/09 en el PC hay DOS
# Chrome: el de Jarvis por CDP (C:\Jarvis\chrome-jarvis, arranca con
# --user-data-dir) y el PERSONAL de Pau (--profile-directory="Profile 14"), que
# es el unico que lleva la extension y su sesion de LinkedIn. El sondeo de antes
# (`tasklist | findstr chrome.exe`) no distinguia uno de otro: con el de Jarvis
# vivo y el de Pau cerrado decia que si, asi que `asegurar` SE SALTABA el paso de
# abrirlo y se quedaba reviviendo un service worker de un Chrome que no existia
# hasta agotar el tope. Medido hoy: la tanda de las 10:00 murio a los 71 s con el
# Chrome de Pau cerrado y 8 procesos del de Jarvis en marcha.
# OJO con el `Name -eq 'chrome.exe'`: sin el, la consulta SE CUENTA A SI MISMA.
# La linea de comandos del cmd.exe/powershell.exe que la ejecuta contiene el
# propio patron, asi que devolvia 2 con el Chrome de Pau CERRADO y el sondeo
# volvia a mentir igual que el viejo. Filtrar por nombre de proceso lo deja en 0.
chrome_vivo() {
  ssh_pc "powershell -NoProfile -Command \"@(Get-CimInstance Win32_Process | Where-Object { \$_.Name -eq 'chrome.exe' -and \$_.CommandLine -match 'profile.directory' }).Count\"" | grep -qE '^[1-9]'
}
# PRUEBA DE VERDAD. La de antes (`tabs | grep -qv 'No tabs'`) daba por bueno
# cualquier ERROR: si `tabs` devolvia "GatewayClientRequestError...", como eso no
# es la cadena 'No tabs', el grep decia que si habia pestanas. Mentia justo
# cuando el navegador estaba roto.
ULTIMO_TABS=""
# 14/09/2026 - `tabs` TAMBIEN MIENTE. Con la extension DESCONECTADA del relay no
# da error: contesta "No tabs (browser closed or no targets)" con salida 0. Asi
# el mantenedor y el vigilante daban por sano un navegador que llevaba horas sin
# extension (35 `browser.request` fallidos en 3 h). La prueba de conexion buena
# es `status --json` -> "running": true, que para el perfil de extension
# significa "hay una extension enganchada al relay".
ext_conectada() {
  timeout ${STATUS_TIMEOUT:-15} $OPENCLAW browser --browser-profile chrome status --json 2>/dev/null | grep -q '"running": *true'
}
tabs_ok() {
  ULTIMO_TABS=$(timeout ${TABS_TIMEOUT:-25} $OPENCLAW browser $PERFIL tabs 2>&1)
  case "$ULTIMO_TABS" in
    *"timed out"*|*GatewayClientRequestError*|*"not connected"*|*"not running"*|*ECONNREFUSED*) return 1 ;;
    *"No tabs"*) ext_conectada || { ULTIMO_TABS="extension is not connected (No tabs + status running=false)"; return 1; } ;;
  esac
  [ -n "$ULTIMO_TABS" ]
}

# Reengancha la extension y ESPERA a que el relay la vea (no un sleep a ojo).
# Con el respaldo de emparejamiento de la extension 2.1.0 un service worker
# nuevo conecta en 1-3 s; se dan hasta 40 s por si Chrome tarda en relanzarlo.
reconectar_extension() {
  ext_conectada && return 0
  # La extension se reengancha SOLA en 1-10 s tras un corte de tunel o relay.
  # Matarla en ese hueco la vuelve a tirar (visto el 14/09 15:22: reconecto a
  # las :11 y el mantenedor la mato a las :15). Primero se le da ese margen.
  for _ in 1 2 3; do sleep 3; ext_conectada && { log "la extension se reengancho sola"; return 0; }; done
  log "extension desconectada del relay: revivo su service worker y espero a que conecte"
  revivir_extension
  local fin=$(( $(date +%s) + ${1:-40} ))
  while [ "$(date +%s)" -lt "$fin" ]; do
    sleep 3
    if ext_conectada; then log "extension reconectada al relay"; return 0; fi
  done
  log "la extension NO ha vuelto a conectar en ${1:-40} s"
  return 1
}

# Mata los service workers de extensiones de Chrome; Chrome los relanza solo.
# Es el equivalente a pulsar "recargar" en chrome://extensions, pero sin tocar
# las pestanas ni la sesion de Pau.
# CERROJO. Reparar el navegador es destructivo (mata service workers, reinicia
# el relay). Si dos reparaciones se solapan, una tumba lo que la otra acaba de
# levantar y el navegador se queda parpadeando: el 31/8 se recupero a las
# 16:53:27 y volvio a caer 22 s despues, porque el temporizador de salud y una
# prueba a mano estaban reparando a la vez. Una cada vez.
LOCK="$BASE/state/navegador.lock"
lock_reparacion() {
  mkdir -p "$(dirname "$LOCK")" 2>/dev/null
  exec 9>"$LOCK" 2>/dev/null || return 0
  if ! flock -w 200 9; then
    log "otro proceso lleva mas de 200 s reparando el navegador: no me meto"
    return 1
  fi
  return 0
}

revivir_extension() {
  "$BASE/bin/pc-ctl.sh" exec 'Get-CimInstance Win32_Process | Where-Object { $_.Name -like "chrome*" -and $_.CommandLine -like "*extension-process*" } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -EA SilentlyContinue }' >/dev/null 2>&1
}

# =========================================================================
# CAMINO CDP (14/09/2026) - el Chrome de Jarvis
# =========================================================================
# Cadena: PC encendido -> Chrome de Jarvis (tarea Jarvis-ChromeCDP, puerto
# 19222 en el loopback del PC) -> tunel jarvis-pc-cdp.service (19222 aqui).
# Cada eslabon se comprueba por separado, asi se repara SOLO el que falla.
CDP_PUERTO=19222
CDP_LOCK="$BASE/state/navegador-cdp.lock"
cdp_vivo() {   # desde el servidor, a traves del tunel
  curl -sf --max-time 4 "http://127.0.0.1:$CDP_PUERTO/json/version" 2>/dev/null | grep -q webSocketDebuggerUrl
}
cdp_en_pc() {  # en el propio PC, sin tunel
  ssh_pc "powershell -NoProfile -Command \"try { (Invoke-RestMethod http://127.0.0.1:$CDP_PUERTO/json/version -TimeoutSec 4).Browser } catch {}\"" | grep -q Chrome
}
tunel_cdp_reiniciar() {
  systemctl --user restart jarvis-pc-cdp.service 2>/dev/null
  local _; for _ in $(seq 1 12); do sleep 1; cdp_vivo && return 0; done
  return 1
}
asegurar_cdp() {   # asegurar_cdp [segundos]  -> 0 si CDP responde al acabar
  cdp_vivo && return 0
  mkdir -p "$(dirname "$CDP_LOCK")" 2>/dev/null
  exec 7>"$CDP_LOCK" 2>/dev/null
  flock -w 45 7 || { log "CDP: otro proceso lleva 45 s reparando"; cdp_vivo; return $?; }
  cdp_vivo && { flock -u 7; return 0; }
  local fin=$(( $(date +%s) + ${1:-50} )) vuelta=0 r=1
  while [ "$(date +%s)" -lt "$fin" ]; do
    vuelta=$((vuelta+1))
    if ! pc_vivo; then
      if [ "$vuelta" = 1 ]; then
        log "CDP: el PC no responde: WoL"
        "$BASE/bin/wake-pc.sh" >/dev/null 2>&1 || true
      fi
      sleep 3; continue
    fi
    if cdp_en_pc; then
      # Chrome sano en el PC: el eslabon roto es el tunel
      log "CDP: Chrome de Jarvis responde en el PC pero no por el tunel: rehago jarvis-pc-cdp"
      tunel_cdp_reiniciar && { r=0; break; }
    else
      log "CDP: el Chrome de Jarvis no responde en el PC: lo (re)lanzo (tarea Jarvis-ChromeCDP)"
      ssh_pc 'schtasks /run /tn Jarvis-ChromeCDP' >/dev/null 2>&1
      local _
      for _ in $(seq 1 20); do
        sleep 1
        cdp_vivo && { r=0; break 2; }
      done
      systemctl --user is-active -q jarvis-pc-cdp.service || systemctl --user restart jarvis-pc-cdp.service
    fi
    sleep 2
  done
  [ "$r" = 0 ] && log "CDP: recuperado (vuelta $vuelta)" || log "CDP: NO recuperado en ${1:-50} s"
  flock -u 7
  return $r
}

# --- ALARMA (14/09/2026) ----------------------------------------------------
# Se avisa a Pau SOLO si el navegador lleva mas de 10 minutos sin poder
# recuperarse, UNA vez, y una segunda cuando vuelve. Un fallo suelto que se
# arregla solo no es noticia. Si no ha habido ningun fallo en 5 min, el reloj se
# pone a cero (p.ej. el PC estuvo apagado y no se probo).
CAIDO_DESDE="$BASE/state/navegador-caido-desde"
CAIDO_AVISADO="$BASE/state/navegador-caido-avisado"
alarma_ok() {
  [ -f "$CAIDO_DESDE" ] || return 0
  if [ -f "$CAIDO_AVISADO" ]; then
    local min=$(( ( $(date +%s) - $(cat "$CAIDO_DESDE" 2>/dev/null || date +%s) ) / 60 ))
    "${AVISAR_BIN:-$BASE/bin/avisar.sh}" recuperado "El navegador de Jarvis vuelve a funcionar (ha estado ${min} min caido)." --clave navegador-cdp-recuperado >/dev/null 2>&1 || true
    log "ALARMA: aviso de recuperado enviado"
  fi
  rm -f "$CAIDO_DESDE" "$CAIDO_AVISADO"
}
alarma_fallo() {   # alarma_fallo "<motivo>"
  local ahora; ahora=$(date +%s)
  if [ -f "$CAIDO_DESDE" ] && [ $(( ahora - $(stat -c %Y "$CAIDO_DESDE") )) -gt 300 ] && [ ! -f "$CAIDO_AVISADO" ]; then
    rm -f "$CAIDO_DESDE"
  fi
  if [ ! -f "$CAIDO_DESDE" ]; then echo "$ahora" > "$CAIDO_DESDE"; else touch "$CAIDO_DESDE"; fi
  local desde; desde=$(cat "$CAIDO_DESDE")
  if [ $(( ahora - desde )) -ge 600 ] && [ ! -f "$CAIDO_AVISADO" ]; then
    "${AVISAR_BIN:-$BASE/bin/avisar.sh}" caida "Jarvis lleva $(( (ahora - desde) / 60 )) min sin navegador y no ha conseguido recuperarlo solo. Ultimo fallo: ${1:-desconocido}. Mira: navegador.sh doctor" --clave navegador-cdp-caido >/dev/null 2>&1 || true
    echo "$ahora" > "$CAIDO_AVISADO"
    log "ALARMA: aviso de caida enviado (${1:-})"
  fi
}

# Si no se pueden enumerar las pestanas, el navegador NO esta bien: se intenta
# recuperar de menos a mas invasivo antes de rendirse.
reparar_enumeracion() {
  tabs_ok && return 0
  lock_reparacion || return 1
  # otro pudo haberlo arreglado mientras esperabamos el cerrojo
  tabs_ok && { log "lo habia arreglado otro mientras esperaba"; return 0; }
  log "tabs falla ('$(printf '%s' "$ULTIMO_TABS" | head -1 | cut -c1-90)'): intento recuperar"

  # ORDEN: primero lo que arregla el fallo real y es rapido. Antes el reinicio
  # del relay iba delante y podia comerse hasta 5 minutos, asi que el paso que
  # de verdad cura (revivir la extension) NO SE LLEGABA A EJECUTAR NUNCA: en el
  # log solo aparecia "reinicio el relay" y vuelta a empezar.

  # (a) reintento simple: a veces es un tropiezo puntual
  sleep 2; tabs_ok && { log "recuperado al reintentar"; return 0; }

  # (b) LA QUE CURA: revivir la extension. El sintoma es que el WebSocket a /cdp
  #     CONECTA y luego nadie contesta (socket vivo, protocolo muerto): el
  #     service worker de la extension esta dormido o zombi. Se matan los
  #     procesos de extensiones y Chrome los relanza solo. NO cierra ninguna
  #     pestana de Pau ni toca su sesion.
  log "revivo la extension (service workers de extensiones de Chrome)"
  revivir_extension
  # Tras revivirla, la extension tarda en REENGANCHARSE al relay (se vio en
  # vivo: a los 8 s el comando aun daba "extension is not connected to the
  # relay", y a los 30 s iba). Se espera a que vuelva, no un sleep a ojo.
  for _ in $(seq 1 10); do
    sleep 4
    if tabs_ok; then log "recuperado reviviendo la extension"; return 0; fi
  done

  # (c) si aun asi no va, el eslabon roto esta mas abajo: tunel/relay
  log "sigue sin ir: reinicio el relay"
  systemctl --user restart jarvis-pc-relay.service 2>/dev/null || true
  sleep 8
  for _ in 1 2 3 4 5; do
    timeout 20 $OPENCLAW browser $PERFIL tabs >/dev/null 2>&1 || true
    relay_vivo && break
    sleep 2
  done
  sleep 3
  tabs_ok && { log "recuperado reiniciando el relay"; return 0; }

  # (d) y si tampoco, revivir otra vez ya con el relay nuevo
  log "ultimo intento: relay nuevo + extension revivida"
  revivir_extension
  for _ in $(seq 1 10); do
    sleep 4
    if tabs_ok; then log "recuperado con relay nuevo + extension revivida"; return 0; fi
  done

  # (e) rendirse, diciendo exactamente que pasa
  case "$ULTIMO_TABS" in
    *"connectOverCDP"*)
      log "la extension no responde CDP y no ha revivido"
      echo "ERROR: la extension de Chrome no contesta al protocolo CDP (el socket" >&2
      echo "       conecta pero nadie responde). He intentado revivirla sin exito." >&2
      echo "       Ultimo recurso, con Pau delante: recargar la extension en" >&2
      echo "       chrome://extensions, o reiniciar Chrome." >&2
      ;;
    *"page enumeration timed out after"*)
      TOPE=$(printf '%s' "$ULTIMO_TABS" | grep -o "after [0-9]*ms" | head -1)
      log "la enumeracion se cuelga ($TOPE)"
      echo "ERROR: el navegador responde pero NO se pueden enumerar las pestanas" >&2
      echo "       ($TOPE). Suele ser la extension dormida; no ha revivido." >&2
      ;;
    *) echo "ERROR: no he podido enumerar las pestanas: $(printf '%s' "$ULTIMO_TABS" | head -2)" >&2 ;;
  esac
  return 1
}

asegurar() {
  lock_reparacion || return 1
  # 1. PC encendido
  if ! pc_vivo; then
    log "PC apagado: lanzando WoL"
    "$BASE/bin/wake-pc.sh" >/dev/null 2>&1 || true
    for _ in $(seq 1 "${BOOT_TIMEOUT:-180}"); do sleep 1; pc_vivo && break; done
    pc_vivo || { log "el PC no desperto"; return 1; }
    log "PC despierto"
    sleep 20   # margen para que Windows arranque servicios y sshd
  fi

  # 2. Chrome abierto (si no, lo abro)
  # 02/10/2026: PREGUNTAR DOS VECES. `chrome_vivo` va por SSH+PowerShell; si esa
  # consulta caduca devuelve vacio, que aqui se leia como "Chrome cerrado" y se
  # lanzaba la tarea Jarvis-Chrome... que abre OTRA ventana de su Chrome en
  # about:blank. Pau lo vio dos veces hoy ("desde mi sesion estas abriendo un
  # navegador sin sesion"). Un falso negativo no puede costarle una ventana.
  if ! chrome_vivo; then sleep 2; fi
  if ! chrome_vivo; then
    log "Chrome cerrado (dos comprobaciones): lo abro"
    # 13/09/2026: antes era `cmd /c start "" chrome`, que abre el Chrome PELADO:
    # sin --load-extension y en el perfil que toque. Resultado medido: Chrome
    # vivo, extension ausente y este script reparando en bucle ("connectOverCDP
    # Timeout") sin decir nunca la verdad. La tarea Jarvis-Chrome llama a
    # abrir-chrome.ps1, que es el unico sitio con la forma correcta de abrirlo.
    ssh_pc 'schtasks /run /tn Jarvis-Chrome' >/dev/null 2>&1 || true
    for _ in $(seq 1 20); do sleep 2; chrome_vivo && break; done
    chrome_vivo || log "aviso: no pude confirmar que Chrome este abierto"
  fi

  # 3. Tunel SSH del relay
  if ! pgrep -f 'ssh -N .*18799' >/dev/null 2>&1; then
    log "tunel del relay caido: reinicio jarvis-pc-relay"
    systemctl --user restart jarvis-pc-relay.service
    sleep 8
  fi

  # 4. Listener del relay (lo crea el gateway al primer uso)
  if ! relay_vivo; then
    log "relay 18799 caido: lo levanto"
    for _ in $(seq 1 10); do
      timeout 30 $OPENCLAW browser $PERFIL tabs >/dev/null 2>&1 || true
      relay_vivo && break
      sleep 2
    done
    relay_vivo || { log "no se pudo levantar el relay"; return 1; }
    log "relay levantado"
  fi

  # 5. La extension tarda unos segundos en reconectar por el tunel despues de
  #    que renazca el listener. Sin esperarla, el comando falla con
  #    "extension is not connected" aunque el relay ya este vivo.
  # 5. La extension tarda unos segundos en reengancharse por el tunel. Y OJO:
  #    "OK browser: running" NO basta. El doctor decia eso mientras `tabs`
  #    caducaba, que es como decir que el coche esta bien porque enciende la
  #    radio. La prueba es poder ENUMERAR PESTANAS.
  for _ in $(seq 1 10); do
    tabs_ok && return 0
    sleep 2
  done
  reparar_enumeracion && return 0
  log "el navegador NO esta operativo: no se pueden enumerar pestanas"
  return 1
}

# --- Ordenes de servicio del camino CDP -----------------------------------
pc_tabs_ok() {
  ULTIMO_TABS=$(timeout ${TABS_TIMEOUT:-25} $OPENCLAW browser --browser-profile pc tabs 2>&1); local rc=$?
  [ $rc -eq 0 ] || return 1
  case "$ULTIMO_TABS" in
    *"timed out"*|*GatewayClientRequestError*|*"not reachable"*|*"not running"*|*ECONNREFUSED*|*Error:*) return 1 ;;
    *"No tabs"*) cdp_vivo || return 1 ;;   # con Chrome cerrado tambien dice "No tabs"
  esac
  return 0
}
if [ "$MODO" = "pc" ]; then
  case "${1:-}" in
    doctor)
      echo "Camino: Chrome de Jarvis por CDP (perfil pc, 127.0.0.1:$CDP_PUERTO)"
      pc_vivo && echo "  PC ............ encendido" || echo "  PC ............ NO RESPONDE"
      cdp_en_pc && echo "  Chrome Jarvis . responde en el PC" || echo "  Chrome Jarvis . NO responde en el PC (tarea Jarvis-ChromeCDP)"
      systemctl --user is-active -q jarvis-pc-cdp.service && echo "  tunel ......... activo" || echo "  tunel ......... CAIDO (jarvis-pc-cdp.service)"
      cdp_vivo && echo "  CDP servidor .. responde" || echo "  CDP servidor .. NO responde"
      if pc_tabs_ok; then echo "VEREDICTO: navegador OPERATIVO"; exit 0; fi
      echo "VEREDICTO: navegador NO OPERATIVO: $(printf '%s' "$ULTIMO_TABS" | head -1)"; exit 1 ;;
    --probar)
      if cdp_vivo && pc_tabs_ok; then alarma_ok; exit 0; fi
      cdp_vivo || ULTIMO_TABS="CDP 127.0.0.1:$CDP_PUERTO no responde"
      alarma_fallo "sonda: $(printf '%s' "$ULTIMO_TABS" | head -1 | cut -c1-120)"; exit 1 ;;
    --asegurar)
      if asegurar_cdp 55 && pc_tabs_ok; then alarma_ok; echo "navegador listo"; exit 0; fi
      cdp_vivo || ULTIMO_TABS="CDP 127.0.0.1:$CDP_PUERTO no responde tras reparar"
      alarma_fallo "asegurar: $(printf '%s' "$ULTIMO_TABS" | head -1 | cut -c1-120)"
      echo "no se pudo preparar el navegador" >&2; exit 1 ;;
    abrir-para-login)
      # 14/09/2026. Para que Pau inicie sesion UNA vez en el Chrome de Jarvis
      # (Gmail, LinkedIn, Amazon...) SIN copiar cookies de su Chrome personal:
      # abre las paginas de login en pestanas del Chrome de Jarvis y pone esa
      # ventana delante en su escritorio. Lo que Pau teclee se queda en el perfil
      # C:\Jarvis\chrome-jarvis y a partir de ahi Jarvis ya entra con su sesion.
      # SOLO a peticion de Pau y con Pau delante: le cambia la ventana activa.
      # Uso: navegador.sh abrir-para-login [url ...]   (sin urls: las tres de siempre)
      shift
      [ $# -gt 0 ] || set -- "https://accounts.google.com/ServiceLogin?continue=https://mail.google.com/mail/" \
                             "https://www.linkedin.com/login" \
                             "https://www.amazon.es/ap/signin?openid.pape.max_auth_age=0&openid.return_to=https%3A%2F%2Fwww.amazon.es%2F&openid.identity=http%3A%2F%2Fspecs.openid.net%2Fauth%2F2.0%2Fidentifier_select&openid.assoc_handle=esflex&openid.mode=checkid_setup&openid.claimed_id=http%3A%2F%2Fspecs.openid.net%2Fauth%2F2.0%2Fidentifier_select&openid.ns=http%3A%2F%2Fspecs.openid.net%2Fauth%2F2.0"
      asegurar_cdp 50 || { echo "NAVEGADOR NO DISPONIBLE: el Chrome de Jarvis no responde" >&2; exit 1; }
      log "abrir-para-login: $# pestanas"
      for u in "$@"; do
        timeout 25 $OPENCLAW browser --browser-profile pc open "$u" >/dev/null 2>&1 \
          && echo "abierta: $u" || echo "NO se ha podido abrir: $u" >&2
      done
      if "$BASE/bin/pc-ctl.sh" chrome_jarvis_delante; then
        echo "Listo: la ventana del Chrome de Jarvis esta delante en el PC. Pau inicia sesion en cada pestana (marcar mantener sesion) y la puede minimizar al acabar; NO la cierre."
        exit 0
      fi
      echo "Pestanas abiertas, pero no he podido traer la ventana al frente (sesion bloqueada o pantalla apagada)." >&2
      exit 1 ;;
    --revivir|--reiniciar-chrome)
      # Reinicio DURO del Chrome de Jarvis (solo el suyo, nunca el de Pau).
      log "CDP: reinicio del Chrome de Jarvis pedido a mano"
      ssh_pc 'powershell -NoProfile -ExecutionPolicy Bypass -File C:\Jarvis\Jarvis-ChromeCDP.ps1 -Reiniciar' >/dev/null 2>&1
      asegurar_cdp 40 && pc_tabs_ok && { echo "navegador listo"; exit 0; }
      echo "el Chrome de Jarvis no ha vuelto" >&2; exit 1 ;;
  esac
fi

# `navegador.sh doctor`: el del openclaw, mas el veredicto de verdad. Antes se
# podia leer "OK browser: running" y "FAIL tabs" en la misma pantalla y quedarte
# con lo primero.
if [ "${1:-}" = "doctor" ]; then
  timeout 60 $OPENCLAW browser $PERFIL doctor 2>&1
  echo "---"
  if tabs_ok; then
    case "$ULTIMO_TABS" in
      *"No tabs"*) echo "VEREDICTO: navegador OPERATIVO (enumera bien; 0 pestanas enganchadas ahora mismo, 'open' crea una)" ;;
      *)           echo "VEREDICTO: navegador OPERATIVO ($(printf '%s' "$ULTIMO_TABS" | grep -c "^[0-9]") pestanas controlables)" ;;
    esac
    exit 0
  else
    echo "VEREDICTO: navegador NO OPERATIVO — no se pueden enumerar las pestanas."
    echo "           Sin esto no se puede hacer NADA en el navegador, diga lo que"
    echo "           diga el 'OK browser: running' de arriba."
    printf '%s\n' "$ULTIMO_TABS" | head -2 | sed 's/^/           /'
    exit 1
  fi
fi

# `--probar`: sonda RAPIDA y silenciosa, sin reparar nada. Para el vigilante de
# salud, que no puede quedarse colgado esperando.
if [ "${1:-}" = "--probar" ]; then
  tabs_ok && exit 0 || exit 1
fi

[ "${1:-}" = "--asegurar" ] && { asegurar && echo "navegador listo" || { echo "no se pudo preparar el navegador" >&2; exit 1; }; exit 0; }

# `--revivir`: SOLO el paso que cura, sin la ronda de comprobaciones de
# `--asegurar`, pero ESPERANDO a ver si funciona. Antes esto mataba los procesos
# de extension y contestaba "extension revivida" en dos segundos, sin mirar si la
# extension volvia: quien lo llamaba se quedaba con un "ok" que no significaba
# nada. Ahora se espera a poder enumerar pestanas, que es la unica prueba buena.
# Reescrito el 11/09/2026 porque el camino largo no llegaba nunca.
# Medido ese dia: cada `tabs` con la extension dormida tarda 22 s en fallar (9 s
# de CDP mas reintentos), y `asegurar` hace hasta DIEZ antes de plantearse
# revivir la extension: 240 s solo en ese paso, con lo que el `timeout` de quien
# llama siempre mataba el script antes de tocar lo que arregla. A mano, matar
# los procesos de extension y esperar ~35 s dejo el navegador operativo a la
# primera. Eso es exactamente lo que hace esto y nada mas.
if [ "${1:-}" = "--revivir" ]; then
  tabs_ok && { echo "el navegador ya iba"; exit 0; }
  log "revivo la extension (--revivir)"
  revivir_extension
  for _ in $(seq 1 8); do
    sleep 5
    tabs_ok && { log "recuperado reviviendo la extension (--revivir)"; echo "navegador listo"; exit 0; }
  done
  echo "la extension no ha vuelto" >&2
  exit 1
fi

# Cuanto puede tardar como MUCHO en contestar. Antes eran 120 s por intento y
# hasta 3 intentos: seis minutos para decir que no. Y quien llama a esto casi
# siempre es el agente, cuyo turno se muere a los 120 s de silencio del modelo.
# Resultado medido el 1/09 con el encargo de los FreeBuds: `open` llevaba 2m52s
# colgado, el turno del agente moria, el agente reiniciaba el plan, y se quedaba
# en bucle ("Voy con ello, Señor. Reanudo la busqueda" quince veces, 30 llamadas
# y ni un resultado). Una herramienta que tarda seis minutos en fallar es peor
# que una que falla en veinte segundos: el agente puede reaccionar a un "no",
# pero no puede hacer nada mientras espera.
# JARVIS_NAV_TIMEOUT y JARVIS_NAV_INTENTOS lo suben si hace falta a mano.
T_INTENTO="${JARVIS_NAV_TIMEOUT:-25}"
N_INTENTOS="${JARVIS_NAV_INTENTOS:-2}"

# Una sola orden CDP a la vez. Varias llamadas simultaneas contra la extension
# comparten la sesion y provocan `Session with given id not found` o que un
# agente actue en la pestana que acaba de enfocar otro.
OP_LOCK="$BASE/state/navegador-operacion.lock"
exec 8>"$OP_LOCK"
if ! flock -w 35 8; then
  echo "NAVEGADOR OCUPADO: otro agente lleva mas de 35 s usando el canal." >&2
  exit 75
fi

# =========================================================================
# FLUJO PRINCIPAL DEL CAMINO CDP (14/09/2026)
# =========================================================================
# Regla: si el navegador se ha caido, el agente NO se entera. Se repara el
# eslabon roto (Chrome o tunel) y se repite la orden. Solo se devuelve error si
# (a) es un error DE LA ORDEN (ref caducada, opcion mal escrita...), que no se
# repite para no hacer dos clics, o (b) no hay forma de recuperarlo en ~1 min.
if [ "$MODO" = "pc" ]; then
  T_INTENTO="${JARVIS_NAV_TIMEOUT:-25}"
  es_corte() {   # la salida huele a conexion rota (no a error de la orden)
    printf '%s' "$1" | grep -qiE 'ECONNREFUSED|ECONNRESET|socket hang up|has been closed|disconnected|not reachable|not running|connectOverCDP|Target closed|WebSocket|browser closed|fetch failed|No tabs'
  }
  es_error_de_orden() {
    printf '%s' "$1" | grep -qiE 'Unknown ref|not found or not visible|does not recognize option|navigation blocked by policy|unknown command|missing required|too many arguments|strict mode violation'
  }
  ejecutar() { salida=$(timeout "$T_INTENTO" $OPENCLAW browser --browser-profile pc "$@" 2>&1); estado=$?; }
  # OJO: con el Chrome de Jarvis CERRADO, `tabs` contesta "No tabs (browser closed
  # or no targets)" con salida 0 (medido el 14/09 16:04). "No tabs" solo es bueno
  # si CDP responde de verdad.
  bien() {
    [ "$estado" -eq 0 ] || return 1
    printf '%s' "$salida" | grep -qiE 'GatewayClientRequestError|ECONNREFUSED|not reachable' && return 1
    if printf '%s' "$salida" | grep -qi 'No tabs'; then cdp_vivo || return 1; fi
    return 0
  }

  if [ "$HIG_ON" = 1 ]; then
    HIG_SUB="${1:-}"; [ "${MODO_UTIL:-0}" = "1" ] && HIG_SUB=util
    HIG_CONTAB=0; case " $* " in *" --tab "*|*" --pestana "*) HIG_CONTAB=1 ;; esac
    hig_calcular_aviso "$HIG_SUB" "$HIG_CONTAB"
  fi

  cdp_vivo || asegurar_cdp 40 || true
  ejecutar "$@"
  intento=0
  while ! bien && [ $intento -lt 3 ]; do
    es_error_de_orden "$salida" && break
    intento=$((intento+1))
    if cdp_vivo; then
      # Chrome contesta: o la conexion guardada de OpenClaw quedo rota por un
      # corte (se rehace sola al repetir), o es un error real de la orden.
      es_corte "$salida" || [ "$estado" -eq 124 ] || break
      log "CDP: intento $intento fallo con Chrome vivo ('$(printf '%s' "$salida" | head -1 | cut -c1-90)'): repito"
      sleep 1
    else
      log "CDP: intento $intento fallo y CDP no responde ('$(printf '%s' "$salida" | head -1 | cut -c1-90)'): reparo"
      asegurar_cdp 40 || break
    fi
    ejecutar "$@"
  done
  if bien; then
    alarma_ok
    # apunta lo que ESTE turno ha abierto, para no avisar de lo propio
    if [ "$HIG_ON" = 1 ]; then
      case "$HIG_SUB" in
        open|navigate|navegar|goto)
          for hig_a in "$@"; do case "$hig_a" in http://*|https://*) hig_apuntar "$hig_a" ;; esac; done
          while IFS=$'\t' read -r _hi hu _ht; do [ -n "$hu" ] && hig_apuntar "$hu"; break; done <<< "$(hig_paginas)"
          ;;
      esac
    fi
  elif ! cdp_vivo; then
    alarma_fallo "$(printf '%s' "$salida" | head -1 | cut -c1-120)"
    # Ultimo recurso: el Chrome personal de Pau por la extension, si esta enganchada.
    if ext_conectada; then
      log "CDP irrecuperable: uso el respaldo (extension en el Chrome de Pau)"
      salida=$(timeout "$T_INTENTO" $OPENCLAW browser --browser-profile chrome "$@" 2>&1); estado=$?
      [ $estado -eq 0 ] && salida="(respaldo: Chrome personal de Pau por la extension)"$'\n'"$salida"
    fi
  fi
  if ! bien && [ $estado -ne 0 ] && ! es_error_de_orden "$salida"; then
    echo "$salida"
    echo "NAVEGADOR NO DISPONIBLE: el Chrome de Jarvis no responde y no he podido recuperarlo en ~1 min. Dilo y prueba otra via (web_search, o pedirselo a Pau)." >&2
    exit $estado
  fi
  [ -n "$HIG_AVISO" ]    && printf '%s\n' "$HIG_AVISO"
  [ -n "$HIG_CABECERA" ] && printf '%s\n' "$HIG_CABECERA"
  if [ "${MODO_UTIL:-0}" = "1" ] && [ $estado -eq 0 ]; then
    printf '%s\n' "$salida" | python3 "$JC_HOME_BIN/util-snapshot.py"; exit 0
  fi
  printf '%s\n' "$salida"
  exit $estado
fi

# Camino rapido solo si toda la cadena basica esta viva. Antes bastaba con que
# el relay estuviera escuchando; si Chrome estaba cerrado, se intentaba hablar
# con una extension inexistente y la recuperacion nunca abria Chrome.
if ! pc_vivo || ! chrome_vivo || ! relay_vivo; then asegurar || exit 1; fi

salida=$(timeout "$T_INTENTO" $OPENCLAW browser $PERFIL "$@" 2>&1)
estado=$?
# Un fallo tipico es que el relay se cayera entre medias: reparar y reintentar UNA vez.
for intento in $(seq 1 "$N_INTENTOS"); do
  # "No tabs" NO es un error: significa que no hay pestana adjunta, y la
  # respuesta es `open`, como dice TOOLS.md. Estaba en la lista de fallos, asi
  # que cada `tabs` sin pestana disparaba una reparacion completa: 70 s para
  # devolver algo que el comando ya habia contestado bien en 2. Medido el 1/09:
  # `open` en crudo 6,5 s, envuelto en esta logica 70 s.
  if [ $estado -eq 0 ] && ! echo "$salida" | grep -qiE 'not running|not connected|ECONNREFUSED|browser closed|GatewayClientRequestError'; then
    break
  fi
  # Errores de la orden no significan que Chrome este roto. Reparar la
  # extension por una ref caducada, una opcion mal escrita o una politica de
  # navegacion solo añade 30-70 s y puede interrumpir a otro agente.
  if echo "$salida" | grep -qiE 'Unknown ref|not found or not visible|does not recognize option|navigation blocked by policy'; then
    break
  fi
  log "intento $intento fallo ('$(echo "$salida" | head -1 | cut -c1-90)'); reparo y reintento"
  # Si lo que falla es la enumeracion de pestanas, ese es el eslabon roto: se
  # repara ESO, no se reintenta a ciegas.
  case "$salida" in
    *"extension is not connected"*|*GatewayClientRequestError*|*"not connected to the relay"*)
      # 14/09/2026: antes era revivir + `sleep 12` a ciegas y reintentar; la
      # extension (sin emparejamiento) no volvia nunca y el agente se comia el
      # error. Ahora se espera a VER la extension en el relay antes de reintentar.
      lock_reparacion && { reconectar_extension 40 || true; }
      ;;
    *"No tabs"*)
      if ext_conectada; then break; fi   # conectada y sin pestanas: no es un fallo
      lock_reparacion && { reconectar_extension 40 || true; }
      ;;
    *"page enumeration timed out"*|*"Session with given id not found"*|*"Network.setCacheDisabled"*) reparar_enumeracion || true ;;
    *) asegurar || true ;;
  esac
  salida=$(timeout "$T_INTENTO" $OPENCLAW browser $PERFIL "$@" 2>&1); estado=$?
done
# Que el fallo se ENTIENDA: "timeout" a secas no le dice al agente que puede
# seguir por otra via. Con el codigo 124 timeout avisa de que se agoto el plazo.
if [ $estado -eq 124 ]; then
  echo "$salida"
  echo "NAVEGADOR NO DISPONIBLE: no ha contestado en ${T_INTENTO}s x ${N_INTENTOS} intentos. No insistas con el navegador: dilo y prueba otra via (web_search, o pedirselo a Pau)." >&2
  exit 124
fi
# MODO UTIL (5/09/2026): `navegador.sh util` es `snapshot` pasado por el filtro
# de elementos accionables. Medido en el Gmail de Pau: 45.305 -> 7.359 caracteres,
# un 84% menos (11.300 -> 1.800 tokens). Es LA diferencia entre que una tarea de
# varios pasos quepa en el contexto o que el modelo se ahogue al tercer paso.
# `snapshot` a secas se mantiene para cuando de verdad haga falta el arbol entero.
if [ "${MODO_UTIL:-0}" = "1" ] && [ $estado -eq 0 ]; then
  echo "$salida" | python3 "$JC_HOME_BIN/util-snapshot.py"
  exit 0
fi
echo "$salida"
exit $estado
