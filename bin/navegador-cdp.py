#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Camino RAPIDO al Chrome de Pau (y al de Jarvis): CDP directo, sin la CLI.

POR QUE EXISTE (28/09/2026)

  `navegador.sh` conduce el navegador llamando a `openclaw browser ...`. Esa CLI
  tarda ~5 s por orden, y tarda lo mismo en el Chrome de Pau que en el de
  Jarvis: medido hoy en el PC real, `tabs` costo 4,0-5,0 s en LOS DOS perfiles.
  O sea que el "7 s contra 22 ms" que estaba escrito en que-navegador.py NO era
  "su Chrome contra el de Jarvis": era "la CLI contra CDP directo". El peaje lo
  cobra la herramienta, no el navegador de Pau.

  Aqui se habla CDP a pelo, que es lo que ya hacen reflejo-cdp.py y
  tarea-youtube-cdp.sh contra el Chrome de Jarvis. Medido hoy contra el Chrome
  PERSONAL de Pau: evaluate 1,0 ms, arbol de accesibilidad 145 ms, navegar
  42 ms. Entre 35 y 5.000 veces menos que por la CLI.

COMO SE LLEGA A SU CHROME (esto es lo que nadie sabia)

  La extension de OpenClaw que vive en su Chrome esta emparejada con un relay
  que el propio OpenClaw levanta en 127.0.0.1:18799. Ese relay NO es solo un
  tunel privado: publica un endpoint CDP de navegador completo en
  ws://127.0.0.1:18799/cdp, autenticado con el secreto de
  ~/.openclaw/credentials/browser-extension-relay.secret (Basic auth, o
  ?token=). Es exactamente la misma forma que el 19222 del Chrome de Jarvis,
  solo que con llave.

  El token se LEE del fichero en cada ejecucion: OpenClaw lo rota y dejarlo
  escrito aqui seria una averia silenciosa dentro de unos meses.

LIMITE QUE ES UNA VENTAJA
  Por el relay solo se ven las pestanas que la extension ha COMPARTIDO (las del
  grupo naranja "OpenClaw"). Las demas pestanas de Pau son invisibles desde
  aqui: no se pueden leer ni tocar. Para trabajar en una pagina nueva hay que
  abrirla (`navegador.sh --suyo open <url>`), que es lo que la mete en el grupo.

HIGIENE DE CONTEXTO (28/09/2026) - DETRAS DE UN INTERRUPTOR, APAGADO

  Con JARVIS_NAV_HIGIENE=1, `tabs`, `leer` y `evaluar` contra el Chrome de
  Jarvis anteponen un aviso cuando la pestana no la ha abierto esta misma
  tarea, y `navegar` apunta lo que si ha abierto. Sin esa variable no hacen
  nada distinto. Ver var/mejoras/aplicado-higiene-navegador-2026-09-28.md.

LO QUE NO SE HACE, A PROPOSITO
  NO se llama a `Runtime.enable`. Es la unica huella que una web puede medir de
  todo esto (multiplica x4 el coste de console.log, la misma senal que tiene una
  pagina con DevTools abierto, y hay sitios que la miran). `Runtime.evaluate`,
  `Accessibility.getFullAXTree`, `DOM.*` e `Input.*` funcionan sin habilitar el
  dominio. Si algun dia hace falta escuchar la consola, que sea solo entonces y
  solo en el Chrome de Jarvis.

