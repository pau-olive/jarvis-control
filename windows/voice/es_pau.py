"""Reconocimiento de locutor para la voz EN TIEMPO REAL: ¿quien habla es Pau?

Capa fina y ENCHUFABLE para `jarvis_live.py`. No toca la escucha: expone UNA
funcion, `es_pau(audio) -> bool`, que el cliente llama (a) tras oir "Jarvis",
antes de abrir conversacion, y (b) opcionalmente al empezar cada turno. Si la voz
no es la de Pau, devuelve False y el cliente la ignora (no despierta, no manda
audio al relevo, no responde).

====================================================================
POR QUE ESTA REESCRITO (el intento anterior "era una mierda", 8/10/2026)
--------------------------------------------------------------------
El intento previo (voz_huella.py) usaba CAM++ (3D-Speaker) por ONNX con un
preprocesado CASERO (banco de filtros mel escrito a mano) y, de respaldo, un
wespeaker metido a la fuerza (160.000 muestras fijas + una "mask" inventada de
589). Medido con la huella real de Pau y voces TTS de impostor:
    Pau (dejando-uno-fuera): min 0,605  media 0,837
    impostores TTS:          max 0,300  (margen +0,305 EN LIMPIO)
Parece bien, pero fallaba de verdad porque:
  1. El liston de ACTIVACION estaba en 0,25, por DEBAJO de varios impostores
     (0,25-0,30) -> despertaba con voces ajenas.
  2. Nunca bloqueaba de verdad: config `voz_modo: "abierto"`.
  3. Nunca se conecto a la voz nueva (jarvis_live.py no lo llamaba).
  4. Sin normalizacion de score ni robustez: en aula ruidosa, con otro microfono
     o con frases cortas, el score de Pau cae al rango de los impostores (una
     grabacion real suya dio 0,274). Margen util ~0, falsos positivos/negativos.
Por eso ahora el MOTOR es intercambiable y se recomienda uno PROBADO:
  * "eagle"       -> Picovoice Eagle (on-device, producto comercial maduro)
  * "speechbrain" -> SpeechBrain ECAPA-TDNN (EER ~0,8% en VoxCeleb, estandar)
  * "campp"       -> el CAM++ de antes, solo como ultimo recurso
====================================================================

A prueba de quedarse mudo (Pau: "si falla y no me reconoce, que no se quede mudo
para siempre"):
  * APAGADO por defecto: sin `live_verificar_locutor: true`, SIEMPRE True.
  * Si el motor/huella no cargan -> True + aviso en el log (nunca mudo).
  * Palabra clave de respaldo (`live_locutor_clave`, por defecto "contrasena
    jarvis"): si se transcribe, se acepta aunque el parecido no llegue.
  * Auto-relax: tras varios rechazos seguidos baja el liston un rato y lo avisa.

Config (config.json):
  live_verificar_locutor      false   -> interruptor general
  live_locutor_motor          "eagle" -> eagle | speechbrain | campp | off
  picovoice_access_key        ""      -> clave gratis de console.picovoice.ai (Eagle)
  live_umbral_locutor         0.50    -> liston turno (0..1)
  live_umbral_locutor_activacion 0.45 -> liston al despertar (solo ~1-2 s de voz)
  live_locutor_clave          "contrasena jarvis"
  live_locutor_relax          0.08    -> cuanto afloja el auto-relax
  live_locutor_rechazos_relax 4
  live_locutor_relax_seg      20

Ficheros de huella (POR MAQUINA, el microfono cambia el vector):
  locutor_eagle.pfp   perfil de Eagle         (lo crea grabame.py)
  locutor_ecapa.npy   embedding ECAPA de Pau  (lo crea grabame.py)
  huella.json         huella CAM++ (legado)
"""
import json, os, time
import numpy as np

DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(DIR, "config.json")
ECAPA_DIR = os.path.join(DIR, "modelos", "ecapa-sb")


def _preparar_ecapa_offline():
    """Si el modelo ECAPA ya esta descargado en modelos/ecapa-sb, fuerza modo
    offline de huggingface para que NO toque internet al arrancar (si no, cada
    arranque hace una peticion a HF que anade latencia y falla sin red)."""
    try:
        if os.path.exists(os.path.join(ECAPA_DIR, "embedding_model.ckpt")):
            os.environ.setdefault("HF_HUB_OFFLINE", "1")
            os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
        os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    except Exception:
        pass


def _ecapa_local_strategy():
    """COPY_SKIP_CACHE: copia los ficheros a modelos/ecapa-sb (sin symlinks, que
    en Windows sin modo desarrollador dan WinError 1314) y no duplica en caché."""
    from speechbrain.utils.fetching import LocalStrategy
    return LocalStrategy.COPY_SKIP_CACHE

try:
    from jarvis_live import log as _log
