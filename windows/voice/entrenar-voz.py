#!/usr/bin/env python3
"""Huella de voz de Pau: grabarla, medirla y dejar el liston puesto.

Por que existe: la escucha aprendia la huella "sola", de las primeras frases que
oyera con el PC callado, y MIENTRAS TANTO obedecia a cualquiera. Eso es un
agujero: la tele o una visita podian darle ordenes a un Jarvis que abre
programas y maneja dos ordenadores. Ahora el aprendizaje es explicito y, sin
huella valida, la voz no obedece a nadie (se manda por texto: `jarvis "..."` o
Telegram, que no pasan por aqui).

Uso normal (lo que hace Pau):
    python entrenar-voz.py                 -> le pide leer 8 frases y guarda la huella

Otros usos:
    python entrenar-voz.py --muestras 12   -> mas frases, huella mas fina
    python entrenar-voz.py --evaluar       -> mide la huella que ya hay
    python entrenar-voz.py --desde-wav a.wav b.wav ...   -> huella desde ficheros
    python entrenar-voz.py --impostores <carpeta>        -> mide falsos positivos
    python entrenar-voz.py --no-ajustar    -> no toca el liston de config.json

La huella es POR MAQUINA: el vector depende del microfono, y el del sobremesa
(LifeCam) y el del portatil (array del AMD) no dan lo mismo. Hay que grabarla en
cada equipo.
"""
import argparse, json, os, sys, time, wave
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import voz_huella as vh      # mismo calculo que usa la escucha, a proposito

DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(DIR, "config.json")
HUELLA = os.path.join(DIR, "huella.json")
RATE = 16000

FRASES = [
    "Hola Jarvis, soy Pau y esta es mi voz.",
    "Jarvis, abre el navegador y busca el correo.",
    "Oye Jarvis, apaga la luz del despacho, por favor.",
    "Jarvis, ¿qué tengo en la agenda para mañana?",
    "Jarvis, pon música y baja un poco el volumen.",
    "Hey Jarvis, enséñame el estado de los servidores.",
    "Jarvis, recuérdame llamar al gestor esta tarde.",
    "Jarvis, cierra todo y bloquea el ordenador.",
    "Oye Jarvis, ¿cuánto queda de batería en el portátil?",
    "Jarvis, manda un mensaje al equipo diciendo que voy de camino.",
    "Jarvis, resume lo que ha pasado hoy en el correo.",
    "Hey Jarvis, apunta esto en la lista de la compra.",
]


def cargar_config():
    try:
        with open(CONFIG, encoding="utf-8-sig") as f:
            return json.load(f)
    except Exception:
        return {}


