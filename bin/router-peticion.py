#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Router de peticiones de Jarvis: decide QUIEN atiende cada mensaje.

POR QUE EXISTE (25/09/2026)
  Hoy toda peticion, por tonta que sea, entra al primario (gstudio/gemini-3.7-flash)
  con ~26.000 tokens de prompt de sistema. "sube el volumen" y "arregla el proxy
  de Gemini" cuestan exactamente lo mismo. Y el primario esta devolviendo 429
  justo por eso: se gasta la cuota en lo que no la necesita.

QUE HACE
  Clasifica el mensaje en cuatro clases y devuelve a quien mandarlo:

    directo   -> ningun modelo. Lo resuelve un script de bin/ (WoL, volumen,
                 musica, captura, servidor de juegos, la hora).
    trivial   -> el modelo mas barato (gemini-3.5-flash-lite).
    normal    -> el primario de siempre.
    compleja  -> el grande / la via de tarea-gorda.sh.

EL REPARTO CON EL REFLEJO DE VOZ (acordado el 27/09/2026)
  Este router decide QUE MODELO atiende un mensaje de texto.
  `bin/reflejo-voz.py` decide QUE SCRIPT ejecuta una orden, con sus argumentos
  y sus guardas (vetos, confirmacion de lo destructivo, tope de palabras).
  Aqui NO hay tabla de regex propia: la clase `directo` se la pregunta a el.
  Antes habia una copia peor de su tabla; se ha borrado. Lo suyo tiene la tabla
  de VETOS que hace falta y la mia no la tenia.

COMO DECIDE (medido el 25/09/2026, 66 peticiones reales en espanol)
  Dos capas, 22-24 ms en total, cero tokens de nube:
    1. La capa lexica del reflejo de voz (0 ms), que es la unica que puede
       decidir direccion: qwen3:4b contesta BAJAR a "sube el volumen" con 0,96
       de confianza, y ningun umbral para eso. Donde una palabra invierte el
       sentido, manda la regla.
    2. qwen3:4b por logprobs contra Ollama, prefill "Letra:", num_predict=1,
       think:false. Se leen los top_logprobs del unico token y se normaliza
       sobre A/B/C/D. 22 ms. Si sale `directo`, se le pide al reflejo de voz
       que diga QUE script es; si el no se hace cargo, sube a `normal`.
    Las otras tres clases no tienen direccionalidad: equivocarse cuesta dinero
    o espera, nunca una accion al reves. Por eso aqui no hace falta tabla de
    vetos, y si en el reflejo de voz.

  Lo que NO funciono (medido el mismo dia, mismas 41 peticiones):
    checkpoint de navegador (18840) con claves propias   0.41
    el mismo con claves A/B/C/D                          0.46
    el mismo con el estado en page/url/title/text        0.34
    laya multilingue general (18841), espanol            0.39
    laya multilingue general (18841), ingles             0.39
    qwen3:4b, prompt de una linea por clase              0.73
    qwen3:4b, prompt largo en espanol                    0.80
    qwen3:4b, descompuesto en dos preguntas si/no        0.83
    reglas + qwen3:4b con 8 ejemplos                     0.98
  El reflejo de Laya esta afinado sobre trayectorias de navegador: elige
  controles de una pantalla, no clasifica intenciones. Aqui no es la herramienta.

SEGURIDAD DEL ENRUTADO
  - El error caro es enrutar HACIA ABAJO (dar una tarea gorda al modelo barato).
    En 66 peticiones hubo 1 (una compleja leida como normal) y 2 hacia arriba.
  - Si la confianza baja de UMBRAL_SUBIR, se sube un escalon. Medido: con
    confianza <0.6 el acierto cae a 0.75, con >=0.6 sube a 0.97.
  - Pegajosidad: dentro de una misma sesion la clase nunca baja del maximo
    visto en los ultimos MINUTOS_PEGAJOSO minutos. Una conversacion que ya iba
    de depurar no cae a "trivial" porque el siguiente mensaje sea "y ahora?".
  - Si Ollama no contesta, se devuelve `normal`: exactamente lo de hoy.

