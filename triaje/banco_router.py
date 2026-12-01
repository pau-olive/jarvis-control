#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Banco del router de modelos: mide acierto y latencia de cada clasificador."""
import json, re, sys, time, urllib.request, collections

BASE = os.path.dirname(os.path.abspath(__file__))
import os
DATOS = json.load(open(os.environ.get("BANCO_DATOS", f"{BASE}/peticiones.json")))
REFLEJO = "http://127.0.0.1:18840/v1/systemone"
OLLAMA = "http://127.0.0.1:11434/api/chat"

CLASES = ["directo", "trivial", "normal", "compleja"]

DESC = {
    "directo":  "orden a un aparato de casa: PC, luces, musica",
    "trivial":  "charla o dato corto, sin herramientas",
    "normal":   "una consulta con correo, web o mensajes",
    "compleja": "varios pasos, codigo o depurar algo",
}

def post(url, cuerpo, timeout=120):
    pet = urllib.request.Request(url, json.dumps(cuerpo).encode(),
                                 {"Content-Type": "application/json"})
    with urllib.request.urlopen(pet, timeout=timeout) as r:
        return json.load(r)

# ---------- A: reflejo (checkpoint de navegador) ----------
def laya_choice(texto, criteria, instrucciones, clave_estado="request", url=REFLEJO):
    q = {"t": {"type": "choice", "criteria": criteria, "instructions": instrucciones}}
    r = post(url, {"state": {clave_estado: texto}, "questions": q})
    a = r["answers"]["t"]
    return a["choice"], a.get("confidence", 0.0)

def clf_reflejo_es(texto):
    return laya_choice(texto, DESC, "¿Que clase de peticion es `request`?")

def clf_reflejo_letras(texto):
    letras = dict(zip("ABCD", [DESC[c] for c in CLASES]))
    c, p = laya_choice(texto, letras, "¿Que clase de peticion es `request`?")
    return CLASES["ABCD".index(c)], p

def clf_reflejo_page(texto):
    """Con las claves con las que se afino el checkpoint de navegador."""
    q = {"t": {"type": "choice", "criteria": DESC,
               "instructions": "¿Que clase de peticion es la del usuario?"}}
    r = post(REFLEJO, {"state": {"page": {"url": "", "title": "peticion del usuario",
                                          "text": texto}}, "questions": q})
    a = r["answers"]["t"]
    return a["choice"], a.get("confidence", 0.0)

# ---------- C: qwen3:4b por logprobs ----------
PROMPT_Q = """Clasifica la peticion del usuario a su asistente de casa en UNA letra:
A = orden directa a un aparato (PC, luces, musica, volumen, servidor de juegos) o la hora
B = charla o dato corto que se contesta de memoria, sin herramientas
C = una consulta que necesita correo, web, mensajes o mirar un servicio
D = tarea de varios pasos: programar, depurar, comparar, montar algo

Peticion: {p}
Responde solo la letra."""

PROMPT_Q2 = """Eres el enrutador del asistente de casa de Pau. Clasifica su peticion con UNA letra.

A = mandar sobre un aparato de casa: encender/apagar el PC, luces, volumen, musica,
    un servidor de juegos, una captura, o la hora. Cosas que hace un script, no un modelo.
B = se contesta de memoria en una frase: saludos, cortesia, traducir una palabra,
    una cuenta, una fecha, una definicion, un dato de cultura general. NO hay que mirar nada.
C = hay que consultar algo de Pau o de fuera: su correo, la web, WhatsApp, LinkedIn,
    YouTube, el estado de un servicio, o escribir un texto corto para el.
D = trabajo de varios pasos: programar, depurar, arreglar una averia, montar un cron,
    comparar opciones y razonar, migrar algo.

Peticion: {p}
Responde solo la letra."""

def ollama_letra(prompt, letras, modelo="qwen3:4b"):
    cuerpo = {"model": modelo, "stream": False, "think": False,
              "messages": [{"role": "user", "content": prompt},
                           {"role": "assistant", "content": "Letra:"}],
              "options": {"temperature": 0, "num_predict": 1},
              "logprobs": True, "top_logprobs": 20}
    r = post(OLLAMA, cuerpo, timeout=60)
    tl = (r.get("logprobs") or r["message"].get("logprobs") or [{}])
    top = tl[0].get("top_logprobs") if isinstance(tl, list) else None
    if not top:
        t = r["message"]["content"].strip()[:1]
        return (t if t in letras else letras[0]), 0.0
    import math
    pr = {}
    for e in top:
        tok = e["token"].strip().upper()
        if tok in letras:
            pr[tok] = pr.get(tok, 0.0) + math.exp(e["logprob"])
    if not pr:
        return letras[0], 0.0
    s = sum(pr.values()) or 1.0
    g = max(pr, key=pr.get)
    return g, pr[g] / s

def clf_qwen(texto):
    l, p = ollama_letra(PROMPT_Q.format(p=texto), list("ABCD"))
    return CLASES["ABCD".index(l)], p

def clf_qwen2(texto):
    l, p = ollama_letra(PROMPT_Q2.format(p=texto), list("ABCD"))
    return CLASES["ABCD".index(l)], p

def clf_hibrido(texto):
    d, _ = clf_reglas(texto)
    if d: return d, 1.0
    return clf_qwen2(texto)

def clf_hibrido_v1(texto):
    d, _ = clf_reglas(texto)
    if d: return d, 1.0
    return clf_qwen(texto)

