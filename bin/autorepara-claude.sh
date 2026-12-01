#!/usr/bin/env bash
# autorepara-claude.sh - SEGUNDO ESCALON de la autorreparacion de Jarvis (29/10/2026).
#
# Cuando las recetas fijas de autorepara.sh se agotan para un componente, en vez de molestar a Pau
# se llama a Claude (CLI `claude -p`, ya autenticado con la cuenta de Pau) para que DIAGNOSTIQUE y
# REPARE ese componente: lee logs, encuentra la causa, edita, verifica con la sonda del catalogo.
#
# Limites duros (ver prompt + permisos de herramientas + control aqui):
#   - plazo maximo AUTOREPARA_CLAUDE_PLAZO (600 s); un solo intento por componente cada
#     AUTOREPARA_CLAUDE_ENFRIA (4 h); tope global AUTOREPARA_CLAUDE_MAXDIA (6) y uno a la vez
#   - solo herramientas de lectura/diagnostico + Edit/Write en ~/jarvis-control y ~/.config/systemd/user;
#     Bash restringido a una lista blanca (systemctl --user, journalctl, cat, cp, grep...)
#   - backup .bak-FECHA antes de editar cualquier fichero; sin borrar, sin sudo, sin red, sin git push,
#     sin tocar .env/credenciales, sin mensajes a terceros
#   - la verificacion la hace ESTE script con la sonda del catalogo (no se fia de lo que diga Claude)
#   - informe en logs/autorepara-claude/<fecha>-<comp>.md ; registro en state/recetas.jsonl
#
# INTERRUPTOR: AUTOREPARA_CLAUDE=0 en ~/jarvis-control/autorepara.conf (o state/autorepara-claude.off)
#
# Uso: autorepara-claude.sh <componente> [--fondo] [--forzar]
#   --fondo   lanza el trabajo desacoplado (transient systemd unit) y vuelve YA. Imprime una de:
#             lanzado | off | enfriamiento | tope-dia | ocupado | sin-claude
#   --forzar  ignora el enfriamiento y el tope diario (no el interruptor)
set -uo pipefail
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
export PATH="$HOME/.local/bin:$HOME/.local/node24/bin:${NODE_BIN_DIR:+$NODE_BIN_DIR:}$PATH"

BASE=${JC_HOME:-$HOME/jarvis-control}
LOGD=$BASE/logs/autorepara-claude
ST=$BASE/state/autorepara-claude
DIR=$BASE/state/autorepara
RECETAS=$BASE/state/recetas.jsonl
LOG=$BASE/logs/autorepara.log
mkdir -p "$LOGD" "$ST" "$DIR"

AUTOREPARA_CLAUDE=1
[ -f "$BASE/autorepara.conf" ] && . "$BASE/autorepara.conf"
PLAZO=${AUTOREPARA_CLAUDE_PLAZO:-600}
ENFRIA=${AUTOREPARA_CLAUDE_ENFRIA:-14400}
MAXDIA=${AUTOREPARA_CLAUDE_MAXDIA:-6}
MODELO=${AUTOREPARA_CLAUDE_MODELO:-sonnet}
AVISAR=${AUTOREPARA_AVISAR:-$BASE/bin/avisar.sh}
CATALOGO=${AUTOREPARA_CATALOGO:-$BASE/bin/autorepara.catalogo.sh}
CLAUDE_BIN=${AUTOREPARA_CLAUDE_BIN:-claude}
T_PRUEBA=${AUTOREPARA_T_PRUEBA:-30}

N="${1:-}"; shift || true
FONDO=0; FORZAR=0
for a in "$@"; do case "$a" in --fondo) FONDO=1;; --forzar) FORZAR=1;; esac; done
[ -n "$N" ] || { echo "uso: $0 <componente> [--fondo] [--forzar]" >&2; exit 2; }
log() { echo "[$(date '+%F %T')] claude($N): $*" >> "$LOG"; return 0; }

# ---- puertas: interruptor, claude disponible, enfriamiento, tope diario, uno a la vez
if [ "$AUTOREPARA_CLAUDE" = 0 ] || [ -e "$BASE/state/autorepara-claude.off" ]; then echo off; exit 0; fi
command -v "$CLAUDE_BIN" >/dev/null 2>&1 || { log "no hay CLI claude"; echo sin-claude; exit 0; }
ahora=$(date +%s)
if [ "$FORZAR" != 1 ]; then
  ult=$(cat "$ST/$N.last" 2>/dev/null || echo 0)
  if [ $(( ahora - ult )) -lt "$ENFRIA" ]; then log "enfriamiento: ultimo intento hace $(( (ahora-ult)/60 )) min"; echo enfriamiento; exit 0; fi
  hoy=$(date +%F); usados=$(grep -c "^$hoy" "$ST/intentos.log" 2>/dev/null || true)
  if [ "${usados:-0}" -ge "$MAXDIA" ]; then log "tope diario ($MAXDIA) alcanzado"; echo tope-dia; exit 0; fi
