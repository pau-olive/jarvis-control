#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Pregunta a un modelo CON VISION sobre una imagen.

Uso:  vision.py <imagen.jpg> <prompt>   [--json]
Imprime la respuesta del modelo por stdout y, por stderr, que backend contesto.

Los modelos se eligen mirando lo que ya hay configurado en ~/.openclaw/openclaw.json
(models.providers + agents.defaults.model). El primario del gateway
(gemini-3.5-flash-lite) SI tiene vision, pero para leer coordenadas de una pantalla
va mejor gemini-3.5-flash, asi que ese es el primero de la cadena de aqui.

Cadena (en orden, cae al siguiente si falla):
  1. gstudio  -> proxy local 127.0.0.1:18820 (rota las claves de AI Studio)
  2. gemini   -> AI Studio directo con GEMINI_API_KEY (por si el proxy esta parado)
  3. nvidia   -> NVIDIA NIM, llama-3.2-11b-vision y qwen2.5-vl (gratis, el que
                 salva el dia cuando el pool de Gemini esta sin cupo)
"""
import base64, json, os, sys, urllib.request, urllib.error

CFG = os.path.expanduser("~/.openclaw/openclaw.json")


def _env(nombre):
    try:
        with open(CFG, encoding="utf-8") as f:
            return (lambda _e: {**{_k: _v for _k, _v in _e.items() if isinstance(_v, str)}, **(_e.get("vars") or {})})(json.load(f).get("env") or {}).get(nombre) or os.environ.get(nombre, "")
    except Exception:
        return os.environ.get(nombre, "")


def _llama(url, clave, modelo, img_b64, prompt, mime, sin_reasoning=False):
    contenido = [{"type": "text", "text": prompt}]
    if img_b64:
        contenido.append({"type": "image_url",
                          "image_url": {"url": "data:%s;base64,%s" % (mime, img_b64)}})
    cuerpo = {"model": modelo,
              "messages": [{"role": "user", "content": contenido}],
              "max_tokens": 3000,
              "temperature": 0}
    if not sin_reasoning:
        # Gemini 3.x "piensa" y se come el max_tokens; con esfuerzo bajo contesta.
        cuerpo["reasoning_effort"] = "low"
    req = urllib.request.Request(url, data=json.dumps(cuerpo).encode(),
                                 headers={"Content-Type": "application/json",
                                          "Authorization": "Bearer " + clave,
                                          "User-Agent": "jarvis-pantalla/1.0"})
    d = json.loads(urllib.request.urlopen(req, timeout=180).read().decode())
    m = (d.get("choices") or [{}])[0].get("message", {}) or {}
    txt = (m.get("content") or "").strip()
    if not txt:
        raise RuntimeError("respuesta vacia")
    return txt


def mira(ruta, prompt):
    """ruta == "-" pregunta SOLO texto, sin imagen: cuesta la decima parte."""
    mime = "image/png" if ruta.lower().endswith(".png") else "image/jpeg"
    img = None if ruta == "-" else base64.b64encode(open(ruta, "rb").read()).decode()
    backends = [
        ("gstudio/gemini-3.5-flash", "http://127.0.0.1:18820/v1beta/openai/chat/completions", "local", "gemini-3.5-flash"),
        ("gstudio/gemini-3.6-flash", "http://127.0.0.1:18820/v1beta/openai/chat/completions", "local", "gemini-3.6-flash"),
        ("aistudio/gemini-3.5-flash", "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions", _env("GEMINI_API_KEY"), "gemini-3.5-flash"),
        # 28/09/2026: los Gemini se quedan "sin cupo" a diario y entonces no se
        # podian leer las fotos de WhatsApp. Respaldo GRATIS que si funciona:
        # NVIDIA NIM (probado con una foto real). Groq da 403 (Cloudflare) y en
        # OpenRouter ya NO hay ningun modelo con vision en el tier gratuito
        # (minimax-m3:free, qwen2.5-vl:free y gemma-3:free dan 404 "unavailable
        # for free"), asi que ese eslabon se retira en vez de dejarlo fallando.
        ("nvidia/llama-3.2-11b-vision", "https://integrate.api.nvidia.com/v1/chat/completions", _env("NVIDIA_API_KEY"), "meta/llama-3.2-11b-vision-instruct"),
        ("nvidia/qwen2.5-vl-7b", "https://integrate.api.nvidia.com/v1/chat/completions", _env("NVIDIA_API_KEY"), "qwen/qwen2.5-vl-7b-instruct"),
    ]
    errores = []
    for etiqueta, url, clave, modelo in backends:
        if not clave:
            continue
        for sin_r in (False, True):
            try:
                txt = _llama(url, clave, modelo, img, prompt, mime, sin_reasoning=sin_r)
                print("[vision] ha contestado %s" % etiqueta, file=sys.stderr)
                return txt
            except urllib.error.HTTPError as e:
                cuerpo = e.read().decode()[:200]
                errores.append("%s: HTTP %s %s" % (etiqueta, e.code, cuerpo))
                if e.code != 400:
                    break            # no es cosa del reasoning_effort
            except Exception as e:
                errores.append("%s: %s" % (etiqueta, e))
                break
    raise SystemExit("No he podido mirar la pantalla:\n  " + "\n  ".join(errores))


if __name__ == "__main__":
    if len(sys.argv) < 3:
        raise SystemExit("uso: vision.py <imagen> <prompt>")
    print(mira(sys.argv[1], sys.argv[2]))
