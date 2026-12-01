"""Trozo comun del reconocimiento de locutor: vector de voz, fondo y parecido.

Lo usan el entrenador (entrenar-voz.py) y la escucha (jarvis_voice.py), para que
midan EXACTAMENTE igual. Si cada uno lo calculara a su manera, el liston medido
al entrenar no valdria para decidir en caliente.

Por que hace falta CENTRAR: el vector de hablante de Vosk tiene una componente
enorme comun a cualquier voz. Comparando en crudo, dos personas distintas salen
parecidisimas. Restando la media de un fondo de voces variadas queda solo lo que
distingue a una persona. Medido aqui con dos voces controladas y un fondo de 8
voces ajenas: margen en crudo +0.188, centrado +0.353 (el doble).
"""
import json, os, wave
from math import gcd
import numpy as np

def _opciones_onnx(ort):
    """Sesiones ONNX SIN el arena de memoria y con un solo hilo.

    6/09/2026 - Pau: "no tengo apps casi ejecutandose y no tengo RAM". Medido:
    `jarvis_voice.py` ocupaba **2.564 MB de memoria privada** con unos modelos
    que en disco pesan 57 MB (Vosk) + 52 MB (locutor) -- veinticinco veces lo que
    deberia. La causa es el *arena* de ONNX Runtime, que reserva bloques grandes
    por adelantado y no los devuelve, mas un hilo por nucleo con su propia
    reserva. Aqui se apaga el arena y se deja un solo hilo: estos modelos se
    ejecutan en milisegundos, no necesitan paralelismo.
    """
    so = ort.SessionOptions()
    so.enable_cpu_mem_arena = False
    so.enable_mem_pattern = False
    so.intra_op_num_threads = 1
    so.inter_op_num_threads = 1
    return so


DIR = os.path.dirname(os.path.abspath(__file__))
FONDO = os.path.join(DIR, "fondo-voz.json")
RATE = 16000