ACCIONES POR CDP (28/09/2026) - DETRAS DE UN INTERRUPTOR, APAGADO POR DEFECTO

  `pulsar`, `escribir` y `rellenar` SOLO funcionan con JARVIS_NAV_CDP_ACCIONES=1
  en el entorno. Sin esa variable se niegan y no tocan nada: el camino de
  siempre (snapshot de la CLI + `click eN`) sigue siendo el unico que actua.
  Se aplico sin desplegar, a peticion de Pau.

  Verificado el 28/09/2026 (var/mejoras/verificado-cdp-pulsar-escribir-*.md):
  pulsar 6.023 -> 198 ms (30x), escribir 6.350 -> 220 ms (29x), rellenar
  12.494 -> 214 ms (58x), con 30/30 aciertos de elemento frente a 23/30 del
  camino actual (cuyas `ref` caducan solas) y CERO llamadas a la CLI.

  El mapeo (rol, nombre, nth) -> backendDOMNodeId sale de
  `Accessibility.getFullAXTree`, que ya trae `backendDOMNodeId` en cada nodo:
  36 ms en una pagina ligera, 772 ms en un articulo de Wikipedia, y encuentra
  el 100 % (139/139) de lo accionable que da el snapshot de la CLI. Es el MISMO
  arbol de accesibilidad que usa la CLI, asi que los nombres coinciden por
  construccion (no es el caso del lector del DOM, que solo coincidia un 92 %).

  Se actua con `Input.dispatchMouseEvent` sobre el centro de `DOM.getBoxModel`,
  NO con `callFunctionOn(this.click())` como hace reflejo-cdp.py: medido, el
  `.click()` de JavaScript da `isTrusted:false` y eso seria una regresion para
  LinkedIn. `Input.*` lo conserva en `true`, igual que el camino actual.

  REPLIEGUE: si el elemento no aparece en el mapa AX se sale con el codigo 3 y
  una linea `REPLIEGUE <json>` SIN HABER TOCADO LA PAGINA, para que
  navegador.sh se caiga al camino de siempre. El codigo 3 significa "no he
  hecho nada"; cualquier otro fallo despues de actuar sale con otro codigo,
  para no pulsar dos veces el mismo boton.

Uso:
  navegador-cdp.py tabs                      [--destino suyo|pc|portatil]
  navegador-cdp.py leer  [--pestana-url X]   -> url, titulo y arbol accesible
  navegador-cdp.py evaluar '<expresion js>'
  navegador-cdp.py navegar '<url>'
  navegador-cdp.py pulsar   --nombre "Enviar" [--rol button] [--nth 0]
  navegador-cdp.py escribir "texto" --nombre "Correo" [--rol textbox] [--nth 0]
  navegador-cdp.py rellenar '[{"nombre":"Correo","valor":"x@y.es"}, ...]'
  navegador-cdp.py refs '<json de objetivos>'   < snapshot de la CLI
                                             (solo para el repliegue; no toca CDP)
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import sys
import time
import urllib.request

try:
    import websocket
except ImportError:
    sys.exit("falta websocket-client: pip install websocket-client")

SECRETO = os.path.expanduser("~/.openclaw/credentials/browser-extension-relay.secret")

# Mismo reparto de destinos que reflejo-cdp.py, mas el de Pau. Confundirlos
# significa conducir el navegador equivocado, asi que el destino es explicito.
DESTINOS = {
    "suyo":     {"ws": "ws://127.0.0.1:18799/cdp", "auth": True},   # Chrome PERSONAL de Pau
    "pc":       {"http": "http://127.0.0.1:19222", "auth": False},  # Chrome de Jarvis (sobremesa)
    "portatil": {"http": "http://127.0.0.1:19223", "auth": False},  # Chrome de Jarvis (portatil)
    "asus":     {"http": "http://127.0.0.1:19224", "auth": False},  # Chrome de Jarvis (ASUS)
    "jarvis":   {"http": "http://127.0.0.1:19230", "auth": False},  # POR DEFECTO (8/10): proxy cdp-defecto (ASUS -> reservas)
}


def cabeceras(destino: str) -> dict:
    if not DESTINOS[destino]["auth"]:
        return {}
    try:
        with open(SECRETO) as f:
            tok = f.read().strip()
    except OSError:
        sys.exit(f"no se puede leer el secreto del relay ({SECRETO}): "
                 "sin el no hay camino rapido al Chrome de Pau")
    if len(tok) != 64:
        sys.exit("el secreto del relay no tiene la pinta esperada (64 hex)")
    return {"Authorization": "Basic " + base64.b64encode(f"openclaw:{tok}".encode()).decode()}


