#!/usr/bin/env python3
"""Puente de voz de Jarvis.

Corre en el servidor y expone por LAN lo que el PC no puede hacer solo:
transcribir (Groq Whisper), pensar (gateway de OpenClaw) y hablar (Edge TTS).
Asi ninguna clave viaja al PC: el cliente de Windows solo graba y reproduce.

Endpoints (todos exigen cabecera X-Jarvis-Token):
  GET  /health                      -> {"ok":true,...}
  POST /stt   body=audio/wav        -> {"text":...}
  POST /ask   body={"text","session"} -> {"reply":...}
  POST /ver   body={"imagen"|"base64","text"} -> {"reply":...}  (mira una imagen)
  POST /tts   body={"text","voice"} -> audio/wav
  POST /turn  body=audio/wav        -> audio/wav con la respuesta hablada;
              los textos van en las cabeceras X-Jarvis-Heard / X-Jarvis-Reply
              (codificados en base64 utf-8 para no romper el protocolo HTTP).
"""
import base64, json, os, re, subprocess, sys, tempfile, threading, time, urllib.parse, urllib.request, urllib.error
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

BASE = os.environ.get("JC_HOME", os.path.expanduser("~/jarvis-control"))

# El reflejo de voz: clasificador de intencion delante del turno del agente.
# Si no esta o revienta al cargar, queda una funcion que devuelve "" y el puente
# se comporta EXACTAMENTE como hoy. Nunca puede tumbar un turno.
try:
    import importlib.util as _iu
    _sp = _iu.spec_from_file_location("reflejo_voz", f"{BASE}/bin/reflejo-voz.py")
    _mod = _iu.module_from_spec(_sp); _sp.loader.exec_module(_mod)
    reflejo_voz = _mod.reflejo_voz
except Exception as _e:
    sys.stderr.write(f"reflejo de voz no disponible: {_e}\n")
    reflejo_voz = lambda texto: ""

# MODO SOMBRA del router de peticiones (28/09/2026). SOLO APUNTA.
# `observa()` no devuelve nada, corre en un hilo aparte y no toca el destino del
# mensaje: sirve para medir con trafico real si merece la pena enrutar antes de
# enrutar de verdad. Si el modulo no carga, queda un no-op y el puente se
# comporta EXACTAMENTE como hoy. Ver bin/router-sombra.py.
try:
    _sp2 = _iu.spec_from_file_location("router_sombra", f"{BASE}/bin/router-sombra.py")
    _mod2 = _iu.module_from_spec(_sp2); _sp2.loader.exec_module(_mod2)
    sombra_observa = _mod2.observa
except Exception as _e:
    sys.stderr.write(f"router en sombra no disponible: {_e}\n")
    sombra_observa = lambda *a, **k: None

VENV_PY = f"{BASE}/voice/.venv/bin/python"
OPENCLAW = os.path.expanduser("~/.local/bin/openclaw")
PORT = int(os.environ.get("JARVIS_VOICE_PORT", "18830"))
VOICE = os.environ.get("JARVIS_VOICE_NAME", "es-ES-AlvaroNeural")
# whisper-large-v3 (no "turbo"): mas lento pero bastante mas preciso. El turbo
# entendio "Jarvis, hablo en un blog de notas en mi PC" cuando Pau dijo "abre el
# bloc de notas de mi PC", y por eso Jarvis no le hacia caso.
STT_MODEL = os.environ.get("JARVIS_STT_MODEL", "whisper-large-v3")
MAX_BODY = 25 * 1024 * 1024
# Sesion del agente. "main" es la MISMA que usa el bot de Telegram, asi que lo
# que se habla por voz y lo que se escribe por Telegram comparten contexto.
SESION_POR_DEFECTO = os.environ.get("JARVIS_VOICE_SESSION", "main")
# Hablando se nota cada segundo, y por eso aqui se forzaba un modelo rapido con
# `--model`. El problema: **`--model` se salta la cadena de repuesto entera**.
# Pasa a ser un modelo unico, sin red: cuando NVIDIA contestaba "Service
# temporarily overloaded" el gateway no tenia a donde ir (`next=none`) y Pau oia
# "el servicio esta saturado" turno tras turno, mientras los siete Gemini de la
# cadena estaban perfectamente vivos. Se comio una tarde entera el 31/08.
# Ya no hace falta: el primario es gemini-3.5-flash-lite, que mide 0,7-1,2 s
# contra los 40-70 s del 3.6-flash que motivo el apaño. Vacio = sin `--model`,
# o sea con la cadena y sus repuestos. Se puede seguir forzando uno a mano con
# JARVIS_VOICE_MODEL si algun dia interesa.
MODELO_VOZ = os.environ.get("JARVIS_VOICE_MODEL", "").strip()
LOG_VOZ = f"{BASE}/logs/voz"

# ---------------------------------------------------------------------------
# DESDE QUE APARATO LE HABLA PAU
# ---------------------------------------------------------------------------
# Pau (7/09/2026): "que sepa siempre desde el dispositivo que le hablo".
# Antes esto solo se ponia en /turn (la voz) y solo si el cliente se acordaba de
# mandar la cabecera: por el chat de la ruedita o desde el movil, el agente no
# tenia ni idea de donde estaba Pau y abria programas en la maquina equivocada.
# Ahora lo resuelve el PUENTE, que es por donde pasan todas las vias, y se lo
# pone SIEMPRE al agente:  [Le hablo desde: el portatil] <lo que dijo>
#
# Orden: la cabecera X-Jarvis-Equipo (o el campo "equipo" del JSON), y si no
# viene, la IP de origen. Lo que NO se hace es adivinar en el loopback: por ahi
# entran tanto el portatil (que llega por su tunel SSH) como los scripts del
# propio servidor, asi que sin cabecera se dice "sin identificar" en vez de
# mentir.
def _ip_del_pc():
    try:
        with open(f"{BASE}/config.env", encoding="utf-8") as f:
            for linea in f:
                if linea.strip().startswith("PC_IP="):
                    return linea.split("=", 1)[1].strip().strip('"\'')
    except OSError:
        pass
    return os.environ.get("PC_IP", "192.0.2.20")

PC_IP = _ip_del_pc()
NOMBRES_EQUIPO = {
    "pc-casa": "el PC de casa",
    "pc": "el PC de casa",
    "sobremesa": "el PC de casa",
    "pc-portatil": "el portatil",
    "portatil": "el portatil",
    "movil": "el movil",
    "telefono": "el movil",
    "android": "el movil",
    "telegram": "Telegram",
}

def nombre_equipo(bruto: str) -> str:
    bruto = (bruto or "").strip()
    if not bruto:
        return ""
    return NOMBRES_EQUIPO.get(bruto.lower(), bruto)

def equipo_de(handler, datos=None) -> str:
    """De que aparato viene esta peticion, en cristiano."""
    eq = (handler.headers.get("X-Jarvis-Equipo") or "").strip()
    if not eq and isinstance(datos, dict):
        eq = str(datos.get("equipo") or "").strip()
    if not eq:
        ip = (handler.client_address[0] if handler.client_address else "")
        ua = (handler.headers.get("User-Agent") or "").lower()
        if ip == PC_IP:
            eq = "PC-CASA"
        elif "okhttp" in ua or "android" in ua:
            # La app del movil (OkHttp) todavia no manda la cabecera. Su IP
            # cambia con la red, asi que la firma del cliente es mas fiable.
            eq = "movil"
        elif ip in ("127.0.0.1", "::1", ""):
            eq = ""            # puede ser el portatil por el tunel o el propio
                               # servidor: no se inventa nada
        else:
            eq = ip            # otra maquina de la red: al menos su IP
    return nombre_equipo(eq)

def con_equipo(texto: str, equipo: str) -> str:
    """Pone la etiqueta delante, sin duplicarla si ya venia puesta."""
    if not equipo or not texto or texto.lstrip().startswith("[Le hablo desde:"):
        return texto
    return f"[Le hablo desde: {equipo}] {texto}"


# Contexto que se le pasa a Whisper: mejora mucho los nombres propios y las
# ordenes habituales, que es donde mas se equivocaba.
# OJO: nada de listas de nombres propios aqui. Con una lista, Whisper las
# "oye" cuando solo hay ruido y devuelve frases inventadas como
# "Pau, Ana, OpenClaw, Crabble" (pasó de verdad). Contexto minimo y neutro.
# Sin prompt: Whisper lo transcribia LITERALMENTE cuando el audio era flojo
# (en el log aparecio "El Conexion en espanol, tono natural." como si lo hubiera
# dicho Pau). El idioma ya se fuerza con el campo `language`.
STT_PROMPT = ""

# Frases con las que Pau manda a Jarvis a dormir.
FRASES_DORMIR = ["apagate", "apaga", "duermete", "duerme", "hasta luego",
                 "adios", "gracias jarvis", "ya esta", "callate", "descansa",
                 "nada mas", "chao", "corta", "cierra"]

