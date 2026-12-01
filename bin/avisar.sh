#!/usr/bin/env bash
# avisar.sh — La UNICA puerta por la que Jarvis escribe a Pau sin que le pregunte.
#
# Por encima de notify.sh, que manda el mensaje y punto. Esto ademas decide SI
# hay que mandarlo: mira las preferencias de Pau, respeta su franja de silencio,
# no repite el mismo aviso dos veces seguidas y agrupa lo que se amontona.
#
#   avisar.sh <tipo> "<texto>" [opciones]
#
# Tipos (cada uno se activa/desactiva en avisos.conf):
#   caida       algo se ha roto ....................... URGENTE
#   cuota       sin cuota / pocas claves vivas ......... URGENTE
#   recuperado  eso que estaba roto ya funciona ........ normal
#   tarea       termino algo largo que pidio Pau ....... normal
#   maquina     una maquina suya lleva mucho fuera ..... normal
#   resumen     el resumen de una vez al dia ........... silencioso
#   nota        algo que Jarvis decide contarle ........ silencioso
#
# Opciones:
#   --clave <id>   identidad del aviso para el antirrepeticion. Por defecto se
#                  calcula del texto; ponla a mano cuando el texto cambie pero
#                  el aviso sea "el mismo" (p.ej. --clave caida-gateway).
#   --nivel <n>    urgente | normal | silencioso. Manda sobre el del tipo.
#   --forzar       salta el antirrepeticion y el tope por hora (NO el silencio).
#   --probar       dice lo que haria, sin mandar nada.
#
# Otras ordenes:
#   avisar.sh config      como estan las preferencias ahora mismo
#   avisar.sh cola        que hay aplazado esperando
#   avisar.sh soltar      manda ya lo aplazado, agrupado en un mensaje
#   avisar.sh historial   ultimos avisos enviados
#   avisar.sh mandar-ya "<texto>" [nivel]
#                         entrega YA por los tres canales, sin filtros. Para lo
#                         que Pau ha pedido en ese momento.
#
# Niveles, en la practica:
#   urgente     suena aunque sea de madrugada
#   normal      suena, pero se calla durante la franja de silencio
#   silencioso  llega sin sonido (Telegram no notifica)
#
# POR DONDE SALE (13/09/2026): por los TRES sitios donde Pau lee a Jarvis, y con
# el MISMO contenido: Telegram, la bolita del PC y la app del movil. Ver el
# bloque "los TRES sitios donde Pau lee a Jarvis" mas abajo.

set -uo pipefail

BASE=${JC_HOME:-$HOME/jarvis-control}
CONF=$BASE/avisos.conf
EST=$BASE/state/avisos
ENVIADOS=$EST/enviados.log
APLAZADOS=$EST/aplazados
REPES=$EST/repetidos
LOG=$BASE/logs/avisos.log
OPENCLAW_CONFIG=$HOME/.openclaw/openclaw.json

mkdir -p "$EST" "$REPES" "$(dirname "$LOG")"
touch "$ENVIADOS" "$APLAZADOS"

log() { echo "[$(date '+%F %T')] $*" >> "$LOG"; }

# --- preferencias -------------------------------------------------------------
# Valores por defecto; avisos.conf los pisa. Si el fichero no existe o esta a
# medias, se sigue funcionando con estos: nunca dejamos a Pau sin avisos por un
# error de sintaxis suyo.
AVISO_CAIDA=si; AVISO_RECUPERADO=si; AVISO_CUOTA=si; AVISO_TAREA=si
AVISO_MAQUINA=si; AVISO_RESUMEN=si; AVISO_NOTA=si
SILENCIO_DESDE=23:30; SILENCIO_HASTA=08:00; SILENCIO_TAMBIEN_URGENTE=no
RESUMEN_HORA=21:30; REPETIR_CADA_MINUTOS=180; MAX_POR_HORA=6
MAQUINA_HORAS_DESCOLGADA=24