USO
  bin/router-peticion.py "sube el volumen"              -> JSON con la decision
  bin/router-peticion.py --sesion main "arregla esto"   -> con pegajosidad
  bin/router-peticion.py --banco                        -> vuelve a medir
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import time
import urllib.request

OLLAMA = os.environ.get("ROUTER_OLLAMA", "http://127.0.0.1:11434/api/chat")
MODELO = os.environ.get("ROUTER_MODELO", "qwen3:4b")
ESTADO = os.environ.get("ROUTER_ESTADO", os.path.join(os.environ.get("JC_HOME", os.path.expanduser("~/jarvis-control")), "state/router"))
UMBRAL_SUBIR = float(os.environ.get("ROUTER_UMBRAL", "0.6"))
# Ollama descarga el modelo a los 5 min y recargarlo cuesta ~8 s: se deja fijado.
KEEP_ALIVE = os.environ.get("ROUTER_KEEP_ALIVE", "30m")
TIMEOUT = float(os.environ.get("ROUTER_TIMEOUT", "6"))
MINUTOS_PEGAJOSO = float(os.environ.get("ROUTER_PEGAJOSO_MIN", "10"))

CLASES = ["directo", "trivial", "normal", "compleja"]
ORDEN = {c: i for i, c in enumerate(CLASES)}

# A quien va cada clase. Se toca aqui, no en openclaw.json.
DESTINO = {
    "directo":  {"modelo": None,
                 "fallbacks": []},
    "trivial":  {"modelo": "gstudio/gemini-3.5-flash-lite",
                 "fallbacks": ["gstudio/gemini-3.1-flash-lite", "gstudio/gemini-3.5-flash",
                               "gstudio/gemini-3.7-flash"]},
    "normal":   {"modelo": "gstudio/gemini-3.7-flash",
                 "fallbacks": ["gstudio/gemini-3.8-flash", "openai/gpt-5.6-luna",
                               "gstudio/gemini-3.6-flash", "gstudio/gemini-3.5-flash"]},
    "compleja": {"modelo": "claudecode/claude-opus",
                 "fallbacks": ["nvidia/nemotron-3-super-120b-a12b", "vertex/qwen3-235b-instruct",
                               "gstudio/gemini-3.7-flash"]},
}

# ------------------------------------------------- capa 1: el reflejo de voz
#
# No se duplica su tabla: se importa. Es el mismo repo y el mismo interprete,
# asi que importar cuesta ~0 ms y no se paga un proceso por mensaje. De el se
# usan SOLO las piezas de decision (normaliza, lexico, clasifica, VETOS y sus
# puertas); `ejecuta()` no se llama nunca desde aqui: este router no actua.
_VOZ = None


def voz():
    global _VOZ
    if _VOZ is None:
        import importlib.util
        ruta = os.path.join(os.path.dirname(os.path.abspath(__file__)), "reflejo-voz.py")
        spec = importlib.util.spec_from_file_location("reflejo_voz", ruta)
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        _VOZ = m
    return _VOZ


def lexico_voz(texto: str):
    """Intencion resuelta por REGLA lexica, o None. 0 ms, y es la unica capa
    que puede decidir direccion (sube/baja, enciende/apaga)."""
    try:
        v = voz()
    except Exception:
        return None
    t = v.normaliza(texto)
    if not t or len(t.split()) > 12:
        return None
    if v.ENLACES.search(t) or v.ENLACE_Y.search(t) or v.CONDICION.search(t):
        return None          # dos ordenes, o una condicion: no es un reflejo
    return v.lexico(t) or None


def script_voz(texto: str):
    """(intencion, confianza) si el reflejo de voz se hace cargo de ejecutarlo.

    Aplica SUS umbrales y SUS vetos. Devuelve None cuando el escalaria: en ese
    caso esto no es `directo`, por mucho que lo parezca.
    """
    try:
        v = voz()
    except Exception:
        return None
    t = v.normaliza(texto)
    if not t or len(t.split()) > 12:
        return None
    if v.ENLACES.search(t) or v.ENLACE_Y.search(t) or v.CONDICION.search(t):
        return None
    lex = v.lexico(t)
    if lex:
        return lex, 1.0
    try:
        r = v.clasifica(t)
    except Exception:
        return None
    if not r:
        return None
    intencion, conf, margen = r[0], r[1], r[2]
    if intencion in v.ESCALAR or conf < v.UMBRAL or margen < v.MARGEN:
        return None
    veto = v.VETOS.get(intencion)
    if veto and veto.search(t):
        return None          # el texto desmiente al modelo: no se toca nada
    return intencion, conf


