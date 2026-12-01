#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""MODO SOMBRA del router de peticiones: clasifica y APUNTA, no desvia nada.

QUE ES
  `bin/router-peticion.py` decide a que modelo deberia ir cada mensaje. Esta
  medido contra un banco de 66 frases (0,97 de acierto, 22-24 ms) pero NO esta
  enchufado a ningun camino de texto. Enchufarlo "a lo bruto" significa cambiar
  el destino de mensajes reales de Pau sin saber que pasa de verdad.

  Esto es el paso intermedio: en CADA mensaje real se le pregunta al router que
  habria hecho, se apunta en un diario, y el mensaje sigue EXACTAMENTE por donde
  iba. Riesgo cero, datos reales.

GARANTIAS (esto es lo importante, no el diario)
  1. No devuelve nada que nadie use para decidir. `observa()` es void.
  2. Corre en un hilo aparte (daemon): el turno de Pau no espera ni 1 ms.
  3. Todo va envuelto en try/except. Si el router revienta, se apunta el fallo
     y ya esta; el puente ni se entera.
  4. Si Ollama no contesta (el PC de Pau apagado -> no hay qwen3:4b al otro lado
     del tunel 11434) el router ya devuelve `normal` solo, que es lo de hoy.
     Aqui ademas se baja el tope a SOMBRA_TIMEOUT para no tener hilos colgados.
  5. Tope de hilos en vuelo: si se acumulan, se tiran los nuevos. Un diario no
     vale una fuga de hilos.

EL DIARIO  logs/router-sombra.jsonl
  Una linea por mensaje, con lo que el router DECIDIO. Lo que de verdad paso
  (que modelo atendio, cuantas vueltas, cuantos tokens) no se sabe todavia en
  ese instante: se rellena despues con `--cerrar`, cruzando con los ficheros de
  sesion de OpenClaw, que es donde consta el modelo real de cada llamada.

USO
  router-sombra.py --cerrar     cruza el diario con lo que paso de verdad
  router-sombra.py --informe    el veredicto con numeros
  router-sombra.py --probar "sube el volumen"   apunta una linea a mano

DESDE EL PUENTE (voice/bridge.py)
  import router_sombra ... ; router_sombra.observa(texto, sesion, via="ask")
  Una linea, sin valor de retorno, imposible de meter en el camino de decision.
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time

BASE = os.environ.get("JC_HOME", os.path.expanduser("~/jarvis-control"))
DIARIO = os.environ.get("SOMBRA_DIARIO", f"{BASE}/logs/router-sombra.jsonl")
CERRADO = os.environ.get("SOMBRA_CERRADO", f"{BASE}/logs/router-sombra-cerrado.jsonl")
SESIONES = os.path.join(os.environ.get("JC_HOME", os.path.expanduser("~/jarvis-control")), "state/sesiones-legado/main")  # OpenClaw 9.x: espejo de SQLite
# Tope propio, mas corto que el del router (6 s): en sombra no interesa esperar.
TIMEOUT = float(os.environ.get("SOMBRA_TIMEOUT", "4"))
MAX_HILOS = int(os.environ.get("SOMBRA_MAX_HILOS", "4"))
ACTIVO = os.environ.get("SOMBRA_ACTIVO", "1") not in ("0", "no", "false")

_ESCRIBE = threading.Lock()
_EN_VUELO = threading.Semaphore(MAX_HILOS)
_ROUTER = None
_ROUTER_LOCK = threading.Lock()


def _router():
    """Carga router-peticion.py una sola vez, en el proceso. Sin subprocesos:
    arrancar un python por mensaje costaria mas que la decision entera."""
    global _ROUTER
    with _ROUTER_LOCK:
        if _ROUTER is None:
            import importlib.util
            ruta = f"{BASE}/bin/router-peticion.py"
            spec = importlib.util.spec_from_file_location("router_peticion", ruta)
            m = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(m)
            m.TIMEOUT = TIMEOUT
            _ROUTER = m
    return _ROUTER


