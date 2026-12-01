#!/usr/bin/env bash
# ===========================================================================
#  Control del MOVIL de Pau (Xiaomi POCO F5, Android/HyperOS) desde el servidor.
#
#  Hermano de pc-ctl.sh y portatil-ctl.sh, y a proposito CON EL MISMO REPERTORIO
#  de ordenes, para no tener que aprender un idioma distinto por cada maquina.
#
#  DOS CAPAS, y cada cosa va por la que sabe hacerla:
#
#   1) ADB  -> el control de verdad: VER la pantalla, TOCAR, ESCRIBIR, abrir
#      apps, volumen, atras/inicio. Es el equivalente del control del PC.
#   2) TERMUX (ssh) -> lo que ADB no da: bateria fina, ubicacion, portapapeles,
#      SMS, hablar por el altavoz, notificaciones, foto con la camara.
#
#  RED. El movil sale de casa y cambia de IP y de red constantemente, asi que el
#  servidor NUNCA le llama: es EL MOVIL quien abre un tunel inverso por SSH
#  (Termux + autossh) y publica aqui, en el loopback, dos cosas:
#     127.0.0.1:2243   -> su sshd de Termux
#  y por ese mismo tunel el servidor abre un reenvio hacia el puerto de la
#  "depuracion inalambrica" del telefono, que queda en 127.0.0.1:15555.
#  Consecuencia buena para la seguridad: **el ADB del movil no se expone a
#  ninguna red**; solo viaja dentro del SSH. Y da igual el wifi en el que este.
#
#  Si el movil esta apagado, sin datos o con Termux cerrado, no hay tunel:
#  `status` dice "offline" y eso NO es una averia.
#
#  ESTADO: montado y probado en todo lo que se puede probar SIN el telefono en
#  la mano. El emparejamiento y las ordenes reales estan SIN PROBAR contra un
#  movil de verdad. Pasos exactos para Pau: jarvis-control/MOVIL.md
#
#  Uso:
#    --- estado y montaje ---
#    movil-ctl.sh listo                  -> SI/CASI/NO en una linea, y que falta
#    movil-ctl.sh status                 -> ready | solo-termux | offline
#    movil-ctl.sh emparejar <puerto> <codigo>   una sola vez (ver MOVIL.md)
#    movil-ctl.sh conectar [puerto]      rehace la conexion ADB (tras reiniciar)
#    --- ver (primero lo barato, la captura solo si hace falta VER) ---
#    movil-ctl.sh pantalla [--todo]      QUE hay en pantalla y DONDE tocarlo (texto)
#    movil-ctl.sh captura [destino.png]  captura de pantalla de verdad (cuesta mas)
#    movil-ctl.sh graba [segs] [dest.mp4] video de la pantalla (para lo que se mueve)
#    movil-ctl.sh app-actual             que app esta abierta ahora mismo
#    --- tocar ---
#    movil-ctl.sh toca <x> <y>
#    movil-ctl.sh desliza <x1> <y1> <x2> <y2> [ms]
#    movil-ctl.sh escribe '<texto>'      teclea en el campo que tenga el foco
#    movil-ctl.sh teclas '<tecla>'       enter|borrar|buscar|tab|arriba|abajo...
#    movil-ctl.sh atras | inicio | recientes | apaga-pantalla | enciende-pantalla
#    movil-ctl.sh desbloquea             despierta y quita el bloqueo (PIN del llavero)
#    --- apps ---
#    movil-ctl.sh apps [patron]          apps instaladas (paquetes)
#    movil-ctl.sh abre '<app|paquete>'   abre una app por nombre aproximado
#    movil-ctl.sh cierra '<paquete>'
#    movil-ctl.sh url '<https://...>'    abre esa web en el movil
#    --- estado del aparato ---
#    movil-ctl.sh bateria | volumen [0-15] | wifi | info
#    --- lo de Termux (sigue igual) ---
#    movil-ctl.sh ubicacion [gps|network] | notifica | dice | vibra | copia |
#    movil-ctl.sh pega | sms [n] | manda-sms | llamadas [n] | foto | exec | shell
# ===========================================================================
set -uo pipefail
source ${JC_HOME:-$HOME/jarvis-control}/config.env