def leer_wav(ruta):
    """WAV -> muestras int16 a 16 kHz, mono, con remuestreo DE VERDAD.

    Quedarse con una muestra de cada N (lo facil) mete aliasing y emborrona
    justo lo que identifica una voz: con eso medido, dos voces distintas daban
    0.99 de parecido."""
    with wave.open(ruta) as w:
        d = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
        if w.getnchannels() > 1:
            d = d.reshape(-1, w.getnchannels())[:, 0]
        sr = w.getframerate()
    if sr != RATE:
        from scipy.signal import resample_poly
        g = gcd(sr, RATE)
        d = resample_poly(d.astype(float), RATE // g, sr // g)
        d = np.clip(d, -32768, 32767).astype(np.int16)
    return d


MODELO_CAM = os.path.join(DIR, "modelos", "campplus.onnx")
MODELO_ECAPA = os.path.join(DIR, "modelos", "wespeaker.onnx")
ECAPA_MUESTRAS = 160000    # el modelo pide EXACTAMENTE 10 s a 16 kHz
ECAPA_TRAMAS = 589         # y una segunda entrada "mask" de este tamano


def fbank(x, n_mels=80, win=400, hop=160, nfft=512, sr=RATE):
    """80 filtros mel: lo que CAM++ espera como entrada.

    CAM++ no traga audio crudo (ECAPA si), asi que este paso hay que darlo aqui.
    Se resta la media por canal (CMN), que es lo que hace su preprocesado
    original y sin lo cual los vectores no valen.
    """
    x = np.asarray(x, dtype=np.float32).ravel() / 32768.0
    if len(x) < win + hop * 4:
        return None
    h2m = lambda f: 2595 * np.log10(1 + f / 700)
    m2h = lambda m: 700 * (10 ** (m / 2595) - 1)
    pts = m2h(np.linspace(h2m(20), h2m(sr / 2), n_mels + 2))
    b = np.floor((nfft + 1) * pts / sr).astype(int)
    fb = np.zeros((n_mels, nfft // 2 + 1))
    for i in range(n_mels):
        l, c, r = b[i], b[i + 1], b[i + 2]
        for j in range(l, c): fb[i, j] = (j - l) / max(c - l, 1)
        for j in range(c, r): fb[i, j] = (r - j) / max(r - c, 1)
    n = 1 + (len(x) - win) // hop
    tr = np.stack([x[i * hop:i * hop + win] * np.hamming(win) for i in range(n)])
    m = np.log(np.maximum((np.abs(np.fft.rfft(tr, nfft)) ** 2) @ fb.T, 1e-10))
    return (m - m.mean(0)).astype(np.float32)


class VectorizadorCam:
    """Vector de voz con CAM++ (3D-Speaker) por ONNX. El motor preferido.

    Elegido MIDIENDO, no por lo que dicen los papers. El 1/09, con 4 grabaciones
    reales de Pau y 12 de otras 6 personas:
        CAM++  voz de Pau 0,590-0,684 | ajenas max 0,332 | margen +0,258
        ECAPA  voz de Pau 0,374-0,562 | ajenas max 0,164 | margen +0,210
    CAM++ separa mas, y sobre todo su PEOR caso propio (0,590) queda muy por
    encima del liston: eso es lo que hace que reconozca a Pau siempre, que es lo
    que el pidio. ECAPA se queda en 0,374 en su peor grabacion, mas al borde.
    """

    def __init__(self, ruta=None):
        import onnxruntime as ort
        self._s = ort.InferenceSession(ruta or MODELO_CAM,
                                       sess_options=_opciones_onnx(ort),
                                       providers=["CPUExecutionProvider"])

    def de_audio(self, audio):
        f = fbank(audio)
        if f is None:
            return None
        try:
            v = self._s.run(None, {"feats": f[None, ...]})[0].ravel()
        except Exception:
            return None
        n = float(np.linalg.norm(v))
        return (v / n).tolist() if n > 1e-9 else None

    def de_wav(self, ruta):
        return self.de_audio(leer_wav(ruta))


class VectorizadorEcapa:
    """Vector de voz con ECAPA/ResNet34 (wespeaker) por ONNX.

    Por que sustituye a Vosk: el modelo de hablante de Vosk son 14 MB y necesita
    MUCHA voz para dar un vector. En la practica no lo conseguia ni con 20
    segundos ("no he podido medir la voz en 21.3s"), y con los ~1,5 s del preroll
    no lo lograba nunca: por eso la activacion no podia comprobar quien hablaba.
    Este necesita ~2 s y separa mucho mejor. Medido el 1/09 con 42 grabaciones
    reales de Pau: separacion +0,327 EN CRUDO, frente al +0,188 de Vosk sin
    centrar y +0,353 con el truco del fondo. Y no hace falta PyTorch: las dos
    maquinas ya tienen onnxruntime (lo usa openWakeWord).

    Trampa del modelo, que no viene documentada: NO acepta audio de longitud
    libre. Exige 160.000 muestras exactas y una segunda entrada `mask` de 589
    posiciones que marca que parte es audio de verdad y que parte es relleno.
    """

    def __init__(self, ruta=None):
        import onnxruntime as ort
        self._s = ort.InferenceSession(ruta or MODELO_ECAPA,
                                       sess_options=_opciones_onnx(ort),
                                       providers=["CPUExecutionProvider"])

    def de_audio(self, audio):
        x = np.asarray(audio, dtype=np.float32).ravel()
        if len(x) < RATE // 2:          # menos de medio segundo: no hay nada que medir
            return None
        real = min(len(x), ECAPA_MUESTRAS)
        if len(x) >= ECAPA_MUESTRAS:
            i = (len(x) - ECAPA_MUESTRAS) // 2
            y = x[i:i + ECAPA_MUESTRAS]
        else:
            y = np.pad(x, (0, ECAPA_MUESTRAS - len(x)))
        m = np.zeros((1, ECAPA_TRAMAS), dtype=np.float32)
        m[0, :max(1, int(round(real / ECAPA_MUESTRAS * ECAPA_TRAMAS)))] = 1.0
        try:
            v = self._s.run(None, {"waveform": y.reshape(1, ECAPA_MUESTRAS),
                                   "mask": m})[0].ravel()
        except Exception:
            return None
        n = float(np.linalg.norm(v))
        return (v / n).tolist() if n > 1e-9 else None

    def de_wav(self, ruta):
        return self.de_audio(leer_wav(ruta))


class Vectorizador:
    """ECAPA si esta el modelo; si no, el Vosk de siempre.

    Se mantiene el respaldo a proposito: si un dia falta el .onnx, Jarvis sigue
    reconociendo voces peor pero sigue funcionando, en vez de quedarse mudo.
    """

    def __init__(self, ruta_es, ruta_spk):
        # Orden por lo MEDIDO: CAM++ > ECAPA > Vosk.
        self._ecapa = None
        self._motor = "vosk"
        if os.path.exists(MODELO_CAM):
            try:
                self._ecapa = VectorizadorCam()
                self._motor = "cam++"
                return
            except Exception:
                self._ecapa = None
        if os.path.exists(MODELO_ECAPA):
            try:
                self._ecapa = VectorizadorEcapa()
                self._motor = "ecapa"
                return
            except Exception:
                self._ecapa = None
        from vosk import Model, SpkModel, KaldiRecognizer, SetLogLevel
        SetLogLevel(-1)
        self._K = KaldiRecognizer
        self._m = Model(ruta_es)
        self._s = SpkModel(ruta_spk)

    @property
    def motor(self):
        return self._motor

    def de_audio(self, audio):
        if self._ecapa:
            return self._ecapa.de_audio(audio)
        r = self._K(self._m, RATE)
        r.SetSpkModel(self._s)
        r.AcceptWaveform(np.asarray(audio, dtype=np.int16).tobytes())
        return json.loads(r.FinalResult()).get("spk")

    def de_wav(self, ruta):
        return self.de_audio(leer_wav(ruta))


def cargar_fondo():
    """Media del fondo de voces (para centrar)."""
    try:
        with open(FONDO, encoding="utf-8") as f:
            return np.array(json.load(f)["media"], dtype=float)
    except Exception:
        return None


def cargar_fondo_vectores():
    """Los vectores sueltos del fondo. Hacen falta para medir el MARGEN en
    caliente: cuanto separa la huella recien grabada de voces que no son suyas.
    Con la media sola no se puede calcular."""
    try:
        with open(FONDO, encoding="utf-8") as f:
            vs = json.load(f).get("vectores") or []
        return [np.array(v, dtype=float) for v in vs] or None
    except Exception:
        return None


def guardar_fondo(media, voces, vectores=None):
    d = {"media": list(map(float, media)), "voces": voces}
    if vectores is not None:
        d["vectores"] = [list(map(float, v)) for v in vectores]
    with open(FONDO, "w", encoding="utf-8") as f:
        json.dump(d, f)


def margen(vectores_propios, huella, fondo, fondo_vs):
    """(margen, peor_propio, mejor_ajeno). El margen honesto: la peor frase
    propia -dejando esa fuera de la huella- menos la mejor voz ajena."""
    if not fondo_vs or len(vectores_propios) < 2:
        return None, None, None
    propios = []
    for i, v in enumerate(vectores_propios):
        resto = np.mean(np.array([x for j, x in enumerate(vectores_propios) if j != i],
                                 dtype=float), axis=0)
        p = parecido(v, resto, fondo)
        if p is not None:
            propios.append(p)
    ajenos = [parecido(x, huella, fondo) for x in fondo_vs]
    ajenos = [p for p in ajenos if p is not None]
    if not propios or not ajenos:
        return None, None, None
    return min(propios) - max(ajenos), min(propios), max(ajenos)


def parecido(a, b, fondo=None):
    """Coseno entre dos vectores de voz, centrados si hay fondo."""
    if a is None or b is None:
        return None
    a = np.array(a, dtype=float)
    b = np.array(b, dtype=float)
    if a.shape != b.shape:
        return None
    if fondo is not None and fondo.shape == a.shape:
        a = a - fondo
        b = b - fondo
    na, nb = np.linalg.norm(a), np.linalg.norm(b)
    if na < 1e-9 or nb < 1e-9:
        return None
    return float(a.dot(b) / (na * nb))