# Whisper se inventa frases cuando solo oye ruido: estas son las tipicas.
ALUCINACIONES = ["subtitulos realizados por", "gracias por ver", "amara.org",
                 "subtitulado por", "www.", ".com", "suscribete"]

# Frases de UNA palabra que Whisper suelta cuando el audio es casi silencio.
# Si la grabacion era larga y sale solo esto, no es lo que dijo Pau.
RELLENOS = {"gracias", "adios", "hola", "si", "no", "vale", "ok", "bueno",
            "eso es", "muy bien", "buenas"}

# Erratas tipicas del microfono de la camara, corregidas antes de dar la orden.
# Nacen de casos reales: "abro el blog de notas" era "abre el bloc de notas", y
# el agente lo tomaba por un comentario en vez de por una orden.
CORRECCIONES = [
    (r"\bblog de notas\b", "bloc de notas"),
    (r"\bblock de notas\b", "bloc de notas"),
    (r"\bbloque de notas\b", "bloc de notas"),
    (r"\b(abro|hablo|habro|abrio|habre) (el|un) bloc", r"abre el bloc"),
    (r"\b(abro|hablo|habro) (el|la|un|una)\b", r"abre \2"),
    # Como Whisper destroza el nombre. La lista sale de transcripciones REALES
    # del log: el 5/09 Pau dijo "Jarvis, buscame un wifi" y llego como "ya vis",
    # asi que el filtro de "si no me llama, no contesto" lo tiro en silencio y a
    # el le parecio que Jarvis se habia quedado pillado. Ojo con el hueco: hay
    # variantes que Whisper parte en DOS palabras ("ya vis", "ja bis").
    (r"\b(servis|harvis|yarvis|javis|jarbis|charles|chavis|jervis|gervis"
     r"|llavis|llarvis|jaris|yavis|jarvi|yarvi|harvi|jarbi"
     # 27/09/2026: Pau dijo "Yardis, que serie crees que estoy viendo" y el
     # filtro de "si no me llama no contesto" lo tiro entero. Faltaba toda la
     # familia con D/T en medio, que es la que mas suelta Whisper en espanol.
     r"|yardis|jardis|yartis|jartis|yarbis|chardis|sardis|zarvis|darvis"
     r"|yarvi[sz]|jarvi[sz]|guarvis|guardis|barvis|bardis)\b", "jarvis"),
    (r"\b(ya|ja|lla|y|i)[ -](vis|bis|vi|bi|viz|bes)\b", "jarvis"),
    (r"\bmi pe ce\b", "mi PC"),
    (r"\bordenador de mi pc\b", "mi PC"),
]


def corregir(texto: str) -> str:
    """Arregla las confusiones habituales del microfono antes de pasar la orden."""
    t = texto
    for patron, reemplazo in CORRECCIONES:
        t = re.sub(patron, reemplazo, t, flags=re.IGNORECASE)
    return t


def sin_tildes(t: str) -> str:
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFD", t.lower())
                   if unicodedata.category(c) != "Mn")


# Objetos que convierten "apaga"/"cierra"/"corta" en una ORDEN, no en una
# despedida. 28/09/2026: el filtro buscaba estas palabras por substring, asi que
# "apaga el pc" contestaba "Hasta luego, Senor" y NO APAGABA NADA. Lo mismo
# "cierra el chrome", "corta la musica" y "apaga la luz del salon". Las reglas
# PC_APAGAR y CERRAR_APP de bin/reflejo-voz.py eran inalcanzables por voz.
_OBJETO_REAL = re.compile(
    r"\b(el |la |los |las |mi |mis )?(pc|ordenador|equipo|portatil|torre|"
    r"musica|cancion|video|reproduccion|sonido|luz|luces|lampara|tele|tv|"
    r"pantalla|monitor|chrome|navegador|spotify|ventana|programa|app|"
    r"aplicacion|juego|partida|servidor|minecraft)\b")


def es_orden_de_dormir(texto: str) -> bool:
    """¿Se despide de Jarvis, o le manda apagar/cerrar algo?

    La diferencia esta en si nombra un objeto. "apagate" y "hasta luego" son
    despedidas; "apaga el pc" es una orden que hay que dejar pasar al agente.
    """
    t = sin_tildes(texto).strip(" .,!¡¿?")
    if len(t.split()) > 6:          # una frase larga no es una orden de apagado
        return False
    if _OBJETO_REAL.search(t):      # nombra algo concreto: es una orden, no un adios
        return False
    return any(f in t for f in FRASES_DORMIR)


def es_ruido(texto: str, segundos: float = 0.0) -> bool:
    t = sin_tildes(texto).strip(" .,!¡¿?").lower()
    if es_orden_de_dormir(texto):     # "apagate" es una orden, no ruido
        return False
    if len(t) < 3 or (len(t.split()) < 2 and len(t) < 6):
        return True
    # una grabacion larga que se resume en un "Gracias." es una alucinacion
    if segundos >= 2.5 and t in RELLENOS:
        return True
    return any(a in t for a in ALUCINACIONES)



# --- Atajos locales: lo trivial no viaja a la nube -----------------------------
# Medido el 5/09/2026: un turno de voz son 5,5 s, y de esos ~4,5 s se los lleva el
# LLM (STT 0,4 s + TTS 0,6 s). Preguntar la hora costaba un viaje al gateway, el
# arranque del CLI de openclaw y una clave de Gemini... para leer un reloj que
# esta AQUI. Y encima, cuando contestaba el flash-lite, se la INVENTABA: a "que
# hora es" respondio "las 13:06 del 10 de marzo de 2025".
# Estos atajos responden en el propio puente, en milisegundos y sin gastar clave.
# Solo se disparan con frases CORTAS e inequivocas: "pon una alarma a las 8" o
# "cuanto falta para las 9" NO son atajos, esas siguen yendo al agente.
# Con tilde a proposito: esto lo LEE el TTS, y "sabado" sin tilde suena "sabado".
DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio",
         "agosto", "septiembre", "octubre", "noviembre", "diciembre"]

PAT_HORA = re.compile(r"\b(que|k) hora (es|sera|tenemos)\b|\bdime la hora\b"
                      r"|\bla hora\b|\bhora es\b")
PAT_FECHA = re.compile(r"\b(que|k) (dia|fecha) (es|estamos|sera)\b"
                       r"|\ba (que|k) (dia|fecha) estamos\b|\bdime la fecha\b"
                       r"|\bque dia de la semana\b|\bque dia y\b|\by que dia es\b")


def atajo_local(texto: str) -> str:
    """Responde en el acto lo que no necesita pensar. "" = que siga el agente."""
    t = sin_tildes(texto).strip(" .,!¡¿?")
    t = re.sub(r"^(oye |hey |eh |hola )?jarvis[ ,]*", "", t).strip()
    # Una frase larga ya no es "que hora es": lleva contexto que merece al agente.
    if len(t.split()) > 7:
        return ""
    hora, fecha = bool(PAT_HORA.search(t)), bool(PAT_FECHA.search(t))
    if not (hora or fecha):
        return ""
    ahora = time.localtime()
    dh = f"las {ahora.tm_hour}:{ahora.tm_min:02d}"
    df = (f"{DIAS[ahora.tm_wday]}, {ahora.tm_mday} de "
          f"{MESES[ahora.tm_mon - 1]} de {ahora.tm_year}")
    if hora and fecha:
        return f"Es {df}, y son {dh}, Señor."
    if hora:
        return f"Son {dh}, Señor."
    return f"Hoy es {df}, Señor."


# --- Atajos de ACCION: las ordenes de siempre, sin pasar por el agente --------
# Medido sobre 167 ordenes reales de Pau (logs del 30 y 31 de agosto): abrir un
# programa 14%, musica 8%, hora/fecha 5%, ventanas 3%. Un tercio de lo que pide
# son cuatro cosas que YA tienen script propio y no necesitan que un modelo
# decida nada. Por el camino largo cuestan ~6 s (2,5 s de CLI + 2,7 s de montar
# el prompt + 1,1 s de modelo); por aqui, menos de uno.
#
# REGLA DE ORO: ante la duda, al agente. Estos atajos SOLO se disparan con
# frases cortas y de una sola intencion. Si la orden encadena cosas ("abre el
# bloc y escribe...") o pregunta algo, NO es un atajo: secuestrarla seria peor
# que tardar 6 s.
ENLACES = (" y ", " luego", " despues", " entonces", " ademas", " tambien",
           " mientras", " cuando", " si ")

PAT_ABRIR = re.compile(r"^(abre|abreme|abrir|arranca|lanza|ponme|pon|abri)\s+"
                       r"(?:el |la |los |las |un |una )?(.+)$")
PAT_MUSICA = re.compile(r"\b(musica|spotify|cancion|canciones)\b")
PAT_SUBIR = re.compile(r"\b(sube|subir|mas alto|mas volumen)\b.*\bvolumen\b"
                       r"|\bsube\b.*\bvolumen\b|^sube el volumen$|\bsube el sonido\b")