except Exception:
    def _log(m): print("[es_pau]", m)

_estado = {"cfg_mtime": 0.0, "cfg": {}, "backend": "NO", "motor": None,
           "rechazos": 0, "relax_hasta": 0.0}


def _cfg():
    try:
        m = os.path.getmtime(CONFIG)
        if m != _estado["cfg_mtime"]:
            with open(CONFIG, encoding="utf-8-sig") as f:
                _estado["cfg"] = json.load(f)
            _estado["cfg_mtime"] = m
            _estado["backend"] = "NO"            # releer config -> recargar motor
            _estado["motor"] = None
    except Exception:
        pass
    return _estado["cfg"]


def activo():
    return bool(_cfg().get("live_verificar_locutor", False))


# --------------------------------------------------------------------------- #
# Backends. Cada uno: disponible() -> bool ; score(audio_int16_16k) -> 0..1|None
# --------------------------------------------------------------------------- #
class _Eagle:
    """Picovoice Eagle: reconocimiento de locutor on-device, producto maduro.
    Necesita `pip install pveagle`, una AccessKey (gratis en
    console.picovoice.ai) y el perfil locutor_eagle.pfp (lo crea grabame.py)."""
    nombre = "eagle"

    def __init__(self, cfg):
        self.rec = None
        key = cfg.get("picovoice_access_key") or os.environ.get("PV_ACCESS_KEY", "")
        pfp = os.path.join(DIR, "locutor_eagle.pfp")
        if not key or not os.path.exists(pfp):
            self._motivo = "falta AccessKey o locutor_eagle.pfp"
            return
        import pveagle
        with open(pfp, "rb") as f:
            prof = pveagle.EagleProfile.from_bytes(f.read())
        self.rec = pveagle.create_recognizer(access_key=key, speaker_profiles=[prof])
        self.frame = self.rec.frame_length          # muestras por process()
        self._motivo = ""

    def disponible(self):
        return self.rec is not None

    def score(self, audio):
        x = np.asarray(audio, dtype=np.int16).ravel()
        if len(x) < self.frame:
            return None
        mejor = 0.0
        for i in range(0, len(x) - self.frame + 1, self.frame):
            sc = self.rec.process(x[i:i + self.frame].tolist())
            if sc:
                mejor = max(mejor, float(sc[0]))    # un solo perfil enrolado
        return mejor


class _SpeechBrain:
    """SpeechBrain ECAPA-TDNN (spkrec-ecapa-voxceleb, EER ~0,8% VoxCeleb).
    Necesita `pip install speechbrain torch` y el embedding locutor_ecapa.npy."""
    nombre = "speechbrain"

    def __init__(self, cfg):
        self.enc = None
        emb = os.path.join(DIR, "locutor_ecapa.npy")
        if not os.path.exists(emb):
            self._motivo = "falta locutor_ecapa.npy"
            return
        _preparar_ecapa_offline()      # modelo LOCAL, sin tocar internet al arrancar
        import torch
        from speechbrain.inference.speaker import EncoderClassifier
        self._torch = torch
        self.enc = EncoderClassifier.from_hparams(
            source="speechbrain/spkrec-ecapa-voxceleb",
            savedir=ECAPA_DIR,
            run_opts={"device": "cpu"},
            local_strategy=_ecapa_local_strategy())
        self.ref = np.load(emb)
        self.ref = self.ref / (np.linalg.norm(self.ref) + 1e-9)
        self._motivo = ""

    def disponible(self):
        return self.enc is not None

    def _emb(self, x):
        with self._torch.no_grad():
            e = self.enc.encode_batch(self._torch.tensor(x)[None, :]).squeeze().cpu().numpy()
        return e / (np.linalg.norm(e) + 1e-9)

    def score(self, audio):
        x = np.asarray(audio, dtype=np.float32).ravel() / 32768.0
        if len(x) < 8000:
            return None
        # Audio largo (p. ej. «Hey Jarvis, qué día es hoy»): PROMEDIAR embeddings
        # de ventanas de 2,5 s (como el enrolamiento) en vez de un solo embedding
        # del trozo. Un trozo corto baila (0,44-0,69); el promedio es estable
        # (~0,67-0,76, como el held-out del enrolamiento).
        W = int(16000 * 2.5); H = int(16000 * 1.25)
        if len(x) <= int(16000 * 3.2):
            e = self._emb(x)
        else:
            embs = []
            for i in range(0, len(x) - W + 1, H):
                seg = x[i:i + W]
                if float(np.sqrt(np.mean(seg * seg))) < 0.004:   # salta silencios
                    continue
                embs.append(self._emb(seg))
            if not embs:
                e = self._emb(x)
            else:
                m = np.mean(embs, axis=0)
                e = m / (np.linalg.norm(m) + 1e-9)
        return float((np.dot(e, self.ref) + 1.0) / 2.0)      # coseno -> 0..1


