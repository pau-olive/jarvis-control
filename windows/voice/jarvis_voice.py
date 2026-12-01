#!/usr/bin/env python3
"""Jarvis por voz en el PC: "Hey Jarvis" -> conversacion hablada.

Ciclo:
  DORMIDO   escucha la palabra de activacion con dos detectores en paralelo
            (openWakeWord en ingles + Vosk en espanol).
  DESPIERTO saluda con "Hola, Señor." y se queda conversando: ya no hace falta
            repetir la palabra magica, se habla del tirón. Se duerme cuando Pau
            se lo dice ("apagate", "hasta luego"...) o tras un rato en silencio.

El PC solo graba y reproduce. Transcribir, pensar y hablar ocurre en el puente
del servidor, que ademas comparte la MISMA sesion del agente que Telegram: la
conversacion por voz continua la del chat y viceversa.
"""
import argparse, base64, collections, io, json, os, sys, threading, time, wave
# Un hilo por libreria de calculo. Con un hilo por nucleo (16 aqui) cada una
# reserva su propio bloque y la escucha se iba a 2,5 GB con modelos de 100 MB.
# Tiene que ir ANTES de importar numpy/onnx: despues ya no se lee.
for _v in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS",
           "NUMEXPR_NUM_THREADS", "ORT_NUM_THREADS"):
    os.environ.setdefault(_v, "1")
import numpy as np
import requests
import sounddevice as sd

# La salida va REDIRIGIDA a un fichero por el supervisor, y ahi Windows le pone
# a Python el codec del sistema (cp1252), no UTF-8. Basta con que el modelo
# suelte un espacio fino ("\u202f", que Gemini mete en fechas y horas) para que
# el `print` del log reviente con UnicodeEncodeError, se caiga la escucha entera
# y la respuesta se corte a la mitad; el supervisor la relanzaba 10 s despues y
# por fuera parecia que Jarvis se cortaba solo. Visto el 31/08 con "Hoy es lunes
# 31 de agosto de 2026".
for _flujo in (sys.stdout, sys.stderr):
    try:
        _flujo.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

RATE = 16000          # openWakeWord y Vosk trabajan a 16 kHz mono
CHUNK = 1280          # 80 ms por bloque, tamano que espera openWakeWord
DIR = os.path.dirname(os.path.abspath(__file__))
CONF = os.path.join(DIR, "config.json")
LOG = os.path.join(DIR, "jarvis-voice.log")

# SI MUERE, QUE DIGA POR QUE (17/09/2026). Un 0xc0000005 mata el proceso sin
# pasar por Python: el log se cortaba en seco y solo quedaba el visor de eventos.
# faulthandler vuelca la pila de TODOS los hilos en este fichero justo antes de
# morir. El fichero se deja abierto a proposito durante toda la vida del proceso.
FALLOS = os.path.join(DIR, "jarvis-voice-fallos.log")
try:
    import faulthandler
    _f_fallos = open(FALLOS, "a", encoding="utf-8", errors="replace")
    _f_fallos.write(f"\n=== {time.strftime('%Y-%m-%d %H:%M:%S')} arranque pid {os.getpid()} ===\n")
    _f_fallos.flush()
    faulthandler.enable(file=_f_fallos, all_threads=True)
except Exception:
    pass


def log(msg):
    linea = f"{time.strftime('%H:%M:%S')} {msg}"
    # Escribir el log JAMAS puede tumbar la escucha: es lo accesorio.
    try:
        print(linea, flush=True)
    except Exception:
        pass
    try:
        with open(LOG, "a", encoding="utf-8", errors="replace") as f:
            f.write(time.strftime("%Y-%m-%d ") + linea + "\n")
    except Exception:
        pass


ESTADO = os.path.join(DIR, "estado.json")
# Lo escribe el HUD cuando Pau pulsa el anillo: "despiertate y escuchame".
PETICION_DESPERTAR = os.path.join(DIR, "despertar.json")
# Interruptores de la bolita. Si "escucha" esta a false, no se activa ni
# diciendo "Jarvis": es el boton del microfono del anillo (7/09/2026).
AJUSTES_HUD = os.path.join(DIR, "hud-ajustes.json")


def escucha_encendida() -> bool:
    """Lee el interruptor del MICROFONO de la bolita (7/09/2026).

    Pau pidio un boton en el anillo para apagar la escucha: con el apagado, no
    se activa NI diciendo "Jarvis". Si el fichero no existe o falla la lectura
    se asume ENCENDIDO: un ajuste ilegible no puede dejarle sordo sin que el
    sepa por que.
    """
    try:
        with open(AJUSTES_HUD, encoding="utf-8") as f:
            return bool(json.load(f).get("escucha", True))
    except Exception:
        return True


def actividad(linea):
    """Apunta lo que va pasando, en cristiano, para que Pau lo vea al pulsar la
    burbuja. Se guardan las ultimas 12 entradas."""
    try:
        f = os.path.join(DIR, "actividad.json")
        try:
            with open(f, encoding="utf-8-sig") as fh:
                datos = json.load(fh)
        except Exception:
            datos = []
        datos.append({"hora": time.strftime("%H:%M"), "texto": str(linea)[:200]})
        with open(f, "w", encoding="utf-8") as fh:
            json.dump(datos[-12:], fh, ensure_ascii=False)
    except OSError:
        pass


# ---------------------------------------------------------------------- #
# EL MICRO NO PUEDE QUEDARSE MUDO SIN QUE NADIE SE ENTERE (9/09/2026)
# ---------------------------------------------------------------------- #
# Pau: "y por que no me contesta?". Llevaba horas hablandole al portatil y
# Jarvis callado. No estaba roto: el `Microphone Array` tenia el MUTE del
# dispositivo puesto en Windows (volumen al 100, mudo=True). Grabando a mano:
# medio 0, pico 1 de 32767 -silencio digital-. Se activaba, grababa 7 segundos
# de nada y Whisper devolvia "Gracias.", que es lo que devuelve con silencio;
# el filtro de la huella lo tiraba como ruido y vuelta a empezar. En el log solo
# quedaba `ruido de fondo 0 -> umbral de voz 250`, que nadie mira.
#
# Y el 8/09 habia pasado lo mismo por el otro lado: `hud-ajustes.json` en
# {"escucha": false} durante 23 horas. Dos maneras distintas de dejarle sordo,
# las dos silenciosas. Esto es el blindaje: se comprueba al arrancar, al
# calibrar y cada pocos minutos, se avisa SIEMPRE en la bolita y en el log, y se
# arregla solo cuando es seguro.
#
# LA SALVEDAD IMPORTANTE: si Pau ha silenciado el micro porque esta en una
# llamada, quitarle el mute le abre el microfono delante de otra gente. Eso no
# se hace nunca a la ligera: si hay una aplicacion de videollamada sonando, se
# avisa y NO se toca. El mando para "no me escuches" es el boton de la bolita.
APPS_DE_LLAMADA = ("teams", "zoom", "discord", "webex", "skype", "slack",
                   "bluejeans", "gotomeeting", "whatsapp", "telegram")

# pico de audio visto desde la ultima revision, y cuando fue
_VIGIA_MICRO = {"pico": 0.0, "revisado": 0.0, "avisado": 0.0, "mudo_desde": 0.0}
# desde cuando esta el boton del microfono apagado, y cuando se aviso
_APAGADO = {"desde": 0.0, "avisado": 0.0}


def _endpoints_de_captura():
    """[(FriendlyName, IAudioEndpointVolume)] de los microfonos ACTIVOS.

    NADA DE ctypes.cast CON PUNTEROS COM (17/09/2026). Aqui se hacia
    `ctypes.cast(dev.Activate(...), POINTER(IAudioEndpointVolume))`. El cast NO
    hace AddRef, pero comtypes llama a Release() en el __del__ de LOS DOS
    punteros (el original, que el cast guarda vivo, y el convertido): doble
    Release sobre un objeto con una sola referencia. El segundo Release escribe
    en memoria ya liberada del monton. Medido en el portatil: con cast la cuenta
    de referencias NO sube (1 -> 1) y al soltarlo salta "access violation
    writing" en unknwn.py Release; con QueryInterface sube 1 -> 2 y baja a 1.
    Como el vigia lo hacia una vez por minuto, el monton del proceso se iba
    corrompiendo y el proceso acababa muerto con 0xc0000005 donde tocara:
    en _ctypes.pyd o en libvosk.dll, que es quien mas memoria pide y suelta.
    QueryInterface hace su propio AddRef y cada puntero libera lo suyo."""
    from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
    from comtypes import CLSCTX_ALL
    col = AudioUtilities.GetDeviceEnumerator().EnumAudioEndpoints(1, 1)
    fuera = []
    for i in range(col.GetCount()):
        dev = col.Item(i)
        nombre = str(AudioUtilities.CreateDevice(dev).FriendlyName)
        vol = dev.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None
                           ).QueryInterface(IAudioEndpointVolume)
        fuera.append((nombre, vol))
    return fuera


def hay_llamada():
    """Nombre de la aplicacion de videollamada que esta sonando, o None."""
    try:
        from pycaw.pycaw import AudioUtilities
        for ses in AudioUtilities.GetAllSessions():
            if not ses.Process:
                continue
            corto = (ses.Process.name() or "").lower()
            if any(app in corto for app in APPS_DE_LLAMADA):
                return ses.Process.name()
    except Exception:
        pass
    return None


def _mismo_micro(friendly, buscado):
    """Los nombres MME vienen recortados a 31 caracteres, asi que se compara por
    el principio y sin distinguir mayusculas."""
    if not buscado:
        return False
    a = friendly.lower().strip()
    b = buscado.lower().strip()
    cabeza = b[:20]
    return bool(cabeza) and (a.startswith(cabeza) or b.startswith(a[:20]))


def revisar_micro(nombre_micro=None, arreglar=True):
    """Mira si el microfono esta mudo o a cero y lo deja a punto.

    Devuelve la lista de lo que ha encontrado (vacia = todo en orden)."""
    incidencias = []
    try:
        puntos = _endpoints_de_captura()
    except Exception as e:
        log(f"vigia del micro: no se pudo consultar el sistema ({type(e).__name__}: {e})")
        return incidencias
    # si sabemos cual estamos usando, solo ese; si no, cualquiera que este mudo
    elegidos = [(nom, v) for nom, v in puntos if _mismo_micro(nom, nombre_micro)]
    if not elegidos:
        elegidos = puntos
    llamada = hay_llamada()
    for nom, vol in elegidos:
        try:
            mudo = bool(vol.GetMute())
            nivel = vol.GetMasterVolumeLevelScalar()
        except Exception:
            continue
        if not mudo and nivel > 0.02:
            continue
        que = "esta MUDO" if mudo else f"tiene el volumen a {nivel * 100:.0f}%"
        if llamada:
            incidencias.append(f"{nom}: {que}, pero hay una llamada ({llamada}): no lo toco")
            log(f"VIGIA MICRO: {nom} {que}; NO lo arreglo porque suena {llamada}")
            continue
        if not arreglar or not escucha_encendida():
            incidencias.append(f"{nom}: {que}")
            log(f"VIGIA MICRO: {nom} {que} (no lo arreglo: "
                f"{'no se pide' if not arreglar else 'la escucha esta apagada'})")
            continue
        try:
            if mudo:
                vol.SetMute(0, None)
            if nivel <= 0.02:
                vol.SetMasterVolumeLevelScalar(0.75, None)
            incidencias.append(f"{nom}: {que} -> arreglado")
            log(f"VIGIA MICRO: {nom} {que}; se lo he quitado")
            avisar("Tenias el microfono silenciado. Te lo he activado.", 10)
        except Exception as e:
            incidencias.append(f"{nom}: {que}, y no he podido arreglarlo ({e})")
            log(f"VIGIA MICRO: no pude arreglar {nom}: {type(e).__name__}: {e}")
    return incidencias


# Latido del bucle de audio: cada bloque leido suma uno. Es lo que mira el
# vigia para saber si la escucha sigue viva o se ha quedado esperando.
_PULSO = {"bloques": 0}


