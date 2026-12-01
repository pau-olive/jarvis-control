#!/usr/bin/env python3
# correo_api.py — El motor de correo de Jarvis: Gmail por API OAuth.
#
# Por que por API y no por IMAP: las cuentas de Google con 2FA no aceptan la
# contrasena normal por IMAP, y las de aplicacion son un parche. Con OAuth cada
# cuenta da un refresh_token propio que va al llavero y se puede revocar desde
# la propia cuenta de Google en 10 segundos, sin tocar la contrasena de Pau.
#
# Donde vive todo:  el llavero (bin/llavero.sh), NUNCA en este fichero.
#   correo.oauth-cliente   el client_id/client_secret de la app de escritorio
#   correo.<alias>         {"email": "...", "refresh_token": "..."}
#
# Un solo cliente OAuth sirve para las 5 cuentas: cada una se autoriza aparte y
# guarda su propio refresh_token. Revocar una no afecta a las demas.
#
# Permiso pedido: gmail.modify — leer, buscar, enviar, marcar, archivar y
# etiquetar. NO permite el borrado permanente saltandose la papelera: lo que
# Jarvis tire va a la papelera y Pau lo puede recuperar 30 dias. Es a proposito.

import base64
import hashlib
import json
import os
import re
import secrets
import subprocess
import sys
import time
from email.message import EmailMessage

import requests

LLAVERO = os.path.join(os.environ.get("JC_HOME", os.path.expanduser("~/jarvis-control")), "bin/llavero.sh")
SCOPE = "https://www.googleapis.com/auth/gmail.modify"
API = "https://gmail.googleapis.com/gmail/v1/users/me"
TOKEN_URL = "https://oauth2.googleapis.com/token"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
# Cliente de escritorio: Google acepta cualquier puerto de loopback como
# redireccion. El servidor es headless, asi que Pau autoriza en el navegador de
# su PC, la pagina final no carga (normal) y pega la URL de la barra: el codigo
# viene dentro. Es el flujo estandar para maquinas sin navegador desde que
# Google apago el modo "oob" en 2022.
REDIRECT = "http://localhost:8765"


class ErrorCorreo(Exception):
    pass


# ---------------------------------------------------------------- llavero ---

def llavero_leer(clave):
    r = subprocess.run([LLAVERO, "leer", clave], capture_output=True, text=True)
    if r.returncode != 0:
        return None
    return r.stdout.strip() or None