ADB="${ADB_BIN:-${JC_HOME:-$HOME/jarvis-control}/platform-tools/adb}"
ADB_LOCAL="${MOVIL_ADB_LOCAL_PORT:-15555}"
PAIR_LOCAL="${MOVIL_PAIR_LOCAL_PORT:-16555}"
DEST="127.0.0.1:${ADB_LOCAL}"
TMP="${JC_HOME}/logs"

SSH_OPTS="-i $MOVIL_KEY -o IdentitiesOnly=yes -o ConnectTimeout=8 -o StrictHostKeyChecking=accept-new -o BatchMode=yes -p $MOVIL_SSH_PORT"
TARGET="${MOVIL_USER}@${MOVIL_HOST}"

muere() { echo "$*" >&2; exit 1; }

# --- capa 1: Termux (el tunel) --------------------------------------------
termux_vivo() { ssh $SSH_OPTS "$TARGET" true >/dev/null 2>&1; }
remoto()      { ssh $SSH_OPTS "$TARGET" "$@"; }

exigir_termux() {
  termux_vivo || muere "offline: el movil no esta conectado (apagado, sin datos, Termux cerrado o el montaje sin hacer: mira $JC_HOME/MOVIL.md)"
}

# --- capa 2: ADB por dentro del tunel -------------------------------------
adb_conectado() {
  "$ADB" devices 2>/dev/null | grep -q "^${DEST}[[:space:]]*device$"
}

# El puerto de la depuracion inalambrica CAMBIA en cada reinicio del movil. Se
# lo preguntamos al propio telefono en vez de hacer que Pau lo mire cada vez.
adb_puerto_del_movil() {
  remoto 'getprop service.adb.tls.port' 2>/dev/null | tr -d "\r" | grep -E '^[0-9]+$'
}

reenvio_abierto() { pgrep -f "L ${ADB_LOCAL}:127.0.0.1:" >/dev/null 2>&1; }

abrir_reenvio() {
  local puerto="$1"
  pkill -f "L ${ADB_LOCAL}:127.0.0.1:" 2>/dev/null
  sleep 1
  ssh $SSH_OPTS -f -N -o ExitOnForwardFailure=yes -L "${ADB_LOCAL}:127.0.0.1:${puerto}" "$TARGET" 2>/dev/null
}

# Se llama antes de CUALQUIER orden de ADB: si la conexion se ha caido (el movil
# se reinicio, cambio de wifi, se durmio), la rehace sola en vez de dar un error
# que Pau no puede interpretar. Mismo criterio que asegurar_pantalla() en pc-ctl.
# Con el argumento "suave" NO mata el script: devuelve 1 y se calla, para poder
# preguntar "¿tengo ADB?" y caer en Termux si no (lo hace 'bateria').
asegurar_adb() {
  local suave="${1:-}"
  fallo() { [ "$suave" = suave ] && return 1; muere "$@"; }
  [ "${JARVIS_ADB_LISTO:-0}" = 1 ] && return 0
  adb_conectado && { export JARVIS_ADB_LISTO=1; return 0; }
  if [ "$suave" = suave ]; then termux_vivo || return 1; else exigir_termux; fi
  local puerto; puerto="$(adb_puerto_del_movil)"
  [ -n "$puerto" ] || fallo "el movil no dice en que puerto tiene la depuracion inalambrica.
Casi seguro que esta APAGADA: Ajustes > Opciones de desarrollador > Depuracion inalambrica.
Si la acabas de encender, prueba: movil-ctl.sh conectar"
  abrir_reenvio "$puerto" || fallo "no he podido abrir el reenvio hacia el ADB del movil" || return 1
  "$ADB" connect "$DEST" >/dev/null 2>&1
  sleep 1
  if ! adb_conectado; then
    local estado; estado="$("$ADB" devices | grep "$DEST" || true)"
    case "$estado" in
      *unauthorized*) fallo "el movil pide permiso: mira su pantalla y acepta
'Permitir depuracion' marcando **Permitir siempre**. Luego repite la orden." || return 1 ;;
      *) fallo "no he podido conectar con el ADB del movil.
Si lo has reiniciado, vuelve a emparejar: movil-ctl.sh emparejar <puerto> <codigo> (MOVIL.md)" || return 1 ;;
    esac
  fi
  export JARVIS_ADB_LISTO=1
}

a() { "$ADB" -s "$DEST" "$@"; }
sh_() { a shell "$@"; }

