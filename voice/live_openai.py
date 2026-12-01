#!/usr/bin/env python3
"""Voz de Jarvis en tiempo real por GPT-Live (OAuth de ChatGPT) — 13/10/2026.

Bridge entre el cliente de voz de Windows (jarvis_live.py) y OpenClaw Talk
(realtime, transport gateway-relay, brain agent-consult) con el modelo
gpt-live-1-codex por la sesión OAuth de ChatGPT de Pau. El agente Jarvis es la
HERRAMIENTA (lo gestiona el propio gateway con brain=agent-consult): la charla
la lleva GPT-Live directo y las ACCIONES/datos los hace Jarvis.

  cliente  --PCM16 16 kHz-->  live_openai.py  --appendAudio 24 kHz-->  gateway -> GPT-Live
  cliente  <--PCM16 24 kHz--  live_openai.py  <--talk.event audio----  gateway <- GPT-Live

RESERVA: si no se puede abrir la sesión GPT-Live (OAuth/gateway caído), el
bridge PROXYea de forma transparente al relevo Gemini de siempre (live.py :18831),
con el MISMO protocolo, así el cliente no se entera y la voz no se cae.

Protocolo con el cliente (ws://HOST:18832/live) = EXACTO el de live.py:
  1.er msg (texto): {"tipo":"hola","token":..,"equipo":..,"vad":"cliente"}
  binario cliente->servidor: PCM16 mono 16 kHz
  binario servidor->cliente: PCM16 mono 24 kHz
  texto servidor->cliente: {"tipo": listo|oido|dicho|interrumpido|turno_fin|colgar|error, ...}
  texto cliente->servidor: {"tipo": fin|texto|voz_inicio|voz_fin|fin_audio}
"""
import asyncio, base64, json, os, sys, time, uuid, array, wave, glob
import aiohttp
from aiohttp import web

BASE = os.environ.get("JC_HOME", os.path.expanduser("~/jarvis-control"))
PORT = int(os.environ.get("JARVIS_LIVE_OPENAI_PORT", "18832"))
GATEWAY = os.environ.get("JARVIS_GATEWAY_WS", "ws://127.0.0.1:18789/control")
GEMINI_FALLBACK = os.environ.get("JARVIS_LIVE_GEMINI", "ws://127.0.0.1:18831/live")
PROVIDER = os.environ.get("JARVIS_OA_PROVIDER", "openai")
MODELO = os.environ.get("JARVIS_OA_MODELO", "gpt-live-1-codex")
VOZ = os.environ.get("JARVIS_OA_VOZ", "marin")
LOG_LIVE = f"{BASE}/logs/voz-openai.log"
LOG_VOZ = f"{BASE}/logs/voz"

# Tope de duración de UNA respuesta de GPT-Live: si el audio de salida sigue
# llegando sin parar más de MAX_RESP_S (respuesta runaway/infinita o bucle de
# realimentación), se CANCELA la salida (cancelOutput) y se vuelve a reposo. Evita
# que la voz se quede «hablando sola» en bucle. Override con JARVIS_OA_MAX_RESP_S.
MAX_RESP_S = float(os.environ.get("JARVIS_OA_MAX_RESP_S", "30"))

