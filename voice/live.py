#!/usr/bin/env python3
"""Voz en tiempo real de Jarvis (8/10/2026).

Relevo entre el cliente de voz de Windows (jarvis_live.py) y Gemini Live
(speech-to-speech). El cliente solo manda y recibe audio PCM por WebSocket;
las claves de Google no salen del servidor (mismo principio que bridge.py).

  cliente  --PCM16 16 kHz-->  live.py  --BidiGenerateContent-->  Gemini Live
  cliente  <--PCM16 24 kHz--  live.py  <--audio + transcripciones--

* Turnos: VAD del servidor de Gemini (sensibilidad de fin BAJA y silencio
  JARVIS_LIVE_SILENCIO_MS) -> no corta a media frase y contesta en ~0,5 s.
* Barge-in: si Pau habla encima, Gemini manda `interrupted` y se reenvia al
  cliente, que vacia lo que estaba sonando.
* Acciones: la herramienta `jarvis(encargo)` llama al puente de siempre
  (127.0.0.1:18830/ask, sesion `main`) = el agente OpenClaw con todas sus
  capacidades. Si tarda mas de JARVIS_LIVE_ESPERA_HERRAMIENTA s, se contesta
  "sigue en marcha" y el resultado se le cuenta en cuanto llega (o, si la
  conversacion ya se cerro, queda en Telegram por el espejo del puente y se le
  dice al volver a hablar).

Protocolo con el cliente (ws://HOST:18831/live):
  1.er mensaje (texto): {"tipo":"hola","token":..,"equipo":..}
  binario cliente->servidor: PCM16 mono 16 kHz
  binario servidor->cliente: PCM16 mono 24 kHz
  texto servidor->cliente: {"tipo": listo|oido|dicho|interrumpido|turno_fin|
                            herramienta|herramienta_fin|colgar|error, ...}
  texto cliente->servidor: {"tipo":"fin"} | {"tipo":"texto","texto":..}
"""
import asyncio, base64, json, os, random, re, sys, time
import aiohttp
from aiohttp import web

BASE = os.environ.get("JC_HOME", os.path.expanduser("~/jarvis-control"))
PORT = int(os.environ.get("JARVIS_LIVE_PORT", "18831"))
POOL = os.path.expanduser("~/.openclaw/workspace/gemini_keys.json")
MODELO = os.environ.get("JARVIS_LIVE_MODELO", "gemini-3.8-live")
if len(sys.argv) > 1 and sys.argv[1].startswith("gemini"):
    MODELO = sys.argv[1]
MODELOS_RESERVA = [m for m in os.environ.get(
    "JARVIS_LIVE_RESERVA", "gemini-3.1-flash-live-preview").split(",") if m]
VOZ = os.environ.get("JARVIS_LIVE_VOZ", "Charon")
SILENCIO_MS = int(os.environ.get("JARVIS_LIVE_SILENCIO_MS", "800"))
PENSAR = os.environ.get("JARVIS_LIVE_PENSAR", "").strip()   # p.ej. "minimal"
ESPERA_FRAGMENTO = float(os.environ.get("JARVIS_LIVE_ESPERA_FRAGMENTO", "1.0"))
ESPERA_HERRAMIENTA = float(os.environ.get("JARVIS_LIVE_ESPERA_HERRAMIENTA", "0.4"))
PUENTE = os.environ.get("JARVIS_LIVE_PUENTE", "http://127.0.0.1:18830")
SESION_AGENTE = os.environ.get("JARVIS_LIVE_SESION", "main")
URL = ("wss://generativelanguage.googleapis.com/ws/google.ai.generativelanguage."
       "v1beta.GenerativeService.BidiGenerateContent?key=")
LOG_VOZ = f"{BASE}/logs/voz"
LOG_LIVE = f"{BASE}/logs/voz-live.log"
PENDIENTES = f"{BASE}/state/voz-live-pendientes.json"

TOKEN = open(f"{BASE}/state/voice-token").read().strip()

# claves castigadas en memoria: clave -> hasta cuando
_CASTIGO = {}
_BUENA = {"k": None}


def log(msg):
    linea = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}"
    print(linea, flush=True)
    try:
        with open(LOG_LIVE, "a", encoding="utf-8") as f:
            f.write(linea + "\n")
    except OSError:
        pass


