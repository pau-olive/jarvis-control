#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Vigia de turnos: que ningun mensaje de Pau se quede sin respuesta.

NACE EL 10/09/2026. Pau: *"no me contesta, tiene 3 en cola"*. Tres mensajes
suyos seguidos se quedaron sin una sola respuesta y **nadie se entero**: ni el
chat, ni un aviso, ni una linea en ningun log que dijera "esto se ha perdido".
Lo que habia pasado:

  - los dos primeros murieron con el pool de Gemini en 429 continuo (Google
    ademas devolvia 503 "high demand"): la cadena de modelos se comia 2-3
    minutos por modelo esperando cupo y, cuando llegaba al respaldo -Opus, que
    contesta en 4 s-, el puente ya habia cortado el turno a los 180 s;
  - el tercero lo mato un reinicio del puente hecho a mano con el turno vivo.

Los tres casos se ven IGUAL desde fuera: silencio. Este vigia es el que mira.

REHECHO EL 14/09/2026. A las 14:04 Pau pidio "busca un master de cloud e IA
y arregla mi CV", el turno murio por timeout del modelo y el vigia lo
"recupero" contestando "Sigo con lo anterior, Señor. Deme un momento y
repitamelo" DIEZ veces seguidas, cada 3 minutos, hasta rendirse a la media
hora. Tres fallos juntos:
  - el puente tenia el cerrojo de `main` cogido para siempre (el CLI muerto
    dejaba un hijo huerfano con la tuberia abierta) y a cualquier /ask le
    contestaba esa frase enlatada; `/health` no lo enseñaba;
  - el vigia daba esa frase por BUENA ("recuperado") y ademas borraba su marca,
    asi que el contador de intentos volvia a 0 en cada pasada: bucle;
  - y aunque hubiera ido bien, la respuesta se quedaba en la sesion: a Pau, que
    escribe por Telegram, no le llegaba nada.

Que hace ahora, cada dos minutos:
  1. mira la conversacion `main` (la misma que Telegram, la voz y el chat);
  2. si el ULTIMO mensaje es de Pau, no hay respuesta con texto detras y la
     sesion lleva UMBRAL sin moverse (ni herramientas ni nada), el turno se ha
     muerto;
  3. si el puente tiene esa sesion ocupada (turno vivo o en cola), ESPERA;
  4. si no, avisa corto ("se me corto, lo retomo ahora") y vuelve a lanzar el
     mensaje ORIGINAL, tal cual, en la misma sesion; la respuesta se le manda
     a Pau por sus canales (avisar.sh mandar-ya);
  5. cada mensaje se apunta por su hora: sus intentos no se reinician nunca;
  6. agotados los intentos, le dice a Pau QUE no ha podido hacer y POR QUE (el
     error real de la sesion o del gateway). Nunca "repitamelo".

Uso:
  turno-vigia.py            una pasada (lo que hace el timer)
  turno-vigia.py --estado   que ve ahora mismo, sin tocar nada
  turno-vigia.py --probar   dice lo que haria, sin reenviar ni avisar

