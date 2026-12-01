#!/usr/bin/env python3
"""Enrolamiento de la voz de Pau para el filtro de locutor de la voz en vivo.

Graba 45-60 s de la voz de Pau EN ESTA MAQUINA y guarda su huella LOCALMENTE
(nunca se sube el audio a ningun sitio). La huella es por maquina: el microfono
cambia el vector. Re-grabar cuando quiera, el mismo comando.

IMPORTANTE (SpeechBrain ECAPA): la huella se construye PROMEDIANDO embeddings de
VENTANAS CORTAS (~2,5 s) de toda la grabacion, no un solo embedding de los 45 s.
En runtime es_pau puntua trozos de ~1-2 s; si la huella es de 45 s el coseno sale
sistematicamente mas bajo y bailando (0,47-0,71) y se solapa con el liston. Con la
huella promediada por ventanas, la voz de Pau en trozos cortos puntua mas alto y
estable, y separa mejor de otras voces.

Uso:
    python grabame.py                 # usa el motor de config.json
    python grabame.py --motor speechbrain
    python grabame.py --segundos 50
    python grabame.py --evaluar       # mide la huella que ya hay (sin re-grabar)
    python grabame.py --fijar         # tras medir, ESCRIBE el liston medido en config.json

Lo que necesita cada motor (si falta, el script lo dice y no hace nada):
    eagle       -> pip install pveagle  +  picovoice_access_key en config.json
                   (clave gratis en https://console.picovoice.ai/)
    speechbrain -> pip install speechbrain torch   (descarga el modelo la 1a vez)
"""
import argparse, json, os, sys, time, wave
import numpy as np

DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, DIR)
CONFIG = os.path.join(DIR, "config.json")
RATE = 16000
# ventana de ENROLAMIENTO (promediado de la huella) y de EVALUACION (mirar el
# score como lo vera es_pau en runtime: trozos cortos de ~1-2 s).
WIN_ENROL = 2.5
HOP_ENROL = 1.25
WIN_EVAL = 1.8

FRASES = [
    "Hola Jarvis, soy Pau y esta es mi voz.",
    "Jarvis, abre el navegador y busca el correo.",
    "Oye Jarvis, ¿qué tengo en la agenda para mañana?",
    "Jarvis, pon música y baja un poco el volumen.",
    "Hey Jarvis, enséñame el estado de los servidores.",
    "Jarvis, recuérdame llamar al gestor esta tarde.",
    "Oye Jarvis, ¿cuánto queda de batería en el portátil?",
    "Jarvis, resume lo que ha pasado hoy en el correo.",
    "Jarvis, qué día hace hoy y qué tiempo tengo esta semana.",
    "Oye Jarvis, apunta que mañana hay reunión con el equipo a las diez.",
    "Jarvis, dime el resumen de los leads que han entrado hoy.",
    "Hey Jarvis, pon una alarma para dentro de veinte minutos.",
]


def cfg():
    try:
        with open(CONFIG, encoding="utf-8-sig") as f:
            return json.load(f)
    except Exception:
        return {}


def micro(c):
    """El MISMO microfono que la escucha (config 'microfono'), no el de Windows."""
    try:
        import sounddevice as sd
        from jarvis_live import elegir_dispositivo
        idx = elegir_dispositivo(c.get("microfono"), entrada=True)
        nom = sd.query_devices(idx)["name"] if idx is not None else "(Windows por defecto)"
        print(f" microfono: {nom}")
        return idx
    except Exception as e:
        print(f" aviso: uso el microfono por defecto ({e})")
        return None


def grabar(segundos, dispositivo):
    import sounddevice as sd
    print(f"\n Grabando {segundos}s. Lee estas frases con tu tono normal, sin prisa.")
    print(" Si terminas antes, EMPIEZA OTRA VEZ desde arriba hasta que pare solo:\n")
    for f in FRASES:
        print("   ·", f)
    input("\n Pulsa Intro y empieza a leer...")
    print(" grabando", end="", flush=True)
    buf = []
    with sd.InputStream(samplerate=RATE, channels=1, dtype="int16",
                        device=dispositivo, blocksize=int(RATE * 0.5)) as s:
        t0 = time.time()
        while time.time() - t0 < segundos:
            b, _ = s.read(int(RATE * 0.5))
            buf.append(b[:, 0].copy())
            print(".", end="", flush=True)
    print(" listo")
    x = np.concatenate(buf)
    nivel = float(np.abs(x.astype(np.float32)).mean())
    if nivel < 5.0:
        raise SystemExit(f" por ese microfono no entra sonido (nivel {nivel:.1f}): "
                         "comprueba que esta encendido y sin silenciar")
    return x


