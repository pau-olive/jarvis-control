#!/usr/bin/env bash
# jarvis-sync.sh — sincronizador de Jarvis (se copia igual en TODAS las maquinas).
#
# El servidor de casa es la FUENTE DE LA VERDAD. Cada maquina se trae de alli lo
# que le toca segun su ROL (definido en /etc/jarvis-sync.conf, que es propio de
# cada maquina y NUNCA se sincroniza).
#
# La conexion la abre SIEMPRE la maquina cliente hacia el servidor: el portatil
# esta detras de NAT y el servidor no puede iniciarla. Por eso esto es un "pull"
# por rsync sobre SSH lanzado por un timer local, no un "push" desde el servidor.
#
# Reglas de seguridad:
#   - Nunca borra ficheros locales (rsync SIN --delete).
#   - Antes de sustituir un fichero existente, copia en $JS_BACKUPS.
#   - Si el servidor no responde, NO toca nada: deja la maquina como estaba,
#     lo anota en el log y sale con codigo 2. Jarvis sigue funcionando.
#
# Uso:
#   jarvis-sync.sh            -> sincroniza (lo que hace el timer)
#   jarvis-sync.sh estado     -> una linea diciendo si esta al dia y desde cuando
#   jarvis-sync.sh --dry-run  -> ensena que cambiaria, sin tocar nada
#
# Quien lo llama: jarvis-sync-escucha.sh en cuanto algo cambia en el servidor
# (actualizacion inmediata) y jarvis-sync.timer cada 5 min (red de seguridad).
set -u

# systemd NO define HOME en los servicios de sistema. Sin esto, con `set -u` el
# script moria en la primera ruta que usara ~ (y la sincronizacion no ocurria).
if [ -z "${HOME:-}" ]; then
  HOME="$(getent passwd "$(id -u)" 2>/dev/null | cut -d: -f6)"
  [ -n "$HOME" ] || HOME=/root
  export HOME
fi

CONF=/etc/jarvis-sync.conf
if [ ! -r "$CONF" ]; then
  echo "jarvis-sync: falta $CONF (fichero propio de esta maquina, ver SINCRONIZACION.md)" >&2
  exit 1
fi
# shellcheck disable=SC1090
. "$CONF"

JS_ROL="${JS_ROL:?falta JS_ROL en $CONF}"
JS_SRV_HOST="${JS_SRV_HOST:?falta JS_SRV_HOST en $CONF}"
JS_SRV_PORT="${JS_SRV_PORT:-222}"
JS_SRV_USER="${JS_SRV_USER:-jarvis}"
JS_SRV_KEY="${JS_SRV_KEY:?falta JS_SRV_KEY en $CONF}"
JS_SRV_HOME="${JS_SRV_HOME:-${JC_HOME:-$HOME/jarvis-control}}"
JS_BACKUPS="${JS_BACKUPS:-$HOME/backups}"
JS_LOG="${JS_LOG:-$HOME/jarvis-sync.log}"
JS_ESTADO="${JS_ESTADO:-$HOME/.jarvis-sync-estado.json}"
JS_UNITS_USER_DIR="${JS_UNITS_USER_DIR:-$HOME/.config/systemd/user}"

SELLO="$(date '+%Y%m%d-%H%M%S')"
HOSTNAME_CORTO="$(hostname -s 2>/dev/null || hostname)"

mkdir -p "$JS_BACKUPS" "$(dirname "$JS_LOG")" "$(dirname "$JS_ESTADO")" 2>/dev/null

log() { printf '[%s] %s\n' "$(date '+%F %T')" "$*" >>"$JS_LOG"; }

SSH_OPTS=(-i "$JS_SRV_KEY" -o IdentitiesOnly=yes -o BatchMode=yes
          -o ConnectTimeout=15 -o StrictHostKeyChecking=accept-new
          -o ServerAliveInterval=10 -o ServerAliveCountMax=3)

ssh_srv() { ssh "${SSH_OPTS[@]}" -p "$JS_SRV_PORT" "${JS_SRV_USER}@${JS_SRV_HOST}" "$@"; }

# Lo que nunca viaja: copias .bak, cachés, secretos y estado/logs de cada maquina.
EXCL=(--exclude='*.bak' --exclude='*.bak-*' --exclude='*.bak.*'
      --exclude='__pycache__/' --exclude='*.pyc'
      --exclude='secrets.env' --exclude='.env' --exclude='*.key' --exclude='*.pem'
      --exclude='.venv*/' --exclude='state/' --exclude='logs/' --exclude='.git/')

