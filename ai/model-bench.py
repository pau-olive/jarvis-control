#!/usr/bin/env python3
"""Banco de pruebas de modelos de Jarvis.

Prueba cada (proveedor, modelo) con una peticion real y mide latencia, correccion
y si el texto viene en 'content' o escondido en 'reasoning'.
Uso: model-bench.py [--only proveedor] [--json fichero]
"""
import argparse, json, os, re, sys, time
import urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor

SECRETS = os.path.join(os.environ.get("JC_HOME", os.path.expanduser("~/jarvis-control")), "secrets.env")
OC_CONF = os.path.expanduser("~/.openclaw/openclaw.json")

def load_env():
    env = {}
    try:
        for line in open(SECRETS):
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    except FileNotFoundError:
        pass
    try:
        oc = json.load(open(OC_CONF)).get("env", {})
        for k, v in oc.items():
            env.setdefault(k, v)
    except Exception:
        pass
    env.update({k: v for k, v in os.environ.items() if k.endswith("_API_KEY")})
    return env

ENV = load_env()

PROMPT = ("Responde en una sola linea y en espanol, sin explicaciones: "
          "cuanto es 17*23 y cual es la capital de Australia.")
EXPECT = ("391", "canberra")

PROVIDERS = {
    # nombre: (url base openai-compatible, cabecera auth, lista de modelos)
    "gstudio": (
        "http://127.0.0.1:18820/v1beta/openai/chat/completions",
        lambda: ENV.get("GEMINI_API_KEY", ""),
        ["gemini-3.7-flash", "gemini-3.6-flash", "gemini-3.5-flash",
         "gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3-flash-preview",
         "gemini-3.1-pro-preview", "gemini-2.5-flash", "gemini-2.5-flash-lite",
         "gemini-2.5-pro", "gemini-omni-1.1-flash", "gemma-4-31b-it",
         "gemma-4-26b-a4b-it"],
    ),
    "groq": (
        "https://api.groq.com/openai/v1/chat/completions",
        lambda: ENV.get("GROQ_API_KEY", ""),
        ["openai/gpt-oss-120b", "openai/gpt-oss-20b", "qwen/qwen3.8-27b",
         "qwen/qwen3.6-27b", "groq/compound", "groq/compound-mini"],
    ),
    "nvidia": (
        "https://integrate.api.nvidia.com/v1/chat/completions",
        lambda: ENV.get("NVIDIA_API_KEY", ""),
        ["nvidia/nemotron-3-ultra-550b-a55b", "nvidia/nemotron-3-super-120b-a12b",
         "nvidia/nemotron-3.5-lightning-30b-a3b", "nvidia/nemotron-nano-3-30b-a3b",
         "nvidia/nemotron-3-nano-30b-a3b", "moonshotai/kimi-k3", "moonshotai/kimi-k2.6",
         "deepseek-ai/deepseek-v4-pro-0813", "deepseek-ai/deepseek-v4-flash-0731",
         "openai/gpt-oss-120b", "mistralai/mistral-nemotron",
         "nvidia/llama-3.1-nemotron-ultra-253b-v1"],
    ),
    "openrouter": (
        "https://openrouter.ai/api/v1/chat/completions",
        lambda: ENV.get("OPENROUTER_API_KEY", ""),
        ["nvidia/nemotron-3-ultra-550b-a55b:free", "nvidia/nemotron-3-super-120b-a12b:free",
         "nvidia/nemotron-3.5-lightning:free", "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
         "minimax/minimax-m3:free", "minimax/minimax-m2.7:free",
         "thinkingmachines/inkling:free", "thinkingmachines/inkling-small:free",
         "z-ai/glm-5.2:free", "dots-studio/dots-3-note-preview:free",
         "inclusionai/ling-3.0-flash-fin:free", "poolside/laguna-s-2.1:free",
         "poolside/laguna-xs-2.1:free", "cohere/north-mini-code:free",
         "google/gemma-4-31b-it:free", "google/gemma-4-26b-a4b-it:free",
         "liquid/lfm-2.5-2.6b:free", "openrouter/free"],
    ),
}

def probe(provider, model, timeout=90):
    url, keyfn, _ = PROVIDERS[provider]
    body = {"model": model,
            "messages": [{"role": "user", "content": PROMPT}],
            "max_tokens": 300, "temperature": 0}
    req = urllib.request.Request(
        url, data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + keyfn(),
                 # Groq bloquea urllib sin User-Agent (Cloudflare 1010)
                 "User-Agent": "jarvis-model-bench/1.0",
                 "HTTP-Referer": "https://github.com/pau-olive",
                 "X-Title": "jarvis"})
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        detail = e.read().decode()[:200].replace("\n", " ")
        return dict(provider=provider, model=model, ok=False,
                    error=f"HTTP {e.code}: {detail}", secs=round(time.time() - t0, 1))
    except Exception as e:
        return dict(provider=provider, model=model, ok=False,
                    error=f"{type(e).__name__}: {e}", secs=round(time.time() - t0, 1))
    secs = round(time.time() - t0, 1)
    msg = (data.get("choices") or [{}])[0].get("message", {}) or {}
    text = msg.get("content") or ""
    hidden = False
    if not text.strip():
        text = msg.get("reasoning") or msg.get("reasoning_content") or ""
        hidden = bool(text.strip())
    low = text.lower()
    correcto = all(e in low for e in EXPECT)
    usage = data.get("usage") or {}
    return dict(provider=provider, model=model, ok=True, correcto=correcto,
                content_vacio=hidden, secs=secs,
                tokens=usage.get("completion_tokens"),
                muestra=re.sub(r"\s+", " ", text.strip())[:120])

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", action="append")
    ap.add_argument("--json", default=os.path.join(os.environ.get("JC_HOME", os.path.expanduser("~/jarvis-control")), "state/model-bench.json"))
    args = ap.parse_args()
    jobs = [(p, m) for p, (_, _, ms) in PROVIDERS.items()
            if not args.only or p in args.only for m in ms]
    with ThreadPoolExecutor(max_workers=8) as ex:
        res = list(ex.map(lambda j: probe(*j), jobs))
    res.sort(key=lambda r: (r["provider"], not r.get("correcto"), r.get("secs", 999)))
    for r in res:
        if r["ok"] and r["correcto"]:
            flag = "OK " + ("[content vacio->reasoning]" if r["content_vacio"] else "")
        elif r["ok"]:
            flag = "RESPONDE PERO FALLA: " + (r["muestra"][:60] or "(vacio)")
        else:
            flag = "KO " + r["error"][:90]
        print(f"{r['provider']:<11} {r['model']:<52} {str(r.get('secs')):>6}s  {flag}")
    os.makedirs(os.path.dirname(args.json), exist_ok=True)
    json.dump({"fecha": time.strftime("%Y-%m-%d %H:%M"), "resultados": res},
              open(args.json, "w"), indent=1, ensure_ascii=False)
    buenos = [r for r in res if r["ok"] and r["correcto"]]
    print(f"\n{len(buenos)}/{len(res)} modelos correctos -> {args.json}")

if __name__ == "__main__":
    main()
