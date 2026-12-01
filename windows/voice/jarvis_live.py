#!/usr/bin/env python3
"""Jarvis por voz EN TIEMPO REAL — cliente de Windows (8/10/2026).

Sustituye a jarvis_voice.py (vosk + grabar hasta silencio + /turn), que cortaba
a Pau a los 12 s (el umbral de energia nunca veia silencio con ruido de fondo)
y tardaba 20-40 s en contestar (grabar entero -> STT -> agente -> TTS entero).

Ahora:
  * Palabra de activacion LOCAL: VAD Silero (el de openWakeWord) corta cada
    frase y Whisper tiny local (faster-whisper, CPU) mira si empieza por
    "Jarvis"; el puente (Groq) lo confirma antes de abrir. Sin vosk.
    Tambien despierta pulsando el anillo (despertar.json), como antes.
  * Conversacion: el audio va en streaming al relevo del servidor
    (voice/live.py, :18831) -> Gemini Live (voz a voz). El turno lo decide el
    VAD del servidor (sensibilidad de fin baja: no corta a media frase);
    responde en ~0,5-1 s. Las acciones las hace el agente Jarvis (OpenClaw)
    como herramienta.
  * Barge-in: si Pau habla por encima (bastante mas fuerte que el eco del
    altavoz, con voz segun el VAD, 300 ms seguidos) se corta lo que suena y
    su voz pasa al modelo.
  * Ruedita: estado.json (escuchando/pensando/hablando/dormido) como siempre.
  * Interruptores de la ruedita (hud-ajustes.json): "escucha" (micro) y
    "audio" (altavoz: si esta apagado Jarvis no habla, la respuesta sale
    escrita en la burbuja).
  * Si el relevo no responde, cae al puente clasico (/turn) con el mismo VAD.

Arranque: tarea programada que lanza pythonw.exe DIRECTO (sin PowerShell), con
RestartOnFailure. Una sola instancia (puerto 127.0.0.1:18839).
"""
import collections, io, json, os, queue, re, socket, sys, threading, time, wave
for _v in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "ORT_NUM_THREADS"):
    os.environ.setdefault(_v, "1")
import numpy as np
import requests
import sounddevice as sd

for _f in (sys.stdout, sys.stderr):
    try:
        _f.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

DIR = os.path.dirname(os.path.abspath(__file__))
CONF = os.path.join(DIR, "config.json")
LOG = os.path.join(DIR, "jarvis-live.log")
ESTADO = os.path.join(DIR, "estado.json")
AJUSTES = os.path.join(DIR, "hud-ajustes.json")
DESPERTAR = os.path.join(DIR, "despertar.json")
MENSAJE = os.path.join(DIR, "mensaje.json")
ACTIVIDAD = os.path.join(DIR, "actividad.json")
RATE, BLOQUE, RATE_OUT = 16000, 1280, 24000           # 80 ms por bloque
SEG_BLOQUE = BLOQUE / RATE

try:
    import faulthandler
    _ff = open(os.path.join(DIR, "jarvis-live-fallos.log"), "a", encoding="utf-8")
    _ff.write(f"\n=== {time.strftime('%F %T')} arranque pid {os.getpid()} ===\n"); _ff.flush()
    faulthandler.enable(file=_ff, all_threads=True)
except Exception:
    pass


def log(msg):
    linea = f"{time.strftime('%F %T')} {msg}"
    try:
        print(linea, flush=True)
    except Exception:
        pass
    try:
        if os.path.exists(LOG) and os.path.getsize(LOG) > 5_000_000:
            os.replace(LOG, LOG + ".1")
        with open(LOG, "a", encoding="utf-8", errors="replace") as f:
            f.write(linea + "\n")
    except Exception:
        pass


def _json_w(ruta, d):
    try:
        tmp = ruta + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False)
        os.replace(tmp, ruta)
    except Exception:
        pass


_ULT_ESTADO = {"e": None, "t": 0.0}


def estado(nombre, nivel=0.0, texto=""):
    """Para la ruedita (hud.py lo lee). Se limita a ~12 escrituras/s."""
    ahora = time.time()
    if nombre == _ULT_ESTADO["e"] and ahora - _ULT_ESTADO["t"] < 0.08 and not texto:
        return
    _ULT_ESTADO.update(e=nombre, t=ahora)
    _json_w(ESTADO, {"estado": nombre, "nivel": round(float(min(max(nivel, 0), 1)), 3),
                     "texto": (texto or "")[:120]})


def avisar(texto, segundos=10):
    _json_w(MENSAJE, {"texto": texto, "segundos": segundos})


def actividad(linea):
    try:
        try:
            with open(ACTIVIDAD, encoding="utf-8-sig") as f:
                d = json.load(f)
        except Exception:
            d = []
        d.append({"hora": time.strftime("%H:%M"), "texto": str(linea)[:200]})
        _json_w(ACTIVIDAD, d[-12:])
    except Exception:
        pass


def ajustes():
    try:
        with open(AJUSTES, encoding="utf-8") as f:
            d = json.load(f)
    except Exception:
        d = {}
    return {"escucha": bool(d.get("escucha", True)), "audio": bool(d.get("audio", True))}

def _guardar_captura_wake(audio):
    """Guarda el audio evaluado en el wake (para re-enrolar la huella con los
    «Hey Jarvis» REALES de Pau por su micro actual). Solo con live_wake_debug."""
    try:
        import wave as _w
        d = os.path.join(DIR, "capturas")
        os.makedirs(d, exist_ok=True)
        ruta = os.path.join(d, time.strftime("heyj-%Y%m%d-%H%M%S-") + os.urandom(2).hex() + ".wav")
        x = np.asarray(audio, dtype=np.int16).ravel()
        with _w.open(ruta, "wb") as f:
            f.setnchannels(1); f.setsampwidth(2); f.setframerate(RATE); f.writeframes(x.tobytes())
    except Exception:
        pass


def cargar_config():
    with open(CONF, encoding="utf-8") as f:
        return json.load(f)


def wav_bytes(pcm16: np.ndarray, rate=RATE) -> bytes:
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes(pcm16.astype(np.int16).tobytes())
    return b.getvalue()


def rms(x):
    return float(np.sqrt(np.mean(np.square(x.astype(np.float32))))) if x.size else 0.0


PATRON_JARVIS = re.compile(r"jarvi|harvi|yarvi|jarbi|yarbi|charvi|ervis|arvis|arbis|ardis|yervi|javis|jarvs", re.I)


# --------------------------------------------------------------------------- #
class Salida:
    """Altavoz en streaming (PCM16 24 kHz). Guarda el nivel de lo que suena
    para que el barge-in sepa cuanto eco esperar."""

    def __init__(self, dispositivo=None):
        self.buf = bytearray()
        self.lock = threading.Lock()
        self.ult_sonido = 0.0
        self.ref = collections.deque(maxlen=40)       # (t, rms) de lo reproducido
        self.mudo = False
        self.stream = sd.OutputStream(samplerate=RATE_OUT, channels=1, dtype="int16",
                                      blocksize=960, device=dispositivo,
                                      callback=self._cb, latency="low")
        self.stream.start()

    def _cb(self, out, frames, t, status):
        n = frames * 2
        with self.lock:
            trozo = bytes(self.buf[:n]); del self.buf[:n]
        if len(trozo) < n:
            trozo += b"\0" * (n - len(trozo))
        a = np.frombuffer(trozo, dtype=np.int16)
        out[:, 0] = a
        r = rms(a)
        if r > 30:
            self.ult_sonido = time.time()
        self.ref.append((time.time(), r))

    def poner(self, datos: bytes):
        if self.mudo:
            return
        with self.lock:
            self.buf.extend(datos)

    def vaciar(self):
        with self.lock:
            self.buf.clear()

    def pendiente_s(self):
        with self.lock:
            return len(self.buf) / 2 / RATE_OUT

    def sonando(self, cola=0.25):
        return self.pendiente_s() > 0 or time.time() - self.ult_sonido < cola

    def nivel_ref(self, ventana=0.35):
        """RMS maximo de lo que ha sonado en la ultima `ventana` s (el eco
        llega al micro con algo de retraso)."""
        lim = time.time() - ventana
        vals = [r for t, r in list(self.ref) if t >= lim]
        return max(vals) if vals else 0.0

    def tocar_tono(self, freq=880, ms=90, vol=0.12):
        t = np.linspace(0, ms / 1000, int(RATE_OUT * ms / 1000), False)
        env = np.minimum(1, np.minimum(t * 80, (ms / 1000 - t) * 80))
        onda = (vol * env * np.sin(2 * np.pi * freq * t) * 32767).astype(np.int16)
        self.poner(onda.tobytes())


