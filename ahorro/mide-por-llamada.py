#!/usr/bin/env python3
"""Detalle POR LLAMADA: fresco vs cache, y posicion en el bucle."""
import json,glob,os,collections,datetime,statistics as st
SES=os.path.expanduser("~/.openclaw/agents/main/sessions")
def dia(ts):
    if isinstance(ts,(int,float)):
        return datetime.datetime.fromtimestamp(ts/1000 if ts>1e11 else ts,datetime.UTC).date().isoformat()
    return ts[:10] if isinstance(ts,str) and len(ts)>=10 else None
vistos=set(); llam=[]
for p in sorted(glob.glob(os.path.join(SES,"*.jsonl"))):
    b=os.path.basename(p)
    if "trajectory" in b: continue
    pos=0
    for line in open(p,errors="replace"):
        line=line.strip()
        if not line: continue
        try:o=json.loads(line)
        except:continue
        if o.get("type")!="message": continue
        m=o.get("message") or {}; role=m.get("role")
        key=(o.get("id"),m.get("timestamp"),role)
        if key in vistos: continue
        vistos.add(key)
        if role=="user": pos=0
        elif role=="assistant":
            u=m.get("usage") or {}
            tt=u.get("totalTokens") or u.get("total") or 0
            if not tt: continue
            pos+=1
            d=dia(o.get("timestamp") or m.get("timestamp"))
            if d and d>="2026-09-01":
                llam.append({"pos":pos,"inp":u.get("input",0),"cr":u.get("cacheRead",0),
                             "cw":u.get("cacheWrite",0),"out":u.get("output",0),"tot":tt,"dia":d})
N=len(llam)
I=sum(x["inp"] for x in llam); C=sum(x["cr"] for x in llam); O=sum(x["out"] for x in llam); T=sum(x["tot"] for x in llam)
print(f"llamadas LLM septiembre: {N:,}")
print(f"  input fresco : {I:,}  ({I/T*100:.1f}%)")
print(f"  cacheRead    : {C:,}  ({C/T*100:.1f}%)")
print(f"  output       : {O:,}  ({O/T*100:.1f}%)")
print(f"  total        : {T:,}")
print(f"  EQUIVALENTE FACTURABLE (fresco + 0,1*cache + output): {int(I+0.1*C+O):,}")
print()
SUELO=20970
print(f"=== el suelo fijo ({SUELO:,} tok de prompt de sistema + herramientas) ===")
print(f"  se reenvia en CADA llamada: {N:,} x {SUELO:,} = {N*SUELO:,} tokens")
print(f"  = {N*SUELO/T*100:.0f}% de los {T:,} tokens de septiembre")
print()
print("=== por posicion en el bucle: cuanto es fresco y cuanto cache ===")
print("pos   llamadas   inp fresco med   cacheRead med   tot med")
g=collections.defaultdict(list)
for x in llam: g[min(x["pos"],8)].append(x)
for k in sorted(g):
    v=g[k]
    print(f"{k:3d}   {len(v):8d}   {st.median([x['inp'] for x in v]):14,.0f}   "
          f"{st.median([x['cr'] for x in v]):13,.0f}   {st.median([x['tot'] for x in v]):9,.0f}")
print()
print("Lectura: en la 1a llamada el suelo va FRESCO (se paga entero).")
print("De la 2a en adelante el suelo viaja como cacheRead (se factura al 10%).")
json.dump(llam,open("/tmp/llamadas.json","w"))