cargar_conf() {
  [ -f "$CONF" ] || return 0
  local linea clave valor
  while IFS= read -r linea; do
    case "$linea" in ''|'#'*) continue;; esac
    clave="${linea%%=*}"; valor="${linea#*=}"
    case "$clave" in *[!A-Z_]*) continue;; esac   # solo CLAVES_ASI
    valor="${valor%\"}"; valor="${valor#\"}"
    printf -v "$clave" '%s' "$valor"
  done < "$CONF"
}
cargar_conf

# --- utilidades ---------------------------------------------------------------

minutos_del_dia() {  # "23:30" -> 1410
  local h="${1%%:*}" m="${1##*:}"
  h="${h#0}"; m="${m#0}"
  echo $(( ${h:-0} * 60 + ${m:-0} ))
}

en_silencio() {
  [ -n "${SILENCIO_DESDE:-}" ] && [ -n "${SILENCIO_HASTA:-}" ] || return 1
  local ahora desde hasta
  ahora=$(minutos_del_dia "$(date +%H:%M)")
  desde=$(minutos_del_dia "$SILENCIO_DESDE")
  hasta=$(minutos_del_dia "$SILENCIO_HASTA")
  if [ "$desde" -lt "$hasta" ]; then
    [ "$ahora" -ge "$desde" ] && [ "$ahora" -lt "$hasta" ]
  else
    # la franja cruza la medianoche (23:30 -> 08:00)
    [ "$ahora" -ge "$desde" ] || [ "$ahora" -lt "$hasta" ]
  fi
}

nivel_del_tipo() {
  case "$1" in
    caida|cuota)          echo urgente;;
    recuperado|tarea|maquina) echo normal;;
    resumen|nota)         echo silencioso;;
    *)                    echo normal;;
  esac
}

tipo_activo() {
  local var="AVISO_$(echo "$1" | tr '[:lower:]' '[:upper:]')"
  [ "${!var:-si}" = "si" ]
}

emoji_del_tipo() {
  case "$1" in
    caida)      echo '[CAIDA]';;
    recuperado) echo '[OK]';;
    cuota)      echo '[CUOTA]';;
    tarea)      echo '[HECHO]';;
    maquina)    echo '[MAQUINA]';;
    resumen)    echo '[RESUMEN]';;
    *)          echo '•';;
  esac
}

# Cuenta los avisos enviados en la ultima hora (para el tope).
enviados_ultima_hora() {
  local corte=$(( $(date +%s) - 3600 ))
  awk -F'\t' -v c="$corte" '$1 > c' "$ENVIADOS" 2>/dev/null | wc -l
}

# Cuando se mando por ultima vez esta clave (epoch, o 0).
ultimo_envio_de() {
  awk -F'\t' -v k="$3" '$3 == k {u=$1} END {print u+0}' "$ENVIADOS" 2>/dev/null
}

token_telegram() {
  python3 -c "
import json
print(json.load(open('$OPENCLAW_CONFIG'))['channels']['telegram']['botToken'])
" 2>/dev/null
}

chat_id() {
  # shellcheck disable=SC1091
  ( source "$BASE/config.env" >/dev/null 2>&1; echo "${TELEGRAM_CHAT_ID:-}" )
}

# --- los TRES sitios donde Pau lee a Jarvis -----------------------------------
# 13/09/2026 - Pau: "pon que jarvis ha de recibir las mismas notificaciones que
# por telegram exactamente". Hasta hoy un aviso solo salia por Telegram (y, si
# era urgente, ademas por ntfy). La bolita del PC y la app del movil se
# enteraban de la mitad o de nada. Ahora TODO aviso sale por los tres:
#
#   1. Telegram   bot de Jarvis  -> es el que MANDA: si falla, el aviso se da
#                                     por no enviado y se reintentara.
#   2. La bolita  pc-ctl.sh hud    -> best effort. Que el PC este apagado no
#                                     puede tumbar un aviso.
#   3. El movil   app com.pau.jarvis por el hub 18811; si la app no esta
#                 conectada, se cae a ntfy (asi no llegan DOS avisos al mismo
#                 telefono cuando la app si esta).
#
# Nota: `pc-ctl.sh hud` NO despierta la pantalla (no llama a asegurar_pantalla),
# asi que un aviso de madrugada no le enciende el monitor.

