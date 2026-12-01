# -*- coding: utf-8 -*-
"""JARVIS AL DIA - pone C:\\Jarvis al dia desde el servidor de casa (8/10/2026).

Pau: "estas actualizaciones se han de aplicar en todos lados". Antes cada
maquina tenia su copia (hud.py en el PC, hud-portatil.py en HP y ASUS, al ASUS
a mano...). Ahora la fuente es UNA, en el servidor (~/jarvis-control/
windows-fuente, con git), y esto la aplica en cada Windows:

  - Lo lanza la tarea Jarvis-AlDia (como Pau, pythonw directo, SIN PowerShell):
    al iniciar sesion, cada 15 min (IgnoreNew) y cuando el servidor empuja un
    despliegue (`jarvis-desplegar.sh`, schtasks /run por el tunel). Hace una
    peticion al hub (18811), compara hashes y, si no hay nada nuevo, acaba en
    menos de un segundo. No se queda vivo.
  - Solo copia lo que cambia. Antes de pisar algo guarda copia en
    C:\\Jarvis\\al-dia\\copias\\<fecha>\\.
  - NUNCA pisa un cambio hecho a mano en la maquina: si un fichero ya no es el
    que se instalo la ultima vez (o, la primera vez, es MAS NUEVO que el de la
    fuente), lo deja, lo apunta como conflicto y se lo dice al servidor.
  - Relanza solo lo que ha cambiado (ruedita y/o voz), y solo si Pau no esta
    usando el equipo (2 min sin tocar teclado/raton y la voz en reposo); si no,
    lo deja pendiente para la siguiente pasada.

  pythonw al-dia.pyw            una pasada
  pythonw al-dia.pyw --forzar-relanzar   relanza aunque Pau este activo
"""
import ctypes
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from ctypes import wintypes as wt

RAIZ = r"C:\Jarvis"
DIR = os.path.join(RAIZ, "al-dia")
INSTALADO = os.path.join(DIR, "instalado.json")
MAQUINA = os.path.join(DIR, "maquina.txt")
LOG = os.path.join(DIR, "al-dia.log")
COPIAS = os.path.join(DIR, "copias")
CONFIG = os.path.join(RAIZ, "voice", "config.json")
ESTADO_VOZ = os.path.join(RAIZ, "voice", "estado.json")
NO_VENTANA = 0x08000000
INACTIVO_MIN_S = 120


def anotar(msg):
    try:
        os.makedirs(DIR, exist_ok=True)
        if os.path.exists(LOG) and os.path.getsize(LOG) > 512 * 1024:
            os.replace(LOG, LOG + ".1")
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
    except Exception:
        pass


def leer_json(ruta, defecto=None):
    try:
        with open(ruta, encoding="utf-8-sig") as f:
            return json.load(f)
    except Exception:
        return defecto


def escribir_json(ruta, datos):
    tmp = ruta + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(datos, f, ensure_ascii=False, indent=1)
    os.replace(tmp, ruta)


def sha1(ruta):
    try:
        h = hashlib.sha1()
        with open(ruta, "rb") as f:
            for b in iter(lambda: f.read(1 << 20), b""):
                h.update(b)
        return h.hexdigest()
    except OSError:
        return None


# ------------------------------------------------------------------ #
# una sola pasada a la vez
# ------------------------------------------------------------------ #
_MUTEX = None


def unico():
    global _MUTEX
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateMutexW.restype = wt.HANDLE
    k32.CreateMutexW.argtypes = (ctypes.c_void_p, wt.BOOL, wt.LPCWSTR)
    _MUTEX = k32.CreateMutexW(None, True, "Local\\JarvisAlDia")
    return ctypes.get_last_error() != 183


# ------------------------------------------------------------------ #
# el hub
# ------------------------------------------------------------------ #
def hub_y_token():
    cfg = leer_json(CONFIG, {}) or {}
    u = cfg.get("hud_hub")
    if not u:
        base = (cfg.get("url") or "http://127.0.0.1:18830").rstrip("/")
        u = base.replace(":18830", ":18811") if ":18830" in base else base
    return u.rstrip("/"), cfg.get("token") or ""