class _Campp:
    """CAM++ de antes (voz_huella + huella.json). Solo ultimo recurso."""
    nombre = "campp"

    def __init__(self, cfg):
        self.vz = None
        try:
            import voz_huella as vh
            self.vh = vh
            d = json.load(open(os.path.join(DIR, "huella.json"), encoding="utf-8"))
            self.huella = d.get("huella")
            self.fondo = vh.cargar_fondo()
            if self.huella and os.path.exists(vh.MODELO_CAM):
                self.vz = vh.VectorizadorCam()
            self._motivo = "" if self.vz else "falta huella.json o campplus.onnx"
        except Exception as e:
            self._motivo = f"{type(e).__name__}: {e}"

    def disponible(self):
        return self.vz is not None

    def score(self, audio):
        v = self.vz.de_audio(np.asarray(audio))
        if not v:
            return None
        p = self.vh.parecido(v, self.huella, self.fondo)      # coseno crudo (-1..1)
        return None if p is None else (p + 1.0) / 2.0          # -> 0..1


_BACKENDS = {"eagle": _Eagle, "speechbrain": _SpeechBrain, "campp": _Campp}


def _cargar():
    if _estado["backend"] != "NO":
        return _estado["backend"]
    c = _cfg()
    motor = (c.get("live_locutor_motor", "eagle") or "off").lower()
    if motor in ("off", "none", ""):
        _estado["backend"] = None
        return None
    cls = _BACKENDS.get(motor)
    if cls is None:
        _log(f"es_pau: motor desconocido {motor!r}; dejo pasar")
        _estado["backend"] = None
        return None
    try:
        b = cls(c)
    except Exception as e:
        _log(f"es_pau: el motor {motor} no carga ({type(e).__name__}: {e}); dejo pasar")
        _estado["backend"] = None
        return None
    if not b.disponible():
        _log(f"es_pau: motor {motor} no disponible ({getattr(b,'_motivo','?')}); dejo pasar")
        _estado["backend"] = None
        return None
    _estado["backend"] = b
    _estado["motor"] = motor
    _log(f"es_pau: locutor LISTO con motor {motor}")
    return b


def parecido_pau(audio):
    """Score 0..1 del audio contra la huella de Pau (mayor = mas Pau), o None."""
    b = _cargar()
    if not b:
        return None
    try:
        return b.score(np.asarray(audio))
    except Exception as e:
        _log(f"es_pau: fallo al medir ({type(e).__name__}: {e})")
        return None


def _umbral(activacion):
    c = _cfg()
    if activacion:
        return float(c.get("live_umbral_locutor_activacion", 0.45))
    return float(c.get("live_umbral_locutor", 0.50))


def es_pau(audio, activacion=False, texto=None):
    """¿La voz de este audio es la de Pau?  audio = PCM int16 mono a 16 kHz (el
    mismo que maneja jarvis_live). activacion=True al despertar (liston mas laxo).
    texto = lo transcrito, por si lleva la palabra clave de respaldo.

    Devuelve True para ACEPTAR (incluido todo dudoso, filtro apagado o motor no
    disponible): nunca deja a Pau mudo por sorpresa.
    """
    if not activo():
        return True
    b = _cargar()
    if not b:
        return True
    c = _cfg()
    clave = (c.get("live_locutor_clave", "contrasena jarvis") or "").strip().lower()
    if clave and texto:
        t = texto.lower().translate(str.maketrans("áéíóúü", "aeiouu"))
        if clave in t:
            _log("es_pau: palabra clave de respaldo -> acepto")
            _estado["rechazos"] = 0
            return True
    p = parecido_pau(audio)
    if p is None:
        return True
    umbral = _umbral(activacion)
    relax = float(c.get("live_locutor_relax", 0.08))
    n_relax = int(c.get("live_locutor_rechazos_relax", 4))
    ahora = time.time()
    umbral_ef = umbral - relax if ahora < _estado["relax_hasta"] else umbral
    ok = p >= umbral_ef
    if ok:
        _estado["rechazos"] = 0
    else:
        _estado["rechazos"] += 1
        if _estado["rechazos"] >= n_relax and _estado["relax_hasta"] < ahora:
            _estado["relax_hasta"] = ahora + float(c.get("live_locutor_relax_seg", 20))
            _log(f"es_pau: {_estado['rechazos']} rechazos seguidos -> aflojo a "
                 f"{umbral - relax:.2f} {c.get('live_locutor_relax_seg',20)}s")
    _log(f"es_pau[{_estado['motor']}]: score {p:.3f} vs liston {umbral_ef:.2f}"
         f"{' (activacion)' if activacion else ''} -> {'PAU' if ok else 'OTRO'}")
    return ok