def leer_wav(ruta):
    with wave.open(ruta) as w:
        d = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
        if w.getnchannels() > 1:
            d = d.reshape(-1, w.getnchannels())[:, 0]
        sr = w.getframerate()
    if sr != RATE:
        x = d.astype(np.float32)
        d = np.interp(np.arange(0, len(x), sr / RATE), np.arange(len(x)), x).astype(np.int16)
    return d


def impostores(carpeta):
    wavs = []
    vistos = set()
    for base in (carpeta, os.path.join(DIR, "muestras")):
        if os.path.isdir(base):
            for f in sorted(os.listdir(base)):
                if f.lower().endswith(".wav") and f not in vistos:
                    wavs.append(os.path.join(base, f)); vistos.add(f)
    return wavs


def ventanas(x, win=WIN_EVAL, hop=None):
    """Trozos de 'win' s (solapados 50% por defecto) para puntuar como runtime."""
    x = np.asarray(x).ravel()
    W = int(RATE * win)
    H = int(RATE * (hop if hop else win / 2))
    if len(x) <= W:
        return [x]
    return [x[i:i + W] for i in range(0, len(x) - W + 1, H)]


# --------------------------------------------------------------------------- #
def con_eagle(c, audio, evaluar):
    import pveagle
    key = c.get("picovoice_access_key") or os.environ.get("PV_ACCESS_KEY", "")
    if not key:
        raise SystemExit(" falta picovoice_access_key en config.json "
                         "(clave gratis en https://console.picovoice.ai/)")
    pfp = os.path.join(DIR, "locutor_eagle.pfp")
    if not evaluar:
        prof = pveagle.create_profiler(access_key=key)
        n, pct = prof.min_enroll_samples, 0.0
        x = audio.astype(np.int16)
        i = 0
        while i + n <= len(x) and pct < 100.0:
            pct, _ = prof.enroll(x[i:i + n].tolist())
            i += n
        print(f" enrolamiento Eagle: {pct:.0f}%")
        if pct < 100.0:
            print(" (no llego al 100%: graba mas segundos para una huella mejor)")
        with open(pfp, "wb") as f:
            f.write(prof.export().to_bytes())
        prof.delete()
        print(f" perfil guardado en {pfp}")
    if not os.path.exists(pfp):
        raise SystemExit(" no hay perfil; graba primero")
    with open(pfp, "rb") as f:
        prof = pveagle.EagleProfile.from_bytes(f.read())
    rec = pveagle.create_recognizer(access_key=key, speaker_profiles=[prof])
    def score(a):
        a = np.asarray(a, np.int16).ravel(); fl = rec.frame_length; best = 0.0
        for i in range(0, len(a) - fl + 1, fl):
            s = rec.process(a[i:i + fl].tolist())
            if s: best = max(best, float(s[0]))
        return best
    return score


def con_speechbrain(c, audio, evaluar):
    import torch
    ecapa_dir = os.path.join(DIR, "modelos", "ecapa-sb")
    # Si el modelo ya esta, offline (no toca internet); evita el warning de symlinks.
    if os.path.exists(os.path.join(ecapa_dir, "embedding_model.ckpt")):
        os.environ.setdefault("HF_HUB_OFFLINE", "1")
        os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    from speechbrain.inference.speaker import EncoderClassifier
    from speechbrain.utils.fetching import LocalStrategy
    enc = EncoderClassifier.from_hparams(
        source="speechbrain/spkrec-ecapa-voxceleb",
        savedir=ecapa_dir, run_opts={"device": "cpu"},
        local_strategy=LocalStrategy.COPY_SKIP_CACHE)

    def emb(a):
        x = np.asarray(a, np.float32).ravel() / 32768.0
        with torch.no_grad():
            e = enc.encode_batch(torch.tensor(x)[None, :]).squeeze().cpu().numpy()
        return e / (np.linalg.norm(e) + 1e-9)

    def huella_promediada(x):
        """Promedio de embeddings de ventanas cortas (descartando silencios).
        Asi la huella vive en el MISMO espacio que los trozos de 1-2 s que mira
        es_pau en runtime -> la voz de Pau puntua alto y estable."""
        x = np.asarray(x, np.int16).ravel()
        W = int(RATE * WIN_ENROL); H = int(RATE * HOP_ENROL)
        if len(x) <= W:
            return emb(x), 1
        niveles = [float(np.abs(x[i:i + W].astype(np.float32)).mean())
                   for i in range(0, len(x) - W + 1, H)]
        corte = max(8.0, 0.35 * float(np.median(niveles))) if niveles else 0.0
        embs = []
        for i in range(0, len(x) - W + 1, H):
            seg = x[i:i + W]
            if float(np.abs(seg.astype(np.float32)).mean()) < corte:
                continue
            embs.append(emb(seg))
        if not embs:
            return emb(x), 1
        m = np.mean(embs, axis=0)
        return m / (np.linalg.norm(m) + 1e-9), len(embs)

    npy = os.path.join(DIR, "locutor_ecapa.npy")
    if not evaluar:
        ref, n = huella_promediada(audio)
        np.save(npy, ref)
        print(f" embedding guardado en {npy} (promedio de {n} ventanas de {WIN_ENROL:.1f}s)")
    ref = np.load(npy)
    ref = ref / (np.linalg.norm(ref) + 1e-9)
    return lambda a: float((np.dot(emb(a), ref) + 1.0) / 2.0)