PAT_BAJAR = re.compile(r"\bbaja\b.*\bvolumen\b|\bbaja el sonido\b|\bmas bajo\b")
PAT_SILENCIO = re.compile(r"\b(silencio|silencia|mute|quita el sonido|calla la musica)\b")
PAT_SIGUIENTE = re.compile(r"\b(siguiente|pasa|salta|otra)\b.*\b(cancion|tema|musica)\b"
                           r"|^siguiente cancion$|^pasa de cancion$")
PAT_PAUSA = re.compile(r"\b(pausa|para|quita|detén|deten)\b.*\b(musica|cancion)\b"
                       r"|^pausa$|^pausa la musica$")

# Palabras que NO son un programa: si "abre X" cae en esto, que lo vea el agente.
NO_PROGRAMA = re.compile(r"\b(ventana|pesta|cortina|puerta|boca|ojos|paso|hueco|"
                         r"melon|bote|lata|caja|sesion|cuenta|debate|fuego)\b")


def _correr(orden: list, tope: int = 12) -> tuple:
    """Lanza un script de jarvis-control. Devuelve (ok, salida)."""
    try:
        p = subprocess.run(orden, capture_output=True, text=True, timeout=tope)
        return p.returncode == 0, (p.stdout or p.stderr or "").strip()
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"


def atajo_accion(texto: str) -> str:
    """Ejecuta las ordenes de todos los dias sin molestar al agente.

    Devuelve "" si esto no es cosa suya (entonces sigue el camino normal).
    """
    t = sin_tildes(texto).strip(" .,!¡¿?")
    t = re.sub(r"^(oye |hey |eh |hola )?jarvis[ ,]*", "", t).strip()
    if not t or "?" in texto or len(t.split()) > 7:
        return ""
    if any(e in f" {t} " for e in ENLACES):
        return ""            # dos ordenes en una: eso es del agente

    if PAT_SILENCIO.search(t):
        ok, _ = _correr([f"{BASE}/bin/pc-ctl.sh", "vol", "silencio"])
        return "Silencio, Señor." if ok else ""
    if PAT_SUBIR.search(t):
        ok, _ = _correr([f"{BASE}/bin/pc-ctl.sh", "vol", "subir"])
        return "Subo el volumen, Señor." if ok else ""
    if PAT_BAJAR.search(t):
        ok, _ = _correr([f"{BASE}/bin/pc-ctl.sh", "vol", "bajar"])
        return "Bajo el volumen, Señor." if ok else ""
    if PAT_SIGUIENTE.search(t):
        ok, _ = _correr([f"{BASE}/bin/pc-ctl.sh", "media", "siguiente"])
        return "Siguiente, Señor." if ok else ""
    if PAT_PAUSA.search(t):
        ok, _ = _correr([f"{BASE}/bin/pc-ctl.sh", "media", "play"])
        return "Pausado, Señor." if ok else ""

    m = PAT_ABRIR.match(t)
    if m:
        que = m.group(2).strip()
        # "pon musica" no es "abre el programa musica": tiene script propio, que
        # ademas VERIFICA que suena (el agente se inventaba los videos).
        # OJO con la diferencia: "abre Spotify" es ABRIR EL PROGRAMA, no poner
        # musica de YouTube. Solo se desvia a musica.sh si lo pedido es musica
        # en abstracto ("musica", "una cancion"), nunca una aplicacion con nombre.
        if re.search(r"\b(musica|cancion|canciones)\b", que):
            ok, _ = _correr([f"{BASE}/bin/musica.sh"], tope=40)
            return "Poniendo música, Señor." if ok else ""
        if len(que.split()) > 3 or NO_PROGRAMA.search(que):
            return ""        # no parece el nombre de un programa
        ok, sal = _correr([f"{BASE}/bin/pc-ctl.sh", "app", que], tope=25)
        if ok and "ERROR" not in sal.upper():
            return f"Abriendo {que}, Señor."
        return ""            # que lo intente el agente a su manera
    return ""


# --- Si no le llaman, no contesta --------------------------------------------
# Pau, 5/09/2026: "se inventa que contesto a veces; si no digo jarvis que no
# responda mejor". Y tenia razon: en los logs del 2 al 5 de septiembre casi todos
# los turnos eran conversaciones de la casa (la tele, alguien hablando de un
# cumpleanos y de Andorra) que el microfono de la webcam colaba como ordenes.
# El wake word se dispara por error, se graban 20 s de charla ajena y el agente
# contesta a nadie.
#
# Con esto, una frase que no lleve su nombre se descarta EN SILENCIO (no se
# contesta, no se gasta un turno del agente, no se gasta clave). El nombre ya
# viene normalizado por corregir(): "harvis", "javis", "yarvis", "jarbis" y
# demas deformaciones de Whisper se han convertido en "jarvis" antes de llegar.
#
# Excepcion: las ordenes de dormir ("apagate", "hasta luego") siguen valiendo
# sueltas — Pau ya esta hablando con el cuando las dice, y obligarle a decir
# "jarvis apagate" seria peor.
#
# Se desactiva con JARVIS_EXIGIR_NOMBRE=0 si algun dia estorba.
EXIGIR_NOMBRE = os.environ.get("JARVIS_EXIGIR_NOMBRE", "1") != "0"
# A partir de estos segundos, una grabacion sin el nombre se considera charla
# de fondo y no una orden. Medido sobre el log real del 5/09.
SEGUNDOS_PARRAFADA = float(os.environ.get("JARVIS_SEGUNDOS_PARRAFADA", "8"))


def me_han_llamado(texto: str) -> bool:
    return "jarvis" in sin_tildes(texto)


# --- Una conversacion, un turno cada vez --------------------------------------
# El 5/09/2026 Pau dijo dos ordenes con 3 segundos de diferencia ("abre un
# navegador" y, acto seguido, "busca en aliexpress...") y la segunda murio con
# "Se me ha cruzado otra tarea, Señor". Por dentro es el SessionTakeover de
# OpenClaw: dos turnos a la vez sobre el MISMO fichero de sesion se pisan el
# lock. El puente no lo impedia, asi que la orden se perdia entera.
#
# Aqui se serializa por sesion: si llega un turno mientras otro esta en vuelo,
# ESPERA su turno en vez de reventar. Hablar rapido deja de perder ordenes.
# El precio es esperar a que acabe el anterior, que es justo lo que Pau espera
# que pase cuando encadena dos frases.
_CERROJOS = {}
_CERROJOS_LOCK = threading.Lock()
# Tope de espera: mas alla de esto es mejor decirlo que dejarle mudo un minuto.
ESPERA_SESION = float(os.environ.get("JARVIS_ESPERA_SESION", "180"))


def cerrojo_de(sesion: str) -> threading.Lock:
    with _CERROJOS_LOCK:
        return _CERROJOS.setdefault(sesion, threading.Lock())


def _matar_grupo(proc, señal=9):
    """Mata el CLI y TODO lo que haya lanzado (14/09/2026).

    `openclaw agent` arranca un hijo `openclaw-agent` que hereda la tuberia de
    salida. Matar solo al padre dejaba al hijo huerfano con la tuberia abierta,
    `communicate()` no volvia NUNCA y el cerrojo de la sesion se quedaba cogido
    para siempre: el 14/09 a las 14:04 un turno de Pau paso de 240 s, se mato al
    padre, y durante media hora cada /ask a `main` (los del vigia incluidos)
    esperaba 180 s y contestaba "Sigo con lo anterior... repitamelo". Ojo: el
    hijo hace setsid (grupo propio), asi que matar el grupo NO basta: se recorre
    /proc y se mata el arbol entero de descendientes, hijos primero."""
    hijos = {}
    for p in os.listdir("/proc"):
        if not p.isdigit():
            continue
        try:
            with open(f"/proc/{p}/stat") as f:
                campos = f.read().rsplit(")", 1)[1].split()
            hijos.setdefault(int(campos[1]), []).append(int(p))
        except Exception:
            continue
    arbol, pendientes = [], [proc.pid]
    while pendientes:
        pid = pendientes.pop()
        arbol.append(pid)
        pendientes.extend(hijos.get(pid, []))
    for pid in reversed(arbol):
        try:
            os.kill(pid, señal)
        except Exception:
            pass
    try:
        os.killpg(os.getpgid(proc.pid), señal)
    except Exception:
        pass


# --- PARAR Y REEJECUTAR -------------------------------------------------------
# Pau, 7/09/2026: "quiero poder pararlo y reejecutar una tarea, ahora le he dado
# una complicada". Hasta hoy, una vez lanzado un turno no habia forma de
# cancelarlo: `subprocess.run` bloqueaba hasta 240 s y el chat se quedaba con
# los puntitos girando aunque Pau ya supiera que se habia equivocado de encargo.
#
# Se apunta el proceso del CLI de cada sesion para poder matarlo, y el ULTIMO
# texto de cada sesion para poder repetirlo sin volver a escribirlo.
_EN_CURSO = {}                       # sesion -> {"proc":, "texto":, "t0":, "parado":}
_EN_CURSO_LOCK = threading.Lock()
_ULTIMO = {}                         # sesion -> ultimo texto enviado