def registrar(oido, respuesta, via="live"):
    """Mismo formato que bridge.registrar: logs/voz/AAAA-MM-DD.log."""
    try:
        os.makedirs(LOG_VOZ, exist_ok=True)
        with open(f"{LOG_VOZ}/{time.strftime('%Y-%m-%d')}.log", "a", encoding="utf-8") as f:
            f.write(f"[{time.strftime('%H:%M:%S')}] ({via})\n"
                    f"  PAU   : {oido}\n  JARVIS: {respuesta}\n")
    except OSError:
        pass


def claves():
    d = json.load(open(POOL))
    ks = d["keys"] if isinstance(d, dict) else d
    ahora = time.time()
    vivas = [k for k in ks if _CASTIGO.get(k, 0) < ahora]
    random.shuffle(vivas)
    if _BUENA["k"] in vivas:
        vivas.remove(_BUENA["k"]); vivas.insert(0, _BUENA["k"])
    return vivas


def leer(ruta, tope):
    try:
        return open(ruta, encoding="utf-8").read()[:tope]
    except OSError:
        return ""


def contexto_reciente():
    """Las ultimas lineas de lo hablado hoy, para no empezar de cero."""
    t = leer(f"{LOG_VOZ}/{time.strftime('%Y-%m-%d')}.log", 10**7)
    bloques = re.split(r"(?m)^(?=\[\d\d:\d\d:\d\d\])", t)
    t = "".join(b for b in bloques if "(descartado" not in b and "PRUEBA" not in b)
    return t[-1500:]


DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]


def instrucciones(equipo):
    alma = leer(f"{os.path.expanduser('~')}/.openclaw/workspace/SOUL.md", 2700)
    usuario = leer(f"{os.path.expanduser('~')}/.openclaw/workspace/USER.md", 900)
    ahora = time.localtime()
    return f"""Eres JARVIS, el asistente personal de Pau, y esto es una CONVERSACIÓN POR VOZ en tiempo real, natural y fluida.
Ahora es {DIAS[ahora.tm_wday]} {time.strftime('%d/%m/%Y %H:%M', ahora)} (Europa/Madrid). Pau te habla desde el equipo: {equipo}.

IDIOMA (MUY IMPORTANTE)
- Pau te habla SIEMPRE en ESPAÑOL de España (a veces alguna palabra en catalán). ENTIÉNDELE en español y RESPONDE SIEMPRE en
  español de España, con voz tranquila y cálida. Le llamas "Señor".
- NUNCA cambies a otro idioma ni respondas en inglés, alemán, francés o portugués, aunque un trozo suene ambiguo. Si no entiendes
  bien algo, pídele que lo repita en una frase corta, en español. Jamás contestes en otro idioma.

CÓMO HABLAS (como ChatGPT por voz)
- Conversación continua: Pau no tiene que repetir "Jarvis"; seguid hablando con naturalidad.
- Frases cortas, como charlando. Una o dos frases salvo que te pida detalle. Nada de listas ni markdown.
- Responde TÚ MISMO, al instante, a la charla normal: saludos, preguntas de cultura general, opiniones, explicaciones, cuentas
  sencillas, redactar o resumir algo que ya está en la conversación. Eso NO pasa por ninguna herramienta.
- No rellenes: no sueltes datos curiosos ni preguntes "¿algo más?" en cada turno. Si te interrumpe, calla y atiende lo nuevo.

CUÁNDO USAR LA HERRAMIENTA `jarvis` (solo acciones o datos privados/en vivo)
- Úsala SOLO cuando haga falta ACTUAR o mirar algo que tú no puedes saber: abrir/controlar sus programas u ordenadores (HP, ASUS,
  PC), su agenda, su correo, WhatsApp/Telegram, sus ficheros, sus servidores, su trabajo, o un dato EN VIVO que de verdad haya que
  consultar (el tiempo de hoy, una web). Para la charla normal NO la uses: contesta tú.
- Antes de llamarla, di un acuse muy corto ("Ahora mismo lo miro, Señor.", "Abriéndolo."). Si responde "en marcha", sigue la
  charla; cuando llegue el aviso del sistema con el resultado, cuéntaselo breve. No inventes resultados ni que algo está hecho.

TERMINAR
- Llama a `colgar` SOLO si Pau se despide CLARAMENTE en español ("gracias, eso es todo", "hasta luego", "adiós", "nada más",
  "déjalo", "a dormir"). Si no entiendes una palabra suelta o suena raro, NO cuelgues: pregúntale.

PERSONALIDAD (extracto de su configuración):
{alma}

SOBRE PAU:
{usuario}

LO ÚLTIMO HABLADO HOY POR VOZ (solo para continuidad; los datos de aquí pueden estar caducados: para datos actuales vuelve a usar `jarvis`):
{contexto_reciente()}
"""