class Cdp:
    """Una conexion al ENDPOINT DE NAVEGADOR; las pestanas se adjuntan aparte."""

    def __init__(self, destino: str, filtro_url: str | None = None):
        cfg, hdr = DESTINOS[destino], cabeceras(destino)
        url = cfg.get("ws")
        if not url:   # los Chrome de Jarvis se descubren por HTTP, como siempre
            pet = urllib.request.Request(cfg["http"] + "/json/version", headers=hdr)
            url = json.load(urllib.request.urlopen(pet, timeout=10))["webSocketDebuggerUrl"]
        self.ws = websocket.create_connection(url, timeout=30, header=hdr, suppress_origin=True)
        self._id = 0
        paginas = [t for t in self("Target.getTargets")["targetInfos"] if t["type"] == "page"]
        if filtro_url:
            paginas = [t for t in paginas
                       if filtro_url.lower() in (t.get("url") or "").lower()] or paginas
        if not paginas:
            sys.exit("no hay ninguna pestana compartida con OpenClaw: abrela antes con "
                     "`navegador.sh --suyo open <url>`")
        self.info = paginas[0]
        self.sid = self("Target.attachToTarget",
                        targetId=self.info["targetId"], flatten=True)["sessionId"]
        self("Accessibility.enable", sesion=True)   # sin esto el arbol viene vacio

    def __call__(self, metodo: str, sesion: bool = False, **params):
        self._id += 1
        msg = {"id": self._id, "method": metodo, "params": params}
        if sesion:
            msg["sessionId"] = self.sid
        self.ws.send(json.dumps(msg))
        while True:
            r = json.loads(self.ws.recv())
            if r.get("id") != self._id:
                continue
            if "error" in r:
                sys.exit(f"CDP {metodo}: {r['error'].get('message')}")
            return r.get("result", {})


def arbol(cdp: Cdp, tope: int) -> str:
    nodos = cdp("Accessibility.getFullAXTree", sesion=True).get("nodes", [])
    por_id = {n["nodeId"]: n for n in nodos}
    hijos = {n["nodeId"]: n.get("childIds", []) for n in nodos}
    # El conjunto de hijos se calcula UNA vez. Dentro del `if` de la
    # comprension se reconstruia por cada nodo: 9.783 nodos x 9.783 = 7,3 s de
    # render para un arbol que CDP entrega en 0,9 s.
    con_padre = {c for hs in hijos.values() for c in hs}
    raices = [n["nodeId"] for n in nodos if n["nodeId"] not in con_padre]
    lineas, pila = [], [(r, 0) for r in reversed(raices)]
    while pila and len(lineas) < tope:
        nid, prof = pila.pop()
        n = por_id.get(nid)
        if not n:
            continue
        rol = (n.get("role") or {}).get("value", "")
        nom = (n.get("name") or {}).get("value", "")
        # InlineTextBox es el texto ya troceado en lineas de pintado: repite
        # palabra por palabra lo que el StaticText de encima ya dice entero.
        salta = (n.get("ignored") or rol == "InlineTextBox"
                 or (rol in ("none", "generic") and not nom))
        # La profundidad solo crece con los nodos que SE IMPRIMEN; si no, un
        # arbol con 20 `generic` encadenados sale sangrado contra el margen.
        for h in reversed(hijos.get(nid, [])):
            pila.append((h, prof if salta else prof + 1))
        if salta:
            continue
        val = (n.get("value") or {}).get("value", "")
        txt = f"{'  ' * min(prof, 12)}{rol}" + (f' "{nom[:120]}"' if nom else "")
        if val:
            txt += f" = {str(val)[:60]}"
        lineas.append(txt)
    if len(lineas) >= tope:
        lineas.append(f"... (cortado en {tope} lineas; sube --tope si hace falta)")
    return "\n".join(lineas)


# ======================================================================
#  ACCIONES POR CDP  (pulsar / escribir / rellenar)
#  Solo con JARVIS_NAV_CDP_ACCIONES=1. Ver la cabecera del fichero.
# ======================================================================

