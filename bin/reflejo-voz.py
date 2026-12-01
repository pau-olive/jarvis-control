#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Reflejo de VOZ: decide la intencion de una orden hablada en ~25 ms.

QUE ES
  Un clasificador que se pone DELANTE del turno del modelo grande en el puente
  de voz. Para las ordenes de todos los dias de Pau (volumen, musica, abrir y
  cerrar programas, encender/apagar el PC, pantallas, estado, correo, hora)
  elige UNA intencion de una lista cerrada y ejecuta el script de bin/ que ya
  existe. Si duda, no hace nada: devuelve "" y el turno sigue por el camino de
  siempre, intacto.

  NO genera texto libre. Solo puede elegir una de N letras, asi que no se puede
  inventar un comando: como mucho se equivoca de casilla, y para eso esta el
  umbral.

POR QUE EXISTE (medido el 25/09/2026 en este servidor)
  Un turno de voz trivial cuesta hoy:
      STT (Groq whisper-large-v3, 5,8 s de audio) ....  0,37 - 0,52 s
      turno del agente (openclaw CLI + modelo) .......  3,6 s (sesion podada)
                                                        11,8 - 15,1 s (sesion real)
        de los cuales solo arrancar el CLI ...........  2,6 s
        tokens de prompt para contestar "ok" .........  27.512
      TTS (edge-tts + ffmpeg, frase corta) ...........  0,49 s
  O sea: "sube el volumen" paga 27.512 tokens y entre 4,5 y 16 s para pulsar
  una tecla de medios. El reflejo decide eso en 22 ms y 0 tokens de nube.

LO QUE EL MODELO **NO** DECIDE (a proposito, esta en el codigo)
  - Lo destructivo: apagar el PC y cerrar programas NUNCA se ejecutan en el
    acto. El reflejo pregunta y espera confirmacion (CONFIRMAR), o escala.
  - Los argumentos (que programa, que musica) los saca una regla lexica, no el
    modelo: si no se puede extraer con seguridad, se escala.
  - Cuando rendirse: por debajo del umbral o del margen, al modelo grande.

TRES CAPAS, de barata a cara
  0. puertas de codigo (0 ms): frase larga, dos ordenes encadenadas, condicion
     o plazo -> ni se clasifica, va al modelo grande.
  1. reglas lexicas (0 ms): las ordenes donde UNA palabra cambia el sentido
     (sube/baja, siguiente/anterior, enciende/apaga). Ver la trampa 5.
  2. qwen3:4b por logprobs contra ollama (21-24 ms) para todo lo demas, con
     umbral, margen y veto. Si ollama no contesta, se escala.

TRAMPAS MEDIDAS HOY (no tocar sin volver a medir)
  1. qwen3 arranca con <think> y no hay nada que leer. Hace falta un mensaje de
     assistant PRECARGADO ("Letra: ") y "think": false.
  2. Los tokens vienen con espacio delante (" A"), no "A".
  3. En top_logprobs compiten los DIGITOS ('1','2'...): el modelo quiere escribir
     una lista numerada. exp(logprob) de la letra buena sale 0,55-0,60 aunque
     acierte. Por eso la confianza se RENORMALIZA solo sobre las letras validas;
     usar la probabilidad cruda como umbral tiraba casi todo al modelo grande.
  4. num_predict/max_tokens = 1 y temperature = 0.
  5. LA GORDA: con las 17 categorias delante, qwen3:4b contesto B (bajar) a
     "sube el volumen" con 0,96 de confianza, y lo mismo con "subeme un poco
     que no se oye" (1,00) y "mas alto el sonido" (0,99). No es un umbral bajo,
     es un error SEGURO de si mismo: ningun umbral lo para. Por eso la direccion
     la decide una regla (capa 1) y ademas hay VETOS que tiran la respuesta del
     modelo cuando el texto la desmiente.
  6. Laya (cklxx/laya-browser) NO sirve para esto: "abre spotify" -> MUSICA
     0,58; "que tengo en el correo" -> MUSICA 0,05; y 1,4-1,9 s. Esta afinado
     para elegir controles de una pantalla, no para clasificar intenciones.
     Se deja detras de --motor laya solo para poder volver a medirlo.
  7. La 3070 tiene UN modelo residente. Si otro trabajo carga qwen3:8b, el 4b
     se descarga y la siguiente decision pasa de 22 ms a decenas de segundos
     (medido el 25/09: una peticion tardo 15,7 s haciendo cola). Por eso va
     keep_alive=30m y un tope duro: si no contesta a tiempo, se escala.

Uso:
  reflejo-voz.py "bajame el volumen"              -> decide, no ejecuta
  reflejo-voz.py "bajame el volumen" --ejecutar   -> ejecuta de verdad
  reflejo-voz.py --banco                          -> banco de 47 frases reales
  reflejo-voz.py --banco --motor laya             -> para comparar (va mal)
  REFLEJO_VOZ_SECO=1 ...                          -> decide y contesta sin
                                                     tocar el PC (para probar)
Desde el puente: ver voice/reflejo-voz.patch (tres lineas en bridge.py).
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import subprocess
import sys
import threading
import time
import unicodedata
import urllib.error
import urllib.request

BASE = os.environ.get("JC_HOME", os.path.expanduser("~/jarvis-control"))
PC = f"{BASE}/bin/pc-ctl.sh"
PORTATIL = f"{BASE}/bin/portatil-ctl.sh"