# Quita el HTML de Telegram: la bolita y el movil muestran texto pelado.
texto_plano() {
  printf '%s' "$1" | sed -e 's/<br[[:space:]]*\/*>/\n/g' -e 's/<[^>]*>//g'
}

a_telegram() {  # $1=texto(HTML)  $2=nivel
  local token chat silencio code
  token=$(token_telegram); chat=$(chat_id)
  if [ -z "$token" ] || [ -z "$chat" ]; then
    log "ERROR: no hay token de Telegram o chat_id"
    echo "avisar: no puedo mandar, falta el token de Telegram o el chat_id" >&2
    return 1
  fi
  silencio=false
  [ "$2" = "silencioso" ] && silencio=true
  code=$(curl -s --max-time 20 -o /dev/null -w '%{http_code}' \
    -X POST "https://api.telegram.org/bot${token}/sendMessage" \
    -d "chat_id=${chat}" \
    -d "parse_mode=HTML" \
    -d "disable_notification=${silencio}" \
    --data-urlencode "text=$1")
  if [ "$code" != "200" ]; then
    log "ERROR: Telegram devolvio $code"
    return 1
  fi
  # 15/09/2026: el aviso queda TAMBIEN en el hilo del chat de la bolita, no solo
  # en la burbuja pasajera de a_bolita. Ver bin/espejo-chat.py.
  python3 "$BASE/bin/espejo-chat.py" "$1" --via avisar >/dev/null 2>&1 || true
  return 0
}

a_bolita() {  # $1=texto plano  $2=nivel
  [ -x "$BASE/bin/pc-ctl.sh" ] || return 0
  local segs=20
  [ "$2" = "urgente" ] && segs=45
  timeout 40 "$BASE/bin/pc-ctl.sh" hud "$1" "$segs" >/dev/null 2>&1 \
    && log "  -> bolita: entregado" || log "  -> bolita: no (PC apagado o sin ruedita)"
  return 0
}

a_movil() {  # $1=texto plano  $2=nivel
  local resp="" prio=default
  case "$2" in urgente) prio=high;; silencioso) prio=low;; esac
  if [ -x "$BASE/bin/movil-app-ctl.sh" ]; then
    resp=$(timeout 25 "$BASE/bin/movil-app-ctl.sh" notifica "$1" "Jarvis" 2>/dev/null)
  fi
  if printf '%s' "$resp" | grep -q '"ok":[[:space:]]*true'; then
    log "  -> movil (app): entregado"
    return 0
  fi
  # La app no esta conectada: se cae a ntfy, que es el respaldo de siempre.
  if [ -x "$BASE/bin/notificar-movil.sh" ]; then
    timeout 25 "$BASE/bin/notificar-movil.sh" "$(printf '%s' "$1" | head -c 300)" \
      "Jarvis" "" "$prio" >/dev/null 2>&1 \
      && log "  -> movil (ntfy, la app no estaba): entregado" \
      || log "  -> movil: no he podido"
  fi
  return 0
}

# Manda de verdad, por los TRES canales. $1=texto  $2=nivel
mandar() {
  local texto="$1" nivel="$2" plano
  a_telegram "$texto" "$nivel" || return 1
  plano=$(texto_plano "$texto")
  a_bolita "$plano" "$nivel"
  a_movil  "$plano" "$nivel"
  return 0
}

# --- orden principal: mandar un aviso ----------------------------------------