HERRAMIENTAS = [{"functionDeclarations": [
    {"name": "jarvis",
     "description": ("Encarga algo al agente Jarvis, que tiene todas las herramientas reales: "
                     "agenda, correo, internet, navegador, ficheros, los ordenadores de Pau (HP, ASUS, PC), "
                     "Telegram, WhatsApp, memoria. Devuelve su respuesta en texto."),
     "parameters": {"type": "OBJECT", "properties": {
         "encargo": {"type": "STRING",
                     "description": "Lo que hay que hacer o averiguar, en español, con el contexto necesario."}},
         "required": ["encargo"]}},
    {"name": "colgar",
     "description": "Termina la conversación por voz cuando Pau se despide o dice que ya está.",
     "parameters": {"type": "OBJECT", "properties": {}}},
]}]


def setup_msg(modelo, equipo, handle=None, vad_cliente=False):
    s = {"model": "models/" + modelo,
         "generationConfig": {
             "responseModalities": ["AUDIO"],
             **({"thinkingConfig": {"thinkingLevel": PENSAR}} if PENSAR else {}),
             "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": VOZ}},
                              "languageCode": "es-ES"}},
         "systemInstruction": {"parts": [{"text": instrucciones(equipo)}]},
         "tools": HERRAMIENTAS,
         # vad_cliente: el turno lo decide el cliente (Silero + smart-turn:
         # espera si la frase suena a inacabada) con activityStart/End.
         "realtimeInputConfig": ({"automaticActivityDetection": {"disabled": True}}
                                 if vad_cliente else
                                 {"automaticActivityDetection": {
             "startOfSpeechSensitivity": "START_SENSITIVITY_LOW",
             "endOfSpeechSensitivity": "END_SENSITIVITY_LOW",
             "prefixPaddingMs": 300,
             "silenceDurationMs": SILENCIO_MS}}),
         "inputAudioTranscription": {},
         "outputAudioTranscription": {},
         "contextWindowCompression": {"slidingWindow": {}},
         "sessionResumption": {"handle": handle} if handle else {}}
    return {"setup": s}


async def abrir_gemini(http, equipo, handle=None, vad_cliente=False):
    """Conecta con la primera clave/modelo que acepte. Devuelve (ws, modelo)."""
    ultimo = "sin claves"
    for modelo in [MODELO] + MODELOS_RESERVA:
        for k in claves()[:12]:
            try:
                ws = await http.ws_connect(URL + k, max_msg_size=0, timeout=10, heartbeat=20)
                await ws.send_str(json.dumps(setup_msg(modelo, equipo, handle, vad_cliente)))
                m = await ws.receive(timeout=10)
                if m.type in (aiohttp.WSMsgType.TEXT, aiohttp.WSMsgType.BINARY) and "setupComplete" in str(m.data):
                    _BUENA["k"] = k
                    return ws, modelo
                motivo = str(getattr(ws, "close_code", "")) + " " + str(m.extra or m.data)[:160]
                await ws.close()
            except Exception as e:
                motivo = f"{type(e).__name__}: {e}"[:160]
            motivo = motivo.replace(k, "***")
            ultimo = motivo
            if "suspended" in motivo or "API key not valid" in motivo or "PERMISSION" in motivo.upper():
                _CASTIGO[k] = time.time() + 6 * 3600
            elif "language code" in motivo or "not found" in motivo.lower():
                break                       # el modelo no vale: siguiente modelo
            else:
                _CASTIGO[k] = time.time() + 90
            log(f"clave ...{k[-4:]} / {modelo} rechazada: {motivo}")
    raise RuntimeError(f"Gemini Live no disponible ({ultimo})")