def parar_sesion(sesion: str) -> dict:
    """Corta el turno en marcha de esa sesion. Devuelve que se ha parado.

    Dos frentes, porque el trabajo puede estar en dos sitios:
      - el CLI `openclaw agent` que lanza esta casa -> se mata el proceso;
      - las tareas de fondo que el agente haya delegado -> `openclaw tasks
        cancel`, que es lo unico que entiende el gateway.
    """
    parado = []
    with _EN_CURSO_LOCK:
        marca = _EN_CURSO.get(sesion)
        if marca and marca.get("proc") and marca["proc"].poll() is None:
            marca["parado"] = True
            try:
                _matar_grupo(marca["proc"], señal=15)
                parado.append("turno")
            except Exception:
                pass
    # Al agente le da igual quien pidiera la tarea: se cancela por clave de sesion.
    try:
        p = subprocess.run([OPENCLAW, "gateway", "call", "sessions.abort", "--params", json.dumps({"key": f"agent:main:{sesion}"})],
                           capture_output=True, text=True, timeout=25,
                           env=dict(os.environ, PATH=os.environ.get("PATH", "")
                                    + ":" + os.path.expanduser("~/.local/bin")))
        if p.returncode == 0 and "not found" not in (p.stdout + p.stderr).lower():
            parado.append("tarea de fondo")
    except Exception:
        pass
    # Una delegacion genera dos registros (subagent + runtime cli). Cancelar
    # solo por la sesion padre puede elegir el subagent ya muerto y dejar vivo
    # el CLI que este aun manejando el navegador. Enumera y cancela TODOS los
    # descendientes activos del mismo solicitante, primero el runtime real.
    try:
        env = dict(os.environ, PATH=os.environ.get("PATH", "")
                   + ":" + os.path.expanduser("~/.local/bin"))
        listed = subprocess.run(
            [OPENCLAW, "tasks", "list", "--status", "running", "--json"],
            capture_output=True, text=True, timeout=25, env=env,
        )
        tasks = (json.loads(listed.stdout or "{}").get("tasks") or [])
        owner = f"agent:main:{sesion}"
        related = [t for t in tasks if owner in (
            t.get("requesterSessionKey"), t.get("ownerKey"))]
        related.sort(key=lambda t: t.get("runtime") != "cli")
        flows = set()
        for task in related:
            task_id = task.get("taskId")
            if task.get("parentFlowId"):
                flows.add(task["parentFlowId"])
            if not task_id:
                continue
            cancelled = subprocess.run(
                [OPENCLAW, "tasks", "cancel", task_id], capture_output=True,
                text=True, timeout=25, env=env,
            )
            if cancelled.returncode == 0:
                parado.append("tarea de fondo")
        for flow_id in flows:
            subprocess.run([OPENCLAW, "tasks", "flow", "cancel", flow_id],
                           capture_output=True, text=True, timeout=25, env=env)
    except Exception:
        pass
    with _EN_CURSO_LOCK:
        texto = (_EN_CURSO.get(sesion) or {}).get("texto") or _ULTIMO.get(sesion, "")
    # LO QUE PAU PARA, PARADO SE QUEDA (10/09/2026). El vigia de turnos reenvia
    # los mensajes que se quedan sin respuesta, y un turno parado A PROPOSITO se
    # ve exactamente igual desde la sesion: pregunta de Pau, ningun assistant
    # detras. Sin esta marca, el vigia le resucitaria a los cuatro minutos justo
    # lo que el acababa de cortar.
    if parado:
        try:
            os.makedirs(f"{BASE}/state", exist_ok=True)
            tmp = f"{BASE}/state/turno-parado.json.tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"sesion": sesion, "texto": texto, "ts": time.time()},
                          f, ensure_ascii=False)
            os.replace(tmp, f"{BASE}/state/turno-parado.json")
        except OSError as e:
            print(f"no pude apuntar el turno parado: {e}", file=sys.stderr)
    return {"parado": bool(parado), "que": parado, "texto": texto}


# --- Mirar una imagen ---------------------------------------------------------
# Pau, 5/09/2026: "he de poder pasar imagenes". El chat de la bolita manda aqui
# la imagen y lo que quiera preguntar sobre ella. Se apoya en bin/vision.py, que
# ya existe y tiene su propia cadena de modelos CON VISION (proxy gstudio ->
# AI Studio directo -> openrouter), asi que aqui no se decide ningun modelo.
# La respuesta se mete ADEMAS en la conversacion `main`, para que el hilo no se
# parta: si luego pregunta "¿y cuanto costaba?", el agente sabe de que habla.
VISION = f"{BASE}/bin/vision.py"


def mirar(ruta_imagen: str, pregunta: str, session: str = SESION_POR_DEFECTO) -> str:
    if not os.path.exists(ruta_imagen):
        return "No encuentro esa imagen, Señor."
    pregunta = (pregunta or "").strip() or "Describe esta imagen."
    try:
        p = subprocess.run([sys.executable, VISION, ruta_imagen, pregunta],
                           capture_output=True, text=True, timeout=180)
        visto = (p.stdout or "").strip()
    except subprocess.TimeoutExpired:
        return "He tardado demasiado mirando la imagen, Señor."
    except Exception as e:
        sys.stderr.write(f"mirar: {type(e).__name__}: {e}\n")
        return "No he podido mirar la imagen, Señor."
    if not visto:
        return "No he podido interpretar la imagen, Señor."
    # Que quede en la conversacion, sin gastar otro turno de modelo: se le cuenta
    # al agente lo que se ha visto para que lo tenga en contexto mas adelante.
    try:
        nota = (f"[Pau me ha enseñado una imagen y me ha preguntado: {pregunta}. "
                f"Lo que he visto es: {visto[:1200]}]")
        threading.Thread(target=_ask_sin_cola, args=(nota, session), daemon=True).start()
    except Exception:
        pass
    return visto


# --- LO QUE SE HABLA POR LA BOLITA TAMBIEN QUEDA EN TELEGRAM (15/09/2026) -----
# Pau: "deberia ser el mismo chat". El otro sentido (Telegram -> bolita) lo
# resuelve el hub leyendo la sesion. Este no: los turnos que entran por aqui
# (voz del PC, chat de la bolita, portatil, movil) van con `openclaw agent` SIN
# --deliver, asi que la respuesta se quedaba en la sesion y en Telegram no
# aparecia ni la pregunta ni la respuesta (comprobado: "coste?" desde el
# portatil a las 12:25 no tiene ningun envio en el log del gateway).
# No se cambia la forma de lanzar el turno (--deliver cambiaria el protocolo de
# la voz, que funciona): al terminar, se manda a Telegram "Pau (desde X): ... +
# la respuesta" con la API del bot. NO pasa por notify.sh a proposito: eso lo
# apuntaria en el espejo del hub y en la bolita saldria duplicado (la pregunta y
# la respuesta ya estan en la sesion).
# Solo la sesion `main` (la compartida) y solo si se sabe de que aparato viene:
# las pruebas de salud ("salud-chat") y los scripts sin equipo no escriben a Pau.
ESPEJO_TG_ACTIVO = os.environ.get("JARVIS_ESPEJO_TELEGRAM", "1") != "0"
SESIONES_MAIN = os.environ.get("JC_HOME", os.path.expanduser("~/jarvis-control")) + "/state/sesiones-legado/main"  # OpenClaw 9.x: espejo
OPENCLAW_JSON = os.path.expanduser("~/.openclaw/openclaw.json")


def _tg_credenciales():
    tok = json.load(open(OPENCLAW_JSON))["channels"]["telegram"]["botToken"]
    chat = ""
    with open(f"{BASE}/config.env", encoding="utf-8") as f:
        for ln in f:
            m = re.match(r"\s*(?:export\s+)?TELEGRAM_CHAT_ID=[\"']?([-0-9]+)", ln)
            if m:
                chat = m.group(1)
    return tok, chat


def _ya_enviado_por_message(texto: str) -> bool:
    """El agente a veces contesta con la herramienta `message`, que YA va a
    Telegram. Si la respuesta es ese mismo texto, no se manda otra vez."""
    try:
        idx = json.load(open(f"{SESIONES_MAIN}/sessions.json"))
        ent = idx.get("agent:main:main") or {}
        ruta = ent.get("sessionFile") or f"{SESIONES_MAIN}/{ent.get('sessionId')}.jsonl"
        with open(ruta, encoding="utf-8", errors="replace") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 400_000))
            lineas = f.read().splitlines()[1:]
        buscado = texto.strip()
        for ln in lineas[-200:]:
            if '"message"' not in ln or "toolCall" not in ln:
                continue
            try:
                o = json.loads(ln)
            except Exception:
                continue
            for c in ((o.get("message") or {}).get("content") or []):
                if isinstance(c, dict) and c.get("type") == "toolCall" \
                        and c.get("name") == "message":
                    if str((c.get("arguments") or {}).get("message") or "").strip() == buscado:
                        return True
    except Exception:
        pass
    return False