cmd_avisar() {
  local tipo="${1:?falta el tipo de aviso}"; shift
  local texto="${1:?falta el texto del aviso}"; shift
  local clave="" nivel="" forzar=0 probar=0

  while [ $# -gt 0 ]; do
    case "$1" in
      --clave)  clave="${2:?}"; shift 2;;
      --nivel)  nivel="${2:?}"; shift 2;;
      --forzar) forzar=1; shift;;
      --probar) probar=1; shift;;
      *) echo "avisar: opcion desconocida '$1'" >&2; exit 1;;
    esac
  done

  [ -n "$nivel" ] || nivel=$(nivel_del_tipo "$tipo")
  case "$nivel" in urgente|normal|silencioso) ;; *) echo "avisar: nivel invalido '$nivel'" >&2; exit 1;; esac

  # 1. ¿Pau quiere este tipo de aviso?
  if ! tipo_activo "$tipo"; then
    log "DESCARTADO (desactivado en avisos.conf): [$tipo] $texto"
    [ "$probar" -eq 1 ] && echo "NO se mandaria: el tipo '$tipo' esta en no en avisos.conf"
    exit 0
  fi

  # 2. Identidad para el antirrepeticion.
  if [ -z "$clave" ]; then
    clave="$tipo-$(printf '%s' "$texto" | sha1sum | cut -c1-10)"
  fi
  clave="$(printf '%s' "$clave" | tr -c 'A-Za-z0-9._-' '_')"

  # Si la clave trae pegado un epoch/timestamp al final (p.ej.
  # "supabase-reinicio-1789651257"), se quita para el antirrepeticion: si no,
  # cada valor de sufijo es una clave NUEVA y el antirrepeticion nunca actua,
  # aunque sea en la practica el mismo aviso repitiendose (17/09/2026, Pau:
  # "deja de enviarme esto" con Supabase reiniciandose una y otra vez por OOM).
  if [[ "$clave" =~ ^(.+)-[0-9]{10,}$ ]]; then
    clave="${BASH_REMATCH[1]}"
  fi

  # 3. ¿Ya se lo dijimos hace nada?
  #
  # 27/09/2026. Pau: "El manual de Jarvis va justo... (y otras 83 veces mas
  # desde la ultima vez que te lo dije)". La ventana de 180 min no basta: un
  # aviso que Pau decide no atender se repite cada 3 h para siempre, y su regla
  # es clara -- avisar de lo que ya ha ignorado solo molesta. Asi que la ventana
  # CRECE con cada repeticion (3 h, 6 h, 12 h, 24 h...) y a partir de
  # AVISOS_MAX_INSISTENCIAS se calla del todo hasta que el aviso desaparezca
  # solo (si el problema se arregla, la clave deja de llegar y el contador se
  # borra). Lo urgente no entra aqui: eso sigue su propio camino.
  local ahora ultimo ventana insistencias
  ahora=$(date +%s)
  ultimo=$(ultimo_envio_de x x "$clave")
  insistencias=$(cat "$REPES/$clave.insistencias" 2>/dev/null || echo 0)
  ventana=$(( ${REPETIR_CADA_MINUTOS:-180} * 60 ))
  if [ "$nivel" != "urgente" ] && [ "$insistencias" -gt 0 ]; then
    local tope=${AVISOS_MAX_INSISTENCIAS:-3}
    if [ "$insistencias" -ge "$tope" ]; then
      ventana=$(( 30 * 24 * 3600 ))    # a efectos practicos, callado
    else
      local i=0
      while [ "$i" -lt "$insistencias" ]; do ventana=$(( ventana * 2 )); i=$(( i + 1 )); done
    fi
  fi
  if [ "$forzar" -eq 0 ] && [ "$ultimo" -gt 0 ] && [ $(( ahora - ultimo )) -lt "$ventana" ]; then
    local n=$(( $(cat "$REPES/$clave" 2>/dev/null || echo 0) + 1 ))
    if [ "$probar" -eq 1 ]; then
      # En seco no se toca nada: solo se cuenta lo que pasaria.
      echo "NO se mandaria: ya se dijo hace $(( (ahora-ultimo)/60 )) min (seria la repeticion nº $n)"
      exit 0
    fi
    echo "$n" > "$REPES/$clave"
    log "REPETIDO x$n (silenciado, se dijo hace $(( (ahora-ultimo)/60 )) min): [$tipo] $texto"
    exit 0
  fi

  # Se va a mandar: cuenta cuantas veces le hemos dado la lata con esto.
  if [ "$forzar" -eq 0 ] && [ "$probar" -eq 0 ]; then
    mkdir -p "$REPES" 2>/dev/null || true
    echo $(( insistencias + 1 )) > "$REPES/$clave.insistencias"
  fi

  # 4. Franja de silencio. Lo urgente pasa, salvo que Pau haya dicho que no.
  local aplazar_por=""
  if en_silencio; then
    if [ "$nivel" != "urgente" ] || [ "${SILENCIO_TAMBIEN_URGENTE:-no}" = "si" ]; then
      aplazar_por="franja de silencio ($SILENCIO_DESDE-$SILENCIO_HASTA)"
    fi
  fi

  # 5. Tope por hora. Lo urgente no cuenta.
  if [ -z "$aplazar_por" ] && [ "$forzar" -eq 0 ] && [ "$nivel" != "urgente" ]; then
    if [ "$(enviados_ultima_hora)" -ge "${MAX_POR_HORA:-6}" ]; then
      aplazar_por="tope de ${MAX_POR_HORA} mensajes por hora"
    fi
  fi

  if [ -n "$aplazar_por" ]; then
    if [ "$probar" -eq 1 ]; then
      echo "NO se mandaria ahora: $aplazar_por (se aplazaria y llegaria agrupado)"
      exit 0
    fi
    printf '%s\t%s\t%s\t%s\n' "$ahora" "$tipo" "$nivel" \
      "$(printf '%s' "$texto" | tr '\n' ' ')" >> "$APLAZADOS"
    printf '%s\t%s\t%s\n' "$ahora" "$nivel" "$clave" >> "$ENVIADOS"
    log "APLAZADO ($aplazar_por): [$tipo] $texto"
    exit 0
  fi

  # 6. Va. Si se habia repetido mientras callabamos, se lo decimos.
  local repes cuerpo
  repes=$(cat "$REPES/$clave" 2>/dev/null || echo 0)
  cuerpo="$(emoji_del_tipo "$tipo") $texto"
  if [ "$repes" -gt 0 ]; then
    cuerpo="$cuerpo

