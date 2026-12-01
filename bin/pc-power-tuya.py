#!/usr/bin/env python3
"""Controla el PC a traves de la placa Tuya (Smart Life) SIN esperas.

API "legacy" de Smart Life: solo email + contrasena, sin portal de desarrollador
ni Local Key. Para que el encendido sea instantaneo se cachea en disco tanto el
token de sesion como el id del dispositivo, y el on/off se manda con
device_control (endpoint de control), que NO dispara los rate-limits de login
(180s) ni de discovery (1020s) de Tuya.

Credenciales via entorno (o inyectadas desde openclaw.json por wake-pc.sh):
  TUYA_APP_USER  TUYA_APP_PASS  TUYA_APP_COUNTRY(=34)  TUYA_APP_BIZ(=smart_life)

Uso:
  pc-power-tuya.py list             (re)descubre y cachea dispositivos
  pc-power-tuya.py on   [nombre]    enciende (turnOnOff on)
  pc-power-tuya.py off  [nombre]
  pc-power-tuya.py pulse[nombre]    off->on (pulsar el boton de power)
  pc-power-tuya.py status [nombre]
"""
import json
import os
import sys
import time

import requests
from tuyaha import TuyaApi
from tuyaha.tuyaapi import SESSION

SESS_CACHE = os.path.expanduser("~/.openclaw/tuya-session.json")
DEV_CACHE = os.path.expanduser("~/.openclaw/tuya-devices.json")
OPENCLAW_CFG = os.path.expanduser("~/.openclaw/openclaw.json")


def _cfg_env():
    """Lee el bloque env de openclaw.json (fallback si no hay vars de entorno).

    Jarvis ejecuta comandos sin exportar TUYA_APP_*; asi el script siempre puede
    reautenticar aunque caduque la cache, sin depender del entorno del gateway.
    """
    try:
        return (lambda _e: {**{_k: _v for _k, _v in _e.items() if isinstance(_v, str)}, **(_e.get("vars") or {})})(json.load(open(OPENCLAW_CFG)).get("env") or {})  # OpenClaw 9.x: env.vars
    except (OSError, ValueError):
        return {}


_CFG = _cfg_env()


def _get(key, default=None):
    return os.environ.get(key) or _CFG.get(key) or default


USER = _get("TUYA_APP_USER")
PASS = _get("TUYA_APP_PASS")
COUNTRY = _get("TUYA_APP_COUNTRY", "34")
BIZ = _get("TUYA_APP_BIZ", "smart_life")


def _save_session():
    try:
        json.dump(
            {
                "accessToken": SESSION.accessToken,
                "refreshToken": SESSION.refreshToken,
                "expireTime": SESSION.expireTime,
                "region": SESSION.region,
            },
            open(SESS_CACHE, "w"),
        )
        os.chmod(SESS_CACHE, 0o600)
    except OSError:
        pass


def _load_session():
    try:
        d = json.load(open(SESS_CACHE))
    except (OSError, ValueError):
        return False
    if not d.get("accessToken") or d.get("expireTime", 0) <= int(time.time()) + 120:
        return False
    SESSION.accessToken = d["accessToken"]
    SESSION.refreshToken = d.get("refreshToken")
    SESSION.expireTime = d["expireTime"]
    SESSION.region = d.get("region", "eu")
    return True


def _save_devices(api):
    devs = [
        {"id": d.object_id(), "name": d.name(), "type": d.object_type()}
        for d in api.get_all_devices()
    ]
    try:
        json.dump(devs, open(DEV_CACHE, "w"))
    except OSError:
        pass
    return devs


def _load_devices():
    try:
        return json.load(open(DEV_CACHE))
    except (OSError, ValueError):
        return None


def _full_login():
    if not USER or not PASS:
        sys.exit("Faltan TUYA_APP_USER / TUYA_APP_PASS y no hay sesion cacheada valida.")
    api = TuyaApi()
    api.init(USER, PASS, COUNTRY, BIZ)  # crea _requestSession + login + discovery
    _save_session()
    _save_devices(api)
    return api


def _fast_api():
    """Devuelve un TuyaApi con token cacheado y sesion HTTP lista, sin login/discovery."""
    if not _load_session():
        return None
    api = TuyaApi()
    api._requestSession = requests.Session()
    return api


def _pick_id(devices, name):
    switches = [d for d in devices if d.get("type") == "switch"] or devices
    if name:
        for d in switches:
            if name.lower() in d["name"].lower():
                return d
        sys.exit(f"No hay dispositivo que empareje '{name}'.")
    for key in ("pc", "ordenador", "ordenata", "torre", "power"):
        for d in switches:
            if key in d["name"].lower():
                return d
    if len(switches) == 1:
        return switches[0]
    sys.exit("Varios dispositivos; indica el nombre. Usa 'list' para verlos.")


def _control(api, dev_id, on):
    ok, resp = api.device_control(dev_id, "turnOnOff", {"value": "1" if on else "0"})
    return ok


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "list"
    name = sys.argv[2] if len(sys.argv) > 2 else None

    # 'list' fuerza descubrimiento (login/discovery) y refresca la cache.
    if cmd == "list":
        api = _fast_api()
        try:
            if api is None:
                raise RuntimeError("sin sesion")
            devs = _save_devices(api) if api.get_all_devices() else None
            if not devs:
                raise RuntimeError("cache vacia")
        except Exception:
            api = _full_login()
            devs = _load_devices()
        for d in devs:
            print(f"- {d['name']} | tipo={d['type']} | id={d['id']}")
        return

    devices = _load_devices()
    api = _fast_api()
    if api is None or devices is None:
        api = _full_login()
        devices = _load_devices()

    dev = _pick_id(devices, name)
    dev_id = dev["id"]

    if cmd == "on":
        print(("ON -> " if _control(api, dev_id, True) else "FALLO ON -> ") + dev["name"])
    elif cmd == "off":
        print(("OFF -> " if _control(api, dev_id, False) else "FALLO OFF -> ") + dev["name"])
    elif cmd == "pulse":
        _control(api, dev_id, False)
        time.sleep(1.2)
        print(("PULSO -> " if _control(api, dev_id, True) else "FALLO PULSO -> ") + dev["name"])
    elif cmd == "status":
        # QueryDevice tiene rate-limit de 180s en Tuya; si salta, no reventamos.
        try:
            ok, resp = api.device_control(dev_id, "QueryDevice", namespace="query")
            state = resp["payload"]["data"]["state"]
            print(f"{dev['name']} = {'ON' if state in (True, 'true', '1', 1) else 'OFF'}")
        except Exception as e:
            print(f"{dev['name']} = (estado no disponible: {type(e).__name__})")
    else:
        sys.exit(f"Comando desconocido: {cmd}")


if __name__ == "__main__":
    main()