def espejo_a_telegram(pregunta: str, respuesta: str, equipo: str, session: str):
    if not ESPEJO_TG_ACTIVO or session != "main":
        return
    respuesta = (respuesta or "").strip()
    if not respuesta or not equipo or equipo.lower() == "telegram":
        return
    # Lo que fabrica el propio puente cuando algo falla o esta ocupado no es una
    # respuesta: el vigia de turnos lo reintenta y la buena llegara despues.
    # Llevar eso a Telegram solo le llenaria el chat de "lo retomo".
    if respuesta in {h for _, h in ERRORES_HUMANOS} or respuesta.startswith((
            "Parado, Señor", "He tardado más de", "No he podido pensar",
            "No he entendido qué quiere", "Ya estoy con eso", "Error",
            "No tengo nada anterior")):
        return

    def mandar():
        try:
            if _ya_enviado_por_message(respuesta):
                return
            tok, chat = _tg_credenciales()
            if not tok or not chat:
                return
            p = re.sub(r"^\[Le hablo desde:[^\]]*\]\s*", "", (pregunta or "").strip())
            cuerpo = f"[voz] Pau, desde {equipo}: «{p[:1500]}»\n\n{respuesta}" if p else respuesta
            for i in range(0, len(cuerpo), 4000):
                datos = urllib.parse.urlencode({"chat_id": chat, "text": cuerpo[i:i + 4000],
                                                "disable_web_page_preview": "true"}).encode()
                urllib.request.urlopen(urllib.request.Request(
                    f"https://api.telegram.org/bot{tok}/sendMessage", data=datos), timeout=20).read()
        except Exception as e:
            sys.stderr.write(f"espejo_a_telegram: {type(e).__name__}: {e}\n")

    threading.Thread(target=mandar, daemon=True).start()


# --- Tareas largas: avisar y seguir, en vez de dejarle esperando --------------
# Pau, 5/09/2026: buscar por internet un repuesto tarda ~85 s de trabajo real.
# El turno de voz es SINCRONO, asi que durante ese minuto y medio Jarvis esta
# mudo y parece colgado. Ahora: si el agente pasa de UMBRAL_AVISO segundos, se
# le contesta YA ("me pongo con ello") y el trabajo sigue en segundo plano; al
# terminar, la respuesta aparece en la ruedita del PC.
# Ojo: NO se corta al agente. Se le deja acabar; lo unico que se adelanta es el
# acuse de recibo, para que Pau sepa que le ha oido.
# 6/09/2026 - Pau: "Jarvis no para de decir 'un momento, me pongo con ello'".
# Estaba en 12 s, y un turno normal con el suplente `gemini-3.5-flash` tarda
# 15-20 s: o sea que el acuse saltaba CASI SIEMPRE y Pau nunca oia la respuesta
# de verdad, solo la promesa. El acuse es para tareas LARGAS (buscar por
# internet, comparar tiendas: 85 s medidos), no para una pregunta normal.
UMBRAL_AVISO = float(os.environ.get("JARVIS_UMBRAL_AVISO", "45"))
PC_CTL = f"{BASE}/bin/pc-ctl.sh"


def avisar_en_pantalla(texto: str):
    """Ensena el resultado tardio en la ruedita del PC de Pau."""
    try:
        subprocess.run([PC_CTL, "hud", texto[:600], "30"],
                       capture_output=True, timeout=90)
    except Exception as e:
        sys.stderr.write(f"avisar_en_pantalla: {type(e).__name__}: {e}\n")


def ask_con_aviso(text: str, session: str, equipo: str = ""):
    """Con guardia antiduplicados: ver _ya_en_marcha()."""
    """Devuelve (respuesta, quedo_pendiente).

    Si el agente contesta rapido, la respuesta es la de verdad. Si tarda, se
    devuelve un acuse y el resultado se entrega despues por la ruedita.
    """
    clave = (session, " ".join((text or "").lower().split()))
    if _ya_en_marcha(clave):
        return ("Ya estoy con eso, Señor. Se lo enseño en cuanto lo tenga.", True)
    caja = {}

    def trabajar():
        try:
            caja["r"] = ask(text, session)
        except Exception as e:
            caja["r"] = f"Error: {type(e).__name__}"
        finally:
            _soltar_marca(clave)

    hilo = threading.Thread(target=trabajar, daemon=True)
    hilo.start()
    hilo.join(timeout=UMBRAL_AVISO)
    if not hilo.is_alive():
        return caja.get("r", ""), False

    def rematar():
        hilo.join(timeout=900)
        r = (caja.get("r") or "").strip()
        if r:
            registrar("(tarea larga)", r, "diferido")
            avisar_en_pantalla(clean_for_speech(r))
            espejo_a_telegram("", humanizar(r), equipo, session)

    threading.Thread(target=rematar, daemon=True).start()
    return ("Me pongo con ello, Señor. Se lo enseño en la pantalla en cuanto lo tenga.",
            True)


# --- Nada de hacer dos veces el mismo encargo ---------------------------------
# Pau, 6/09/2026: "me esta duplicando tareas". Es culpa del acuse de recibo: si
# el agente pasa de UMBRAL_AVISO se contesta "me pongo con ello" y el trabajo
# sigue por detras... pero el cliente de voz REINTENTA cuando algo tarda o falla
# (`for intento in (1, 2)` en jarvis_voice.py), asi que la misma orden entraba
# otra vez y se ejecutaba DOS veces: doble trabajo, doble gasto de clave y, en
# tareas con efectos, doble efecto.
# Aqui se recuerda lo que hay EN VUELO por sesion: si llega la misma frase
# mientras la anterior sigue trabajando, se devuelve el acuse y no se lanza nada.
_EN_VUELO = {}                       # (sesion, texto) -> momento en que empezo
_EN_VUELO_LOCK = threading.Lock()
VENTANA_DUPLICADO = float(os.environ.get("JARVIS_VENTANA_DUPLICADO", "900"))


def _ya_en_marcha(clave) -> bool:
    ahora = time.time()
    with _EN_VUELO_LOCK:
        for k, t in list(_EN_VUELO.items()):     # limpiar lo viejo
            if ahora - t > VENTANA_DUPLICADO:
                _EN_VUELO.pop(k, None)
        if clave in _EN_VUELO:
            return True
        _EN_VUELO[clave] = ahora
        return False


def _soltar_marca(clave):
    with _EN_VUELO_LOCK:
        _EN_VUELO.pop(clave, None)

# Errores tecnicos que no deben llegarle a Pau tal cual: se traducen.
# 14/09/2026: NUNCA "repítamelo". Pedirle a Pau que lo diga otra vez es pasarle
# a el el fallo; el vigia de turnos (bin/turno-vigia.py) retoma solo lo que se
# queda sin respuesta. Aqui se dice QUE ha pasado, sin codigos.
ERRORES_HUMANOS = [
    ("SessionWriteLockTimeout", "Estaba ocupado con lo anterior y esto no llegó a empezar, Señor; lo retomo en cuanto quede libre."),
    ("SessionTakeover", "Se me ha cruzado otra tarea y esto se ha cortado, Señor; lo retomo en cuanto quede libre."),
    ("rate limit", "Me he quedado sin cupo en el modelo principal; sigo con el de repuesto."),
    ("overloaded", "El servicio del modelo está saturado y no lo he podido hacer, Señor; lo retomo en unos minutos."),
    ("billing", "Esa opción necesita saldo, Señor."),
    ("LLM request failed", "El modelo no ha respondido y no lo he podido hacer, Señor; lo retomo en unos minutos."),
    ("timed out", "He tardado demasiado y se ha cortado, Señor; lo retomo en unos minutos."),
    ("GatewayClientRequestError", "Ha fallado el gateway por dentro y no lo he podido hacer, Señor; lo retomo en unos minutos."),
    ("Error:", "Ha fallado algo por dentro y no lo he podido hacer, Señor; lo retomo en unos minutos."),
]


def humanizar(texto: str) -> str:
    """Traduce los errores tecnicos a algo que se pueda escuchar.

    Pau lo pidio expresamente: nada de codigos ni trazas. Antes le llegaban
    cosas como "GatewayClientRequestError: EmbeddedAttemptSessionTakeoverError:
    session file changed while embedded prompt lock was released".
    """
    if not texto:
        return texto
    for marca, humano in ERRORES_HUMANOS:
        if marca.lower() in texto.lower():
            return humano
    return texto


def registrar(oido: str, respuesta: str, via: str = "voz"):
    """Log permanente de todo lo hablado, un fichero por dia."""
    try:
        os.makedirs(LOG_VOZ, exist_ok=True)
        with open(f"{LOG_VOZ}/{time.strftime('%Y-%m-%d')}.log", "a",
                  encoding="utf-8") as f:
            f.write(f"[{time.strftime('%H:%M:%S')}] ({via})\n"
                    f"  PAU   : {oido}\n  JARVIS: {respuesta}\n")
    except OSError as e:
        sys.stderr.write(f"no se pudo escribir el log de voz: {e}\n")