# --------------------------------------------------- capa 2: qwen3:4b por logprobs
PROMPT = """Eres el enrutador del asistente de casa de Pau. Clasifica su peticion con UNA letra.

A = mandar sobre un aparato de casa: encender/apagar el PC, luces, volumen, musica,
    un servidor de juegos, una captura, la hora, el estado de una maquina.
B = se contesta de memoria en una frase, sin mirar nada: saludos, cortesia, cancelar,
    traducir una palabra, una cuenta, una fecha, una definicion, cultura general.
C = hay que consultar datos de Pau o de fuera: su correo, la web, WhatsApp, LinkedIn,
    YouTube, Plex, el estado de un servicio, o escribirle un texto corto.
D = trabajo de varios pasos: programar, depurar, arreglar una averia, montar un cron,
    comparar opciones razonando, migrar algo.

Ejemplos:
"sube el volumen" -> A
"¿que hora es?" -> A
"gracias" -> B
"¿cuanto es el 20% de 50?" -> B
"¿en que año salio Matrix?" -> B
"resumeme el correo" -> C
"mandale un whatsapp a Ana" -> C
"arregla el proxy que da error de cuota" -> D

Peticion: {p}
Responde solo la letra."""


def _post(url, cuerpo, timeout):
    pet = urllib.request.Request(url, json.dumps(cuerpo).encode(),
                                 {"Content-Type": "application/json"})
    with urllib.request.urlopen(pet, timeout=timeout) as r:
        return json.load(r)


def letra_logprobs(prompt: str, letras, timeout=None):
    """Una sola pasada, un solo token, prefill de assistant. ~22 ms.

    Trampas medidas: sin `think:false` el modelo gasta el unico token en <think>;
    los tokens de top_logprobs vienen con espacio delante; y sin el prefill
    "Letra:" a veces empieza con un salto de linea.
    """
    cuerpo = {"model": MODELO, "stream": False, "think": False,
              "keep_alive": KEEP_ALIVE,
              "messages": [{"role": "user", "content": prompt},
                           {"role": "assistant", "content": "Letra:"}],
              "options": {"temperature": 0, "num_predict": 1},
              "logprobs": True, "top_logprobs": 20}
    r = _post(OLLAMA, cuerpo, timeout or TIMEOUT)
    tl = r.get("logprobs") or (r.get("message") or {}).get("logprobs") or []
    top = tl[0].get("top_logprobs") if isinstance(tl, list) and tl else None
    if not top:
        t = ((r.get("message") or {}).get("content") or "").strip()[:1].upper()
        return (t if t in letras else letras[0]), 0.0
    pr = {}
    for e in top:
        tok = (e.get("token") or "").strip().upper()
        if tok in letras:
            pr[tok] = pr.get(tok, 0.0) + math.exp(e["logprob"])
    if not pr:
        return letras[0], 0.0
    s = sum(pr.values()) or 1.0
    g = max(pr, key=pr.get)
    return g, pr[g] / s


# ------------------------------------------------------------- pegajosidad
def _fichero(sesion):
    os.makedirs(ESTADO, exist_ok=True)
    seguro = re.sub(r"[^A-Za-z0-9_.-]", "_", sesion)[:80]
    return os.path.join(ESTADO, f"{seguro}.json")


def _leer_pegajoso(sesion):
    try:
        d = json.load(open(_fichero(sesion)))
        if time.time() - d["t"] < MINUTOS_PEGAJOSO * 60:
            return d["clase"]
    except Exception:
        pass
    return None


def _guardar_pegajoso(sesion, clase):
    try:
        json.dump({"clase": clase, "t": time.time()}, open(_fichero(sesion), "w"))
    except Exception:
        pass