def _apunta(d: dict):
    try:
        os.makedirs(os.path.dirname(DIARIO), exist_ok=True)
        linea = json.dumps(d, ensure_ascii=False)
        with _ESCRIBE:
            with open(DIARIO, "a", encoding="utf-8") as f:
                f.write(linea + "\n")
    except Exception:
        pass          # un diario nunca puede tumbar nada


def _trabaja(texto: str, sesion: str, via: str, t_entrada: float, extra: dict):
    try:
        try:
            # SIN `sesion`: se quiere la clase CRUDA, sin pegajosidad, porque la
            # pegajosidad guarda estado en disco y eso ya seria tocar el mundo.
            r = _router().enruta(texto)
            fallo = None
        except Exception as e:
            r = {"clase": "normal", "clase_bruta": "normal", "confianza": 0.0,
                 "motivo": "sombra: el router fallo", "comando": None,
                 "modelo": None, "ms": 0.0}
            fallo = f"{type(e).__name__}: {e}"[:200]
        _apunta({
            "t": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(t_entrada)) + "Z",
            "ts": round(t_entrada, 3),
            "via": via,
            "sesion": sesion,
            "texto": (texto or "")[:600],
            "clase": r.get("clase"),
            "clase_bruta": r.get("clase_bruta"),
            "confianza": r.get("confianza"),
            "motivo": r.get("motivo"),
            "comando": r.get("comando"),
            "modelo_router": r.get("modelo"),
            "ms": r.get("ms"),
            "fallo": fallo,
            **(extra or {}),
        })
    except Exception:
        pass
    finally:
        _EN_VUELO.release()


def observa(texto: str, sesion: str = "?", via: str = "?", **extra) -> None:
    """Apunta que habria hecho el router con este mensaje. NO devuelve nada,
    NO bloquea, NO cambia el destino. Llamar y olvidarse."""
    if not ACTIVO:
        return
    try:
        texto = (texto or "").strip()
        if not texto:
            return
        if not _EN_VUELO.acquire(blocking=False):
            _apunta({"t": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                     "via": via, "sesion": sesion, "texto": texto[:200],
                     "fallo": "sombra saturada: hilo descartado"})
            return
        threading.Thread(target=_trabaja, daemon=True,
                         args=(texto, sesion, via, time.time(), extra)).start()
    except Exception:
        pass


# ---------------------------------------------------------------- cerrar
def _turnos_reales(desde_ts: float):
    """Turnos de usuario de las sesiones de OpenClaw, con lo que costaron DE
    VERDAD: que modelo los atendio, cuantas vueltas de LLM y cuantos tokens.

    La fuente es el .jsonl de sesion (no el .trajectory.jsonl: ese repite el
    historial entero en cada evento y contarlo da cifras infladas x17)."""
    import glob
    vistos, turnos = set(), []
    for p in sorted(glob.glob(os.path.join(SESIONES, "*.jsonl"))):
        if "trajectory" in os.path.basename(p):
            continue
        try:
            if os.path.getmtime(p) < desde_ts - 3600:
                continue
        except OSError:
            continue
        cur = None
        try:
            f = open(p, errors="replace")
        except OSError:
            continue
        with f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    o = json.loads(line)
                except Exception:
                    continue
                if o.get("type") != "message":
                    continue
                m = o.get("message") or {}
                rol = m.get("role")
                clave = (o.get("id"), m.get("timestamp"), rol)
                if clave in vistos:
                    continue
                vistos.add(clave)
                if rol == "user":
                    c = m.get("content")
                    txt = (" ".join(x.get("text", "") for x in c
                                    if isinstance(x, dict) and x.get("type") == "text")
                           if isinstance(c, list) else (c if isinstance(c, str) else ""))
                    ts = m.get("timestamp") or 0
                    if isinstance(ts, str):
                        ts = 0
                    cur = {"ts": (ts / 1000 if ts > 1e11 else ts), "texto": txt,
                           "llm": 0, "tok": 0, "inp": 0, "cr": 0, "out": 0,
                           "modelos": [], "tools": []}
                    turnos.append(cur)
                elif rol == "assistant" and cur is not None:
                    u = m.get("usage") or {}
                    tt = u.get("totalTokens") or 0
                    if tt:
                        cur["llm"] += 1
                        cur["tok"] += tt
                        cur["inp"] += u.get("input", 0)
                        cur["cr"] += u.get("cacheRead", 0)
                        cur["out"] += u.get("output", 0)
                        mm = f"{m.get('provider')}/{m.get('model')}"
                        if mm not in cur["modelos"]:
                            cur["modelos"].append(mm)
                    c = m.get("content")
                    if isinstance(c, list):
                        for x in c:
                            if isinstance(x, dict) and x.get("type") == "toolCall":
                                cur["tools"].append(x.get("name") or "?")
    return [t for t in turnos if t["ts"] >= desde_ts - 60]