# --- huella del contenido del servidor para este rol -------------------------
# Sirve para decir "al dia / desfasado" sin bajarse nada.
huella_remota() {
  local origenes="$1"
  ssh_srv "cd '$JS_SRV_HOME' 2>/dev/null || exit 9
    for p in $origenes; do
      [ -e \"\$p\" ] || continue
      find \"\$p\" -type f \\
        ! -name '*.bak' ! -name '*.bak-*' ! -name '*.pyc' \\
        ! -path '*/__pycache__/*' ! -path '*/state/*' ! -path '*/logs/*' \\
        -printf '%p %s %T@\n' 2>/dev/null
    done | sort | sha256sum | cut -c1-16"
}

# --- manifiesto ---------------------------------------------------------------
# Formato: ROL|ORIGEN (relativo a jarvis-control)|DESTINO absoluto|MODO
# MODO: exec | plano | units-system | units-user
MANIFIESTO_LOCAL="$HOME/jarvis-control/sync/manifiesto.conf"

leer_manifiesto() {
  # Siempre el del servidor si se puede (es la fuente); si no, el ultimo bueno.
  local tmp; tmp="$(mktemp)"
  if ssh_srv "cat '$JS_SRV_HOME/sync/manifiesto.conf'" >"$tmp" 2>/dev/null && [ -s "$tmp" ]; then
    # Copia de respaldo por si un dia no hay servidor. Solo se reescribe si de
    # verdad cambio: si no, su fecha cambiaria en cada pasada y rsync lo daria
    # por modificado eternamente (ruido en el log y transferencias inutiles).
    if ! cmp -s "$tmp" "$MANIFIESTO_LOCAL" 2>/dev/null; then
      mkdir -p "$(dirname "$MANIFIESTO_LOCAL")"
      cp "$tmp" "$MANIFIESTO_LOCAL"
    fi
    echo "$tmp"; return 0
  fi
  rm -f "$tmp"
  [ -r "$MANIFIESTO_LOCAL" ] && { echo "$MANIFIESTO_LOCAL"; return 0; }
  return 1
}

expandir() { local d="$1"; d="${d/#\~/$HOME}"; echo "$d"; }

# --- copia de seguridad de lo que se va a sustituir ---------------------------
respaldar_cambios() {
  local origen="$1" destino="$2"; shift 2
  local linea rel dest_f
  # -i en modo simulacion: nos dice exactamente que ficheros cambiarian.
  while IFS= read -r linea; do
    case "$linea" in
      \>f*) : ;;   # fichero que se transfiere
      *) continue ;;
    esac
    rel="${linea#* }"
    if [ -d "$destino" ] || [ "${destino: -1}" = "/" ]; then
      dest_f="${destino%/}/$rel"
    else
      dest_f="$destino"
    fi
    [ -f "$dest_f" ] || continue
    cp -p "$dest_f" "$JS_BACKUPS/$(basename "$dest_f").bak-$SELLO" 2>/dev/null \
      && log "respaldo: $dest_f -> $JS_BACKUPS/$(basename "$dest_f").bak-$SELLO"
  done < <(rsync -rlt --dry-run --itemize-changes "${EXCL[@]}" "$@" "$origen" "$destino" 2>/dev/null)
}

# --- sincronizacion -----------------------------------------------------------
DRY=0
[ "${1:-}" = "--dry-run" ] && DRY=1

