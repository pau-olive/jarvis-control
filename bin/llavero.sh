#!/usr/bin/env bash
# llavero.sh — El llavero de Jarvis: UN solo sitio para las credenciales de Pau.
#
# Por que existe: las claves estaban desperdigadas (variables de entorno del
# unit del gateway, ~/.openclaw/openclaw.json, jarvis-control/config.env y
# secrets.env, gemini_keys.json...). Esto es el sitio unico.
#
# Donde guarda:  $HOME/.jarvis-llavero/llavero.json
#   - un unico fichero JSON, permisos 600, dueno el usuario, directorio 700
#   - FUERA de ~/.openclaw/workspace a proposito: el agente lee el workspace
#     entero, y las claves no deben estar ahi a la vista
#   - el formato (JSON plano servicio -> valor) es exactamente el que OpenClaw
#     entiende como "secret provider" de tipo file/json, asi que openclaw.json
#     puede apuntar aqui en vez de llevar las claves dentro (ver ACCESOS.md)
#
# Uso:
#   llavero.sh guardar <servicio> [clave]   sin clave, la pide por stdin/teclado
#   llavero.sh leer <servicio>              imprime SOLO el valor
#   llavero.sh lista                        que servicios hay (NUNCA los valores)
#   llavero.sh quitar <servicio>
#   llavero.sh existe <servicio>            codigo 0/1, no imprime nada
#   llavero.sh ruta                         la ruta del fichero del llavero
#
# En scripts:  TOKEN="$(${JC_HOME:-$HOME/jarvis-control}/bin/llavero.sh leer github)"
# Nunca pongas una clave dentro de un script ni en un mensaje: se lee de aqui.

set -euo pipefail

LLAVERO_DIR="${JARVIS_LLAVERO_DIR:-$HOME/.jarvis-llavero}"
LLAVERO="$LLAVERO_DIR/llavero.json"

muere() { echo "llavero: $*" >&2; exit 1; }

asegurar() {
  mkdir -p "$LLAVERO_DIR"
  chmod 700 "$LLAVERO_DIR"
  [ -f "$LLAVERO" ] || { umask 077; echo '{}' > "$LLAVERO"; }
  chmod 600 "$LLAVERO"
}

validar_nombre() {
  local n="${1:-}"
  [ -n "$n" ] || muere "falta el nombre del servicio"
  case "$n" in
    *[!A-Za-z0-9_.-]*) muere "nombre invalido '$n' (solo letras, numeros, . _ -)";;
  esac
}

# Toda la manipulacion del JSON en python3: escribe a un temporal con permisos
# 600 y lo mueve encima, para que nunca exista una version del fichero legible
# por otros ni un fichero a medias si algo se corta.
py() { LLAVERO="$LLAVERO" python3 -c "$1" "${@:2}"; }

cmd_guardar() {
  local servicio="${1:-}"; validar_nombre "$servicio"
  local valor
  if [ $# -ge 2 ]; then
    valor="$2"
  else
    if [ -t 0 ]; then
      printf 'Clave para %s (no se ve al teclear): ' "$servicio" >&2
      read -rs valor; echo >&2
    else
      IFS= read -r valor || true
    fi
  fi
  [ -n "$valor" ] || muere "la clave esta vacia"
  asegurar
  VALOR="$valor" py '
import json, os, sys, tempfile
ruta = os.environ["LLAVERO"]
servicio = sys.argv[1]
valor = os.environ["VALOR"]
datos = json.load(open(ruta))
datos[servicio] = valor
fd, tmp = tempfile.mkstemp(dir=os.path.dirname(ruta), prefix=".llavero.")
os.fchmod(fd, 0o600)
with os.fdopen(fd, "w") as f:
    json.dump(datos, f, indent=1, ensure_ascii=False, sort_keys=True)
    f.write("\n")
os.replace(tmp, ruta)
cola = valor[-4:] if len(valor) > 4 else "****"
print(f"guardado: {servicio} (…{cola}, {len(valor)} caracteres)")
' "$servicio"
}

cmd_leer() {
  local servicio="${1:-}"; validar_nombre "$servicio"
  asegurar
  py '
import json, os, sys
datos = json.load(open(os.environ["LLAVERO"]))
s = sys.argv[1]
if s not in datos:
    sys.exit(f"llavero: no hay ninguna clave para \"{s}\" (mira: llavero.sh lista)")
sys.stdout.write(datos[s])
' "$servicio"
}

cmd_existe() {
  local servicio="${1:-}"; validar_nombre "$servicio"
  asegurar
  py '
import json, os, sys
datos = json.load(open(os.environ["LLAVERO"]))
sys.exit(0 if sys.argv[1] in datos else 1)
' "$servicio"
}

cmd_lista() {
  asegurar
  py '
import json, os, time
ruta = os.environ["LLAVERO"]
datos = json.load(open(ruta))
if not datos:
    print("(el llavero esta vacio — guarda algo con: llavero.sh guardar <servicio>)")
else:
    print("%-28s%-10s%-8s" % ("SERVICIO", "FINAL", "LARGO"))
    for k in sorted(datos):
        v = datos[k]
        cola = "…" + v[-4:] if len(v) > 4 else "****"
        print("%-28s%-10s%-8d" % (k, cola, len(v)))
    print()
    print(f"{len(datos)} clave(s). Ultimo cambio del llavero: "
          + time.strftime("%Y-%m-%d %H:%M", time.localtime(os.path.getmtime(ruta))))
print()
print("Solo se ensenan los 4 ultimos caracteres. Para el valor: llavero.sh leer <servicio>")
'
}

cmd_quitar() {
  local servicio="${1:-}"; validar_nombre "$servicio"
  asegurar
  py '
import json, os, sys, tempfile
ruta = os.environ["LLAVERO"]
s = sys.argv[1]
datos = json.load(open(ruta))
if s not in datos:
    sys.exit(f"llavero: no hay ninguna clave para \"{s}\"")
del datos[s]
fd, tmp = tempfile.mkstemp(dir=os.path.dirname(ruta), prefix=".llavero.")
os.fchmod(fd, 0o600)
with os.fdopen(fd, "w") as f:
    json.dump(datos, f, indent=1, ensure_ascii=False, sort_keys=True)
    f.write("\n")
os.replace(tmp, ruta)
print(f"quitada del llavero: {s}")
' "$servicio"
  echo "OJO: esto la borra de aqui, pero NO la revoca en el servicio."
  echo "     Como revocar cada una: ${JC_HOME:-$HOME/jarvis-control}/ACCESOS.md"
}

cmd_ruta() { asegurar; printf '%s\n' "$LLAVERO"; }

cmd_ayuda() { sed -n '2,30p' "$0" | sed 's/^# \{0,1\}//'; }

case "${1:-ayuda}" in
  guardar) shift; cmd_guardar "$@";;
  leer)    shift; cmd_leer "$@";;
  lista)   shift; cmd_lista "$@";;
  quitar)  shift; cmd_quitar "$@";;
  existe)  shift; cmd_existe "$@";;
  ruta)    shift; cmd_ruta "$@";;
  ayuda|-h|--help) cmd_ayuda;;
  *) muere "orden desconocida '${1}'. Usa: guardar | leer | lista | quitar | existe | ruta";;
esac