def guardar_config(cfg):
    with open(CONFIG, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


def hacer_vectorizador(cfg):
    ruta_es = cfg.get("modelo_vosk", os.path.join(DIR, "vosk-es"))
    ruta_spk = cfg.get("modelo_hablante", os.path.join(DIR, "vosk-spk"))
    for r in (ruta_es, ruta_spk):
        if not os.path.isdir(r):
            raise SystemExit(f"ERROR: falta el modelo {r}")
    return vh.Vectorizador(ruta_es, ruta_spk)


FONDO = vh.cargar_fondo()


def parecido(a, b):
    """Coseno CENTRADO con el fondo de voces (mismo calculo que la escucha)."""
    return vh.parecido(a, b, FONDO)


def grabar_frase(segundos_max=6.0, silencio=1.2, dispositivo=None):
    """Graba hasta que Pau se calla (o hasta el tope).

    `dispositivo` NO es opcional en la practica: sin el, sounddevice coge el
    microfono POR DEFECTO de Windows, que en este PC son unos Corsair HS80. Los
    HS80 apagados entregan silencio digital perfecto, asi que se grababan seis
    segundos de nada, Vosk no sacaba vector y las ocho frases salian "audio
    pobre" seguidas. La escucha nunca tuvo el problema porque elige el micro por
    nombre (`elegir_microfono`); el entrenador no lo hacia, y por eso la huella
    era imposible de grabar en esta maquina."""
    import sounddevice as sd
    trozos, callado, empezado = [], 0.0, False
    umbral = None
    with sd.InputStream(samplerate=RATE, channels=1, dtype="int16",
                        device=dispositivo,
                        blocksize=int(RATE * 0.1)) as flujo:
        t0 = time.time()
        fondo = []
        while time.time() - t0 < segundos_max:
            bloque, _ = flujo.read(int(RATE * 0.1))
            m = np.abs(bloque).mean()
            if umbral is None:
                fondo.append(m)
                if len(fondo) >= 5:
                    umbral = max(150.0, float(np.mean(fondo)) * 3)
                continue
            trozos.append(bloque.copy())
            if m > umbral:
                empezado, callado = True, 0.0
            elif empezado:
                callado += 0.1
                if callado >= silencio:
                    break
    if not trozos:
        return None
    return np.concatenate(trozos).flatten()


def elegir_microfono(cfg):
    """El MISMO microfono que usa la escucha, no el que diga Windows.

    Se reutiliza el selector de jarvis_voice.py a proposito: si cada uno eligiera
    por su cuenta, la huella podria grabarse con un micro y comprobarse con otro,
    y el vector de voz depende del microfono."""
    try:
        import jarvis_voice as jv
        idx = jv.elegir_microfono(cfg)
    except Exception as e:
        print(f"  AVISO: no he podido reutilizar el selector de la escucha ({e}股)"
              .replace("股", "") + " uso el de Windows por defecto")
        return None
    try:
        import sounddevice as sd
        nombre = sd.query_devices()[idx]["name"] if idx is not None else "(el de Windows por defecto)"
    except Exception:
        nombre = str(idx)
    print(f" microfono: {nombre}")
    return idx


def medir(huella, vectores, etiqueta):
    ps = [parecido(v, huella) for v in vectores]
    ps = [p for p in ps if p is not None]
    if not ps:
        return None
    print(f"  {etiqueta:<26} n={len(ps):<3} min={min(ps):.3f}  media={np.mean(ps):.3f}  max={max(ps):.3f}")
    return ps


def dejar_uno_fuera(vectores):
    """Parecido de cada muestra contra la huella hecha SIN ella. Es la forma
    honesta de estimar como de bien reconocera una frase NUEVA de Pau; medirla
    contra una huella que la incluye da un numero inflado."""
    fuera = []
    for i, v in enumerate(vectores):
        resto = [x for j, x in enumerate(vectores) if j != i]
        if not resto:
            continue
        media = np.mean(np.array(resto, dtype=float), axis=0).tolist()
        p = parecido(v, media)
        if p is not None:
            fuera.append(p)
    return fuera


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--muestras", type=int, default=8)
    ap.add_argument("--evaluar", action="store_true")
    ap.add_argument("--desde-wav", nargs="*", default=None)
    ap.add_argument("--impostores", default=os.path.join(DIR, "muestras"))
    ap.add_argument("--no-ajustar", action="store_true")
    a = ap.parse_args()

    cfg = cargar_config()
    vz = hacer_vectorizador(cfg)
    if FONDO is None:
        print("AVISO: no hay fondo-voz.json; el filtro separa bastante peor.")
    maquina = os.environ.get("COMPUTERNAME", "?")

    vectores = []
    if a.evaluar:
        try:
            d = json.load(open(HUELLA, encoding="utf-8"))
        except Exception:
            raise SystemExit("no hay huella todavia: ejecuta `jarvis voz-entrenar`")
        huella = d.get("huella")
        vectores = d.get("vectores") or []
        print(f"huella de {d.get('maquina','?')} con {d.get('muestras',0)} muestras")
    elif a.desde_wav:
        for r in a.desde_wav:
            v = vz.de_wav(r)
            if v:
                vectores.append(v)
                print(f"  leida {os.path.basename(r)}")
        if not vectores:
            raise SystemExit("ninguno de esos wav dio vector de voz")
        huella = np.mean(np.array(vectores, dtype=float), axis=0).tolist()
    else:
        print("=" * 62)
        print(" HUELLA DE VOZ DE JARVIS")
        print("=" * 62)
        print(f" Voy a pedirte {a.muestras} frases. Leelas en voz alta, con tu tono")
        print(" normal y a la distancia a la que sueles hablarle.")
        print(" Cada una empieza cuando pulses Intro y acaba cuando te calles.")
        print(" Tarda alrededor de un minuto y medio.")
        print("=" * 62)
        micro = elegir_microfono(cfg)
        # `continue` a secas decia "repetimos esta" y pasaba a la SIGUIENTE:
        # gastaba el intento igual. Con el microfono ocupado o de noche, las
        # ocho frases se iban en fallos y quedaban menos de 3 muestras -> el
        # entrenador abortaba sin dejar huella. Ahora se repite de verdad, con
        # un tope para no dejar a nadie atrapado en un bucle.
        intentos_max = 3
        for i in range(a.muestras):
            frase = FRASES[i % len(FRASES)]
            for intento in range(intentos_max):
                sufijo = "" if intento == 0 else f"  (intento {intento+1}/{intentos_max})"
                input(f"\n [{i+1}/{a.muestras}] Pulsa Intro y di:  \"{frase}\"{sufijo}\n > ")
                print("   grabando...", end="", flush=True)
                audio = grabar_frase(dispositivo=micro)
                if audio is None or len(audio) < RATE * 0.6:
                    print("  no te he oido, repetimos esta")
                    continue
                # Decir "audio pobre" cuando lo que pasa es que NO ENTRA NADA
                # manda a buscar el fallo donde no esta. Se separan los dos
                # casos: microfono mudo (silencio digital) y voz que Vosk no
                # consigue convertir en vector.
                nivel = float(np.abs(audio.astype(np.float32)).mean())
                if nivel < 5.0:
                    print(f"  por ese microfono no entra sonido (nivel {nivel:.1f}):"
                          " comprueba que esta encendido y sin silenciar")
                    continue
                v = vz.de_audio(audio)
                if not v:
                    print(f"  audio pobre (nivel {nivel:.0f}), repetimos esta")
                    continue
                vectores.append(v)
                print(f"  ok ({len(audio)/RATE:.1f}s)")
                break
            else:
                print(f"   me rindo con esta frase, sigo con la siguiente")
        if len(vectores) < 3:
            raise SystemExit("\nno he podido sacar suficientes muestras; reintenta")
        huella = np.mean(np.array(vectores, dtype=float), axis=0).tolist()

    print("\n--- medidas ---")
    propias = dejar_uno_fuera(vectores) if len(vectores) > 1 else []
    if propias:
        print(f"  {'tu voz (dejando una fuera)':<26} n={len(propias):<3} "
              f"min={min(propias):.3f}  media={np.mean(propias):.3f}  max={max(propias):.3f}")
    otros = []
    if a.impostores and os.path.isdir(a.impostores):
        usados = set(os.path.basename(r) for r in (a.desde_wav or []))
        vs = []
        for f in sorted(os.listdir(a.impostores)):
            if f.lower().endswith(".wav") and f not in usados:
                v = vz.de_wav(os.path.join(a.impostores, f))
                if v:
                    vs.append(v)
        otros = medir(huella, vs, "otras voces") or []

    # --- liston ---
    if propias and otros:
        # A medio camino entre la peor frase de Pau y la mejor de un impostor.
        bajo, alto = min(propias), max(otros)
        umbral = round((bajo + alto) / 2, 3) if alto < bajo else round(bajo - 0.02, 3)
        separacion = bajo - alto
    elif propias:
        umbral = round(min(propias) - 0.05, 3)
        separacion = None
    else:
        umbral = float(cfg.get("parecido_minimo", 0.55))
        separacion = None
    umbral = max(0.20, min(0.90, umbral))
    print(f"\n  liston propuesto: {umbral}"
          + (f"   (margen entre tu voz y las otras: {separacion:+.3f})"
             if separacion is not None else ""))
    if separacion is not None and separacion <= 0:
        print("  AVISO: tu voz y alguna de las otras se solapan; con este microfono")
        print("         el filtro no es fiable. Sube --muestras o graba mas cerca.")

    if a.evaluar:
        return

    with open(HUELLA, "w", encoding="utf-8") as f:
        json.dump({"huella": huella, "muestras": len(vectores),
                   "vectores": vectores, "maquina": maquina,
                   "creada": time.strftime("%Y-%m-%d %H:%M:%S")}, f)
    print(f"  huella guardada en {HUELLA} ({len(vectores)} muestras, maquina {maquina})")

    if not a.no_ajustar:
        cfg["parecido_minimo"] = umbral
        # Al activarse solo hay ~1,5 s de audio y el vector es mas ruidoso: se
        # exige algo menos para despertarlo, y el filtro serio va en la orden.
        cfg["parecido_minimo_activacion"] = round(max(0.20, umbral - 0.10), 3)
        cfg["voz_modo"] = "bloquear"
        cfg["huella_muestras_minimas"] = max(3, min(len(vectores), 6))
        guardar_config(cfg)
        print(f"  config.json: parecido_minimo={cfg['parecido_minimo']}, "
              f"activacion={cfg['parecido_minimo_activacion']}, modo=bloquear")
    print("\nListo: a partir de ahora Jarvis solo obedece por voz a esta voz.")


if __name__ == "__main__":
    main()
