#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Banco del triaje de correo: acierto, latencia y lo que de verdad importa
(que no se le escape a Pau ni una urgencia, ni un correo que espera respuesta,
ni una oferta de trabajo de verdad)."""
import json, math, os, re, sys, time, urllib.request, collections

BASE = os.path.dirname(os.path.abspath(__file__))
C = json.load(open(f"{BASE}/correos.json")) + json.load(open(f"{BASE}/correos_extra.json"))
E = json.load(open(f"{BASE}/etiquetas.json"))
Y = E["principal"] + E["extra"]
REFLEJO = "http://127.0.0.1:18840/v1/systemone"
OLLAMA = "http://127.0.0.1:11434/api/chat"
MODELO = "qwen3:4b"

CAT = ["urgente", "responder", "informativo", "promocion", "spam"]
EMP = ["oferta_real", "alerta", "formacion", "no"]

DESC_CAT = {
    "urgente":    "aviso de seguridad, dinero o algo que caduca",
    "responder":  "una persona espera que Pau conteste",
    "informativo": "informacion legitima, no hay que hacer nada",
    "promocion":  "boletin, publicidad o alerta automatica",
    "spam":       "no solicitado, enganno o fraude",
}
DESC_EMP = {
    "oferta_real": "oferta o entrevista dirigida a Pau",
    "alerta":      "boletin automatico con ofertas de empleo",
    "formacion":   "curso, master o formacion",
    "no":          "no va de trabajo ni de estudios",
}

def post(url, cuerpo, timeout=60):
    pet = urllib.request.Request(url, json.dumps(cuerpo).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(pet, timeout=timeout) as r:
        return json.load(r)

def estado(c, n=700):
    return {"de": c["de"], "asunto": c["asunto"], "texto": " ".join(c["texto"].split())[:n]}

# --------------------------------------------------------------- A: reflejo Laya
def clf_reflejo(c):
    q = {"categoria": {"type": "choice", "criteria": DESC_CAT,
                       "instructions": "¿Que clase de correo es este?"},
         "empleo": {"type": "choice", "criteria": DESC_EMP,
                    "instructions": "¿Que relacion tiene este correo con el trabajo o los estudios?"}}
    r = post(REFLEJO, {"state": estado(c), "questions": q})["answers"]
    cat = r["categoria"]["choice"]
    return cat, ("si" if cat == "responder" else "no"), r["empleo"]["choice"], \
           r["categoria"].get("confidence", 0.0)

# ------------------------------------------------------- B: qwen3:4b por logprobs
def letra(prompt, letras, timeout=8):
    cuerpo = {"model": MODELO, "stream": False, "think": False, "keep_alive": "30m",
              "messages": [{"role": "user", "content": prompt},
                           {"role": "assistant", "content": "Letra:"}],
              "options": {"temperature": 0, "num_predict": 1},
              "logprobs": True, "top_logprobs": 20}
    r = post(OLLAMA, cuerpo, timeout)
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

CABECERA = """Eres el filtro de correo de Pau: 20 años, acaba de terminar el ciclo de
informatica (ASIX) en Barcelona y esta buscando su primer trabajo de IT y un master.
Correo:
De: {de}
Asunto: {asunto}
Texto: {texto}

"""

P_CAT = CABECERA + """¿Que clase de correo es? Responde UNA letra.
A = URGENTE: aviso de seguridad o de acceso a una cuenta, dinero, un plazo que vence,
    algo que Pau tiene que mirar hoy.
B = RESPONDER: una persona de verdad le escribe a el y espera que conteste
    (un asesor, un profesor, una empresa, un reclutador, un tramite suyo en curso).
C = INFORMATIVO: informacion legitima que no pide nada: un recibo, un certificado,
    un aviso de un sistema, un correo que el mismo se mando.
D = PROMOCION: boletin, publicidad, newsletter, alerta automatica de ofertas,
    notificaciones de redes sociales.
E = SPAM: no solicitado, sospechoso, engaño o fraude.

Responde solo la letra."""

P_EMP = CABECERA + """¿Que relacion tiene con el trabajo o los estudios? Responde UNA letra.
A = una oferta de trabajo concreta o una entrevista dirigida a Pau, o sus practicas.
B = un boletin automatico con ofertas de empleo (Indeed, InfoJobs, LinkedIn Jobs...).
C = formacion: un curso, un master, un certificado, una escuela.
D = no va de trabajo ni de estudios.

Responde solo la letra."""

P_ESP = CABECERA + """¿Que espera de Pau quien lo manda? Responde UNA letra.
A = que conteste el mensaje: hay una persona esperando su respuesta.
B = que haga una gestion o revise algo, pero sin contestar el correo.
C = nada: es informativo, publicidad o automatico.

