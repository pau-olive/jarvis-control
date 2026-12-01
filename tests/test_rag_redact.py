"""El RAG nunca debe indexar secretos: `redact` los tapa antes de guardar nada."""
import subprocess
import sys

import pytest

from conftest import RAIZ

RAG = str(RAIZ / "rag" / "rag.py")


def redact(texto):
    r = subprocess.run([sys.executable, RAG, "redact"], input=texto, capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return r.stdout


@pytest.mark.parametrize("secreto", [
    "sk" + "-ant-api03-" + "A" * 30,
    "gh" + "p_" + "b" * 36,
    "AIza" + "C" * 35,
    "123456789:AA" + "d" * 33,
    "-----BEGIN " + "OPENSSH PRIVATE KEY-----",
])
def test_tapa_claves_conocidas(secreto):
    salida = redact(f"la clave es {secreto} y ya")
    assert secreto not in salida
    assert "[SECRETO]" in salida


def test_tapa_clave_valor():
    assert "hunter2xyz" not in redact("password=hunter2xyz")


def test_deja_el_texto_normal():
    texto = "El PC se enciende por Wake-on-LAN y, si no responde, por la placa Tuya."
    assert redact(texto).strip() == texto