Para probar sin molestar a Pau: JARVIS_VIGIA_SESION=<sesion de prueba>
JARVIS_VIGIA_ESTADO=<fichero aparte> JARVIS_VIGIA_ENTREGA=log (lo que se le
diria a Pau solo se escribe en el log).
"""
import datetime
import glob
import html
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

BASE = os.environ.get("JC_HOME", os.path.expanduser("~/jarvis-control"))
SESIONES = os.path.join(os.environ.get("JC_HOME", os.path.expanduser("~/jarvis-control")), "state/sesiones-legado/main")  # OpenClaw 9.x: espejo de SQLite
# La conversacion que se vigila. Se puede cambiar por entorno para PROBAR el
# vigia entero contra una sesion de usar y tirar, sin tocar el hilo de Pau.
SESION = os.environ.get("JARVIS_VIGIA_SESION", "main")
CLAVE_SESION = os.environ.get("JARVIS_VIGIA_CLAVE", f"agent:main:{SESION}")
PUENTE = os.environ.get("JARVIS_PUENTE", "http://127.0.0.1:18830")
ESTADO = os.environ.get("JARVIS_VIGIA_ESTADO", f"{BASE}/state/turno-vigia.json")
LOG = os.environ.get("JARVIS_VIGIA_LOG", f"{BASE}/logs/turno-vigia.log")
# "avisar" (lo normal) o "log" (pruebas: no sale nada hacia Pau).
ENTREGA = os.environ.get("JARVIS_VIGIA_ENTREGA", "avisar")

# Cuanto tiene que llevar la sesion QUIETA (sin una sola linea nueva, ni de
# herramientas) para dar el turno por muerto. Un turno largo escribe cada pocos
# segundos; 4 minutos sin escribir nada es que se ha muerto por el camino.
UMBRAL = float(os.environ.get("JARVIS_VIGIA_UMBRAL", "240"))
# Mas viejo que esto no se reintenta: Pau ya no esta delante y una respuesta a
# destiempo confunde mas que ayuda. Solo se avisa.
CADUCIDAD = float(os.environ.get("JARVIS_VIGIA_CADUCIDAD", "1800"))
# Y MAS VIEJO QUE ESTO, NI AVISO (11/09/2026). El 11/09 a las 19:14 Jarvis le
# solto a Pau por Telegram, en tono urgente: "su mensaje de hace 1928 minutos se
# quedo sin respuesta". Era una prueba del dia anterior que el propio Pau habia
# parado. Un aviso asi no informa de nada y es justo el "mensaje basura" del que
# se quejo. Pasado este plazo se apunta en el log y se calla.
OLVIDO = float(os.environ.get("JARVIS_VIGIA_OLVIDO", "7200"))
INTENTOS_MAX = int(os.environ.get("JARVIS_VIGIA_INTENTOS", "2"))
ESPERA_ASK = float(os.environ.get("JARVIS_VIGIA_ESPERA", "300"))

# Si la respuesta es una de estas, el turno NO ha salido bien: son las frases
# con las que el puente traduce un fallo (ERRORES_HUMANOS y _ask_sin_cola en
# bridge.py) y lo que contesta el propio chat cuando no ha podido ni preguntar.
FRASES_DE_FALLO = (
    "no he podido responder",
    "no he podido pensar",
    "no lo he podido hacer",
    "he tardado demasiado",
    "he tardado más de",
    "se ha cortado",
    "algo ha fallado",
    "ha fallado algo",
    "el servicio está saturado",
    "no llegó a empezar",
    "sin respuesta",
    "request was aborted",
    "no he entendido qué quiere",
    "repítamelo", "repitamelo", "dígamelo otra vez",
)
# Estas NO son fallo: la sesion sigue ocupada con otro turno. Se espera sin
# gastar intento.
FRASES_OCUPADO = (
    "sigo con lo anterior",
    "estaba ocupado con lo anterior",
    "se me ha cruzado otra tarea",
    "ya estoy con eso",
)


def anotar(msg):
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    linea = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}\n"
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(linea)
    print(msg, flush=True)


def token():
    try:
        return open(f"{BASE}/state/voice-token").read().strip()
    except OSError:
        return ""


def leer_estado():
    try:
        d = json.load(open(ESTADO))
    except Exception:
        d = {}
    if not isinstance(d.get("mensajes"), dict):
        # Formato viejo (una sola marca): se conserva lo que ya estaba avisado
        # para no volver a avisar de lo mismo al cambiar de version.
        viejo = {k: d.pop(k) for k in ("ts", "intentos", "avisado", "cuando") if k in d}
        d["mensajes"] = {}
        if viejo.get("ts"):
            d["mensajes"][viejo["ts"]] = {"intentos": viejo.get("intentos", 0),
                                          "avisado": bool(viejo.get("avisado"))}
    return d


def guardar_estado(d):
    # Se olvidan los mensajes de hace mas de dos dias: ya no pintan nada.
    corte = time.time() - 2 * 86400
    d["mensajes"] = {k: v for k, v in d.get("mensajes", {}).items()
                     if ts_a_epoch(k) > corte}
    tmp = ESTADO + ".tmp"
    os.makedirs(os.path.dirname(ESTADO), exist_ok=True)
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    os.replace(tmp, ESTADO)   # atomico: nadie lee medio fichero


def fichero_de_sesion():
    """El .jsonl de la conversacion. Igual que en el hub: la fuente de verdad es
    sessions.json, NO el fichero mas reciente (en esa carpeta caen tambien los
    subagentes y los cron)."""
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
    if SESION != "main":
        return None               # en pruebas nunca se cae al hilo de Pau
    ficheros = [f for f in glob.glob(f"{SESIONES}/*.jsonl")
                if not f.endswith(".trajectory.jsonl")]
    return max(ficheros, key=os.path.getmtime) if ficheros else None


def ts_a_epoch(ts):
    """'2026-09-10T08:21:50.381Z' -> segundos."""
    if not ts:
        return 0.0
    try:
        return datetime.datetime.fromisoformat(
            ts.replace("Z", "+00:00")).timestamp()
    except Exception:
        return 0.0


def leer_sesion():
    """(mensajes, epoch de la ultima linea escrita, errores[(epoch, texto)])."""
    f = fichero_de_sesion()
    if not f:
        return [], 0.0, []
    msgs, errores, actividad = [], [], 0.0
    try:
        for l in open(f, encoding="utf-8", errors="replace"):
            try:
                d = json.loads(l)
            except Exception:
                continue
            ep = ts_a_epoch(d.get("timestamp", ""))
            actividad = max(actividad, ep)
            if d.get("type") == "custom" and "error" in (d.get("customType") or ""):
                err = (d.get("data") or {}).get("error")
                if err:
                    errores.append((ep, str(err)))
                continue
            if d.get("type") != "message":
                continue
            m = d.get("message", {})
            r = m.get("role")
            if r not in ("user", "assistant"):
                continue
            if r == "assistant" and m.get("errorMessage"):
                errores.append((ep, str(m["errorMessage"])))
            c = m.get("content")
            txt = ""
            if isinstance(c, str):
                txt = c
            elif isinstance(c, list):
                for x in c:
                    if isinstance(x, dict) and x.get("type") == "text":
                        txt += x.get("text", "")
            txt = txt.strip()
            if not txt or txt.startswith("<") or txt.startswith("[system"):
                continue
            if txt.startswith("[assistant turn failed") or txt.startswith("[no content"):
                continue
            msgs.append({"role": r, "text": txt, "ts": d.get("timestamp", ""),
                         "epoch": ep})
    except OSError:
        return [], 0.0, []
    return msgs, actividad, errores


def mensaje_original(msgs):
    """El ultimo mensaje de Pau sin respuesta... y si esta repetido al final
    (porque ya se reintento, o porque el lo mando dos veces), el PRIMERO de la
    racha: es el que cuenta para los intentos y la antiguedad."""
    i = len(msgs) - 1
    while i > 0 and msgs[i - 1]["role"] == "user" and msgs[i - 1]["text"] == msgs[i]["text"]:
        i -= 1
    return msgs[i]


def lo_paro_pau(texto):
    """¿Ese mensaje se quedo sin respuesta porque Pau le dio al STOP? El puente
    deja la marca al parar (`parar_sesion` en bridge.py); vale una hora."""
    try:
        d = json.load(open(f"{BASE}/state/turno-parado.json"))
    except Exception:
        return False
    if time.time() - d.get("ts", 0) > 3600:
        return False
    marcado = (d.get("texto") or "").strip()
    return bool(marcado) and marcado in (texto or "").strip()


def puente_ocupado():
    """(ocupado, vivo). Ocupado = hay un turno de ESTA sesion en marcha o en
    cola en el puente (`sesiones_ocupadas` = cerrojo cogido). Reenviar ahora lo
    duplicaria."""
    try:
        req = urllib.request.Request(PUENTE + "/health")
        with urllib.request.urlopen(req, timeout=8) as r:
            d = json.load(r)
    except Exception as e:
        anotar(f"el puente no contesta al /health: {type(e).__name__}: {e}")
        return False, False
    curso = [x.get("sesion") for x in (d.get("en_curso") or [])]
    return (SESION in curso or SESION in (d.get("sesiones_ocupadas") or [])), True


def sin_etiqueta_equipo(texto):
    """El puente antepone '[Le hablo desde: X] ' para que el agente sepa la
    maquina. Al reenviar se quita y se pasa X por cabecera: el puente la vuelve a
    poner igual y el texto queda IDENTICO al original (el hub lo colapsa)."""
    t = texto or ""
    if t.startswith("[Le hablo desde:"):
        cierre = t.find("]")
        if cierre > 0:
            return t[cierre + 1:].strip(), t[len("[Le hablo desde:"):cierre].strip()
    return t, ""


def reenviar(texto, equipo):
    """Vuelve a pasarle el mensaje al agente. Devuelve (estado, respuesta) con
    estado 'ok' | 'ocupado' | 'fallo'."""
    cuerpo = json.dumps({"text": texto, "session": SESION,
                         "no_encolar": True}).encode()
    cab = {"X-Jarvis-Token": token(), "Content-Type": "application/json"}
    if equipo:
        cab["X-Jarvis-Equipo"] = equipo
    req = urllib.request.Request(PUENTE + "/ask", data=cuerpo, headers=cab)
    try:
        with urllib.request.urlopen(req, timeout=ESPERA_ASK) as r:
            resp = (json.load(r).get("reply") or "").strip()
    except Exception as e:
        return "fallo", f"el puente no devolvio respuesta ({type(e).__name__}: {e})"
    bajo = resp.lower()
    if any(f in bajo for f in FRASES_OCUPADO):
        return "ocupado", resp
    if not resp or any(f in bajo for f in FRASES_DE_FALLO):
        return "fallo", resp or "(respuesta vacia)"
    return "ok", resp


def error_real(desde, errores, extra=""):
    """El motivo tecnico de verdad: lo que dejo apuntado la sesion despues del
    mensaje y, si no hay nada, lo que dijo el gateway para esa sesion."""
    vistos = []
    for ep, e in errores:
        if ep >= desde - 1 and e not in vistos:
            vistos.append(e)
    if not vistos:
        try:
            p = subprocess.run(
                ["journalctl", "--user", "-u", "openclaw-gateway", "--no-pager",
                 "-o", "cat", "--since", f"@{int(desde)}"],
                capture_output=True, text=True, timeout=20)
            for ln in p.stdout.splitlines():
                if f"lane=session:{CLAVE_SESION} " in ln and "error=" in ln:
                    e = ln.split("error=", 1)[1].strip().strip('"')
                    if e not in vistos:
                        vistos.append(e)
        except Exception:
            pass
    for e in (extra or "").split("; "):
        e = e.strip()
        if "se ha cortado sin terminar" in e:
            e = "el turno pasó del tope del puente sin terminar"
        elif ", Señor" in e:
            continue              # frase para Pau, no un motivo tecnico
        if e and e not in vistos:
            vistos.append(e)
    return "; ".join(vistos[-3:])[:400] or "sin error apuntado"


def decir_a_pau(texto, tipo="mandar-ya", clave=""):
    """Todo lo que el vigia le cuenta a Pau sale por aqui (Telegram + bolita +
    movil, via avisar.sh). En pruebas (ENTREGA=log) solo se apunta."""
    if ENTREGA == "log":
        anotar(f"[PRUEBA, no enviado a Pau] ({tipo}) {texto[:300]!r}")
        return True
    if tipo == "mandar-ya":
        orden = [f"{BASE}/bin/avisar.sh", "mandar-ya", html.escape(texto[:3500]), "normal"]
    else:
        orden = [f"{BASE}/bin/avisar.sh", tipo, html.escape(texto[:3500]),
                 "--clave", clave or "turno-perdido"]
    try:
        p = subprocess.run(orden, capture_output=True, text=True, timeout=60)
        if p.returncode != 0:
            anotar(f"avisar.sh fallo ({p.returncode}): {(p.stderr or p.stdout)[:200]}")
        return p.returncode == 0
    except Exception as e:
        anotar(f"no pude avisar a Pau: {type(e).__name__}: {e}")
        return False


def una_pasada(probar=False):
    msgs, actividad, errores = leer_sesion()
    if not msgs:
        anotar("no hay conversacion que mirar")
        return 0
    est = leer_estado()
    ult = msgs[-1]
    if ult["role"] != "user":
        # Lo normal: el ultimo es la respuesta de Jarvis. Lo que estuviera
        # pendiente de antes queda resuelto.
        cambio = False
        for k, v in est["mensajes"].items():
            if not v.get("resuelto") and ts_a_epoch(k) <= ult["epoch"]:
                v["resuelto"] = True
                cambio = True
        if cambio and not probar:
            est["ultimo_ok"] = time.strftime("%F %T")
            guardar_estado(est)
        return 0

    orig = mensaje_original(msgs)
    texto, equipo = sin_etiqueta_equipo(orig["text"])
    quieta = time.time() - (actividad or orig["epoch"] or time.time())
    if quieta < UMBRAL:
        return 0                      # la sesion se mueve: el turno esta vivo

    edad = time.time() - (orig["epoch"] or time.time())
    ent = est["mensajes"].setdefault(orig["ts"], {"texto": texto[:200], "intentos": 0})
    if ent.get("resuelto") or ent.get("avisado"):
        return 0                      # ya se hizo lo que habia que hacer con este

    if lo_paro_pau(texto):
        anotar(f"sin respuesta, pero lo paro el mismo: no lo reenvio. {texto[:70]!r}")
        if not probar:
            ent["avisado"] = True
            guardar_estado(est)
        return 0

    if edad > OLVIDO:
        anotar(f"mensaje sin respuesta pero de hace {edad / 3600:.0f} h: "
               f"demasiado viejo hasta para avisar, lo dejo estar. {texto[:80]!r}")
        if not probar:
            ent["avisado"] = True
            guardar_estado(est)
        return 0

    if edad > CADUCIDAD and ent.get("intentos", 0) < INTENTOS_MAX:
        motivo = error_real(orig["epoch"], errores, ent.get("ultimo_error", ""))
        anotar(f"sin respuesta y ya viejo ({edad / 60:.0f} min): solo aviso. "
               f"{texto[:80]!r} | {motivo}")
        if not probar:
            decir_a_pau(f"Señor, no he hecho lo que me pidió hace {edad / 60:.0f} "
                        f"minutos («{texto[:160]}»): el turno se cortó y ya es "
                        f"tarde para retomarlo solo. Motivo: {motivo}.",
                        "caida", "turno-perdido")
            ent["avisado"] = True
            guardar_estado(est)
        return 1

    ocupado, vivo = puente_ocupado()
    if ocupado:
        anotar(f"sesion {SESION} ocupada en el puente (turno en marcha o en cola): espero")
        return 0
    if not vivo:
        if not probar:
            decir_a_pau("Señor, el puente de voz no responde: el chat de la bolita "
                        "no puede hablar conmigo.", "caida", "puente-caido")
        return 1

    intentos = ent.get("intentos", 0)
    if intentos >= INTENTOS_MAX:
        motivo = error_real(orig["epoch"], errores, ent.get("ultimo_error", ""))
        anotar(f"agotados {intentos} intentos: aviso a Pau. {texto[:80]!r} | {motivo}")
        if not probar:
            decir_a_pau(f"Señor, no he podido hacer lo que me pidió («{texto[:160]}»). "
                        + ("Lo he retomado una vez y se ha vuelto a cortar. " if intentos == 1
                           else f"Lo he retomado {intentos} veces y se ha cortado todas. ") +
                        f"Motivo: {motivo}.", "caida", "turno-perdido")
            ent["avisado"] = True
            guardar_estado(est)
        return 1

    anotar(f"turno perdido (sesion quieta {quieta:.0f}s, mensaje de hace {edad:.0f}s), "
           f"intento {intentos + 1}/{INTENTOS_MAX}: {texto[:90]!r}")
    if probar:
        return 1
    # Se apunta ANTES de lanzar: si el reintento se cuelga o mata al vigia,
    # la proxima pasada ya lo cuenta y no hay bucle.
    ent["intentos"] = intentos + 1
    ent["cuando"] = time.strftime("%F %T")
    guardar_estado(est)
    decir_a_pau(f"Se me cortó lo que me pidió («{texto[:90]}»). Lo retomo ahora, Señor.")
    t0 = time.time()
    estado, resp = reenviar(texto, equipo)
    est = leer_estado()
    ent = est["mensajes"].setdefault(orig["ts"], ent)
    if estado == "ok":
        # Que el puente devuelva texto no basta: tiene que haber quedado una
        # respuesta DE VERDAD en la sesion ("Request was aborted" tambien es texto).
        tras, _, _ = leer_sesion()
        if not tras or tras[-1]["role"] != "assistant" or tras[-1]["epoch"] < t0 - 1:
            estado = "fallo"
            resp = f"el agente no dejo respuesta en la sesion (el puente dijo: {resp[:150]})"
    if estado == "ok":
        anotar(f"recuperado en {time.time() - t0:.0f}s: {resp[:160]!r}")
        ent["resuelto"] = True
        est["recuperados"] = est.get("recuperados", 0) + 1
        est["ultimo_ok"] = time.strftime("%F %T")
        guardar_estado(est)
        decir_a_pau(resp)
        return 0
    if estado == "ocupado":
        anotar(f"la sesion estaba ocupada, no cuenta como intento: {resp[:120]!r}")
        ent["intentos"] = intentos
        guardar_estado(est)
        return 0
    _, _, errores = leer_sesion()
    ent["ultimo_error"] = error_real(t0, errores, resp[:200])
    guardar_estado(est)
    anotar(f"el reintento tampoco ha salido: {ent['ultimo_error'][:200]!r}")
    return 1


def estado():
    msgs, actividad, _ = leer_sesion()
    ocupado, vivo = puente_ocupado()
    print(json.dumps({
        "sesion": SESION, "puente_vivo": vivo, "sesion_ocupada_en_puente": ocupado,
        "sesion_quieta_s": round(time.time() - actividad) if actividad else None,
        "marcas": leer_estado(),
        "ultimos": [{"role": m["role"], "hace_s": round(time.time() - m["epoch"]),
                     "text": m["text"][:70]} for m in msgs[-4:]],
    }, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    if "--estado" in sys.argv:
        estado()
    else:
        una_pasada(probar="--probar" in sys.argv)
        sys.exit(0)
