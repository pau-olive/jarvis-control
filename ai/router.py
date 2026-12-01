#!/usr/bin/env python3
"""
Orquestador multi-modelo sobre APIs gratuitas.

Estrategia: cada tarea tiene un perfil (fast / smart / long / vision). Cada perfil
define una cadena ordenada de candidatos (proveedor + modelo). El router prueba en
orden y salta al siguiente ante cuota agotada, rate limit o error del proveedor.

Gemini usa el pool de 6 claves rotativas que ya existía en el sistema
(~/.openclaw/workspace/gemini_keys.json), avanzando de clave ante un 429 antes de
descartar el proveedor entero.

Uso CLI:
    router.py "tu prompt"                  # perfil por defecto: fast
    router.py --profile smart "tu prompt"
    router.py --status                     # qué proveedores están configurados
    JARVIS_DEMO=1 router.py "hola"         # modo demo: sin claves ni red, simula
                                           # cuotas agotadas para enseñar el relevo

Uso como módulo:
    from router import ask
    texto, meta = ask("hola", profile="smart")
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

OPENCLAW_CONFIG = Path(os.path.expanduser("~/.openclaw/openclaw.json"))
GEMINI_KEYS_FILE = Path(os.path.expanduser("~/.openclaw/workspace/gemini_keys.json"))
SECRETS_FILE = Path(os.path.join(os.environ.get("JC_HOME", os.path.expanduser("~/jarvis-control")), "secrets.env"))

TIMEOUT = 90


# --------------------------------------------------------------------------- #
# Carga de credenciales
# --------------------------------------------------------------------------- #
def load_secrets() -> dict[str, str]:
    """Reúne claves de openclaw.json y de secrets.env (este último manda)."""
    secrets: dict[str, str] = {}

    if OPENCLAW_CONFIG.exists():
        try:
            env = json.loads(OPENCLAW_CONFIG.read_text()).get("env", {})
            secrets.update({k: str(v) for k, v in env.items() if isinstance(v, str)})
        except (json.JSONDecodeError, OSError):
            pass

    if SECRETS_FILE.exists():
        for line in SECRETS_FILE.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            secrets[k.strip()] = v.strip().strip('"').strip("'")

    secrets.update({k: v for k, v in os.environ.items() if k.endswith("_API_KEY")})
    return secrets


def gemini_key_pool() -> list[str]:
    """Las 6 claves rotativas de Google AI Studio, si están disponibles."""
    if GEMINI_KEYS_FILE.exists():
        try:
            data = json.loads(GEMINI_KEYS_FILE.read_text())
            keys = [k for k in data.get("keys", []) if k]
            if keys:
                # Arrancamos por donde lo dejó el rotador antiguo.
                idx = int(data.get("currentIndex", 0)) % len(keys)
                return keys[idx:] + keys[:idx]
        except (json.JSONDecodeError, OSError, ValueError):
            pass
    single = load_secrets().get("GEMINI_API_KEY")
    return [single] if single else []


# --------------------------------------------------------------------------- #
# Perfiles de tarea -> cadena de fallback
# --------------------------------------------------------------------------- #
# NOTA sobre el nivel gratuito de Google AI Studio (verificado 2026-08-19):
# los modelos Pro devuelven 429 por cuota en las 6 claves, así que NO van en las
# cadenas por defecto: solo desperdiciarían un intento por clave. Quedan en el
# perfil "pro", utilizable el día que haya facturación activa.
# Se usa gemini-3.6-flash en vez del alias gemini-flash-latest porque el alias
# devuelve 503 intermitentes por saturación.
PROFILES: dict[str, list[tuple[str, str]]] = {
    # Respuesta inmediata, comandos cortos, clasificación. Groq primero por latencia
    # (0,4-0,9 s medidos): aquí sí vale porque el router manda contexto mínimo, al
    # contrario que el pipeline de OpenClaw, que inyecta ~28k tokens y choca con el
    # límite de 8k TPM del nivel gratuito de Groq.
    "fast": [
        ("groq", "openai/gpt-oss-20b"),
        ("groq", "openai/gpt-oss-120b"),
        ("gemini", "gemini-3.5-flash-lite"),
        ("openrouter", "minimax/minimax-m3:free"),
        ("nvidia", "nvidia/nemotron-3-super-120b-a12b"),
    ],
    # Razonamiento, planificación, código. Calidad por encima de velocidad.
    "smart": [
        ("codex", "gpt-5.6-luna"),
        ("gemini", "gemini-3.6-flash"),
        ("nvidia", "nvidia/nemotron-3-ultra-550b-a55b"),
        ("openrouter", "nvidia/nemotron-3-ultra-550b-a55b:free"),
        ("groq", "qwen/qwen3.8-27b"),
        ("gemini", "gemini-3.5-flash"),
    ],
    # Documentos largos y contexto masivo: minimax-m3 y nemotron-3.5-lightning dan
    # 1M de tokens; gemini-3.6-flash queda de respaldo.
    "long": [
        ("openrouter", "minimax/minimax-m3:free"),
        ("openrouter", "nvidia/nemotron-3.5-lightning:free"),
        ("gemini", "gemini-3.6-flash"),
        ("gemini", "gemini-3.5-flash"),
    ],
    # Código.
    "code": [
        ("openrouter", "cohere/north-mini-code:free"),
        ("openrouter", "poolside/laguna-s-2.1:free"),
        ("groq", "qwen/qwen3.8-27b"),
        ("gemini", "gemini-3.6-flash"),
    ],
    # Imágenes y capturas de pantalla del PC.
    "vision": [
        ("gemini", "gemini-3.6-flash"),
        ("gemini", "gemini-3.5-flash"),
        ("gemini", "gemini-3-flash-preview"),
    ],
    # Solo con facturación activa en Google AI Studio (verificado 2026-08-30:
    # los Pro siguen dando 429 en el nivel gratuito).
    "pro": [
        ("gemini", "gemini-3.1-pro-preview"),
        ("gemini", "gemini-3.7-flash"),
        ("nvidia", "deepseek-ai/deepseek-v4-pro-0813"),
    ],
}

DEFAULT_PROFILE = "fast"


# --------------------------------------------------------------------------- #
# Llamadas HTTP
# --------------------------------------------------------------------------- #
class ProviderError(Exception):
    """Fallo recuperable: el router debe pasar al siguiente candidato."""

    def __init__(self, msg: str, status: int | None = None):
        super().__init__(msg)
        self.status = status


def _post(url: str, payload: dict, headers: dict) -> dict:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode(),
        # Sin User-Agent propio, Cloudflare bloquea a urllib con un 403/1010 en Groq.
        headers={
            "Content-Type": "application/json",
            "User-Agent": "jarvis-control/1.0",
            **headers,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")[:300]
        raise ProviderError(f"HTTP {e.code}: {body}", status=e.code) from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise ProviderError(f"red: {e}") from e


def call_gemini(model: str, prompt: str, system: str | None) -> str:
    keys = gemini_key_pool()
    if not keys:
        raise ProviderError("sin GEMINI_API_KEY")

    payload: dict = {"contents": [{"parts": [{"text": prompt}]}]}
    if system:
        payload["systemInstruction"] = {"parts": [{"text": system}]}

    last = None
    for i, key in enumerate(keys):
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model}:generateContent?key={key}"
        )
        try:
            data = _post(url, payload, {})
            return data["candidates"][0]["content"]["parts"][0]["text"]
        except ProviderError as e:
            last = e
            # 429 = cuota de ESA clave; probamos la siguiente del pool.
            if e.status in (429, 403) and i < len(keys) - 1:
                continue
            raise
        except (KeyError, IndexError) as e:
            raise ProviderError(f"respuesta inesperada de Gemini: {e}") from e
    raise last or ProviderError("Gemini agotado")


def _openai_compatible(url: str, key: str, model: str, prompt: str,
                       system: str | None) -> str:
    msgs = ([{"role": "system", "content": system}] if system else []) + [
        {"role": "user", "content": prompt}
    ]
    data = _post(
        url,
        {"model": model, "messages": msgs},
        {"Authorization": f"Bearer {key}"},
    )
    try:
        msg = data["choices"][0]["message"]
    except (KeyError, IndexError) as e:
        raise ProviderError(f"respuesta inesperada: {e}") from e
    # Varios modelos de razonamiento en OpenRouter dejan content a null y ponen
    # el texto en reasoning. Sin esto, esos modelos parecen rotos.
    texto = msg.get("content") or msg.get("reasoning") or ""
    if not texto.strip():
        raise ProviderError("el modelo devolvió una respuesta vacía")
    return texto


def call_groq(model: str, prompt: str, system: str | None) -> str:
    key = load_secrets().get("GROQ_API_KEY")
    if not key:
        raise ProviderError("sin GROQ_API_KEY")
    return _openai_compatible(
        "https://api.groq.com/openai/v1/chat/completions", key, model, prompt, system
    )


def call_openrouter(model: str, prompt: str, system: str | None) -> str:
    key = load_secrets().get("OPENROUTER_API_KEY")
    if not key:
        raise ProviderError("sin OPENROUTER_API_KEY")
    return _openai_compatible(
        "https://openrouter.ai/api/v1/chat/completions", key, model, prompt, system
    )


def call_nvidia(model: str, prompt: str, system: str | None) -> str:
    key = load_secrets().get("NVIDIA_API_KEY")
    if not key:
        raise ProviderError("sin NVIDIA_API_KEY")
    return _openai_compatible(
        "https://integrate.api.nvidia.com/v1/chat/completions", key, model, prompt, system
    )


# --------------------------------------------------------------------------- #
# Codex (la suscripcion ChatGPT de Pau), via la CLI `codex exec`
# --------------------------------------------------------------------------- #
# 15/10/2026 - Pau: "que tire con chat siempre". Hasta hoy el perfil smart
# empezaba por Gemini y seguia por NVIDIA/OpenRouter/Groq, todo gratuito. Eso
# daba rachas malas de verdad: medido el 15/10 en cv-autopilot, una adaptacion
# de CV tardo 9 minutos y otra murio del todo (Gemini 503 por demanda, NVIDIA
# 503, OpenRouter respuesta rara y Groq 429 con su tope de 1000 tokens/minuto).
#
# Codex NO se factura por token: va por la suscripcion (~/.codex/auth.json,
# auth_mode=chatgpt), igual que imagen-codex.sh. Lo que gasta es la cuota
# SEMANAL, asi que se pone de PRIMERO pero las gratuitas se quedan detras: si la
# cuota se agota, la cadena sigue viva en vez de quedarse muda.
# Modelo por defecto gpt-5.6-luna (el barato), como pidio el 15/09.
#
# Se habla por `codex exec -o fichero`, que escribe SOLO el ultimo mensaje del
# agente: sin banner, sin "session id" y sin el recuento de tokens.
CODEX_BIN = os.path.expanduser("~/.local/bin/codex")
CODEX_TIMEOUT = 300


def call_codex(model: str, prompt: str, system: str | None) -> str:
    if not Path(CODEX_BIN).exists():
        raise ProviderError(f"no existe {CODEX_BIN}")
    texto = (system.strip() + "\n\n" if system else "") + prompt
    with tempfile.TemporaryDirectory() as tmp:
        salida = Path(tmp) / "respuesta.txt"
        cmd = [CODEX_BIN, "exec", "--sandbox", "read-only",
               "--skip-git-repo-check", "-c", f"model={model}",
               "-o", str(salida), "-"]
        entorno = dict(os.environ)
        entorno["PATH"] = os.path.expanduser("~/.local/bin:") + entorno.get("PATH", "")
        try:
            r = subprocess.run(cmd, input=texto, capture_output=True, text=True,
                               timeout=CODEX_TIMEOUT, cwd=tmp, env=entorno)
        except subprocess.TimeoutExpired as e:
            raise ProviderError(f"codex no contesto en {CODEX_TIMEOUT}s") from e
        except OSError as e:
            raise ProviderError(f"no se pudo lanzar codex: {e}") from e
        if r.returncode != 0:
            cola = (r.stderr or r.stdout or "").strip()[-300:]
            raise ProviderError(f"codex fallo (rc={r.returncode}): {cola}")
        contenido = salida.read_text(encoding="utf-8").strip() if salida.exists() else ""
    if not contenido:
        raise ProviderError("codex devolvio una respuesta vacia")
    return contenido


# --------------------------------------------------------------------------- #
# Modo demo: sin claves ni red. Cada proveedor responde según JARVIS_DEMO_FALLAN
# (lista de proveedores que "fallan", por defecto codex y groq) para que se vea
# el relevo de la cadena tal cual ocurre con cuotas agotadas de verdad.
# --------------------------------------------------------------------------- #
DEMO = os.environ.get("JARVIS_DEMO") == "1"
DEMO_FALLAN = set(filter(None, os.environ.get("JARVIS_DEMO_FALLAN", "codex,groq").split(",")))


def _demo_provider(nombre: str):
    def llamar(model: str, prompt: str, system: str | None) -> str:
        if nombre in DEMO_FALLAN:
            raise ProviderError("HTTP 429: cuota agotada (simulado)", status=429)
        return f"[demo {nombre}/{model}] He recibido: {prompt[:200]}"
    return llamar


PROVIDERS = {
    "codex": call_codex,
    "gemini": call_gemini,
    "groq": call_groq,
    "openrouter": call_openrouter,
    "nvidia": call_nvidia,
}
if DEMO:
    PROVIDERS = {nombre: _demo_provider(nombre) for nombre in PROVIDERS}


# --------------------------------------------------------------------------- #
# Router
# --------------------------------------------------------------------------- #
def ask(prompt: str, profile: str = DEFAULT_PROFILE,
        system: str | None = None) -> tuple[str, dict]:
    """Devuelve (respuesta, metadatos). Lanza RuntimeError si falla toda la cadena."""
    chain = PROFILES.get(profile)
    if not chain:
        raise ValueError(f"perfil desconocido: {profile}. Opciones: {list(PROFILES)}")

    errors = []
    for provider, model in chain:
        started = time.monotonic()
        try:
            text = PROVIDERS[provider](model, prompt, system)
            return text, {
                "provider": provider,
                "model": model,
                "profile": profile,
                "seconds": round(time.monotonic() - started, 2),
                "fallbacks": len(errors),
            }
        except ProviderError as e:
            errors.append(f"{provider}/{model}: {e}")

    raise RuntimeError(
        "Todos los proveedores fallaron para el perfil "
        f"'{profile}':\n  " + "\n  ".join(errors)
    )


def status() -> str:
    if DEMO:
        return "MODO DEMO (JARVIS_DEMO=1): proveedores simulados; fallan: " + ", ".join(sorted(DEMO_FALLAN)) + "\n" + "\n".join(
            f"  {name:7s} -> " + " > ".join(f"{p}/{m}" for p, m in chain) for name, chain in PROFILES.items())
    s = load_secrets()
    pool = gemini_key_pool()
    codex_ok = Path(CODEX_BIN).exists() and Path(os.path.expanduser("~/.codex/auth.json")).exists()
    lines = [
        f"Codex (suscripción): {'OK' if codex_ok else 'NO CONFIGURADO'}",
        f"Gemini (AI Studio) : {len(pool)} clave(s) en rotación" if pool
        else "Gemini (AI Studio) : NO CONFIGURADO",
        f"Groq               : {'OK' if s.get('GROQ_API_KEY') else 'NO CONFIGURADO'}",
        f"OpenRouter         : {'OK' if s.get('OPENROUTER_API_KEY') else 'NO CONFIGURADO'}",
        f"NVIDIA NIM         : {'OK' if s.get('NVIDIA_API_KEY') else 'NO CONFIGURADO'}",
        "",
        "Perfiles disponibles:",
    ]
    for name, chain in PROFILES.items():
        lines.append(f"  {name:7s} -> " + " > ".join(f"{p}/{m}" for p, m in chain))
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description="Orquestador multi-modelo de Jarvis")
    ap.add_argument("prompt", nargs="?", help="texto a enviar al modelo")
    ap.add_argument("--profile", "-p", default=DEFAULT_PROFILE, choices=list(PROFILES))
    ap.add_argument("--system", "-s", help="instrucción de sistema")
    ap.add_argument("--status", action="store_true", help="estado de proveedores")
    ap.add_argument("--json", action="store_true", help="salida en JSON con metadatos")
    args = ap.parse_args()

    if args.status:
        print(status())
        return 0

    if not args.prompt:
        ap.error("hace falta un prompt (o --status)")

    try:
        text, meta = ask(args.prompt, args.profile, args.system)
    except RuntimeError as e:
        print(e, file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps({"text": text, **meta}, ensure_ascii=False, indent=2))
    else:
        print(text)
        print(f"\n— {meta['provider']}/{meta['model']} "
              f"({meta['seconds']}s, {meta['fallbacks']} fallback/s)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