def load_secrets():
    env = {}
    try:
        for line in open(f"{BASE}/secrets.env"):
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    except FileNotFoundError:
        pass
    try:
        env.update({k: v for k, v in (lambda _e: {**{_k: _v for _k, _v in _e.items() if isinstance(_v, str)}, **(_e.get("vars") or {})})(json.load(
            open(os.path.expanduser("~/.openclaw/openclaw.json"))).get("env") or {}).items()
            if k not in env})  # OpenClaw 9.x: env.vars
    except Exception:
        pass
    return env


SEC = load_secrets()


def token():
    """Token compartido con el cliente del PC. Se genera una vez y persiste."""
    p = f"{BASE}/state/voice-token"
    if os.path.exists(p):
        return open(p).read().strip()
    t = base64.urlsafe_b64encode(os.urandom(24)).decode().rstrip("=")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w") as f:
        f.write(t)
    os.chmod(p, 0o600)
    return t


TOKEN = token()


AUDIO_VOZ = f"{LOG_VOZ}/audio"
AUDIO_MAX = int(os.environ.get("JARVIS_VOICE_AUDIO_MAX", "120"))


def guardar_audio(wav: bytes) -> str:
    """Deja el WAV de cada turno en disco (los ultimos AUDIO_MAX).

    Sin esto, cuando Whisper devolvia una frase absurda no habia forma de saber
    si el problema era el microfono, el recorte de la grabacion o el modelo: solo
    quedaba el texto ya destrozado. Con el WAV se puede medir el nivel, el
    recorte y el ruido, y oirlo.
    """
    if AUDIO_MAX <= 0:
        return ""
    try:
        os.makedirs(AUDIO_VOZ, exist_ok=True)
        ruta = f"{AUDIO_VOZ}/{time.strftime('%Y%m%d-%H%M%S')}-{os.urandom(2).hex()}.wav"
        with open(ruta, "wb") as f:
            f.write(wav)
        viejos = sorted(os.listdir(AUDIO_VOZ))
        for v in viejos[:-AUDIO_MAX]:
            try:
                os.remove(f"{AUDIO_VOZ}/{v}")
            except OSError:
                pass
        return ruta
    except Exception:
        return ""          # guardar es un extra: nunca puede tumbar un turno


def stt(wav_bytes: str) -> str:
    """Transcribe con Groq Whisper. El audio es pequeno, asi que el limite de
    8k TPM del nivel gratuito que estorba en texto aqui no aplica."""
    key = SEC.get("GROQ_API_KEY", "")
    boundary = "----jarvisvoice" + base64.urlsafe_b64encode(os.urandom(9)).decode()
    def part(name, value, filename=None, ctype=None):
        head = f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"'
        if filename:
            head += f'; filename="{filename}"'
        head += "\r\n"
        if ctype:
            head += f"Content-Type: {ctype}\r\n"
        return head.encode() + b"\r\n" + (value if isinstance(value, bytes)
                                          else value.encode()) + b"\r\n"
    body = (part("file", wav_bytes, "audio.wav", "audio/wav")
            + part("model", STT_MODEL)
            + part("language", "es")
            + (part("prompt", STT_PROMPT) if STT_PROMPT else b"")
            + part("response_format", "json")
            + f"--{boundary}--\r\n".encode())
    req = urllib.request.Request(
        "https://api.groq.com/openai/v1/audio/transcriptions", data=body,
        headers={"Authorization": "Bearer " + key,
                 "Content-Type": f"multipart/form-data; boundary={boundary}",
                 # sin User-Agent, Cloudflare de Groq responde 403 code 1010
                 "User-Agent": "jarvis-voice/1.0"})
    with urllib.request.urlopen(req, timeout=90) as r:
        return (json.loads(r.read().decode()).get("text") or "").strip()


# Lo que se contesta cuando la sesion sigue ocupada con otro turno. El vigia la
# reconoce (FRASES_OCUPADO en turno-vigia.py): no es un fallo, es "espera".
FRASE_OCUPADO = ("Sigo con lo anterior, Señor; en cuanto acabe me pongo con esto "
                 "y se lo cuento.")
ESPERA_COLA = float(os.environ.get("JARVIS_ESPERA_COLA", "1200"))
# Tope de un turno del CLI antes de cortarlo (el --timeout del agente es 180).
TOPE_TURNO = float(os.environ.get("JARVIS_TOPE_TURNO", "240"))


def ask(text: str, session: str = SESION_POR_DEFECTO, encolar: bool = True) -> str:
    """Una vuelta del agente Jarvis, esperando turno si la sesion esta ocupada."""
    cerrojo = cerrojo_de(session)
    if not cerrojo.acquire(timeout=ESPERA_SESION):
        # 14/09/2026. Antes: "Deme un momento y repitamelo", y el encargo se
        # tiraba. Ahora se QUEDA en cola: un hilo espera a que acabe lo anterior
        # y lo lanza, y la respuesta sale por la ruedita y queda en la sesion.
        if not encolar:
            return FRASE_OCUPADO
        def en_cola():
            if not cerrojo.acquire(timeout=ESPERA_COLA):
                registrar(text, "(descartado: la sesion siguio ocupada "
                          f"{ESPERA_COLA:.0f} s mas)", "cola")
                return
            try:
                r = _ask_sin_cola(text, session)
            finally:
                cerrojo.release()
            registrar(text, r, "cola")
            avisar_en_pantalla(clean_for_speech(r))
        threading.Thread(target=en_cola, daemon=True).start()
        return FRASE_OCUPADO
    try:
        respuesta = _ask_sin_cola(text, session)
        # Aunque se serialice aqui, puede colarse un turno por otra via (Telegram,
        # el movil). Si pasa, se reintenta UNA vez en vez de darle el error a Pau.
        if any(m in respuesta for m in ("SessionTakeover", "SessionWriteLockTimeout",
                                        "session file changed")):
            time.sleep(1.5)
            respuesta = _ask_sin_cola(text, session)
        return respuesta
    finally:
        cerrojo.release()


# --- GUARDA DE COHERENCIA "DICHO VS HECHO" (28/09/2026) ----------------------
# Mira el turno entero antes de que la respuesta salga: lo que pidio Pau, las
# herramientas que se llamaron DE VERDAD (leidas del diario de la sesion) y el
# texto que iba a salir. Si la respuesta afirma un efecto que las herramientas
# no respaldan, la degrada a la verdad.
#
# APAGADA POR DEFECTO. Sin JARVIS_GUARDA_DICHO_HECHO=1 en el entorno de ESTE
# proceso la funcion devuelve el reply intacto en su primera linea, sin
# importar nada ni tocar el disco: el comportamiento es identico al de antes.
#
# Verificado el 28/09/2026 sobre 857 turnos reales (conjunto SIN-R5): dispara
# en 33 de 797 turnos (4,1 %), caza 12 de los 15 "dice hecho sin estarlo",
# 19 falsos positivos sobre 587 respuestas buenas (3,2 %), y 0,18 ms por turno.
# Ver var/mejoras/verificado-guarda-dicho-hecho-2026-09-28.md y
#     var/mejoras/aplicado-guarda-dicho-hecho-2026-09-28.md
_GUARDA = None


def guarda_dicho_hecho(reply: str, pau: str, session_file: str) -> str:
    """El reply, degradado si afirma algo que las herramientas no respaldan."""
    if os.environ.get("JARVIS_GUARDA_DICHO_HECHO") != "1":
        return reply
    global _GUARDA
    try:
        if _GUARDA is None:
            import importlib.util as _iu3
            _sp3 = _iu3.spec_from_file_location(
                "guarda_dicho_hecho", f"{BASE}/bin/guarda-dicho-hecho.py")
            _m3 = _iu3.module_from_spec(_sp3)
            _sp3.loader.exec_module(_m3)
            _GUARDA = _m3
        return _GUARDA.aplicar(reply, pau, session_file) or reply
    except Exception as e:
        # Una guarda NUNCA puede tumbar un turno de Pau: si falla, calla.
        sys.stderr.write(f"guarda dicho-hecho no aplicada: {type(e).__name__}: {e}\n")
        return reply