# --------------------------------------------------------------------------- #
class Oido:
    """VAD Silero + suelo de ruido. Una instancia, la usa el bucle principal."""

    def __init__(self, modelos):
        import onnxruntime as ort
        so = ort.SessionOptions()
        so.inter_op_num_threads = 1
        so.intra_op_num_threads = 1
        self.s = ort.InferenceSession(os.path.join(modelos, "silero_vad.onnx"), sess_options=so,
                                      providers=["CPUExecutionProvider"])
        self.h = np.zeros((2, 1, 64), np.float32)
        self.c = np.zeros((2, 1, 64), np.float32)
        self.sr = np.array(16000, dtype=np.int64)
        self.niveles = collections.deque(maxlen=125)    # 10 s
        self.suelo = 50.0

    def medir(self, bloque):
        ps = []
        for i in range(0, len(bloque), 640):                 # Silero en trozos de 40 ms
            x = (bloque[i:i + 640] / 32767).astype(np.float32)[None, :]
            out, self.h, self.c = self.s.run(None, {"input": x, "h": self.h, "c": self.c, "sr": self.sr})
            ps.append(float(out[0][0]))
        p = float(np.mean(ps))
        r = rms(bloque)
        self.niveles.append(r)
        if len(self.niveles) >= 20:
            self.suelo = max(float(np.percentile(self.niveles, 20)), 5.0)
        return p, r


class Despertador:
    """¿Ha dicho "Jarvis"? Whisper tiny local sobre el principio de cada frase
    y confirmacion con el puente (Groq). Corre en su hilo para no bloquear."""

    def __init__(self, cfg, puente, cargar=True):
        self.cfg = cfg
        self.puente = puente
        self.modelo = None
        self.cola = queue.Queue(maxsize=1)
        self.activado = threading.Event()
        self.ult_texto = ""
        # cargar=False (modo solo_voz): NO se carga whisper-tiny. Pau (13/10):
        # "entiende mal" — el despertador por texto confundía «Jarvis» («My name
        # is Jarvis», «¿Qué me da, Jarvis!»). En solo_voz la charla se abre por
        # la VOZ de Pau (ECAPA), no por la palabra; whisper-tiny sobra.
        if not cargar:
            log("despertador: whisper-tiny DESACTIVADO (modo solo_voz: abre por la voz de Pau)")
            return
        ruta = cfg.get("live_whisper", os.path.join(cfg.get("live_modelos", os.path.join(DIR, "modelos")), "whisper-tiny"))
        try:
            from faster_whisper import WhisperModel
            self.modelo = WhisperModel(ruta, device="cpu", compute_type="int8",
                                       cpu_threads=int(cfg.get("live_whisper_hilos", 2)))
            log(f"despertador: whisper tiny local listo ({ruta})")
        except Exception as e:
            log(f"despertador: SIN whisper local ({type(e).__name__}: {e}); uso solo el puente")
        threading.Thread(target=self._trabajar, daemon=True).start()

    def revisar(self, audio):
        try:
            self.cola.put_nowait(audio)
        except queue.Full:
            pass

    def _local(self, audio):
        if self.modelo is None:
            return True, "(sin modelo local)"
        x = audio.astype(np.float32) / 32768.0
        segs, _ = self.modelo.transcribe(x, language="es", beam_size=1, vad_filter=False,
                                         condition_on_previous_text=False,
                                         initial_prompt="Jarvis.", without_timestamps=True)
        t = " ".join(s.text for s in segs).strip()
        return bool(PATRON_JARVIS.search(t)), t

    def _trabajar(self):
        while True:
            audio = self.cola.get()
            try:
                t0 = time.time()
                ok, txt = self._local(audio)
                tl = time.time() - t0
                if not ok:
                    continue
                # confirmacion fuera (Groq whisper-large): tumba "Charlie", "Harvey"...
                conf = True
                try:
                    t1 = time.time()
                    txt2 = self.puente.stt(audio)
                    conf = bool(PATRON_JARVIS.search(txt2 or ""))
                    log(f"despertar: local {tl:.2f}s {txt!r} -> puente {time.time()-t1:.2f}s {txt2!r} => {conf}")
                    txt = txt2 or txt
                except Exception as e:
                    log(f"despertar: puente no confirma ({type(e).__name__}); me fio del local {txt!r}")
                if conf:
                    self.ult_texto = txt
                    self.activado.set()
            except Exception as e:
                log(f"despertador: {type(e).__name__}: {e}")


class Puente:
    def __init__(self, cfg):
        self.url = cfg["url"].rstrip("/")
        self.cab = {"X-Jarvis-Token": cfg["token"], "X-Jarvis-Session": cfg.get("sesion", "main"),
                    "X-Jarvis-Equipo": cfg.get("equipo") or socket.gethostname()}

    def stt(self, audio):
        r = requests.post(self.url + "/stt", data=wav_bytes(audio),
                          headers={**self.cab, "Content-Type": "audio/wav"}, timeout=8)
        r.raise_for_status()
        return r.json().get("text", "")

    def turno(self, audio):
        r = requests.post(self.url + "/turn", data=wav_bytes(audio),
                          headers={**self.cab, "Content-Type": "audio/wav",
                                   "X-Jarvis-Duracion": f"{len(audio)/RATE:.1f}",
                                   "X-Jarvis-Deliberado": "1"}, timeout=300)
        r.raise_for_status()
        return r.content