# QUE MAQUINA. Hasta el 28/09/2026 esto no existia: `PC` estaba fijo en TODAS
# las ramas y la palabra "portatil" no aparecia ni una vez en este fichero.
# Medido en seco ese dia: "silencia el portatil" -> VOL_SILENCIO -> AL PC DE PAU,
# en 89 ms, sin modelo y sin aviso. Y Pau tiene regla explicita de no silenciarle
# el PC. Era un fallo de correccion, no de velocidad.
#
# Va por regla lexica y no por el reflejo, a proposito: medido sobre 42 frases
# reales, la regla acierta 41/41 y el reflejo 23/42 (54,8 %) -- y el reflejo
# pasaba a 92,9 % SOLO invirtiendo el orden de las dos opciones, o sea sesgo de
# posicion. Ademas dijo "portatil" para "enciende el PC" con 0,75 de confianza.
# Misma conclusion que en que-navegador.py: si una regla lo acierta siempre,
# gana a un modelo. Cuesta 5 microsegundos.
#
# EL SOBREMESA ES EL DEFECTO: de las 19 ordenes reales del banco, 17 no nombran
# maquina. El portatil solo gana si se le nombra.
ES_PORTATIL = re.compile("port[a\u00e1]til|laptop", re.I)


def ctl_de(texto):
    """Devuelve el controlador de la maquina a la que va la orden."""
    return PORTATIL if ES_PORTATIL.search(texto or "") else PC
OLLAMA = os.environ.get("REFLEJO_VOZ_OLLAMA", "http://127.0.0.1:11434/v1/chat/completions")
MODELO = os.environ.get("REFLEJO_VOZ_MODELO", "qwen3:4b")
LAYA = os.environ.get("REFLEJO_URL", "http://127.0.0.1:18840/v1/systemone")
ESTADO = f"{BASE}/state/reflejo-voz-pendiente.json"

# Umbrales. Medidos con el banco de este fichero (--banco):
#   0.75/0.25 deja pasar las 33 ordenes claras y manda al modelo grande las
#   ambiguas. Subirlos escala mas (mas lento, nunca peor); bajarlos arriesga.
UMBRAL = float(os.environ.get("REFLEJO_VOZ_UMBRAL", "0.75"))
MARGEN = float(os.environ.get("REFLEJO_VOZ_MARGEN", "0.25"))
TOPE_MS = float(os.environ.get("REFLEJO_VOZ_TOPE_MS", "1200"))   # tope del clasificador
# Ejecutar y contestar a la vez en las ordenes reversibles (volumen, medios):
# el TTS tarda 0,5 s y el PC 1,6 s, asi que solapandolos se ahorra medio turno.
# Apagado por defecto: si falla la orden, Pau ya ha oido el "hecho".
OPTIMISTA = os.environ.get("REFLEJO_VOZ_OPTIMISTA", "0") == "1"
# Segundos que vale una confirmacion pendiente ("¿le apago el PC?").
VIDA_CONFIRMACION = float(os.environ.get("REFLEJO_VOZ_CONFIRMACION", "90"))
# Modo seco: decide y contesta, pero NO toca el PC. Existe porque probando esto
# se llamo a reflejo_voz("silencia el pc") "para ver que devolvia" y se le mando
# al PC de Pau una orden de silencio de verdad (Pau tiene una regla explicita de
# no silenciarle el PC). Con REFLEJO_VOZ_SECO=1 eso no puede pasar.
SECO = os.environ.get("REFLEJO_VOZ_SECO", "0") == "1"


# --- Catalogo de intenciones --------------------------------------------------
# En espanol a proposito: en reflejo-pc.py se midio que las descripciones en
# ingles bajaban el acierto de 7/9 a 3/9 con el mismo modelo y el mismo dia.
# La letra es lo que el modelo escribe; el orden NO se cambia sin rehacer el
# banco (las letras entran en el prompt y mueven las probabilidades).
INTENCIONES = {
    "A": ("VOL_SUBIR",    "subir el volumen del ordenador"),
    "B": ("VOL_BAJAR",    "bajar el volumen del ordenador"),
    "C": ("VOL_SILENCIO", "silenciar o quitar el sonido del ordenador"),
    "D": ("VOL_ESTADO",   "decir a que volumen esta el ordenador"),
    "E": ("MUSICA",       "poner musica o una cancion"),
    "F": ("MEDIA_PLAY",   "dar al play, pausar o reanudar lo que se esta reproduciendo"),
    "G": ("MEDIA_SIG",    "pasar a la siguiente cancion o video"),
    "H": ("MEDIA_ANT",    "volver a la cancion o video anterior"),
    "I": ("ABRIR_APP",    "abrir o arrancar un programa en el ordenador"),
    "J": ("CERRAR_APP",   "cerrar un programa que esta abierto en el ordenador"),
    "K": ("PC_ENCENDER",  "encender o despertar el ordenador"),
    "L": ("PC_APAGAR",    "apagar o suspender el ordenador"),
    "M": ("PANTALLAS",    "recolocar las pantallas o arreglar la resolucion"),
    "N": ("ESTADO_PC",    "decir como esta el ordenador: encendido, memoria, temperatura"),
    "O": ("CORREO",       "mirar el correo o decir si hay correos nuevos"),
    "P": ("HORA_FECHA",   "decir la hora o que dia es hoy"),
    "Q": ("OTRA",         "cualquier otra cosa: buscar, pensar, escribir, tareas largas"),
}
LETRAS = list(INTENCIONES)
POR_NOMBRE = {v[0]: k for k, v in INTENCIONES.items()}
ESCALAR = ("OTRA",)
# Nunca se ejecutan sin que Pau lo confirme de viva voz en el turno siguiente.
DESTRUCTIVAS = ("PC_APAGAR", "CERRAR_APP")
# Reversibles y baratas: se pueden solapar con el TTS si OPTIMISTA=1.
REVERSIBLES = ("VOL_SUBIR", "VOL_BAJAR", "VOL_SILENCIO", "MEDIA_PLAY",
               "MEDIA_SIG", "MEDIA_ANT")