# ---------------------------------------------------------------------------
# HIGIENE DE CONTEXTO (28/09/2026) - APLICADA Y APAGADA
# ---------------------------------------------------------------------------
# Mismo fallo y mismo interruptor que en navegador.sh: una lectura sobre una
# pestana que este turno no ha abierto sale con un aviso delante, para que el
# modelo no se crea lo que dejo abierto otro. Sin JARVIS_NAV_HIGIENE=1 en el
# entorno esto no hace absolutamente nada.
# Aqui NO cuesta la consulta extra de 49 ms: las urls ya vienen del mismo
# `Target.getTargets` que se pide de todas formas (medido: 0,7 ms, +0,6 %).
# El apunte se comparte con navegador.sh (mismo fichero, misma normalizacion);
# el identificador de turno lo exporta navegador.sh en JARVIS_NAV_TURNO.
HIGIENE = "JARVIS_NAV_HIGIENE"


def _hig_encendida() -> bool:
    return os.environ.get(HIGIENE) == "1"


def _hig_apunte() -> str:
    d = os.environ.get("JARVIS_NAV_HIG_DIR",
                       os.path.join(os.environ.get("JC_HOME", os.path.expanduser("~/jarvis-control")), "state/nav-higiene"))
    turno = (os.environ.get("JARVIS_NAV_TURNO")
             or os.environ.get("JARVIS_TAREA_ID") or str(os.getppid()))
    return os.path.join(d, "turno-%s.abiertas" % turno)


def _hig_norm(u: str) -> str:
    return re.sub(r"[#?].*$", "", u or "").rstrip("/")


def _hig_conocidas() -> set:
    try:
        with open(_hig_apunte(), encoding="utf-8") as f:
            return {l.strip() for l in f if l.strip()}
    except Exception:
        return set()


def hig_apuntar(url: str) -> None:
    """Deja constancia de que ESTA tarea ha abierto esa url."""
    if not _hig_encendida() or not url:
        return
    try:
        p = _hig_apunte()
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "a", encoding="utf-8") as f:
            f.write(_hig_norm(url) + "\n")
    except Exception:
        pass            # best-effort: la higiene nunca rompe una orden


def hig_avisar(destino: str, urls) -> None:
    """Imprime el aviso si alguna de esas urls no la abrio esta tarea.

    Solo en el Chrome de JARVIS: con `--suyo` son las pestanas de Pau, que ni
    se limpian ni se le echan en cara al modelo como 'ajenas'."""
    if not _hig_encendida() or destino == "suyo":
        return
    conocidas = _hig_conocidas()
    ajenas = [u for u in urls
              if u and u not in ("about:blank", "chrome://newtab/")
              and _hig_norm(u) not in conocidas]
    if not ajenas:
        return
    print("[ATENCION: esta pestana ya estaba abierta, no la has abierto tu en "
          "esta tarea: %s]" % ", ".join(ajenas))
    print("[ Lo que leas ahi NO es necesariamente lo que te han pedido: puede "
          "ser de otra tarea o de otro agente. Navega tu a lo que buscas antes "
          "de creertelo. ]")


INTERRUPTOR = "JARVIS_NAV_CDP_ACCIONES"
ACCIONES = ("pulsar", "escribir", "rellenar")

# Roles del arbol de accesibilidad entre los que se busca cuando no se dice
# --rol. No es una lista de gustos: es lo que la CLI considera accionable
# (la misma de util-snapshot.py), para que los dos caminos vean lo mismo.
ROLES_PULSAR = ("button", "link", "menuitem", "menuitemcheckbox", "menuitemradio",
                "tab", "checkbox", "radio", "switch", "option", "combobox")
ROLES_CAMPO = ("textbox", "searchbox", "combobox", "spinbutton", "listbox", "slider")

# Se pone a True JUSTO ANTES del primer evento de entrada. Mientras sea False,
# fallar es gratis: la pagina esta intacta y el repliegue a la CLI es seguro.
ACTUADO = False


class NoEncontrado(Exception):
    """El mapa AX no da con el elemento. No se ha tocado nada: toca repliegue."""


def _norm(s):
    return " ".join(str(s or "").split()).casefold()


