"""Hub del movil: arranca con solo stdlib, contesta /health y exige token desde fuera."""
import json
import subprocess
import sys
import time
import urllib.request

import pytest

from conftest import RAIZ, entorno, puerto_libre


@pytest.fixture
def hub(tmp_path):
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / "voice-token").write_text("token-de-prueba")
    puerto = puerto_libre()
    p = subprocess.Popen([sys.executable, str(RAIZ / "movil-hub" / "movil-hub.py")],
                         env=entorno(JC_HOME=tmp_path, MOVIL_HUB_PORT=puerto),
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    url = f"http://127.0.0.1:{puerto}"
    for _ in range(50):
        try:
            urllib.request.urlopen(url + "/health", timeout=1)
            break
        except OSError:
            time.sleep(0.1)
    yield url
    p.terminate()
    p.wait(5)


def test_health(hub):
    d = json.load(urllib.request.urlopen(hub + "/health", timeout=5))
    assert d["ok"] is True and d["moviles"] == []


def test_panel_local(hub):
    d = json.load(urllib.request.urlopen(hub + "/panel", timeout=10))
    assert isinstance(d, dict)


def test_ruta_desconocida(hub):
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(hub + "/no-existe", timeout=5)
    assert e.value.code == 404