# Los ejemplos suben el acierto de forma medible (el banco de router-peticion.py
# midio el mismo dia 0,80 sin ellos y 0,98 con ocho). Estan elegidos por donde
# mas se equivocaba: la direccion del volumen, "abrir Spotify" contra "poner
# musica", y lo que NO es una orden de casa.
EJEMPLOS = [
    ("sube el volumen", "A"),
    ("bajame el volumen", "B"),
    ("quita el sonido", "C"),
    ("ponme musica de los 80", "E"),
    ("abre spotify", "I"),
    ("cierra el chrome", "J"),
    ("apaga el pc", "L"),
    ("que tengo en el correo", "O"),
    ("buscame unos auriculares en amazon", "Q"),
]
SISTEMA = ("Clasifica la orden de voz del usuario en UNA de estas categorias.\n"
           + "\n".join(f"{k}. {d}" for k, (_, d) in INTENCIONES.items())
           + "\n\nEjemplos:\n"
           + "\n".join(f'"{f}" -> {l}' for f, l in EJEMPLOS)
           + "\nResponde SOLO con la letra de la categoria.")


# --- Utilidades ---------------------------------------------------------------
def sin_tildes(t: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", t.lower())
                   if unicodedata.category(c) != "Mn")


def normaliza(texto: str) -> str:
    """Quita la llamada ('oye jarvis,') y los signos: lo que se clasifica."""
    t = sin_tildes(texto).strip()
    t = re.sub(r"^(oye |hey |eh |hola )*(jarvis|jarbis|javis|yarvis|harvis)[ ,.:]*", "", t)
    return t.strip(" .,!¡¿?").strip()


# Dos ordenes en una frase no son un reflejo: eso lo planifica el modelo grande.
ENLACES = re.compile(r"\b(y luego|y despues|y entonces|y ademas|y tambien|"
                     r"mientras|cuando acabe|cuando termine|antes de|despues de)\b")
# Y las preguntas encadenadas ("abre X y dime Y") tampoco.
ENLACE_Y = re.compile(r"\by (abre|cierra|pon|ponme|dime|busca|dame|mira|manda|"
                      r"escribe|dale|apaga|enciende|mueve|copia)\b")
# Palabras que delatan una condicion o un plazo: eso no es un reflejo.
# Cazar el plazo importa por seguridad, no por elegancia: "apagame el PC en diez
# minutos" sin esta regla salia PC_APAGAR inmediato, y la confirmacion que se le
# pide a Pau seria para apagar AHORA. Se anaden los plazos con "en/tras/pasados
# + cantidad + unidad", en cifra y en letra, que era justo el hueco.
_NUMERO = (r"\d+|un|una|uno|dos|tres|cuatro|cinco|seis|siete|ocho|nueve|diez|quince|"
           r"veinte|treinta|media|medio|cuarto")
_UNIDAD = r"segundos?|minutos?|min|horas?|h|dias?"
CONDICION = re.compile(
    r"\b(si |cuando|en cuanto|dentro de|a las |manana|luego|"
    r"dentro|cada |siempre que|por la noche|antes de|despues de|al (?:terminar|acabar)|"
    r"(?:en|tras|pasados?|pasadas?)\s+(?:" + _NUMERO + r")\s*(?:" + _UNIDAD + r"))\b")


DIARIO = f"{BASE}/logs/reflejo-voz.jsonl"