# Antes de mirar o tocar la pantalla hay que saber COMO esta, y son tres cosas
# distintas que se confunden muy facil (en el sobremesa se perdio media tarde
# con esto: el salvapantallas dejaba las capturas en negro y parecia una averia
# del control remoto). Aqui se distinguen y se DICEN:
#   apagada   -> el movil duerme. Se despierta y ya esta.
#   bloqueada -> encendida pero con el bloqueo puesto. Se ve el reloj y nada mas:
#                tocar ahi no hace lo que uno cree. Hay que desbloquear.
#   despierta -> se puede mirar y tocar de verdad.
estado_pantalla() {
  local d w k
  d="$(sh_ dumpsys window 2>/dev/null)"
  w="$(sh_ dumpsys power 2>/dev/null | grep -m1 -o 'mWakefulness=[A-Za-z]*')"
  case "$w" in *Asleep*|*Dozing*) echo apagada; return ;; esac
  k="$(printf '%s' "$d" | grep -m1 -oE 'mDreamingLockscreen=(true|false)')"
  [ -z "$k" ] && k="$(sh_ dumpsys activity activities 2>/dev/null | grep -m1 -oE 'keyguardShowing=(true|false)')"
  case "$k" in *true*) echo bloqueada; return ;; esac
  echo despierta
}

# Despierta la pantalla si dormia. Si ademas esta BLOQUEADA no la desbloquea por
# su cuenta (eso es 'desbloquea', que necesita el PIN): avisa y sigue, para que
# quede claro por que lo que se ve es el reloj y no la app.
asegurar_pantalla() {
  local e; e="$(estado_pantalla)"
  if [ "$e" = apagada ]; then
    sh_ input keyevent KEYCODE_WAKEUP >/dev/null 2>&1; sleep 1
    e="$(estado_pantalla)"
  fi
  if [ "$e" = bloqueada ]; then
    echo "aviso: la pantalla esta ENCENDIDA pero BLOQUEADA; lo que veas sera la pantalla de bloqueo. Para entrar: movil-ctl.sh desbloquea" >&2
  fi
}

# ===========================================================================
ORDEN="${1:-status}"