async def preguntar_a_jarvis(http, encargo, equipo):
    """Turno del agente OpenClaw por el puente de siempre (cola y cerrojos incluidos)."""
    t0 = time.time()
    async with http.post(PUENTE + "/ask",
                         json={"text": encargo, "equipo": equipo,
                               "session": "prueba-voz-live" if equipo == "PRUEBA" else SESION_AGENTE},
                         headers={"X-Jarvis-Token": TOKEN, "X-Jarvis-Equipo": equipo},
                         timeout=aiohttp.ClientTimeout(total=1500)) as r:
        d = await r.json(content_type=None)
    resp = (d.get("reply") or "").strip() or "No he obtenido respuesta del agente."
    log(f"[{equipo}] jarvis({encargo[:80]!r}) -> {time.time()-t0:.1f}s {resp[:100]!r}")
    return resp


def guardar_pendiente(equipo, texto):
    try:
        d = json.load(open(PENDIENTES))
    except Exception:
        d = {}
    d.setdefault(equipo, []).append({"t": time.time(), "texto": texto[:1500]})
    d[equipo] = d[equipo][-5:]
    tmp = PENDIENTES + ".tmp"
    json.dump(d, open(tmp, "w"), ensure_ascii=False)
    os.replace(tmp, PENDIENTES)


def sacar_pendientes(equipo):
    try:
        d = json.load(open(PENDIENTES))
    except Exception:
        return []
    lista = [p for p in d.pop(equipo, []) if time.time() - p["t"] < 6 * 3600]
    json.dump(d, open(PENDIENTES, "w"), ensure_ascii=False)
    return lista


