"""Router multi-modelo: relevo de la cadena ante cuotas agotadas (modo demo)."""
import json
import subprocess
import sys

from conftest import RAIZ, entorno

ROUTER = str(RAIZ / "ai" / "router.py")


def correr(*args, **env):
    return subprocess.run([sys.executable, ROUTER, *args], capture_output=True, text=True,
                          env=entorno(JARVIS_DEMO="1", **env), timeout=30)


def test_relevo_salta_proveedores_sin_cuota():
    r = correr("--json", "hola")
    assert r.returncode == 0, r.stderr
    d = json.loads(r.stdout)
    # perfil fast: groq, groq (fallan en demo) -> gemini
    assert d["provider"] == "gemini"
    assert d["fallbacks"] == 2


def test_perfil_smart_empieza_por_codex():
    d = json.loads(correr("--json", "-p", "smart", "plan").stdout)
    assert d["provider"] == "gemini" and d["fallbacks"] == 1


def test_sin_fallos_contesta_el_primero():
    d = json.loads(correr("--json", "hola", JARVIS_DEMO_FALLAN="").stdout)
    assert d["provider"] == "groq" and d["fallbacks"] == 0


def test_todo_caido_devuelve_error():
    r = correr("hola", JARVIS_DEMO_FALLAN="codex,gemini,groq,openrouter,nvidia")
    assert r.returncode == 1
    assert "Todos los proveedores fallaron" in r.stderr


def test_status_demo():
    r = correr("--status")
    assert "MODO DEMO" in r.stdout and "smart" in r.stdout