# Instrucciones de la sesión realtime (se APPENDean a las de base de OpenClaw y a
# talk.realtime.instructions). Fuerzan ESPAÑOL DE ESPAÑA en TODO —incluido el acuse
# al delegar una acción— y PROHÍBEN mezclar idiomas en una frase (el filler «I'll
# check that request» se colaba en inglés). Override vía env JARVIS_OA_INSTRUCCIONES.
INSTRUCCIONES = os.environ.get("JARVIS_OA_INSTRUCCIONES") or (
    "HABLA Y RESPONDE SIEMPRE EN ESPAÑOL DE ESPAÑA DESDE LA PRIMERA PALABRA, incluido el "
    "saludo y CUALQUIER acuse; JAMÁS en inglés ni con acento inglés/británico. Eres JARVIS, "
    "el asistente personal de Pau, y hablas por VOZ en tiempo real. IDIOMA Y ACENTO (CRÍTICO E "
    "INNEGOCIABLE): eres ESPAÑOL, de España; hablas y entiendes SIEMPRE en español de España "
    "(castellano) con acento español neutro de España, como un hablante NATIVO. JAMÁS hables con "
    "acento inglés/británico/latinoamericano; JAMÁS pronuncies como angloparlante; JAMÁS cambies "
    "de idioma aunque una palabra suene ambigua o sea un nombre extranjero. PROHIBIDO MEZCLAR "
    "IDIOMAS DENTRO DE UNA FRASE: nunca metas palabras ni expresiones en inglés (NADA de «I'll "
    "check that», «one moment», «let me check», «on it», «working on it»); si te sale una, "
    "sustitúyela por su equivalente en español ANTES de hablar. Pronuncia TODO como en España "
    "(c/z, ll, j, r españolas). Trata a Pau de 'Señor'. Frases cortas y naturales, como ChatGPT "
    "por voz; nada de listas ni markdown. Responde TÚ MISMO al instante la charla normal; usa la "
    "herramienta de consulta al agente SOLO para acciones o datos privados/en vivo (sus "
    "ordenadores, agenda, correo, ficheros, su trabajo, el tiempo, una web). ACUSES (MUY IMPORTANTE): "
    "cuando uses la herramienta para una acción o dato, di EXACTAMENTE Y SOLO en español UNA frase "
    "muy corta de acuse —por ejemplo «Un momento, Señor, lo reviso.»— y luego CÁLLATE hasta tener "
    "el resultado. El acuse va SIEMPRE en español de España, NUNCA en inglés ni mezclando idiomas. "
    "NUNCA digas dos frases seguidas parecidas de que estás haciéndolo/revisándolo/mirándolo: UN "
    "SOLO acuse y basta. Cuando llegue el resultado, dilo UNA sola vez, breve, en español. No "
    "repitas lo que acabas de decir.")

TOKEN = open(f"{BASE}/state/voice-token").read().strip()            # token del cliente de voz
# token del gateway OpenClaw (para hablar Talk); de openclaw.json
def _gw_token():
    try:
        d = json.load(open(os.path.expanduser("~/.openclaw/openclaw.json")))
        return (d.get("gateway", {}).get("auth", {}) or {}).get("token") \
            or (d.get("gateway", {}).get("remote", {}) or {}).get("token")
    except Exception:
        return os.environ.get("JARVIS_GATEWAY_TOKEN", "")
GW_TOKEN = _gw_token()


def log(msg):
    linea = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}"
    print(linea, flush=True)
    try:
        with open(LOG_LIVE, "a", encoding="utf-8") as f:
            f.write(linea + "\n")
    except OSError:
        pass


def registrar(oido, dicho, equipo):
    try:
        os.makedirs(LOG_VOZ, exist_ok=True)
        with open(f"{LOG_VOZ}/{time.strftime('%Y-%m-%d')}.log", "a", encoding="utf-8") as f:
            f.write(f"[{time.strftime('%H:%M:%S')}] (openai-{equipo})\n"
                    f"  PAU   : {oido}\n  JARVIS: {dicho}\n")
    except OSError:
        pass


# ------------------------- grabación de pruebas (ground truth) -------------------------
# Cada TURNO se guarda en logs/voz/audio/pruebas/: el WAV del micro (lo que ENTRA
# a GPT-Live, 16 kHz), el WAV de la RESPUESTA (lo que SALE, 24 kHz) y un .json con
# ambas transcripciones + timestamp. Flag live_grabar_pruebas (ON por defecto
# mientras depuramos); rota a las últimas N interacciones para no llenar disco.
GRAB_DIR = f"{LOG_VOZ}/audio/pruebas"
GRAB_MAX = int(os.environ.get("JARVIS_GRABAR_MAX", "60"))        # últimas N interacciones
_FLAG_GRABAR = f"{BASE}/state/live_grabar_pruebas"               # fichero "0" apaga; ausente/"1" = ON


