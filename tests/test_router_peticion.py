"""Router de peticiones: la capa lexica decide sin modelo y sin red."""
import json
import subprocess
import sys

import pytest

from conftest import RAIZ, entorno

SCRIPT = str(RAIZ / "bin" / "router-peticion.py")


def enruta(texto, tmp_path):
    # Ollama apuntando a un puerto cerrado: tiene que degradar a "normal", nunca romper.
    r = subprocess.run([sys.executable, SCRIPT, texto], capture_output=True, text=True, timeout=60,
                       env=entorno(ROUTER_OLLAMA="http://127.0.0.1:9/api/chat", ROUTER_ESTADO=tmp_path))
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


@pytest.mark.parametrize("frase,comando", [
    ("sube el volumen", "VOL_SUBIR"),
    ("baja el volumen", "VOL_BAJAR"),
])
def test_ordenes_directas(frase, comando, tmp_path):
    d = enruta(frase, tmp_path)
    assert d["clase"] == "directo"
    assert d["comando"] == comando


def test_sin_modelo_cae_a_normal(tmp_path):
    d = enruta("analiza por que el proxy devuelve 429 y arreglalo", tmp_path)
    assert d["clase"] == "normal"
    assert d["modelo"]
