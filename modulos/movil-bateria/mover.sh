#!/bin/bash
# Mueve carpetas del movil a un disco del servidor sin perder nada:
# copia cada fichero, comprueba su md5 en los dos lados y SOLO entonces lo
# borra del movil. Usa `movil` (bin/movil-ctl.sh) para hablar con el telefono.
#
# Uso: mover.sh DESTINO RUTA_MOVIL [RUTA_MOVIL...]
#   mover.sh /mnt/datos/copia-movil /sdcard/Download/viejo /sdcard/DCIM/2024
set -u
DEST="${1:?uso: mover.sh DESTINO RUTA_MOVIL [RUTA_MOVIL...]}"; shift
[ $# -ge 1 ] || { echo "falta al menos una RUTA_MOVIL" >&2; exit 2; }
TARGETS=("$@")
LOG="${MOVER_LOG:-$HOME/movil-bateria/mover.log}"
TRAER="${MOVIL_TRAER_DIR:-$HOME/.jarvis-chats/movil/archivos}"
mkdir -p "$DEST" "$(dirname "$LOG")"
sh_out(){ movil shell "$1" | python3 -c 'import sys,json;print(json.load(sys.stdin).get("salida",""),end="")'; }

ok=0; fail=0; bytes=0
for T in "${TARGETS[@]}"; do
  sh_out "find \"$T\" -type f" > /tmp/mover_lista.txt
  while IFS= read -r F; do
    [ -z "$F" ] && continue
    REL="${F#/sdcard/}"; mkdir -p "$DEST/$(dirname "$REL")"
    R=$(sh_out "md5sum \"$F\"" | cut -d' ' -f1)
    OUT=$(movil traer "$F" 2>&1); L=$(echo "$OUT" | sed -n 's/^Copiado al servidor: \(.*\) ([0-9.]* [KMG]*B)$/\1/p')
    [ -z "$L" ] && L="$TRAER/$(basename "$F")"
    if [ -f "$L" ] && mv -f "$L" "$DEST/$REL" && [ "$(md5sum "$DEST/$REL" | cut -d' ' -f1)" = "$R" ] && [ -n "$R" ]; then
      sh_out "rm \"$F\""; ok=$((ok+1)); bytes=$((bytes+$(stat -c %s "$DEST/$REL")))
    else
      fail=$((fail+1)); echo "FALLO: $F | $OUT" >> "$LOG"
    fi
  done < /tmp/mover_lista.txt
  sh_out "find \"$T\" -type d -empty -delete" >/dev/null
  echo "$(date +%T) hecho $T  ok=$ok fallos=$fail  $((bytes/1048576)) MB" >> "$LOG"
done
echo "FIN ok=$ok fallos=$fail total=$((bytes/1048576)) MB" | tee -a "$LOG"