Responde solo la letra."""

def clf_qwen(c):
    e = estado(c)
    cat, pc = letra(P_CAT.format(**e), list("ABCDE"))
    emp, _ = letra(P_EMP.format(**e), list("ABCD"))
    esp, _ = letra(P_ESP.format(**e), list("ABC"))
    return CAT["ABCDE".index(cat)], ("si" if esp == "A" else "no"), EMP["ABCD".index(emp)], pc

# ------------------------------------------------------------------ C: reglas
AUTOMATICO = re.compile(r"(no[-_.]?reply|noreply|donotreply|do[-_.]?not[-_.]?reply|mailer|"
                        r"notifications?@|bounce@|newsletter|updates?-noreply|jobalerts)", re.I)
EMPLEO_BOLETIN = re.compile(r"(indeed|infojobs|jobtoday|trabajos\.com|jobalerts|linkedin)", re.I)
SEGURIDAD = re.compile(r"(accounts\.google\.com|security|seguridad|login alert|inicio de sesi|"
                       r"action required|verifica tu|confirma tu)", re.I)
PROMO_ASUNTO = re.compile(r"(descuento|% de (ahorro|descuento)|oferta del|novedades|digest|"
                          r"boletin|newsletter)", re.I)

def clf_reglas(c):
    de, asunto = c["de"], c["asunto"]
    etiq = c.get("etiquetas", "")
    if SEGURIDAD.search(de) or SEGURIDAD.search(asunto):
        return "urgente", "no", "no", 1.0
    if EMPLEO_BOLETIN.search(de):
        return "promocion", "no", ("alerta" if re.search(r"(empleo|oferta|job|puesto|vacante)", asunto, re.I) else "no"), 1.0
    if AUTOMATICO.search(de) or "CATEGORY_PROMOTIONS" in etiq:
        return "promocion", "no", "no", 1.0
    return "responder", "si", "no", 1.0   # humano -> a mano

# -------------------------------------------------------------- D: hibrido
def clf_hibrido(c):
    de = c["de"]
    if SEGURIDAD.search(de) and "accounts.google.com" in de.lower():
        return "urgente", "no", "no", 1.0
    if AUTOMATICO.search(de) or EMPLEO_BOLETIN.search(de):
        # remitente automatico: no puede ser "responder". Se le pregunta al modelo
        # solo lo que si puede variar (urgente/informativo/promocion/spam y empleo).
        cat, esp, emp, pc = clf_qwen(c)
        if cat == "responder":
            cat, esp = "promocion", "no"
        return cat, "no", emp, pc
    return clf_qwen(c)

# ------------------------------------------------------------------- medir
MIRAR = {"urgente", "responder"}

def medir(nombre, fn):
    try: fn(C[0])
    except Exception: pass
    ok = collections.Counter(); ms = []; pred_all = []
    for c, y in zip(C, Y):
        t0 = time.time()
        try: p = fn(c)
        except Exception as e: p = ("promocion", "no", "no", 0.0)
        ms.append((time.time() - t0) * 1000)
        pred_all.append(p)
        if p[0] == y[0]: ok["cat"] += 1
        if p[1] == y[1]: ok["esp"] += 1
        if p[2] == y[2]: ok["emp"] += 1
    n = len(C); ms.sort()
    # lo que Pau tiene que ver
    real_mirar = [i for i, y in enumerate(Y) if y[0] in MIRAR or y[2] == "oferta_real"]
    pred_mirar = [i for i, p in enumerate(pred_all) if p[0] in MIRAR or p[2] == "oferta_real"]
    tp = len(set(real_mirar) & set(pred_mirar))
    rec = tp / len(real_mirar) if real_mirar else 0
    prec = tp / len(pred_mirar) if pred_mirar else 0
    # empleo: cualquier cosa que huela a trabajo
    real_emp = [i for i, y in enumerate(Y) if y[2] in ("oferta_real", "alerta")]
    pred_emp = [i for i, p in enumerate(pred_all) if p[2] in ("oferta_real", "alerta")]
    tpe = len(set(real_emp) & set(pred_emp))
    # macro recall de categoria
    recs = []
    for k in CAT:
        idx = [i for i, y in enumerate(Y) if y[0] == k]
        if idx: recs.append(sum(1 for i in idx if pred_all[i][0] == k) / len(idx))
    return {"nombre": nombre, "n": n, "cat": ok["cat"]/n, "esp": ok["esp"]/n, "emp": ok["emp"]/n,
            "macro_rec": sum(recs)/len(recs), "rec_mirar": rec, "prec_mirar": prec,
            "n_mirar": len(pred_mirar), "rec_emp": tpe/len(real_emp) if real_emp else 0,
            "prec_emp": tpe/len(pred_emp) if pred_emp else 0,
            "ms_med": ms[len(ms)//2], "ms_p90": ms[int(n*0.9)], "pred": pred_all}

if __name__ == "__main__":
    fns = {"reflejo": clf_reflejo, "qwen": clf_qwen, "reglas": clf_reglas, "hibrido": clf_hibrido}
    base = {"nombre": "todo-promocion", "n": len(C)}
    for c in sys.argv[1:] or list(fns):
        r = medir(c, fns[c])
        print(f"\n### {r['nombre']}  ({r['n']} correos)")
        print(f"  categoria  {r['cat']:.2f}   macro-recall {r['macro_rec']:.2f}")
        print(f"  espera respuesta {r['esp']:.2f}   empleo {r['emp']:.2f}")
        print(f"  LO QUE PAU TIENE QUE VER: recall {r['rec_mirar']:.2f}  precision {r['prec_mirar']:.2f}"
              f"  (marca {r['n_mirar']} de {r['n']})")
        print(f"  ofertas de trabajo:       recall {r['rec_emp']:.2f}  precision {r['prec_emp']:.2f}")
        print(f"  mediana {r['ms_med']:.0f} ms   p90 {r['ms_p90']:.0f} ms")
        json.dump(r["pred"], open(f"{BASE}/pred_{c}.json", "w"))
