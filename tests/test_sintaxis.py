"""Todo el codigo del repo tiene que, como minimo, compilar."""
import py_compile
import subprocess

import pytest

from conftest import RAIZ

PY = sorted(p for p in RAIZ.rglob("*.py*") if p.suffix in (".py", ".pyw") and "tests" not in p.parts)
SH = sorted(p for p in RAIZ.rglob("*") if p.is_file() and p.suffix not in (".py", ".pyw", ".ps1", ".md", ".json", ".ico", ".png", ".xml", ".vbs", ".conf")
            and ".git" not in p.parts and p.read_bytes()[:40].startswith(b"#!") and b"sh" in p.read_bytes()[:40])


@pytest.mark.parametrize("ruta", PY, ids=lambda p: str(p.relative_to(RAIZ)))
def test_python_compila(ruta, tmp_path):
    py_compile.compile(str(ruta), cfile=str(tmp_path / "x.pyc"), doraise=True)


@pytest.mark.parametrize("ruta", SH, ids=lambda p: str(p.relative_to(RAIZ)))
def test_shell_sintaxis(ruta):
    r = subprocess.run(["bash", "-n", str(ruta)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