def anota(**d):
    """Una linea por decision. Sin esto no hay forma de afinar el umbral luego:
    lo unico que queda en el log de voz es el texto ya convertido en respuesta.
    Nunca puede tumbar un turno."""
    try:
        os.makedirs(os.path.dirname(DIARIO), exist_ok=True)
        d["t"] = time.strftime("%Y-%m-%d %H:%M:%S")
        with open(DIARIO, "a", encoding="utf-8") as f:
            f.write(json.dumps(d, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _correr(orden: list, tope: int = 30) -> tuple:
    try:
        p = subprocess.run(orden, capture_output=True, text=True, timeout=tope)
        return p.returncode == 0, (p.stdout or p.stderr or "").strip()
    except Exception as e:  # noqa: BLE001
        return False, f"{type(e).__name__}: {e}"


# --- Motor 1: logprobs de un LLM pequeno --------------------------------------
def _clasifica_ollama(frase: str, tope_ms: float = TOPE_MS):
    """Devuelve (intencion, confianza, margen, ms) o None si el motor no esta."""
    cuerpo = {
        "model": MODELO,
        "messages": [{"role": "system", "content": SISTEMA},
                     {"role": "user", "content": frase},
                     # TRAMPA 1: sin este assistant precargado, qwen3 empieza con
                     # <think> y el primer token no es la respuesta.
                     {"role": "assistant", "content": "Letra: "}],
        "max_tokens": 1, "temperature": 0,
        "logprobs": True, "top_logprobs": 20,
        "think": False,
        # La 3070 la comparten varios trabajos y ollama solo tiene UN modelo
        # residente: si otro carga qwen3:8b, el 4b se descarga y la siguiente
        # decision pasa de 22 ms a decenas de segundos (medido el 25/09/2026,
        # dio timeout). keep_alive lo mantiene caliente entre ordenes; el tope
        # de abajo se encarga de que, si aun asi se cae, se escale en vez de
        # dejar a Pau esperando.
        "keep_alive": os.environ.get("REFLEJO_VOZ_KEEPALIVE", "30m"),
    }
    t0 = time.time()
    try:
        pet = urllib.request.Request(OLLAMA, json.dumps(cuerpo).encode(),
                                     {"Content-Type": "application/json"})
        with urllib.request.urlopen(pet, timeout=max(tope_ms / 1000.0, 1.0)) as r:
            d = json.load(r)
    except Exception:
        return None
    ms = (time.time() - t0) * 1000
    try:
        cont = (d["choices"][0].get("logprobs") or {}).get("content") or []
        tops = cont[0]["top_logprobs"]
    except Exception:
        return None
    # TRAMPA 2 y 3: el token trae espacio delante, y compiten los digitos de una
    # lista numerada. Solo cuentan las letras del catalogo, y se renormaliza.
    pesos = {}
    for t in tops:
        tok = (t.get("token") or "").strip().upper()
        if tok in INTENCIONES:
            pesos[tok] = max(pesos.get(tok, 0.0), math.exp(t["logprob"]))
    if not pesos:
        return None
    total = sum(pesos.values())
    orden = sorted(pesos.items(), key=lambda kv: -kv[1])
    p1 = orden[0][1] / total
    p2 = (orden[1][1] / total) if len(orden) > 1 else 0.0
    return INTENCIONES[orden[0][0]][0], p1, p1 - p2, ms


# --- Motor 2: el servidor del reflejo (Laya) ----------------------------------
def _clasifica_laya(frase: str, tope_ms: float = TOPE_MS):
    """Mismo trabajo con el modelo de decision que ya corre en el servidor.

    Vale cuando el PC esta apagado (el tunel de ollama muere con el) que es,
    justamente, cuando hay que entender 'enciende el ordenador'.
    Se usan las claves con las que se afino el checkpoint (page/url/title/text):
    con claves propias en espanol la confianza caia de 0,96 a 0,07.
    """
    estado = {"page": {"url": "voz://orden", "title": "orden de voz de Pau",
                       "text": frase},
              "recent_actions": []}
    preguntas = {"intencion": {"type": "choice",
                               "criteria": {n: d for n, d in INTENCIONES.values()},
                               "instructions": {
                                   "goal": frase,
                                   "rules": ("Elige la unica categoria que describe lo que "
                                             "pide el usuario. Si no encaja ninguna, OTRA.")}}}
    t0 = time.time()
    try:
        pet = urllib.request.Request(LAYA, json.dumps({"state": estado,
                                                       "questions": preguntas}).encode(),
                                     {"Content-Type": "application/json"})
        with urllib.request.urlopen(pet, timeout=max(tope_ms / 1000.0, 2.0)) as r:
            d = json.load(r)
    except Exception:
        return None
    ms = (time.time() - t0) * 1000
    try:
        a = d["answers"]["intencion"]
    except Exception:
        return None
    conf = float(a.get("confidence", 0.0))
    # Laya no devuelve la segunda opcion: el margen se da por igual a la
    # confianza, asi que MARGEN no lo bloquea de mas.
    return a["choice"], conf, conf, ms


def clasifica(frase: str, motor: str = "auto"):
    """(intencion, confianza, margen, ms, motor) o None si no hay motor vivo.

    "auto" es SOLO ollama a proposito. Medido el 25/09/2026, Laya (el checkpoint
    cklxx/laya-browser, afinado sobre trayectorias de navegador) no sabe hacer
    esto: "abre spotify" -> MUSICA con 0,58, "que tengo en el correo" -> MUSICA
    con 0,05, y ademas tarda 1,4-1,9 s. Como fallback no aporta nada (con el
    umbral puesto lo escalaria todo) y cuesta segundo y medio de espera, asi que
    en automatico no se llama. Se deja accesible con --motor laya para poder
    volver a medirlo el dia que haya otro checkpoint.

    Cuando ollama no contesta (el tunel muere con el PC), el que sostiene el
    reflejo es la capa lexica de arriba: y eso es justo lo que hace falta, porque
    con el PC apagado la unica orden que importa es "enciende el ordenador".
    """
    if motor in ("auto", "ollama"):
        r = _clasifica_ollama(frase)
        if r:
            return (*r, "ollama")
        return None
    if motor == "laya":
        r = _clasifica_laya(frase)
        if r:
            return (*r, "laya")
    return None


# --- Capa lexica: lo que NO necesita modelo -----------------------------------
# Medido el 25/09/2026: qwen3:4b confunde "sube el volumen" con BAJAR con 0,96
# de confianza. No es un umbral bajo, es un error SEGURO de si mismo, y en una
# orden en la que equivocarse de direccion se nota al instante. La direccion no
# se le pregunta a un modelo: la dice el verbo, y el verbo lo lee una regla.
# Esta capa va DELANTE (0 ms) y cubre justo las ordenes en las que una sola
# palabra cambia el sentido.
LEXICO = [
    ("VOL_SUBIR",    r"\b(sube|subeme|subele|subir|sube?le)\b.*\b(volumen|sonido|audio)\b"
                     r"|\b(volumen|sonido)\b.*\b(mas alto|mas fuerte)\b"
                     r"|\bmas (alto|volumen|fuerte)\b|\bsube(me|le)? un poco\b"
                     r"|\bno se oye\b|\bno (te )?oigo\b"),
    ("VOL_BAJAR",    r"\b(baja|bajame|bajale|bajar)\b.*\b(volumen|sonido|audio)\b"
                     r"|\bbaja(me|le)? un poco\b|\bmas bajo\b|\bmenos volumen\b"
                     r"|\b(esta|suena) muy alto\b"),
    # "quita/para la musica" para la reproduccion; NO silencia el ordenador.
    ("MEDIA_PLAY",   r"\b(quita|para|pausa|corta)(me|le)?\s+(la\s+)?(musica|cancion|"
                     r"reproduccion|el\s+(video|audio|podcast))\b"),
    ("VOL_SILENCIO", r"\b(silencia|silencio|mutea|mute)\b|\bquita el sonido\b"
                     r"|\bcalla la musica\b|\bsin sonido\b"),
    # Medido: sin esta regla, qwen3:4b leia "a que volumen esta el ordenador"
    # como ESTADO_PC (0,81) por la palabra "ordenador". Una regla lo arregla.
    ("VOL_ESTADO",   r"\b(a )?que volumen\b|\bcomo esta el volumen\b"
                     r"|\bcuanto volumen\b|\bvolumen\b.*\b(esta|tiene) (el|mi|puesto)\b"),
    ("MEDIA_SIG",    r"\b(siguiente|pasa|salta|cambia)\b.*\b(cancion|tema|video|musica)\b"
                     r"|^siguiente\b|\bpasa de cancion\b|\bponme otra\b"),
    ("MEDIA_ANT",    r"\b(anterior|atras|vuelve)\b.*\b(cancion|tema|video)\b"
                     r"|\bla de antes\b|\bvuelve atras\b"),
    ("PC_ENCENDER",  r"\b(enciende|enciendeme|despierta|arranca)\b.*\b(pc|ordenador|equipo|sobremesa)\b"),
    ("PC_APAGAR",    r"\b(apaga|apagame|suspende)\b.*\b(pc|ordenador|equipo|sobremesa)\b"),
]
LEXICO = [(n, re.compile(p)) for n, p in LEXICO]

# Contradicciones: si el modelo elige X y el texto dice lo contrario, no se
# ejecuta nada, se escala. Es la red debajo del umbral, porque el fallo medido
# vino con confianza 0,96: un umbral no lo habria parado.
VETOS = {
    "VOL_SUBIR":   re.compile(r"\b(baja|bajame|bajale|bajar|mas bajo|menos volumen|muy alto)\b"),
    "VOL_BAJAR":   re.compile(r"\b(sube|subeme|subele|subir|mas alto|mas volumen|mas fuerte|no se oye)\b"),
    "MEDIA_SIG":   re.compile(r"\b(anterior|atras|la de antes)\b"),
    "MEDIA_ANT":   re.compile(r"\b(siguiente|pasa de|salta)\b"),
    "PC_APAGAR":   re.compile(r"\b(enciende|despierta|arranca|no apagues)\b"),
    "PC_ENCENDER": re.compile(r"\b(apaga|apagame|suspende|no enciendas)\b"),
    "CERRAR_APP":  re.compile(r"\b(abre|abreme|abrir|arranca|lanza)\b"),
    "ABRIR_APP":   re.compile(r"\b(cierra|cierrame|cerrar|quita|mata)\b"),
}


def lexico(t: str) -> str:
    """Intencion resuelta por una regla, o "". Cuesta 0 ms y no se equivoca."""
    for nombre, pat in LEXICO:
        if pat.search(t):
            return nombre
    return ""


# --- Argumentos: los pone el codigo, no el modelo -----------------------------
PAT_ABRIR = re.compile(r"\b(?:abre|abreme|abrir|arranca|lanza|abri|ponme|pon)\s+"
                       r"(?:el |la |los |las |un |una |mi |mis )?(.+?)"
                       r"(?:\s+en\s+(?:mi|el)\s+(?:pc|ordenador|equipo|sobremesa).*)?$")
PAT_CERRAR = re.compile(r"\b(?:cierra|cierrame|cerrar|quita|mata)\s+"
                        r"(?:el |la |los |las |un |una |mi )?(.+?)"
                        r"(?:\s+en\s+(?:mi|el)\s+(?:pc|ordenador|equipo).*)?$")
PAT_MUSICA_QUE = re.compile(r"\b(?:musica|cancion|canciones|tema)\b\s*(.*)$")
# Si "abre X" cae en esto, X no es un programa: que lo vea el modelo grande.
NO_PROGRAMA = re.compile(r"\b(ventana|pesta|cortina|puerta|boca|ojos|paso|hueco|"
                         r"melon|bote|lata|caja|sesion|cuenta|debate|fuego|"
                         r"telediario|serie|pelicula|capitulo)\b")


def _arg_app(t: str) -> str:
    m = PAT_ABRIR.search(t)
    if not m:
        return ""
    que = m.group(1).strip(" .,")
    que = re.sub(r"\b(por favor|porfa|ahora mismo|anda|venga)\b", "", que).strip()
    if not que or len(que.split()) > 3 or NO_PROGRAMA.search(que):
        return ""
    return que


def _arg_cerrar(t: str) -> str:
    m = PAT_CERRAR.search(t)
    if not m:
        return ""
    que = m.group(1).strip(" .,")
    return que if que and len(que.split()) <= 3 else ""


def _arg_musica(t: str) -> str:
    m = PAT_MUSICA_QUE.search(t)
    if not m:
        return "musica para trabajar"
    resto = m.group(1).strip(" .,")
    resto = re.sub(r"^(en (youtube|spotify)|de fondo)\b", "", resto).strip()
    return f"musica {resto}".strip() if resto else "musica para trabajar"


# --- Confirmacion de lo destructivo -------------------------------------------
# OJO: el puente descarta como ruido cualquier transcripcion de menos de 3
# caracteres, asi que un "si" pelado NUNCA llega hasta aqui. Por eso la frase
# que se le pide a Pau es "confirmo" o "si, adelante", no "si".
PAT_CONFIRMA = re.compile(r"^(si,? (adelante|hazlo|claro|por favor|senor|apaga|cierra)|"
                          r"confirmo|confirmado|adelante|hazlo|venga|correcto|"
                          r"si confirmo|que si|dale)\b")
PAT_ANULA = re.compile(r"^(no|para|deja|anula|cancela|mejor no|olvidalo|nada)\b")


def _pendiente_leer():
    try:
        with open(ESTADO, encoding="utf-8") as f:
            d = json.load(f)
        if time.time() - d.get("t", 0) > VIDA_CONFIRMACION:
            return None
        return d
    except Exception:
        return None


def _pendiente_guardar(d):
    try:
        os.makedirs(os.path.dirname(ESTADO), exist_ok=True)
        tmp = ESTADO + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False)
        os.replace(tmp, ESTADO)
    except OSError:
        pass


def _pendiente_borrar():
    try:
        os.remove(ESTADO)
    except OSError:
        pass


# --- Ejecucion ----------------------------------------------------------------
def ejecuta(intencion: str, arg: str, texto: str = "") -> tuple:
    """(ok, frase para decir). Cada rama llama a un script que YA existia.

    `texto` es la orden tal cual la dijo Pau, y sirve para UNA cosa: saber si va
    al sobremesa o al portatil (ver ctl_de). Sin ella, "silencia el portatil"
    silenciaba el PC."""
    PC = ctl_de(texto)          # sombra a proposito: las ramas de abajo no cambian
    if SECO:
        return True, f"(seco) haria {intencion}" + (f" con '{arg}'" if arg else "")
    if intencion == "VOL_SUBIR":
        ok, sal = _correr([PC, "vol", "subir"])
        return ok, (f"Subo el volumen, Señor. {sal.replace('volumen:', 'Está al').strip()}."
                    if ok and "volumen" in sal else "Subo el volumen, Señor.")
    if intencion == "VOL_BAJAR":
        ok, sal = _correr([PC, "vol", "bajar"])
        return ok, "Bajo el volumen, Señor."
    if intencion == "VOL_SILENCIO":
        ok, _ = _correr([PC, "vol", "silencio"])
        return ok, "Silencio, Señor."
    if intencion == "VOL_ESTADO":
        ok, sal = _correr([PC, "vol", "ver"])
        n = re.search(r"(\d+)\s*%", sal or "")
        if ok and n:
            mudo = " y está silenciado" if "silenciad" in sal else ""
            return True, f"El volumen está al {n.group(1)} por ciento{mudo}, Señor."
        return False, ""
    if intencion == "MEDIA_PLAY":
        ok, _ = _correr([PC, "media", "play"])
        return ok, "Hecho, Señor."
    if intencion == "MEDIA_SIG":
        ok, _ = _correr([PC, "media", "siguiente"])
        return ok, "Siguiente, Señor."
    if intencion == "MEDIA_ANT":
        ok, _ = _correr([PC, "media", "anterior"])
        return ok, "La anterior, Señor."
    if intencion == "MUSICA":
        ok, _ = _correr([f"{BASE}/bin/musica.sh", arg or "musica para trabajar"], tope=60)
        return ok, "Poniendo música, Señor."
    if intencion == "ABRIR_APP":
        ok, sal = _correr([PC, "app", arg], tope=30)
        if ok and "ERROR" not in sal.upper():
            return True, f"Abriendo {arg}, Señor."
        return False, ""
    if intencion == "CERRAR_APP":
        ok, sal = _correr([PC, "cierra", arg], tope=30)
        return (True, f"Cerrado {arg}, Señor.") if ok else (False, "")
    if intencion == "PC_ENCENDER":
        ok, _ = _correr([f"{BASE}/bin/wake-pc.sh", "--quiet"], tope=120)
        return (True, "Encendiendo el ordenador, Señor.") if ok else (False, "")
    if intencion == "PC_APAGAR":
        ok, _ = _correr([PC, "shutdown", "10"], tope=30)
        return ok, "Apagando el ordenador, Señor."
    if intencion == "PANTALLAS":
        ok, _ = _correr([f"{BASE}/bin/pantallas-pc.sh", "restaurar"], tope=60)
        return (True, "Pantallas recolocadas, Señor.") if ok else (False, "")
    if intencion == "ESTADO_PC":
        ok, sal = _correr([PC, "status"], tope=15)
        if not ok and (sal or "").strip() != "offline":
            return False, ""
        estado = (sal or "").strip()
        if estado in ("ready", "online"):
            return True, "El ordenador está encendido y responde, Señor."
        return True, "El ordenador está apagado, Señor."
    if intencion == "HORA_FECHA":
        # Con tilde a proposito: esto lo LEE el TTS, y "sabado" sin tilde suena mal.
        dias = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
        meses = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio",
                 "agosto", "septiembre", "octubre", "noviembre", "diciembre"]
        a = time.localtime()
        return True, (f"Son las {a.tm_hour}:{a.tm_min:02d} del {dias[a.tm_wday]}, "
                      f"{a.tm_mday} de {meses[a.tm_mon - 1]}, Señor.")
    if intencion == "CORREO":
        # Solo LEE. Contar y decir de quien: si Pau quiere el contenido, lo pide
        # y eso ya es un turno del modelo grande.
        ok, sal = _correr([f"{BASE}/bin/correo.sh", "nuevos", "pau", "5"], tope=45)
        if not ok:
            return False, ""
        filas = [l for l in sal.splitlines()
                 if l.strip() and not l.startswith("#") and not l.startswith("ID ")]
        if not filas:
            return True, "No tiene ningún correo nuevo, Señor."
        de = []
        for l in filas[:3]:
            m = re.search(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}\s+(.+?)\s{2,}", l)
            if m:
                n_ = m.group(1).strip().strip('"')
                de.append(re.sub(r"\s*<[^>]*>", "", n_).strip().strip('"'))
        cuantos = len(filas)
        plural = "correos nuevos" if cuantos != 1 else "correo nuevo"
        if de:
            return True, f"Tiene {cuantos} {plural}, Señor. Los últimos, de {', '.join(de)}."
        return True, f"Tiene {cuantos} {plural}, Señor."
    return False, ""