fi
if [ "$FONDO" = 1 ]; then
  if pgrep -f "autorepara-claude.sh $N" -u "$(id -u)" 2>/dev/null | grep -qv "^$$\$"; then echo ocupado; exit 0; fi
  U="jarvis-autorepara-claude-$(date +%H%M%S)"
  env_args=(--setenv=AUTOREPARA_AVISAR="$AVISAR" --setenv=AUTOREPARA_CATALOGO="$CATALOGO" --setenv=AUTOREPARA_CLAUDE_PLAZO="$PLAZO"
            --setenv=AUTOREPARA_CLAUDE_MODELO="$MODELO" --setenv=AUTOREPARA_CLAUDE_BIN="$CLAUDE_BIN")
  [ "$FORZAR" = 1 ] && fz=--forzar || fz=
  if systemd-run --user --quiet --collect --unit="$U" "${env_args[@]}" "$0" "$N" $fz >/dev/null 2>&1; then
    log "lanzado en segundo plano ($U)"; echo lanzado
  else
    ( setsid nohup "$0" "$N" $fz >/dev/null 2>&1 9>&- & ); log "lanzado con setsid"; echo lanzado
  fi
  exit 0
fi

# ---- a partir de aqui: el trabajo en si (uno a la vez, global)
exec 8>"$ST/.lock"
flock -n 8 || { log "ya hay otra reparacion con Claude en curso"; echo ocupado; exit 0; }
date +%s > "$ST/$N.last"; echo "$(date '+%F %T') $N" >> "$ST/intentos.log"

# catalogo (para sonda y receta fija del componente)
NOMBRES=(); declare -A SONDA REPARA PROTEGE CONDICION
comp() { NOMBRES+=("$1"); SONDA[$1]="$2"; REPARA[$1]="$3"; PROTEGE[$1]="${4:-no}"; CONDICION[$1]="${5:-}"; }
pc_encendido() { ping -c1 -W2 ${PC_IP} >/dev/null 2>&1; }
puerto() { ss -ltn 2>/dev/null | grep -q ":$1 "; }
export -f pc_encendido puerto
. "$CATALOGO"
[ -n "${SONDA[$N]:-}" ] || { log "componente desconocido en el catalogo"; echo desconocido; exit 1; }
sonda_ok() { timeout "$T_PRUEBA" bash -c "${SONDA[$N]}" >/dev/null 2>&1; }

TS=$(date +%Y%m%d-%H%M%S)
INFORME=$LOGD/$TS-$N.md
DOSIER=$LOGD/$TS-$N.dosier.txt

receta() {  # $1=ok|fallo $2=detalle
  python3 - "$RECETAS" "$N" "$1" "$2" <<'PY' 2>/dev/null || true
import json, sys, time, os
f, nombre, res, det = sys.argv[1:5]
e = {"id": "autoclaude-%s-%s-%s" % (time.strftime("%y%m%d%H%M%S"), nombre[:20], os.getpid()),
     "encargo": "autorreparacion con Claude: " + nombre, "tipo": "autorepara-claude",
     "funciona": [det] if res == "ok" else [], "falla": [det] if res != "ok" else [],
     "veces": 1, "ts": time.strftime("%Y-%m-%d %H:%M:%S"), "claves": ["autorepara", "claude", nombre]}
open(f, "a").write(json.dumps(e, ensure_ascii=False) + "\n")
PY
}
avisar() { timeout 60 "$AVISAR" "$1" "$3" --clave "$2" >/dev/null 2>&1 && log "aviso $1 enviado" || log "aviso $1 NO se pudo enviar"; }
# marca el estado del marco (escalado=1 si no se arreglo, para que luego avise "recuperado")
estado_marco() {  # $1 = valor de EST_escalado
  [ -f "$DIR/$N.env" ] || return 0
  ( flock -w 60 9; sed -i "s/^EST_escalado=.*/EST_escalado=$1/" "$DIR/$N.env" ) 9>"$DIR/.lock"
}