def mapa_ax(cdp):
    """(rol, nombre, nth) -> backendDOMNodeId, sin pasar por la CLI.

    `Accessibility.getFullAXTree` ya trae `backendDOMNodeId` en cada nodo; eso
    es lo que hace innecesario el `snapshot` de openclaw (5,9 s) y sus `ref`,
    que ademas caducan solas.
    """
    nodos = cdp("Accessibility.getFullAXTree", sesion=True).get("nodes", [])
    mapa, cuenta = {}, {}
    for n in nodos:
        if n.get("ignored"):
            continue
        bid = n.get("backendDOMNodeId")
        if not bid:
            continue
        rol = (n.get("role") or {}).get("value", "")
        nom = (n.get("name") or {}).get("value", "")
        k = (rol, nom)
        i = cuenta.get(k, 0)
        cuenta[k] = i + 1
        mapa[(rol, nom, i)] = bid     # el dict conserva el ORDEN del arbol
    return mapa


def resolver(mapa, nombre, nth=0, rol=None, roles=()):
    """Devuelve (valor, clave). Exacto primero: el prefijo pulsa lo que no es.

    En el banco habia a proposito "Enviar informe" y "Enviar informe ahora".
    Si se buscara por "contiene" desde el principio, pedir el primero pulsaria
    el segundo la mitad de las veces. Por eso hay tres peldaños y el ultimo
    (contiene) se niega a elegir cuando hay mas de un candidato.
    """
    permitidos = {rol} if rol else set(roles)
    cand = [k for k in mapa if not permitidos or k[0] in permitidos]
    peldanos = (
        ("exacto", lambda n: n == nombre),
        ("sin mayusculas", lambda n: _norm(n) == _norm(nombre)),
        ("contiene", lambda n: bool(_norm(nombre)) and _norm(nombre) in _norm(n)),
    )
    for etiqueta, prueba in peldanos:
        hit = [k for k in cand if prueba(k[1])]
        if not hit:
            continue
        if etiqueta == "contiene" and len(hit) > 1 and nth == 0:
            raise NoEncontrado(
                f"'{nombre}' es ambiguo ({len(hit)} candidatos: "
                + ", ".join(f'{k[0]} "{k[1]}"' for k in hit[:4]) + ")")
        if len(hit) > nth:
            return mapa[hit[nth]], hit[nth]
        raise NoEncontrado(f"'{nombre}' aparece {len(hit)} vez/veces, no hay nth={nth}")
    raise NoEncontrado(f"'{nombre}' no esta en el arbol de accesibilidad"
                       + (f" con rol {rol}" if rol else ""))


def _objeto(cdp, bid):
    return cdp("DOM.resolveNode", sesion=True, backendNodeId=bid)["object"]["objectId"]


def _js_en(cdp, oid, cuerpo, *args):
    r = cdp("Runtime.callFunctionOn", sesion=True, objectId=oid, returnByValue=True,
            functionDeclaration=cuerpo, arguments=[{"value": a} for a in args])
    return r.get("result", {}).get("value")


def _centro(cdp, bid):
    """Centro de la caja de contenido. Sin scrollIntoView antes, un elemento
    fuera de la ventana recibe el clic en la coordenada equivocada."""
    caja = cdp("DOM.getBoxModel", sesion=True, backendNodeId=bid)["model"]["content"]
    return ((caja[0] + caja[2] + caja[4] + caja[6]) / 4.0,
            (caja[1] + caja[3] + caja[5] + caja[7]) / 4.0)


def pulsar(cdp, bid, oid=None):
    """Clic REAL. `Input.dispatchMouseEvent`, no `this.click()`: medido el
    28/09, el `.click()` de JavaScript da isTrusted:false y LinkedIn lo mira."""
    global ACTUADO
    oid = oid or _objeto(cdp, bid)
    _js_en(cdp, oid, "function(){this.scrollIntoView({block:'center'});}")
    x, y = _centro(cdp, bid)
    ACTUADO = True
    for tipo, botones in (("mousePressed", 1), ("mouseReleased", 0)):
        cdp("Input.dispatchMouseEvent", sesion=True, type=tipo, x=x, y=y,
            button="left", clickCount=1, buttons=botones)