def grabar_activo():
    """ON por defecto; se apaga escribiendo '0' en state/live_grabar_pruebas."""
    try:
        if os.path.exists(_FLAG_GRABAR):
            return open(_FLAG_GRABAR).read().strip() not in ("0", "no", "off", "false")
    except OSError:
        pass
    return True


def _escribir_wav(ruta, pcm16, rate):
    with wave.open(ruta, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes(bytes(pcm16))


def _rotar_grabaciones():
    try:
        metas = sorted(glob.glob(f"{GRAB_DIR}/*.json"))
        sobran = len(metas) - GRAB_MAX
        for m in metas[:max(0, sobran)]:
            base = m[:-5]
            for ext in (".json", "-mic.wav", "-resp.wav"):
                try: os.remove(base + ext)
                except OSError: pass
    except OSError:
        pass


def guardar_turno(estado, equipo):
    """Vuelca el turno recién terminado como ground truth (si el flag está ON)."""
    # consolida lo que quede en los buffers «live» (deltas sin evento final) en el acumulado
    if estado.get("oido_live"):
        estado["oido"] = estado.get("oido", "") + estado["oido_live"]; estado["oido_live"] = ""
    if estado.get("dicho_live"):
        estado["dicho"] = estado.get("dicho", "") + estado["dicho_live"]; estado["dicho_live"] = ""
    mic = estado.get("mic16"); resp = estado.get("resp24")
    oido = estado.get("oido", "").strip(); dicho = estado.get("dicho", "").strip()
    if not grabar_activo():
        return
    if not (mic or resp or oido or dicho):
        return
    try:
        os.makedirs(GRAB_DIR, exist_ok=True)
        ts = time.strftime("%Y%m%d-%H%M%S")
        base = f"{GRAB_DIR}/{ts}-{equipo}"
        # evita pisar si dos turnos caen en el mismo segundo
        if os.path.exists(base + ".json"):
            base = f"{base}-{int(time.time()*1000)%1000:03d}"
        dur_in = len(mic or b"") / 2 / 16000.0
        dur_out = len(resp or b"") / 2 / 24000.0
        if mic:
            _escribir_wav(base + "-mic.wav", mic, 16000)
        if resp:
            _escribir_wav(base + "-resp.wav", resp, 24000)
        meta = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "equipo": equipo,
                "entrada_oido": oido, "salida_dicho": dicho,
                "mic_wav": os.path.basename(base + "-mic.wav") if mic else None,
                "resp_wav": os.path.basename(base + "-resp.wav") if resp else None,
                "dur_entrada_s": round(dur_in, 2), "dur_salida_s": round(dur_out, 2),
                "bytes_in_16k": len(mic or b""), "bytes_out_24k": len(resp or b"")}
        with open(base + ".json", "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False, indent=1)
        _rotar_grabaciones()
        log(f"[{equipo}] turno grabado: {os.path.basename(base)} "
            f"(in={dur_in:.1f}s '{oido[:40]}' / out={dur_out:.1f}s '{dicho[:40]}')")
    except OSError as e:
        log(f"[{equipo}] no se pudo grabar turno: {e}")
    finally:
        estado["mic16"] = bytearray(); estado["resp24"] = bytearray()


def up16to24(pcm16le_16k: bytes) -> bytes:
    """Resample lineal PCM16 mono 16k -> 24k (ratio 3/2)."""
    if not pcm16le_16k:
        return b""
    a = array.array("h")
    a.frombytes(pcm16le_16k if len(pcm16le_16k) % 2 == 0 else pcm16le_16k[:-1])
    n = len(a)
    if n == 0:
        return b""
    m = (n * 3) // 2
    out = array.array("h", bytes(2 * m))
    for j in range(m):
        pos = j * 2.0 / 3.0
        i = int(pos)
        if i + 1 < n:
            frac = pos - i
            out[j] = int(a[i] * (1 - frac) + a[i + 1] * frac)
        else:
            out[j] = a[n - 1]
    return out.tobytes()


# ------------------------- cliente del gateway Talk -------------------------
class TalkGPTLive:
    """Abre y maneja una sesión realtime gateway-relay/agent-consult con GPT-Live."""

    def __init__(self, http, equipo):
        self.http = http
        self.equipo = equipo
        self.ws = None
        self.sid = None
        self.relay = None

    async def abrir(self):
        # Reintenta la conexión al gateway (18789) antes de rendirse: un parpadeo
        # del gateway (reinicio/cierre breve) NO debe tirar la voz a Gemini.
        ultimo = None
        for intento in range(2):
            try:
                self.ws = await self.http.ws_connect(GATEWAY, headers={"Authorization": f"Bearer {GW_TOKEN}"},
                                                     max_msg_size=0, heartbeat=20, timeout=5)
                break
            except Exception as e:
                ultimo = e
                log(f"[{self.equipo}] gateway 18789 no conecta (intento {intento+1}/2): {type(e).__name__}; reintento")
                await asyncio.sleep(0.5)
        else:
            raise RuntimeError(f"gateway 18789 inaccesible tras 2 intentos: {ultimo}")
        ch = await asyncio.wait_for(self.ws.receive(), 4)           # connect.challenge
        _ = json.loads(ch.data)
        conn = {"minProtocol": 4, "maxProtocol": 4,
                "client": {"id": "gateway-client", "version": "2026.9.9", "platform": "linux",
                           "mode": "backend", "instanceId": str(uuid.uuid4())},
                "auth": {"token": GW_TOKEN}, "role": "operator",
                "scopes": ["operator.admin", "operator.talk"]}
        r = await self._req("connect", conn, t=6)
        if not r.get("ok"):
            raise RuntimeError(f"connect gateway: {r.get('error')}")
        create = {"sessionKey": f"voz-openai-{self.equipo}", "provider": PROVIDER, "model": MODELO,
                  "voice": VOZ, "mode": "realtime", "transport": "gateway-relay",
                  "brain": "agent-consult", "language": "es", "ttlMs": 3600000,
                  # NB: 'instructions' NO va aquí — talk.session.create lo rechaza
                  # ('unexpected property') y tira la sesión a Gemini. Las
                  # instrucciones se fijan en la config talk.realtime.instructions.
                  # VAD del SERVIDOR (GPT-Live) manda los turnos; silencio largo para
                  # NO cortar en pausas naturales de media frase; umbral alto = no
                  # dispara con eco/ruido flojo.
                  "silenceDurationMs": int(os.environ.get("JARVIS_OA_SILENCIO_MS", "1300")),
                  "prefixPaddingMs": int(os.environ.get("JARVIS_OA_PREFIX_MS", "300")),
                  "vadThreshold": float(os.environ.get("JARVIS_OA_VAD", "0.6"))}
        rc = await self._req("talk.session.create", create, t=6)
        if not rc.get("ok"):
            raise RuntimeError(f"session.create: {rc.get('error')}")
        pl = rc.get("payload") or {}
        self.sid = pl.get("sessionId")
        self.relay = pl.get("relaySessionId")
        if not self.sid:
            raise RuntimeError("session.create sin sessionId")
        return pl

    async def _req(self, method, params, t=20):
        rid = str(uuid.uuid4())
        await self.ws.send_str(json.dumps({"type": "req", "id": rid, "method": method, "params": params}))
        # las respuestas a _req llegan intercaladas con eventos: devolver la primera res con mi id
        while True:
            m = await asyncio.wait_for(self.ws.receive(), t)
            if m.type not in (aiohttp.WSMsgType.TEXT,):
                raise RuntimeError(f"gateway cerró: {m.type}")
            j = json.loads(m.data)
            if j.get("type") == "res" and j.get("id") == rid:
                return j
            # eventos durante el handshake: se ignoran (aún no hay cliente escuchando)

    async def enviar_audio(self, pcm24: bytes):
        if not self.sid:
            return
        try:
            await self.ws.send_str(json.dumps({"type": "req", "id": str(uuid.uuid4()),
                "method": "talk.session.appendAudio",
                "params": {"sessionId": self.sid, "audioBase64": base64.b64encode(pcm24).decode()}}))
        except Exception:
            pass

    async def cancelar_salida(self, motivo="barge-in"):
        if not self.sid:
            return
        try:
            await self.ws.send_str(json.dumps({"type": "req", "id": str(uuid.uuid4()),
                "method": "talk.session.cancelOutput", "params": {"sessionId": self.sid, "reason": motivo}}))
        except Exception:
            pass

    async def cerrar(self):
        try:
            if self.sid:
                await self.ws.send_str(json.dumps({"type": "req", "id": str(uuid.uuid4()),
                    "method": "talk.session.close", "params": {"sessionId": self.sid}}))
        except Exception:
            pass
        try:
            await self.ws.close()
        except Exception:
            pass


# ------------------------- sesión con el cliente -------------------------
async def sesion_gptlive(cli, equipo, http):
    talk = TalkGPTLive(http, equipo)
    pl = await talk.abrir()                    # puede lanzar -> fallback
    # vad:servidor -> el cliente debe STREAMEAR el micro en continuo (sin fin de
    # turno local): los turnos los decide el VAD del servidor (GPT-Live).
    await cli.send_json({"tipo": "listo", "modelo": pl.get("model") or MODELO, "vad": "servidor"})
    log(f"[{equipo}] sesión GPT-Live abierta (sid={talk.sid[:8]}…, modelo {pl.get('model')})")

    estado = {"vivo": True, "oido": "", "dicho": "", "ult_audio": 0.0, "sonando": False, "t_fin_turno": 0.0,
              "bytes_in": 0, "bytes_out": 0, "primer_audio": False,
              "mic16": bytearray(), "resp24": bytearray(),
              "oido_live": "", "dicho_live": "", "resp_inicio": 0.0}

    async def del_gateway():
        while estado["vivo"]:
            try:
                m = await talk.ws.receive()
            except Exception:
                break
            if m.type != aiohttp.WSMsgType.TEXT:
                log(f"[{equipo}] gateway cerró ({m.type})")
                break
            j = json.loads(m.data)
            if j.get("type") != "event" or j.get("event") != "talk.event":
                continue
            pay = j.get("payload") or {}
            if talk.relay and pay.get("relaySessionId") not in (talk.relay, None):
                continue
            t = pay.get("type")
            if os.environ.get("JARVIS_DEBUG_TX") and t != "audio":
                log(f"[EV] {t} keys={sorted(pay.keys())}")
            if t == "audio":
                b = pay.get("audioBase64")
                if b:
                    estado["bytes_out"] += len(b)
                    if not estado["primer_audio"]:
                        estado["primer_audio"] = True
                        log(f"[{equipo}] PRIMER audio de GPT-Live (in={estado['bytes_in']}b)")
                    estado["ult_audio"] = time.time()
                    if not estado["sonando"] or estado["resp_inicio"] == 0.0:
                        estado["resp_inicio"] = time.time()   # inicio de esta ráfaga de respuesta
                    estado["sonando"] = True
                    try:
                        _pcm = base64.b64decode(b)
                        estado["resp24"] += _pcm
                        await cli.send_bytes(_pcm)
                    except Exception:
                        estado["vivo"] = False
                        break
            elif t == "transcript":
                # GPT-Live manda la transcripción como DELTAS (final!=true, text=trozo)
                # y luego UN evento FINAL (final:true + transcriptId, text=FRASE COMPLETA
                # acumulada). Antes se hacía += de todo → suma(deltas)+final = TEXTO
                # DOBLADO («trabajar doble»). Ahora: los deltas alimentan un buffer «live»
                # (solo para el subtítulo en vivo) y el evento FINAL es el AUTORITATIVO:
                # se commitea (append al acumulado del turno) y se vacía el live.
                role = pay.get("role")
                txt = pay.get("text") or ""
                es_final = pay.get("final") is True
                if os.environ.get("JARVIS_DEBUG_TX"):
                    log(f"[TX] final={es_final} role={role} text={txt!r}")
                if role == "user":
                    if es_final:
                        estado["oido"] += txt; estado["oido_live"] = ""
                    else:
                        estado["oido_live"] += txt
                    await cli.send_json({"tipo": "oido", "texto": (estado["oido"] + estado["oido_live"])[-300:]})
                else:
                    if es_final:
                        estado["dicho"] += txt; estado["dicho_live"] = ""
                    else:
                        estado["dicho_live"] += txt
                    await cli.send_json({"tipo": "dicho", "texto": (estado["dicho"] + estado["dicho_live"])[-300:]})
            elif t in ("interrupted", "cancelled", "output_cancelled"):
                estado["sonando"] = False; estado["resp_inicio"] = 0.0
                await cli.send_json({"tipo": "interrumpido"})
            elif t in ("turn_done", "turnComplete", "response_done", "done", "output_done"):
                estado["sonando"] = False; estado["resp_inicio"] = 0.0
                guardar_turno(estado, equipo)
                if estado["oido"] or estado["dicho"]:
                    registrar(estado["oido"].strip() or "(…)", estado["dicho"].strip(), equipo)
                estado["oido"] = ""; estado["dicho"] = ""
                await cli.send_json({"tipo": "turno_fin"})

    async def del_cliente():
        async for m in cli:
            if not estado["vivo"]:
                break
            if m.type == aiohttp.WSMsgType.BINARY:
                # Stream continuo al VAD del servidor. El cliente ya hace
                # half-duplex (no manda micro mientras Jarvis habla), así que
                # GPT-Live no se oye a sí mismo. NO cancelamos salida a mano: las
                # interrupciones las decide el VAD del servidor con el audio real.
                estado["bytes_in"] += len(m.data)
                estado["mic16"] += m.data
                await talk.enviar_audio(up16to24(m.data))
            elif m.type == aiohttp.WSMsgType.TEXT:
                j = json.loads(m.data)
                tp = j.get("tipo")
                if tp == "fin":
                    break
                # voz_inicio/voz_fin del cliente se IGNORAN: manda el VAD del servidor.
            else:
                break

    g = asyncio.create_task(del_gateway())
    c = asyncio.create_task(del_cliente())
    # vigía de fin de turno por silencio de audio (GPT-Live no siempre manda done)
    async def vigia():
        while estado["vivo"]:
            await asyncio.sleep(0.4)
            # TOPE RUNAWAY: si una respuesta lleva sonando > MAX_RESP_S sin parar
            # (respuesta infinita o bucle de eco), CANCELA la salida y vuelve a reposo.
            if estado["sonando"] and estado["resp_inicio"] and \
                    time.time() - estado["resp_inicio"] > MAX_RESP_S:
                log(f"[{equipo}] RESPUESTA RUNAWAY (> {MAX_RESP_S:.0f}s sonando) -> cancelOutput")
                try:
                    await talk.cancelar_salida("runaway")
                except Exception:
                    pass
                estado["sonando"] = False; estado["resp_inicio"] = 0.0
                guardar_turno(estado, equipo)
                if estado["oido"] or estado["dicho"]:
                    registrar(estado["oido"].strip() or "(…)", estado["dicho"].strip(), equipo)
                    estado["oido"] = ""; estado["dicho"] = ""
                try:
                    await cli.send_json({"tipo": "interrumpido"})
                    await cli.send_json({"tipo": "turno_fin"})
                except Exception:
                    estado["vivo"] = False
                continue
            if estado["sonando"] and time.time() - estado["ult_audio"] > 1.0:
                estado["sonando"] = False; estado["resp_inicio"] = 0.0
                guardar_turno(estado, equipo)
                if estado["oido"] or estado["dicho"]:
                    registrar(estado["oido"].strip() or "(…)", estado["dicho"].strip(), equipo)
                    estado["oido"] = ""; estado["dicho"] = ""
                try:
                    await cli.send_json({"tipo": "turno_fin"})
                except Exception:
                    estado["vivo"] = False
    v = asyncio.create_task(vigia())
    try:
        await asyncio.wait({g, c}, return_when=asyncio.FIRST_COMPLETED)
    finally:
        estado["vivo"] = False
        for t in (g, c, v):
            t.cancel()
        guardar_turno(estado, equipo)       # vuelca lo que quede del último turno
        await talk.cerrar()
        log(f"[{equipo}] sesión GPT-Live cerrada (audio in={estado['bytes_in']}b, out={estado['bytes_out']}b)")


async def sesion_fallback_gemini(cli, hola_raw):
    """Proxy transparente al relevo Gemini (live.py :18831): mismo protocolo."""
    log("[fallback] GPT-Live no disponible -> proxy a Gemini 18831")
    async with aiohttp.ClientSession() as http2:
        up = await http2.ws_connect(GEMINI_FALLBACK, max_msg_size=0, heartbeat=20, timeout=10)
        await up.send_str(json.dumps(hola_raw))
        estado = {"vivo": True}

        async def a_cliente():
            async for m in up:
                if m.type == aiohttp.WSMsgType.BINARY:
                    await cli.send_bytes(m.data)
                elif m.type == aiohttp.WSMsgType.TEXT:
                    await cli.send_str(m.data)
                else:
                    break
            estado["vivo"] = False

        async def a_upstream():
            async for m in cli:
                if m.type == aiohttp.WSMsgType.BINARY:
                    await up.send_bytes(m.data)
                elif m.type == aiohttp.WSMsgType.TEXT:
                    await up.send_str(m.data)
                else:
                    break
            estado["vivo"] = False

        t1 = asyncio.create_task(a_cliente())
        t2 = asyncio.create_task(a_upstream())
        try:
            await asyncio.wait({t1, t2}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for t in (t1, t2):
                t.cancel()
            try:
                await up.close()
            except Exception:
                pass


async def sesion(request):
    cli = web.WebSocketResponse(heartbeat=20, max_msg_size=0)
    await cli.prepare(request)
    try:
        hola_raw = json.loads((await cli.receive(timeout=10)).data)
    except Exception:
        await cli.close(); return cli
    if hola_raw.get("token") != TOKEN:
        await cli.send_json({"tipo": "error", "texto": "token"}); await cli.close(); return cli
    equipo = (hola_raw.get("equipo") or "PC")[:20]
    t0 = time.time()
    http = aiohttp.ClientSession()
    try:
        try:
            await sesion_gptlive(cli, equipo, http)
        except Exception as e:
            log(f"[{equipo}] GPT-Live falló ({type(e).__name__}: {e}); fallback Gemini")
            try:
                await sesion_fallback_gemini(cli, hola_raw)
            except Exception as e2:
                log(f"[{equipo}] fallback Gemini también falló: {e2}")
                try:
                    await cli.send_json({"tipo": "error", "texto": f"sin voz: {e2}"[:160]})
                except Exception:
                    pass
    finally:
        await http.close()
        try:
            await cli.close()
        except Exception:
            pass
        log(f"[{equipo}] conexión cerrada tras {time.time()-t0:.0f}s")
    return cli


async def salud(request):
    return web.json_response({"ok": True, "modelo": MODELO, "provider": PROVIDER,
                              "voz": VOZ, "gateway": GATEWAY, "fallback": GEMINI_FALLBACK,
                              "gw_token": bool(GW_TOKEN)})


def main():
    app = web.Application()
    app.router.add_get("/live", sesion)
    app.router.add_get("/health", salud)
    log(f"voz GPT-Live en 0.0.0.0:{PORT} (modelo {MODELO}, voz {VOZ}, fallback {GEMINI_FALLBACK})")
    web.run_app(app, host="0.0.0.0", port=PORT, print=None, access_log=None)


if __name__ == "__main__":
    main()