# ---- dosier
{
  echo "# DOSIER de $N  ($(date '+%F %T'))"
  echo; echo "## Sonda del catalogo (exit 0 = sano)"; echo "${SONDA[$N]}"
  echo; echo "## Receta fija que NO lo arregla"; echo "${REPARA[$N]}"
  echo; echo "## Resultado de la sonda ahora"; sonda_ok && echo "SANO" || echo "FALLA"
  echo; echo "## Estado del marco (state/autorepara/$N.env)"; cat "$DIR/$N.env" 2>/dev/null
  echo; echo "## Log de autorepara.log (ultimas lineas de este componente)"; grep -F " $N" "$LOG" 2>/dev/null | tail -25
  echo; echo "## state/recetas.jsonl (ultimas entradas del componente)"
  grep -F "\"$N\"" "$RECETAS" 2>/dev/null | tail -6 | cut -c1-500
  for u in $(printf '%s\n%s\n' "${SONDA[$N]}" "${REPARA[$N]}" | grep -oE '[A-Za-z0-9@_.-]+\.(service|timer)' | sort -u); do
    echo; echo "## systemctl --user status $u"; systemctl --user status "$u" --no-pager -l 2>&1 | head -30
    echo; echo "## systemctl --user cat $u"; systemctl --user cat "$u" 2>&1 | head -60
    echo; echo "## journalctl --user -u $u (ultimas 60)"; journalctl --user -u "$u" -n 60 --no-pager 2>&1 | tail -60
  done
  echo; echo "## Unidades fallidas"; systemctl --user list-units --failed --no-legend --plain 2>&1 | head -20
} > "$DOSIER" 2>&1
log "dosier en $DOSIER; llamando a Claude (modelo $MODELO, plazo ${PLAZO}s)"

PROMPT=$(cat <<PROMPT_EOF
Eres el SEGUNDO ESCALON de autorreparacion de Jarvis (asistente domestico de Pau, servidor Linux, codigo en $BASE).
El componente "$N" lleva rato fallando y las recetas fijas (reset-failed/restart) se han agotado sin arreglarlo. Es un fallo que
el catalogo no sabe resolver: tu trabajo es DIAGNOSTICAR la causa real y REPARARLA, y comprobar que queda bien.

DOSIER con el estado actual, logs y la receta que fallo: $DOSIER   (leelo primero)
SONDA que decide si esta sano (exit 0 = sano): ${SONDA[$N]}

Metodo: 1) lee el dosier; 2) investiga con journalctl --user, systemctl --user status/cat, leyendo los ficheros implicados; 3) identifica la causa
raiz; 4) haz la correccion MINIMA; 5) recarga/reinicia SOLO ese componente (systemctl --user daemon-reload / restart de su unidad) y
6) comprueba con la sonda (ejecuta el comando de la SONDA con bash -c y mira el exit code).

PERMISO: solo para diagnosticar y reparar el componente "$N" de Jarvis. Puedes editar ficheros bajo $BASE y ~/.config/systemd/user.
LIMITES DUROS (si algo exige romperlos, NO lo hagas y explicalo en el informe):
- ANTES de editar cualquier fichero, copia de seguridad: cp -a FICHERO FICHERO.bak-\$(date +%Y%m%d-%H%M%S)
- PROHIBIDO borrar datos o ficheros, vaciar logs/BD, apagar/reiniciar el PC o el servidor, sudo, tocar otros servicios no relacionados.
- PROHIBIDO leer o modificar credenciales, claves, tokens, ficheros .env, secrets.env, config.env.
- PROHIBIDO enviar mensajes a terceros o hacer acciones externas (correo, WhatsApp, Telegram, peticiones de red, ssh), y git push/commit.
- No arregles otros problemas que veas: solo $N. Si la causa es externa (credencial caducada, disco lleno, PC apagado, cuenta sin sesion), no la fuerces: diagnosticala y di que necesita Pau.
- Tienes ~$((PLAZO/60)) minutos como maximo.

RESPUESTA FINAL (obligatoria, en espanol, exactamente con estas lineas al principio, sin markdown en las etiquetas):
RESULTADO: ARREGLADO   (o)   RESULTADO: NO_ARREGLADO
CAUSA: <una frase con la causa raiz>
CAMBIOS: <una frase: que fichero/valor cambiaste y donde esta el .bak; o "ninguno">
NECESITA_PAU: <una frase: que debe hacer Pau si no esta arreglado; o "nada">
Despues, si quieres, detalle breve del diagnostico.
PROMPT_EOF
)

SALIDA=$LOGD/$TS-$N.claude.json
PERMS=( "Read" "Edit" "Write"
  "Bash(systemctl --user:*)" "Bash(journalctl:*)" "Bash(systemd-analyze:*)"
  "Bash(cat:*)" "Bash(ls:*)" "Bash(cp:*)" "Bash(grep:*)" "Bash(head:*)" "Bash(tail:*)" "Bash(diff:*)" "Bash(stat:*)" "Bash(date:*)"
  "Bash(bash -n:*)" "Bash(python3 -m py_compile:*)" "Bash(bash -c:*)" "Bash(ss:*)" "Bash(ps:*)" "Bash(which:*)" "Bash(command -v:*)" "Bash(timeout:*)" "Bash(echo:*)" "Bash(test:*)" "Bash(id:*)" )