def escribir(cdp, bid, texto, oid=None):
    """Enfoca con un clic real (hay paginas que escuchan el mousedown, no el
    focus), vacia el campo y escribe. `Input.insertText` lo emite el navegador,
    asi que el evento `input` sale con isTrusted:true."""
    global ACTUADO
    oid = oid or _objeto(cdp, bid)
    pulsar(cdp, bid, oid)
    ACTUADO = True
    _js_en(cdp, oid, "function(){ if('value' in this) this.value='';"
                     " else if(this.isContentEditable) this.textContent=''; }")
    cdp("Input.insertText", sesion=True, text=texto)


def elegir(cdp, oid, valor):
    """<select>: nadie lo hace "de verdad", tampoco la CLI (change sintetico en
    los dos caminos). Empate medido, no es regresion."""
    global ACTUADO
    ACTUADO = True
    return _js_en(cdp, oid, """function(v){
        this.scrollIntoView({block:'center'});
        var op = Array.from(this.options || []).find(function(o){
            return o.value === v || (o.textContent||'').trim() === v; });
        if (!op) return 'no-opcion';
        this.value = op.value;
        this.dispatchEvent(new Event('input',  {bubbles:true}));
        this.dispatchEvent(new Event('change', {bubbles:true}));
        return 'ok';
    }""", valor)


ASENTAR = r"""
(() => new Promise(resolve => {
  let frames = 0, hecho = false;
  const fin = r => { if (!hecho) { hecho = true; resolve(r); } };
  setTimeout(() => fin('tope'), 50);
  const paso = () => { if (!hecho) { if (++frames >= 2) return fin('frames');
                                     requestAnimationFrame(paso); } };
  requestAnimationFrame(paso);
}))()
"""


def asentar(cdp):
    """2 animation frames o 50 ms, lo que llegue antes (la tecnica que gano el
    28/09 en reflejo-cdp.py, en su version corta: aqui no hay navegacion que
    vigilar porque no se pulsa a ciegas)."""
    try:
        cdp("Runtime.evaluate", sesion=True, expression=ASENTAR,
            awaitPromise=True, returnByValue=True)
    except SystemExit:
        pass    # el contexto se ha destruido = la pagina ya esta navegando


def campos_de(argumento):
    """Normaliza el JSON de `rellenar` a [{rol,nombre,nth,valor}, ...]."""
    try:
        bruto = json.loads(argumento)
    except Exception as e:
        sys.exit(f"rellenar necesita una lista JSON de campos: {e}")
    if isinstance(bruto, dict):
        bruto = [bruto]
    campos = []
    for c in bruto:
        if not isinstance(c, dict) or "nombre" not in c or "valor" not in c:
            sys.exit('cada campo es {"nombre": "...", "valor": "...", "rol": opcional, "nth": opcional}')
        campos.append({"rol": c.get("rol"), "nombre": c["nombre"],
                       "nth": int(c.get("nth", 0)), "valor": str(c["valor"])})
    return campos


def ejecutar_accion(cdp, orden, a):
    """Devuelve la linea de resultado. Resuelve TODO antes de tocar nada."""
    if orden == "rellenar":
        campos = campos_de(a.argumento)
        # UN solo arbol para todos los campos, y se resuelven TODOS antes de
        # escribir el primero: si falta uno, la pagina sigue intacta y el
        # repliegue a la CLI no deja el formulario a medias.
        m = mapa_ax(cdp)
        objetivos = [(c, resolver(m, c["nombre"], c["nth"], c["rol"], ROLES_CAMPO))
                     for c in campos]
        hechos = []
        for c, (bid, clave) in objetivos:
            oid = _objeto(cdp, bid)
            tag = _js_en(cdp, oid, "function(){return this.tagName||'';}") or ""
            if tag == "SELECT":
                r = elegir(cdp, oid, c["valor"])
                if r != "ok":
                    sys.exit(f'el desplegable "{c["nombre"]}" no tiene la opcion {c["valor"]!r}')
            else:
                escribir(cdp, bid, c["valor"], oid)
            hechos.append(f'{clave[0]} "{clave[1]}"')
        asentar(cdp)
        return "rellenado: " + ", ".join(hechos)

    if not a.nombre:
        sys.exit(f"{orden} necesita --nombre")
    roles = ROLES_PULSAR if orden == "pulsar" else ROLES_CAMPO
    bid, clave = resolver(mapa_ax(cdp), a.nombre, a.nth, a.rol, roles)
    if orden == "pulsar":
        pulsar(cdp, bid)
        asentar(cdp)
        return f'pulsado: {clave[0]} "{clave[1]}" (nth {clave[2]})'
    if a.argumento is None:
        sys.exit("escribir necesita el texto como argumento")
    escribir(cdp, bid, a.argumento)
    asentar(cdp)
    return f'escrito {a.argumento!r} en {clave[0]} "{clave[1]}" (nth {clave[2]})'


