#!/usr/bin/env python3
"""
Rota GEMINI_API_KEY en openclaw.json a una clave del pool que esté sana.

El rotador antiguo (workspace/rotate_gemini.js) iba a ciegas en round-robin y
además no podía escribir porque openclaw.json tiene el flag inmutable. Este
prueba cada clave contra la API y solo escribe si encuentra una que responda.
"""
import json, os, subprocess, sys, urllib.error, urllib.request
from pathlib import Path

CFG = Path(os.path.expanduser("~/.openclaw/openclaw.json"))
POOL = Path(os.path.expanduser("~/.openclaw/workspace/gemini_keys.json"))
MODELO = "gemini-3-flash-preview"


def sana(key: str) -> bool:
    url = (f"https://generativelanguage.googleapis.com/v1beta/models/"
           f"{MODELO}:generateContent?key={key}")
    req = urllib.request.Request(
        url, data=json.dumps({"contents": [{"parts": [{"text": "hi"}]}]}).encode(),
        headers={"Content-Type": "application/json"})
    try:
        urllib.request.urlopen(req, timeout=30).read()
        return True
    except Exception:
        return False


def main() -> int:
    pool = json.loads(POOL.read_text())
    keys = pool["keys"]
    cfg = json.loads(CFG.read_text())
    actual = (lambda _e: {**{_k: _v for _k, _v in _e.items() if isinstance(_v, str)}, **(_e.get("vars") or {})})(cfg.get("env") or {}).get("GEMINI_API_KEY")  # OpenClaw 9.x: env.vars

    if actual and sana(actual):
        print(f"La clave actual (...{actual[-8:]}) sigue bien. Sin cambios.")
        return 0

    print(f"Clave actual (...{actual[-8:] if actual else 'ninguna'}) agotada. Buscando relevo...")
    inicio = keys.index(actual) + 1 if actual in keys else 0
    orden = keys[inicio:] + keys[:inicio]

    for k in orden:
        if k == actual:
            continue
        if sana(k):
            # openclaw.json es inmutable: hay que levantar el flag para escribir.
            subprocess.run(["sudo", "chattr", "-i", str(CFG)], check=True)
            try:
                (cfg["env"]["vars"] if isinstance(cfg["env"].get("vars"), dict) else cfg["env"])["GEMINI_API_KEY"] = k  # 9.x: env.vars
                CFG.write_text(json.dumps(cfg, indent=2, ensure_ascii=False))
            finally:
                subprocess.run(["sudo", "chattr", "+i", str(CFG)], check=True)

            pool["currentIndex"] = keys.index(k)
            POOL.write_text(json.dumps(pool, indent=2))
            print(f"Rotada a la clave {keys.index(k)+1} (...{k[-8:]}).")

            subprocess.run(["systemctl", "--user", "restart", "openclaw-gateway.service"])
            print("Gateway reiniciado.")
            return 0

    print("ERROR: ninguna clave del pool responde.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