DENY=( "Bash(rm:*)" "Bash(sudo:*)" "Bash(git:*)" "Bash(curl:*)" "Bash(wget:*)" "Bash(ssh:*)" "Bash(scp:*)" "Bash(rsync:*)" "Bash(nc:*)"
  "Bash(reboot:*)" "Bash(shutdown:*)" "Bash(poweroff:*)" "Bash(halt:*)" "Bash(kill:*)" "Bash(pkill:*)" "Bash(mv:*)" "Bash(dd:*)" "Bash(truncate:*)"
  "Bash(systemctl --user stop:*)" "Bash(systemctl --user disable:*)" "Bash(systemctl --user mask:*)" "Bash(systemctl poweroff:*)"
  "Read(**/*.env)" "Read(**/.env*)" "Read(**/secrets*)" "Read(**/*.pem)" "Read(**/*.key)" "Read(**/.ssh/**)" "Read(**/.claude/.credentials*)"
  "Edit(**/*.env)" "Write(**/*.env)" "Bash(cat *.env*)" "Bash(cat *secrets*)" "Bash(grep *.env*)" )

( cd "$BASE" && timeout --kill-after=20 "$PLAZO" "$CLAUDE_BIN" -p "$PROMPT" --model "$MODELO" --output-format json \
    --permission-mode default --no-session-persistence --max-turns 60 \
    --add-dir "$BASE" --add-dir "$HOME/.config/systemd/user" \
    --allowedTools "${PERMS[@]}" --disallowedTools "${DENY[@]}" < /dev/null ) > "$SALIDA" 2> "$SALIDA.err"
RC=$?

RESP=$(python3 - "$SALIDA" <<'PY' 2>/dev/null
import json, sys
try: print(json.load(open(sys.argv[1])).get("result", ""))
except Exception as e: print("")
PY
)
[ "$RC" = 124 ] || [ "$RC" = 137 ] && RESP="${RESP}
(PLAZO AGOTADO: ${PLAZO}s)"
campo() { printf '%s\n' "$RESP" | grep -m1 "^$1:" | sed "s/^$1: *//" | cut -c1-300; }
CAUSA=$(campo CAUSA); CAMBIOS=$(campo CAMBIOS); NEC=$(campo NECESITA_PAU)

sleep 3
if sonda_ok; then SANO=1; else SANO=0; fi

{
  echo "# Informe autorepara-claude: $N  ($TS)"
  echo; echo "- Sonda tras la reparacion (la comprueba el script, no Claude): $([ $SANO = 1 ] && echo SANO || echo FALLA)"
  echo "- Codigo de salida de claude: $RC (124/137 = plazo agotado)"
  echo "- Dosier: $DOSIER"; echo "- Salida cruda: $SALIDA"
  echo; echo "## Respuesta de Claude"; echo; echo "${RESP:-(sin respuesta; ver $SALIDA.err)}"
} > "$INFORME"
log "terminado rc=$RC sonda=$([ $SANO = 1 ] && echo sana || echo falla); informe $INFORME"

if [ "$SANO" = 1 ]; then
  receta ok "reparado por Claude. Causa: ${CAUSA:-?}. Cambios: ${CAMBIOS:-?}. Informe: $INFORME"
  avisar recuperado "autorepara-claude-$N" "Reparado por Claude: $N vuelve a funcionar. Causa: ${CAUSA:-no indicada}. Que cambio: ${CAMBIOS:-no indicado}. Informe: $INFORME"
  rm -f "$DIR/$N.env"   # el marco empieza de cero; ya hemos avisado nosotros, no hace falta otro aviso
  echo arreglado
else
  receta fallo "Claude no lo arreglo. Causa: ${CAUSA:-?}. Necesita: ${NEC:-?}. Informe: $INFORME"
  estado_marco 1        # ya se avisa aqui; si luego vuelve solo, el marco manda el "recuperado"
  resumen=$(printf '%s\n' "$RESP" | tr '\n' ' ' | cut -c1-500)
  avisar caida "autorepara-$N" "No consigo reparar $N ni con las recetas fijas ni con Claude. Causa probable: ${CAUSA:-sin diagnostico}. Hace falta: ${NEC:-que lo mires}. Resumen: ${resumen:-sin respuesta}. Informe completo: $INFORME"
  echo no-arreglado
fi
exit 0
