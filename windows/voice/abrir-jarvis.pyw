"""Acceso "Jarvis" (escritorio y menu Inicio), 8/10/2026.

Abre el chat de la ruedita; si la ruedita no esta viva, la arranca primero.
Sin PowerShell y sin consola: se lanza con pythonw y termina en un segundo.

  1. deja abrir-chat.json (el HUD lo mira 4 veces por segundo y abre el chat)
  2. mira el mutex de la bolita (Global\\JarvisHudBolita, el de bolita_unica):
     si no existe, no hay ruedita -> la arranca por su tarea programada
     (Jarvis-Hud-KeepAlive o Jarvis-Hud, la que haya) y, si no hay tarea, la
     lanza directamente con este mismo pythonw.
"""
import ctypes, json, os, subprocess, sys, time

DIR = os.path.dirname(os.path.abspath(__file__))
HUD = os.path.join(DIR, "hud.py")
ORDEN = os.path.join(DIR, "abrir-chat.json")
SIN_VENTANA = 0x08000000          # CREATE_NO_WINDOW


def ruedita_viva():
    k32 = ctypes.windll.kernel32
    for nombre in ("Global\\JarvisHudBolita", "Local\\JarvisHudBolita"):
        h = k32.OpenMutexW(0x00100000, False, nombre)     # SYNCHRONIZE
        if h:
            k32.CloseHandle(h)
            return True
    return False


def orden_abrir():
    tmp = ORDEN + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"ts": time.time(), "de": "acceso-escritorio"}, f)
    os.replace(tmp, ORDEN)


def arrancar():
    for tarea in ("Jarvis-Hud-KeepAlive", "Jarvis-Hud"):
        try:
            r = subprocess.run(["schtasks", "/run", "/tn", tarea],
                               capture_output=True, creationflags=SIN_VENTANA,
                               timeout=15)
            if r.returncode == 0:
                return
        except Exception:
            pass
    pyw = sys.executable
    if pyw.lower().endswith("python.exe"):
        pyw = pyw[:-10] + "pythonw.exe"
    subprocess.Popen([pyw, HUD], cwd=DIR, creationflags=0x00000008 | 0x00000200,
                     close_fds=True)     # DETACHED_PROCESS | NEW_PROCESS_GROUP


def main():
    viva = ruedita_viva()
    if not viva:
        arrancar()
        # el HUD ignora ordenes de mas de 30 s: se espera a que este en pie
        for _ in range(40):
            time.sleep(0.5)
            if ruedita_viva():
                break
        time.sleep(1.5)
    orden_abrir()


if __name__ == "__main__":
    main()