def _norm(t):
    return " ".join((t or "").lower().split())[:120]


def cerrar():
    """Cruza el diario de sombra con lo que paso de verdad."""
    if not os.path.exists(DIARIO):
        print(f"no hay diario todavia: {DIARIO}")
        return
    filas = []
    for line in open(DIARIO, encoding="utf-8", errors="replace"):
        line = line.strip()
        if line:
            try:
                filas.append(json.loads(line))
            except Exception:
                pass
    filas = [f for f in filas if f.get("clase")]
    if not filas:
        print("el diario no tiene ninguna decision cerrable todavia")
        return
    desde = min(f.get("ts") or 0 for f in filas) - 60
    reales = _turnos_reales(desde)
    # Se casa por texto (el gateway le pone sobres al mensaje, asi que basta con
    # que el texto de Pau este DENTRO) y por cercania en el tiempo.
    usados = set()
    for f in filas:
        clave = _norm(f.get("texto"))
        mejor, dist = None, 1e9
        for i, r in enumerate(reales):
            if i in usados or not clave:
                continue
            if clave not in _norm(r["texto"]) and _norm(r["texto"])[:120] not in clave:
                continue
            d = abs((r["ts"] or 0) - (f.get("ts") or 0))
            if d < dist and d < 900:
                mejor, dist = i, d
        if mejor is not None:
            usados.add(mejor)
            r = reales[mejor]
            f["real"] = {"modelos": r["modelos"], "llm": r["llm"], "tok": r["tok"],
                         "inp": r["inp"], "cr": r["cr"], "out": r["out"],
                         "tools": r["tools"], "desfase_s": round(dist, 1)}
    with open(CERRADO, "w", encoding="utf-8") as g:
        for f in filas:
            g.write(json.dumps(f, ensure_ascii=False) + "\n")
    casados = sum(1 for f in filas if f.get("real"))
    print(f"diario: {len(filas)} decisiones   casadas con un turno real: {casados}")
    print(f"escrito en {CERRADO}")


# ---------------------------------------------------------------- informe
# Medido el 28/09/2026 sobre las 1.338 llamadas de septiembre (ver el informe):
# al CAMBIAR de modelo respecto a la llamada anterior de la misma sesion, la
# cache se pierde entera: cacheRead mediano cae de 24.387 a 260 y el input
# fresco sube de 4.799 a 22.896. Esa diferencia es lo que cuesta el cambio.
PENALIZACION_CAMBIO = 22896 - 4799