# ------------------------------------------------------------------ el router
def enruta(texto: str, sesion: str | None = None) -> dict:
    t0 = time.time()
    texto = (texto or "").strip()
    motivo, conf, comando = "", 1.0, None

    # 1. Capa lexica del reflejo de voz: 0 ms, y la unica con direccion fiable.
    lex = lexico_voz(texto)
    if lex:
        clase, motivo, comando = "directo", "reflejo-voz (lexico)", lex
    else:
        # 2. El clasificador de nivel: una sola llamada, 22 ms.
        try:
            l, conf = letra_logprobs(PROMPT.format(p=texto), list("ABCD"))
            clase = CLASES["ABCD".index(l)]
            motivo = f"{MODELO} logprobs"
        except Exception as e:
            clase, conf, motivo = "normal", 0.0, f"sin router ({type(e).__name__}): como hoy"
        # 3. Si es una orden de aparato, que el reflejo de voz diga QUE script.
        #    Si el no se hace cargo (umbral, margen, veto o fuera de catalogo),
        #    no es `directo`: sube a `normal`, que es donde estaba hoy.
        if clase == "directo":
            r = script_voz(texto)
            if r:
                comando, motivo = r[0], motivo + f" -> reflejo-voz {r[0]} ({r[1]:.2f})"
            else:
                clase = "normal"
                motivo += " -> el reflejo de voz no se hace cargo: a modelo"

    bruta = clase
    # Guarda 1: poca confianza -> un escalon arriba, nunca abajo.
    if conf < UMBRAL_SUBIR and clase != "directo" and "logprobs" in motivo:
        clase = CLASES[min(ORDEN[clase] + 1, 3)]
        motivo += f" +subido (conf {conf:.2f} < {UMBRAL_SUBIR})"
    # Guarda 2: pegajosidad de sesion.
    pegado = _leer_pegajoso(sesion) if sesion else None
    if pegado and ORDEN[pegado] > ORDEN[clase] and clase != "directo":
        clase, motivo = pegado, motivo + f" +pegajoso ({pegado} reciente)"
    if sesion:
        _guardar_pegajoso(sesion, clase)

    d = dict(DESTINO[clase])
    return {"peticion": texto[:200], "clase": clase, "clase_bruta": bruta,
            "confianza": round(conf, 3), "motivo": motivo, "comando": comando,
            "modelo": d["modelo"], "fallbacks": d["fallbacks"],
            "ms": round((time.time() - t0) * 1000, 1)}


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("peticion", nargs="*")
    ap.add_argument("--sesion", default=None, help="clave de sesion para la pegajosidad")
    ap.add_argument("--banco", action="store_true", help="vuelve a medir contra el banco")
    ap.add_argument("--precarga", action="store_true",
                    help="deja qwen3:4b fijado en la GPU (hazlo al arrancar Jarvis)")
    a = ap.parse_args()
    if a.precarga:
        t0 = time.time()
        letra_logprobs(PROMPT.format(p="hola"), list("ABCD"), timeout=180)
        print(f"{MODELO} cargado y fijado {KEEP_ALIVE} ({time.time()-t0:.1f}s)")
    elif a.banco:
        base = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "triaje")
        datos = []
        for f in ("peticiones.json", "peticiones_holdout.json"):
            datos += json.load(open(f"{base}/{f}"))
        ok, ms, bajos = 0, [], []
        for texto, real in datos:
            r = enruta(texto)
            ms.append(r["ms"])
            if r["clase_bruta"] == real:
                ok += 1
            elif ORDEN[r["clase_bruta"]] < ORDEN[real]:
                bajos.append((real, r["clase_bruta"], texto))
        ms.sort()
        print(f"acierto {ok/len(datos):.3f} ({ok}/{len(datos)})  "
              f"mediana {ms[len(ms)//2]:.0f} ms  p90 {ms[int(len(ms)*0.9)]:.0f} ms")
        print(f"errores a la baja: {len(bajos)}")
        for r, p, t in bajos:
            print(f"   {r} -> {p}: {t[:60]}")
    else:
        print(json.dumps(enruta(" ".join(a.peticion), a.sesion), ensure_ascii=False, indent=2))