sincronizar() {
  local mani; mani="$(leer_manifiesto)" || {
    log "ERROR: sin manifiesto (servidor inaccesible y no hay copia local). No se toca nada."
    return 2
  }

  # ¿Responde el servidor? Si no, se sale limpiamente sin tocar nada.
  if ! ssh_srv true 2>/dev/null; then
    log "AVISO: servidor $JS_SRV_HOST:$JS_SRV_PORT inaccesible. La maquina sigue con lo que tenia."
    return 2
  fi

  local origenes="" cambios=0 units_sistema=0 units_usuario=0
  local units_cambiadas=""   # SOLO estas se reinician; no se toca ningun otro servicio
  local rol origen destino modo

  while IFS='|' read -r rol origen destino modo; do
    rol="$(echo "${rol:-}" | xargs)"          # el manifiesto se escribe con espacios para que se lea
    case "$rol" in ''|\#*) continue ;; esac
    [ "$rol" = "$JS_ROL" ] || continue
    origen="$(echo "$origen" | xargs)"; destino="$(expandir "$(echo "$destino" | xargs)")"
    modo="$(echo "$modo" | xargs)"
    origenes="$origenes '$origen'"

    case "$modo" in
      units-system) destino="${JS_UNITS_SYSTEM_DIR:-/etc/systemd/system}/" ;;
      units-user)   destino="$JS_UNITS_USER_DIR/" ;;
    esac

    # El destino puede ser carpeta o fichero suelto.
    if [ "${origen: -1}" = "/" ]; then mkdir -p "$destino"; else mkdir -p "$(dirname "$destino")"; fi

    local ORI="${JS_SRV_USER}@${JS_SRV_HOST}:${JS_SRV_HOME}/${origen}"
    local RSH="ssh -i $JS_SRV_KEY -o IdentitiesOnly=yes -o BatchMode=yes -o ConnectTimeout=15 -o StrictHostKeyChecking=accept-new -p $JS_SRV_PORT"

    if [ "$DRY" = 1 ]; then
      echo "--- $origen -> $destino ($modo)"
      rsync -rlt --dry-run --itemize-changes -e "$RSH" "${EXCL[@]}" "$ORI" "$destino"
      continue
    fi

    respaldar_cambios "$ORI" "$destino" -e "$RSH"

    local salida
    salida="$(rsync -rlt --itemize-changes -e "$RSH" "${EXCL[@]}" "$ORI" "$destino" 2>&1)"
    local rc=$?
    if [ $rc -ne 0 ]; then
      log "ERROR rsync ($origen -> $destino): rc=$rc :: $(echo "$salida" | tail -3 | tr '\n' ' ')"
      continue
    fi
    local n; n="$(echo "$salida" | grep -c '^[<>ch.]f' || true)"
    if [ "$n" -gt 0 ]; then
      cambios=$((cambios + n))
      log "actualizado ($n) $origen -> $destino"
      echo "$salida" | grep '^[<>ch.]f' | while read -r l; do log "   $l"; done
      case "$modo" in
        units-system) units_sistema=1 ;;
        units-user)   units_usuario=1 ;;
      esac
      if [ "$modo" = "units-system" ] || [ "$modo" = "units-user" ]; then
        units_cambiadas="$units_cambiadas $(echo "$salida" | awk '/^[<>ch.]f/ {print $2}' | tr '\n' ' ')"
      fi
      # Si cambia un script que ES el ejecutable de un servicio con su mismo
      # nombre (p.ej. jarvis-sync-escucha.sh -> jarvis-sync-escucha.service),
      # hay que reiniciarlo o seguiria corriendo la version vieja en memoria.
      if [ "$modo" = "exec" ]; then
        local f base
        for f in $(echo "$salida" | awk '/^[<>ch.]f/ {print $2}'); do
          base="$(basename "$f" .sh)"
          case "$base" in
            jarvis-sync) continue ;;   # a nosotros mismos, nunca
          esac
          if [ -f "${JS_UNITS_SYSTEM_DIR:-/etc/systemd/system}/${base}.service" ]; then
            units_cambiadas="$units_cambiadas ${base}.service"
            units_sistema=1
          fi
        done
      fi
    fi

    # Permisos de ejecucion: se aplican SIEMPRE, no solo cuando hay cambios,
    # porque rsync puede haber traido el fichero antes de que existiera el modo.
    if [ "$modo" = "exec" ]; then
      find "$destino" -maxdepth 1 -type f \( -name '*.sh' -o -name '*.py' -o -name 'jarvis*' \) \
        -exec chmod 755 {} + 2>/dev/null
    fi
  done <"$mani"

  # Servicios: recargar solo si cambio algun unit, y reiniciar los que ya estaban
  # activos. jarvis-sync.* se excluye: reiniciarnos a nosotros mismos nos mataria.
  if [ "$units_sistema" = 1 ]; then
    systemctl daemon-reload 2>/dev/null && log "systemd (sistema): daemon-reload"
    recargar_units "" "$units_cambiadas"
  fi
  if [ "$units_usuario" = 1 ]; then
    systemctl --user daemon-reload 2>/dev/null && log "systemd (usuario): daemon-reload"
    recargar_units "--user" "$units_cambiadas"
  fi

  [ "$DRY" = 1 ] && return 0

  # Huella y latido: se guarda aqui y se deja en el servidor para el vigia.
  local h; h="$(huella_remota "$origenes")"
  cat >"$JS_ESTADO" <<EOF
{"host":"$HOSTNAME_CORTO","rol":"$JS_ROL","ts":"$(date '+%F %T')","epoch":$(date +%s),"huella":"$h","cambios":$cambios}
EOF
  ssh_srv "mkdir -p '$JS_SRV_HOME/sync/estado' && cat > '$JS_SRV_HOME/sync/estado/${HOSTNAME_CORTO}.json'" \
    <"$JS_ESTADO" 2>/dev/null || log "AVISO: no se pudo dejar el latido en el servidor"

  log "sincronizacion OK (rol=$JS_ROL, ficheros cambiados=$cambios, huella=$h)"
  return 0
}