def informe():
    ruta = CERRADO if os.path.exists(CERRADO) else DIARIO
    filas = []
    for line in open(ruta, encoding="utf-8", errors="replace"):
        line = line.strip()
        if line:
            try:
                filas.append(json.loads(line))
            except Exception:
                pass
    filas = [f for f in filas if f.get("clase")]
    if not filas:
        print("sin datos")
        return
    import collections
    CL = ["directo", "trivial", "normal", "compleja"]
    c = collections.Counter(f["clase"] for f in filas)
    print(f"=== SOMBRA: {len(filas)} mensajes observados ===")
    for k in CL:
        print(f"  {k:9s} {c[k]:5d}  {c[k]/len(filas)*100:5.1f}%")
    ms = sorted(f.get("ms") or 0 for f in filas)
    print(f"  coste de decidir: mediana {ms[len(ms)//2]:.0f} ms   "
          f"p90 {ms[int(len(ms)*0.9)]:.0f} ms   max {ms[-1]:.0f} ms")
    fallos = [f for f in filas if f.get("fallo")]
    if fallos:
        print(f"  fallos del router: {len(fallos)} (cayeron a `normal`, o sea a lo de hoy)")

    con = [f for f in filas if f.get("real")]
    if not con:
        print("\n(todavia no hay turnos cruzados: ejecuta --cerrar)")
        return
    print(f"\n=== lo que costaron DE VERDAD ({len(con)} cruzados) ===")

    def fe(r):   # fresco equivalente: el cacheRead se factura al 10%
        return r["inp"] + 0.1 * r["cr"] + r["out"]

    g = collections.defaultdict(list)
    for f in con:
        g[f["clase"]].append(f)
    tot = sum(fe(f["real"]) for f in con) or 1
    print(f"{'clase':9s} {'n':>4s} {'llamadas':>9s} {'tok fresco-eq':>14s} {'% del gasto':>12s} {'con tools':>10s}")
    for k in CL:
        v = g[k]
        if not v:
            continue
        print(f"{k:9s} {len(v):4d} {sum(f['real']['llm'] for f in v):9d} "
              f"{sum(fe(f['real']) for f in v):14,.0f} "
              f"{sum(fe(f['real']) for f in v)/tot*100:11.1f}% "
              f"{sum(1 for f in v if f['real']['tools']):10d}")

    print("\n=== ERRORES A LA BAJA (lo que decide) ===")
    print("  un turno 'necesitaba el bueno' si de verdad uso herramientas o mas de una vuelta")
    for k in ("directo", "trivial"):
        v = g[k]
        if not v:
            continue
        malos = [f for f in v if f["real"]["tools"] or f["real"]["llm"] > 1]
        print(f"  {k:9s}: {len(malos)}/{len(v)} "
              f"({len(malos)/len(v)*100:.0f}%) se habrian quedado cortos")
        for f in malos[:10]:
            print(f"      [{f['real']['llm']}v {len(f['real']['tools'])}t "
                  f"{f['real']['tok']:,}tok conf {f.get('confianza')}] {f['texto'][:60]!r}")

    print("\n=== AHORRO REAL, con la cache contada ===")
    d = g["directo"]
    if d:
        print(f"  directo : {len(d)} turnos, {sum(fe(f['real']) for f in d):,.0f} tok fresco-eq "
              f"({sum(fe(f['real']) for f in d)/tot*100:.1f}% del gasto) y "
              f"{sum(f['real']['llm'] for f in d)} llamadas que DESAPARECEN.")
        print("            Sin cambio de modelo: no hay cache que perder. Ahorro limpio.")
    t = g["trivial"]
    if t:
        hoy = sum(fe(f["real"]) for f in t)
        fuera = sum(f["real"]["inp"] + f["real"]["cr"] + f["real"]["out"] for f in t)
        vuelta = len(t) * PENALIZACION_CAMBIO
        print(f"  trivial : hoy cuestan {hoy:,.0f} tok fresco-eq en el primario (cacheados).")
        print(f"            En el barato, sin cache, son {fuera:,.0f} tok (x{fuera/hoy:.2f}).")
        print(f"            Y el turno siguiente vuelve al primario SIN cache: "
              f"+{vuelta:,.0f} tok ({len(t)} x {PENALIZACION_CAMBIO:,} medido).")
        print(f"            Para empatar, el barato tiene que costar < {hoy/fuera:.2f}x el primario.")
        print(f"            En tokens totales el carril barato multiplica por "
              f"{(fuera+vuelta)/hoy:.2f} el gasto de esos turnos.")


if __name__ == "__main__":
    if "--cerrar" in sys.argv:
        cerrar()
    elif "--informe" in sys.argv:
        informe()
    elif "--probar" in sys.argv:
        i = sys.argv.index("--probar")
        txt = " ".join(sys.argv[i + 1:]) or "hola"
        observa(txt, "prueba", "manual")
        time.sleep(TIMEOUT + 1)
        print(open(DIARIO, encoding="utf-8").readlines()[-1].strip())
    else:
        print(__doc__)