def vigilar_micro(nombre_micro=None, cada=60.0, sin_pulso=150.0):
    """EL VIGIA VA EN SU PROPIO HILO, Y NO ES UN CAPRICHO (9/09/2026).

    El primer intento lo puse dentro del bucle de audio, que parecia el sitio
    natural: alli ya se lee el microfono, asi que sale gratis. Probado a lo
    bestia -silenciando el micro del sobremesa a proposito- el vigia NO SALTO en
    once minutos. El motivo es justo el que lo hace necesario: **con el micro
    silenciado el flujo deja de entregar bloques y el bucle se queda parado
    dentro de `stream.read()`**. Se ve igual en el log del portatil de esta
    misma mañana: con el micro mudo, veinte minutos sin una sola linea. O sea
    que el unico sitio donde el vigia no puede vivir es dentro de lo que
    vigila.

    Aqui hace dos cosas, una vez por minuto:
      1. mira si el microfono esta mudo o a cero y lo arregla (ver
         `revisar_micro`, que respeta las videollamadas);
      2. mira el LATIDO del bucle. Si la escucha lleva `sin_pulso` segundos sin
         leer un solo bloque, no esta escuchando aunque el proceso figure vivo:
         se apunta, se avisa y se sale con codigo 3 para que el supervisor
         levante uno nuevo. Callar es lo unico que no vale.
    """
    # COM se inicializa POR HILO: sin esto, la primera llamada a pycaw desde
    # aqui puede fallar con un error de COM que no dice nada.
    try:
        import comtypes
        comtypes.CoInitialize()
    except Exception as e:
        log(f"vigia del micro: no pude iniciar COM ({type(e).__name__}: {e})")
    while True:
        time.sleep(cada)
        try:
            for linea in revisar_micro(nombre_micro):
                log(f"vigia del micro: {linea}")
            ahora = time.time()
            latido = _PULSO["bloques"]
            if latido != _VIGIA_MICRO.get("ultimo_latido"):
                _VIGIA_MICRO["ultimo_latido"] = latido
                _VIGIA_MICRO["revisado"] = ahora
                continue
            parado = ahora - (_VIGIA_MICRO.get("revisado") or ahora)
            if parado < sin_pulso:
                continue
            log(f"VIGIA MICRO: {parado:.0f} s sin leer un solo bloque de audio. "
                f"La escucha esta viva pero SORDA; me reinicio para recuperarla.")
            avisar("Se me habia quedado el microfono colgado. Reiniciando la escucha.", 10)
            try:
                estado("dormido")
            except Exception:
                pass
            time.sleep(1.0)
            os._exit(3)         # el supervisor levanta otro en segundos
        except Exception as e:
            log(f"vigia del micro: {type(e).__name__}: {e}")


def arrancar_vigia_micro(nombre_micro=None):
    threading.Thread(target=vigilar_micro, args=(nombre_micro,),
                     daemon=True, name="vigia-micro").start()
    log("vigia del microfono en marcha (una ronda por minuto)")


def avisar(texto, segundos=8):
    """Escribe un aviso en la ruedita: lo que ha entendido, en que anda.

    Pau quiere ir viendo lo que hace, en lenguaje normal y sin tecnicismos. La
    ruedita es el sitio: no interrumpe, no hay que escucharla y se lee de un
    vistazo.
    """
    try:
        with open(os.path.join(DIR, "mensaje.json"), "w", encoding="utf-8") as f:
            json.dump({"texto": texto, "segundos": segundos}, f, ensure_ascii=False)
    except OSError:
        pass


def estado(nombre, nivel=0.0, texto=""):
    """Deja el estado en disco para que lo pinte el HUD (proceso aparte)."""
    try:
        with open(ESTADO, "w", encoding="utf-8") as f:
            json.dump({"estado": nombre, "nivel": round(float(nivel), 3),
                       "texto": texto[:120]}, f, ensure_ascii=False)
    except OSError:
        pass


def cargar_config():
    with open(CONF, encoding="utf-8") as f:
        return json.load(f)


# --------------------------------------------------------------------------- #
# audio
# --------------------------------------------------------------------------- #
def pitido(freq=880, ms=110, volumen=0.18, salida=None):
    """Aviso corto de "te escucho".

    Pau no quiere que Jarvis diga nada al activarse ("que se calle hasta que
    acabe"), asi que en vez del saludo hablado suena esto: un pitido breve que
    no pisa lo que va a decir.
    """
    t = np.linspace(0, ms / 1000.0, int(RATE * ms / 1000.0), False)
    envolvente = np.minimum(1.0, np.minimum(t * 60, (ms / 1000.0 - t) * 60))
    onda = (volumen * envolvente * np.sin(2 * np.pi * freq * t) * 32767).astype(np.int16)
    try:
        sd.play(onda, RATE, device=salida)
        sd.wait()
    except Exception:
        pass


def normalizar(frames: np.ndarray, objetivo=0.65):
    """Sube el volumen de la grabacion antes de mandarla a transcribir.

    El microfono de la camara capta la voz de Pau a ~1600-4300 sobre 32767, o
    sea al 5-13% de la escala: Whisper con eso se inventa cosas (transcribio
    5,8 s de orden como un simple "Gracias."). Se normaliza al pico, con tope
    de ganancia para no amplificar solo ruido.
    """
    if frames.size == 0:
        return frames
    pico = float(np.abs(frames).max())
    if pico < 1:
        return frames
    ganancia = min((objetivo * 32767.0) / pico, 12.0)
    if ganancia <= 1.05:
        return frames
    return np.clip(frames.astype(np.float32) * ganancia, -32768, 32767).astype(np.int16)


