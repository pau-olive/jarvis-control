#!/usr/bin/env python3
"""transcribe.py — Pasa un audio a texto. Para las notas de voz de WhatsApp.

Cadena (probado el 28/09/2026 con una nota de voz real de un contacto):
  1. proxy local de Gemini (127.0.0.1:18820), que ROTA el pool de claves —
     modelos gemini-3.6-flash y 3.5-flash, por su capa OpenAI (`input_audio`).
  2. Groq whisper-large-v3, que es lo que usa el puente de voz... pero desde esta
     casa da **HTTP 403 error 1010 (Cloudflare)**, asi que va de ultimo.

Trampas aprendidas:
  - La capa OpenAI NO acepta "ogg" ("Invalid audio format"), y WhatsApp manda las
    notas de voz en ogg/opus: hay que **convertir a mp3 con ffmpeg** antes.
  - La API de Gemini con la clave directa devolvia 503 "high demand": por eso se
    usa el proxy, que tiene el pool.

Uso:  transcribe.py <audio> [idioma]
"""
import base64
import json
import os
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request

CFG = os.path.expanduser("~/.openclaw/openclaw.json")
PROXY = "http://127.0.0.1:18820/v1beta/openai/chat/completions"
GROQ = "https://api.groq.com/openai/v1/audio/transcriptions"


def env(nombre):
    try:
        with open(CFG, encoding="utf-8") as fh:
            return (lambda _e: {**{_k: _v for _k, _v in _e.items() if isinstance(_v, str)}, **(_e.get("vars") or {})})(json.load(fh).get("env") or {}).get(nombre) or os.environ.get(nombre, "")
    except (OSError, json.JSONDecodeError):
        return os.environ.get(nombre, "")


def a_mp3(ruta):
    """WhatsApp manda ogg/opus y la capa OpenAI solo acepta mp3/wav."""
    if ruta.lower().endswith(".mp3"):
        return ruta, False
    salida = os.path.join(tempfile.gettempdir(), f"transcribe-{os.getpid()}.mp3")
    r = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", ruta,
                        "-ar", "16000", "-ac", "1", salida], capture_output=True, text=True)
    if r.returncode != 0 or not os.path.exists(salida):
        raise SystemExit(f"ffmpeg no pudo convertir el audio: {r.stderr[:200]}")
    return salida, True


def por_gemini(mp3, idioma):
    data = base64.b64encode(open(mp3, "rb").read()).decode()
    prompt = (f"Transcribe literalmente este audio ({idioma}, puede mezclar catalan y castellano). "
              "Devuelve SOLO la transcripcion, sin comentarios.")
    ultimo = ""
    for modelo in ("gemini-3.6-flash", "gemini-3.5-flash"):
        cuerpo = {"model": modelo, "max_tokens": 2000, "temperature": 0, "messages": [{"role": "user", "content": [
            {"type": "text", "text": prompt},
            {"type": "input_audio", "input_audio": {"data": data, "format": "mp3"}}]}]}
        req = urllib.request.Request(PROXY, data=json.dumps(cuerpo).encode(),
                                     headers={"Content-Type": "application/json",
                                              "Authorization": "Bearer local"})
        try:
            with urllib.request.urlopen(req, timeout=240) as r:
                d = json.load(r)
            txt = (d["choices"][0]["message"]["content"] or "").strip()
            if txt:
                print(f"[transcribe] ha contestado proxy/{modelo}", file=sys.stderr)
                return txt
        except urllib.error.HTTPError as e:
            ultimo = f"proxy/{modelo}: HTTP {e.code} {e.read()[:120].decode(errors='replace')}"
        except Exception as e:  # red, timeout...
            ultimo = f"proxy/{modelo}: {e}"
    raise RuntimeError(ultimo or "el proxy no ha contestado")


def por_groq(ruta, idioma):
    import mimetypes
    import uuid
    k = env("GROQ_API_KEY")
    if not k:
        raise RuntimeError("sin GROQ_API_KEY")
    borde = f"----jarvis{uuid.uuid4().hex}"
    audio = open(ruta, "rb").read()
    trozos = []
    for c, v in (("model", "whisper-large-v3"), ("language", idioma), ("response_format", "json")):
        trozos.append(f'--{borde}\r\nContent-Disposition: form-data; name="{c}"\r\n\r\n{v}\r\n'.encode())
    trozos.append(
        f'--{borde}\r\nContent-Disposition: form-data; name="file"; filename="{os.path.basename(ruta)}"\r\n'
        f'Content-Type: {mimetypes.guess_type(ruta)[0] or "audio/ogg"}\r\n\r\n'.encode() + audio + b"\r\n")
    trozos.append(f"--{borde}--\r\n".encode())
    req = urllib.request.Request(GROQ, data=b"".join(trozos), headers={
        "Authorization": f"Bearer {k}", "Content-Type": f"multipart/form-data; boundary={borde}"})
    with urllib.request.urlopen(req, timeout=180) as r:
        txt = (json.load(r).get("text") or "").strip()
    print("[transcribe] ha contestado groq/whisper-large-v3", file=sys.stderr)
    return txt


def transcribe(ruta, idioma="es"):
    mp3, temporal = a_mp3(ruta)
    try:
        errores = []
        for intento in (lambda: por_gemini(mp3, idioma), lambda: por_groq(ruta, idioma)):
            try:
                return intento()
            except Exception as e:
                errores.append(str(e))
        raise SystemExit("No he podido transcribir el audio:\n  " + "\n  ".join(errores))
    finally:
        if temporal:
            try:
                os.remove(mp3)
            except OSError:
                pass


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit("uso: transcribe.py <audio> [idioma]")
    print(transcribe(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "es"))