def objetivos_json(orden, a):
    """Lo que navegador.sh necesita para repetir la orden por la CLI."""
    if orden == "rellenar":
        return {"orden": orden, "campos": campos_de(a.argumento)}
    return {"orden": orden, "campos": [{"rol": a.rol, "nombre": a.nombre,
                                        "nth": a.nth, "valor": a.argumento}]}


# ---- REPLIEGUE: resolver los mismos objetivos sobre el snapshot de la CLI ----
# No toca CDP. Lee el volcado de `openclaw browser snapshot` por la entrada
# estandar y escribe las ordenes de siempre, una por linea, separadas por tabs.
LINEA_SNAP = re.compile(r'^\s*-\s+[\'"]?(\w[\w-]*)\s+"([^"]*)"[^\n]*?\[ref=(e\d+)\]')


def refs_de_snapshot(texto):
    mapa, cuenta = {}, {}
    for linea in texto.splitlines():
        m = LINEA_SNAP.match(linea)
        if not m:
            continue
        rol, nom, ref = m.groups()
        i = cuenta.get((rol, nom), 0)
        cuenta[(rol, nom)] = i + 1
        mapa[(rol, nom, i)] = ref
    return mapa


def ordenes_de_repliegue(peticion, mapa):
    orden = peticion["orden"]
    campos = peticion["campos"]
    if orden == "rellenar":
        texto, salida = [], []
        for c in campos:
            ref, clave = resolver(mapa, c["nombre"], c.get("nth", 0), c.get("rol"), ROLES_CAMPO)
            if clave[0] in ("combobox", "listbox"):
                salida.append(["select", ref, c["valor"]])
            else:
                texto.append({"ref": ref, "value": c["valor"]})
        if texto:
            salida.insert(0, ["fill", "--fields", json.dumps(texto, ensure_ascii=False)])
        return salida
    c = campos[0]
    roles = ROLES_PULSAR if orden == "pulsar" else ROLES_CAMPO
    ref, _ = resolver(mapa, c["nombre"], c.get("nth", 0), c.get("rol"), roles)
    return [["click", ref]] if orden == "pulsar" else [["type", ref, c["valor"]]]