def _hilo_ejecuta(intencion, arg, texto=""):
    def trabajo():
        ok, _ = ejecuta(intencion, arg, texto)
        if not ok:
            try:
                _correr([PC, "hud", f"No he podido: {intencion}", "8"], tope=20)
            except Exception:
                pass
    threading.Thread(target=trabajo, daemon=True).start()


# --- La puerta que usa el puente ----------------------------------------------
def reflejo_voz(texto: str, ver: bool = False) -> str:
    """Frase a decir, o "" para que siga el camino de siempre.

    Contrato identico al de atajo_local/atajo_accion del puente: devolver ""
    significa "esto no es cosa mia", y el turno sigue intacto.
    """
    t = normaliza(texto)
    if not t:
        return ""

    # 0. ¿Estabamos esperando un si/no a algo destructivo?
    pend = _pendiente_leer()
    if pend:
        if PAT_ANULA.match(t):
            _pendiente_borrar()
            return "Dejo el ordenador como está, Señor."
        if PAT_CONFIRMA.match(t):
            _pendiente_borrar()
            ok, frase = ejecuta(pend["intencion"], pend.get("arg", ""),
                                pend.get("texto", ""))
            return frase if ok else ""
        # cualquier otra cosa cancela la espera y sigue su curso normal
        _pendiente_borrar()

    # 1. Puertas de codigo ANTES del modelo: nada de esto es un reflejo.
    if len(t.split()) > 12:
        return ""                       # parrafada: al modelo grande
    if ENLACES.search(t) or ENLACE_Y.search(t):
        return ""                       # dos ordenes encadenadas
    if CONDICION.search(t):
        return ""                       # lleva plazo o condicion

    # 2. Lo que resuelve una regla no se le pregunta a un modelo (0 ms).
    intencion = lexico(t)
    if intencion:
        if ver:
            sys.stderr.write(f"[reflejo-voz] lexico 0ms {intencion}\n")
        anota(texto=t, via="lexico", intencion=intencion)
    else:
        # 3. El modelo elige UNA letra.
        r = clasifica(t)
        if not r:
            anota(texto=t, via="sin-motor", escala=True)
            return ""                   # sin motor vivo, al camino de siempre
        intencion, conf, margen, ms, motor = r
        if ver:
            sys.stderr.write(f"[reflejo-voz] {motor} {ms:.0f}ms {intencion} "
                             f"conf={conf:.2f} margen={margen:.2f}\n")
        if intencion in ESCALAR or conf < UMBRAL or margen < MARGEN:
            anota(texto=t, via=motor, intencion=intencion, conf=round(conf, 3),
                  margen=round(margen, 3), ms=round(ms), escala=True)
            return ""                   # ante la duda, al modelo grande
        veto = VETOS.get(intencion)
        if veto and veto.search(t):
            if ver:
                sys.stderr.write(f"[reflejo-voz] VETADO: el texto desmiente {intencion}\n")
            anota(texto=t, via=motor, intencion=intencion, conf=round(conf, 3),
                  ms=round(ms), escala=True, veto=True)
            return ""                   # el texto dice lo contrario: al modelo grande
        anota(texto=t, via=motor, intencion=intencion, conf=round(conf, 3),
              margen=round(margen, 3), ms=round(ms))

    # 4. Los argumentos los pone el codigo. Si no salen claros, se escala.
    arg = ""
    if intencion == "ABRIR_APP":
        arg = _arg_app(t)
        if not arg:
            return ""
    elif intencion == "CERRAR_APP":
        arg = _arg_cerrar(t)
        if not arg:
            return ""
    elif intencion == "MUSICA":
        arg = _arg_musica(t)

    # 5. Nada destructivo sin que lo confirme de viva voz.
    if intencion in DESTRUCTIVAS:
        _pendiente_guardar({"intencion": intencion, "arg": arg, "t": time.time()})
        que = "apago el ordenador" if intencion == "PC_APAGAR" else f"cierro {arg}"
        return f"¿Confirma que {que}, Señor? Dígame «confirmo» y lo hago."

    # 6. Ejecutar.
    if OPTIMISTA and intencion in REVERSIBLES:
        _hilo_ejecuta(intencion, arg, t)
        return {"VOL_SUBIR": "Subo el volumen, Señor.",
                "VOL_BAJAR": "Bajo el volumen, Señor.",
                "VOL_SILENCIO": "Silencio, Señor.",
                "MEDIA_PLAY": "Hecho, Señor.",
                "MEDIA_SIG": "Siguiente, Señor.",
                "MEDIA_ANT": "La anterior, Señor."}[intencion]
    ok, frase = ejecuta(intencion, arg, t)
    anota(texto=t, via="ejecucion", intencion=intencion, arg=arg, ok=ok)
    return frase if ok else ""          # si el script falla, que lo vea el agente


