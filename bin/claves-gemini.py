#!/usr/bin/env python3
"""Gestion del pool de claves de Gemini (AI Studio) que usa Jarvis.

El nivel gratuito de AI Studio da cuota POR PROYECTO, no por cuenta ni por clave:
dos claves del mismo proyecto no suman nada. Por eso aqui no basta con anadir la
clave: se comprueba que responde, se avisa si esta repetida y se apunta DE QUE
CUENTA Y PROYECTO sale, para poder repartir la carga entre cuentas distintas.

Formato del pool (`gemini_keys.json`):
  - "keys": lista de CADENAS. No se toca: la leen tal cual ai/router.py,
    rotate-gemini.py y rotate_gemini.js.
  - "meta": mapa clave -> {"cuenta": ..., "proyecto": ...}. Lo lee el proxy.

Uso:
  claves-gemini.sh estado                     # prueba una a una: viva / minuto / dia / muerta
  claves-gemini.sh anadir AIza... [cuenta] [proyecto]
  claves-gemini.sh quitar <6 ultimos>
  claves-gemini.sh cuentas                    # recuento por cuenta, SIN gastar cuota
  claves-gemini.sh etiquetar <6 ultimos> <cuenta> <proyecto>
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request

POOL = os.path.expanduser("~/.openclaw/workspace/gemini_keys.json")
ESTADO = os.path.join(os.environ.get("JC_HOME", os.path.expanduser("~/jarvis-control")), "state/gemini-clave-activa.json")
BANQUILLO = os.path.join(os.environ.get("JC_HOME", os.path.expanduser("~/jarvis-control")), "state/gemini-claves-estado.json")
MODELO = "gemini-3.5-flash-lite"   # el mismo que usa Jarvis de primario
# Un turno real de Jarvis ronda los 26.000 tokens de entrada (system + 30
# herramientas + historial). Se prueba con ese tamano en una muestra pequena:
# hacerlo con las 51 gastaria mucho y ademas chocaria con el propio limite.
TOKENS_TURNO_REAL = 26000
MUESTRA_REAL = 5


def cargar():
    with open(POOL) as f:
        d = json.load(f)
    if isinstance(d, list):
        d = {"keys": d}
    d.setdefault("keys", [])
    d.setdefault("meta", {})
    # Formato antiguo por si alguien metio objetos dentro de "keys".
    planas, meta = [], dict(d["meta"])
    for k in d["keys"]:
        if isinstance(k, str):
            planas.append(k)
        elif isinstance(k, dict):
            kk = k.get("key") or k.get("apiKey")
            if kk:
                planas.append(kk)
                meta.setdefault(kk, {"cuenta": k.get("cuenta", "?"),
                                     "proyecto": k.get("proyecto", "?")})
    d["keys"], d["meta"] = planas, meta
    return d


def guardar(d):
    # Copia de seguridad antes de tocar el pool: si algo sale mal, Jarvis se queda mudo.
    os.makedirs(os.path.expanduser("~/backups"), exist_ok=True)
    with open(os.path.expanduser("~/backups/gemini_keys.json.bak-%s"
                                 % time.strftime("%Y%m%d-%H%M%S")), "w") as f:
        json.dump(cargar(), f, indent=1)
    if not d.get("keys"):
        raise SystemExit("me niego a dejar el pool vacio")
    tmp = POOL + ".tmp"
    with open(tmp, "w") as f:
        json.dump(d, f, indent=1)
    os.replace(tmp, POOL)   # atomico: el proxy nunca lee un fichero a medias
    os.chmod(POOL, 0o600)


def etiqueta(d, k):
    m = d.get("meta", {}).get(k) or {}
    return m.get("cuenta", "?"), m.get("proyecto", "?")


def probar(k, timeout=25):
    """Devuelve (estado, detalle).

    Distingue el limite POR MINUTO (que se pasa solo en menos de un minuto y no
    es motivo de alarma) del agotamiento diario y del proyecto de pago sin saldo.
    Confundirlos era justo lo que hacia parecer que el pool estaba seco."""
    req = urllib.request.Request(
        "https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent?key=%s"
        % (MODELO, k),
        data=json.dumps({"contents": [{"parts": [{"text": "di ok"}]}]}).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        t = time.time()
        urllib.request.urlopen(req, timeout=timeout).read()
        return "viva", "%.1fs" % (time.time() - t)
    except urllib.error.HTTPError as e:
        crudo = e.read()
        cuerpo = crudo[:400].decode("utf8", "ignore").replace("\n", " ")
        if e.code == 429:
            bajo = cuerpo.lower()
            if "prepayment credits" in bajo or "billing account" in bajo:
                return "sin saldo", "proyecto de pago sin credito"
            metricas = ""
            try:
                for det in json.loads(crudo.decode("utf8", "ignore"))["error"].get("details") or []:
                    for v in det.get("violations") or []:
                        metricas += " %s" % v.get("quotaId", "")
            except Exception:
                pass
            if "PerDay" in metricas:
                return "cuota dia", "cuota diaria agotada"
            if "PerMinute" in metricas or "PerSecond" in metricas or "retry in" in bajo:
                return "tope minuto", "solo iba deprisa; se pasa en <1 min"
            return "429", cuerpo[:90]
        if e.code in (500, 502, 503, 504):
            return "transitorio", "HTTP %d" % e.code
        if e.code == 403 and "SUSPENDED" in cuerpo:
            # Google suspende el proyecto cuando detecta abuso (crear muchos
            # proyectos y darles cana seguido). La clave no vuelve sola.
            return "suspendida", "proyecto suspendido por Google"
        return "muerta", "HTTP %d %s" % (e.code, cuerpo[:90])
    except Exception as e:
        return "muerta", "%s %s" % (type(e).__name__, e)


# Estados que NO cuentan como perdida de cuota: la clave sirve, solo hay que esperar.
BUENOS = ("viva", "tope minuto", "transitorio")


def probar_turno_real(k, timeout=60):
    """Como probar(), pero con el tamano de un turno de verdad.

    Es la unica prueba que ve el 429 sin detalles, que es el que de verdad tumba
    a Jarvis: con 3 tokens ese limite no salta nunca."""
    relleno = "hola " * (TOKENS_TURNO_REAL // 5)
    req = urllib.request.Request(
        "https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent?key=%s"
        % (MODELO, k),
        data=json.dumps({"contents": [{"parts": [{"text": relleno}]}],
                         "generationConfig": {"maxOutputTokens": 5}}).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        t = time.time()
        urllib.request.urlopen(req, timeout=timeout).read()
        return True, "%.1fs" % (time.time() - t)
    except urllib.error.HTTPError as e:
        return False, "HTTP %d" % e.code
    except Exception as e:
        return False, type(e).__name__


def cmd_estado():
    d = cargar()
    ks = d["keys"]
    activa = ""
    try:
        activa = json.load(open(ESTADO)).get("clave", "")
    except Exception:
        pass
    print("pool: %d claves (%d distintas)" % (len(ks), len(set(ks))))
    vivas = utiles = 0
    porcuenta = {}
    for i, k in enumerate(ks):
        est, det = probar(k)
        cta, pro = etiqueta(d, k)
        vivas += est == "viva"
        bien = est in BUENOS
        utiles += bien
        c = porcuenta.setdefault(cta, [0, 0])
        c[0] += 1
        c[1] += bien
        marca = " <-- en uso" if k == activa else ""
        print("  %2d ...%s  %-11s %-22s %s%s" % (i, k[-6:], est, cta, det[:60], marca))
    print("resumen: %d vivas ahora mismo, %d utiles (las de 'tope minuto' vuelven solas) de %d"
          % (vivas, utiles, len(ks)))
    print("por cuenta:")
    for cta in sorted(porcuenta):
        n, u = porcuenta[cta]
        print("  %-28s %d claves, %d utiles" % (cta, n, u))

    # Lo que de verdad importa: si aceptan una peticion del tamano de un turno.
    muestra = [k for k in ks if k][:MUESTRA_REAL]
    aceptan = 0
    print("prueba con el tamano de un turno real (~%d tokens), %d claves de muestra:"
          % (TOKENS_TURNO_REAL, len(muestra)))
    for k in muestra:
        ok, det = probar_turno_real(k)
        aceptan += ok
        print("  ...%s  %s %s" % (k[-6:], "acepta" if ok else "RECHAZA", det))
        time.sleep(2)   # sin prisa: la idea es medir, no saturar
    print("turno real: %d de %d aceptan" % (aceptan, len(muestra)))
    return 0 if utiles else 1


def cmd_cuentas():
    """Recuento sin gastar NI UNA peticion: solo el pool y lo que dejo el proxy."""
    d = cargar()
    porcuenta = {}
    for k in d["keys"]:
        cta, pro = etiqueta(d, k)
        c = porcuenta.setdefault(cta, {"claves": 0, "proyectos": set()})
        c["claves"] += 1
        c["proyectos"].add(pro)
    print("pool: %d claves, %d cuentas" % (len(d["keys"]), len(porcuenta)))
    for cta in sorted(porcuenta):
        c = porcuenta[cta]
        print("  %-28s %2d claves  %2d proyectos" % (cta, c["claves"], len(c["proyectos"])))
    try:
        b = json.load(open(BANQUILLO))
        print("banquillo (segun el proxy, %s): %d apartadas, %d agotadas de verdad"
              % (b.get("actualizado"), b.get("en_banquillo", 0), b.get("agotadas_de_verdad", 0)))
    except Exception:
        print("banquillo: sin datos del proxy todavia")
    return 0


def cmd_anadir(k, cuenta="?", proyecto="?"):
    k = k.strip()
    if not k.startswith("AIza") or len(k) < 30:
        print("eso no parece una clave de AI Studio (empiezan por AIza)", file=sys.stderr)
        return 2
    d = cargar()
    if k in d["keys"]:
        d["meta"].setdefault(k, {})
        if cuenta != "?":
            d["meta"][k] = {"cuenta": cuenta, "proyecto": proyecto}
            guardar(d)
        print("ya estaba en el pool (indice %d)" % d["keys"].index(k))
        return 0
    est, det = probar(k)
    if est == "muerta":
        print("la clave NO funciona: %s" % det, file=sys.stderr)
        return 1
    d["keys"].append(k)
    d["meta"][k] = {"cuenta": cuenta, "proyecto": proyecto}
    guardar(d)
    print("anadida ...%s (%s %s) [%s / %s]. Pool: %d claves."
          % (k[-6:], est, det, cuenta, proyecto, len(d["keys"])))
    print("El proxy relee el fichero cuando cambia: no hay que reiniciar nada.")
    if est in ("cuota dia", "sin saldo"):
        print("AVISO: entra sin cuota. Si es de un proyecto/cuenta ya usados, no suma nada.")
    return 0


def cmd_quitar(suf):
    d = cargar()
    quedan = [k for k in d["keys"] if not k.endswith(suf)]
    if len(quedan) == len(d["keys"]):
        print("ninguna clave acaba en %s" % suf, file=sys.stderr)
        return 1
    if not quedan:
        print("no quito la ultima clave: Jarvis se quedaria sin cerebro", file=sys.stderr)
        return 1
    for k in d["keys"]:
        if k.endswith(suf):
            d["meta"].pop(k, None)
    d["keys"] = quedan
    d["currentIndex"] = 0
    guardar(d)
    print("quitada. Pool: %d claves." % len(quedan))
    return 0


def cmd_etiquetar(suf, cuenta, proyecto):
    d = cargar()
    n = 0
    for k in d["keys"]:
        if k.endswith(suf):
            d["meta"][k] = {"cuenta": cuenta, "proyecto": proyecto}
            n += 1
    if not n:
        print("ninguna clave acaba en %s" % suf, file=sys.stderr)
        return 1
    guardar(d)
    print("etiquetadas %d claves como %s / %s" % (n, cuenta, proyecto))
    return 0


if __name__ == "__main__":
    a = sys.argv[1:]
    if not a or a[0] in ("-h", "--help", "ayuda"):
        print(__doc__)
        sys.exit(0)
    if a[0] == "estado":
        sys.exit(cmd_estado())
    if a[0] in ("cuentas", "resumen"):
        sys.exit(cmd_cuentas())
    if a[0] in ("anadir", "add") and len(a) > 1:
        sys.exit(cmd_anadir(a[1], a[2] if len(a) > 2 else "?", a[3] if len(a) > 3 else "?"))
    if a[0] in ("quitar", "borrar") and len(a) > 1:
        sys.exit(cmd_quitar(a[1]))
    if a[0] == "etiquetar" and len(a) > 3:
        sys.exit(cmd_etiquetar(a[1], a[2], a[3]))
    print("uso: claves-gemini.sh estado | cuentas | anadir <clave> [cuenta] [proyecto] "
          "| quitar <6 ultimos> | etiquetar <6 ultimos> <cuenta> <proyecto>", file=sys.stderr)
    sys.exit(2)