def main():
    p = argparse.ArgumentParser()
    p.add_argument("orden", choices=["tabs", "leer", "evaluar", "navegar",
                                     "pulsar", "escribir", "rellenar", "refs"])
    p.add_argument("argumento", nargs="?", default=None)
    p.add_argument("--destino", choices=sorted(DESTINOS), default="suyo")
    p.add_argument("--pestana-url", default=None, help="elige la pestana cuya url contenga esto")
    p.add_argument("--tope", type=int, default=400, help="lineas maximas del arbol")
    p.add_argument("--ms", action="store_true", help="anade cuanto ha tardado")
    p.add_argument("--rol", default=None, help="rol del arbol de accesibilidad (button, textbox...)")
    p.add_argument("--nombre", default=None, help="nombre accesible EXACTO del elemento")
    p.add_argument("--nth", type=int, default=0, help="cual, si hay varios con el mismo nombre")
    a = p.parse_args()

    t0 = time.perf_counter()

    # --- REPLIEGUE (no toca el navegador): snapshot de la CLI -> ordenes ----
    if a.orden == "refs":
        if not a.argumento:
            sys.exit("refs necesita el json de objetivos")
        try:
            ordenes = ordenes_de_repliegue(json.loads(a.argumento),
                                           refs_de_snapshot(sys.stdin.read()))
        except NoEncontrado as e:
            print(f"tampoco esta en el snapshot de la CLI: {e}", file=sys.stderr)
            sys.exit(4)
        for o in ordenes:
            print("\t".join(o))
        return

    # --- INTERRUPTOR ------------------------------------------------------
    # APAGADO por defecto, a peticion de Pau: el codigo esta puesto pero no
    # desplegado. Sin la variable, pulsar/escribir/rellenar no tocan nada.
    if a.orden in ACCIONES and os.environ.get(INTERRUPTOR) != "1":
        sys.exit(f"las acciones por CDP estan APAGADAS. Para encenderlas: "
                 f"{INTERRUPTOR}=1 (ver var/mejoras/aplicado-cdp-pulsar-escribir-2026-09-28.md)")

    if a.orden in ACCIONES:
        try:
            cdp = Cdp(a.destino, a.pestana_url)
            print(ejecutar_accion(cdp, a.orden, a))
        except (SystemExit, Exception) as e:
            # Mientras no se haya ACTUADO, fallar es gratis: la pagina esta
            # intacta y navegador.sh puede repetir la orden por la CLI. Si ya
            # se habia actuado, NO se ofrece repliegue: pulsar dos veces el
            # mismo boton es peor que no pulsarlo.
            if isinstance(e, SystemExit) and not isinstance(e.code, str):
                raise
            print(str(e.code if isinstance(e, SystemExit) else e), file=sys.stderr)
            if ACTUADO:
                sys.exit(1)
            try:
                peticion = objetivos_json(a.orden, a)
            except SystemExit:
                sys.exit(2)   # la orden esta mal escrita: no hay nada que repetir
            print("REPLIEGUE " + json.dumps(peticion, ensure_ascii=False))
            sys.exit(3)
        if a.ms:
            print(f"({(time.perf_counter() - t0) * 1000:.1f} ms)", file=sys.stderr)
        return

    if a.orden == "tabs":
        cfg, hdr = DESTINOS[a.destino], cabeceras(a.destino)
        url = cfg.get("ws")
        if not url:
            pet = urllib.request.Request(cfg["http"] + "/json/version", headers=hdr)
            url = json.load(urllib.request.urlopen(pet, timeout=10))["webSocketDebuggerUrl"]
        ws = websocket.create_connection(url, timeout=30, header=hdr, suppress_origin=True)
        ws.send(json.dumps({"id": 1, "method": "Target.getTargets", "params": {}}))
        while True:
            r = json.loads(ws.recv())
            if r.get("id") == 1:
                break
        paginas = [t for t in r["result"]["targetInfos"] if t["type"] == "page"]
        hig_avisar(a.destino, [t.get("url", "") for t in paginas])
        for t in paginas:
            print(f"{t['targetId'][:8]}  {t.get('title','')[:60]}  {t.get('url','')}")
    else:
        cdp = Cdp(a.destino, a.pestana_url)
        if a.orden in ("leer", "evaluar"):
            hig_avisar(a.destino, [cdp.info.get("url", "")])
        if a.orden == "leer":
            print(f"url: {cdp.info.get('url')}")
            print(f"titulo: {cdp.info.get('title')}")
            print(arbol(cdp, a.tope))
        elif a.orden == "evaluar":
            if not a.argumento:
                sys.exit("evaluar necesita una expresion javascript")
            r = cdp("Runtime.evaluate", sesion=True, expression=a.argumento,
                    returnByValue=True, awaitPromise=True)
            if r.get("exceptionDetails"):
                sys.exit("la expresion ha fallado: " +
                         str(r["exceptionDetails"].get("text", "")))
            print(json.dumps(r.get("result", {}).get("value"), ensure_ascii=False))
        elif a.orden == "navegar":
            if not a.argumento:
                sys.exit("navegar necesita una url")
            r = cdp("Page.navigate", sesion=True, url=a.argumento)
            if r.get("errorText"):
                sys.exit(f"no se ha podido navegar: {r['errorText']}")
            hig_apuntar(a.argumento)
            print(f"navegando a {a.argumento}")
    if a.ms:
        print(f"({(time.perf_counter() - t0) * 1000:.1f} ms)", file=sys.stderr)


if __name__ == "__main__":
    main()
