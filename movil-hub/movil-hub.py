#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Hub de control del movil de Pau.

El movil abre un WebSocket saliente hacia aqui (sobrevive a cualquier NAT/red).
Jarvis manda ordenes al movil con `movil-app-ctl.sh` -> POST /cmd -> se empuja
por ese WebSocket -> el movil ejecuta y responde -> vuelve a `movil-app-ctl.sh`.

Ademas sirve la auto-actualizacion (OTA) y recibe telemetria (ubicacion,
notificaciones) del movil en /ingest.

Solo stdlib, igual que el puente de voz.
"""
import base64, hashlib, hmac, json, os, socket, struct, threading, time, uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE = os.environ.get("JC_HOME", os.path.expanduser("~/jarvis-control"))
PORT = int(os.environ.get("MOVIL_HUB_PORT", "18811"))
STATE = f"{BASE}/state/movil"
APKDIR = f"{BASE}/movil-hub/apk"
GUID_WS = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

def token():
    try:
        return open(f"{BASE}/state/voice-token").read().strip()
    except Exception:
        return ""
TOKEN = token()

# ---- registro del movil conectado y respuestas pendientes ----
LOCK = threading.Lock()
CLIENTES = {}          # device -> {"send": func, "visto": ts}
PENDIENTES = {}        # id -> {"ev": Event, "res": dict}

def log(msg):
    os.makedirs(STATE, exist_ok=True)
    linea = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}\n"
    with open(f"{STATE}/hub.log", "a") as f:
        f.write(linea)

# ---------------- WebSocket a mano ----------------
def ws_handshake(handler):
    clave = handler.headers.get("Sec-WebSocket-Key")
    if not clave:
        return False
    acc = base64.b64encode(hashlib.sha1((clave + GUID_WS).encode()).digest()).decode()
    handler.send_response(101)
    handler.send_header("Upgrade", "websocket")
    handler.send_header("Connection", "Upgrade")
    handler.send_header("Sec-WebSocket-Accept", acc)
    handler.end_headers()
    return True

def ws_send(conn, texto):
    datos = texto.encode("utf-8")
    cab = bytearray([0x81])          # FIN + opcode texto
    n = len(datos)
    if n < 126:
        cab.append(n)
    elif n < 65536:
        cab.append(126); cab += struct.pack(">H", n)
    else:
        cab.append(127); cab += struct.pack(">Q", n)
    conn.sendall(bytes(cab) + datos)

def ws_recv(conn):
    """Devuelve (opcode, payload_bytes) o (None, None) si se cierra."""
    def leer(n):
        buf = b""
        while len(buf) < n:
            trozo = conn.recv(n - len(buf))
            if not trozo:
                return None
            buf += trozo
        return buf
    cab = leer(2)
    if not cab:
        return None, None
    b0, b1 = cab[0], cab[1]
    opcode = b0 & 0x0f
    mascara = b1 & 0x80
    ln = b1 & 0x7f
    if ln == 126:
        ln = struct.unpack(">H", leer(2))[0]
    elif ln == 127:
        ln = struct.unpack(">Q", leer(8))[0]
    clave = leer(4) if mascara else b"\x00\x00\x00\x00"
    datos = leer(ln) if ln else b""
    if datos is None:
        return None, None
    if mascara:
        datos = bytes(datos[i] ^ clave[i % 4] for i in range(len(datos)))
    return opcode, datos

def ws_close(conn):
    try:
        conn.sendall(b"\x88\x00")
    except Exception:
        pass

def atender_ws(handler, device):
    conn = handler.connection
    conn.settimeout(90)
    lock_env = threading.Lock()
    def enviar(texto):
        with lock_env:
            ws_send(conn, texto)
    with LOCK:
        CLIENTES[device] = {"send": enviar, "visto": time.time()}
    log(f"movil conectado: {device}")
    try:
        while True:
            try:
                op, datos = ws_recv(conn)
            except socket.timeout:
                try:
                    conn.sendall(b"\x89\x00")   # ping
                    continue
                except Exception:
                    break
            if op is None:
                break
            if op == 0x8:        # close
                break
            if op == 0x9:        # ping -> pong
                conn.sendall(b"\x8a\x00"); continue
            if op == 0xA:        # pong
                continue
            if op == 0x1:        # texto
                with LOCK:
                    if device in CLIENTES:
                        CLIENTES[device]["visto"] = time.time()
                try:
                    msg = json.loads(datos.decode("utf-8"))
                except Exception:
                    continue
                idc = msg.get("id")
                if idc and idc in PENDIENTES:
                    PENDIENTES[idc]["res"] = msg
                    PENDIENTES[idc]["ev"].set()
                elif "hola" in msg:
                    log(f"handshake movil v{msg.get('v')}")
    finally:
        with LOCK:
            if CLIENTES.get(device, {}).get("send") is enviar:
                del CLIENTES[device]
        ws_close(conn)
        log(f"movil desconectado: {device}")

def enviar_orden(cmd, args, device="movil", timeout=30):
    with LOCK:
        cli = CLIENTES.get(device)
    if not cli:
        return {"ok": False, "error": "offline", "detalle": "el movil no esta conectado"}
    idc = uuid.uuid4().hex[:12]
    ev = threading.Event()
    PENDIENTES[idc] = {"ev": ev, "res": None}
    try:
        cli["send"](json.dumps({"id": idc, "cmd": cmd, "args": args}))
    except Exception as e:
        del PENDIENTES[idc]
        return {"ok": False, "error": "envio", "detalle": str(e)}
    if not ev.wait(timeout):
        PENDIENTES.pop(idc, None)
        return {"ok": False, "error": "timeout", "detalle": f"el movil no respondio en {timeout}s"}
    res = PENDIENTES.pop(idc)["res"]
    return res or {"ok": False, "error": "sin respuesta"}

# ---------------- dispositivos y escritorio remoto ----------------
import subprocess, tempfile
BIN = f"{BASE}/bin"
_estado_disp = {"pc": False, "portatil": False, "asus": False}

def _sh(cmd, timeout=25):
    try:
        return subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout)
    except Exception:
        return None

def refrescar_estado_disp():
    while True:
        try:
            r = _sh(f"timeout 20 {BIN}/pc-ctl.sh status", 25)
            _estado_disp["pc"] = bool(r and "ready" in (r.stdout or ""))
        except Exception:
            _estado_disp["pc"] = False
        try:
            r = _sh(f"timeout 20 {BIN}/portatil-ctl.sh status", 25)
            _estado_disp["portatil"] = bool(r and "ready" in (r.stdout or ""))
        except Exception:
            _estado_disp["portatil"] = False
        # 8/10/2026: el ASUS (segundo portatil, servidor 24/7), Windows 2244 + WSL 2243.
        try:
            r = _sh(f"timeout 40 {BIN}/portatil-nuevo-ctl.sh status", 45)
            _estado_disp["asus"] = bool(r and "ready" in (r.stdout or ""))
        except Exception:
            _estado_disp["asus"] = False
        time.sleep(30)

def lista_dispositivos():
    with LOCK:
        movil_on = "movil" in CLIENTES
    return [
        {"id": "movil", "nombre": "Mi móvil", "meta": "Xiaomi · Android", "online": movil_on, "pantalla": True},
        {"id": "pc", "nombre": "PC sobremesa", "meta": "Windows · casa", "online": _estado_disp["pc"], "pantalla": True},
        {"id": "portatil", "nombre": "Portátil HP", "meta": "WSL2 · fuera", "online": _estado_disp["portatil"], "pantalla": True},
        {"id": "asus", "nombre": "ASUS", "meta": "Windows+WSL2 · servidor 24/7", "online": _estado_disp["asus"], "pantalla": True},
        {"id": "servidor", "nombre": "Servidor", "meta": "Debian · núcleo", "online": True, "pantalla": False},
    ]

def captura_dispositivo(device):
    """Devuelve bytes PNG de la pantalla del dispositivo, o None."""
    tmp = tempfile.mktemp(suffix=".png")
    if device == "movil":
        res = enviar_orden("captura", {}, "movil", 20)
        b = res.get("png_base64")
        if not b:
            return None
        try:
            return base64.b64decode(b)
        except Exception:
            return None
    elif device == "pc":
        _sh(f"timeout 40 {BIN}/pc-ctl.sh screenshot {tmp}", 45)
    elif device == "portatil":
        _sh(f"timeout 40 {BIN}/portatil-ctl.sh screenshot {tmp}", 45)
    elif device == "asus":
        _sh(f"timeout 40 {BIN}/portatil-nuevo-ctl.sh screenshot {tmp}", 45)
    else:
        return None
    if os.path.exists(tmp):
        d = open(tmp, "rb").read()
        try: os.remove(tmp)
        except Exception: pass
        return d
    return None

def tocar_dispositivo(device, x, y):
    x, y = int(x), int(y)
    if device == "movil":
        return enviar_orden("toca", {"x": x, "y": y}, "movil", 12)
    elif device == "pc":
        ps = f"Add-Type -AssemblyName System.Windows.Forms; [System.Windows.Forms.Cursor]::Position = New-Object System.Drawing.Point({x},{y}); Add-Type -MemberDefinition '[DllImport(\"user32.dll\")]public static extern void mouse_event(int f,int dx,int dy,int d,int e);' -Name U -Namespace W; [W.U]::mouse_event(2,0,0,0,0); [W.U]::mouse_event(4,0,0,0,0)"
        import base64 as b64
        enc = b64.b64encode(ps.encode('utf-16-le')).decode()
        _sh(f"timeout 20 {BIN}/pc-ctl.sh exec 'powershell -NoProfile -EncodedCommand {enc}'", 25)
        return {"ok": True}
    return {"ok": False, "error": "dispositivo sin toque"}

# ---------------- panel en tiempo real ----------------
def _leer_json(ruta, defecto=None):
    try:
        return json.load(open(ruta))
    except Exception:
        return defecto if defecto is not None else {}

def panel():
    modelo = _leer_json(f"{BASE}/state/modelo-actual.json")
    claves = _leer_json(f"{BASE}/state/gemini-claves-estado.json")
    activa = _leer_json(f"{BASE}/state/gemini-clave-activa.json")
    salud = _leer_json(f"{BASE}/state/salud.json")
    # jobs del motor: ficheros de encargo en marcha + ultimos cerrados
    jobs = []
    motordir = f"{BASE}/state/motor"
    try:
        for fn in sorted(os.listdir(motordir)):
            if fn.endswith(".json") and fn.startswith("e"):
                d = _leer_json(f"{motordir}/{fn}", {})
                jobs.append({
                    "id": d.get("id", fn[:-5]),
                    "estado": d.get("estado", "?"),
                    "texto": (d.get("texto") or d.get("encargo") or "")[:90],
                    "ts": d.get("ts", ""),
                })
    except Exception:
        pass
    jobs = jobs[-8:]
    en_curso = [j for j in jobs if j["estado"] not in ("hecho", "cerrado", "fallido")]
    # servicios: en salud.json 0 = OK, >0 = fallos seguidos
    servicios = {k: ("ok" if (isinstance(v, int) and v == 0) else v)
                 for k, v in salud.items() if k != "gateway_arranque"}
    with LOCK:
        moviles = list(CLIENTES.keys())
    return {
        "ts": time.strftime("%H:%M:%S"),
        "modelo": {
            "nombre": modelo.get("modelo", "?"),
            "estado": modelo.get("estado", "?"),
            "ms": modelo.get("ms", 0),
            "primario": modelo.get("es_primario", False),
            "clave": modelo.get("clave", ""),
        },
        "claves": {
            "total": claves.get("total", 0),
            "libres": claves.get("libres_ahora", 0),
            "agotadas": claves.get("agotadas_de_verdad", 0),
            "cuentas": claves.get("cuentas", {}),
            "activa_cuenta": activa.get("cuenta", ""),
        },
        "servicios": servicios,
        "jobs": {"en_curso": en_curso, "recientes": jobs},
        "movil_conectado": bool(moviles),
    }

# ---------------- historial (misma conversación que Telegram) ----------------
SESIONES = os.path.join(os.environ.get("JC_HOME", os.path.expanduser("~/jarvis-control")), "state/sesiones-legado/main")  # OpenClaw 9.x: espejo de SQLite
CLAVE_SESION = "agent:main:main"   # la sesion "main": Telegram + voz del PC + movil


def fichero_de_sesion():
    """Fichero .jsonl de la sesion `main`, la MISMA que usan Telegram y la voz.

    ANTES se cogia el .jsonl mas reciente por fecha de modificacion, y eso es
    falso: en esa carpeta caen tambien las sesiones de los subagentes, los cron
    y los bench. El resultado era que el chat del movil enseniaba trozos de
    conversaciones ajenas (el 5/09 enseniaba UN mensaje suelto de otra sesion).
    La fuente de verdad es sessions.json: la entrada `agent:main:main` dice cual
    es el fichero de la conversacion buena.
    """
    try:
        idx = json.load(open(f"{SESIONES}/sessions.json"))
        ent = idx.get(CLAVE_SESION) or {}
        ruta = ent.get("sessionFile")
        if not ruta:
            sid = ent.get("sessionId")
            ruta = f"{SESIONES}/{sid}.jsonl" if sid else None
        if ruta and os.path.exists(ruta):
            return ruta
    except Exception:
        pass
    # Respaldo: el .jsonl mas reciente que NO sea trajectory (mejor algo que nada)
    import glob
    ficheros = [f for f in glob.glob(f"{SESIONES}/*.jsonl")
                if not f.endswith(".trajectory.jsonl")]
    return max(ficheros, key=os.path.getmtime) if ficheros else None


# ---------------- el MISMO chat que Telegram (15/09/2026) ----------------
# Pau: "hay mensajes de Jarvis que salen por Telegram y en la bolita no; deberia
# ser el mismo chat". Aqui se leia solo el TEXTO de los turnos (content type
# "text"). Pero a Telegram le llegan tres cosas mas que no son eso:
#   1. La herramienta `message` del agente (action=send, con o sin adjuntos).
#      En el log del gateway son los "[ws] message.action channel=telegram" y
#      los turnos "dispatched with no queued reply payloads": el agente contesto
#      SOLO por la herramienta. En la sesion quedan como toolCall + toolResult,
#      y aqui se tiraban. Ahora se pintan si el toolResult dice ok (los que
#      fallaron, p.ej. "not under an allowed directory", no llegaron a Telegram
#      y no se ensenan). Los adjuntos van como "[adjunto] nombre" + "MEDIA:/ruta", que
#      el HUD ya convierte en tarjeta que se baja de /media.
#   2. Los envios de los SCRIPTS por la API de Telegram a pelo (avisar.sh,
#      notify.sh, notify-foto.sh y todo lo que cuelga de ellos). Esos no pasan
#      por el agente: cada una de esas tres puertas apunta lo enviado en
#      state/espejo-chat.jsonl (bin/espejo-chat.py) y aqui se mezcla por hora.
#   3. Ruido interno que NO es de Pau ni llega a Telegram ("Continue the
#      OpenClaw runtime event.", "NO_REPLY"): fuera.
ESPEJO_CHAT = os.path.join(os.environ.get("JC_HOME", os.path.expanduser("~/jarvis-control")), "state/espejo-chat.jsonl")
CHAT_PAU = os.environ.get("TELEGRAM_CHAT_ID", "")
RUIDO_USER = ("Continue the OpenClaw runtime event.",)
RUIDO_ASSISTANT = ("NO_REPLY", "HEARTBEAT_OK")


def _texto_de(c):
    if isinstance(c, str):
        return c
    txt = ""
    if isinstance(c, list):
        for x in c:
            if isinstance(x, dict) and x.get("type") == "text":
                txt += x.get("text", "")
            elif isinstance(x, dict) and x.get("type") == "toolResult":
                txt += str(x.get("text") or x.get("content") or "")
    return txt


def _envio_de_message(args):
    """toolCall `message` -> texto para el chat, o None si no va a Pau."""
    if not isinstance(args, dict):
        return None
    accion = str(args.get("action") or "send").lower()
    if accion not in ("send", "sendmessage", "reply", "upload-file", "sendattachment",
                      "send-file", "sendfile", "senddocument", "sendphoto"):
        return None
    canal = str(args.get("channel") or "").lower()
    if canal and canal not in ("telegram", "last"):
        return None
    destino = str(args.get("target") or args.get("chatId") or args.get("to") or "")
    if destino and CHAT_PAU not in destino:
        return None
    texto = str(args.get("message") or args.get("text") or args.get("caption") or "").strip()
    ficheros = []
    for a in (args.get("attachments") or []):
        if isinstance(a, dict):
            ruta = a.get("media") or a.get("path") or a.get("filePath") or a.get("url")
            if ruta:
                ficheros.append((str(ruta), a.get("name") or a.get("filename")))
    ruta = args.get("media") or args.get("path") or args.get("filePath")
    if ruta:
        ficheros.append((str(ruta), args.get("filename") or args.get("name")))
    lineas = [texto] if texto else []
    for ruta, nombre in ficheros:
        lineas.append(f"[adjunto] {nombre or os.path.basename(ruta)}")
        lineas.append(f"MEDIA:{ruta}")
    return "\n".join(lineas).strip() or None


def _resultado_ok(m):
    if m.get("isError"):
        return False
    det = m.get("details")
    if isinstance(det, dict) and "ok" in det:
        return bool(det.get("ok"))
    t = _texto_de(m.get("content")).replace(" ", "")
    return '"ok":true' in t


def _espejo(desde_ts):
    """Lo que mandaron los scripts a Telegram desde `desde_ts` (ISO Z)."""
    out = []
    try:
        with open(ESPEJO_CHAT, encoding="utf-8", errors="replace") as f:
            for l in f:
                try:
                    d = json.loads(l)
                except Exception:
                    continue
                ts = d.get("ts") or ""
                if desde_ts and ts < desde_ts:
                    continue
                txt = (d.get("text") or "").strip()
                if d.get("fichero"):
                    txt = (txt + "\n" if txt else "") + \
                        f"[adjunto] {os.path.basename(d['fichero'])}\nMEDIA:{d['fichero']}"
                if txt:
                    out.append({"role": "assistant", "text": txt, "ts": ts,
                                "via": d.get("via") or "script"})
    except OSError:
        pass
    return out


# 4. Las OTRAS sesiones: los cron aislados de OpenClaw (agent:main:cron:*) y los
#    subagentes escriben en su propio .jsonl, no en `main`. Si usan la
#    herramienta `message` para escribirle a Pau, eso llega a Telegram y aqui
#    no se veia. Se leen las que se han tocado en los ultimos dias, con cache
#    por (mtime, tamano) para no releerlas en cada refresco de 2,5 s.
_CACHE_OTRAS = {}
DIAS_OTRAS = 3


def _envios_de_fichero(ruta):
    try:
        st = os.stat(ruta)
    except OSError:
        return []
    clave = (st.st_mtime, st.st_size)
    c = _CACHE_OTRAS.get(ruta)
    if c and c[0] == clave:
        return c[1]
    out, llamadas = [], {}
    try:
        with open(ruta, encoding="utf-8", errors="replace") as f:
            for l in f:
                if '"message"' not in l:
                    continue
                try:
                    d = json.loads(l)
                except Exception:
                    continue
                m = d.get("message") or {}
                if m.get("role") == "assistant" and isinstance(m.get("content"), list):
                    for x in m["content"]:
                        if isinstance(x, dict) and x.get("type") == "toolCall" \
                                and x.get("name") == "message":
                            e = _envio_de_message(x.get("arguments"))
                            if e:
                                llamadas[x.get("id")] = e
                elif m.get("role") == "toolResult":
                    e = llamadas.pop(m.get("toolCallId"), None)
                    if e and _resultado_ok(m):
                        out.append({"role": "assistant", "text": e,
                                    "ts": d.get("timestamp", ""), "via": "telegram-message"})
    except OSError:
        return []
    _CACHE_OTRAS[ruta] = (clave, out)
    return out


def _envios_otras_sesiones(desde_ts, fichero_main):
    out = []
    try:
        idx = json.load(open(f"{SESIONES}/sessions.json"))
    except Exception:
        return out
    corte = (time.time() - DIAS_OTRAS * 86400) * 1000
    for k, ent in idx.items():
        if k == CLAVE_SESION or not isinstance(ent, dict):
            continue
        if (ent.get("updatedAt") or 0) < corte:
            continue
        ruta = ent.get("sessionFile") or \
            (f"{SESIONES}/{ent['sessionId']}.jsonl" if ent.get("sessionId") else None)
        if not ruta or ruta == fichero_main:
            continue
        for e in _envios_de_fichero(ruta):
            if not desde_ts or (e["ts"] or "") >= desde_ts:
                out.append(e)
    return out


# ---------------- el hilo NO se reinicia (8/10/2026) ----------------
# Pau: "el chat anterior se me resetea cada cierto tiempo". Causa: OpenClaw
# abre una sesion NUEVA para `agent:main:main` cada dia (session.reset por
# defecto = daily, a las 4:00: el primer mensaje despues de esa hora estrena
# sessionId y .jsonl) y tambien con /new, al podar entradas viejas o cuando el
# vigia trunca. Aqui solo se leia el .jsonl ACTUAL, asi que cada manana el hilo
# empezaba vacio. Ahora todo lo que se ve de `main` se guarda en un historico
# propio (state/hilo-main.jsonl) y el hilo se sirve de ahi: sesion actual +
# lo de las anteriores, sin cortes.
HILO_MAIN = f"{BASE}/state/hilo-main.jsonl"
_HILO = {"cargado": False, "msgs": [], "claves": set()}
_HILO_LOCK = threading.Lock()
# Los avisos del vigia de contexto / memoryFlush de OpenClaw entran en la
# sesion como si fueran de Pau ("El contexto ha superado el 75%..."). No lo son.
AVISOS_INTERNOS = ("El contexto ha superado el", "Pre-compaction memory flush",
                   "Continue the OpenClaw runtime event.")


def _clave_msg(m):
    return (m.get("role"), m.get("ts") or "",
            hashlib.sha1((m.get("text") or "").encode("utf-8", "replace")).hexdigest()[:16])


def _hilo_cargar():
    if _HILO["cargado"]:
        return
    msgs = []
    try:
        with open(HILO_MAIN, encoding="utf-8", errors="replace") as f:
            for l in f:
                try:
                    msgs.append(json.loads(l))
                except Exception:
                    pass
    except OSError:
        pass
    msgs.sort(key=lambda x: x.get("ts") or "")
    _HILO["msgs"] = msgs
    _HILO["claves"] = {_clave_msg(m) for m in msgs}
    _HILO["cargado"] = True


def _hilo_guardar(nuevos):
    """Apunta en el historico los mensajes que aun no estaban."""
    with _HILO_LOCK:
        _hilo_cargar()
        add = []
        for m in nuevos:
            k = _clave_msg(m)
            if k in _HILO["claves"]:
                continue
            _HILO["claves"].add(k)
            limpio = {x: m[x] for x in ("role", "text", "ts", "via") if m.get(x)}
            add.append(limpio)
        if not add:
            return
        try:
            os.makedirs(os.path.dirname(HILO_MAIN), exist_ok=True)
            with open(HILO_MAIN, "a", encoding="utf-8") as f:
                for m in add:
                    f.write(json.dumps(m, ensure_ascii=False) + "\n")
        except OSError as e:
            log(f"hilo-main: no pude guardar: {e}")
        _HILO["msgs"] = sorted(_HILO["msgs"] + add, key=lambda x: x.get("ts") or "")


def _hilo_anteriores(antes_de, n):
    """Los n ultimos del historico con ts < antes_de (lo de sesiones previas)."""
    with _HILO_LOCK:
        _hilo_cargar()
        previos = [m for m in _HILO["msgs"] if not antes_de or (m.get("ts") or "") < antes_de]
    return [dict(m) for m in previos[-n:]]


def mensajes_de_sesion(f):
    """Mensajes de un .jsonl de la sesion `main` (sin ruido interno)."""
    msgs = []
    llamadas = {}          # toolCallId -> texto del envio por `message`

    def meter(r, txt, ts, via=None):
        # UN REINTENTO NO ES UN MENSAJE NUEVO (10/09/2026). Cuando un turno
        # se muere sin respuesta hay que volver a mandarle el MISMO texto al
        # agente, y OpenClaw lo apunta otra vez en la sesion: en el chat
        # salia el mensaje de Pau repetido dos y tres veces. Se colapsan los
        # mensajes IDENTICOS del mismo lado; la hora es la del PRIMERO.
        # 15/09: tambien si el agente dijo lo mismo en texto Y por `message`
        # (pasa a menudo): se mira en los ultimos 3, no solo en el ultimo.
        for prev in msgs[-3:]:
            if prev["role"] == r and prev["text"] == txt:
                if prev is msgs[-1]:
                    prev["repetido"] = prev.get("repetido", 1) + 1
                return
        m = {"role": r, "text": txt, "ts": ts}
        if via:
            m["via"] = via
        msgs.append(m)

    # 8/10: turno interno de "memoryFlush" (resumen al pasar del 75 %): ni la
    # orden es de Pau ni lo que conteste el agente a esa orden es para Pau.
    en_aviso_interno = False
    try:
        for l in open(f, encoding="utf-8", errors="replace"):
            try:
                d = json.loads(l)
            except Exception:
                continue
            if d.get("type") != "message":
                continue
            m = d.get("message", {})
            r = m.get("role")
            c = m.get("content")
            ts = d.get("timestamp", "")
            if r == "assistant" and isinstance(c, list):
                for x in c:
                    if isinstance(x, dict) and x.get("type") == "toolCall" \
                            and x.get("name") == "message":
                        envio = _envio_de_message(x.get("arguments"))
                        if envio:
                            llamadas[x.get("id")] = envio
            if r == "toolResult":
                envio = llamadas.pop(m.get("toolCallId"), None)
                if envio and _resultado_ok(m):
                    meter("assistant", envio, ts, "telegram-message")
                continue
            if r not in ("user", "assistant"):
                continue
            txt = _texto_de(c).strip()
            if r == "user" and txt.startswith(AVISOS_INTERNOS):
                en_aviso_interno = True
                continue
            # Los mensajes de sistema/arranque que OpenClaw mete como "user" no
            # son de Pau y ensucian el hilo: fuera.
            if not txt or txt.startswith("<") or txt.startswith("[system"):
                continue
            if r == "user":
                en_aviso_interno = False
            elif en_aviso_interno:
                continue
            # Marcadores internos del harness que no son conversacion.
            if txt.startswith("[assistant turn failed") or txt.startswith("[no content"):
                continue
            if (r == "user" and txt in RUIDO_USER) or \
                    (r == "assistant" and txt in RUIDO_ASSISTANT):
                continue
            meter(r, txt, ts)
    except Exception:
        return []
    return msgs


def historial(n=40):
    """Ultimos n mensajes de la conversacion `main`, en orden cronologico,
    con TODO lo que Jarvis le ha dicho a Pau por Telegram (ver arriba), y SIN
    cortes cuando OpenClaw estrena sesion (historico propio, 8/10/2026)."""
    f = fichero_de_sesion()
    actuales = mensajes_de_sesion(f) if f else []
    if actuales:
        _hilo_guardar(actuales)
    primero = actuales[0]["ts"] if actuales else ""
    msgs = _hilo_anteriores(primero, n) + actuales
    msgs = msgs[-n:]
    desde = msgs[0]["ts"] if msgs else ""
    extra = _espejo(desde) + _envios_otras_sesiones(desde, f)
    if extra:
        _hilo_guardar(extra)
        claves = {_clave_msg(m) for m in msgs}
        extra = [e for e in extra if _clave_msg(e) not in claves]
        msgs = sorted(msgs + extra, key=lambda x: x.get("ts") or "")[-n:]
    return msgs


def importar_sesion_al_hilo(ruta):
    """Para sembrar el historico con sesiones `main` anteriores."""
    ms = mensajes_de_sesion(ruta)
    _hilo_guardar(ms)
    return len(ms)



# ---------------- despliegue unico a los Windows (8/10/2026) ----------------
DESPLIEGUE = f"{BASE}/state/despliegue"
EQUIPOS_DESPLIEGUE = ("hp", "asus", "pc")


def despliegue_get(h):
    from urllib.parse import urlparse, parse_qs
    u = urlparse(h.path)
    q = parse_qs(u.query)
    eq = (q.get("equipo") or [""])[0].lower()
    if eq not in EQUIPOS_DESPLIEGUE:
        return h._json(400, {"error": "equipo"})
    if u.path == "/despliegue/manifiesto":
        man = _leer_json(f"{DESPLIEGUE}/publicado/{eq}.json")
        if not man:
            return h._json(404, {"error": "nada publicado"})
        return h._json(200, man)
    if u.path == "/despliegue/fichero":
        ruta = (q.get("ruta") or [""])[0]
        partes = ruta.replace("\\", "/").split("/")
        if not ruta or ".." in partes or ruta.startswith("/"):
            return h._json(400, {"error": "ruta"})
        base = os.path.realpath(f"{DESPLIEGUE}/publicado/{eq}")
        f = os.path.realpath(os.path.join(base, *partes))
        if not f.startswith(base + "/") or not os.path.isfile(f):
            return h._json(404, {"error": "no existe"})
        datos = open(f, "rb").read()
        h.send_response(200)
        h.send_header("Content-Type", "application/octet-stream")
        h.send_header("Content-Length", str(len(datos)))
        h.end_headers()
        h.wfile.write(datos)
        return
    return h._json(404, {"error": "no existe"})


def despliegue_estado(datos):
    eq = str(datos.get("equipo") or "").lower()
    if eq not in EQUIPOS_DESPLIEGUE:
        return {"ok": False, "error": "equipo"}
    datos["recibido"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    os.makedirs(f"{DESPLIEGUE}/estado", exist_ok=True)
    tmp = f"{DESPLIEGUE}/estado/{eq}.json.tmp"
    with open(tmp, "w") as f:
        json.dump(datos, f, ensure_ascii=False, indent=1)
    os.replace(tmp, f"{DESPLIEGUE}/estado/{eq}.json")
    return {"ok": True}

# ---------------- adjuntos que Jarvis manda al chat ----------------
# 10/09/2026 - Pau: "no veo los documentos que me adjunta". El agente escribia
# "MEDIA:/home/usuario/....pdf" en su respuesta -el marcador que OpenClaw
# convierte en adjunto de verdad en Telegram-, pero el chat de la bolita recibe
# la respuesta como TEXTO PLANO y ahi no hay nadie que interprete el marcador.
# Y aunque lo interpretara, esa ruta es del SERVIDOR: desde Windows no existe.
# Con esto el hub sirve el fichero (igual que ya servia /screen y /app.apk) y el
# HUD puede bajarlo y abrirlo. El fichero se pide por su ruta, asi que hay que
# ser estrictos: solo bajo las raices de casa, nada de rutas sensibles y solo
# extensiones de documento.
RAICES_MEDIA = (os.path.expanduser("~"), "/tmp", os.environ.get("JARVIS_MEDIA_EXTRA", "/mnt/datos"))
# Partes de la ruta que NO se sirven ni con token: son las llaves de la casa.
VETADO_MEDIA = ("/.ssh/", "/.gnupg/", "/.aws/", "/.config/gcloud/", "/.openclaw/auth",
                "/secrets", "/claves", "/credenciales", "/.git/", "/.password")
EXT_MEDIA = {".pdf", ".txt", ".md", ".csv", ".json", ".log", ".xml", ".html",
             ".docx", ".doc", ".odt", ".xlsx", ".xls", ".ods", ".pptx", ".zip",
             ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".mp3", ".ogg",
             ".wav", ".m4a", ".mp4", ".webm", ".ics", ".epub"}
TIPOS_MEDIA = {".pdf": "application/pdf", ".png": "image/png", ".jpg": "image/jpeg",
               ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp",
               ".svg": "image/svg+xml", ".txt": "text/plain; charset=utf-8",
               ".md": "text/plain; charset=utf-8", ".csv": "text/csv",
               ".json": "application/json", ".zip": "application/zip",
               ".mp3": "audio/mpeg", ".ogg": "audio/ogg", ".wav": "audio/wav",
               ".mp4": "video/mp4", ".webm": "video/webm"}
TOPE_MEDIA = 80 * 1024 * 1024      # 80 MB: un CV son 200 KB, un video no va por aqui


MEDIA_STORE = os.path.expanduser("~/.openclaw/workspace/media/inbound")


def resolver_media_uri(ruta):
    """media://inbound/<id> -> el fichero de verdad en el almacen de OpenClaw.
    Es como se refiere el agente a lo que ha ENTRADO por el chat (una foto que
    mando Pau por Telegram, un audio); si nos lo devuelve, hay que saber leerlo."""
    ident = ruta.split("/")[-1].strip()
    if not ident or "/" in ident or "\\" in ident or ".." in ident:
        return None
    import glob
    for patron in (f"{MEDIA_STORE}/{ident}*", f"{MEDIA_STORE}/*/{ident}*"):
        hallados = sorted(glob.glob(patron))
        if hallados:
            return hallados[0]
    return None


# ---------------- enlaces firmados para /media ----------------
# 13/09/2026 - Pau: "los adjuntos tienen que verse". Para que una imagen salga
# DENTRO del aviso del movil (y no como "hay un fichero, abrelo tu"), quien la
# pinta -la app de avisos- tiene que poder bajarsela el solo, y no lleva la
# cabecera Authorization de Jarvis. Subirla a un servidor publico no es opcion:
# una captura de la pantalla de Pau es suya y no sale de su casa.
#
# La salida es un enlace de un solo uso practico: lleva la ruta, una caducidad y
# una FIRMA hecha con el mismo token del hub. Sin el token no se puede fabricar,
# caduca solo, y no abre nada mas que ese fichero. Las mismas reglas de
# media_valida() siguen aplicandose despues: esto es un permiso de paso, no una
# llave maestra.
CADUCIDAD_FIRMA = 6 * 3600      # 6 h: de sobra para que le llegue el aviso


def firma_media(ruta, exp):
    return hmac.new(TOKEN.encode(), f"{ruta}|{exp}".encode(),
                    hashlib.sha256).hexdigest()[:32]


def firma_valida(ruta, exp, firma):
    try:
        exp = int(exp)
    except (TypeError, ValueError):
        return False
    if not TOKEN or exp < time.time():
        return False
    return hmac.compare_digest(firma or "", firma_media(ruta, exp))


def media_valida(ruta):
    """(ruta_real, error). Devuelve la ruta solo si es un documento servible."""
    if not ruta:
        return None, "sin ruta"
    if ruta.strip().lower().startswith("media://"):
        ruta = resolver_media_uri(ruta.strip())
        if not ruta:
            return None, "no existe"
    try:
        real = os.path.realpath(os.path.expanduser(ruta.strip()))
    except Exception:
        return None, "ruta ilegible"
    if not any(real == r or real.startswith(r + "/") for r in RAICES_MEDIA):
        return None, "fuera de sitio"
    minus = real.lower()
    if any(v in minus for v in VETADO_MEDIA):
        return None, "ruta reservada"
    if os.path.splitext(minus)[1] not in EXT_MEDIA:
        return None, "tipo no servible"
    if not os.path.isfile(real):
        return None, "no existe"
    if os.path.getsize(real) > TOPE_MEDIA:
        return None, "demasiado grande"
    return real, ""


# ---------------- version OTA ----------------
def version_actual():
    try:
        return json.load(open(f"{APKDIR}/version.json"))
    except Exception:
        return {"versionCode": 0, "versionName": "0", "url": "/app.apk"}

# ---------------- HTTP ----------------
class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *a): pass

    def _auth(self):
        # localhost puede saltarse el token (lo usa movil-app-ctl.sh)
        if self.client_address[0] in ("127.0.0.1", "::1"):
            return True
        cab = self.headers.get("Authorization", "")
        return cab == f"Bearer {TOKEN}" and TOKEN != ""

    def _json(self, code, obj):
        cuerpo = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(cuerpo)))
        self.end_headers()
        self.wfile.write(cuerpo)

    def _body(self):
        n = int(self.headers.get("Content-Length", 0) or 0)
        return self.rfile.read(n) if n else b""

    def do_GET(self):
        if self.path == "/health":
            with LOCK:
                conectados = list(CLIENTES.keys())
            return self._json(200, {"ok": True, "moviles": conectados})
        if self.path == "/ws":
            if not self._auth():
                return self._json(401, {"error": "token"})
            device = self.headers.get("X-Device", "movil")
            if ws_handshake(self):
                atender_ws(self, device)
            return
        if self.path == "/panel":
            if not self._auth():
                return self._json(401, {"error": "token"})
            return self._json(200, panel())
        if self.path.startswith("/historial"):
            if not self._auth():
                return self._json(401, {"error": "token"})
            # ?n=<cuantos>. Antes se ignoraba y siempre iban 40: el chat de la
            # bolita se quedaba con media tarde y Pau (7/09/2026) decia "yo no
            # veo mi conversacion". Tope de 200 para no cargar el hilo entero.
            n = 40
            try:
                from urllib.parse import urlparse, parse_qs
                q = parse_qs(urlparse(self.path).query)
                n = max(5, min(200, int((q.get("n") or [40])[0])))
            except (ValueError, TypeError):
                n = 40
            return self._json(200, {"mensajes": historial(n)})
        # DESPLIEGUE UNICO (8/10/2026): C:\Jarvis de HP, ASUS y PC se pone al
        # dia desde aqui (al-dia.pyw). Lo publicado lo deja jarvis-desplegar.sh
        # en state/despliegue/publicado/<equipo>/ + <equipo>.json.
        if self.path.startswith("/despliegue/"):
            if not self._auth():
                return self._json(401, {"error": "token"})
            return despliegue_get(self)
        if self.path == "/devices":
            if not self._auth():
                return self._json(401, {"error": "token"})
            return self._json(200, {"dispositivos": lista_dispositivos()})
        if self.path.startswith("/screen"):
            if not self._auth():
                return self._json(401, {"error": "token"})
            from urllib.parse import urlparse, parse_qs
            q = parse_qs(urlparse(self.path).query)
            device = (q.get("device") or ["movil"])[0]
            png = captura_dispositivo(device)
            if not png:
                return self._json(503, {"error": "sin pantalla"})
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(png)))
            self.end_headers()
            self.wfile.write(png)
            return
        if self.path.startswith("/media"):
            from urllib.parse import urlparse, parse_qs, quote
            q = parse_qs(urlparse(self.path).query)
            ruta = (q.get("ruta") or [""])[0]
            # O la cabecera de siempre, o un enlace firmado (ver firma_media).
            if not self._auth() and not firma_valida(ruta, (q.get("exp") or [0])[0],
                                                     (q.get("firma") or [""])[0]):
                return self._json(401, {"error": "token"})
            real, fallo = media_valida(ruta)
            if not real:
                return self._json(404, {"error": fallo, "ruta": ruta})
            # ?info=1 -> solo la ficha (nombre y tamanio), para pintar la tarjeta
            # del chat sin bajarse 200 KB en cada repintado.
            if (q.get("info") or [""])[0] in ("1", "si", "true"):
                return self._json(200, {"ok": True, "nombre": os.path.basename(real),
                                        "tam": os.path.getsize(real),
                                        "ts": int(os.path.getmtime(real))})
            ext = os.path.splitext(real.lower())[1]
            try:
                datos = open(real, "rb").read()
            except OSError as e:
                return self._json(500, {"error": str(e)})
            self.send_response(200)
            self.send_header("Content-Type", TIPOS_MEDIA.get(ext, "application/octet-stream"))
            self.send_header("Content-Length", str(len(datos)))
            # Las imagenes se sirven "inline": asi la app de avisos del movil las
            # PINTA dentro de la notificacion en vez de ofrecer una descarga, que
            # es justo lo que Pau pedia ("que se vea, no que ponga que hay una").
            es_img = ext in (".png", ".jpg", ".jpeg", ".gif", ".webp")
            self.send_header("Content-Disposition",
                             ("inline" if es_img else "attachment") +
                             "; filename*=UTF-8''" + quote(os.path.basename(real)))
            self.end_headers()
            self.wfile.write(datos)
            log(f"media servido: {real} ({len(datos)} B)")
            return
        if self.path.startswith("/enlace"):
            # Devuelve el enlace firmado de un fichero. Lo pide Jarvis (con
            # token), nunca el que va a mirar la imagen.
            if not self._auth():
                return self._json(401, {"error": "token"})
            from urllib.parse import urlparse, parse_qs, quote
            q = parse_qs(urlparse(self.path).query)
            ruta = (q.get("ruta") or [""])[0]
            real, fallo = media_valida(ruta)
            if not real:
                return self._json(404, {"error": fallo, "ruta": ruta})
            exp = int(time.time()) + CADUCIDAD_FIRMA
            cola = (f"/media?ruta={quote(real)}&exp={exp}"
                    f"&firma={firma_media(real, exp)}")
            return self._json(200, {"ok": True, "ruta": real, "exp": exp, "cola": cola})
        if self.path == "/version":
            if not self._auth():
                return self._json(401, {"error": "token"})
            return self._json(200, version_actual())
        if self.path == "/app.apk":
            if not self._auth():
                return self._json(401, {"error": "token"})
            ruta = f"{APKDIR}/jarvis.apk"
            if not os.path.exists(ruta):
                return self._json(404, {"error": "sin apk"})
            datos = open(ruta, "rb").read()
            self.send_response(200)
            self.send_header("Content-Type", "application/vnd.android.package-archive")
            self.send_header("Content-Length", str(len(datos)))
            self.end_headers()
            self.wfile.write(datos)
            return
        self._json(404, {"error": "no existe"})

    def do_POST(self):
        if not self._auth():
            return self._json(401, {"error": "token"})
        cuerpo = self._body()
        try:
            datos = json.loads(cuerpo.decode("utf-8")) if cuerpo else {}
        except Exception:
            datos = {}
        if self.path == "/cmd":
            cmd = datos.get("cmd", "")
            args = datos.get("args", {})
            device = datos.get("device", "movil")
            timeout = int(datos.get("timeout", 30))
            return self._json(200, enviar_orden(cmd, args, device, timeout))
        if self.path == "/despliegue/estado":
            return self._json(200, despliegue_estado(datos))
        if self.path == "/tap":
            device = datos.get("device", "movil")
            return self._json(200, tocar_dispositivo(device, datos.get("x", 0), datos.get("y", 0)))
        if self.path == "/ingest":
            tipo = datos.get("tipo", "?")
            os.makedirs(STATE, exist_ok=True)
            if tipo == "ubicacion":
                json.dump(datos.get("datos", {}), open(f"{STATE}/ultima-ubicacion.json", "w"))
            with open(f"{STATE}/ingest.log", "a") as f:
                f.write(json.dumps(datos, ensure_ascii=False) + "\n")
            return self._json(200, {"ok": True})
        self._json(404, {"error": "no existe"})

if __name__ == "__main__" and len(__import__("sys").argv) > 2 and __import__("sys").argv[1] == "--importar":
    import sys
    for r in sys.argv[2:]:
        print(r, importar_sesion_al_hilo(r))
    sys.exit(0)

if __name__ == "__main__":
    os.makedirs(STATE, exist_ok=True)
    threading.Thread(target=refrescar_estado_disp, daemon=True).start()
    log(f"hub arrancando en :{PORT}")
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), H)
    print(f"movil-hub escuchando en 0.0.0.0:{PORT}")
    srv.serve_forever()