def llavero_guardar(clave, valor):
    r = subprocess.run([LLAVERO, "guardar", clave, valor],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise ErrorCorreo(f"no se pudo guardar '{clave}' en el llavero: {r.stderr.strip()}")


def llavero_servicios():
    r = subprocess.run([LLAVERO, "lista"], capture_output=True, text=True)
    if r.returncode != 0:
        return []
    fuera = []
    for linea in r.stdout.splitlines():
        m = re.match(r"^(\S+)\s+\S+\s+\d+\s*$", linea)
        if m and m.group(1) != "SERVICIO":
            fuera.append(m.group(1))
    return fuera


def cuentas():
    """Los alias de correo dados de alta, por orden alfabetico."""
    return sorted(s.split(".", 1)[1] for s in llavero_servicios()
                  if s.startswith("correo.") and s != "correo.oauth-cliente")


def cliente_oauth():
    """client_id y client_secret de la app de escritorio."""
    crudo = llavero_leer("correo.oauth-cliente")
    if not crudo:
        raise ErrorCorreo(
            "no hay cliente OAuth en el llavero.\n"
            "Arreglalo con:  correo.sh cliente <ruta del client_secret_*.json>")
    d = json.loads(crudo)
    d = d.get("installed") or d.get("web") or d
    return d["client_id"], d["client_secret"]


def cuenta(alias):
    crudo = llavero_leer(f"correo.{alias}")
    if not crudo:
        disponibles = ", ".join(cuentas()) or "ninguna todavia"
        raise ErrorCorreo(f"la cuenta '{alias}' no esta dada de alta. Hay: {disponibles}")
    return json.loads(crudo)


# ------------------------------------------------------------ autorizacion ---

def _pkce():
    verificador = base64.urlsafe_b64encode(secrets.token_bytes(40)).rstrip(b"=").decode()
    reto = base64.urlsafe_b64encode(
        hashlib.sha256(verificador.encode()).digest()).rstrip(b"=").decode()
    return verificador, reto


def url_autorizacion(verificador_reto):
    cid, _ = cliente_oauth()
    from urllib.parse import urlencode
    return AUTH_URL + "?" + urlencode({
        "client_id": cid,
        "redirect_uri": REDIRECT,
        "response_type": "code",
        "scope": SCOPE,
        # offline + consent son los dos que hacen que Google suelte el
        # refresh_token. Sin prompt=consent, la segunda vez que autorizas la
        # misma cuenta NO te lo devuelve y el alta se queda coja.
        "access_type": "offline",
        "prompt": "consent",
        "code_challenge": verificador_reto,
        "code_challenge_method": "S256",
    })


def canjear_codigo(codigo, verificador):
    cid, csec = cliente_oauth()
    r = requests.post(TOKEN_URL, data={
        "client_id": cid, "client_secret": csec, "code": codigo,
        "code_verifier": verificador, "grant_type": "authorization_code",
        "redirect_uri": REDIRECT,
    }, timeout=30)
    if r.status_code != 200:
        raise ErrorCorreo(f"Google rechazo el codigo: {_explica(r)}")
    d = r.json()
    if "refresh_token" not in d:
        raise ErrorCorreo(
            "Google no ha devuelto refresh_token. Suele pasar si la cuenta ya\n"
            "tenia la app autorizada. Quitala en myaccount.google.com/permissions\n"
            "y vuelve a autorizar.")
    return d["refresh_token"], d["access_token"]


def extraer_codigo(pegado):
    """Acepta la URL entera de la barra del navegador, o el codigo suelto."""
    pegado = pegado.strip()
    if "code=" in pegado:
        from urllib.parse import urlparse, parse_qs
        q = parse_qs(urlparse(pegado).query)
        if "error" in q:
            raise ErrorCorreo(f"Google devolvio un error: {q['error'][0]}")
        if "code" in q:
            return q["code"][0]
    if pegado.startswith("4/"):
        return pegado
    raise ErrorCorreo("no encuentro el codigo ahi dentro. Pega la URL entera de la barra.")


# ------------------------------------------------------------------ tokens ---

_cache = {}


def acceso(alias):
    """Un access_token fresco. Se cachea en memoria mientras dure el proceso."""
    ahora = time.time()
    if alias in _cache and _cache[alias][1] > ahora + 60:
        return _cache[alias][0]
    c = cuenta(alias)
    cid, csec = cliente_oauth()
    r = requests.post(TOKEN_URL, data={
        "client_id": cid, "client_secret": csec,
        "refresh_token": c["refresh_token"], "grant_type": "refresh_token",
    }, timeout=30)
    if r.status_code != 200:
        raise ErrorCorreo(
            f"no se pudo renovar el acceso de '{alias}' ({c.get('email','?')}): {_explica(r)}\n"
            f"Si dice invalid_grant, el permiso se ha revocado o ha caducado:\n"
            f"vuelve a autorizar con  correo.sh alta {alias}")
    d = r.json()
    _cache[alias] = (d["access_token"], ahora + d.get("expires_in", 3600))
    return d["access_token"]


def _explica(r):
    try:
        d = r.json()
        msg = d.get("error_description") or d.get("error") or r.text
        if isinstance(msg, dict):
            msg = msg.get("message", str(msg))
        if "admin_policy_enforced" in r.text:
            msg += ("\n  -> El administrador del dominio bloquea las apps de terceros."
                    "\n     Esta cuenta no se puede usar por API; tira de IMAP.")
        return f"HTTP {r.status_code}: {msg}"
    except Exception:
        return f"HTTP {r.status_code}: {r.text[:300]}"


def _api(alias, metodo, ruta, **kw):
    r = requests.request(metodo, API + ruta, timeout=60,
                         headers={"Authorization": f"Bearer {acceso(alias)}"}, **kw)
    if r.status_code >= 400:
        raise ErrorCorreo(f"Gmail respondio mal a {ruta}: {_explica(r)}")
    return r.json() if r.content else {}


# --------------------------------------------------------------- consultas ---

def perfil(alias):
    return _api(alias, "GET", "/profile")


def _cabecera(msg, nombre):
    for h in msg.get("payload", {}).get("headers", []):
        if h["name"].lower() == nombre.lower():
            return h["value"]
    return ""


def listar(alias, consulta="in:inbox", n=15):
    d = _api(alias, "GET", "/messages",
             params={"q": consulta, "maxResults": n})
    fuera = []
    for m in d.get("messages", []):
        full = _api(alias, "GET", f"/messages/{m['id']}",
                    params={"format": "metadata",
                            "metadataHeaders": ["From", "Subject", "Date"]})
        fuera.append({
            "id": m["id"],
            "de": _cabecera(full, "From"),
            "asunto": _cabecera(full, "Subject"),
            "fecha": _cabecera(full, "Date"),
            "no_leido": "UNREAD" in full.get("labelIds", []),
            "resumen": full.get("snippet", ""),
        })
    return fuera


def _texto(payload):
    """Saca el cuerpo en texto plano, bajando por las partes del MIME."""
    if payload.get("mimeType") == "text/plain" and payload.get("body", {}).get("data"):
        return base64.urlsafe_b64decode(payload["body"]["data"]).decode("utf-8", "replace")
    for parte in payload.get("parts", []) or []:
        t = _texto(parte)
        if t:
            return t
    # Sin texto plano: nos quedamos con el HTML desnudo antes que con nada.
    if payload.get("mimeType") == "text/html" and payload.get("body", {}).get("data"):
        html = base64.urlsafe_b64decode(payload["body"]["data"]).decode("utf-8", "replace")
        return re.sub(r"<[^>]+>", " ", re.sub(r"(?is)<(script|style).*?</\1>", " ", html))
    return ""


def leer(alias, msg_id):
    m = _api(alias, "GET", f"/messages/{msg_id}", params={"format": "full"})
    return {
        "id": msg_id,
        "de": _cabecera(m, "From"), "para": _cabecera(m, "To"),
        "asunto": _cabecera(m, "Subject"), "fecha": _cabecera(m, "Date"),
        "etiquetas": m.get("labelIds", []),
        "cuerpo": re.sub(r"\n{3,}", "\n\n", _texto(m.get("payload", {}))).strip(),
    }


def enviar(alias, para, asunto, cuerpo, responder_a=None):
    c = cuenta(alias)
    msg = EmailMessage()
    msg["To"] = para
    msg["From"] = c["email"]
    msg["Subject"] = asunto
    msg.set_content(cuerpo)
    cuerpo_api = {"raw": base64.urlsafe_b64encode(msg.as_bytes()).decode()}
    if responder_a:
        orig = _api(alias, "GET", f"/messages/{responder_a}",
                    params={"format": "metadata", "metadataHeaders": ["Message-ID"]})
        cuerpo_api["threadId"] = orig["threadId"]
    return _api(alias, "POST", "/messages/send", json=cuerpo_api)


def etiquetar(alias, msg_id, anadir=(), quitar=()):
    return _api(alias, "POST", f"/messages/{msg_id}/modify",
                json={"addLabelIds": list(anadir), "removeLabelIds": list(quitar)})