# --------------------------------------------------------------------------- #
class Conversacion:
    """Una conversacion con el relevo de tiempo real. Vive mientras se hable."""

    def __init__(self, cfg, salida, equipo):
        from websockets.sync.client import connect  # noqa
        url = cfg.get("live_url") or (cfg["url"].rstrip("/").rsplit(":", 1)[0] + ":18831/live")
        url = url.replace("http://", "ws://").replace("https://", "wss://")
        self.salida = salida
        # Timeouts CORTOS: si el relay (gpt-live/gemini) no abre y dice «listo»
        # en pocos segundos (gateway frío/caído), caer YA al puente clásico en
        # vez de colgarse 15 s. Ajustables: live_relay_open / live_relay_listo.
        _to = float(cfg.get("live_relay_open", 3.0))
        _tl = float(cfg.get("live_relay_listo", 6.0))
        try:
            self.ws = connect(url, open_timeout=_to, max_size=None, ping_interval=20, ping_timeout=20)
        except TypeError:
            # websockets < 15 (cliente sync) no acepta ping_interval/ping_timeout.
            self.ws = connect(url, open_timeout=_to, max_size=None)
        self.ws.send(json.dumps({"tipo": "hola", "token": cfg["token"], "equipo": equipo,
                                 "vad": "cliente"}))
        hola = json.loads(self.ws.recv(timeout=_tl))
        if hola.get("tipo") != "listo":
            raise RuntimeError(f"relevo: {hola}")
        self.modelo = hola.get("modelo")
        # GPT-Live (OpenClaw Talk): el VAD y los turnos los decide el SERVIDOR.
        # El cliente debe STREAMEAR el micro en continuo, sin fin de turno local.
        # REVERTIDO a la versión que respondía (12:04): turn-detection del CLIENTE
        # (smart-turn). El server-VAD / envío continuo la rompían (abría y no
        # respondía). El cliente usa su Turno + smart-turn: al cerrar turno PARA de
        # enviar -> ese GAP hace que GPT-Live cierre turno y RESPONDA.
        self.servidor_vad = False
        log(f"relevo listo: modelo={self.modelo} (bridge vad={hola.get('vad')}) -> turnos por CLIENTE (smart-turn)")
        self.vivo = True
        self.t_apertura = time.time()
        self.descartar = 0.0             # tras un barge-in: tirar el audio viejo (hasta oir algo nuevo)
        self.colgar = False
        self.oido = ""
        self.dicho = ""
        self.ult_oido = time.time()
        self.ult_evento = time.time()
        self.herramientas = 0
        self.fin_habla = None            # para medir la latencia
        self.esperando_primer_audio = False
        self.latencias = []
        self.lock = threading.Lock()
        threading.Thread(target=self._recibir, daemon=True).start()

    def _recibir(self):
        try:
            for m in self.ws:
                self.ult_evento = time.time()
                if isinstance(m, bytes):
                    if self.descartar and time.time() - self.descartar < 4.0:
                        continue
                    self.descartar = 0.0
                    if self.esperando_primer_audio and self.fin_habla:
                        lat = time.time() - self.fin_habla
                        self.latencias.append(lat)
                        log(f"LATENCIA fin de habla -> primer audio: {lat:.2f}s")
                        self.esperando_primer_audio = False
                    self.salida.poner(m)
                    continue
                j = json.loads(m)
                t = j.get("tipo")
                if t == "oido":
                    self.oido = j.get("texto", "")
                    self.ult_oido = time.time()
                    self.descartar = 0.0
                elif t == "dicho":
                    self.dicho = j.get("texto", "")
                elif t == "interrumpido":
                    self.salida.vaciar()
                    self.descartar = 0.0
                    log("interrumpido (barge-in confirmado por el servidor)")
                elif t == "herramienta":
                    self.herramientas += 1
                    log(f"encargo al agente: {j.get('texto','')}")
                    actividad(f"Encargo: {j.get('texto','')}")
                elif t == "herramienta_fin":
                    self.herramientas = max(0, self.herramientas - 1)
                elif t == "turno_fin":
                    if self.oido or self.dicho:
                        log(f"PAU: {self.oido.strip()!r} | JARVIS: {self.dicho.strip()!r}")
                    if self.salida.mudo and self.dicho.strip():
                        avisar(self.dicho.strip(), 15)       # audio apagado: por escrito
                    self.oido = ""; self.dicho = ""
                elif t == "colgar":
                    self.colgar = True
                elif t == "error":
                    log(f"relevo error: {j.get('texto')}")
        except Exception as e:
            if self.vivo:
                log(f"relevo cerrado: {type(e).__name__}: {e}")
        self.vivo = False

    def control(self, tipo):
        try:
            self.ws.send(json.dumps({"tipo": tipo}))
        except Exception:
            self.vivo = False

    def mandar(self, bloque: np.ndarray):
        if not self.vivo:
            return
        try:
            self.ws.send(bloque.astype(np.int16).tobytes())
        except Exception:
            self.vivo = False

    def cerrar(self):
        self.vivo = False
        try:
            self.ws.send(json.dumps({"tipo": "fin"}))
        except Exception:
            pass
        try:
            self.ws.close()
        except Exception:
            pass


CONECTORES = set("""y e o u que de del la el los las un una unos unas en con para por a al pero
porque si me te se lo le les mi mis tu tus su sus como cuando donde sobre entre sin hasta desde muy
mas ni aunque pues es son este esta estos estas ese esa eso cual ya no o sea tipo bueno""".split())


def _sin_tildes(t):
    return t.translate(str.maketrans("áéíóúü", "aeiouu"))


class Turno:
    """Quien decide que Pau HA TERMINADO de hablar (y no solo que ha hecho una
    pausa). VAD Silero para saber si hay voz; al callarse, smart-turn v3 mira la
    entonacion/forma de lo dicho y la ultima palabra transcrita:
      - suena a frase terminada (p>=0.95) -> fin a los 0,35 s de silencio
      - bastante claro (p>=0.85)          -> fin a los 0,6 s
      - dudoso (p>=0.5)                   -> fin a los 1,1 s
      - suena a inacabada                 -> espera hasta 1,8 s
      - acaba en "y/que/de/para/pero..."  -> espera hasta 2,6 s
    Valores en config.json (live_fin_*)."""

    def __init__(self, conv, ft, cfg):
        self.conv, self.ft = conv, ft
        self.activo = False
        self.ult_voz = 0.0
        self.audio = []
        self.p = None
        # Pau 13/10: no cortarle a media frase. Silencios de fin más largos
        # (antes 0,35/0,6 fragmentaban su habla en muchos turnos sueltos).
        self.s_muy_rapido = float(cfg.get("live_fin_muy_rapido", 0.6))
        self.s_rapido = float(cfg.get("live_fin_rapido", 0.9))
        self.s_medio = float(cfg.get("live_fin_medio", 1.1))
        self.s_max = float(cfg.get("live_fin_max", 1.8))
        self.s_conector = float(cfg.get("live_fin_conector", 2.6))
        self.p_alto = float(cfg.get("live_fin_p", 0.85))
        self.p_muy_alto = float(cfg.get("live_fin_p_muy_alto", 0.95))

    def empezar(self, previos):
        self.conv.control("voz_inicio")
        self.audio = list(previos)
        for b in previos:
            self.conv.mandar(b)
        self.activo, self.p, self.ult_voz = True, None, time.time()
        self.conv.fin_habla = None

    def bloque(self, b, es_voz):
        self.audio.append(b)
        if len(self.audio) > 150:
            del self.audio[:len(self.audio) - 150]
        self.conv.mandar(b)
        ahora = time.time()
        if es_voz:
            self.ult_voz, self.p = ahora, None
            return False
        sil = ahora - self.ult_voz
        if sil < self.s_muy_rapido:
            return False
        if self.p is None:
            try:
                t0 = time.time()
                self.p = self.ft.prob_fin(np.concatenate(self.audio)) if self.ft else 0.5
                self.t_ft = time.time() - t0
            except Exception as e:
                log(f"smart-turn: {type(e).__name__}: {e}")
                self.p = 0.5
        palabras = re.findall(r"[a-záéíóúüñ]+", (self.conv.oido or "").lower())
        ultima = _sin_tildes(palabras[-1]) if palabras else ""
        corta = (self.conv.oido or "").rstrip()[-1:] in (",", ";")
        if ultima in CONECTORES or corta:
            limite = self.s_conector
        elif self.p >= self.p_muy_alto:
            limite = self.s_muy_rapido
        elif self.p >= self.p_alto:
            limite = self.s_rapido
        elif self.p >= 0.5:
            limite = self.s_medio
        else:
            limite = self.s_max
        if sil >= limite:
            self.conv.control("voz_fin")
            self.conv.fin_habla = self.ult_voz
            self.conv.esperando_primer_audio = True
            self.activo = False
            log(f"fin de turno: silencio {sil:.2f}s, smart-turn {self.p:.2f} "
                f"({getattr(self, 't_ft', 0)*1000:.0f} ms), ultima palabra {ultima!r} -> limite {limite}s")
            return True
        return False


# --------------------------------------------------------------------------- #
def elegir_dispositivo(valor, entrada=True):
    if valor in (None, "", "auto"):
        return None
    if isinstance(valor, int):
        return valor
    for i, d in enumerate(sd.query_devices()):
        canales = d["max_input_channels"] if entrada else d["max_output_channels"]
        if canales > 0 and str(valor).lower() in d["name"].lower():
            return i
    return None


