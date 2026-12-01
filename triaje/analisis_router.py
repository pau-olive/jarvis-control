#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Matriz de confusion, direccion del error y valor de la confianza."""
import json, os, sys, collections
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("BANCO_DATOS", os.path.join(os.path.dirname(os.path.abspath(__file__)), "peticiones.json"))
import banco_router as B

ORDEN = {"directo": 0, "trivial": 1, "normal": 2, "compleja": 3}
todo = []
for f in ("peticiones.json", "peticiones_holdout.json"):
    todo += json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), f)))

fn = B.clf_hibrido3
res = []
for texto, real in todo:
    pred, conf = fn(texto)
    res.append((texto, real, pred, conf))

n = len(res); ok = sum(1 for _, r, p, _ in res if r == p)
print(f"n={n}  acierto={ok/n:.3f} ({ok}/{n})")
print()
print("matriz (fila=real, col=predicho)")
print(f"{'':10s}" + "".join(f"{c:>10s}" for c in ORDEN))
for r in ORDEN:
    fila = collections.Counter(p for _, rr, p, _ in res if rr == r)
    print(f"{r:10s}" + "".join(f"{fila.get(c,0):10d}" for c in ORDEN))
print()
graves = [(t, r, p) for t, r, p, _ in res if ORDEN[p] < ORDEN[r] and r == "compleja"]
baja = [(t, r, p) for t, r, p, _ in res if ORDEN[p] < ORDEN[r]]
alta = [(t, r, p) for t, r, p, _ in res if ORDEN[p] > ORDEN[r]]
print(f"errores a la baja (modelo mas pequeno del debido): {len(baja)}")
for t, r, p in baja: print(f"   {r} -> {p}: {t[:60]}")
print(f"errores al alza (gasta de mas, no rompe nada): {len(alta)}")
for t, r, p in alta: print(f"   {r} -> {p}: {t[:60]}")
print()
for u in (0.4, 0.5, 0.6, 0.7):
    bajo = [x for x in res if x[3] < u]
    altoc = [x for x in res if x[3] >= u]
    ab = sum(1 for _, r, p, _ in bajo if r == p) / len(bajo) if bajo else 0
    aa = sum(1 for _, r, p, _ in altoc if r == p) / len(altoc) if altoc else 0
    print(f"umbral {u}: conf<{u} n={len(bajo):3d} acierto {ab:.2f} | conf>={u} n={len(altoc):3d} acierto {aa:.2f}")