ML = "http://127.0.0.1:18841/v1/systemone"
def clf_ml_es(texto):
    return laya_choice(texto, DESC, "¿Que clase de peticion es `request`?", url=ML)
def clf_ml_en(texto):
    DESC_EN = {"directo": "command a home device: PC, lights, music",
               "trivial": "small talk or a short fact, no tools",
               "normal": "one lookup in email, web or messages",
               "compleja": "many steps, coding or debugging"}
    c, p = laya_choice(texto, DESC_EN, "What kind of request is `request`?", url=ML)
    return c, p
def clf_ml_hibrido(texto):
    d, _ = clf_reglas(texto)
    if d: return d, 1.0
    return clf_ml_es(texto)

# ---------- D: reglas ----------
RE_DIRECTO = re.compile(
    r"\b(enciende|encender|apaga|apagar|arranca|reinicia|reiniciar|despierta|"
    r"sube|baja|silencia|pon|pausa|para|quita)\b.{0,40}?"
    r"\b(pc|ordenador|luz|luces|volumen|musica|música|cancion|canción|spotify|"
    r"servidor|cobblemon|minecraft|pantalla|monitor)\b"
    r"|\bque hora es\b|\bqué hora es\b|\bcaptura\b|\bram\b|\bestá encendido\b|\besta encendido\b", re.I)

def clf_reglas(texto):
    return ("directo", 1.0) if RE_DIRECTO.search(texto) else (None, 0.0)

def medir(nombre, fn, calentar=True):
    if calentar:
        try: fn(DATOS[0][0])
        except Exception: pass
    ok, fallos, tiempos, matriz = 0, [], [], collections.Counter()
    for texto, real in DATOS:
        t0 = time.time()
        try:
            pred, conf = fn(texto)
        except Exception as e:
            pred, conf = f"ERR:{type(e).__name__}", 0.0
        tiempos.append((time.time() - t0) * 1000)
        matriz[(real, pred)] += 1
        if pred == real: ok += 1
        else: fallos.append((texto, real, pred, conf))
    tiempos.sort()
    return {"nombre": nombre, "acierto": ok / len(DATOS), "n": len(DATOS),
            "ms_mediana": tiempos[len(tiempos)//2], "ms_p90": tiempos[int(len(tiempos)*0.9)],
            "fallos": fallos, "matriz": matriz}


# ---------- v3: con ejemplos ----------
PROMPT_Q3 = """Eres el enrutador del asistente de casa de Pau. Clasifica su peticion con UNA letra.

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

def clf_qwen3(texto):
    l, p = ollama_letra(PROMPT_Q3.format(p=texto), list("ABCD"))
    return CLASES["ABCD".index(l)], p

def clf_hibrido3(texto):
    d, _ = clf_reglas(texto)
    if d: return d, 1.0
    return clf_qwen3(texto)

# ---------- descompuesto en dos preguntas atomicas ----------
P_FUERA = """Asistente de casa de Pau. Para contestar a esta peticion, ¿hay que mirar
algo fuera de la cabeza del modelo (su correo, la web, WhatsApp, LinkedIn, sus ficheros,
un servicio, el PC) o basta con lo que ya se sabe?

A = basta con lo que ya se sabe (saludo, cortesia, cuenta, traduccion, dato general)
B = hay que mirar algo o tocar algo

Peticion: {p}
Responde solo la letra."""

P_PASOS = """Asistente de casa de Pau. ¿Esta peticion es un solo gesto o un trabajo de varios pasos?

A = un solo gesto: una consulta, un mensaje, una orden, un texto corto
B = varios pasos encadenados: programar, depurar, arreglar una averia, montar algo,
    comparar varias opciones razonando, migrar un servicio

Peticion: {p}
Responde solo la letra."""

def clf_dos(texto):
    fuera, pf = ollama_letra(P_FUERA.format(p=texto), list("AB"))
    pasos, pp = ollama_letra(P_PASOS.format(p=texto), list("AB"))
    conf = min(pf, pp)
    if pasos == "B": return "compleja", conf
    if fuera == "A": return "trivial", conf
    return "normal", conf

def clf_hibrido_dos(texto):
    d, _ = clf_reglas(texto)
    if d: return d, 1.0
    return clf_dos(texto)


if __name__ == "__main__":
    cuales = sys.argv[1:] or ["reflejo_es", "reflejo_letras", "reflejo_page", "qwen"]
    fns = {"reflejo_es": clf_reflejo_es, "reflejo_letras": clf_reflejo_letras,
           "reflejo_page": clf_reflejo_page, "qwen": clf_qwen, "qwen2": clf_qwen2,
           "reglas": lambda t: (clf_reglas(t)[0] or "normal", 1.0),
           "hibrido": clf_hibrido, "hibrido_v1": clf_hibrido_v1,
           "ml_es": clf_ml_es, "ml_en": clf_ml_en, "ml_hibrido": clf_ml_hibrido,
           "qwen3": clf_qwen3, "hibrido3": clf_hibrido3, "dos": clf_dos, "hibrido_dos": clf_hibrido_dos}
    for c in cuales:
        r = medir(c, fns[c])
        print(f"\n### {r['nombre']}: acierto {r['acierto']:.2f} ({int(r['acierto']*r['n'])}/{r['n']})"
              f"  mediana {r['ms_mediana']:.0f} ms  p90 {r['ms_p90']:.0f} ms")
        for t, real, pred, conf in r["fallos"]:
            print(f"   - {real:8s} -> {str(pred):10s} ({conf:.2f})  {t[:60]}")
