#!/usr/bin/env bash
# Pone musica DE VERDAD en el PC de Pau, y lo comprueba.
#
# Por que existe: pidiendole "abre YouTube y ponme una cancion", el agente se
# inventaba el identificador del video de memoria (usaba una y otra vez
# 5qap5aO4i9A, el viejo directo de lofi, que lleva anos caido y da
# "status":"UNPLAYABLE"), lo abria, y anunciaba "reproduciendo musica, Senor".
# Luego intentaba darle al play con un clic a ciegas en unas coordenadas
# inventadas (raton 500 500). Falla igual con el modelo pequeno y con el grande,
# porque para el modelo un ID de 11 caracteres se parece a un dato que sabe.
#
# La unica forma de que no se lo invente es no dejarle elegirlo: aqui se BUSCA
# en YouTube, se coge un ID real de los resultados, se comprueba que se puede
# reproducir, y despues se verifica que por los altavoces sale sonido de verdad.
# Verificar deja de ser una regla de buena conducta y pasa a ser parte del
# comando.
set -uo pipefail
BASE=${JC_HOME:-$HOME/jarvis-control}
PC="$BASE/bin/pc-ctl.sh"

BUSQUEDA="${*:-musica para trabajar}"
[ "${1:-}" = "-h" ] && { echo "uso: musica.sh '<que poner>'"; exit 0; }

VID=$(python3 - "$BUSQUEDA" <<'PY'
import re, sys, urllib.parse, urllib.request
q = sys.argv[1]
cab = {"User-Agent": "Mozilla/5.0", "Accept-Language": "es-ES,es"}
try:
    u = "https://www.youtube.com/results?search_query=" + urllib.parse.quote(q)
    h = urllib.request.urlopen(urllib.request.Request(u, headers=cab), timeout=25)
    html = h.read().decode("utf-8", "replace")
except Exception as e:
    print("", f"no he podido buscar en YouTube ({type(e).__name__})", sep="\t"); raise SystemExit
vistos, malos = [], []
for v in re.findall(r'"videoId":"([A-Za-z0-9_-]{11})"', html):
    if v in vistos:
        continue
    vistos.append(v)
    if len(vistos) > 6:
        break
    # No basta con que aparezca: hay que poder REPRODUCIRLO.
    try:
        p = urllib.request.urlopen(urllib.request.Request(
            f"https://www.youtube.com/watch?v={v}", headers=cab), timeout=25)
        pag = p.read().decode("utf-8", "replace")
    except Exception:
        malos.append(v); continue
    est = re.search(r'"status":"([A-Z_]+)"', pag)
    if est and est.group(1) != "OK":
        malos.append(v); continue
    tit = re.search(r'<meta name="title" content="([^"]*)"', pag)
    # El titulo viene con entidades HTML (&amp;, &#39;): sin desescapar, Jarvis
    # las lee en alto tal cual ("Fito ampersand Fitipaldis").
    import html as _html
    limpio = _html.unescape(tit.group(1) if tit else "").replace("\t", " ")
    print(v, limpio, sep="\t")
    raise SystemExit
print("", f"ninguno de los {len(vistos)} primeros resultados se puede reproducir", sep="\t")
PY
)
ID=$(printf '%s' "$VID" | cut -f1)
TITULO=$(printf '%s' "$VID" | cut -f2-)

if [ -z "$ID" ]; then
  echo "NO he puesto musica: ${TITULO:-no he encontrado ningun video reproducible}" >&2
  exit 1
fi

"$PC" show "https://www.youtube.com/watch?v=$ID" >/dev/null 2>&1 || {
  echo "NO he puesto musica: el video $ID existe pero no he podido abrirlo en su pantalla" >&2
  exit 1
}

# Comprobacion de verdad: ¿SUENA? `pc-ctl.sh audio` mide el pico real de Core
# Audio, asi que distingue "la pagina esta abierta" de "esta sonando".
#
# Se hace con REINTENTOS, no de un disparo: entre que la pagina carga, sale un
# anuncio y el video arranca pasan varios segundos, y midiendo una sola vez se
# daba por mudo algo que si acababa sonando. Medido: a la primera pasada el pico
# es 0 y a la segunda o tercera ya da 0,08.
#
# OJO con el foco: `foco 'YouTube'` coge la PRIMERA ventana cuyo titulo contenga
# esa palabra, y con varias pestanas de YouTube abiertas suele ser otra. La "k"
# acabo dandole al play a un video de influencers de hacia horas, y la
# comprobacion decia "suena" con la cancion equivocada. Se enfoca por el titulo
# de ESTE video.
CLAVE=$(printf '%s' "$TITULO" | tr -cd 'A-Za-z0-9 ' | awk '{print $1" "$2" "$3}' | sed 's/ *$//')

suena() {
  local pico
  pico=$("$PC" audio 3 2>/dev/null | grep -oE 'PICO_MAX=[0-9.]+' | cut -d= -f2)
  PICO="${pico:-0}"
  python3 -c "import sys; sys.exit(0 if float('${PICO:-0}') > 0.005 else 1)" 2>/dev/null
}

for intento in 1 2 3 4; do
  if suena; then
    echo "sonando: $TITULO (pico $PICO)"
    exit 0
  fi
  # Mudo: YouTube NO autoarranca con sonido sin interaccion del usuario, asi que
  # abrir la pagina nunca basta. La tecla de medios tampoco vale: sin
  # reproduccion empezada no hay sesion de medios que la atienda. Lo que si
  # funciona es poner ESTA ventana delante y mandar la "k", el atajo de
  # play/pausa de YouTube. Nada de clics en coordenadas inventadas.
  "$PC" foco "${CLAVE:-YouTube}" >/dev/null 2>&1
  "$PC" teclas 'k' >/dev/null 2>&1
  sleep 4
done

if suena; then
  echo "sonando: $TITULO (pico $PICO)"
  exit 0
fi

# Un "no suena" a secas manda a buscar el fallo a ciegas, pero tampoco vale
# inventarse la causa: el 1/09 comprobe la salida por defecto de Windows y son
# los Altavoces Realtek, NO los Corsair (los Corsair solo secuestran la ENTRADA,
# que por eso la escucha elige el microfono por nombre). Asi que lo normal aqui
# es que la pestana se quedara en pausa o que el volumen este bajo, y eso es lo
# que se dice: los hechos medidos, no una teoria.
echo "ABIERTO pero NO suena: '$TITULO' esta en pantalla y le he dado al play $intento veces; el pico de audio sigue en ${PICO:-0}. Mire si la pestana quedo en pausa o si el volumen esta bajado." >&2
exit 1