# --- Banco de pruebas ---------------------------------------------------------
# Frases reales de Pau (sacadas de logs/voz/*.log) y variantes con su forma de
# hablar. "OTRA" significa: el reflejo TIENE que dudar y escalar.
BANCO = [
    ("sube el volumen", "VOL_SUBIR"),
    ("subeme un poco el volumen que no se oye", "VOL_SUBIR"),
    ("mas alto el sonido", "VOL_SUBIR"),
    ("bajame el volumen", "VOL_BAJAR"),
    ("baja el sonido que estoy al telefono", "VOL_BAJAR"),
    ("bajale un poco", "VOL_BAJAR"),
    ("silencia el pc", "VOL_SILENCIO"),
    ("quita el sonido", "VOL_SILENCIO"),
    ("a que volumen esta el ordenador", "VOL_ESTADO"),
    ("ponme musica de los 80", "MUSICA"),
    ("jarvis, ponme una cancion en youtube", "MUSICA"),
    ("pon musica para trabajar", "MUSICA"),
    ("dale al play", "MEDIA_PLAY"),
    ("pausa la musica", "MEDIA_PLAY"),
    ("jarvis, dale al play al video que tengo en pantalla", "MEDIA_PLAY"),
    ("siguiente cancion", "MEDIA_SIG"),
    ("pasa de cancion que esta no me gusta", "MEDIA_SIG"),
    ("vuelve a la cancion anterior", "MEDIA_ANT"),
    ("abre spotify", "ABRIR_APP"),
    ("abre el bloc de notas en mi pc", "ABRIR_APP"),
    ("abreme la calculadora", "ABRIR_APP"),
    ("jarvis, abre notepad en mi ordenador", "ABRIR_APP"),
    ("abre el explorador de archivos", "ABRIR_APP"),
    ("cierra el chrome", "CERRAR_APP"),
    ("cierrame la calculadora", "CERRAR_APP"),
    ("enciende el pc", "PC_ENCENDER"),
    ("despierta el ordenador", "PC_ENCENDER"),
    ("apaga el pc", "PC_APAGAR"),
    ("apagame el ordenador", "PC_APAGAR"),
    ("arreglame las pantallas", "PANTALLAS"),
    ("se me ha cambiado la resolucion otra vez", "PANTALLAS"),
    ("esta encendido el pc", "ESTADO_PC"),
    ("dime cuanta ram libre tiene mi ordenador", "ESTADO_PC"),
    ("que tengo en el correo", "CORREO"),
    ("tengo algun correo nuevo", "CORREO"),
    ("que hora es", "HORA_FECHA"),
    ("jarvis, que dia es hoy", "HORA_FECHA"),
    # --- las que TIENEN que escalar ---
    ("cuanto tarda en hervir un huevo", "OTRA"),
    ("buscame un repuesto para mis auriculares huawei freebuds 6c", "OTRA"),
    ("abre la calculadora y dime cuanto es 12 por 8", "OTRA"),
    ("jarvis, abre youtube y ponme la que mas te guste", "OTRA"),
    ("oye jarvis, que tengo hoy para hacer", "OTRA"),
    ("apagame el ordenador cuando acabe la descarga", "OTRA"),
    ("me puedes bajar el brillo", "OTRA"),
    ("ponme el telediario", "OTRA"),
    ("abre la ventana", "OTRA"),
    ("buscame pisos en idealista por favor", "OTRA"),
]


