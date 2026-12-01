"""El recorrido de demo.sh tiene que funcionar entero sin hardware, claves ni red."""
import subprocess

from conftest import RAIZ


def test_demo_completa():
    r = subprocess.run(["bash", str(RAIZ / "demo.sh")], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    assert "[SECRETO]" in r.stdout
    assert "SIMULACRO: PULSARIA" in r.stdout
    assert "comando=VOL_SUBIR" in r.stdout
    assert '"fallbacks": 2' in r.stdout