def instancia_unica():
    """Candado de instancia única. En Windows un segundo bind al mismo puerto
    puede tener ÉXITO si no se pone SO_EXCLUSIVEADDRUSE, así que dos escuchas
    corrían a la vez (8/10/2026). Se usa un MUTEX con nombre, que es atómico."""
    if os.name == "nt":
        import ctypes
        k = ctypes.windll.kernel32
        h = k.CreateMutexW(None, False, "Global\\JarvisVozEnVivo")
        if not h or k.GetLastError() == 183:            # ERROR_ALREADY_EXISTS
            return None
        return h
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 0)
        s.bind(("127.0.0.1", 18839)); s.listen(1)
        return s
    except OSError:
        return None


def main():
    if not any(a.startswith("--simular=") for a in sys.argv):
        candado = instancia_unica()
        if candado is None:
            print("ya hay otra escucha en marcha"); return
    cfg = cargar_config()
    equipo = cfg.get("equipo") or socket.gethostname()
    for a in sys.argv:
        if a.startswith("--equipo="):
            equipo = cfg["equipo"] = a.split("=", 1)[1]
    puente = Puente(cfg)
    salida = Salida(elegir_dispositivo(cfg.get("altavoz"), entrada=False))
    modelos = cfg.get("live_modelos", os.path.join(DIR, "modelos"))
    oido = Oido(modelos)
    try:
        sys.path.insert(0, DIR)
        from fin_turno import FinDeTurno
        ft = FinDeTurno(os.path.join(modelos, "smart-turn-v3.2-cpu.onnx"), os.path.join(modelos, "mel_filters_whisper80.npy"))
        log("fin de turno: smart-turn v3 listo")
    except Exception as e:
        ft = None
        log(f"fin de turno SIN smart-turn ({type(e).__name__}: {e}): solo silencio")
    try:
        sys.path.insert(0, DIR)
        import es_pau as es_pau_mod
        verificar_locutor = es_pau_mod.es_pau
        log("verificacion de locutor: capa es_pau.py disponible (inerte salvo config)")
    except Exception as e:
        es_pau_mod = None
        verificar_locutor = None
        log(f"verificacion de locutor: sin capa es_pau.py ({type(e).__name__}); no se filtra por voz")

    def locutor_activo():
        """¿Está el reconocimiento de locutor REALMENTE filtrando? (Pau lo activó
        y hay motor+huella.) Si no, no se puede distinguir a Pau de los demás, así
        que NO se puede usar el modo solo_voz con seguridad."""
        try:
            return verificar_locutor is not None and bool(es_pau_mod.activo())
        except Exception:
            return False
    turno = None
    voz_conv = 0
    # Modo (Pau 13/10, versión final tipo ChatGPT): "solo_voz" = micro siempre
    # activo, SIN «Jarvis» obligatorio; Jarvis ABRE y responde la voz de Pau
    # (ECAPA). El reconocimiento de locutor es el ÚNICO control (para no atender a
    # otros), y SOLO al ABRIR, para no cortar a Pau. "voz_mas_wake" = hace falta
    # «Jarvis»/pulsar. solo_voz solo es seguro con el locutor activo (motor+huella);
    # si no, cae a WAKE provisional y se avisa.
    modo_cfg = cfg.get("live_modo", "solo_voz")
    seg_conv = float(cfg.get("live_cierre_inactividad",
                             cfg.get("live_segundos_conversacion", 150)))
    grace_escucha = float(cfg.get("live_grace_escucha", 3.0))   # ruedita a reposo, charla sigue abierta
    eco_cola = float(cfg.get("live_eco_cola", 1.5))
    # Tope duro anti-bucle: si Jarvis lleva hablando SIN PARAR mas de esto
    # (el bridge ya corta a ~30s; esto es backstop por si fallara o hubiera eco
    # realimentado), cierro la charla para callar el altavoz y volver a reposo.
    max_habla = float(cfg.get("live_max_habla", 45.0))
    factor_barge = float(cfg.get("live_factor_barge", 3.5))
    # Barge-in ACÚSTICO (cortar a Jarvis hablando por el micro): OFF por defecto.
    # Con altavoz, el eco disparaba falsos barge-in y troceaba la respuesta. Para
    # interrumpir: botón de micro o «Jarvis». Con auriculares se puede poner true.
    barge_acustico = bool(cfg.get("live_barge_acustico", False))
    # BARGE-IN SEGURO POR LOCUTOR: permite a Pau cortar a Jarvis mientras habla,
    # gateado por ECAPA (el eco del altavoz es la voz SINTETICA de Jarvis, que
    # ECAPA NO confunde con Pau -> el eco nunca dispara). OFF por defecto.
    barge_ecapa = bool(cfg.get("live_barge_ecapa", True))
    # COLA: si Pau pide algo MIENTRAS Jarvis EJECUTA una tarea (herramientas>0),
    # no se interrumpe: se ENCOLA y se avisa «termino esto y voy»; al acabar la
    # tarea se procesa. (Si Jarvis solo HABLA, Pau lo corta con barge-in.)
    cola_peticiones = bool(cfg.get("live_cola_peticiones", True))
    # Gate de locutor por turno: por defecto NO (solo al abrir), para que a Pau
    # "lo pille siempre" (Pau 13/10). Poner live_locutor_por_turno:true para
    # filtrar también cada intervención dentro de la charla.
    locutor_por_turno = bool(cfg.get("live_locutor_por_turno", False))
    solo_voz = (modo_cfg == "solo_voz") and locutor_activo()
    # WAKE FIABLE de «Jarvis» (modo wake). Pau: whisper-tiny "entendía fatal".
    # Orden: VOSK keyword-spotting (GRATIS, sin clave, robusto a «Yarvis») ->
    # Porcupine (si hay AccessKey) -> whisper-tiny (último recurso). Se puede
    # forzar con live_wake = "vosk"|"porcupine"|"whisper".
    wake = None
    if not solo_voz:
        sys.path.insert(0, DIR)
        # Motor de wake: live_wake_engine ("porcupine"|"vosk"); por compat. tambien
        # live_wake ("porcupine"/"vosk"/"whisper"). Porcupine por DEFECTO (keyword
        # «jarvis» built-in, robusto); Vosk de fallback (no endpointeaba en runtime).
        forzar = (cfg.get("live_wake") or cfg.get("live_wake_engine") or "").lower()
        if forzar in ("oww", "openwakeword"):
            forzar = "openwakeword"
        _TODOS = ["openwakeword", "porcupine", "vosk"]
        if forzar == "whisper":
            orden = []
        elif forzar in _TODOS:
            orden = [forzar] + [m for m in _TODOS if m != forzar]
        else:
            orden = _TODOS            # openWakeWord por DEFECTO; luego porcupine, vosk
        _motores = {
            "openwakeword": ("openWakeWord hey_jarvis", lambda: __import__("wake_oww").WakeOWW(cfg, DIR)),
            "porcupine": ("Porcupine", lambda: __import__("wake_porcupine").WakePorcupine(cfg, DIR)),
            "vosk": ("Vosk keyword-spotting", lambda: __import__("wake_vosk").WakeVosk(cfg, DIR)),
        }
        cand = [_motores[m] for m in orden]
        for nombre, crear in cand:
            try:
                wake = crear()
                log(f"WAKE: {nombre} «{wake.keyword}» listo")
                break
            except Exception as e:
                log(f"WAKE: {nombre} no disponible ({type(e).__name__}: {e})")
        if wake is None and forzar not in ("whisper",):
            log("WAKE: sin Vosk ni Porcupine; uso whisper-tiny (último recurso)")
    # whisper-tiny solo si estamos en wake Y no hay otro detector (y no solo_voz).
    desp = Despertador(cfg, puente, cargar=(not solo_voz and wake is None))
    if modo_cfg == "solo_voz" and not solo_voz:
        log("MODO solo_voz pedido pero el locutor NO está activo (sin motor/huella "
            "o live_verificar_locutor:false): uso WAKE provisional («Jarvis») para no "
            "responder a cualquier voz. Se activará solo cuando Pau enrole su voz.")
    else:
        log(f"MODO de voz: {'solo_voz (micro siempre activo, filtrado por locutor)' if solo_voz else 'voz_mas_wake'}")
    ult_chk_modo = time.time()
    fin_frase_pend = False      # una frase (en reposo) acaba de terminar
    aviso_ajeno = 0.0           # para no spamear el log con "no es Pau"
    # Gate de locutor DENTRO de la charla (GPT-Live/servidor_vad): "solo mi voz".
    loc_activo = locutor_activo()
    # ECAPA SOLO para ABRIR con «Jarvis», NO durante la charla (el gate por frase
    # troceaba el audio a GPT-Live y se quedaba mudo). Default FALSE.
    gate_charla = bool(cfg.get("live_locutor_charla", False))
    ult_chk_loc = 0.0
    mute_hasta = 0.0
    no_pau_seg = 0
    # GPT-Live: enviar el micro SOLO mientras Pau habla + una cola corta; en el
    # silencio local NO se envía -> ese GAP hace que el server-VAD de GPT-Live
    # cierre el turno y RESPONDA (el stream continuo con ruido de sala no le daba
    # un silencio limpio y se quedaba mudo). cola_envio cubre pausas de media frase.
    cola_envio = float(cfg.get("live_cola_envio", 0.8))
    ult_envio_voz = 0.0
    enviados = 0
    diag_charla = 0
    # Audio que se pasa a es_pau al abrir un turno dentro de la charla. ~1 s es
    # el mínimo justo; el motor (ECAPA/Eagle) se estabiliza hacia 1,5-2 s.
    buf_turno = max(6, int(float(cfg.get("live_buffer_locutor_turno", 1.8)) / SEG_BLOQUE))
    dispositivo_in = elegir_dispositivo(cfg.get("microfono"), entrada=True)

    q = queue.Queue(maxsize=200)

    def cb(indata, frames, t, status):
        try:
            q.put_nowait(indata[:, 0].copy())
        except queue.Full:
            pass

    # MICRO-CERRADO (3/11/2026). Pau: «si esta deshabilitado del Jarvis no ha de
    # salir» (la luz de la LifeCam seguia encendida con la escucha en OFF, porque el
    # stream se abria al arrancar y no se cerraba nunca). Ahora escucha OFF = stream
    # CERRADO: ni llega audio ni Windows marca el micro en uso.
    def abrir_micro():
        s = sd.InputStream(samplerate=RATE, channels=1, dtype="int16", blocksize=BLOQUE,
                           device=dispositivo_in, callback=cb)
        try:
            s.start()
        except Exception:
            s.close()
            raise
        return s

    simular = [a.split("=", 1)[1] for a in sys.argv if a.startswith("--simular=")]
    if simular:
        # PRUEBA: el "micro" es una lista de wav (16 kHz mono) separados por
        # silencio, a tiempo real. Salida muda salvo --con-audio.
        salida.mudo = "--con-audio" not in sys.argv
        def falso_micro():
            for ruta in simular[0].split(","):
                if ruta.startswith("silencio:"):
                    x = np.zeros(int(float(ruta[9:]) * RATE), np.int16)
                elif ruta.startswith("ruido:"):
                    _, seg, amp = ruta.split(":")
                    x = np.random.default_rng().normal(0, float(amp), int(float(seg) * RATE)).astype(np.int16)
                else:
                    with wave.open(ruta) as w:
                        x = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
                x = x + np.random.default_rng().normal(0, 40, len(x)).astype(np.int16)
                for i in range(0, len(x) - BLOQUE + 1, BLOQUE):
                    q.put(x[i:i + BLOQUE]); time.sleep(SEG_BLOQUE)
            log("SIMULACION terminada"); os._exit(0)
        threading.Thread(target=falso_micro, daemon=True).start()
        entrada = None
    else:
        entrada = abrir_micro() if ajustes()["escucha"] else None
    log(f"=== escucha en tiempo real lista · equipo {equipo} · micro "
        f"{sd.query_devices(entrada.device)['name'] if entrada else ('SIMULADO' if simular else 'CERRADO (escucha OFF)')} "
        f"· altavoz {sd.query_devices(salida.stream.device)['name']}")
    estado("dormido")

    anillo = collections.deque(maxlen=int(8 / SEG_BLOQUE))   # 8 s de audio
    en_frase, voz_seguida, silencio_seguido, inicio_frase, revisado_en = False, 0, 0, 0, 0
    conv = None
    ceros_seguidos, aviso_mudo = 0, 0.0
    ult_ajustes, aj = 0.0, ajustes()
    barge_seguido = 0
    t_calla = time.time()   # ultima vez que Jarvis NO sonaba (para el tope anti-bucle)
    cola_audio = None; cola_avisada = False   # peticion encolada durante una tarea
    eco_g = 0.5                    # ganancia altavoz->micro estimada
    ult_voz_local = 0.0
    ult_wake_feed = 0.0
    diag_wake = 0
    diag_wcall = 0
    debug_wake = bool(cfg.get('live_wake_debug', False))
    hablaba = False
    idx = 0
    aviso_abrir = 0.0

    while True:
        # ---- MICRO-CERRADO: escucha OFF -> soltar el micro y esperar sin audio
        if not simular and not aj["escucha"]:
            if conv is not None:
                log("fin de conversacion (micro apagado)")
                conv.cerrar(); conv = None; voz_conv = 0
            if entrada is not None:
                try:
                    entrada.stop(); entrada.close()
                except Exception as e:
                    log(f"cerrar micro: {type(e).__name__}: {e}")
                entrada = None
                log("micro CERRADO (escucha OFF)")
            estado("dormido")
            while not aj["escucha"]:
                time.sleep(0.5)
                aj = ajustes(); ult_ajustes = time.time()
                salida.mudo = not aj["audio"] or "--mudo" in sys.argv
                if salida.mudo:
                    salida.vaciar()
                if os.path.exists(DESPERTAR):       # el anillo no enciende la escucha
                    try:
                        os.remove(DESPERTAR)
                    except OSError:
                        pass
        if not simular and entrada is None:
            try:
                entrada = abrir_micro()
            except Exception as e:                  # micro desenchufado u ocupado
                if time.time() - aviso_abrir > 600:
                    aviso_abrir = time.time()
                    log(f"AVISO: no puedo abrir el micro: {type(e).__name__}: {e}")
                    avisar("Señor, no consigo abrir el micrófono: no le oigo.", 10)
                time.sleep(5)
                aj = ajustes(); ult_ajustes = time.time()
                continue
            aviso_abrir = 0.0
            while not q.empty():                    # nada de audio de antes del apagado
                q.get_nowait()
            anillo.clear(); en_frase = False; voz_seguida = silencio_seguido = 0
            ceros_seguidos = 0
            log("micro ABIERTO (escucha ON)")
        bloque = q.get()
        idx += 1
        anillo.append(bloque)
        if time.time() - ult_ajustes > 0.5:
            aj = ajustes(); ult_ajustes = time.time()
            salida.mudo = not aj["audio"] or "--mudo" in sys.argv
            if simular:
                aj["escucha"] = True
            if salida.mudo and not simular:
                salida.vaciar()
            if simular:
                salida.mudo = "--con-audio" not in sys.argv
            if time.time() - ult_chk_modo > 5:      # ¿Pau activó el locutor?
                ult_chk_modo = time.time()
                loc_activo = locutor_activo()
                nuevo = (modo_cfg == "solo_voz") and loc_activo
                if nuevo != solo_voz:
                    solo_voz = nuevo
                    log(f"MODO de voz -> {'solo_voz' if solo_voz else 'wake provisional'}")
        # micro mudo (silencio digital) -> avisar una vez cada 10 min
        if not np.any(bloque):
            ceros_seguidos += 1
            if ceros_seguidos == 125 and time.time() - aviso_mudo > 600:
                aviso_mudo = time.time()
                log("AVISO: el micro entrega silencio digital (¿silenciado?)")
                avisar("Señor, su micrófono está silenciado: no le oigo.", 10)
        else:
            ceros_seguidos = 0
        p, r = oido.medir(bloque)
        # VAD: Silero (p) a veces da ~0 con la voz de Pau por el array AMD (con
        # supresion de ruido) AUNQUE la energia (r) sea alta y GPT-Live la
        # transcriba perfecta -> es_voz se quedaba SIEMPRE False y el turno no
        # se abria/cerraba bien (oido vacio, sin respuesta). Ahora es_voz por
        # ENERGIA real sobre el suelo (Silero AYUDA pero NO es obligatorio).
        umbral_voz = max(oido.suelo * float(cfg.get("live_voz_factor", 2.2)),
                         float(cfg.get("live_voz_min", 220.0)))
        es_voz = (r > umbral_voz) or (p > 0.5 and r > oido.suelo * 1.6)
        if es_voz:
            ult_voz_local = time.time()
        if debug_wake and conv is None and idx - diag_wake >= int(3.0 / SEG_BLOQUE):
            diag_wake = idx
            log(f"[mic] r={r:.0f} suelo={oido.suelo:.0f} p={p:.2f} "
                f"umbral_voz={umbral_voz:.0f} es_voz={es_voz} escucha={aj['escucha']}")

        # ------------------------------------------------ en conversacion
        if conv is not None:
            # LOG PERMANENTE de diagnóstico (cada ~3 s en charla): energía del micro
            # real (r=) para ver si capta voz al hablar, y estado. Así el log basta
            # para diagnosticar sin que Pau narre.
            if idx - diag_charla >= int(3.0 / SEG_BLOQUE):
                diag_charla = idx
                log(f"[charla] r={r:.0f} p={p:.2f} es_voz={es_voz} suelo={oido.suelo:.0f} "
                    f"turno_activo={turno.activo if turno else False} sonando={salida.sonando()}")
            # BACKSTOP ANTI-BUCLE: si Jarvis lleva sonando sin parar demasiado
            # (respuesta runaway o eco realimentado y el corte del bridge fallo),
            # cierro la charla: callo el altavoz y vuelvo a reposo.
            if not salida.sonando():
                t_calla = time.time()
            elif time.time() - t_calla > max_habla:
                log(f"ANTI-BUCLE: Jarvis llevaba hablando > {max_habla:.0f}s sin parar; corto y vuelvo a reposo")
                salida.vaciar(); conv.cerrar(); conv = None
                estado("dormido"); voz_conv = 0; t_calla = time.time(); continue
            if not conv.vivo or not aj["escucha"]:
                log(f"fin de conversacion ({'micro apagado' if not aj['escucha'] else 'relevo cerrado'})")
                conv.cerrar(); conv = None; estado("dormido"); voz_conv = 0; continue
            # ---- GPT-Live: VAD del SERVIDOR. Micro en CONTINUO, sin fin de turno
            # local, HALF-DUPLEX ESTRICTO (el eco de los altavoces NO corta ni
            # reabre: nada de barge-in acustico). ECAPA ya filtro al ABRIR. ----
            if conv.servidor_vad:
                hab = salida.sonando() or time.time() - salida.ult_sonido < eco_cola
                if hab:
                    estado("hablando", min(salida.nivel_ref(0.1) / 4000, 1))
                else:
                    # ENVÍO CONTINUO: mientras Jarvis NO habla, mandamos CADA bloque
                    # del micro a GPT-Live (el server-VAD cierra el turno). Nada de
                    # send-gating ni ECAPA por frase aquí: eso bloqueaba/troceaba el
                    # audio y GPT-Live se quedaba mudo (Pau: no contesta nunca).
                    try:
                        conv.mandar(bloque)
                        enviados += 1
                    except Exception:
                        conv.vivo = False
                    estado("escuchando", min(r / 2500, 1)) if es_voz else estado("dormido")
                # DIAGNÓSTICO (cada ~2 s): energía del micro real y estado half-duplex,
                # para ver si llega audio con señal o ceros.
                if idx - diag_charla >= int(2.0 / SEG_BLOQUE):
                    diag_charla = idx
                    log(f"[charla] hablando={hab} r={r:.0f} p={p:.2f} es_voz={es_voz} "
                        f"enviados={enviados} ceros={not bool(np.any(bloque))}")
                # cierre: despedida, botón de micro (arriba), o —en voz_mas_wake—
                # un buen rato de silencio (vuelve a reposo esperando «Jarvis»).
                real = max(salida.ult_sonido, ult_voz_local, conv.t_apertura)
                if conv.colgar and not salida.sonando():
                    log("Pau se ha despedido: cuelgo"); conv.cerrar(); conv = None; estado("dormido")
                elif not solo_voz and not salida.sonando() and time.time() - real > seg_conv:
                    log(f"{seg_conv:.0f}s de silencio: vuelvo a reposo (esperando «Jarvis»)")
                    conv.cerrar(); conv = None; estado("dormido")
                continue
            esperando = conv.herramientas > 0 or (conv.fin_habla is not None and
                                                  conv.esperando_primer_audio and
                                                  time.time() - conv.fin_habla < 15)
            # HALF-DUPLEX: mientras Jarvis habla (y una cola de eco despues) NO
            # escuchamos, para que su propia voz por los altavoces no abra turno.
            # Solo un barge-in MUY claro (voz fuerte y sostenida, no el eco) corta.
            if salida.sonando() or time.time() - salida.ult_sonido < eco_cola:
                if turno is not None and turno.activo:         # cerrar limpio un turno que seguia abierto
                    conv.control("voz_fin"); turno.activo = False
                # HALF-DUPLEX ESTRICTO: con altavoz (no auriculares) el micro capta
                # el PROPIO eco de Jarvis y el barge-in acustico lo cortaba a si mismo
                # (mic 2942 > eco esperado 231 mal estimado). Por defecto el barge-in
                # acustico esta DESACTIVADO: mientras Jarvis habla NO se corta por
                # micro; para interrumpir, el boton de micro de la ruedita o «Jarvis»
                # otra vez. (Con AURICULARES no hay eco; se puede reactivar con
                # live_barge_acustico:true.)
                if barge_acustico:
                    ref = salida.nivel_ref()
                    umbral = max(factor_barge * eco_g * ref, oido.suelo * 3.0, 500.0)
                    if salida.sonando() and p > 0.7 and r > umbral:
                        barge_seguido += 1
                    else:
                        barge_seguido = 0
                        if salida.sonando() and p < 0.3 and ref > 200:   # aprender el eco
                            eco_g = 0.95 * eco_g + 0.05 * min(r / ref, 3.0)
                    if barge_seguido >= 8:                     # voz MUY sostenida encima del eco
                        log(f"BARGE-IN: Pau habla encima (mic {r:.0f}, eco esperado {eco_g*ref:.0f})")
                        salida.vaciar()
                        conv.descartar = time.time()
                        turno.empezar(list(anillo)[-6:])
                        barge_seguido = 0; voz_conv = 0
                        estado("escuchando", min(r / 2500, 1))
                        continue
                if (barge_ecapa and verificar_locutor is not None and salida.sonando()):
                    # voz fuerte sostenida ENCIMA del eco -> comprobar si es PAU
                    if p > 0.7 and r > max(oido.suelo * 3.0, 600.0):
                        barge_seguido += 1
                    else:
                        barge_seguido = 0
                    if barge_seguido >= 4:
                        try:
                            n_vp = min(int(1.5 / SEG_BLOQUE), len(anillo))
                            es_pau_barge = bool(verificar_locutor(np.concatenate(list(anillo)[-n_vp:]), activacion=True, texto=None))
                        except Exception as e:
                            log(f"barge ECAPA: {type(e).__name__}: {e}"); es_pau_barge = False
                        if es_pau_barge:
                            if cola_peticiones and getattr(conv, "herramientas", 0) > 0:
                                # Jarvis EJECUTA una tarea -> NO interrumpir: encolar
                                n_cola = min(int(2.5 / SEG_BLOQUE), len(anillo))
                                cola_audio = list(anillo)[-n_cola:]
                                if not cola_avisada:
                                    cola_avisada = True
                                    log("PETICION ENCOLADA (Pau habla durante una tarea): «termino esto y voy»")
                                    try: avisar("Un momento, Señor; termino esto y voy.", 8)
                                    except Exception: pass
                                barge_seguido = 0; continue
                            log(f"BARGE-IN (ECAPA=Pau): corto a Jarvis y escucho (mic {r:.0f})")
                            salida.vaciar(); conv.descartar = time.time()
                            try: conv.control("voz_inicio")
                            except Exception: pass
                            turno.empezar(list(anillo)[-6:])
                            barge_seguido = 0; voz_conv = 0
                            estado("escuchando", min(r / 2500, 1)); continue
                        barge_seguido = 0
                estado("hablando", min(salida.nivel_ref(0.1) / 4000, 1))
                continue
            barge_seguido = 0
            # FLUSH de la cola: tarea terminada (no suena, sin herramienta activa)
            # y habia una peticion encolada -> procesarla ahora como nuevo turno.
            if cola_audio is not None and getattr(conv, "herramientas", 0) == 0 and not salida.sonando():
                log("proceso la peticion que estaba ENCOLADA")
                try: conv.control("voz_inicio")
                except Exception: pass
                turno.empezar(cola_audio); turno.ult_voz = time.time()
                cola_audio = None; cola_avisada = False; voz_conv = 0
                estado("escuchando", 0.3); continue
            # Actividad REAL (lo que transcribe Gemini, lo que habla Jarvis, la
            # apertura de la charla y un turno vivo), NUNCA el ruido del micro.
            real = max(conv.ult_oido, salida.ult_sonido, conv.t_apertura,
                       time.time() if (turno.activo or esperando) else 0.0)
            if turno.activo:
                turno.bloque(bloque, es_voz)
                estado("escuchando", min(r / 2500, 1))
            else:
                # Abrir turno SOLO con voz clara y sostenida (no un golpe de ruido
                # ni una conversacion de fondo floja): 400 ms por encima del suelo.
                voz_fuerte = p > 0.6 and r > max(oido.suelo * 2.2, 350.0)
                voz_conv = voz_conv + 1 if voz_fuerte else 0
                if voz_conv >= 5:
                    # En solo_voz: antes de abrir el turno (y mandar a Gemini),
                    # comprobar que ESTE tramo es la voz de Pau; si no, se descarta
                    # SIN cerrar la charla (compañeros/ruido no le hacen responder).
                    ok_pau = True
                    if solo_voz and locutor_por_turno and verificar_locutor is not None:
                        try:
                            ok_pau = verificar_locutor(np.concatenate(list(anillo)[-buf_turno:]),
                                                       activacion=False, texto=None)
                        except Exception as e:
                            log(f"verificar locutor (turno): {type(e).__name__}: {e} (acepto)")
                    voz_conv = 0
                    if ok_pau:
                        turno.empezar(list(anillo)[-7:])
                        estado("escuchando", min(r / 2500, 1))
                    else:
                        if time.time() - aviso_ajeno > 30:
                            aviso_ajeno = time.time()
                            log("tramo IGNORADO en charla: no es la voz de Pau")
                        estado("dormido")
                elif esperando:
                    estado("pensando")
                elif time.time() - real < grace_escucha:
                    estado("escuchando", min(r / 2500, 1))      # ventana corta de respuesta
                else:
                    # En calma la ruedita vuelve a REPOSO (Pau: "no para de
                    # escuchar"): el anillo NO se queda en escuchando. La charla
                    # sigue abierta unos segundos mas por si continua sin "Jarvis".
                    estado("dormido")
            # Cierre: al despedirse (SIEMPRE), con el botón del micro (arriba), y
            # SOLO en modo provisional por inactividad larga. En solo_voz NO hay
            # cierre por tiempo (Pau: "no quiero limitante de tiempo"): la charla
            # queda abierta y el filtro de locutor decide a quién responde.
            if conv.colgar and not salida.sonando():
                log("Pau se ha despedido: cuelgo"); conv.cerrar(); conv = None
                estado("dormido"); voz_conv = 0
            elif (not solo_voz and not turno.activo and not esperando
                  and time.time() - real > seg_conv):
                log(f"{seg_conv:.0f}s sin actividad (modo provisional): vuelvo a reposo")
                conv.cerrar(); conv = None; estado("dormido"); voz_conv = 0
            continue

        # ------------------------------------------------ dormido
        despertar_ya = False
        if os.path.exists(DESPERTAR):
            try:
                os.remove(DESPERTAR)
            except OSError:
                pass
            despertar_ya = True
            desp.ult_texto = ""
            log("despierto por el anillo")
        if not aj["escucha"]:
            if debug_wake and idx - diag_wcall >= int(5.0 / SEG_BLOQUE):
                diag_wcall = idx
                log("[wake-call] NO invoco wake: escucha OFF (micro de la ruedita apagado)")
            en_frase = False
            continue
        # WAKE por Porcupine (reposo): fiable. Al detectar «Jarvis», ECAPA
        # confirma que es Pau (umbral de es_pau); si sí, abre la charla GPT-Live.
        if wake is not None and not solo_voz:
            hit = False
            # HALF-DUPLEX en el WAKE: NO detectar «Jarvis» mientras Jarvis habla (o
            # su eco por los altavoces), para que su propia voz no auto-abra. (Solo
            # gatea la DETECCIÓN; un despertar manual/anillo sí abre.)
            hablando = salida.sonando() or time.time() - salida.ult_sonido < eco_cola
            # Solo corre el detector cuando hay voz (o justo después) y Jarvis NO
            # habla: en silencio NO consume CPU (Pau: nada de quemar el portátil).
            # Alimentar a Vosk EN CONTINUO mientras Jarvis no habla. El gate por
            # nivel (r>suelo*1.5) fallaba con el micro de escritorio ruidoso: el
            # suelo se calibra alto y la voz de Pau no lo superaba -> nunca se
            # alimentaba y nunca disparaba. El filtro de CONFIANZA del FINAL
            # (live_wake_conf) evita que el ruido dispare. CPU baja (KWS 2 palabras).
            if not hablando:
                if debug_wake and idx - diag_wcall >= int(2.0 / SEG_BLOQUE):
                    diag_wcall = idx
                    log(f"[wake-call] motor «{getattr(wake, 'keyword', '?')}» invocado "
                        f"(r={r:.0f} es_voz={es_voz})")
                try:
                    hit = wake.procesar(bloque)
                except Exception as e:
                    log(f"WAKE procesar: {type(e).__name__}: {e}")
            if hit:
                ok_pau = True
                if verificar_locutor is not None:
                    try:
                        # ~2,5 s de audio (el «Jarvis» + contexto) para que ECAPA dé
                        # un embedding estable; un tramo muy corto baja el score.
                        n_vp = min(int(4.0 / SEG_BLOQUE), len(anillo))
                        _vp = np.concatenate(list(anillo)[-n_vp:])
                        if debug_wake:
                            _guardar_captura_wake(_vp)
                        ok_pau = verificar_locutor(_vp, activacion=True, texto="Jarvis")
                    except Exception as e:
                        log(f"ECAPA wake: {type(e).__name__}: {e} (acepto)")
                if ok_pau:
                    log(f"WAKE «{wake.keyword}» detectado + Pau confirmado (ECAPA) -> abro")
                    desp.ult_texto = "Jarvis"
                    despertar_ya = True
                else:
                    log("WAKE «Jarvis» pero NO es la voz de Pau (ECAPA): ignorado")
                    estado("dormido")
            elif not es_voz and not despertar_ya:
                estado("dormido")           # reposo real: la ruedita no se queda en «escuchando»
            if not despertar_ya:
                continue          # con Porcupine no usamos la acumulación whisper
        if es_voz:
            voz_seguida += 1; silencio_seguido = 0
        else:
            silencio_seguido += 1; voz_seguida = 0 if silencio_seguido > 2 else voz_seguida
        if not en_frase and voz_seguida >= 3:
            en_frase, inicio_frase, revisado_en = True, idx - 6, 0
        if en_frase:
            dur = (idx - inicio_frase) * SEG_BLOQUE
            # revisar al llegar a 2 s de frase (o al acabar si es mas corta) y
            # luego cada 3 s mientras siga hablando ("... oye Jarvis")
            if (revisado_en == 0 and (dur >= 2.0 or silencio_seguido >= 5)) or \
               (revisado_en and idx - revisado_en >= int(3.0 / SEG_BLOQUE) and dur < 30):
                n = min(int(2.4 / SEG_BLOQUE), idx - inicio_frase, len(anillo))
                if revisado_en == 0:
                    trozo = list(anillo)[-(idx - inicio_frase):][:n] if idx - inicio_frase <= len(anillo) else list(anillo)[-n:]
                else:
                    trozo = list(anillo)[-n:]
                desp.revisar(np.concatenate(trozo))
                revisado_en = idx
            if silencio_seguido >= 8:
                # Frase terminada. En solo_voz, si es la voz de Pau, abre la
                # charla SIN necesidad de "Jarvis" (Pau: micro siempre activo,
                # responde a su voz). Otras voces/ruido: se descartan aquí.
                if solo_voz and not despertar_ya:
                    n_u = min(idx - inicio_frase, len(anillo))
                    voz_u = np.concatenate(list(anillo)[-n_u:]) if n_u > 0 else None
                    try:
                        if voz_u is not None and (verificar_locutor is None or
                                verificar_locutor(voz_u, activacion=True, texto=desp.ult_texto or None)):
                            fin_frase_pend = True
                        elif voz_u is not None:
                            if time.time() - aviso_ajeno > 30:
                                aviso_ajeno = time.time()
                                log("frase IGNORADA: no es la voz de Pau (solo_voz)")
                    except Exception as e:
                        log(f"verificar locutor (apertura): {type(e).__name__}: {e} (acepto)")
                        fin_frase_pend = True
                en_frase = False
        abrir_voz = fin_frase_pend
        if desp.activado.is_set() or despertar_ya or abrir_voz:
            desp.activado.clear()
            fin_frase_pend = False
            # Gate de activación por VOZ de la palabra "Jarvis" (modo wake): solo
            # cuando se abre diciendo "Jarvis" (no por el anillo ni por solo_voz,
            # que ya verifican la voz). es_pau está apagado por defecto -> True.
            if (not despertar_ya and not abrir_voz
                    and verificar_locutor is not None and en_frase):
                n_vp = min(idx - inicio_frase, len(anillo))
                voz_vp = np.concatenate(list(anillo)[-n_vp:]) if n_vp > 0 else None
                try:
                    ok_pau = voz_vp is None or verificar_locutor(voz_vp, activacion=True, texto=desp.ult_texto)
                except Exception as e:
                    log(f"verificar locutor: {type(e).__name__}: {e} (acepto)"); ok_pau = True
                if not ok_pau:
                    log(f"activacion IGNORADA: no reconozco la voz como Pau · oido {desp.ult_texto!r}")
                    estado("dormido"); en_frase = False; continue
            estado("escuchando", 0.3, "Le escucho")
            t0 = time.time()
            try:
                conv = Conversacion(cfg, salida, equipo)
            except Exception as e:
                log(f"relevo de tiempo real NO disponible ({type(e).__name__}: {e}); uso el puente clasico")
                conv = None
                clasico(q, oido, puente, salida, anillo, idx - inicio_frase if not despertar_ya else 0)
                estado("dormido"); en_frase = False
                continue
            log(f"CONVERSACION abierta ({conv.modelo}) en {time.time()-t0:.2f}s · oido: {desp.ult_texto!r}")
            actividad("Conversación por voz abierta")
            salida.tocar_tono()
            turno = Turno(conv, ft, cfg)
            voz_conv = 0
            # lo dicho desde el principio de la frase (incluido "Jarvis, ..." o,
            # en solo_voz, la frase que abrió la charla): es el primer turno
            if despertar_ya or (en_frase or abrir_voz):
                # drena lo encolado (incluida la frase inmediata al «Jarvis», que
                # llega durante la verificacion ECAPA) para NO perderla.
                while not q.empty():
                    b = q.get_nowait(); anillo.append(b); idx += 1
                if despertar_ya and not (en_frase or abrir_voz):
                    # wake por «Jarvis»: arranca el turno con el audio inmediato
                    # posterior al wake (la pregunta); el resto lo captura el bucle.
                    nb = min(int(2.0 / SEG_BLOQUE), len(anillo)); buf = list(anillo)[-nb:]
                else:
                    n = min(idx - inicio_frase, len(anillo)); buf = list(anillo)[-min(n, len(anillo)):]
                if conv.servidor_vad:
                    # GPT-Live: la frase de apertura va por streaming continuo
                    # (sin abrir "turno" local); el VAD del servidor hace el resto.
                    for b in buf:
                        try:
                            conv.mandar(b)
                        except Exception:
                            break
                else:
                    turno.empezar(buf)
                    turno.ult_voz = ult_voz_local
            en_frase = False