<i>(y otras $repes veces más desde la última vez que te lo dije)</i>"
  fi

  if [ "$probar" -eq 1 ]; then
    echo "SE MANDARIA (nivel $nivel, clave $clave):"
    echo "---"; printf '%s\n' "$cuerpo"; echo "---"
    exit 0
  fi

  if mandar "$cuerpo" "$nivel"; then
    printf '%s\t%s\t%s\n' "$ahora" "$nivel" "$clave" >> "$ENVIADOS"
    rm -f "$REPES/$clave"
    log "ENVIADO ($nivel): [$tipo] $texto"
    echo "aviso enviado ($nivel)"
  else
    echo "avisar: no he podido mandarlo (mira $LOG)" >&2
    exit 1
  fi
}

# --- ordenes auxiliares -------------------------------------------------------

cmd_soltar() {
  # Manda de golpe todo lo aplazado, en UN solo mensaje. Lo llama el vigia al
  # terminar la franja de silencio, o Pau a mano.
  [ -s "$APLAZADOS" ] || { echo "no hay nada aplazado"; exit 0; }
  local n cuerpo
  n=$(wc -l < "$APLAZADOS")
  cuerpo="<b>$n aviso(s) que me guardé</b>
"
  while IFS=$'\t' read -r ts tipo nivel texto; do
    cuerpo="$cuerpo
$(emoji_del_tipo "$tipo") <i>$(date -d "@$ts" '+%H:%M' 2>/dev/null)</i> — $texto"
  done < "$APLAZADOS"
  if mandar "$cuerpo" normal; then
    printf '%s\t%s\t%s\n' "$(date +%s)" normal "agrupado" >> "$ENVIADOS"
    : > "$APLAZADOS"
    log "SOLTADOS $n avisos aplazados"
    echo "soltados $n avisos aplazados"
  else
    echo "avisar: no he podido soltar la cola" >&2; exit 1
  fi
}