def proporcion_voz(frames: np.ndarray, umbral: float) -> float:
    """Que parte de la grabacion tiene voz de verdad (0-1)."""
    if frames.size == 0:
        return 0.0
    bloques = frames[:len(frames) // CHUNK * CHUNK].reshape(-1, CHUNK)
    if bloques.size == 0:
        return 0.0
    niveles = np.abs(bloques.astype(np.float32)).mean(axis=1)
    return float((niveles > umbral).mean())


def wav_bytes(frames: np.ndarray) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(frames.astype(np.int16).tobytes())
    return buf.getvalue()


class AudioSistema:
    """Mide si el PC esta reproduciendo sonido (YouTube, musica, un juego).

    Nace de un fallo real: Pau puso un video de barcos en YouTube, la voz del
    video disparo la palabra de activacion y Jarvis se paso cinco minutos
    contestando al video. Mientras suene algo por los altavoces, no se acepta
    ninguna activacion (salvo que el microfono reciba una senal claramente mas
    fuerte que lo que sale por el altavoz).
    """

    def __init__(self, activo=True, umbral_pico=0.02):
        self.medidor = None
        self.motivo = "desactivado"
        self._ultimo = 0.0
        # envolventes en paralelo (2 s a 80 ms por bloque)
        self.altavoz = collections.deque(maxlen=25)
        self.micro = collections.deque(maxlen=25)
        # 6/09/2026 - ESTABA FIJO A 0.02 y NO leia la configuracion, asi que
        # subir `umbral_altavoz` en config.json no servia de nada: con el
        # altavoz de Pau a 0.17 (musica normal) siempre se entraba en modo eco y
        # se descartaba TODO lo que decia, con el log repitiendo "viene de su PC,
        # no de usted". Pau lo vivio como "se ha colgado el programa".
        self.umbral_pico = float(umbral_pico)
        self.ultimo_residuo = 0.0
        if not activo:
            return
        try:
            from comtypes import CLSCTX_ALL
            from pycaw.pycaw import AudioUtilities, IAudioMeterInformation
            altavoz = AudioUtilities.GetSpeakers()
            # pycaw 2025 devuelve un envoltorio AudioDevice; el IMMDevice de
            # verdad esta en `_dev` (en versiones viejas GetSpeakers ya lo daba).
            dispositivo = getattr(altavoz, "_dev", altavoz)
            interfaz = dispositivo.Activate(IAudioMeterInformation._iid_, CLSCTX_ALL, None)
            # QueryInterface y no ctypes.cast: ver _endpoints_de_captura (doble
            # Release que corrompia el monton y tumbaba el proceso).
            self.medidor = interfaz.QueryInterface(IAudioMeterInformation)
            del interfaz
            self.medidor.GetPeakValue()          # comprobacion real
            self.motivo = "pycaw"
        except Exception as e:
            self.motivo = f"no disponible ({type(e).__name__}: {e})"

    def pico(self):
        """0.0-1.0 de lo que esta saliendo por el altavoz; 0.0 si no se puede medir."""
        if self.medidor is None:
            return 0.0
        try:
            return float(self.medidor.GetPeakValue())
        except Exception:
            return 0.0

    def sonando(self, umbral=0.02):
        return self.pico() > umbral

    def observar(self, nivel_mic):
        """Se llama en CADA bloque: guarda en paralelo lo que suena por el
        altavoz y lo que entra por el microfono.

        Comparar solo NIVELES no basta: con la pelicula alta, el eco en el micro
        (3149) tapaba la voz de Pau (2972) y se le ignoraba. Aqui se guardan las
        dos envolventes para poder RESTAR el eco: lo que entra por el micro es
        eco + voz, asi que prediciendo el eco a partir del altavoz, lo que sobra
        es Pau.
        """
        p = self.pico()
        self.altavoz.append(p)
        self.micro.append(nivel_mic)
        if p > self.umbral_pico:
            self._ultimo = time.time()
        return p

    def pico_reciente(self, ventana=6):
        return max(list(self.altavoz)[-ventana:], default=0.0)

    def _retardo(self):
        """Cuantos bloques tarda el sonido del altavoz en aparecer en el micro.
        Se elige el desfase que mejor hace coincidir las dos envolventes."""
        alt = list(self.altavoz)
        mic = list(self.micro)
        if len(alt) < 12:
            return 1
        mejor, mejor_r = 1, -1.0
        for d in range(0, 4):
            a = alt[:len(alt) - d] if d else alt
            m = mic[d:]
            n = min(len(a), len(m))
            if n < 8:
                continue
            a, m = a[-n:], m[-n:]
            ma, mm = sum(a) / n, sum(m) / n
            num = sum((x - ma) * (y - mm) for x, y in zip(a, m))
            den = (sum((x - ma) ** 2 for x in a) * sum((y - mm) ** 2 for y in m)) ** 0.5
            r = num / den if den > 1e-9 else 0.0
            if r > mejor_r:
                mejor, mejor_r = d, r
        return mejor

    def eco_medible(self):
        """True si hay pares micro/altavoz suficientes para restar el eco.

        `residuo()` devuelve el nivel TAL CUAL cuando no le llegan datos, y eso
        se confunde con "hay voz de sobra". Justo al empezar a hablar todavia no
        hay pares, asi que en los primeros segundos de cada respuesta el filtro
        anti-eco no filtraba nada.
        """
        d = self._retardo()
        alt = list(self.altavoz)
        return sum(1 for i in range(len(list(self.micro)))
                   if 0 <= i - d < len(alt) and alt[i - d] > self.umbral_pico) >= 6

    def residuo(self, nivel_mic):
        """Nivel del microfono descontando el eco previsto del altavoz.

        g se estima con la MEDIANA de las proporciones micro/altavoz: asi los
        instantes en que Pau habla (proporciones altas) no arrastran la
        estimacion, y su voz aparece como residuo.
        """
        d = self._retardo()
        alt = list(self.altavoz)
        mic = list(self.micro)
        pares = []
        for i in range(len(mic)):
            j = i - d
            if 0 <= j < len(alt) and alt[j] > self.umbral_pico:
                pares.append(mic[i] / alt[j])
        if len(pares) < 6:
            return nivel_mic
        pares.sort()
        g = pares[len(pares) // 2]
        actual = alt[-1 - d] if len(alt) > d else 0.0
        return nivel_mic - g * actual

    def silenciar_otros(self, silencio):
        """Silencia (o restaura) el audio de las DEMAS aplicaciones.

        Mientras Pau dicta la orden, la pelicula seguia entrando por el
        microfono y Whisper transcribia la mezcla: 12 segundos de grabacion se
        quedaron en un "Servis" suelto. Silenciando el resto de programas
        durante la grabacion, la orden se graba limpia. El audio de Jarvis NO se
        toca (es otra sesion de audio: la de este mismo proceso), asi que sigue
        pudiendo hablar. Se restaura siempre, incluso si algo falla.
        """
        try:
            from pycaw.pycaw import AudioUtilities
            mio = os.getpid()
            for s in AudioUtilities.GetAllSessions():
                if not s.Process or s.Process.pid == mio:
                    continue
                s.SimpleAudioVolume.SetMute(1 if silencio else 0, None)
            return True
        except Exception as e:
            log(f"no se pudo {'silenciar' if silencio else 'restaurar'} el audio: {e}")
            return False

    def hay_voz_humana(self, nivel_mic, umbral_ruido, margen=1.4):
        """True si, quitado el eco del altavoz, sigue habiendo voz."""
        pico = self.pico_reciente()
        callado = pico <= self.umbral_pico and (time.time() - self._ultimo) > 1.0
        if callado:
            return nivel_mic >= umbral_ruido          # silencio: criterio normal
        self.ultimo_residuo = self.residuo(nivel_mic)
        return self.ultimo_residuo > umbral_ruido * margen

    def activo(self, umbral=0.008, arrastre=4.0):
        """True si el PC esta sonando AHORA o ha sonado hace muy poco.

        El arrastre es imprescindible: en una pelicula hay pausas entre frases en
        las que el pico baja a cero, y justo ahi se colaba la activacion. Con
        memoria de unos segundos, toda la pelicula cuenta como "el PC esta
        sonando" y Jarvis no escucha nada de lo que sale por sus altavoces.
        """
        p = self.pico()
        ahora = time.time()
        if p > umbral:
            self._ultimo = ahora
        return (ahora - getattr(self, "_ultimo", 0.0)) < arrastre


def _sonando():
    """True mientras el altavoz siga soltando audio de sd.play()."""
    try:
        return sd.get_stream().active
    except Exception:
        return True


def reproducir(wav: bytes, salida=None, stream=None, parada=None, umbral_voz=300.0,
               factor_eco=2.0, gracia_ms=400, audio_sis=None, texto_propio="",
               despertador=None, det_es=None, umbral_ww=0.35):
    """Reproduce la respuesta. Si se le pasa el stream del microfono y un
    detector de parada, SIGUE ESCUCHANDO mientras habla y corta en seco en
    cuanto oye "calla". Devuelve True si se interrumpio.

    El altavoz se cuela por el microfono, asi que no basta con reconocer la
    palabra: se exige ademas que el pico de senal de los ultimos ~600 ms este
    claramente por encima del eco de su propia voz (factor_eco). El eco se mide
    sobre la marcha y solo se adapta hacia abajo, para que un grito de Pau no
    suba el liston que el mismo tiene que superar."""
    if not wav:
        return False
    with wave.open(io.BytesIO(wav), "rb") as w:
        datos = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
        sr = w.getframerate()
    if stream is None or parada is None:
        sd.play(datos, sr, device=salida)
        sd.wait()
        return False

    vaciar(stream)          # queremos oir AHORA, no lo que quedo en el buffer
    parada.reset()
    dur = len(datos) / float(sr)
    ventana = collections.deque(maxlen=8)        # ~640 ms de picos
    eco = None
    interrumpido = False
    sd.play(datos, sr, device=salida)
    t0 = time.time()
    while time.time() - t0 < dur + 0.3:
        try:
            bloque, _ = stream.read(CHUNK)
        except Exception as e:
            log(f"aviso: no se pudo escuchar mientras hablaba ({type(e).__name__}: {e})")
            break
        mono = bloque[:, 0]
        nivel = float(np.abs(mono.astype(np.float32)).mean())
        ventana.append(nivel)
        if eco is None:
            eco = nivel
        elif nivel < eco * 1.5:                  # solo se adapta al ruido de fondo
            eco += (nivel - eco) * 0.06
        if audio_sis is not None:
            audio_sis.observar(nivel)     # que el cancelador siga vivo al hablar

        # --- interrumpir: basta con decir "Jarvis" ---
        # Es la MISMA deteccion que estando dormido, no otra distinta. Antes
        # aqui habia una gramatica cerrada de frases de parada, y una gramatica
        # cerrada no sabe decir "esto no era ninguna de mis frases": encaja lo
        # que oiga con la mas parecida, asi que la propia voz de Jarvis salia
        # como "jarvis para" o "jarvis silencio". Todos los intentos de arreglo
        # fueron filtros encima (nivel, eco, la palabra en su propia frase) y
        # cada uno fallaba por un lado o por el otro. openWakeWord si da una
        # PUNTUACION y puede decir que no.
        pasada = (time.time() - t0) * 1000 >= gracia_ms
        if pasada and despertador is not None:
            try:
                punt = max(despertador.predict(mono).values())
            except Exception:
                punt = 0.0
            # openWakeWord PUNTUA, asi que su palabra basta. El detector espanol
            # es GRAMATICA CERRADA y encaja cualquier sonido con la frase mas
            # parecida: metido aqui tal cual, la propia voz de Jarvis diciendo
            # "hola, Senor" salia como "hola jarvis" y se cortaba a si mismo
            # (visto el 1/09 en el portatil: "CORTADO ... (oww 0.00,
            # vosk:hola jarvis)" -> oww habia puntuado CERO). Asi que del
            # detector espanol solo se hace caso si el cancelador de eco
            # confirma que hay alguien hablando ENCIMA de Jarvis.
            frase = det_es.alimentar(mono) if det_es is not None else None
            corta = punt >= umbral_ww
            if not corta and frase and audio_sis is not None and audio_sis.eco_medible():
                corta = audio_sis.residuo(nivel) > umbral_voz
                if not corta:
                    parada.reset() if parada is not None else None
            if corta:
                interrumpido = True
                log(f"CORTADO: ha dicho 'Jarvis' mientras hablaba"
                    f" (oww {punt:.2f}{', vosk:' + frase if frase else ''})")
                break

        palabra = parada.alimentar(mono) if parada is not None else None
        if palabra and pasada:
            pico = max(ventana)
            # Antes se aceptaba la parada solo con reconocer la frase, con este
            # razonamiento: "que Jarvis diga 'jarvis calla' en su propia
            # respuesta no pasa por accidente". Pasa constantemente: medido el
            # 31/08, 16 de 23 respuestas se cortaron solas. El detector de
            # parada es un Vosk con GRAMATICA CERRADA, y una gramatica cerrada
            # no decide "esto no es ninguna de mis frases": encaja lo que oiga
            # con la mas parecida. Diciendo "Abriendo musica en YouTube PARA
            # usted, Senor" sale "jarvis para", que esta en la lista.
            #
            # Un umbral de nivel no sirve para separarlos: la voz de Jarvis en
            # el micro mide 5000-6500, igual que la de Pau. Lo que si separa es
            # el CANCELADOR DE ECO, que es el mismo que ya acierta al despertar
            # ("ignorado: viene de su PC, no de usted"): predice el eco a partir
            # del altavoz y lo resta; si lo que sobra es voz, hay alguien
            # hablando ENCIMA de Jarvis.
            # Estas frases sueltas ("calla", "para") siguen valiendo, pero como
            # vienen de la gramatica cerrada solo se aceptan si el cancelador de
            # eco confirma que hay alguien hablando ENCIMA. Si no se puede
            # medir, se descartan: para eso esta el "Jarvis" de arriba, que no
            # necesita ni medir ni adivinar.
            motivo = ""
            if audio_sis is None or not audio_sis.eco_medible():
                motivo = "no se puede descontar el eco (diga 'Jarvis' para cortarme)"
            else:
                resto = audio_sis.residuo(nivel)
                if resto <= umbral_voz:
                    motivo = f"solo es su propio eco (resto {resto:.0f} <= {umbral_voz:.0f})"
            # Y si la palabra clave esta en lo que Jarvis esta diciendo justo
            # ahora, casi seguro que se ha oido a si mismo.
            if not motivo and texto_propio:
                clave = palabra.split()[-1].lower()
                if clave in texto_propio.lower():
                    motivo = f"dice '{clave}' en su propia frase"
            if motivo:
                log(f"parada descartada, {motivo}: '{palabra}' (pico {pico:.0f})")
                parada.reset()
                continue
            interrumpido = True
            log(f"CORTADO por '{palabra}' (pico {pico:.0f}, eco {eco:.0f})")
            break
        if not _sonando():
            break
    if interrumpido:
        sd.stop()
    else:
        sd.wait()
    return interrumpido


def vaciar(stream):
    """Tira lo que haya grabado el microfono sin leer (el eco del altavoz)."""
    try:
        pendiente = stream.read_available
        if pendiente:
            stream.read(pendiente)
    except Exception:
        pass


def _hostapi(d):
    return sd.query_hostapis(d["hostapi"])["name"]


def nivel_de(idx, seg=0.8):
    try:
        a = sd.rec(int(seg * RATE), samplerate=RATE, channels=1, dtype="int16",
                   device=idx)
        sd.wait()
        return float(np.abs(a.astype(np.float32)).mean())
    except Exception:
        return -1.0


def buscar_dispositivo(texto, entrada=True):
    campo = "max_input_channels" if entrada else "max_output_channels"
    for i, d in enumerate(sd.query_devices()):
        if d[campo] > 0 and "MME" in _hostapi(d) and texto.lower() in d["name"].lower():
            return i
    return None


def elegir_microfono(cfg):
    """Entero -> ese indice. Texto -> el que contenga ese nombre. "auto" -> el
    que capta senal. Los Corsair HS80 son el dispositivo por defecto de Windows
    pero entregan silencio digital apagados, por eso nunca se usa el defecto."""
    quiere = cfg.get("microfono")
    if isinstance(quiere, int):
        return quiere
    if isinstance(quiere, str) and quiere.lower() != "auto":
        i = buscar_dispositivo(quiere, entrada=True)
        if i is not None:
            nivel = nivel_de(i, 0.5)
            log(f"microfono: {i} {sd.query_devices()[i]['name']} (nivel {nivel:.0f})")
            if nivel > 1.0:
                return i
            log(f"AVISO: '{quiere}' no capta senal ahora mismo; busco otro")
        else:
            log(f"AVISO: ningun microfono contiene '{quiere}'; busco automaticamente")
    disp = sd.query_devices()
    cand = [i for i, d in enumerate(disp)
            if d["max_input_channels"] > 0 and "MME" in _hostapi(d)
            and "asignador" not in d["name"].lower()]
    medidas = sorted(((nivel_de(i), i) for i in cand), reverse=True)
    for nivel, i in medidas:
        log(f"  entrada {i} {disp[i]['name'][:40]:<40} nivel {nivel:.1f}")
    if medidas and medidas[0][0] > 1.0:
        log(f"microfono elegido: {medidas[0][1]} {disp[medidas[0][1]]['name']}")
        return medidas[0][1]
    log("AVISO: ninguna entrada capta senal; uso el dispositivo por defecto")
    return None


def elegir_altavoz(cfg):
    quiere = cfg.get("altavoz")
    if isinstance(quiere, int):
        return quiere
    if isinstance(quiere, str) and quiere.lower() != "auto":
        i = buscar_dispositivo(quiere, entrada=False)
        if i is not None:
            log(f"altavoz: {i} {sd.query_devices()[i]['name']}")
            return i
        log(f"AVISO: ningun altavoz contiene '{quiere}'; uso el de por defecto")
    return None


# --------------------------------------------------------------------------- #
# deteccion de la palabra de activacion
# --------------------------------------------------------------------------- #
# Palabras con las que Pau manda callar. Se reconocen con una gramatica Vosk
# APARTE de la de activacion: aqui interesa que solo puedan salir estas.
PARADA_POR_DEFECTO = ["calla", "callate", "cállate", "para", "silencio",
                      "basta", "stop", "jarvis calla", "jarvis callate",
                      "jarvis para", "para jarvis", "calla jarvis"]

_MODELO_VOSK = None          # el modelo pesa 57 MB: se carga una sola vez


def modelo_vosk(ruta):
    global _MODELO_VOSK
    if _MODELO_VOSK is None:
        from vosk import Model, SetLogLevel
        SetLogLevel(-1)
        _MODELO_VOSK = Model(ruta)
    return _MODELO_VOSK


class DetectorVosk:
    """Detector local en espanol con Vosk y la gramatica limitada a unas pocas
    frases. Hace falta porque el modelo hey_jarvis de openWakeWord esta
    entrenado en ingles: medido en este PC, 1.00 en ingles y 0.29 dicho en
    espanol. Se incluyen variantes de como Vosk oye "Jarvis" segun se pronuncie.

    `exacto=True` (detector de parada) exige que lo reconocido sea EXACTAMENTE
    una de las frases, no que la contenga: si Jarvis dice "...para que veas",
    con subcadenas se cortaria a si mismo."""

    def __init__(self, ruta_modelo, frases, exacto=False):
        from vosk import KaldiRecognizer
        self.frases = sorted({f.lower().strip() for f in frases if f.strip()})
        self.exacto = exacto
        self._Rec = KaldiRecognizer
        self._modelo = modelo_vosk(ruta_modelo)
        self._gram = json.dumps(self.frases + ["[unk]"], ensure_ascii=False)
        # Un KaldiRecognizer NO admite dos hilos a la vez, y vosk (cffi) suelta
        # el GIL dentro de AcceptWaveform: sin cerrojo, un reset() desde otro
        # hilo (la frase de espera) podia cambiar el reconocedor a mitad de un
        # AcceptWaveform/Result del bucle principal.
        self._cerrojo = threading.RLock()
        self.reset()

    def reset(self):
        with self._cerrojo:
            self.rec = self._Rec(self._modelo, RATE, self._gram)

    def alimentar(self, bloque, solo_final=False):
        """`solo_final=True` ignora los resultados provisionales de Vosk.

        Con una gramatica cerrada, Vosk encaja CUALQUIER sonido con la frase mas
        parecida, y los resultados provisionales cambian a cada bloque. Asi
        aborto una orden de Pau creyendo oir "olvidalo jarvis" cuando el no
        habia dicho nada de eso. Esperando al resultado final hay muchos menos
        falsos positivos."""
        datos = bloque.tobytes()
        with self._cerrojo:
            rec = self.rec
            final = rec.AcceptWaveform(datos)
            if final:
                texto = json.loads(rec.Result()).get("text", "")
            elif solo_final:
                return None
            else:
                texto = json.loads(rec.PartialResult()).get("partial", "")
        texto = texto.lower().strip()
        if not texto:
            return None
        if self.exacto:
            if texto in self.frases:
                self.reset()
                return texto
            return None
        for f in self.frases:
            if f in texto:
                self.reset()
                return f
        return None


def ruta_vosk(cfg):
    return cfg.get("modelo_vosk", os.path.join(DIR, "vosk-es"))


def cargar_detector_es(cfg):
    ruta = ruta_vosk(cfg)
    if not cfg.get("activacion_espanol", True) or not os.path.isdir(ruta):
        log("detector en espanol desactivado o modelo ausente: solo openWakeWord")
        return None
    try:
        d = DetectorVosk(ruta, cfg.get("frases_activacion", ["jarvis"]))
        log(f"detector en espanol listo ({len(d.frases)} variantes)")
        return d
    except Exception as e:
        log(f"AVISO: no se pudo cargar el detector en espanol ({e}); sigo con openWakeWord")
        return None


def cargar_detector_parada(cfg):
    """Detector de "callate".

    Se exige la forma de DOS palabras ("jarvis calla") a proposito: con la
    palabra suelta, Jarvis se cortaba a si mismo en cuanto su propia respuesta
    contenia "silencio" o "para" y el altavoz se lo devolvia por el microfono
    (visto en el log: CORTADO por 'silencio' mientras hablaba el). Nombrarlo a
    el no ocurre por accidente.
    """
    """Segundo reconocedor, solo para "calla". Comparte el modelo con el de
    activacion, asi que no cuesta ni memoria ni tiempo de carga."""
    ruta = ruta_vosk(cfg)
    if not cfg.get("interrumpir_al_hablar", True) or not os.path.isdir(ruta):
        log("interrupcion por voz desactivada")
        return None
    try:
        d = DetectorVosk(ruta, cfg.get("palabras_parada", PARADA_POR_DEFECTO),
                         exacto=True)
        log(f"detector de parada listo ({', '.join(d.frases)})")
        return d
    except Exception as e:
        log(f"AVISO: no se pudo cargar el detector de parada ({e}); no habra interrupcion")
        return None


# --------------------------------------------------------------------------- #
# grabacion de la frase
# --------------------------------------------------------------------------- #
class Locutor:
    """Reconoce SI QUIEN HABLA ES PAU, no solo si hay voz.

    Usa el modelo de hablante de Vosk (14 MB): convierte cada frase en un vector
    y lo compara con la huella de Pau. Asi una pelicula puede decir "Jarvis"
    todas las veces que quiera, que Jarvis sabe que no es el.

    La huella ya NO se aprende sola. Antes se promediaban las primeras frases
    que se oyeran con el PC callado y, MIENTRAS TANTO, Jarvis obedecia a
    cualquiera: la tele o una visita podian darle ordenes a un asistente que
    abre programas y maneja dos ordenadores. Ahora se graba a proposito con
    `jarvis voz-entrenar` y, sin huella valida, por voz no obedece a NADIE
    (queda el texto: `jarvis "..."` y Telegram, que no pasan por aqui).

    "voz_modo" en config.json:
      bloquear (por defecto) - sin huella no obedece a nadie; con huella, solo
                               al titular
      aprender               - comportamiento antiguo, va aprendiendo
      abierto                - sin filtro (solo para depurar)

    El parecido se mide CENTRANDO los vectores con un fondo de voces
    (voz_huella.py): en crudo dos personas distintas salen parecidisimas.
    """

    def __init__(self, cfg, ruta_es):
        self.modo = str(cfg.get("voz_modo", "bloquear")).lower()
        self.min_muestras = int(cfg.get("huella_muestras_minimas",
                                        cfg.get("muestras_para_huella", 6)))
        # Los listones de ECAPA y de Vosk NO son comparables: son escalas
        # distintas. Con Vosk se usaba ~0,45-0,55 sobre vectores centrados por
        # fondo; con ECAPA, medido el 1/09 sobre 42 grabaciones reales de Pau,
        # su voz consigo misma da ~0,56 de media (minimo 0,37) y contra audio
        # que no es el ~0,23. Se arranca en 0,35, que deja fuera lo ajeno sin
        # dejar fuera a Pau, y se afina con `entrenar-voz.py --evaluar`.
        self.umbral = float(cfg.get("parecido_minimo", 0.55))
        # OJO: son DOS listones distintos y el que manda depende del motor.
        # `parecido_minimo_ecapa` estaba en 0.46 por defecto y NADIE lo habia
        # tocado: por eso bajar `parecido_minimo` a 0.32 no servia de nada y
        # seguia rechazando a Pau con 0.39. Por defecto sigue al otro.
        self.umbral_ecapa = float(cfg.get("parecido_minimo_ecapa",
                                          cfg.get("parecido_minimo", 0.46)))
        self.fondo = None
        try:
            import voz_huella
            self._vh = voz_huella
            self.fondo = voz_huella.cargar_fondo()
        except Exception as e:
            self._vh = None
            log(f"AVISO: sin voz_huella.py, el parecido se mide en crudo ({e})")
        # al activarse solo hay ~1,5 s de audio: el vector es mas ruidoso, asi
        # que se exige un poco menos que en la orden completa
        self.umbral_activacion = float(cfg.get("parecido_minimo_activacion", 0.42))
        self.umbral_activacion_ecapa = float(
            cfg.get("parecido_minimo_activacion_ecapa", 0.40))
        self.ultimo_parecido = None
        self.ultimo_motivo = None
        self.fichero = os.path.join(DIR, "huella.json")
        self.huella = None
        self.muestras = 0
        self.rec = None
        self._vec = None
        try:
            # El MISMO vectorizador que usa el entrenador (voz_huella.py). Antes
            # la escucha se montaba su propio reconocedor de Vosk por su cuenta,
            # asi que entrenador y escucha podian medir de forma distinta sobre
            # la misma voz. Ahora hay un solo sitio donde se decide el motor, y
            # con el .onnx presente los dos usan ECAPA.
            ruta_spk = cfg.get("modelo_hablante", os.path.join(DIR, "vosk-spk"))
            if self._vh is not None:
                try:
                    self._vec = self._vh.Vectorizador(ruta_es, ruta_spk)
                    self.rec = True          # hay con que medir
                    log(f"motor de voz: {getattr(self._vec, 'motor', '?')}")
                except Exception as e:
                    self._vec = None
                    log(f"AVISO: no se pudo abrir el vectorizador ({e})")
            if self._vec is None and not os.path.isdir(ruta_spk):
                log("sin modelo de hablante: no se reconocera la voz de Pau")
                return
            self._cargar()
            if self.hay_huella():
                log(f"reconocimiento de voz listo (huella de {self.muestras} muestras,"
                    f" liston {self.umbral}, fondo {'si' if self.fondo is not None else 'NO'})")
            elif self.modo == "bloquear":
                log("SIN HUELLA DE VOZ: por voz no obedezco a nadie (modo seguro)."
                    " Grabala con `jarvis voz-entrenar`. Por texto sigo disponible.")
            else:
                log(f"modo {self.modo}: aprendiendo la huella")
        except Exception as e:
            log(f"AVISO: reconocimiento de voz no disponible ({e})")
            self.rec = None

    def _nuevo(self):
        self.rec = self._Rec(self._modelo, RATE)
        self.rec.SetSpkModel(self._spk)

    def _cargar(self):
        try:
            with open(self.fichero, encoding="utf-8") as f:
                d = json.load(f)
            self.huella = d.get("huella")
            self.muestras = int(d.get("muestras", 0))
        except Exception:
            pass

    def _guardar(self):
        try:
            with open(self.fichero, "w", encoding="utf-8") as f:
                json.dump({"huella": self.huella, "muestras": self.muestras}, f)
        except OSError:
            pass

    def vector(self, audio):
        """Vector de voz de una grabacion, o None si no se puede sacar."""
        if self._vec is None:
            return None
        try:
            return self._vec.de_audio(audio)
        except Exception as e:
            log(f"no se pudo analizar la voz: {e}")
            return None

    def parecido(self, a, b):
        """Coseno entre dos voces, centrado con el fondo si lo hay."""
        if self._vh is not None:
            return self._vh.parecido(a, b, self.fondo)
        if not a or not b or len(a) != len(b):
            return None
        na = sum(x * x for x in a) ** 0.5
        nb = sum(x * x for x in b) ** 0.5
        if na < 1e-9 or nb < 1e-9:
            return None
        return sum(x * y for x, y in zip(a, b)) / (na * nb)

    def hay_huella(self):
        return self.huella is not None and self.muestras >= self.min_muestras

    def liston_usado(self):
        """El liston que se aplica AHORA: hay dos y se elige segun el motor."""
        return self.umbral_ecapa if self.mide_corto() else self.umbral

    def mide_corto(self):
        """True si el motor saca vector de un trozo corto (~1,5 s).

        ECAPA si; el modelo de hablante de Vosk no. De esto depende poder exigir
        la voz YA en la activacion en vez de despertar y comprobarlo despues.
        """
        try:
            return getattr(self._vec, "motor", "vosk") in ("ecapa", "cam++")
        except Exception:
            return False

    def aprender(self, vec):
        if not vec:
            return
        if self.huella is None:
            self.huella = list(vec)
        else:
            n = self.muestras
            self.huella = [(h * n + v) / (n + 1) for h, v in zip(self.huella, vec)]
        self.muestras += 1
        self._guardar()
        log(f"huella de voz actualizada ({self.muestras} muestras)")

    def es_la_voz(self, audio):
        """Comprobacion rapida en la activacion: (True/False/None).

        None = no se puede saber (audio demasiado corto o pobre). Se usa ANTES
        de dar el pitido, para que una voz de la tele no llegue ni a despertarlo.
        """
        if self.rec is None:
            return None if self.modo != "bloquear" else False
        if not self.hay_huella():
            # Modo seguro: sin huella no se obedece a NADIE (antes se obedecia
            # a TODOS mientras aprendia, que es justo lo contrario).
            return None if self.modo != "bloquear" else False
        vec = self.vector(audio)
        if vec is None:
            # Distinguirlo importa: "no eres tu" y "no he podido medirte" se
            # arreglan de formas opuestas, y el log los daba por igual.
            log(f"activacion: Vosk no saca vector de hablante de"
                f" {len(audio)/RATE:.1f}s (audio corto o con poca voz)")
            return None
        p = self.parecido(vec, self.huella)
        if p is None:
            log("activacion: no se ha podido comparar con la huella")
            return None
        self.ultimo_parecido = p
        return p >= (self.umbral_activacion_ecapa if self.mide_corto()
                     else self.umbral_activacion)

    def es_pau(self, audio, pc_en_silencio):
        """(es_el, parecido). Mientras aprende acepta todo lo que llegue con el
        PC callado; en cuanto tiene huella, filtra siempre."""
        if self.modo == "abierto":
            return True, None
        if self.rec is None:
            # Sin modelo de hablante no se puede comprobar nada: en modo seguro
            # eso es NO obedecer, no obedecer a ciegas.
            return (self.modo != "bloquear"), None
        if not self.hay_huella():
            if self.modo == "aprender":
                vec = self.vector(audio)
                if vec and pc_en_silencio:
                    self.aprender(vec)
                return True, None
            return False, None
        vec = self.vector(audio)
        if vec is None:
            # Aqui NO se abre la mano: esta es la puerta de verdad, la que decide
            # si se ejecuta algo. Si no se puede medir, no se ejecuta. Pero que
            # el LOG lo diga bien: antes ponia "sin huella valida", que manda a
            # regrabar una huella que esta perfecta.
            self.ultimo_motivo = f"no he podido medir la voz en {len(audio)/RATE:.1f}s"
            return False, None
        p = self.parecido(vec, self.huella)
        if p is None:
            self.ultimo_motivo = "no he podido comparar con la huella"
            return False, None
        self.ultimo_motivo = None
        self.ultimo_parecido = p
        # Ya NO se acepta "porque el PC estaba callado": esa puerta era la que
        # dejaba mandar a una visita o a la tele con el volumen bajo.
        return (p >= (self.umbral_ecapa if self.mide_corto() else self.umbral)), p



# --------------------------------------------------------------------------- #
# Alta de voz GUIADA: Jarvis se la pide el, hablando
# --------------------------------------------------------------------------- #
# Pau no quiere sentarse a entrenar nada. Asi que el alta va a buscarle: la
# primera vez que le habla y no le reconoce, Jarvis se lo dice EN VOZ ALTA (antes
# se quedaba mudo y parecia averiado), le propone grabarla y le va diciendo que
# leer. Cuatro frases suelen bastar; si con cuatro no hay margen, pide alguna
# mas, hasta ocho. Se puede dejar a medias: lo grabado queda guardado y a la
# siguiente continua donde iba.
FRASES_ALTA = [
    "Hola Jarvis, soy Pau y esta es mi voz.",
    "Jarvis, abre el navegador y busca el correo.",
    "Oye Jarvis, apaga la luz del despacho.",
    "Jarvis, que tengo en la agenda para manana.",
    "Jarvis, pon musica y baja el volumen.",
    "Hey Jarvis, ensename el estado de los servidores.",
    "Jarvis, recuerdame llamar al gestor esta tarde.",
    "Jarvis, cierra todo y bloquea el ordenador.",
]
PARCIAL = os.path.join(DIR, "huella-parcial.json")
# Bandera para pedir el alta desde fuera (`jarvis voz-entrenar`). La escucha es
# quien tiene el microfono, asi que el alta la hace ella: si la lanzara otro
# proceso, los dos se pelearian por el micro.
PEDIDA = os.path.join(DIR, "alta-pedida")
# Cuantas veces se ha ofrecido hoy. Se guarda en disco para que reiniciar la
# escucha no reinicie la cuenta y acabe dando la lata.
OFERTAS = os.path.join(DIR, "alta-ofertas.json")
# Lo que hay que decirle para arrancar el alta a proposito.
DISPARO = ("aprende mi voz", "aprendete mi voz", "aprende mi vos",
           "graba mi voz", "grabame la voz", "graba mi vos",
           "reconoce mi voz", "aprende a reconocerme", "registra mi voz")
SI = ("si", "vale", "venga", "claro", "adelante", "dale", "ok", "okey", "bueno",
      "por supuesto", "empezamos", "grabamos")
NO = ("no", "ahora no", "luego", "mas tarde", "despues", "deja", "dejalo", "para")


def _sin_puntos(t):
    """Minusculas, sin tildes y sin signos: para comparar lo dicho con lo pedido
    sin que un acento o una coma lo estropeen."""
    import unicodedata
    t = unicodedata.normalize("NFD", str(t or ""))
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    return t.lower().strip(" .,!¡¿?\n")


def _parecido_frase(dicho, pedido):
    """Que parte de la frase pedida ha dicho de verdad.

    Es la traba que impide que la tele se de de alta a si misma: hay que decir
    "si" y ADEMAS leer lo que se pide. Un video no colabora."""
    a = set(_sin_puntos(dicho).split())
    b = set(_sin_puntos(pedido).split())
    if not b:
        return 0.0
    return len(a & b) / len(b)


def _cargar_parcial():
    try:
        d = json.load(open(PARCIAL, encoding="utf-8"))
        if d.get("maquina") == os.environ.get("COMPUTERNAME", "?"):
            return [list(v) for v in d.get("vectores", [])]
    except Exception:
        pass
    return []


def _guardar_parcial(vectores):
    try:
        with open(PARCIAL, "w", encoding="utf-8") as f:
            json.dump({"vectores": vectores,
                       "maquina": os.environ.get("COMPUTERNAME", "?"),
                       "visto": time.strftime("%Y-%m-%d %H:%M:%S")}, f)
    except OSError:
        pass


class AltaVoz:
    """Lleva a Pau de la mano para grabar su huella, hablandole."""

    def __init__(self, cfg, puente, locutor, escucha, salida):
        self.cfg, self.puente, self.locutor = cfg, puente, locutor
        self.escucha, self.salida = escucha, salida
        self.objetivo = float(cfg.get("alta_margen_objetivo", 0.15))
        self.minimo = int(cfg.get("alta_frases_minimas", 4))
        self.maximo = int(cfg.get("alta_frases_maximas", 8))

    def _decir(self, texto, segundos=12):
        """Lo dice por el altavoz Y lo deja en la burbuja."""
        estado("hablando", texto=texto)
        avisar(texto, segundos)
        try:
            reproducir(self.puente.frase_hablada(texto), self.salida)
        except Exception as e:
            log(f"no he podido hablar: {e}")

    def _oir(self, stream, espera=9):
        estado("escuchando")
        audio = self.escucha.grabar(stream, espera_voz=espera,
                                    on_nivel=lambda n: estado("escuchando", n))
        if audio is None or len(audio) < RATE * 0.4:
            return None, None
        try:
            dicho = self.puente.oir(audio)
        except Exception as e:
            log(f"no he podido transcribir: {e}")
            dicho = ""
        return audio, dicho

    # ---------------------------------------------------------------- #
    @staticmethod
    def _hhmm(txt, defecto):
        try:
            h, m = str(txt).split(":")
            return int(h) * 60 + int(m)
        except Exception:
            return defecto

    def _ofertas_hoy(self):
        hoy = time.strftime("%Y-%m-%d")
        try:
            d = json.load(open(OFERTAS, encoding="utf-8"))
            return d.get("n", 0) if d.get("fecha") == hoy else 0
        except Exception:
            return 0

    def _apuntar_oferta(self):
        """Apunta una oferta y cierra la sesion para no repetirla.

        OJO: hay que contar ANTES de abrir el fichero. Abrirlo en "w" lo vacia,
        asi que si se cuenta dentro del with, _ofertas_hoy() lee un fichero ya
        vacio, devuelve 0 y el contador se queda clavado en 1 para siempre (paso,
        y el tope diario no servia de nada)."""
        n = self._ofertas_hoy() + 1
        self._ofrecida_en_sesion = True      # la garantia vive con la cuenta
        try:
            with open(OFERTAS, "w", encoding="utf-8") as f:
                json.dump({"fecha": time.strftime("%Y-%m-%d"), "n": n}, f)
        except OSError:
            pass

    def puede_ofrecer(self):
        """¿Toca ofrecerle el alta ahora?

        Pau la aparco porque estaba trabajando, pero la quiere pronto. Asi que
        no se ofrece hasta `alta_ofrecer_desde` (19:00), y a partir de ahi: UNA
        vez por sesion, como mucho DOS al dia, y nunca en su franja de silencio.
        Si a esa hora no esta delante, no pasa nada: no se acumula, se vuelve a
        intentar manana."""
        if getattr(self, "_ofrecida_en_sesion", False):
            return False
        if self._ofertas_hoy() >= int(self.cfg.get("alta_ofertas_por_dia", 2)):
            return False
        ahora = time.localtime()
        minutos = ahora.tm_hour * 60 + ahora.tm_min
        desde = self._hhmm(self.cfg.get("alta_ofrecer_desde", "19:00"), 19 * 60)
        hasta = self._hhmm(self.cfg.get("alta_ofrecer_hasta", "23:30"), 23 * 60 + 30)
        return desde <= minutos < hasta

    def avisar_corto(self, stream):
        """Lo que pasa cuando le habla y no hay huella, con la oferta apagada.

        Una frase y punto: ni le propone nada ni le hace leer nada, que puede
        estar trabajando. Eso si, se queda escuchando UNA vez por si dice la
        frase de disparo ("aprende mi voz"): asi el alta esta a un paso cuando le
        apetezca, sin que Jarvis insista.

        Devuelve True si el ha pedido el alta ahi mismo.
        """
        self._decir(self.cfg.get(
            "alta_frase_no_reconozco",
            "Por voz todavia no te reconozco, senor. Cuando quieras lo"
            " arreglamos en un minuto."), 10)
        _, dicho = self._oir(stream, espera=6)
        if not dicho:
            return False
        d = _sin_puntos(dicho)
        if any(f in d for f in DISPARO):
            log(f"alta de voz: la pide el ('{d}')")
            return True
        return False

    def pedida_por_fuera(self):
        """True si alguien ha dejado la bandera (`jarvis voz-entrenar`)."""
        if os.path.exists(PEDIDA):
            try:
                os.remove(PEDIDA)
            except OSError:
                pass
            return True
        return False

    def ofrecer(self, stream):
        """Se lo propone. Devuelve True si acepta."""
        self._decir("No te reconozco todavia, senor. Puedo aprenderme tu voz en"
                    " menos de un minuto. ¿Lo hacemos? Di si o no.", 14)
        _, dicho = self._oir(stream)
        if dicho is None:
            log("alta de voz: nadie contesta")
            return False
        d = _sin_puntos(dicho)
        log(f"alta de voz: contesta '{d}'")
        if any(d == n or d.startswith(n + " ") for n in NO):
            self._decir("De acuerdo, lo dejamos para otro momento.", 8)
            return False
        if not any(s in d.split() or d.startswith(s) for s in SI):
            self._decir("No te he entendido; lo dejamos para luego.", 8)
            return False
        return True

    def grabar(self, stream):
        """El alta en si. Devuelve (listo, margen)."""
        vectores = _cargar_parcial()
        if vectores:
            self._decir(f"Seguimos donde lo dejamos: llevas {len(vectores)} frases.", 8)
        else:
            self._decir("Voy a decirte frases cortas. Repitelas con tu tono normal.", 10)

        fondo = self.locutor.fondo
        fondo_vs = None
        try:
            fondo_vs = self.locutor._vh.cargar_fondo_vectores() if self.locutor._vh else None
        except Exception:
            pass

        i = len(vectores)
        while i < self.maximo:
            frase = FRASES_ALTA[i % len(FRASES_ALTA)]
            self._decir(f"Repite: {frase}", 14)
            audio, dicho = self._oir(stream, espera=10)
            if audio is None:
                self._decir("No te he oido. Lo dejamos aqui; lo guardado no se pierde.", 10)
                _guardar_parcial(vectores)
                return False, None
            if _parecido_frase(dicho, frase) < 0.5:
                # No ha leido lo que se le pedia: puede ser ruido, la tele, o
                # que no se ha enterado. Se repite la misma, no se cuenta.
                log(f"alta de voz: esperaba '{frase}' y he oido '{dicho}'")
                self._decir("No era eso. Te la repito.", 7)
                continue
            vec = self.locutor.vector(audio)
            if not vec:
                self._decir("Ese audio no me sirve. Otra vez.", 7)
                continue
            vectores.append(list(vec))
            _guardar_parcial(vectores)
            i = len(vectores)
            log(f"alta de voz: {i} frases guardadas")
            if i >= self.minimo and fondo_vs:
                huella = np.mean(np.array(vectores, dtype=float), axis=0).tolist()
                m, propio, ajeno = self.locutor._vh.margen(
                    [np.array(v, float) for v in vectores], huella, fondo, fondo_vs)
                if m is not None and m >= self.objetivo:
                    return self._cerrar(vectores, huella, m, propio, ajeno)
        # Se acabaron las frases: se cierra con lo que haya.
        huella = np.mean(np.array(vectores, dtype=float), axis=0).tolist()
        m = propio = ajeno = None
        if fondo_vs:
            m, propio, ajeno = self.locutor._vh.margen(
                [np.array(v, float) for v in vectores], huella, fondo, fondo_vs)
        return self._cerrar(vectores, huella, m, propio, ajeno)

    def _cerrar(self, vectores, huella, margen, propio, ajeno):
        """Guarda la huella, deja el liston puesto y lo cuenta en voz alta."""
        if propio is not None and ajeno is not None:
            liston = round(max(0.2, min(0.9, (propio + ajeno) / 2)), 3)
        else:
            liston = float(self.cfg.get("parecido_minimo", 0.515))
        with open(self.locutor.fichero, "w", encoding="utf-8") as f:
            json.dump({"huella": huella, "muestras": len(vectores),
                       "vectores": vectores,
                       "maquina": os.environ.get("COMPUTERNAME", "?"),
                       "procedencia": "alta guiada por voz",
                       "creada": time.strftime("%Y-%m-%d %H:%M:%S")}, f)
        # el config manda: se puede apretar o aflojar sin tocar codigo
        try:
            ruta_cfg = os.path.join(DIR, "config.json")
            cfg = json.load(open(ruta_cfg, encoding="utf-8-sig"))
            cfg["parecido_minimo"] = liston
            cfg["parecido_minimo_activacion"] = round(max(0.2, liston - 0.10), 3)
            cfg["huella_muestras_minimas"] = min(len(vectores), 4)
            with open(ruta_cfg, "w", encoding="utf-8") as f:
                json.dump(cfg, f, ensure_ascii=False, indent=2)
            self.cfg.update(cfg)
        except Exception as e:
            log(f"no he podido guardar el liston en config.json: {e}")
        # que la escucha lo use YA, sin reiniciar
        self.locutor.huella = huella
        self.locutor.muestras = len(vectores)
        self.locutor.min_muestras = min(len(vectores), 4)
        self.locutor.umbral = liston
        try:
            os.remove(PARCIAL)
        except OSError:
            pass
        if margen is not None:
            log(f"alta de voz COMPLETADA: {len(vectores)} frases, liston {liston},"
                f" margen {margen:+.3f} (tu voz {propio:.3f} / mejor ajena {ajeno:.3f})")
            self._decir(f"Listo. Ya te reconozco, con {len(vectores)} frases y"
                        f" un margen de {margen:.2f}. A partir de ahora solo te"
                        f" obedezco a ti.", 14)
        else:
            log(f"alta de voz completada: {len(vectores)} frases, liston {liston}")
            self._decir(f"Listo, ya te reconozco con {len(vectores)} frases.", 10)
        return True, margen


class Escucha:
    def __init__(self, cfg):
        self.silencio_ms = cfg.get("silencio_ms", 1100)
        self.max_seg = cfg.get("max_segundos_frase", 15)
        self.min_seg = cfg.get("min_segundos_frase", 0.5)
        self.factor = cfg.get("factor_umbral_voz", 2.0)
        self.umbral = 300.0

    def calibrar(self, stream):
        muestras = []
        for _ in range(15):                       # ~1,2 s de ruido ambiente
            bloque, _ = stream.read(CHUNK)
            muestras.append(np.abs(bloque[:, 0].astype(np.float32)).mean())
        # percentil bajo: si Pau habla durante la calibracion no infla el umbral
        base = float(np.percentile(muestras, 25))
        self.umbral = max(base * self.factor, 250.0)
        log(f"ruido de fondo {base:.0f} -> umbral de voz {self.umbral:.0f}")
        # RUIDO DE FONDO CERO NO ES UNA HABITACION MUY SILENCIOSA (9/09/2026).
        # Un microfono vivo SIEMPRE trae algo, aunque solo sea el zumbido del
        # portatil. Un cero pelado es la firma del mute del sistema, y hasta hoy
        # se apuntaba en el log tan tranquilo y se seguia como si nada, con el
        # umbral pegado a su minimo.
        if base < 1.0:
            log("AVISO: ruido de fondo 0; eso es silencio digital, no silencio. "
                "Reviso si el microfono esta silenciado.")
            for linea in revisar_micro():
                log(f"microfono al calibrar: {linea}")
        return self.umbral

    def grabar(self, stream, preroll=None, espera_voz=None, on_nivel=None):
        """Graba hasta que hay silencio. `preroll` son los bloques justo
        anteriores (evita comerse la primera silaba). Si `espera_voz` esta puesto
        y nadie habla en ese tiempo, devuelve None."""
        frames = list(preroll or [])
        hablo = False
        t_inicio = time.time()
        callado = 0
        while True:
            bloque, _ = stream.read(CHUNK)
            mono = bloque[:, 0]
            nivel = float(np.abs(mono.astype(np.float32)).mean())
            if on_nivel:
                on_nivel(min(nivel / max(self.umbral * 4, 1.0), 1.0))
            if not hablo:
                if nivel >= self.umbral:
                    hablo = True
                    frames.append(mono.copy())
                elif espera_voz and time.time() - t_inicio > espera_voz:
                    return None
                else:
                    frames.append(mono.copy())
                    if len(frames) > 12:          # no acumular silencio infinito
                        frames.pop(0)
                continue
            frames.append(mono.copy())
            callado = callado + 80 if nivel < self.umbral else 0
            dur = time.time() - t_inicio
            if dur >= self.max_seg:
                break
            if callado >= self.silencio_ms and dur >= self.min_seg:
                break
        return np.concatenate(frames) if frames else None


# --------------------------------------------------------------------------- #
# puente
# --------------------------------------------------------------------------- #
class Puente:
    def __init__(self, cfg):
        self.url = cfg["url"].rstrip("/")
        # De QUE equipo viene la voz. Pau, 5/09/2026: "ha de reconocer desde que
        # pc se le habla". Tiene sobremesa y portatil con el mismo cliente y la
        # misma sesion; sin esto, Jarvis no sabe cual tiene delante y contesta
        # cosas del equipo equivocado (o abre un programa donde Pau no esta).
        # Se puede fijar a mano con "equipo" en config.json; si no, el nombre de
        # la maquina.
        import socket
        equipo = cfg.get("equipo") or socket.gethostname()
        self.cab = {"X-Jarvis-Token": cfg["token"],
                    "X-Jarvis-Session": cfg.get("sesion", "main"),
                    "X-Jarvis-Equipo": equipo}

    def salud(self, intentos=60, espera=10):
        """Reintenta hasta que el servidor este disponible: si el PC arranca
        antes que el servidor, o la red tarda, no queremos que el proceso muera."""
        for i in range(1, intentos + 1):
            try:
                r = requests.get(self.url + "/health", timeout=15)
                r.raise_for_status()
                return r.json()
            except Exception as e:
                log(f"puente no disponible ({type(e).__name__}), reintento {i}/{intentos} en {espera}s")
                time.sleep(espera)
        raise RuntimeError("el puente de voz no responde")

    def turno(self, audio, segundos=None, sesion=None):
        cab = dict(self.cab)
        if segundos:
            cab["X-Jarvis-Duracion"] = f"{segundos:.1f}"
        if sesion:
            # Las consultas simultaneas van a OTRA sesion: dos turnos a la vez
            # sobre la misma se pisan el fichero y sale
            # "session file changed while embedded prompt lock was released",
            # que a Pau le llegaba como "se me ha cruzado otra tarea, Señor".
            cab["X-Jarvis-Session"] = sesion
        r = requests.post(self.url + "/turn", data=wav_bytes(normalizar(audio)),
                          headers={**cab, "Content-Type": "audio/wav"},
                          timeout=300)
        r.raise_for_status()
        dec = lambda k: base64.b64decode(r.headers.get(k, "")).decode("utf-8", "replace")
        return {"audio": r.content, "oido": dec("X-Jarvis-Heard"),
                "respuesta": dec("X-Jarvis-Reply"),
                "dormir": r.headers.get("X-Jarvis-Dormir") == "1",
                "ignorar": r.headers.get("X-Jarvis-Ignorar") == "1",
                "secs": r.headers.get("X-Jarvis-Secs", "?")}

    def oir(self, audio):
        """Solo transcribe (no pregunta al agente). Se usa en el alta de voz,
        donde hace falta saber QUE ha dicho, no contestarle."""
        r = requests.post(self.url + "/stt", data=wav_bytes(normalizar(audio)),
                          headers={**self.cab, "Content-Type": "audio/wav"},
                          timeout=120)
        r.raise_for_status()
        return r.json().get("text", "")

    def frase_hablada(self, texto, cache=None):
        """Genera (y cachea en disco) un wav fijo, para que el saludo suene al
        instante en vez de esperar al TTS cada vez."""
        if cache and os.path.exists(cache):
            return open(cache, "rb").read()
        r = requests.post(self.url + "/tts", json={"text": texto},
                          headers=self.cab, timeout=120)
        r.raise_for_status()
        if cache:
            with open(cache, "wb") as f:
                f.write(r.content)
        return r.content


# --------------------------------------------------------------------------- #
def main():
    ap = argparse.ArgumentParser(description="Jarvis por voz en el PC")
    ap.add_argument("--list-devices", action="store_true")
    ap.add_argument("--simular", metavar="FICHERO.WAV",
                    help="inyecta un wav como si viniera del microfono")
    ap.add_argument("--test", action="store_true",
                    help="graba 5 s y responde, sin esperar la palabra")
    args = ap.parse_args()

    if args.list_devices:
        print(sd.query_devices())
        return

    cfg = cargar_config()
    puente = Puente(cfg)
    log(f"puente OK: {puente.salud()}")

    salida = elegir_altavoz(cfg)
    entrada = elegir_microfono(cfg)
    # NADA DE EMPEZAR CON EL MICRO MUDO (9/09/2026). Es lo primero que hay que
    # descartar y lo ultimo que se le ocurre a nadie: ver el blindaje de arriba.
    try:
        nombre_micro = (sd.query_devices()[entrada]["name"] if entrada is not None
                        else sd.query_devices(kind="input")["name"])
    except Exception:
        nombre_micro = None
    for linea in revisar_micro(nombre_micro):
        log(f"microfono al arrancar: {linea}")
    arrancar_vigia_micro(nombre_micro)
    # Por defecto NO saluda: Pau pidio que no dijera "Hola, Señor" y esperara
    # callado a que termine de hablar. Se puede volver a activar poniendo
    # "saludar_al_activar": true en config.json.
    saludar = bool(cfg.get("saludar_al_activar", False))
    saludo_txt = cfg.get("saludo", "Hola, Señor.")
    despedida_txt = cfg.get("despedida", "Hasta luego, Señor.")
    saludo = (puente.frase_hablada(saludo_txt, os.path.join(DIR, "saludo.wav"))
              if saludar else None)
    despedida = puente.frase_hablada(despedida_txt, os.path.join(DIR, "despedida.wav"))
    # CORTESIA MIENTRAS PIENSA (5/09/2026). Medido: el turno son ~5,5 s y de esos
    # ~4,5 s es el LLM. Pau se quedaba mirando el vacio sin saber si le habia
    # oido. Ahora, si el agente tarda mas de `espera_cortesia_seg`, suelta una
    # frase corta y CACHEADA en disco (suena al instante, no gasta TTS).
    # Ponerlo a 0 en config.json lo desactiva.
    espera_cortesia = float(cfg.get("espera_cortesia_seg", 1.8))
    cortesia = (puente.frase_hablada(cfg.get("frase_cortesia", "Un momento, Señor."),
                                     os.path.join(DIR, "cortesia.wav"))
                if espera_cortesia > 0 else None)
    espera_dormir = cfg.get("segundos_hasta_dormir", 45)

    if args.test:
        log("grabando 5 segundos, hable ahora...")
        pitido(salida=salida)
        a = sd.rec(int(5 * RATE), samplerate=RATE, channels=1, dtype="int16",
                   device=entrada)
        sd.wait()
        r = puente.turno(a[:, 0])
        log(f"oido : {r['oido']}")
        log(f"Jarvis ({r['secs']}s): {r['respuesta']}")
        reproducir(r["audio"], salida)
        return

    from openwakeword.model import Model
    # VAD de Silero: solo se acepta una activacion si ADEMAS hay voz humana de
    # verdad. Es la solucion que la propia documentacion de openWakeWord da para
    # esto ("reduce significativamente las falsas activaciones en presencia de
    # ruido que no es voz") y el modelo ya venia instalado, sin usar.
    # El 1/09 el portatil intentaba activarse cada 20 s con ruido de sala: el
    # filtro de voz paraba casi todo, pero alguna se colaba igualmente. Esto lo
    # corta antes, en la propia palabra de activacion.
    umbral_vad = float(cfg.get("umbral_vad", 0.5))
    try:
        modelo = Model(wakeword_models=[cfg.get("modelo_wakeword", "hey_jarvis")],
                       inference_framework=cfg.get("framework", "onnx"),
                       vad_threshold=umbral_vad)
        log(f"VAD de voz humana activo (umbral {umbral_vad})")
    except TypeError:
        # openWakeWord antiguo: sin vad_threshold. Se sigue sin el.
        modelo = Model(wakeword_models=[cfg.get("modelo_wakeword", "hey_jarvis")],
                       inference_framework=cfg.get("framework", "onnx"))
        log("AVISO: esta version de openWakeWord no admite VAD")
    umbral_ww = cfg.get("umbral_wakeword", 0.35)
    det_es = cargar_detector_es(cfg)
    escucha = Escucha(cfg)

    if args.simular:
        with wave.open(args.simular, "rb") as w:
            audio = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
        mejor, disparo, via = 0.0, None, None
        for i in range(0, len(audio) - CHUNK, CHUNK):
            bloque = audio[i:i + CHUNK]
            p = max(modelo.predict(bloque).values())
            mejor = max(mejor, p)
            f = det_es.alimentar(bloque) if det_es else None
            if disparo is None and (p >= umbral_ww or f):
                disparo, via = i + CHUNK, (f"vosk:{f}" if f else f"oww:{p:.2f}")
        log(f"puntuacion maxima openWakeWord: {mejor:.2f} (umbral {umbral_ww})")
        if disparo is None:
            log("ningun detector se activo")
            return
        log(f"activacion por {via} en el segundo {disparo/RATE:.1f}")
        r = puente.turno(audio[disparo:])
        log(f"oido : {r['oido']}")
        log(f"Jarvis ({r['secs']}s): {r['respuesta']}")
        reproducir(r["audio"], salida)
        return

    # --- ajustes contra activaciones falsas (ver AudioSistema) ---
    audio_sis = AudioSistema(cfg.get("vigilar_altavoz", True),
                             cfg.get("umbral_altavoz", 0.02))
    log(f"vigilancia del altavoz: {audio_sis.motivo}")
    umbral_altavoz = cfg.get("umbral_altavoz", 0.008)
    # Por encima de esto, lo que se oye es el PC de Pau, no el: no se activa.
    tope_altavoz_activacion = float(cfg.get("tope_altavoz_activacion", 0.45))
    arrastre_altavoz = float(cfg.get("arrastre_altavoz", 4.0))
    margen_eco = float(cfg.get("margen_eco", 1.7))
    ultimo_aviso_audio = 0.0
    factor_sobre_audio = cfg.get("factor_voz_sobre_audio", 2.5)
    factor_activacion_debil = float(cfg.get("factor_activacion_debil", 1.2))
    frases_debiles = set(cfg.get("frases_activacion_debiles",
                                 ["jarvis", "harvis", "yarvis", "javis", "jarbis"]))
    solo_una_palabra = cfg.get("aceptar_jarvis_solo", False)
    conversacion = cfg.get("conversacion_continua", False)
    # Tras hablar por el altavoz, su propia voz sigue en el aire y volvia a
    # activarlo: se oia a si mismo decir "...Jarvis..." y contestaba en bucle.
    # Durante este margen no se acepta ninguna activacion.
    enfriamiento = float(cfg.get("segundos_tras_hablar", 2.0))
    fin_habla = 0.0
    max_descartes = cfg.get("descartes_para_dormir", 2)
    descartes = 0
    det_parada = cargar_detector_parada(cfg)
    pendientes = []          # consultas lanzadas que aun no han contestado
    locutor = Locutor(cfg, ruta_vosk(cfg))
    # El alta guiada necesita el locutor ya creado: aqui, no antes.
    alta = AltaVoz(cfg, puente, locutor, escucha, salida)
    ultima_oferta = 0.0
    log(f"modo {'conversacion continua' if conversacion else 'una orden por activacion'}")

    # --------------------------- bucle principal --------------------------- #
    preroll = collections.deque(maxlen=int(cfg.get("preroll_ms", 700) / 80))
    with sd.InputStream(samplerate=RATE, channels=1, dtype="int16",
                        blocksize=CHUNK, device=entrada) as stream:
        escucha.calibrar(stream)
        estado("dormido")
        log(f'DORMIDO. Diga "Jarvis" (umbral {umbral_ww}).')
        despierto = False
        # True solo cuando Pau ha dicho "Jarvis" o ha pulsado la bolita; False
        # cuando seguimos despiertos por la conversacion continua.
        activacion_explicita = False
        ultimo_vistazo_boton = 0.0
        try:                      # si quedo una pulsacion vieja, no vale
            os.remove(PETICION_DESPERTAR)
        except OSError:
            pass
        ultima = time.time()
        ultimo_vistazo_alta = 0.0
        while True:
            if not despierto:
                bloque, _ = stream.read(CHUNK)
                mono = bloque[:, 0]
                preroll.append(mono.copy())
                # El latido para el vigia (que corre en su hilo): mientras esto
                # suba, la escucha esta leyendo de verdad.
                _PULSO["bloques"] += 1
                if _APAGADO["desde"] and escucha_encendida():
                    _APAGADO["desde"] = 0.0
                # ¿Ha pedido el alta desde fuera (`jarvis voz-entrenar`)? Se mira
                # cada par de segundos. La hace ESTA escucha porque es quien
                # tiene el microfono: si la lanzara otro proceso se pelearian.
                # BOTON DE LA BOLITA (5/09/2026). Pau: "he de continuar la
                # charla si pulso la redonda". Pulsar el anillo del HUD escribe
                # despertar.json y aqui se despierta la escucha SIN palabra de
                # activacion y SIN pasar por el verificador de locutor: si ha
                # tocado su propio PC, ya se ha identificado de sobra.
                # Se mira a menudo (0,25 s) porque es un boton: si tarda, parece
                # que no funciona.
                if time.time() - ultimo_vistazo_boton > 0.25:
                    ultimo_vistazo_boton = time.time()
                    if os.path.exists(PETICION_DESPERTAR):
                        try:
                            os.remove(PETICION_DESPERTAR)
                        except OSError:
                            pass
                        log("BOTON de la bolita: despierto y escucho")
                        pitido(salida=salida)
                        estado("escuchando")
                        despierto, ultima = True, time.time()
                        activacion_explicita = True
                        descartes = 0
                        modelo.reset()
                        if det_es:
                            det_es.reset()
                        vaciar(stream)
                        continue
                if time.time() - ultimo_vistazo_alta > 2.0:
                    ultimo_vistazo_alta = time.time()
                    if alta.pedida_por_fuera():
                        log("alta de voz: pedida desde fuera, empiezo")
                        try:
                            alta.grabar(stream)
                        except Exception as e:
                            log(f"alta de voz: se ha torcido ({e})")
                        estado("dormido")
                        modelo.reset()
                        if det_es:
                            det_es.reset()
                        continue
                # aprende el eco del altavoz en todo momento, no solo al activarse
                nivel_actual = float(np.abs(mono.astype(np.float32)).mean())
                audio_sis.observar(nivel_actual)
                if time.time() < fin_habla:
                    # acaba de hablar: se ignora todo (y se vacia lo grabado)
                    modelo.reset()
                    if det_es:
                        det_es.reset()
                    continue
                punt = max(modelo.predict(mono).values())
                frase_es = det_es.alimentar(mono) if det_es else None
                if punt < umbral_ww and not frase_es:
                    continue

                # --- filtros contra activaciones falsas ---
                nivel_voz = nivel_actual
                pico_altavoz = audio_sis.pico_reciente()
                # Con el PC sonando NO se bloquea todo: se comprueba si lo que
                # entra por el microfono es MAS de lo que explica el altavoz.
                # Asi Pau puede hablarle con la peli puesta, pero la peli sola
                # no lo despierta.
                if not audio_sis.hay_voz_humana(nivel_voz, escucha.umbral, margen_eco):
                    if time.time() - ultimo_aviso_audio > 30:
                        log(f"ignorado: viene de su PC, no de usted "
                            f"(micro {nivel_voz:.0f}, altavoz {pico_altavoz:.3f}, "
                            f"voz tras quitar el eco {audio_sis.ultimo_residuo:.0f})")
                        ultimo_aviso_audio = time.time()
                    modelo.reset()
                    if det_es:
                        det_es.reset()
                    continue
                # El detector espanol es GRAMATICA CERRADA: encaja cualquier
                # sonido con la frase mas parecida, asi que por si solo NO puede
                # decidir una activacion. Medido el 1/09 en el portatil: intentos
                # cada 20 s con ruido de sala, todos por `vosk:jarvis`, y alguno
                # colandose. Ahora, si openWakeWord (que SI puntua) no ve nada,
                # la palabra de Vosk sola no vale: hara falta que la voz de Pau
                # confirme, y para eso esta el filtro de locutor de mas abajo.
                # La condicion estaba MAL puesta (1/09): solo bloqueaba cuando
                # NO habia con que medir la voz, que es justo el caso en el que
                # hay que ser permisivo. Con huella y CAM++ presentes -o sea
                # siempre- el guardia no hacia nada y el ruido seguia colandose
                # (visto: "ACTIVADO por vosk:jarvis (nivel 501)" con el VAD ya
                # encendido). Se bloquea SIEMPRE que openWakeWord no acompane:
                # la gramatica cerrada de Vosk no puede decidir una activacion
                # por si sola, porque no sabe decir "eso no era ninguna frase".
                if frase_es and punt < umbral_ww * 0.5 and not solo_una_palabra:
                    if time.time() - ultimo_aviso_audio > 30:
                        log(f"activacion solo de vosk ('{frase_es}', oww {punt:.2f}):"
                            f" el despertador no lo confirma, la ignoro")
                        ultimo_aviso_audio = time.time()
                    modelo.reset()
                    if det_es:
                        det_es.reset()
                    continue
                if frase_es and frase_es in frases_debiles and not solo_una_palabra:
                    # "jarvis" a secas dispara con cualquier conversacion de fondo;
                    # se exige que destaque sobre el ruido
                    # El 1,6 estaba a fuego y era demasiado exigente: con el
                    # ruido de fondo del despacho (umbral ~740) hacia falta
                    # gritar a 1184, y Pau decia "Jarvis" a 740-1180, asi que se
                    # ignoraba la mitad de las veces ("activacion floja"). Ahora
                    # es configurable y menos duro: el filtro de VOZ ya impide
                    # que una activacion de mas ejecute nada, asi que despertar
                    # de sobra sale barato y no despertar sale carisimo.
                    if nivel_voz < escucha.umbral * factor_activacion_debil:
                        log(f"activacion floja ignorada ('{frase_es}', nivel {nivel_voz:.0f})")
                        modelo.reset()
                        if det_es:
                            det_es.reset()
                        continue

                # ¿es la voz de Pau? Se mira con lo grabado justo antes de la
                # palabra: si es la tele, no se despierta siquiera.
                # Se comprueba SIEMPRE quien habla, no solo cuando suena el PC:
                # con la habitacion en silencio cualquiera podia despertarlo.
                if locutor.modo == "bloquear" or (
                        locutor.huella is not None and pico_altavoz > audio_sis.umbral_pico):
                    trozo = np.concatenate(list(preroll)) if preroll else mono
                    quien = locutor.es_la_voz(trozo)
                    # `None` NO es "no eres tu": es "no he podido saberlo". Con
                    # solo ~1,5 s de preroll, y casi todo silencio, Vosk se queda
                    # sin vector de hablante muy a menudo. Tratarlo como un no
                    # dejaba a Pau sin voz del todo estando la huella recien
                    # grabada y correcta (31/08: "no he podido reconocer la voz:
                    # no me activo" una y otra vez). Y no hace falta ser estricto
                    # AQUI: la orden COMPLETA se comprueba despues con es_pau(),
                    # que es la puerta de verdad -sin pasarla no se ejecuta nada-.
                    # Con el PC sonando se mantiene el no: ahi un vector ilegible
                    # suele ser la tele.
                    # Con ECAPA ya se puede medir la voz en el preroll (~1,5 s):
                    # Vosk no podia -por eso antes se abria la mano y se
                    # despertaba "a ver que dice"-, y esa puerta es la que hacia
                    # que el ruido lo encendiera. Pau lo quiere al reves: si no
                    # reconoce su voz, que NO se active. Con Vosk se mantiene la
                    # manga ancha, porque si no se quedaria sordo del todo.
                    if quien is None and locutor.hay_huella() and not locutor.mide_corto():
                        if pico_altavoz <= audio_sis.umbral_pico:
                            log("activacion sin medir (motor antiguo) y el PC callado:"
                                " despierto y lo decido con la frase entera")
                            quien = True
                    if quien is not True:
                        # False = no es su voz. None = no se ha podido comprobar;
                        # con el PC sonando eso casi siempre es la tele, asi que
                        # tampoco se despierta (mas vale no activarse de mas).
                        motivo = (f"no es su voz (parecido {locutor.ultimo_parecido:.2f})"
                                  if quien is False and locutor.ultimo_parecido is not None
                                  else "no he podido reconocer la voz")
                        if not locutor.hay_huella():
                            # Sin huella no obedece a nadie, pero NO se queda
                            # mudo: dice una frase corta y se calla. Solo ofrece
                            # el alta si "alta_ofrecer_sola" esta encendido (por
                            # defecto NO: Pau no quiere que le interrumpa
                            # mientras trabaja). Una vez por hora como mucho.
                            if time.time() - ultima_oferta > float(
                                    cfg.get("alta_espera_entre_ofertas", 3600)):
                                ultima_oferta = time.time()
                                try:
                                    if alta.puede_ofrecer():
                                        # Ya son horas: se le ofrece UNA vez.
                                        alta._apuntar_oferta()
                                        if alta.ofrecer(stream):
                                            alta.grabar(stream)
                                    elif alta.avisar_corto(stream):
                                        # Fuera de horas solo se avisa; si el
                                        # dice "aprende mi voz", se hace igual.
                                        alta.grabar(stream)
                                except Exception as e:
                                    log(f"alta de voz: se ha torcido ({e})")
                                estado("dormido")
                                modelo.reset()
                                if det_es:
                                    det_es.reset()
                                continue
                        if time.time() - ultimo_aviso_audio > 20:
                            log(f"{motivo}: no me activo")
                            ultimo_aviso_audio = time.time()
                        modelo.reset()
                        if det_es:
                            det_es.reset()
                        continue
                    # Puede no haber parecido: al despertar sin poder medir se
                    # sigue adelante a proposito (lo decide la frase entera), y
                    # entonces `ultimo_parecido` sigue a None. Formatearlo a
                    # ciegas tiraba la escucha entera con un TypeError.
                    if locutor.ultimo_parecido is not None:
                        log(f"voz reconocida ({locutor.ultimo_parecido:.2f})")
                    else:
                        log("voz sin medir en la activacion; la decide la frase entera")
                # NO ACTIVARSE CON EL SONIDO DEL PROPIO PC (7/09/2026).
                # Pau: "se activa solo el micro, no he dicho jarvis en ningun
                # momento". En el log: `ACTIVADO por vosk:jarvis (nivel 1744,
                # altavoz 0.72)` -- tenia un video puesto, Vosk oyo algo
                # parecido a "Jarvis" EN ESE AUDIO y se activo, y luego grabo 13
                # segundos del video. Antes lo frenaba la huella de voz, pero se
                # quito a peticion suya, asi que hace falta una regla que no
                # dependa de reconocerle: si los altavoces suenan FUERTE, no se
                # activa. Se puede subir/bajar con `tope_altavoz_activacion`;
                # a 0 se desactiva esta proteccion.
                if not escucha_encendida():
                    # SORDO 23 HORAS POR UN BOTON (8/09/2026). El interruptor se
                    # quedo en OFF entre dos pulsaciones rapidas y Jarvis
                    # aguanto un dia entero oyendole y callando, apuntando esta
                    # misma linea en un log que nadie mira. Ahora, si lleva mas
                    # de media hora apagado ESTANDO EL DELANTE (le acabamos de
                    # oir), se lo dice en la bolita, que es donde mira.
                    if not _APAGADO["desde"]:
                        _APAGADO["desde"] = time.time()
                    callado = time.time() - _APAGADO["desde"]
                    if callado > 1800 and time.time() - _APAGADO["avisado"] > 3600:
                        _APAGADO["avisado"] = time.time()
                        log(f"VIGIA: {callado / 3600:.1f} h con el microfono "
                            f"apagado; se lo recuerdo en la bolita")
                        avisar("Llevo horas con el microfono apagado. "
                               "Pulsa el boton del micro si quieres que te oiga.", 12)
                    if time.time() - ultimo_aviso_audio > 30:
                        log("NO me activo: el boton del microfono esta APAGADO")
                        ultimo_aviso_audio = time.time()
                    modelo.reset()
                    if det_es:
                        det_es.reset()
                    continue
                if tope_altavoz_activacion > 0 and pico_altavoz > tope_altavoz_activacion:
                    if time.time() - ultimo_aviso_audio > 20:
                        log(f"NO me activo: sus altavoces estan altos "
                            f"({pico_altavoz:.2f} > {tope_altavoz_activacion}); "
                            f"eso suena a su PC, no a usted")
                        ultimo_aviso_audio = time.time()
                    modelo.reset()
                    if det_es:
                        det_es.reset()
                    continue
                log(f"ACTIVADO por {'vosk:' + frase_es if frase_es else f'oww {punt:.2f}'}"
                    f" (nivel {nivel_voz:.0f}, altavoz {pico_altavoz:.2f})")
                modelo.reset()
                if det_es:
                    det_es.reset()
                if saludar and saludo:
                    estado("hablando")
                    reproducir(saludo, salida)
                    fin_habla = time.time() + enfriamiento
                else:
                    # solo un pitido: escucha callado hasta que Pau termine
                    pitido(salida=salida)
                estado("escuchando")
                despierto, ultima = True, time.time()
                activacion_explicita = True      # ha dicho "Jarvis": puede silenciar
                # NO se vacia el buffer ni se borra el preroll: Pau suele seguir
                # hablando encadenado ("Jarvis, abre Spotify...") y al descartar
                # lo grabado durante el pitido se perdian las primeras palabras
                # (llego "en Spotify y dale play" en vez de "abre Spotify y dale
                # play"). Solo se quitan los bloques anteriores a la activacion.
                for _ in range(min(len(preroll), 6)):
                    preroll.popleft()
                continue

            # despierto: se graba la orden
            # SILENCIAR SOLO SI PAU HA LLAMADO (5/09/2026). Pau: "me mutea solo
            # a veces, solo ha de hacerlo si yo digo jarvis". Antes se silenciaba
            # en CADA grabacion, incluidas las que vienen de seguir despierto por
            # la conversacion continua: con 40 s de ventana, su musica se cortaba
            # una y otra vez sin que el hubiera dicho nada. Ahora solo se silencia
            # cuando la activacion fue explicita: palabra "Jarvis" o boton de la
            # bolita. En el resto se graba con la musica puesta (Whisper aguanta;
            # peor es cortarle la musica cada pocos segundos).
            silenciado = (audio_sis.silenciar_otros(True)
                          if (cfg.get("silenciar_al_escuchar", True)
                              and activacion_explicita) else False)
            try:
                audio = escucha.grabar(stream, preroll=list(preroll),
                                       espera_voz=cfg.get("espera_voz", 8),
                                       on_nivel=lambda n: estado("escuchando", n))
            finally:
                if silenciado:
                    audio_sis.silenciar_otros(False)
            preroll.clear()
            if audio is None:
                if time.time() - ultima > espera_dormir:
                    log("silencio prolongado: vuelvo a DORMIDO")
                    estado("dormido")
                    despierto = False
                    modelo.reset()
                    if det_es:
                        det_es.reset()
                continue
            prop = proporcion_voz(audio, escucha.umbral)
            if prop < cfg.get("proporcion_voz_minima", 0.12):
                # casi todo silencio: Whisper se inventaria una frase
                log(f"descartado: apenas hay voz ({prop:.0%} de la grabacion)")
                estado("dormido")
                despierto = False
                modelo.reset()
                if det_es:
                    det_es.reset()
                continue
            pc_callado = audio_sis.pico_reciente() <= audio_sis.umbral_pico
            es_pau, parecido = locutor.es_pau(audio, pc_callado)
            if not es_pau:
                if parecido is not None:
                    # 6/09/2026: el log ensenaba `umbral` mientras la decision la
                    # tomaba `umbral_ecapa`, que es OTRO valor. Salia
                    # "parecido 0.39, liston 0.32: no ejecuto nada" -- un rechazo
                    # que parecia imposible y que nos costo horas de despiste.
                    # Ahora se ensena el que de verdad se ha comparado.
                    detalle = (f"parecido {parecido:.2f}, liston "
                               f"{locutor.liston_usado():.2f}")
                elif not locutor.hay_huella():
                    detalle = "sin huella valida"
                else:
                    detalle = locutor.ultimo_motivo or "no he podido medir la voz"
                log(f"NO es la voz de Pau ({detalle}): no ejecuto nada")
                # Aviso discreto en la burbuja, sin decir ni hacer nada mas.
                avisar("No te reconozco." if locutor.hay_huella() else
                       "Sin huella de voz: usa jarvis voz-entrenar.", 6)
                estado("dormido")
                despierto = False
                modelo.reset()
                if det_es:
                    det_es.reset()
                continue
            log(f"frase de {len(audio)/RATE:.1f}s"
                + (f", voz de Pau ({parecido:.2f})" if parecido else "")
                + ", enviando...")
            estado("pensando")
            avisar("Un momento, me pongo con ello...", 90)
            actividad("Le he entendido y me pongo con ello")

            # La peticion va en un hilo aparte para PODER ABORTARLA: mientras
            # Jarvis piensa, se sigue oyendo el microfono y si Pau dice
            # "jarvis para", se tira lo que estuviera haciendo y se le escucha
            # de nuevo. Antes el proceso se quedaba bloqueado esperando y no
            # habia forma de cambiar de idea a mitad.
            resultado = {}

            def _pedir():
                for intento in (1, 2):
                    try:
                        resultado["r"] = puente.turno(audio, len(audio) / RATE)
                        return
                    except Exception as e:
                        log(f"error hablando con el puente (intento {intento}): {e}")
                        time.sleep(2)

            hilo = threading.Thread(target=_pedir, daemon=True)
            reseteo_pendiente = threading.Event()
            hilo.start()
            abortado = False
            t_pensando = time.time()
            cortesia_dicha = False
            if det_parada:
                det_parada.reset()
            det_es and det_es.reset()
            modelo.reset()
            while hilo.is_alive():
                try:
                    bloque, _ = stream.read(CHUNK)
                except Exception:
                    time.sleep(0.05)
                    continue
                mono_p = bloque[:, 0]
                if reseteo_pendiente.is_set():
                    reseteo_pendiente.clear()
                    if det_parada:
                        det_parada.reset()
                    if det_es:
                        det_es.reset()
                    modelo.reset()
                nivel_p = float(np.abs(mono_p.astype(np.float32)).mean())
                audio_sis.observar(nivel_p)
                # Se dice UNA sola vez y en un hilo aparte: el bucle no puede
                # pararse a hablar, porque es el que oye "jarvis para". Al
                # terminar se resetean los detectores para que el eco de la
                # propia frase no se cuele como una orden nueva.
                if (cortesia is not None and not cortesia_dicha
                        and time.time() - t_pensando >= espera_cortesia):
                    cortesia_dicha = True
                    log(f"el agente tarda >{espera_cortesia}s: digo la frase de espera")

                    def _decir_espera():
                        try:
                            reproducir(cortesia, salida)
                        except Exception as e:
                            log(f"no pude decir la frase de espera: {e}")
                        finally:
                            # Los detectores NO se tocan desde este hilo: el
                            # bucle de abajo los esta alimentando a la vez. Se
                            # deja la marca y los resetea el propio bucle.
                            reseteo_pendiente.set()

                    threading.Thread(target=_decir_espera, daemon=True).start()
                if det_parada:
                    palabra = det_parada.alimentar(mono_p, solo_final=True)
                    # mientras piensa, Jarvis esta callado: se puede exigir que
                    # suene a voz de verdad y no a ruido de fondo
                    if palabra and nivel_p >= escucha.umbral:
                        log(f"ABORTADO mientras pensaba, por '{palabra}' (nivel {nivel_p:.0f})")
                        abortado = True
                        break
                # SEGUNDA ORDEN EN PARALELO: si vuelve a decir "Jarvis" mientras
                # la anterior sigue en marcha, se le atiende igual y las dos
                # respuestas llegan cuando esten. Pau lo pidio asi: poder
                # encadenar consultas sin esperar a que termine la primera.
                otra = det_es.alimentar(mono_p) if det_es else None
                if otra and nivel_p >= escucha.umbral and len(pendientes) < 3:
                    log(f"segunda orden mientras pensaba (por '{otra}')")
                    avisar("Sigo con lo anterior y le escucho.", 8)
                    pitido(freq=1046, ms=90, salida=salida)
                    modelo.reset()
                    det_es.reset()
                    audio2 = escucha.grabar(stream, espera_voz=6,
                                            on_nivel=lambda n: estado("escuchando", n))
                    if audio2 is not None and proporcion_voz(audio2, escucha.umbral) >= 0.12:
                        d2 = {}
                        def _pedir2(a=audio2, dest=d2, n=len(pendientes) + 2):
                            try:
                                dest["r"] = puente.turno(a, len(a) / RATE,
                                                         sesion=f"paralelo-{n}")
                            except Exception as e:
                                log(f"error en la segunda orden: {e}")
                        h2 = threading.Thread(target=_pedir2, daemon=True)
                        h2.start()
                        pendientes.append((h2, d2))
                        log(f"{len(pendientes)} consulta(s) en marcha a la vez")
                    estado("pensando")
            hilo.join(timeout=5)
            r = resultado.get("r")
            if r is None:
                log("no se pudo completar el turno; sigo escuchando")
                estado("dormido" if not conversacion else "escuchando")
                despierto = conversacion
                activacion_explicita = False     # sigue la charla: no le cortes la musica
                continue
            if r["ignorar"]:
                log(f"descartado como ruido: '{r['oido']}'")
                descartes += 1
                if descartes >= max_descartes:
                    log(f"{descartes} descartes seguidos: vuelvo a DORMIDO")
                    estado("dormido")
                    despierto, descartes = False, 0
                    modelo.reset()
                    if det_es:
                        det_es.reset()
                else:
                    estado("escuchando")
                continue
            descartes = 0
            log(f"PAU   : {r['oido']}")
            log(f"JARVIS ({r['secs']}s): {r['respuesta']}")
            avisar(r["respuesta"], 20)
            actividad(f"Usted: {r['oido'][:70]}")
            actividad(f"Yo: {r['respuesta'][:90]}")
            estado("hablando", texto=r["respuesta"])
            # se sigue escuchando mientras habla: "Jarvis, calla" corta en seco
            cortado = reproducir(r["audio"], salida, stream=stream, parada=det_parada,
                                 umbral_voz=escucha.umbral, audio_sis=audio_sis,
                                 texto_propio=r["respuesta"], despertador=modelo,
                                 det_es=det_es, umbral_ww=umbral_ww)
            fin_habla = time.time() + enfriamiento
            vaciar(stream)
            if cortado:
                log("interrumpido por orden de Pau: quedo a la escucha")
                estado("escuchando")
                vaciar(stream)
                despierto, ultima = True, time.time()
                modelo.reset()
                if det_es:
                    det_es.reset()
                continue
            ultima = time.time()
            # respuestas de las consultas encadenadas, segun van llegando
            for h2, d2 in list(pendientes):
                if h2.is_alive():
                    continue
                pendientes.remove((h2, d2))
                r2 = d2.get("r")
                if not r2 or r2.get("ignorar"):
                    continue
                log(f"PAU (2): {r2['oido']}")
                log(f"JARVIS (2): {r2['respuesta']}")
                avisar(r2["respuesta"], 20)
                estado("hablando", texto=r2["respuesta"])
                reproducir(r2["audio"], salida, stream=stream, parada=det_parada,
                           umbral_voz=escucha.umbral, audio_sis=audio_sis,
                           texto_propio=r2["respuesta"], despertador=modelo,
                           det_es=det_es, umbral_ww=umbral_ww)
                fin_habla = time.time() + enfriamiento
                vaciar(stream)

            if r["dormir"] or not conversacion:
                if not conversacion and not r["dormir"]:
                    log("modo por orden: vuelvo a DORMIDO (diga 'Jarvis' otra vez)")
                else:
                    log("orden de apagado: vuelvo a DORMIDO")
                estado("dormido")
                despierto = False
                modelo.reset()
                if det_es:
                    det_es.reset()
            else:
                estado("escuchando")
            # el altavoz se cuela por el micro: descartamos lo grabado al hablar
            modelo.reset()
            try:
                sobrante = stream.read_available
                if sobrante:
                    stream.read(sobrante)
            except Exception:
                pass


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        log("detenido por el usuario")
    except Exception as e:
        log(f"FALLO: {type(e).__name__}: {e}")
        raise
