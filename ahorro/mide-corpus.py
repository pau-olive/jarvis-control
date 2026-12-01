#!/usr/bin/env python3
"""Corpus real: turnos de usuario de septiembre con texto, tokens, llamadas LLM y herramientas."""
import json,glob,os,collections,datetime,statistics as st
SES=os.path.expanduser("~/.openclaw/agents/main/sessions")
def dia(ts):
    if isinstance(ts,(int,float)):
        return datetime.datetime.fromtimestamp(ts/1000 if ts>1e11 else ts, datetime.UTC).date().isoformat()
    if isinstance(ts,str) and len(ts)>=10: return ts[:10]
    return None
vistos=set(); turnos=[]
for p in sorted(glob.glob(os.path.join(SES,"*.jsonl"))):
    b=os.path.basename(p)
    if "trajectory" in b: continue
    cur=None
    for line in open(p,errors="replace"):
        line=line.strip()
        if not line: continue
        try:o=json.loads(line)
        except:continue
        if o.get("type")!="message": continue
        m=o.get("message") or {}; role=m.get("role")
        ts=o.get("timestamp") or m.get("timestamp"); d=dia(ts)
        key=(o.get("id"), m.get("timestamp"), role)
        if key in vistos: continue
        vistos.add(key)
        if role=="user":
            c=m.get("content")
            txt=" ".join(x.get("text","") for x in c if isinstance(x,dict) and x.get("type")=="text") if isinstance(c,list) else (c if isinstance(c,str) else "")
            cur={"dia":d,"ts":ts,"file":b,"texto":txt,"tok":0,"llm":0,"tools":[],"primer_inp":None,"cr":0}
            turnos.append(cur)
        elif role=="assistant" and cur is not None:
            u=m.get("usage") or {}
            tt=u.get("totalTokens") or u.get("total") or 0
            if tt:
                cur["tok"]+=tt; cur["llm"]+=1; cur["cr"]+=u.get("cacheRead",0)
                if cur["primer_inp"] is None: cur["primer_inp"]=u.get("input",0)
            c=m.get("content")
            if isinstance(c,list):
                for x in c:
                    if isinstance(x,dict) and x.get("type")=="toolCall": cur["tools"].append(x.get("name") or "?")
out="/tmp/corpus.jsonl"
sep=[t for t in turnos if t["dia"] and t["dia"]>="2026-09-01" and t["tok"]>0]
with open(out,"w") as f:
    for t in sep: f.write(json.dumps(t,ensure_ascii=False)+"\n")
print(f"turnos usuario totales corpus : {len(turnos)}")
print(f"turnos septiembre con tokens  : {len(sep)}")
print(f"tokens septiembre             : {sum(t['tok'] for t in sep):,}")
print(f"llamadas LLM septiembre       : {sum(t['llm'] for t in sep):,}")
v=[t['tok'] for t in sep]
print(f"tok/turno: mediana {st.median(v):,.0f} media {st.mean(v):,.0f} max {max(v):,}")
l=[t['llm'] for t in sep]
print(f"llamadas/turno: mediana {st.median(l):.0f} media {st.mean(l):.2f} max {max(l)}")
print()
h=collections.Counter(); ht=collections.Counter()
for t in sep:
    for n in t["tools"]: h[n]+=1
    for n in set(t["tools"]): ht[n]+=1
print("=== herramientas realmente usadas en septiembre (llamadas / turnos) ===")
for n,c in h.most_common(60): print(f"{c:6d}  {ht[n]:5d}  {n}")
print(f"\ntotal tool calls: {sum(h.values()):,}   distintas: {len(h)}")