async def sesion(request):
    cli = web.WebSocketResponse(heartbeat=20, max_msg_size=0)
    await cli.prepare(request)
    try:
        hola = json.loads((await cli.receive(timeout=10)).data)
    except Exception:
        await cli.close(); return cli
    if hola.get("token") != TOKEN:
        await cli.send_json({"tipo": "error", "texto": "token"}); await cli.close(); return cli
    equipo = (hola.get("equipo") or "PC")[:20]
    vad_cliente = hola.get("vad") == "cliente"
    t_con = time.time()
    estado = {"handle": None, "ws": None, "vivo": True, "oido": "", "dicho": "",
              "tareas": set(), "ult_voz": 0.0, "ult_audio": 0.0,
              "t_voz_inicio": 0.0, "t_voz_fin": 0.0, "cancelados": set(),
              "colgar": False}
    http = aiohttp.ClientSession()
    try:
        ws, modelo = await abrir_gemini(http, equipo, vad_cliente=vad_cliente)
    except Exception as e:
        log(f"[{equipo}] no se pudo abrir Gemini Live: {e}")
        await cli.send_json({"tipo": "error", "texto": str(e)[:200]})
        await cli.close(); await http.close(); return cli
    estado["ws"] = ws
    log(f"[{equipo}] sesion abierta ({modelo}, turnos por {'cliente' if vad_cliente else 'servidor'}) en {time.time()-t_con:.2f}s")
    await cli.send_json({"tipo": "listo", "modelo": modelo})

    # Resultados que llegaron con la conversacion ya cerrada
    pend = sacar_pendientes(equipo)
    if pend:
        txt = " / ".join(p["texto"] for p in pend)
        await ws.send_str(json.dumps({"clientContent": {"turns": [{"role": "user", "parts": [{"text":
            f"[Aviso del sistema, no lo ha dicho Pau] Resultado que llegó cuando ya no estabais hablando: {txt}. "
            "Cuéntaselo brevemente ahora y luego atiende lo que diga."}]}], "turnComplete": True}}))

    async def herramienta(fc):
        nombre, args, fid = fc.get("name"), fc.get("args") or {}, fc.get("id")
        if nombre == "colgar":
            estado["colgar"] = True
            await estado["ws"].send_str(json.dumps({"toolResponse": {"functionResponses": [
                {"id": fid, "name": nombre, "response": {"ok": True}}]}}))
            return
        encargo = (args.get("encargo") or "").strip()
        # GUARDA DE FRAGMENTOS: si Pau hace una pausa a media frase el modelo
        # puede lanzar el encargo con media orden. Se espera un poco: si Pau
        # sigue hablando, no se lanza nada (el modelo recibira la frase entera).
        t_llamada = time.time()
        await asyncio.sleep(ESPERA_FRAGMENTO)
        if estado["t_voz_inicio"] > t_llamada or fid in estado["cancelados"]:
            log(f"[{equipo}] encargo descartado (Pau siguio hablando): {encargo[:80]!r}")
            try:
                await estado["ws"].send_str(json.dumps({"toolResponse": {"functionResponses": [
                    {"id": fid, "name": nombre, "response": {
                        "estado": "no lanzado: Pau siguió hablando; espera a que termine la frase"}}]}}))
            except Exception:
                pass
            return
        await cli.send_json({"tipo": "herramienta", "texto": encargo[:200]})
        # Acuse INMEDIATO: el modelo (llamada bloqueante) se queda mudo hasta
        # recibir la respuesta de la herramienta, y el agente tarda 8-60 s. Se
        # le contesta enseguida "en marcha" (asi dice "ahora lo miro" en ~0,5 s)
        # y el resultado de verdad se le pasa cuando llega, en cuanto la charla
        # este en calma (no pisar a Pau).
        tarea = asyncio.create_task(preguntar_a_jarvis(http, encargo, equipo))
        try:
            resp = await asyncio.wait_for(asyncio.shield(tarea), ESPERA_HERRAMIENTA)
            respuesta, tarde = {"resultado": resp[:4000]}, False
        except asyncio.TimeoutError:
            respuesta, tarde = {"estado": "en marcha",
                                "nota": "El agente está trabajando en ello. Di solo un acuse muy corto; "
                                        "el resultado te llegará después como aviso del sistema."}, True
        except Exception as e:
            respuesta, tarde = {"error": f"{type(e).__name__}: {e}"[:200]}, False
        try:
            await estado["ws"].send_str(json.dumps({"toolResponse": {"functionResponses": [
                {"id": fid, "name": nombre, "response": respuesta}]}}))
        except Exception:
            pass
        if not tarde:
            await cli.send_json({"tipo": "herramienta_fin"})
            return
        try:
            resp = await tarea
        except Exception as e:
            resp = f"El encargo falló: {type(e).__name__}: {e}"[:300]
        await cli.send_json({"tipo": "herramienta_fin"})
        # esperar a que la charla este en calma (max 20 s)
        for _ in range(100):
            if not estado["vivo"]:
                break
            if (time.time() - estado["ult_voz"] > 1.2 and time.time() - estado["ult_audio"] > 0.8):
                break
            await asyncio.sleep(0.2)
        if estado["vivo"]:
            try:
                await estado["ws"].send_str(json.dumps({"clientContent": {"turns": [{"role": "user", "parts": [{"text":
                    f"[Aviso del sistema, no lo ha dicho Pau] Resultado del agente para «{encargo[:200]}»: "
                    f"{resp[:3500]}\nCuéntaselo ahora, breve y natural."}]}], "turnComplete": True}}))
                return
            except Exception as e:
                log(f"[{equipo}] no pude entregar el resultado: {e}")
        guardar_pendiente(equipo, f"«{encargo[:150]}»: {resp[:1200]}")

    async def de_gemini():
        while estado["vivo"]:
            ws = estado["ws"]
            m = await ws.receive()
            if m.type not in (aiohttp.WSMsgType.TEXT, aiohttp.WSMsgType.BINARY):
                motivo = f"{m.type} {ws.close_code} {m.extra or ''}"[:200]
                if not estado["vivo"]:
                    return
                log(f"[{equipo}] Gemini cerro ({motivo}); reconecto con handle={bool(estado['handle'])}")
                try:
                    estado["ws"], _ = await abrir_gemini(http, equipo, estado["handle"], vad_cliente)
                except Exception as e:
                    await cli.send_json({"tipo": "error", "texto": f"reconexion: {e}"[:200]})
                    estado["vivo"] = False
                    return
                continue
            j = json.loads(m.data)
            if "sessionResumptionUpdate" in j:
                u = j["sessionResumptionUpdate"]
                if u.get("resumable") and u.get("newHandle"):
                    estado["handle"] = u["newHandle"]
            if "goAway" in j:
                log(f"[{equipo}] goAway {j['goAway']}")
            if "toolCallCancellation" in j:
                estado["cancelados"].update(j["toolCallCancellation"].get("ids", []))
            if "toolCall" in j:
                for fc in j["toolCall"].get("functionCalls", []):
                    t = asyncio.create_task(herramienta(fc))
                    estado["tareas"].add(t); t.add_done_callback(estado["tareas"].discard)
            sc = j.get("serverContent") or {}
            if "inputTranscription" in sc:
                tx = sc["inputTranscription"].get("text", "")
                if tx:
                    estado["ult_voz"] = time.time()
                    estado["oido"] += tx
                    await cli.send_json({"tipo": "oido", "texto": estado["oido"][-300:]})
            if "outputTranscription" in sc:
                tx = sc["outputTranscription"].get("text", "")
                if tx:
                    estado["dicho"] += tx
                    await cli.send_json({"tipo": "dicho", "texto": estado["dicho"][-300:]})
            for p in (sc.get("modelTurn") or {}).get("parts", []):
                d = (p.get("inlineData") or {}).get("data")
                if d:
                    if estado["t_voz_fin"]:
                        log(f"[{equipo}] modelo: primer audio {time.time()-estado['t_voz_fin']:.2f}s tras voz_fin")
                        estado["t_voz_fin"] = 0.0
                    estado["ult_audio"] = time.time()
                    await cli.send_bytes(base64.b64decode(d))
            if sc.get("interrupted"):
                await cli.send_json({"tipo": "interrumpido"})
                if estado["dicho"]:
                    estado["dicho"] += " [interrumpido]"
            if sc.get("turnComplete"):
                if estado["oido"] or estado["dicho"]:
                    registrar(estado["oido"].strip() or "(…)", estado["dicho"].strip(), f"live-{equipo}")
                estado["oido"] = ""; estado["dicho"] = ""
                await cli.send_json({"tipo": "turno_fin"})
                if estado["colgar"]:
                    await cli.send_json({"tipo": "colgar"})
                    estado["colgar"] = False

    async def de_cliente():
        async for m in cli:
            if m.type == aiohttp.WSMsgType.BINARY:
                try:
                    await estado["ws"].send_str(json.dumps({"realtimeInput": {"audio": {
                        "data": base64.b64encode(m.data).decode(),
                        "mimeType": "audio/pcm;rate=16000"}}}))
                except Exception:
                    pass                      # reconectando: se pierde un bloque
            elif m.type == aiohttp.WSMsgType.TEXT:
                j = json.loads(m.data)
                if j.get("tipo") == "fin":
                    break
                if j.get("tipo") == "texto" and j.get("texto"):
                    await estado["ws"].send_str(json.dumps({"clientContent": {"turns": [
                        {"role": "user", "parts": [{"text": j["texto"]}]}], "turnComplete": True}}))
                if j.get("tipo") == "voz_inicio":
                    estado["t_voz_inicio"] = time.time()
                    await estado["ws"].send_str(json.dumps({"realtimeInput": {"activityStart": {}}}))
                if j.get("tipo") == "voz_fin":
                    estado["t_voz_fin"] = time.time()
                    await estado["ws"].send_str(json.dumps({"realtimeInput": {"activityEnd": {}}}))
                if j.get("tipo") == "fin_audio":
                    await estado["ws"].send_str(json.dumps({"realtimeInput": {"audioStreamEnd": True}}))
            else:
                break

    g = asyncio.create_task(de_gemini())
    c = asyncio.create_task(de_cliente())
    try:
        await asyncio.wait({g, c}, return_when=asyncio.FIRST_COMPLETED)
    finally:
        estado["vivo"] = False
        for t in (g, c):
            t.cancel()
        try:
            await estado["ws"].close()
        except Exception:
            pass
        if estado["oido"] or estado["dicho"]:
            registrar(estado["oido"].strip() or "(…)", estado["dicho"].strip(), f"live-{equipo}")
        log(f"[{equipo}] sesion cerrada tras {time.time()-t_con:.0f}s")
        await cli.close()
        # las herramientas en marcha siguen solas (guardan pendiente si hace falta)
        async def cerrar_http():
            while estado["tareas"]:
                await asyncio.sleep(2)
            await http.close()
        asyncio.create_task(cerrar_http())
    return cli


async def salud(request):
    return web.json_response({"ok": True, "modelo": MODELO, "voz": VOZ,
                              "silencio_ms": SILENCIO_MS})


def main():
    app = web.Application()
    app.router.add_get("/live", sesion)
    app.router.add_get("/health", salud)
    log(f"voz en tiempo real en 0.0.0.0:{PORT} (modelo {MODELO}, voz {VOZ})")
    web.run_app(app, host="0.0.0.0", port=PORT, print=None, access_log=None)


if __name__ == "__main__":
    main()