def _ask_sin_cola(text: str, session: str = SESION_POR_DEFECTO) -> str:
    """Una vuelta del agente Jarvis por el gateway de OpenClaw."""
    env = dict(os.environ, PATH=os.environ.get("PATH", "") + ":" + os.path.expanduser("~/.local/bin"))
    orden = [OPENCLAW, "agent", "--session-key", session, "-m", text,
             "--json", "--timeout", "180"]
    if MODELO_VOZ:
        orden[6:6] = ["--model", MODELO_VOZ]
    # Popen y no run(): hay que poder MATARLO desde /parar mientras corre.
    # start_new_session: grupo de procesos propio, para matar TAMBIEN al hijo
    # `openclaw-agent` (ver _matar_grupo).
    proc = subprocess.Popen(orden, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, env=env, start_new_session=True)
    with _EN_CURSO_LOCK:
        _EN_CURSO[session] = {"proc": proc, "texto": text, "t0": time.time(),
                              "parado": False}
        _ULTIMO[session] = text
    cortado = False
    salida, _err = "", ""
    try:
        try:
            salida, _err = proc.communicate(timeout=TOPE_TURNO)
        except subprocess.TimeoutExpired:
            cortado = True
            _matar_grupo(proc)
            try:
                salida, _err = proc.communicate(timeout=15)
            except subprocess.TimeoutExpired:
                # Algo sigue con la tuberia abierta: se cierra a la fuerza. Mejor
                # perder la salida que dejar el cerrojo de la sesion cogido.
                for tubo in (proc.stdout, proc.stderr):
                    try:
                        tubo.close()
                    except Exception:
                        pass
    finally:
        with _EN_CURSO_LOCK:
            marca = _EN_CURSO.pop(session, {})
    if marca.get("parado"):
        return "Parado, Señor. Lo tiene otra vez en el cuadro por si quiere repetirlo."
    if cortado:
        return (f"He tardado más de {TOPE_TURNO:.0f} s y el turno se ha cortado sin "
                "terminar, Señor (el modelo no acabó a tiempo); lo retomo en unos "
                "minutos.")
    out = (salida or "").strip()
    _sesion_file = ""      # diario de la sesion: de ahi salen las herramientas
    try:
        d = json.loads(out)
        res = d.get("result") or {}
        _sesion_file = ((res.get("meta") or {}).get("agentMeta") or {}).get("sessionFile") or ""
        payloads = res.get("payloads") or [{}]
        reply = (payloads[0].get("text") or "").strip()
        if not reply:
            # DELEGACION: cuando Jarvis manda el encargo a un subagente, cede el
            # turno con `sessions_yield` y la respuesta vuelve con `payloads: []`
            # y `summary: "completed"`. Leyendo solo eso, por voz Pau no oia NADA
            # (o un "completed" absurdo) justo cuando mas falta hace saber que se
            # ha puesto con ello. La frase que dijo al ceder el turno SI existe,
            # pero se queda dentro de la sesion, asi que hay que ir a buscarla.
            reply = frase_al_ceder(res) or ""
        if not reply:
            reply = d.get("summary") or ""
        if reply.strip().lower() in ("completed", "ok", "done"):
            # NO PROMETER EN FALSO (5/09/2026). Aqui se contestaba SIEMPRE "Me
            # pongo con ello, Señor. Se lo digo en cuanto lo tenga", y Pau se
            # quedaba esperando algo que no existia: revisando los logs, los 8
            # "me pongo con ello" del 3, 4 y 5 de septiembre NO generaron ni un
            # encargo (state/encargos.jsonl no se toca desde el 31 de agosto).
            # Casi siempre venian de conversaciones de fondo que el micro colo
            # como ordenes. La promesa solo vale si el agente CEDIO el turno de
            # verdad (meta.yielded); si no, se dice la verdad.
            if (res.get("meta") or {}).get("yielded"):
                reply = "Me pongo con ello, Señor. Se lo digo en cuanto lo tenga."
            else:
                reply = "No he entendido qué quiere que haga, Señor."
    except Exception:
        reply = out or (_err or "").strip()
    reply = (reply or "No he podido pensar una respuesta, Señor.").strip()
    # Ultimo filtro antes de que esto salga por cualquier via (/ask, /turn,
    # /rehacer, la cola). Apagado por defecto: sin el interruptor devuelve
    # `reply` tal cual en su primera linea.
    return guarda_dicho_hecho(reply, text, _sesion_file)


def frase_al_ceder(res: dict) -> str:
    """Lo que Jarvis dijo al delegar, sacado del diario de la sesion.

    El JSON de la respuesta NO trae ese texto (comprobado el 1/09: ni
    'pendingMessage' ni nada parecido), pero si trae la ruta del fichero de
    sesion, y ahi esta la llamada a `sessions_yield` con su `message`.
    """
    meta = res.get("meta") or {}
    if not meta.get("yielded"):
        return ""
    ruta = ((meta.get("agentMeta") or {}).get("sessionFile") or "")
    if not ruta or not os.path.exists(ruta):
        return ""
    try:
        with open(ruta, encoding="utf-8", errors="replace") as f:
            lineas = f.readlines()
        for ln in reversed(lineas[-40:]):
            if "sessions_yield" not in ln:
                continue
            o = json.loads(ln)
            for c in ((o.get("message") or {}).get("content") or []):
                if (isinstance(c, dict) and c.get("type") == "toolCall"
                        and c.get("name") == "sessions_yield"):
                    return (c.get("arguments") or {}).get("message") or ""
    except Exception:
        pass
    return ""


def clean_for_speech(text: str) -> str:
    """Quita markdown y adornos que el TTS leeria en voz alta."""
    # 10/09/2026. Cuando el agente manda un documento escribe una linea
    # "MEDIA:/home/usuario/....pdf". El chat la convierte en una tarjeta, pero
    # el TTS la deletreaba entera ("eme e de i a dos puntos barra home barra..."),
    # que es lo ultimo que uno quiere oir despues de una respuesta.
    text = re.sub(r"(?im)(?:^|(?<=[\s*_(\[>]))MEDIA\s*:\s*\S.*?$", "", text)
    text = re.sub(r"```.*?```", " (bloque de codigo omitido) ", text, flags=re.S)
    text = re.sub(r"[*_`#>|]", "", text)
    text = re.sub(r"\[(.*?)\]\(.*?\)", r"\1", text)
    text = re.sub(r"https?://\S+", "un enlace", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:1500]