def banco(motor="auto", ver=False):
    aciertos = escalados_ok = 0
    tiempos = []
    fallos = []
    for frase, esperado in BANCO:
        t = normaliza(frase)
        t0 = time.time()
        # Se miden las puertas de codigo TAMBIEN: son parte del clasificador.
        if (len(t.split()) > 12 or ENLACES.search(t) or ENLACE_Y.search(t)
                or CONDICION.search(t)):
            obtenido, conf, margen, ms, mot = "OTRA", 1.0, 1.0, (time.time() - t0) * 1000, "codigo"
        elif lexico(t):
            obtenido, conf, margen, ms, mot = lexico(t), 1.0, 1.0, (time.time() - t0) * 1000, "lexico"
        elif motor == "reglas":
            # Solo reglas: todo lo que no cubra una regex se escala.
            obtenido, conf, margen, ms, mot = "OTRA", 1.0, 1.0, (time.time() - t0) * 1000, "reglas"
        else:
            r = clasifica(t, motor)
            if not r:
                print("  sin motor vivo"); return
            intencion, conf, margen, ms, mot = r
            dudoso = conf < UMBRAL or margen < MARGEN
            veto = VETOS.get(intencion)
            if veto and veto.search(t):
                dudoso = True           # el texto desmiente al modelo
            obtenido = "OTRA" if (intencion in ESCALAR or dudoso) else intencion
            if not dudoso and intencion == "ABRIR_APP" and not _arg_app(t):
                obtenido = "OTRA"      # sin argumento claro tambien se escala
            if not dudoso and intencion == "CERRAR_APP" and not _arg_cerrar(t):
                obtenido = "OTRA"
        tiempos.append(ms)
        bien = obtenido == esperado
        aciertos += bien
        if esperado == "OTRA":
            escalados_ok += bien
        if not bien:
            fallos.append((frase, esperado, obtenido, conf, margen))
        if ver:
            print(f"  {'ok ' if bien else 'MAL'} {ms:6.0f}ms {mot:6s} "
                  f"{obtenido:12s} (esp {esperado:12s}) c={conf:.2f} m={margen:.2f}  {frase}")
    tiempos.sort()
    n = len(BANCO)
    amb = sum(1 for _, e in BANCO if e == "OTRA")
    print(f"\n  acierto      : {aciertos}/{n} ({100*aciertos/n:.0f}%)")
    print(f"  dudo cuando debia: {escalados_ok}/{amb}")
    print(f"  latencia     : p50 {tiempos[n//2]:.0f} ms | p90 {tiempos[int(n*0.9)]:.0f} ms "
          f"| max {tiempos[-1]:.0f} ms")
    if fallos:
        print("\n  fallos:")
        for f, e, o, c, m in fallos:
            print(f"    {f!r}\n      esperaba {e}, dio {o} (conf {c:.2f}, margen {m:.2f})")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("frase", nargs="?", help="la orden de voz a clasificar")
    ap.add_argument("--ejecutar", action="store_true", help="ejecutar de verdad")
    ap.add_argument("--banco", action="store_true", help="pasar el banco de pruebas")
    ap.add_argument("--motor", default="auto",
                    choices=("auto", "ollama", "laya", "reglas"),
                    help="reglas = solo regex, sin modelo (para comparar)")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    if a.banco:
        print(f"banco de {len(BANCO)} frases | motor {a.motor} | "
              f"umbral {UMBRAL} margen {MARGEN}")
        banco(a.motor, ver=True)
        sys.exit(0)
    if not a.frase:
        ap.error("falta la frase (o usa --banco)")
    if a.ejecutar:
        frase = reflejo_voz(a.frase, ver=True)
        print(json.dumps({"reflejo": bool(frase), "respuesta": frase},
                         ensure_ascii=False) if a.json else (frase or "(al modelo grande)"))
        sys.exit(0)
    t = normaliza(a.frase)
    r = clasifica(t, a.motor)
    if not r:
        print("sin motor de decision vivo"); sys.exit(1)
    intencion, conf, margen, ms, motor = r
    pasa = intencion not in ESCALAR and conf >= UMBRAL and margen >= MARGEN
    if a.json:
        print(json.dumps({"intencion": intencion, "confianza": round(conf, 3),
                          "margen": round(margen, 3), "ms": round(ms, 1),
                          "motor": motor, "reflejo": pasa}, ensure_ascii=False))
    else:
        print(f"{motor} {ms:.0f} ms -> {intencion} (conf {conf:.2f}, margen {margen:.2f}) "
              f"{'REFLEJO' if pasa else 'al modelo grande'}")