def pedir(url, token, datos=None, timeout=20):
    cab = {"Authorization": "Bearer " + token}
    cuerpo = None
    if datos is not None:
        cuerpo = json.dumps(datos).encode()
        cab["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=cuerpo, headers=cab)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


# ------------------------------------------------------------------ #
# procesos (sin psutil ni wmic ni PowerShell)
# ------------------------------------------------------------------ #
class _PE(ctypes.Structure):
    _fields_ = [("dwSize", wt.DWORD), ("cntUsage", wt.DWORD),
                ("th32ProcessID", wt.DWORD), ("th32DefaultHeapID", ctypes.c_void_p),
                ("th32ModuleID", wt.DWORD), ("cntThreads", wt.DWORD),
                ("th32ParentProcessID", wt.DWORD), ("pcPriClassBase", ctypes.c_long),
                ("dwFlags", wt.DWORD), ("szExeFile", ctypes.c_wchar * 260)]


class _US(ctypes.Structure):
    _fields_ = [("Length", wt.USHORT), ("MaximumLength", wt.USHORT),
                ("Buffer", ctypes.c_void_p)]


def _k32():
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateToolhelp32Snapshot.restype = wt.HANDLE
    k.CreateToolhelp32Snapshot.argtypes = (wt.DWORD, wt.DWORD)
    k.Process32FirstW.argtypes = (wt.HANDLE, ctypes.POINTER(_PE))
    k.Process32NextW.argtypes = (wt.HANDLE, ctypes.POINTER(_PE))
    k.OpenProcess.restype = wt.HANDLE
    k.OpenProcess.argtypes = (wt.DWORD, wt.BOOL, wt.DWORD)
    k.CloseHandle.argtypes = (wt.HANDLE,)
    k.TerminateProcess.argtypes = (wt.HANDLE, wt.UINT)
    return k


def linea_de(pid):
    k = _k32()
    h = k.OpenProcess(0x1000, False, pid)        # QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        nt = ctypes.WinDLL("ntdll")
        nt.NtQueryInformationProcess.argtypes = (wt.HANDLE, wt.ULONG, ctypes.c_void_p,
                                                 wt.ULONG, ctypes.POINTER(wt.ULONG))
        buf = ctypes.create_string_buffer(16384)
        ret = wt.ULONG()
        if nt.NtQueryInformationProcess(h, 60, buf, len(buf), ctypes.byref(ret)) != 0:
            return ""
        us = _US.from_buffer(buf)
        return ctypes.wstring_at(us.Buffer, us.Length // 2) if us.Buffer else ""
    finally:
        k.CloseHandle(h)


def procesos_con(trozo):
    """[(pid, linea)] de los python*.exe cuya linea de ordenes lleva `trozo`."""
    k = _k32()
    snap = k.CreateToolhelp32Snapshot(2, 0)
    out = []
    pe = _PE()
    pe.dwSize = ctypes.sizeof(_PE)
    ok = k.Process32FirstW(snap, ctypes.byref(pe))
    while ok:
        if pe.szExeFile.lower().startswith("python"):
            ln = linea_de(pe.th32ProcessID)
            if trozo.lower() in ln.lower():
                out.append((pe.th32ProcessID, ln))
        ok = k.Process32NextW(snap, ctypes.byref(pe))
    k.CloseHandle(snap)
    return out


def matar(pid):
    k = _k32()
    h = k.OpenProcess(0x0001, False, pid)        # PROCESS_TERMINATE
    if not h:
        return False
    try:
        return bool(k.TerminateProcess(h, 0))
    finally:
        k.CloseHandle(h)


def segundos_inactivo():
    class LII(ctypes.Structure):
        _fields_ = [("cbSize", wt.UINT), ("dwTime", wt.DWORD)]
    lii = LII()
    lii.cbSize = ctypes.sizeof(LII)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(lii)):
        return 0
    return (ctypes.windll.kernel32.GetTickCount() - lii.dwTime) / 1000.0


def pau_ocupado():
    est = (leer_json(ESTADO_VOZ, {}) or {}).get("estado", "dormido")
    try:        # un estado.json viejo (voz caida a media escucha) no cuenta
        if time.time() - os.path.getmtime(ESTADO_VOZ) > 300:
            est = "dormido"
    except OSError:
        pass
    if est in ("escuchando", "pensando", "hablando"):
        return f"la voz esta {est}"
    s = segundos_inactivo()
    if s < INACTIVO_MIN_S:
        return f"Pau activo hace {s:.0f} s"
    return ""


def schtasks_run(tarea):
    if not tarea:
        return False
    try:
        r = subprocess.run(["schtasks", "/run", "/tn", tarea], capture_output=True,
                           timeout=20, creationflags=NO_VENTANA)
        return r.returncode == 0
    except Exception as e:
        anotar(f"schtasks /run {tarea}: {e}")
        return False


def relanzar(que, ajustes):
    """Relanza la ruedita o la voz. Devuelve texto para el informe."""
    if que == "hud":
        vivos = procesos_con("voice\\hud.py")
        for pid, _ in vivos:
            matar(pid)
        time.sleep(1.5)
        if schtasks_run(ajustes.get("tarea_hud")):
            return f"ruedita relanzada ({len(vivos)} parada/s, tarea)"
        py = ajustes.get("pythonw") or sys.executable
        subprocess.Popen([py, os.path.join(RAIZ, "voice", "hud.py")],
                         cwd=os.path.join(RAIZ, "voice"), creationflags=0x00000008)
        return f"ruedita relanzada ({len(vivos)} parada/s, directa)"
    if que == "voz":
        # 8/10/2026: la voz es jarvis_live.py (tiempo real); jarvis_voice.py
        # queda como version anterior. Se para la que este viva y se relanza
        # por la tarea del equipo (que ya lanza pythonw jarvis_live.py).
        vivos = procesos_con("voice\\jarvis_voice.py") + procesos_con("voice\\jarvis_live.py")
        for pid, _ in vivos:
            matar(pid)
        # El supervisor de cada equipo (Jarvis-Voz.ps1 / Jarvis-Voice.ps1) la
        # vuelve a levantar; si en 25 s no lo ha hecho, se lanza su tarea.
        for _ in range(25):
            time.sleep(1)
            if procesos_con("voice\\jarvis_voice.py") or procesos_con("voice\\jarvis_live.py"):
                return f"voz relanzada ({len(vivos)} parada/s, supervisor)"
        schtasks_run(ajustes.get("tarea_voz"))
        return f"voz relanzada ({len(vivos)} parada/s, tarea)"
    return ""


# ------------------------------------------------------------------ #
# la pasada
# ------------------------------------------------------------------ #
def pasada(forzar_relanzar=False):
    maquina = ""
    try:
        maquina = open(MAQUINA, encoding="utf-8").read().strip().lower()
    except OSError:
        pass
    if not maquina:
        anotar("sin maquina.txt: no se que equipo soy")
        return
    hub, token = hub_y_token()
    q = urllib.parse.urlencode({"equipo": maquina})
    try:
        man = json.loads(pedir(f"{hub}/despliegue/manifiesto?{q}", token))
    except Exception as e:
        anotar(f"sin manifiesto ({hub}): {type(e).__name__}: {e}")
        return
    inst = leer_json(INSTALADO, {}) or {}
    previos = inst.get("ficheros") or {}
    pendientes = set(inst.get("pendiente_relanzar") or [])
    forzados = set(man.get("forzar") or [])
    cambiados, conflictos, errores = [], [], []
    marca = time.strftime("%Y%m%d-%H%M%S")
    for ruta, info in sorted((man.get("ficheros") or {}).items()):
        if ".." in ruta.replace("\\", "/").split("/"):
            continue
        destino = os.path.join(RAIZ, *ruta.split("/"))
        local = sha1(destino)
        if local == info["sha1"]:
            previos[ruta] = local
            continue
        anterior = previos.get(ruta)
        if local is not None and ruta not in forzados and "*" not in forzados:
            if anterior is not None and local != anterior:
                conflictos.append({"ruta": ruta, "motivo": "cambiado a mano en la maquina",
                                   "local": local})
                continue
            if anterior is None:
                try:
                    mt = os.path.getmtime(destino)
                except OSError:
                    mt = 0
                if mt > float(info.get("mtime") or 0) + 60:
                    conflictos.append({"ruta": ruta, "local": local,
                                       "motivo": "en la maquina es MAS NUEVO que en la fuente"})
                    continue
        try:
            datos = pedir(f"{hub}/despliegue/fichero?" + urllib.parse.urlencode(
                {"equipo": maquina, "ruta": ruta}), token, timeout=60)
            if hashlib.sha1(datos).hexdigest() != info["sha1"]:
                raise ValueError("hash no cuadra")
            os.makedirs(os.path.dirname(destino), exist_ok=True)
            if local is not None:
                copia = os.path.join(COPIAS, marca, *ruta.split("/"))
                os.makedirs(os.path.dirname(copia), exist_ok=True)
                shutil.copy2(destino, copia)
            nuevo = destino + ".al-dia-nuevo"
            with open(nuevo, "wb") as f:
                f.write(datos)
            os.replace(nuevo, destino)
            previos[ruta] = info["sha1"]
            cambiados.append(ruta)
            anotar(f"actualizado {ruta}")
        except Exception as e:
            errores.append(f"{ruta}: {type(e).__name__}: {e}")
            anotar(f"ERROR {ruta}: {e}")
    ajustes = leer_json(os.path.join(RAIZ, "voice", "equipo.json"), {}) or {}
    for que, rutas in (man.get("relanzar") or {}).items():
        if any(r in cambiados for r in rutas):
            pendientes.add(que)
    relanzado = []
    for que in sorted(pendientes):
        motivo = "" if forzar_relanzar else pau_ocupado()
        if motivo:
            anotar(f"{que}: relanzar pendiente ({motivo})")
            continue
        try:
            relanzado.append(relanzar(que, ajustes))
            pendientes.discard(que)
        except Exception as e:
            errores.append(f"relanzar {que}: {e}")
    todo_ok = not conflictos and not errores
    inst = {"version": man.get("version") if todo_ok else inst.get("version"),
            "version_ofrecida": man.get("version"), "ficheros": previos,
            "pendiente_relanzar": sorted(pendientes), "ts": time.strftime("%Y-%m-%dT%H:%M:%S")}
    escribir_json(INSTALADO, inst)
    informe = {"equipo": maquina, "version": inst["version"],
               "version_ofrecida": man.get("version"), "al_dia": todo_ok,
               "cambiados": cambiados, "conflictos": conflictos, "errores": errores,
               "pendiente_relanzar": sorted(pendientes), "relanzado": relanzado,
               "hashes": {r: sha1(os.path.join(RAIZ, *r.split("/")))
                          for r in (man.get("ficheros") or {})}}
    try:
        pedir(f"{hub}/despliegue/estado", token, informe)
    except Exception as e:
        anotar(f"no pude informar: {e}")
    if cambiados or conflictos or errores or relanzado:
        anotar(f"pasada v{man.get('version')}: {len(cambiados)} cambiados, "
               f"{len(conflictos)} conflictos, {len(errores)} errores, relanzado={relanzado}")


if __name__ == "__main__":
    if os.name != "nt" or not unico():
        sys.exit(0)
    try:
        pasada("--forzar-relanzar" in sys.argv)
    except Exception as e:
        anotar(f"fallo: {type(e).__name__}: {e}")