case "$ORDEN" in
  # --- montaje ------------------------------------------------------------
  status)
    if adb_conectado; then echo "ready"; exit 0; fi
    if termux_vivo; then
      if asegurar_adb suave 2>/dev/null; then echo "ready"; exit 0; fi
      echo "solo-termux (hay tunel, pero el ADB no responde: mira 'movil-ctl.sh conectar')"; exit 1
    fi
    echo "offline"; exit 1 ;;

  listo)
    # Una sola linea que diga si el movil es controlable AHORA y, si no, que falta.
    # Igual que en el sobremesa y el portatil: Jarvis pregunta esto antes de
    # prometerle nada a Pau.
    if ! termux_vivo; then
      echo "NO: el movil no esta conectado (apagado, sin datos o Termux cerrado). Pasos: $JC_HOME/MOVIL.md"; exit 1
    fi
    if ! adb_conectado && ! asegurar_adb suave 2>/dev/null; then
      PUERTO_ADB="$(adb_puerto_del_movil)"
      if [ -z "$PUERTO_ADB" ]; then
        echo "CASI: hay tunel con el movil (Termux va), pero la depuracion inalambrica esta APAGADA. Ajustes > Opciones de desarrollador > Depuracion inalambrica."; exit 1
      fi
      echo "CASI: hay tunel y depuracion inalambrica, pero el ADB no conecta. Empareja una vez: movil-ctl.sh emparejar <puerto> <codigo> (MOVIL.md)"; exit 1
    fi
    P="$(estado_pantalla)"
    case "$P" in
      apagada)   echo "SI: controlable (la pantalla duerme; se despierta sola al mirar o tocar)" ;;
      bloqueada) echo "SI: controlable, pero la pantalla esta BLOQUEADA: para entrar hace falta 'movil-ctl.sh desbloquea' (y el PIN en el llavero)" ;;
      *)         echo "SI: controlable y con la pantalla despierta" ;;
    esac
    exit 0 ;;

  emparejar)
    # Pau abre Ajustes > Depuracion inalambrica > "Emparejar dispositivo con
    # codigo": la pantalla le da un PUERTO y un CODIGO de 6 cifras (ese puerto
    # NO es el de conexion, es otro y solo vale un minuto).
    PUERTO="${2:?Falta el puerto de emparejamiento que sale en la pantalla del movil}"
    CODIGO="${3:?Falta el codigo de 6 cifras}"
    exigir_termux
    pkill -f "L ${PAIR_LOCAL}:127.0.0.1:" 2>/dev/null; sleep 1
    ssh $SSH_OPTS -f -N -o ExitOnForwardFailure=yes -L "${PAIR_LOCAL}:127.0.0.1:${PUERTO}" "$TARGET" \
      || muere "no he podido llegar al puerto de emparejamiento del movil"
    "$ADB" pair "127.0.0.1:${PAIR_LOCAL}" "$CODIGO"
    RES=$?
    pkill -f "L ${PAIR_LOCAL}:127.0.0.1:" 2>/dev/null
    [ $RES -eq 0 ] || muere "el emparejamiento ha fallado (el codigo caduca en un minuto: vuelve a pedirlo)"
    echo "emparejado. Ahora: movil-ctl.sh conectar"
    exit 0 ;;

  conectar)
    exigir_termux
    PUERTO="${2:-$(adb_puerto_del_movil)}"
    [ -n "$PUERTO" ] || muere "no se en que puerto esta la depuracion inalambrica; pasamelo: movil-ctl.sh conectar <puerto>"
    "$ADB" disconnect "$DEST" >/dev/null 2>&1
    abrir_reenvio "$PUERTO" || muere "no he podido abrir el reenvio"
    "$ADB" connect "$DEST"
    sleep 1
    adb_conectado && echo "ADB listo (puerto del movil: $PUERTO)" || { "$ADB" devices; exit 1; }
    exit 0 ;;

  # --- ver ----------------------------------------------------------------
  pantalla)
    asegurar_adb; asegurar_pantalla
    XML="$TMP/movil-ui.xml"
    sh_ uiautomator dump /sdcard/jarvis-ui.xml >/dev/null 2>&1 \
      || muere "uiautomator no ha podido volcar la pantalla (a veces pasa con teclados y videos: usa 'captura')"
    a pull /sdcard/jarvis-ui.xml "$XML" >/dev/null 2>&1 || muere "no he podido traerme el volcado"
    sh_ rm -f /sdcard/jarvis-ui.xml >/dev/null 2>&1
    python3 "$JC_HOME/bin/movil-pantalla.py" "$XML" ${2:-}
    exit 0 ;;

  captura|screenshot)
    asegurar_adb; asegurar_pantalla
    DESTINO="${2:-$TMP/movil-$(date +%Y%m%d-%H%M%S).png}"
    a exec-out screencap -p > "$DESTINO" 2>/dev/null
    [ -s "$DESTINO" ] || { rm -f "$DESTINO"; muere "la captura ha salido vacia"; }
    echo "$DESTINO" ;;

  graba)
    # Video de la pantalla. No hace falta scrcpy: `screenrecord` viene DENTRO de
    # Android. Sirve para ver algo que se mueve (una animacion, un scroll) que
    # con capturas sueltas no se entiende. Tope de Android: 180 segundos.
    asegurar_adb; asegurar_pantalla
    SEGS="${2:-10}"; DESTINO="${3:-$TMP/movil-$(date +%Y%m%d-%H%M%S).mp4}"
    sh_ screenrecord --time-limit "$SEGS" --bit-rate 4000000 /sdcard/jarvis-rec.mp4 >/dev/null 2>&1 \
      || muere "screenrecord ha fallado (no funciona sobre contenido protegido: Netflix, banca...)"
    a pull /sdcard/jarvis-rec.mp4 "$DESTINO" >/dev/null 2>&1 || muere "no he podido traerme el video"
    sh_ rm -f /sdcard/jarvis-rec.mp4 >/dev/null 2>&1
    echo "$DESTINO" ;;

  app-actual)
    asegurar_adb
    sh_ dumpsys activity activities 2>/dev/null | grep -m1 -oE 'mCurrentFocus=[^}]*|topResumedActivity=[^}]*' | head -1
    ;;

  # --- tocar --------------------------------------------------------------
  toca)
    asegurar_adb; asegurar_pantalla
    sh_ input tap "${2:?Falta la x}" "${3:?Falta la y}" && echo "tocado en (${2},${3})" ;;

  desliza)
    asegurar_adb; asegurar_pantalla
    sh_ input swipe "${2:?}" "${3:?}" "${4:?}" "${5:?}" "${6:-300}" && echo "deslizado" ;;

  escribe)
    asegurar_adb; asegurar_pantalla
    TXT="${2:?Falta el texto}"
    # `input text` no admite espacios ni acentos: los espacios van como %s y las
    # tildes/enes se pierden. Se avisa en vez de escribir algo raro en silencio.
    case "$TXT" in *[áéíóúÁÉÍÓÚñÑüÜ¿¡]*) echo "aviso: el teclado de ADB no sabe escribir tildes ni enes; van a salir mal" >&2 ;; esac
    sh_ input text "$(printf '%s' "$TXT" | sed 's/ /%s/g' | sed "s/'/\\\\'/g")" && echo "escrito" ;;

  teclas|tecla)
    asegurar_adb
    case "${2:?Falta la tecla}" in
      enter)      K=KEYCODE_ENTER ;;
      borrar)     K=KEYCODE_DEL ;;
      buscar)     K=KEYCODE_SEARCH ;;
      tab)        K=KEYCODE_TAB ;;
      arriba)     K=KEYCODE_DPAD_UP ;;
      abajo)      K=KEYCODE_DPAD_DOWN ;;
      izquierda)  K=KEYCODE_DPAD_LEFT ;;
      derecha)    K=KEYCODE_DPAD_RIGHT ;;
      *)          K="$2" ;;
    esac
    sh_ input keyevent "$K" && echo "pulsado $K" ;;

  atras)             asegurar_adb; sh_ input keyevent KEYCODE_BACK && echo "atras" ;;
  inicio)            asegurar_adb; sh_ input keyevent KEYCODE_HOME && echo "inicio" ;;
  recientes)         asegurar_adb; sh_ input keyevent KEYCODE_APP_SWITCH && echo "recientes" ;;
  apaga-pantalla)    asegurar_adb; sh_ input keyevent KEYCODE_SLEEP && echo "pantalla apagada" ;;
  enciende-pantalla) asegurar_adb; sh_ input keyevent KEYCODE_WAKEUP && echo "pantalla encendida" ;;

  desbloquea)
    asegurar_adb
    sh_ input keyevent KEYCODE_WAKEUP >/dev/null 2>&1; sleep 1
    sh_ input swipe 540 1800 540 700 200 >/dev/null 2>&1; sleep 1
    PIN="$("$JC_HOME/bin/llavero.sh" leer movil_pin 2>/dev/null || true)"
    if [ -n "$PIN" ]; then
      sh_ input text "$PIN" >/dev/null 2>&1
      sh_ input keyevent KEYCODE_ENTER >/dev/null 2>&1
      echo "desbloqueado (con el PIN del llavero)"
    else
      echo "pantalla encendida y deslizada. No hay PIN guardado, asi que si tiene bloqueo se queda ahi."
      echo "para guardarlo:  $JC_HOME/bin/llavero.sh guardar movil_pin"
    fi ;;

  # --- apps ---------------------------------------------------------------
  apps)
    asegurar_adb
    sh_ cmd package list packages -3 2>/dev/null | sed 's/^package://' | sort | { [ -n "${2:-}" ] && grep -i "$2" || cat; } ;;

  abre)
    asegurar_adb
    QUE="${2:?Falta la app}"
    # Primero por nombre corriente, luego como paquete literal, y si no, se busca
    # entre los paquetes instalados. Igual que `pc-ctl.sh app`, que tampoco exige
    # saberse la ruta del .exe.
    case "$(printf '%s' "$QUE" | tr 'A-Z' 'a-z')" in
      whatsapp)   PKG=com.whatsapp ;;
      telegram)   PKG=org.telegram.messenger ;;
      spotify)    PKG=com.spotify.music ;;
      chrome)     PKG=com.android.chrome ;;
      gmail)      PKG=com.google.android.gm ;;
      youtube)    PKG=com.google.android.youtube ;;
      maps|mapas) PKG=com.google.android.apps.maps ;;
      camara)     PKG=com.android.camera ;;
      ajustes)    PKG=com.android.settings ;;
      *)          PKG="$QUE" ;;
    esac
    if ! sh_ pm path "$PKG" >/dev/null 2>&1; then
      PKG="$(sh_ cmd package list packages 2>/dev/null | sed 's/^package://' | tr -d '\r' | grep -i -m1 "$QUE")"
      [ -n "$PKG" ] || muere "no encuentro ninguna app que se parezca a \"$QUE\" (mira: movil-ctl.sh apps)"
    fi
    sh_ monkey -p "$PKG" -c android.intent.category.LAUNCHER 1 >/dev/null 2>&1 && echo "abierta: $PKG" || muere "no he podido abrir $PKG" ;;

  cierra)
    asegurar_adb
    sh_ am force-stop "${2:?Falta el paquete}" && echo "cerrada: $2" ;;

  url)
    asegurar_adb; asegurar_pantalla
    sh_ am start -a android.intent.action.VIEW -d "$(printf '%q' "${2:?Falta la url}")" >/dev/null 2>&1 && echo "abierta en su movil" ;;

  # --- estado del aparato -------------------------------------------------
  bateria)
    # Por ADB sale mas completa; si no hay ADB pero si Termux, se cae ahi en vez
    # de decir que no se puede.
    if adb_conectado || asegurar_adb suave 2>/dev/null; then
      sh_ dumpsys battery 2>/dev/null | grep -E "level|status|temperature|powered" | sed 's/^ *//'
    else
      exigir_termux; remoto "termux-battery-status"
    fi ;;

  volumen)
    asegurar_adb
    if [ -n "${2:-}" ]; then
      sh_ media volume --stream 3 --set "$2" >/dev/null 2>&1 && echo "volumen de multimedia puesto en $2 (de 0 a 15)"
    else
      sh_ media volume --stream 3 --get 2>/dev/null | tr -d '\r'
    fi ;;

  info)
    asegurar_adb
    echo "modelo:  $(sh_ getprop ro.product.model | tr -d '\r')"
    echo "android: $(sh_ getprop ro.build.version.release | tr -d '\r')"
    echo "capa:    $(sh_ getprop ro.mi.os.version.name | tr -d '\r')"
    echo "pantalla:$(sh_ wm size | tr -d '\r' | sed 's/Physical size://')" ;;

  # --- Termux (lo que ADB no da) ------------------------------------------
  ubicacion) exigir_termux; remoto "termux-location -p ${2:-network}" ;;
  notifica)
    exigir_termux
    remoto "termux-notification --title $(printf '%q' "${3:-Jarvis}") --content $(printf '%q' "${2:?Falta el texto}")" && echo "notificacion puesta en el movil" ;;
  dice)      exigir_termux; remoto "termux-tts-speak -l es $(printf '%q' "${2:?Falta el texto}")" && echo "dicho" ;;
  vibra)     exigir_termux; remoto "termux-vibrate -d ${2:-500}" && echo "vibrado" ;;
  copia)     exigir_termux; remoto "termux-clipboard-get" ;;
  pega)      exigir_termux; remoto "printf %s $(printf '%q' "${2:?Falta el texto}") | termux-clipboard-set" && echo "puesto en su portapapeles" ;;
  sms)       exigir_termux; remoto "termux-sms-list -l ${2:-10}" ;;
  manda-sms) exigir_termux; remoto "termux-sms-send -n $(printf '%q' "${2:?Falta el numero}") $(printf '%q' "${3:?Falta el texto}")" && echo "SMS enviado" ;;
  llamadas)  exigir_termux; remoto "termux-call-log -l ${2:-10}" ;;
  wifi)      exigir_termux; remoto "termux-wifi-connectioninfo" ;;
  foto)
    exigir_termux
    DESTINO="${2:-$TMP/movil-$(date +%Y%m%d-%H%M%S).jpg}"
    remoto "termux-camera-photo -c 0 /data/data/com.termux/files/home/foto.jpg" >/dev/null || muere "ERROR: no se pudo hacer la foto"
    scp -i "$MOVIL_KEY" -o IdentitiesOnly=yes -o BatchMode=yes -P "$MOVIL_SSH_PORT" \
        "$TARGET:foto.jpg" "$DESTINO" >/dev/null 2>&1 && echo "$DESTINO" || muere "ERROR: no se pudo traer la foto" ;;

  # --- escotillas ---------------------------------------------------------
  shell) asegurar_adb; sh_ "${2:?Falta el comando}" ;;
  exec)  exigir_termux; remoto "${2:?Falta el comando}" ;;
  app)   exec "$0" abre "${2:-}" ;;     # alias, por si se dice como en el PC

  *) muere "accion desconocida: $ORDEN (mira la cabecera del script: sed -n 1,60p $0)" ;;
esac
