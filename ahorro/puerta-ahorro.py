#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""PUERTA DE AHORRO: decide, SIN gastar un token de nube, si un mensaje merece
al modelo grande.

NO ESTA EN PRODUCCION. Es la pieza propuesta; hay que decidir enchufarla.

POR QUE (medido el 28/09/2026 sobre 485 turnos reales de septiembre)
  Todo turno paga un suelo de ~20.970 tokens de prompt de sistema + 36
  definiciones de herramientas, y lo paga en CADA vuelta del bucle, no una vez
  por turno: 1.326 vueltas x 20.970 = 61% de los 45,6 M de tokens del mes.
  Y hay dos clases de turno que no deberian haber llegado nunca al modelo:

    ruido de dictado  42 turnos (8,7%), 3,20 M tokens. "proxima excesivo"
                      costo 1.140.148 tokens y 19 busquedas web. "digame senor"
                      costo 722.510 y 22 vueltas. No pedian nada.
    orden directa     25 turnos (5,2%), 2,12 M tokens. "Mira a que volumen esta
                      el PC" costo 484.695 tokens y 14 vueltas; `pc-ctl.sh
                      volumen` lo contesta en 0,2 s.

LAS CUATRO SALIDAS
  ruido    -> no se contesta nada (o un acuse local). Cero nube.
  directo  -> lo resuelve un script de bin/. Cero nube.
  trivial  -> modelo barato y PROMPT MAGRO (sin skills, 6 herramientas).
  normal / compleja -> como hoy.

POR QUE LEXICO Y NO UN MODELO
  Medido: el checkpoint de navegador de Laya (18840) clasifica intenciones a
  0,34-0,41 de acierto; no es su tarea, esta afinado para elegir controles de una
  pantalla. Y qwen3:4b vive en el PC de Pau por un tunel SSH: depender de el
  significa que el "reflejo gratis" se cae cuando el PC duerme. Las reglas son
  0 ms, 0 tokens y 0 dependencias. El modelo entra solo para desempatar.

EL ERROR QUE IMPORTA
  Tragarse una peticion de verdad tomandola por ruido. Por eso:
   - la puerta solo declara ruido si NO hay verbo de accion NI interrogacion,
   - cualquier duda cae a `normal`, que es exactamente lo de hoy,
   - y se anota todo para poder auditar los falsos negativos.

USO
  puerta-ahorro.py "sube el volumen"        -> JSON con la decision
  puerta-ahorro.py --banco                  -> mide contra los turnos reales
"""
from __future__ import annotations
import argparse, json, os, re, sys, unicodedata

REG = os.environ.get("PUERTA_LOG", os.path.expanduser("~/jarvis-control/logs/puerta-ahorro.jsonl"))

def sin_tildes(t: str) -> str:
    t = unicodedata.normalize("NFD", t)
    return "".join(c for c in t if unicodedata.category(c) != "Mn")

def norm(t: str) -> str:
    return re.sub(r"\s+", " ", sin_tildes(t or "").lower()).strip()

# --- mensajes que no vienen de Pau hablando ahora: no los toca la puerta ---
PREF_SISTEMA = ("[subagent context]", "continue the openclaw runtime event", "[cron:",
                "[system]", "[le hablo desde:")

# --- acuses vacios que el propio Jarvis se pide a si mismo en las pruebas ---
RE_ACUSE = re.compile(r"^(di|dime)\s*solo\s*:?\s*\S{0,30}$")

# --- charla y basura de dictado: no piden nada ---
RUIDO_EXACTO = {
    "hola", "hola jarvis", "jarvis", "momento", "un momento", "ya lo escuche",
    "vale", "ok", "okey", "si", "no", "gracias", "adios", "hasta luego",
    "que", "eh", "dime", "digame senor", "digame", "nada", "perdon",
}
# verbo de accion o pregunta -> NO es ruido, pase lo que pase
# Verbos de accion. Incluye el imperativo con pronombre pegado (repáralo,
# déjalo, dale, hazlo, míralo): sin esto la puerta se tragaba "Reparalo" y
# "si dejalo ya programado", que son ordenes de verdad.
RE_ACCION = re.compile(r"\b("
    r"abre|abra|cierra|pon|ponme|quita|sube|baja|silencia|enciende|apaga|reinicia|"
    r"arranca|para|busca|buscame|mira|dime|dame|manda|envia|escribe|borra|crea|"
    r"haz|hazme|arregla|repara|revisa|comprueba|instala|actualiza|copia|mueve|"
    r"descarga|ejecuta|lanza|prueba|mide|calcula|traduce|resume|explica|continua|"
    r"sigue|acuerdate|recuerda|programa|cancela|despierta|bloquea|captura|deja|"
    r"termina|acaba|sustituye|cambia|anade|quiero|necesito|puedes|ponte|dale|"
    r"deberias|tienes que|hay que|deja de"
    r")\w*\b"
    # imperativo + enclitico: -lo -la -los -las -le -les -me -te -nos -selo
    r"|\b\w{3,}(?:a|e|i)(?:lo|la|los|las|le|les|me|te|nos|selo|sela)\b")
RE_CONTINUA = re.compile(r"^(y |si |no |pero |entonces |ademas |tambien |vale,|"
                         r"aunque |ahora |luego |despues |mejor |otra vez)")
RE_PREGUNTA = re.compile(r"[?]|^(que|cual|cuanto|cuantos|cuando|donde|quien|como|por que|"
                         r"puedes|podrias|hay|tienes|sabes|esta|estan)\b")

# --- ordenes con script propio en bin/: cero nube ---
DIRECTO = [
    (re.compile(r"\b(sube|subeme|aumenta) (el )?(volumen|sonido)\b"), "pc-ctl.sh volumen +10"),
    (re.compile(r"\b(baja|bajame|reduce) (el )?(volumen|sonido)\b"), "pc-ctl.sh volumen -10"),
    (re.compile(r"\b(silencia|mutea|quita el sonido)\b"), "pc-ctl.sh volumen mute"),
    (re.compile(r"\b(a que volumen esta|mira a que volumen|dime a que volumen|que volumen tiene)\b"),
     "pc-ctl.sh volumen"),
    (re.compile(r"\b(que hora es|dime la hora|la hora y el dia|que dia es)\b"), "date"),
    (re.compile(r"\bcuantos dias faltan\b"), "date"),
    (re.compile(r"\b(pon|ponme) (musica|una cancion)\b"), "pc-ctl.sh musica play"),
    (re.compile(r"\b(quita|para) la musica\b"), "pc-ctl.sh musica pause"),
    (re.compile(r"\b(siguiente|otra) cancion\b"), "pc-ctl.sh musica next"),
    (re.compile(r"\bpon el cronometro\b"), "pc-ctl.sh cronometro"),
    (re.compile(r"\b(enciende|despierta) el pc\b"), "wol.sh"),
    (re.compile(r"\b(apaga|bloquea|reinicia) el pc\b"), "pc-ctl.sh energia"),
    (re.compile(r"\b(haz una captura|captura de pantalla)\b"), "pc-ctl.sh captura"),
    (re.compile(r"\barranca (el servidor|cobble\w*|minecraft)\b"), "crafty-control.sh arranca"),
]

# --- senales de tarea larga: derecho al modelo grande ---
RE_COMPLEJA = re.compile(r"\b(navegador|chrome|linkedin|gmail|correo|amazon|aliexpress|"
    r"aplicame|tanda|subagente|despliega|proxy|refactoriza|investiga|compara precios|"
    r"paso 1|4 pasos|varios pasos)\b|https?://")

def decide(texto: str) -> dict:
    tx = norm(texto)
    if not tx:
        return {"clase": "ruido", "motivo": "vacio", "accion": None}
    if any(tx.startswith(p) for p in PREF_SISTEMA):
        return {"clase": "normal", "motivo": "mensaje de sistema/subagente", "accion": None}
    # Orden explicita con barra (/codex status, /compact): nunca es ruido.
    if tx.startswith("/"):
        return {"clase": "normal", "motivo": "orden con barra", "accion": None}
    for rx, cmd in DIRECTO:
        if rx.search(tx):
            return {"clase": "directo", "motivo": f"regla {rx.pattern[:34]}", "accion": cmd}
    if RE_ACUSE.match(tx):
        return {"clase": "ruido", "motivo": "acuse de prueba", "accion": None}
    hay_accion = bool(RE_ACCION.search(tx))
    hay_preg = bool(RE_PREGUNTA.search(tx))
    # CONTINUACION: "y ...", "si ...", "pero ...", "entonces ..." cuelgan de lo
    # anterior. No son ruido aunque no traigan verbo: el contexto lo trae la
    # conversacion. Medido: aqui se escondian 6 de los 10 peores falsos negativos.
    if RE_CONTINUA.match(tx):
        return {"clase": "normal", "motivo": "continuacion de la conversacion", "accion": None}
    if not hay_accion and not hay_preg:
        if tx in RUIDO_EXACTO or len(tx.split()) <= 2:
            return {"clase": "ruido", "motivo": "sin verbo ni pregunta, y muy corto", "accion": None}
        # sin verbo, sin pregunta, pero largo: puede ser dictado sucio o puede
        # ser una frase util mal transcrita. No se retiene: cae a lo de hoy.
        return {"clase": "normal", "motivo": "sin verbo, pero largo: no me arriesgo", "accion": None}
    if RE_COMPLEJA.search(tx):
        return {"clase": "compleja", "motivo": "senal de tarea larga", "accion": None}
    if len(tx.split()) <= 12 and hay_preg and not hay_accion:
        return {"clase": "trivial", "motivo": "pregunta corta", "accion": None}
    return {"clase": "normal", "motivo": "por defecto (lo de hoy)", "accion": None}

def anota(d):
    try:
        os.makedirs(os.path.dirname(REG), exist_ok=True)
        with open(REG, "a") as f:
            f.write(json.dumps(d, ensure_ascii=False) + "\n")
    except Exception:
        pass

def banco(corpus: str):
    """Mide contra los turnos REALES. La verdad no la pongo yo: la pone lo que el
    modelo grande hizo de verdad (vueltas del bucle y herramientas usadas)."""
    turnos = [json.loads(l) for l in open(corpus)]
    res = {}
    fn = []          # falsos negativos: la puerta dice ruido y hubo trabajo real
    for t in turnos:
        d = decide(t["texto"])
        c = d["clase"]
        res.setdefault(c, []).append(t)
        trabajo = t["llm"] >= 2 or len(t["tools"]) >= 2
        # El dano solo cuenta en el carril `ruido`: ahi se TIRA el mensaje.
        # En `directo` el mensaje SI se atiende, con un script; que el modelo
        # grande diera 14 vueltas para leer el volumen es el desperdicio que
        # se quiere quitar, no un fallo de la puerta.
        if c == "ruido" and trabajo:
            fn.append((c, t, d))
    tb = sum(t["tok"] for t in turnos)
    print(f"turnos: {len(turnos)}   tokens brutos: {tb:,}\n")
    print(f"{'clase':10s} {'turnos':>7s} {'tok brutos':>13s} {'%':>6s}  {'vueltas/turno':>14s} {'tc/turno':>9s}")
    for c in ("ruido", "directo", "trivial", "normal", "compleja"):
        L = res.get(c, [])
        if not L: continue
        b = sum(x["tok"] for x in L)
        print(f"{c:10s} {len(L):7d} {b:13,} {b/tb*100:5.1f}%  "
              f"{sum(x['llm'] for x in L)/len(L):14.2f} {sum(len(x['tools']) for x in L)/len(L):9.2f}")
    print()
    aten = res.get("ruido", []) + res.get("directo", [])
    print(f"La puerta retiene (cero nube): {len(aten)} turnos, "
          f"{sum(x['tok'] for x in aten):,} tokens brutos "
          f"({sum(x['tok'] for x in aten)/tb*100:.1f}%)")
    print(f"FALSOS NEGATIVOS (retenido pero habia trabajo real): {len(fn)} "
          f"= {len(fn)/max(1,len(aten))*100:.1f}% de lo retenido")
    for c, t, d in sorted(fn, key=lambda x: -x[1]["tok"])[:12]:
        print(f"   [{c}] {t['tok']:9,} tok {t['llm']:2d}v {len(t['tools']):2d}tc  "
              f"{d['motivo'][:34]:34s} {t['texto'][:60]!r}")

if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("texto", nargs="*")
    ap.add_argument("--banco", metavar="CORPUS.jsonl")
    a = ap.parse_args()
    if a.banco:
        banco(a.banco); sys.exit(0)
    t = " ".join(a.texto)
    d = decide(t); d["texto"] = t
    anota(d)
    print(json.dumps(d, ensure_ascii=False))