def fijar_umbrales(act, turno):
    """Escribe los listones medidos en config.json, conservando lo demas."""
    try:
        with open(CONFIG, encoding="utf-8-sig") as f:
            c = json.load(f)
    except Exception as e:
        print(f"  no pude leer config.json para fijar ({e})"); return
    c["live_umbral_locutor_activacion"] = act
    c["live_umbral_locutor"] = turno
    tmp = CONFIG + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(c, f, ensure_ascii=False, indent=2)
    os.replace(tmp, CONFIG)
    print(f"  FIJADO en config.json: live_umbral_locutor_activacion={act}  "
          f"live_umbral_locutor={turno}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--motor", default=None)
    ap.add_argument("--segundos", type=int, default=45)
    ap.add_argument("--evaluar", action="store_true")
    ap.add_argument("--fijar", action="store_true",
                    help="escribe el liston medido en config.json (si hay margen)")
    ap.add_argument("--impostores", default=os.path.join(DIR, "muestras"))
    a = ap.parse_args()
    c = cfg()
    motor = (a.motor or c.get("live_locutor_motor", "eagle")).lower()
    print("=" * 58)
    print(f" HUELLA DE VOZ DE PAU para la voz en vivo · motor {motor}")
    print("=" * 58)

    audio = None
    if not a.evaluar:
        audio = grabar(a.segundos, micro(c))

    if motor == "eagle":
        score = con_eagle(c, audio, a.evaluar)
    elif motor == "speechbrain":
        score = con_speechbrain(c, audio, a.evaluar)
    else:
        raise SystemExit(f" motor {motor!r} no soportado por el enrolador "
                         "(usa eagle o speechbrain)")

    print("\n--- medidas (score 0..1, mayor = mas Pau; por ventanas de 1,8s = runtime) ---")
    propio = None
    if audio is not None:
        sc = [score(w) for w in ventanas(audio)]
        sc = [s for s in sc if s is not None]
        if sc:
            propio = min(sc)
            print(f"  tu voz: {len(sc)} ventanas · min {min(sc):.3f} · "
                  f"mediana {float(np.median(sc)):.3f} · max {max(sc):.3f}")
    peor = 0.0
    n_imp = 0
    for w in impostores(a.impostores):
        try:
            d = leer_wav(w)
            iv = [score(v) for v in ventanas(d)]
            iv = [s for s in iv if s is not None]
            s = max(iv) if iv else 0.0        # peor caso: la ventana MAS parecida a Pau
        except Exception as e:
            print(f"  {os.path.basename(w):<24} fallo: {e}"); continue
        n_imp += 1
        print(f"  impostor {os.path.basename(w):<24} max {s:.3f}")
        peor = max(peor, s)

    if propio is not None:
        sep = propio - peor
        if n_imp == 0:
            # Sin impostores: liston prudente debajo del minimo de Pau.
            act = round(max(0.30, propio - 0.06), 2)
            turno = round(act + 0.05, 2)
            print(f"\n  tu min={propio:.3f} · SIN impostores para medir separacion")
            print(f"  liston sugerido (prudente): activacion ~ {act}  turno ~ {turno}")
        else:
            if sep > 0.06:
                base = (propio + peor) / 2
            else:
                base = propio - 0.03        # prioriza NO dejar mudo a Pau
            act = round(max(0.30, base), 2)
            turno = round(act + 0.05, 2)
            print(f"\n  tu min={propio:.3f}  impostor max={peor:.3f}  margen={sep:+.3f}")
            print(f"  liston sugerido: activacion ~ {act}  turno ~ {turno}")
            if sep < 0.10:
                print("  AVISO: separacion POBRE (<0.10). Regraba mas cerca del microfono")
                print("         y mas rato, o prueba otro motor (eagle). NO fijo nada.")
        if a.fijar:
            if n_imp == 0 or sep >= 0.10:
                fijar_umbrales(act, turno)
            else:
                print("  --fijar IGNORADO: separacion pobre, no toco los listones.")
    elif a.evaluar:
        print("  (modo --evaluar: no hay voz de Pau en vivo; solo mido impostores)")


if __name__ == "__main__":
    main()