def tts(text: str, voice: str = VOICE) -> bytes:
    """Edge TTS -> mp3 -> wav 16 bits mono 24 kHz (lo que el cliente reproduce
    sin necesitar codecs en Windows)."""
    with tempfile.TemporaryDirectory() as d:
        mp3 = os.path.join(d, "a.mp3")
        subprocess.run([VENV_PY, "-m", "edge_tts", "--voice", voice,
                        "--text", text or "Sin respuesta.", "--write-media", mp3],
                       check=True, capture_output=True, timeout=120)
        wav = os.path.join(d, "a.wav")
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                        "-i", mp3, "-ar", "24000", "-ac", "1", "-sample_fmt", "s16", wav],
                       check=True, capture_output=True, timeout=120)
        return open(wav, "rb").read()


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _send(self, code, body=b"", ctype="application/json", extra=None):
        if isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _auth(self):
        if self.headers.get("X-Jarvis-Token") != TOKEN:
            self._send(401, json.dumps({"error": "token invalido"}))
            return False
        return True

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_BODY:
            raise ValueError("cuerpo demasiado grande")
        return self.rfile.read(n)

    def do_GET(self):
        if self.path == "/extlog":
            try:
                with open(f"{BASE}/logs/extension.log", encoding="utf-8") as f:
                    self._send(200, f.read()[-4000:], "text/plain")
            except OSError:
                self._send(200, "(vacio)", "text/plain")
            return
        if self.path == "/health":
            # QUE HAY EN MARCHA (10/09/2026). Sin esto, nadie de fuera podia
            # saber si el puente estaba atendiendo un turno: el 10/09 se
            # reinicio el servicio con una pregunta de Pau a medias y su turno
            # murio con un "RemoteDisconnected" que el vio como silencio. Ahora
            # `bin/reiniciar-seguro.sh` y el vigia de turnos lo consultan antes
            # de tocar nada.
            with _EN_CURSO_LOCK:
                curso = [{"sesion": s, "texto": (m.get("texto") or "")[:120],
                          "segundos": round(time.time() - m.get("t0", 0), 1)}
                         for s, m in _EN_CURSO.items()
                         if m.get("proc") and m["proc"].poll() is None]
            # 14/09/2026: `en_curso` solo ve procesos VIVOS; un turno cuyo CLI
            # ya murio pero que aun tiene el cerrojo cogido (o esta en cola) no
            # salia en ningun lado y el vigia creia el puente libre. Aqui van
            # las sesiones cuyo cerrojo esta cogido ahora mismo.
            with _CERROJOS_LOCK:
                ocupadas = sorted(s for s, c in _CERROJOS.items() if c.locked())
            self._send(200, json.dumps({"ok": True, "voz": VOICE, "stt": STT_MODEL,
                                        "en_curso": curso,
                                        "sesiones_ocupadas": ocupadas},
                                       ensure_ascii=False))
        else:
            self._send(404, json.dumps({"error": "no existe"}))

    def do_POST(self):
        if self.path == "/extlog":
            # La extension de Chrome cuenta aqui lo que hace: es la unica forma
            # de ver por dentro un service worker que corre en el PC de Pau.
            try:
                n = int(self.headers.get("Content-Length") or 0)
                texto = self.rfile.read(n).decode("utf-8", "replace")[:1000]
                os.makedirs(f"{BASE}/logs", exist_ok=True)
                with open(f"{BASE}/logs/extension.log", "a", encoding="utf-8") as f:
                    f.write(f"[{time.strftime('%H:%M:%S')}] {texto}\n")
            except Exception:
                pass
            self._send(200, "ok", "text/plain",
                       {"Access-Control-Allow-Origin": "*"})
            return
        if not self._auth():
            return
        t0 = time.time()
        try:
            raw = self._body()
            if self.path == "/stt":
                self._send(200, json.dumps({"text": stt(raw)}, ensure_ascii=False))
            elif self.path == "/ask":
                d = json.loads(raw or b"{}")
                texto = d.get("text", "")
                # Los atajos no pasan por el agente: no necesitan etiqueta.
                corto = (atajo_local(texto) or atajo_accion(texto)
                         or reflejo_voz(texto))
                eq = equipo_de(self, d)
                ses = d.get("session", "voz-pc")
                # SOMBRA: se apunta que habria hecho el router. No decide nada.
                # `atajo` dice si el puente ya lo resolvio solo (atajo, accion o
                # reflejo de voz): asi se ve el solapamiento sin adivinarlo.
                sombra_observa(texto, ses, via="ask", atajo=bool(corto))
                resp = corto or ask(con_equipo(texto, eq), ses,
                                    encolar=not d.get("no_encolar"))
                self._send(200, json.dumps({"reply": resp}, ensure_ascii=False))
                if not corto:
                    espejo_a_telegram(texto, resp, eq, ses)
            elif self.path == "/parar":
                # Corta lo que este haciendo esa sesion. Idempotente: si no hay
                # nada en marcha contesta que no habia nada, no da error.
                d = json.loads(raw or b"{}")
                self._send(200, json.dumps(
                    parar_sesion(d.get("session", SESION_POR_DEFECTO)),
                    ensure_ascii=False))
            elif self.path == "/rehacer":
                # Repite el ultimo encargo de la sesion tal cual, sin que Pau
                # tenga que volver a escribirlo.
                d = json.loads(raw or b"{}")
                ses = d.get("session", SESION_POR_DEFECTO)
                texto = (d.get("text") or "").strip() or _ULTIMO.get(ses, "")
                if not texto:
                    self._send(200, json.dumps(
                        {"reply": "No tengo nada anterior que repetir, Señor."},
                        ensure_ascii=False))
                else:
                    eq = equipo_de(self, d)
                    resp = ask(con_equipo(texto, eq), ses)
                    self._send(200, json.dumps({"reply": resp, "text": texto},
                                               ensure_ascii=False))
                    espejo_a_telegram(texto, resp, eq, ses)
            elif self.path == "/ver":
                # {"imagen": "<ruta en el PC o base64>", "text": "...", "session": "..."}
                d = json.loads(raw or b"{}")
                ruta = d.get("imagen") or ""
                if d.get("base64"):
                    # La bolita corre en el PC: manda los bytes, no una ruta que
                    # el servidor no puede ver.
                    os.makedirs(f"{LOG_VOZ}/imagenes", exist_ok=True)
                    ruta = (f"{LOG_VOZ}/imagenes/"
                            f"{time.strftime('%Y%m%d-%H%M%S')}-{os.urandom(2).hex()}.png")
                    with open(ruta, "wb") as f:
                        f.write(base64.b64decode(d["base64"]))
                self._send(200, json.dumps(
                    {"reply": mirar(ruta,
                                    con_equipo(d.get("text", ""), equipo_de(self, d)),
                                    d.get("session", SESION_POR_DEFECTO))},
                    ensure_ascii=False))
            elif self.path == "/tts":
                d = json.loads(raw or b"{}")
                self._send(200, tts(clean_for_speech(d.get("text", "")),
                                    d.get("voice", VOICE)), "audio/wav")
            elif self.path == "/turn":
                guardar_audio(raw)
                heard = corregir(stt(raw))
                try:
                    segundos = float(self.headers.get("X-Jarvis-Duracion") or 0)
                except ValueError:
                    segundos = 0.0
                b64 = lambda s: base64.b64encode(s.encode()).decode()
                extra = {}
                if es_orden_de_dormir(heard):
                    reply = "Hasta luego, Señor. Quedo a la escucha."
                    registrar(heard, reply, "dormir")
                    self._send(200, tts(clean_for_speech(reply)), "audio/wav",
                               {"X-Jarvis-Heard": b64(heard), "X-Jarvis-Reply": b64(reply),
                                "X-Jarvis-Dormir": "1",
                                "X-Jarvis-Secs": f"{time.time()-t0:.1f}"})
                    return
                if es_ruido(heard, segundos):
                    # ni contestamos ni gastamos un turno del agente
                    registrar(heard or "(nada)", "(descartado: ruido)", "descarte")
                    self._send(200, b"", "audio/wav",
                               {"X-Jarvis-Heard": b64(heard), "X-Jarvis-Reply": b64(""),
                                "X-Jarvis-Ignorar": "1",
                                "X-Jarvis-Secs": f"{time.time()-t0:.1f}"})
                    return
                # Se exige el nombre SOLO en las parrafadas. Buscar "jarvis" en
                # el texto no vale como unico criterio: Whisper lo destroza de
                # forma impredecible y el 5/09 tiro dos ordenes REALES de Pau
                # ("ya les hace un favor abre..." y "ya risque y hace hoy en
                # barcelona"). La senal fiable es la DURACION, que no depende de
                # que el transcriptor acierte: sus ordenes duran 3-4 s y las
                # conversaciones de la casa que se colaban duraban 18-26 s.
                # Corto = te esta hablando a ti, pasa aunque el nombre no se oiga.
                # Una nota de voz del movil es DELIBERADA: Pau ha pulsado el
                # boton de grabar y ha hablado a proposito. El filtro de las
                # parrafadas existe para no contestar a la conversacion de la
                # casa que cuela el microfono del PC, y ahi no pinta nada: le
                # tiraba notas de voz de mas de 8 s por no decir "Jarvis".
                # La app manda X-Jarvis-Deliberado: 1 y se salta el filtro.
                deliberado = self.headers.get("X-Jarvis-Deliberado") == "1"
                if (EXIGIR_NOMBRE and not deliberado
                        and segundos >= SEGUNDOS_PARRAFADA
                        and not me_han_llamado(heard)
                        and not es_orden_de_dormir(heard)):
                    registrar(heard or "(nada)", "(descartado: no me ha llamado)",
                              "descarte")
                    self._send(200, b"", "audio/wav",
                               {"X-Jarvis-Heard": b64(heard), "X-Jarvis-Reply": b64(""),
                                "X-Jarvis-Ignorar": "1",
                                "X-Jarvis-Secs": f"{time.time()-t0:.1f}"})
                    return
                if es_orden_de_dormir(heard):
                    reply = "Hasta luego, Señor. Quedo a la escucha."
                    extra["X-Jarvis-Dormir"] = "1"
                    registrar(heard, reply, "dormir")
                else:
                    sesion = self.headers.get("X-Jarvis-Session") or SESION_POR_DEFECTO
                    corto = atajo_local(heard) or atajo_accion(heard)
                    via = "atajo"
                    if not corto:
                        corto = reflejo_voz(heard)
                        via = "reflejo"
                    if corto:
                        reply = corto
                        registrar(heard, reply, via)
                    else:
                        # De que maquina viene: el agente lo necesita para no
                        # actuar sobre el equipo equivocado (Pau tiene sobremesa
                        # y portatil compartiendo la sesion `main`).
                        pregunta = con_equipo(heard, equipo_de(self))
                        eq_voz = equipo_de(self) or "la voz del PC"
                        reply, pendiente = ask_con_aviso(pregunta, sesion, eq_voz)
                        reply = humanizar(reply)
                        registrar(heard, reply, "voz-larga" if pendiente else "voz")
                        espejo_a_telegram(heard, reply, eq_voz, sesion)
                extra.update({"X-Jarvis-Heard": b64(heard), "X-Jarvis-Reply": b64(reply),
                              "X-Jarvis-Secs": f"{time.time()-t0:.1f}"})
                self._send(200, tts(clean_for_speech(reply)), "audio/wav", extra)
            else:
                self._send(404, json.dumps({"error": "no existe"}))
        except Exception as e:
            sys.stderr.write(f"ERROR {self.path}: {type(e).__name__}: {e}\n")
            self._send(500, json.dumps({"error": f"{type(e).__name__}: {e}"},
                                       ensure_ascii=False))


if __name__ == "__main__":
    if "--print-token" in sys.argv:
        print(TOKEN)
        sys.exit(0)
    print(f"puente de voz de Jarvis en 0.0.0.0:{PORT} (voz {VOICE}, stt {STT_MODEL})",
          flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), H).serve_forever()