# Reinicia UNICAMENTE las unidades cuyo fichero acaba de cambiar, y solo si ya
# estaban activas. Nada mas se toca: los servicios propios de la maquina (el
# relay del tunel, el HUD, ...) no se reinician por sincronizar.
recargar_units() {
  local ambito="$1" lista="$2" u
  for u in $lista; do
    case "$u" in
      *.service|*.timer) : ;;
      *) continue ;;
    esac
    # No nos reiniciamos a nosotros mismos: nos mataria a mitad de faena.
    case "$u" in jarvis-sync.service) continue ;; esac
    if systemctl $ambito is-enabled --quiet "$u" 2>/dev/null || systemctl $ambito is-active --quiet "$u" 2>/dev/null; then
      systemctl $ambito reenable "$u" >/dev/null 2>&1
      systemctl $ambito restart --no-block "$u" 2>/dev/null && log "unidad recargada: $u $ambito"
    else
      log "unidad nueva sin habilitar (no se arranca sola): $u"
    fi
  done
}

# --- estado -------------------------------------------------------------------
estado() {
  local ts="?" huella_local="?" epoch=0
  if [ -r "$JS_ESTADO" ]; then
    ts="$(sed -n 's/.*"ts":[[:space:]]*"\([^"]*\)".*/\1/p' "$JS_ESTADO")"
    huella_local="$(sed -n 's/.*"huella":[[:space:]]*"\([^"]*\)".*/\1/p' "$JS_ESTADO")"
    epoch="$(sed -n 's/.*"epoch":[[:space:]]*\([0-9]\+\).*/\1/p' "$JS_ESTADO")"
    [ -z "$epoch" ] && epoch=0
  fi
  local desde="nunca"
  if [ "${epoch:-0}" -gt 0 ]; then
    local d=$(( $(date +%s) - epoch )) 
    if   [ $d -lt 120 ]   ; then desde="hace $((d))s"
    elif [ $d -lt 7200 ]  ; then desde="hace $((d/60)) min"
    else                        desde="hace $((d/3600)) h"; fi
  fi

  local mani; mani="$(leer_manifiesto 2>/dev/null)" || {
    echo "$HOSTNAME_CORTO ($JS_ROL): SIN CONTACTO con el servidor; ultima sincronizacion $ts ($desde)"; return 2; }
  local origenes="" rol origen resto
  while IFS='|' read -r rol origen resto; do
    rol="$(echo "${rol:-}" | xargs)"
    case "$rol" in ''|\#*) continue ;; esac
    [ "$rol" = "$JS_ROL" ] || continue
    origenes="$origenes '$(echo "$origen" | xargs)'"
  done <"$mani"

  local h; h="$(huella_remota "$origenes" 2>/dev/null)"
  if [ -z "$h" ]; then
    echo "$HOSTNAME_CORTO ($JS_ROL): SIN CONTACTO con el servidor; ultima sincronizacion $ts ($desde)"; return 2
  fi
  if [ "$h" = "$huella_local" ]; then
    echo "$HOSTNAME_CORTO ($JS_ROL): AL DIA con el servidor desde $ts ($desde)"; return 0
  fi
  echo "$HOSTNAME_CORTO ($JS_ROL): DESFASADO (servidor=$h, aqui=$huella_local); ultima sincronizacion $ts ($desde)"
  return 1
}

case "${1:-sync}" in
  estado|status) estado ;;
  sync|--dry-run)
    # El timer de seguridad y la escucha inmediata pueden coincidir: cerrojo para
    # que no haya dos sincronizaciones pisandose.
    exec 9>"${JS_LOCK:-/tmp/jarvis-sync.lock}"
    if ! flock -w 120 9; then
      log "otra sincronizacion en curso; esta se salta"
      exit 0
    fi
    sincronizar ;;
  log) tail -n "${2:-40}" "$JS_LOG" ;;
  *) echo "Uso: $(basename "$0") [sync|estado|--dry-run|log [n]]" >&2; exit 64 ;;
esac