cmd_cola() {
  if [ -s "$APLAZADOS" ]; then
    echo "Aplazados esperando ($(wc -l < "$APLAZADOS")):"
    while IFS=$'\t' read -r ts tipo nivel texto; do
      printf '  %s  [%s/%s]  %s\n' "$(date -d "@$ts" '+%F %H:%M' 2>/dev/null)" "$tipo" "$nivel" "$texto"
    done < "$APLAZADOS"
  else
    echo "no hay nada aplazado"
  fi
}

cmd_historial() {
  local n="${1:-15}"
  echo "Ultimos $n avisos enviados:"
  tail -n "$n" "$ENVIADOS" | while IFS=$'\t' read -r ts nivel clave; do
    printf '  %s  %-11s %s\n' "$(date -d "@$ts" '+%F %H:%M' 2>/dev/null)" "$nivel" "$clave"
  done
}

cmd_config() {
  echo "Preferencias de aviso (de $CONF)"
  echo
  printf '  %-28s %s\n' "caidas"            "$AVISO_CAIDA"
  printf '  %-28s %s\n' "recuperaciones"    "$AVISO_RECUPERADO"
  printf '  %-28s %s\n' "cuota/claves"      "$AVISO_CUOTA"
  printf '  %-28s %s\n' "tareas terminadas" "$AVISO_TAREA"
  printf '  %-28s %s\n' "maquinas fuera"    "$AVISO_MAQUINA"
  printf '  %-28s %s\n' "resumen diario"    "$AVISO_RESUMEN (a las $RESUMEN_HORA)"
  printf '  %-28s %s\n' "notas sueltas"     "$AVISO_NOTA"
  echo
  printf '  %-28s %s\n' "franja de silencio" "$SILENCIO_DESDE - $SILENCIO_HASTA (urgente tambien: $SILENCIO_TAMBIEN_URGENTE)"
  printf '  %-28s %s\n' "no repetir antes de" "$REPETIR_CADA_MINUTOS min"
  printf '  %-28s %s\n' "tope por hora"      "$MAX_POR_HORA (enviados en la ultima hora: $(enviados_ultima_hora))"
  printf '  %-28s %s\n' "maquina fuera desde" "$MAQUINA_HORAS_DESCOLGADA h"
  echo
  if en_silencio; then echo "  AHORA MISMO: dentro de la franja de silencio"
  else echo "  AHORA MISMO: fuera de la franja de silencio"; fi
  echo
  echo "Para cambiarlo, edita $CONF (esta explicado dentro)."
}

# Salida directa por los TRES canales, sin preferencias, sin antirrepeticion y
# sin franja de silencio. Es para lo que Pau ha pedido AHORA (un parte a mano,
# el resultado de un encargo suyo): ahi no hay nada que filtrar, solo hay que
# entregarlo en los tres sitios a la vez.
#   avisar.sh mandar-ya "<texto>" [nivel]
cmd_mandar_ya() {
  local texto="${1:?falta el texto}" nivel="${2:-normal}"
  if mandar "$texto" "$nivel"; then
    log "ENVIADO-YA ($nivel): $texto"
    echo "enviado a los tres canales ($nivel)"
  else
    echo "avisar: no he podido mandarlo (mira $LOG)" >&2; exit 1
  fi
}

case "${1:-ayuda}" in
  mandar-ya) shift; cmd_mandar_ya "$@";;
  config)    cmd_config;;
  cola)      cmd_cola;;
  soltar)    cmd_soltar;;
  historial) shift; cmd_historial "$@";;
  ayuda|-h|--help) sed -n '2,40p' "$0" | sed 's/^# \{0,1\}//';;
  caida|recuperado|cuota|tarea|maquina|resumen|nota) cmd_avisar "$@";;
  *) echo "avisar: tipo desconocido '$1'. Tipos: caida recuperado cuota tarea maquina resumen nota" >&2
     echo "        Otras ordenes: config | cola | soltar | historial | mandar-ya" >&2; exit 1;;
esac