def clasico(q, oido, puente, salida, anillo, bloques_previos):
    """Plan B sin relevo: graba con el VAD (fin a 1 s de silencio, max 40 s)
    y usa /turn del puente de siempre."""
    frames = list(anillo)[-bloques_previos:] if bloques_previos > 0 else []
    silencio, habla, t0 = 0, bool(frames), time.time()
    while True:
        b = q.get(); frames.append(b)
        p, r = oido.medir(b)
        if p > 0.5 and r > oido.suelo * 1.6:
            habla, silencio = True, 0
        else:
            silencio += 1
        if habla and silencio >= 13:
            break
        if not habla and time.time() - t0 > 8:
            return
        if time.time() - t0 > 40:
            break
    estado("pensando")
    try:
        wav = puente.turno(np.concatenate(frames))
        if wav and not salida.mudo:
            with wave.open(io.BytesIO(wav)) as w:
                pcm = w.readframes(w.getnframes()); rate = w.getframerate()
            if rate != RATE_OUT:
                x = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
                x = np.interp(np.arange(0, len(x), rate / RATE_OUT), np.arange(len(x)), x)
                pcm = x.astype(np.int16).tobytes()
            estado("hablando")
            salida.poner(pcm)
            while salida.sonando():
                time.sleep(0.1)
    except Exception as e:
        log(f"puente clasico: {type(e).__name__}: {e}")


if __name__ == "__main__":
    if True:
        try:
            main()
        except KeyboardInterrupt:
            pass
        except Exception as e:
            import traceback
            log(f"CAIDA: {type(e).__name__}: {e}\n{traceback.format_exc()}")
            estado("dormido")
            sys.exit(1)          # la tarea programada lo relanza (RestartOnFailure)
