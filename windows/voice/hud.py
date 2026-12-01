#!/usr/bin/env python3
"""HUD de Jarvis: el reactor flotante y la ventana de conversacion.

Proceso aparte del que escucha, a proposito: si el HUD falla, la voz sigue.

DOS PIEZAS
  1. EL REACTOR (la "bolita"): un anillo pequeno abajo a la derecha que reacciona
     al estado de Jarvis. Al lado saca un panel con lo ultimo que ha dicho.
  2. EL CHAT: al PULSAR el anillo SALE UN PANEL desde el canto derecho de la
     pantalla, deslizandose (no es un dialogo que aparece de golpe en medio del
     escritorio: eso es lo que Pau rechazo dos veces). Es UN SOLO
     hilo: da igual que Pau hable o escriba, todo cae en el mismo sitio, porque
     el hilo se lee del hub (`/historial`), que es la misma sesion `main` que usan
     la voz y Telegram. Y al pulsar tambien se despierta la escucha, asi que se
     puede seguir hablando sin decir "Jarvis" otra vez.

FICHEROS QUE LEE
  estado.json     lo escribe jarvis_voice.py -> {"estado": "...", "nivel": 0.0}
                  estados: dormido / escuchando / pensando / hablando / mostrando
  modelo.json     que modelo trabaja ahora: {"modelo": "...", "es_primario": true}
                  Se pinta DENTRO del anillo; en ambar si NO es el primario (al
                  principal se le acabo la cuota).
  mensaje.json    lo que hay que ENSENAR: {"texto": "...", "segundos": 12} o
                  {"imagen": "hud-img.png"}. La duracion se mide desde la fecha
                  del FICHERO, no con una marca de tiempo absoluta: el reloj del
                  PC y el del servidor no van sincronizados y los mensajes se
                  daban por caducados nada mas llegar.
                  mensaje.json lo escribe PowerShell CON BOM -> utf-8-sig.
  config.json     ajustes. Los del HUD empiezan por "hud_".
  abrir-chat.json cualquier cosa. Al aparecer (o al cambiar de fecha) el HUD
                  abre la ventana de conversacion y borra el fichero. Sirve para
                  que Jarvis saque el chat solo ("ensename la conversacion") y
                  para poder verificarlo desde el servidor sin tocarle el raton
                  a Pau.

FICHEROS QUE ESCRIBE
  despertar.json  {"ts": <epoch>} SOLO al pulsar el boton del microfono del
                  chat. El clic en el anillo NO lo escribe: abre el chat y ya.
                  Es "despiertate y escuchame" sin decir "Jarvis". Lo lee
                  jarvis_voice.py. Escritura ATOMICA (.tmp + os.replace) para que
                  nadie lea el JSON a medias.
  hud-pos.txt     donde esta la ventana (lo usan las capturas de verificacion).
                  Incluye el origen de la pantalla VIRTUAL, que aqui no es (0,0).
  hud-error.log   averias.

RED
  puente 18830  POST /ask  {"text","session"}  cabecera X-Jarvis-Token
  hub    18811  GET /historial                 cabecera Authorization: Bearer
  Ojo: son cabeceras DISTINTAS, es un fallo clasico de esta casa. El hub se
  deduce del puente cambiando el puerto, o se fija con "hud_hub".

ASPECTO
Iron Man / HJARVIS: azules sobre casi negro, Segoe UI, esquineras en las
esquinas, y el reactor de arco como unico elemento vivo.
  - El ANILLO reacciona al estado y las transiciones se INTERPOLAN (color,
    velocidad y energia se deslizan, no saltan):
      dormido     latido lento y tenue, y a 11 fps para no gastar CPU
      escuchando  ondas concentricas saliendo del nucleo, como un sonar
      pensando    un cometa dando vueltas deprisa, dejando estela
      hablando    corona de barras de audio alrededor del nucleo
      mostrando   giro tranquilo mientras se lee el mensaje
    Encima, el "destello": al pulsar se enciende de golpe y sale una onda de
    choque, para que la respuesta se vea ANTES de que reaccione nadie mas.
  - El CHAT lleva burbujas redondeadas, distintas para el y para Jarvis, con la
    hora, barra de desplazamiento propia y un reactor en miniatura en la
    cabecera que respira con el estado real.

FALSO CANAL ALFA
Tkinter no tiene transparencia por pixel (ver LIMITE CONOCIDO), pero la ventana
recorta el color FONDO. Asi que atenuar(color, t) mezcla el color hacia FONDO: a
t=0 el trazo ES el color recortado, o sea invisible. Con eso salen degradados,
halos y desvanecimientos de verdad sin canal alfa.

EL CHAT, POR DENTRO
  hilo        se lee del hub cada 2,5 s -> lo que Jarvis conteste POR VOZ
              aparece aqui solo, sin hacer nada.
  escribir    Intro envia por /ask; flechas arriba/abajo, el historial.
  imagenes    tres caminos: ARRASTRARLA encima del chat, Ctrl+V desde el
              portapapeles, o el boton de foto del compositor. Se manda a /ver,
              que la mira y contesta en el mismo hilo. Windows guarda las
              imagenes del portapapeles como DIB, que ni Tk ni la biblioteca
              estandar leen, asi que las saca .NET por PowerShell: deja un PNG
              grande para el modelo y una miniatura para la burbuja. Soltar
              ficheros se recibe por WM_DROPFILES con un enganche propio (ver
              "SOLTAR FICHEROS" mas abajo); si fallara, quedan el boton y
              Ctrl+V.

SOLTAR FICHEROS
  Tk no sabe recibir ficheros del Explorador: hay que meterse en el
  procedimiento de ventana de Windows y atender WM_DROPFILES. Hasta el
  8/09/2026 lo hacia la libreria `windnd`, y por eso "arrastrar cerraba
  Jarvis": en 64 bits pide el procedimiento anterior con GetWindowLongPtr SIN
  declarar el tipo de vuelta, asi que ctypes se lo trae como entero de 32
  bits. Medido en el PC de Pau: el procedimiento de Tk vive en
  0x7FFC91777850 y windnd guardaba 0xFFFFFFFF91777850. A partir de ahi, CADA
  mensaje de la ventana del chat se reenviaba a una direccion inventada, y en
  cuanto Windows dejaba de tolerarlo mataba el proceso entero (0xc0000409 en
  el visor de eventos, sin traceback, el 7/09 a la 01:05). Ahora lo hace
  enganchar_soltar(), aqui mismo: tipos declarados, la variante W, el buffer
  de la ruta medido antes de llenarlo, el callback blindado y --lo que windnd
  no hacia nunca-- DESENGANCHE al cerrar el chat.
  microfono   boton al lado del campo: deja despertar.json y jarvis_voice.py se
              pone a escuchar. Es la via principal de Pau desde que la
              conversacion continua esta apagada. NADA aqui lo activa solo.
  escuchar    cada respuesta de Jarvis lleva un altavoz: pide el WAV a /tts y lo
              suena con winsound, sin tocar el volumen del sistema.

INTERACCION
  clic izquierdo arrastrando ....... mueve la bolita
  clic izquierdo en el ANILLO ...... abre el chat Y despierta la escucha
  clic izquierdo en el PANEL ....... abre la accion del mensaje, si la trae
  doble clic izquierdo ............. tambien abre el chat
  clic derecho ..................... esconde la burbuja (no mata la app)
  cruz de la cabecera .............. lo mismo que el clic derecho

LIMITE CONOCIDO: no hay sombra ni fondo translucido de verdad. Tk solo admite
transparencia por color clave (todo o nada) u opacidad uniforme; la
transparencia por pixel que hace falta para una sombra suave exige
UpdateLayeredWindow, que Tk no expone. Las esquinas redondeadas del chat SI son
de verdad: se recorta la ventana con una region de Windows (SetWindowRgn).

CALIDAD DE LA LETRA: dos arreglos de verdad, no maquillaje.
  1. DPI. El portatil tiene la pantalla a 2880x1800 fisicos y 1440x900 logicos
     (200%). Un proceso sin conciencia de DPI dibuja a 1x y Windows le estira el
     mapa de bits al doble: de ahi la letra "lamentable". Se declara el proceso
     DPI-aware y se multiplica TODO por la escala real -> px(n). NUNCA se ponen
     pixeles a pelo.
  2. Fondo opaco bajo el texto. Si la letra se dibuja sobre el color recortado,
     el suavizado de bordes se mezcla con el y sale dentada. El panel, el disco
     central y las burbujas llevan relleno opaco.
"""
import base64, ctypes, ctypes.wintypes, gc, json, math, os, re, socket, subprocess, threading, time
from ctypes import wintypes
import urllib.request, urllib.error
import tkinter as tk
import tkinter.font as tkfont

# ---------------------------------------------------------------- #
# DPI: hay que declararlo ANTES de crear la ventana de Tk.
# ---------------------------------------------------------------- #
def _preparar_dpi():
    """Declara el proceso consciente del DPI y devuelve la escala real (192/96
    = 2.0 en el portatil, 1.0 en una pantalla normal)."""
    if os.name != "nt":
        return 1.0
    # POR MONITOR, no "del sistema" (7/09/2026). Con `SetProcessDpiAwareness(1)`
    # Windows solo respeta el DPI del monitor PRINCIPAL: en cuanto la ventana
    # esta en otro con distinta escala -el caso del portatil, con su pantalla al
    # 200% y una externa- el sistema ESTIRA el mapa de bits de la ventana. Ese
    # estirado interpola los colores, y ahi se pierde el recorte por color: el
    # fondo deja de ser exactamente #010101 y aparece **el cuadrado negro
    # alrededor de la bolita**. Con PER_MONITOR_AWARE_V2 (-4) Windows no toca
    # nada y los pixeles llegan tal cual se pintan.
    for intento in (
            lambda: ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)),
            lambda: ctypes.windll.shcore.SetProcessDpiAwareness(2),   # per-monitor v1
            lambda: ctypes.windll.shcore.SetProcessDpiAwareness(1),   # del sistema
            lambda: ctypes.windll.user32.SetProcessDPIAware()):
        try:
            if intento():
                break
        except Exception:
            continue
    try:
        dc = ctypes.windll.user32.GetDC(0)
        ppp = ctypes.windll.gdi32.GetDeviceCaps(dc, 88)  # LOGPIXELSX
        ctypes.windll.user32.ReleaseDC(0, dc)
        return max(1.0, ppp / 96.0)
    except Exception:
        return 1.0


def _factor_tamano(escala_dpi):
    """Cuanto se encoge o se agranda TODO el HUD en esta pantalla.

    7/09/2026. La bolita se calibro en el sobremesa (2560x1440 logicos, escala
    100%). En el portatil, con 1440x900 logicos al 200%, las mismas medidas
    ocupan casi el doble de pantalla: Pau lo vio y dijo "sale enorme aqui... se
    ve horrible la bolita". El DPI NO arregla esto: el DPI da nitidez (pinta con
    el doble de pixeles), no proporcion.

    Pau (7/09): "se ha de adaptar a cada pantalla". Se hace solo: se compara el
    ancho LOGICO de la pantalla con los 2560 de referencia y se acota al
    intervalo [0.70, 1.00] -> en el sobremesa sale 1.0 exacto (no cambia nada) y
    en el portatil 0.80 (se fue subiendo con el: 0.55 -> "un poco mas grande" ->
    0.70 -> "si le sumamos un pilin el tamano mejor" -> 0.80). Se puede forzar a mano con `hud_escala` en
    config.json, pero no hace falta tocarlo al cambiar de pantalla."""
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "config.json"), encoding="utf-8-sig") as f:
            v = (json.load(f) or {}).get("hud_escala")
        if v is not None:
            v = float(v)
            if 0.3 <= v <= 3.0:
                return v
    except Exception:
        pass
    try:
        ancho_fisico = ctypes.windll.user32.GetSystemMetrics(0)   # SM_CXSCREEN
        logico = ancho_fisico / max(escala_dpi, 0.1)
        return max(0.80, min(1.0, logico / 2560.0))
    except Exception:
        return 1.0


ESCALA = _preparar_dpi()
FACTOR_TAMANO = _factor_tamano(ESCALA)
ESCALA *= FACTOR_TAMANO


def monitor_de(x, y):
    """Area de trabajo del monitor que contiene el punto (x, y).

    Imprescindible aqui: la pantalla virtual de este portatil NO empieza en
    (0,0). El monitor de arriba esta en X=1154, Y=-2160. Cualquier calculo que
    de por hecho "la pantalla va de 0 a winfo_screenwidth" recorta la ventana al
    monitor principal (pedias y=-1800 y acababa en y=0) y ademas hace que la
    burbuja se pinte al reves al cruzar de monitor.

    Devuelve (izq, arriba, der, abajo). Si algo falla, el monitor principal."""
    class _RECT(ctypes.Structure):
        _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                    ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

    class _PUNTO(ctypes.Structure):
        _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

    class _INFO(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_ulong), ("rcMonitor", _RECT),
                    ("rcWork", _RECT), ("dwFlags", ctypes.c_ulong)]

    if os.name != "nt":
        return None
    try:
        u = ctypes.windll.user32
        hm = u.MonitorFromPoint(_PUNTO(int(x), int(y)), 2)   # 2 = el mas cercano
        info = _INFO()
        info.cbSize = ctypes.sizeof(_INFO)
        if not u.GetMonitorInfoW(hm, ctypes.byref(info)):
            return None
        r = info.rcWork
        return (r.left, r.top, r.right, r.bottom)
    except Exception:
        return None


def origen_virtual():
    """Esquina superior izquierda de la PANTALLA VIRTUAL (todos los monitores
    juntos). Aqui NO es (0,0): hay monitores en coordenadas negativas. Se guarda
    en hud-pos.txt para que las capturas de verificacion sepan restarlo: la
    captura empieza en ese punto, no en el (0,0) de la ventana."""
    if os.name != "nt":
        return (0, 0)
    try:
        u = ctypes.windll.user32
        return (u.GetSystemMetrics(76), u.GetSystemMetrics(77))  # SM_X/YVIRTUALSCREEN
    except Exception:
        return (0, 0)


def redondear_ventana(win, radio, an=None, al=None, solo_izquierda=False):
    """Esquinas redondeadas DE VERDAD: se recorta la ventana con una region de
    Windows. Tk no sabe hacerlo solo (solo transparencia por color, todo o
    nada), y una esquina cuadrada delata al instante que esto es un tkinter.

    El tamano se pasa a mano a proposito: si se pregunta con winfo_width() antes
    de que Tk haya asentado la geometria, contesta 1 y la ventana se recorta a un
    pixel, es decir, DESAPARECE. Pasaba una vez de cada tres al abrir el chat."""
    if os.name != "nt":
        return
    try:
        win.update_idletasks()
        an = int(an or win.winfo_width())
        al = int(al or win.winfo_height())
        if an < 20 or al < 20:
            return                       # todavia no esta lista: mejor cuadrada
        # Truco para redondear solo un lado: se pide un rectangulo redondeado MAS
        # ANCHO que la ventana, asi las esquinas de la derecha caen fuera y se
        # quedan rectas. El panel va pegado al canto del monitor y una esquina
        # redonda contra el borde se ve como un fallo, no como un detalle.
        extra = (radio + 2) if solo_izquierda else 0
        rgn = ctypes.windll.gdi32.CreateRoundRectRgn(
            0, 0, an + extra + 1, al + 1, radio * 2, radio * 2)
        # OJO: aqui va winfo_id() Y NO hwnd_raiz(). Las ventanas del CHAT son
        # Toplevel: subir a GA_ROOT se salta la ventana del chat y acaba
        # recortando la de la bolita, y el chat se abre NEGRO (7/09/2026, Pau:
        # "ahora se abre negro el chat"). El truco de hwnd_raiz solo vale para
        # la ventana raiz del HUD, que es donde se comprobo (region=3, flags=3).
        ctypes.windll.user32.SetWindowRgn(win.winfo_id(), rgn, True)
    except Exception:
        pass


def region_bocadillo(win, an, al_cuerpo, radio, cola_x, cola_an, cola_al):
    """Recorta la ventana con forma de BOCADILLO: cuerpo redondeado mas un pico
    triangular abajo a la derecha, apuntando a la bolita.

    Es la unica manera de que un Tk tenga esa silueta: no hay transparencia por
    pixel, solo regiones de Windows. Se combinan un rectangulo redondeado y un
    poligono con OR."""
    if os.name != "nt":
        return
    try:
        class _PT(ctypes.Structure):
            _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]
        an, al_cuerpo = int(an), int(al_cuerpo)
        if an < 20 or al_cuerpo < 20:
            return
        gdi = ctypes.windll.gdi32
        rgn = gdi.CreateRoundRectRgn(0, 0, an + 1, al_cuerpo + 1,
                                     radio * 2, radio * 2)
        if cola_al > 2:
            pts = (_PT * 3)(_PT(int(cola_x), al_cuerpo - 2),
                            _PT(int(cola_x + cola_an), al_cuerpo - 2),
                            _PT(int(cola_x + cola_an), al_cuerpo + int(cola_al)))
            pico = gdi.CreatePolygonRgn(pts, 3, 1)      # 1 = ALTERNATE
            gdi.CombineRgn(rgn, rgn, pico, 2)           # 2 = RGN_OR
            gdi.DeleteObject(pico)
        # OJO: aqui va winfo_id() Y NO hwnd_raiz(). Las ventanas del CHAT son
        # Toplevel: subir a GA_ROOT se salta la ventana del chat y acaba
        # recortando la de la bolita, y el chat se abre NEGRO (7/09/2026, Pau:
        # "ahora se abre negro el chat"). El truco de hwnd_raiz solo vale para
        # la ventana raiz del HUD, que es donde se comprobo (region=3, flags=3).
        ctypes.windll.user32.SetWindowRgn(win.winfo_id(), rgn, True)
    except Exception:
        pass


def region_creciendo(win, an_total, al_total, an, al, radio):
    """Deja ver solo un trozo de la ventana, anclado a su esquina de ABAJO a la
    DERECHA (que es donde esta el pico, pegado a la bolita).

    Sirve para que el chat se DESPLIEGUE desde la bolita sin mover ni
    redimensionar la ventana: la ventana esta ya en su sitio y su tamano final,
    y lo unico que cambia es cuanto de ella se ve. Es barato (una region
    rectangular por fotograma) y no dispara el recolocado de los widgets de Tk,
    que era lo que daba tirones cuando se animaba con `geometry`."""
    if os.name != "nt":
        return
    try:
        gdi = ctypes.windll.gdi32
        an_total, al_total = int(an_total), int(al_total)
        an, al = max(8, int(an)), max(8, int(al))
        x0, y0 = an_total - an, al_total - al
        rgn = gdi.CreateRoundRectRgn(x0, y0, an_total + 1, al_total + 1,
                                     int(radio) * 2, int(radio) * 2)
        # OJO: aqui va winfo_id() Y NO hwnd_raiz(). Las ventanas del CHAT son
        # Toplevel: subir a GA_ROOT se salta la ventana del chat y acaba
        # recortando la de la bolita, y el chat se abre NEGRO (7/09/2026, Pau:
        # "ahora se abre negro el chat"). El truco de hwnd_raiz solo vale para
        # la ventana raiz del HUD, que es donde se comprobo (region=3, flags=3).
        ctypes.windll.user32.SetWindowRgn(win.winfo_id(), rgn, True)
    except Exception:
        pass


def copiar_al_portapapeles(texto):
    """Al portapapeles de Windows por la API, no por Tk.

    7/09/2026. `clipboard_clear()/clipboard_append()` de Tk NO deja el texto en
    el portapapeles de verdad: Tk se limita a decir "lo tengo yo" y a servirlo
    si alguien se lo pide mientras el proceso vive y bombea eventos. Probado en
    el PC de Pau: despues de copiar, `Get-Clipboard` devolvia vacio. Con
    OpenClipboard/SetClipboardData el texto queda puesto de verdad y sobrevive
    aunque se cierre el chat."""
    if os.name != "nt" or not texto:
        return False
    CF_UNICODETEXT, GMEM_MOVEABLE = 13, 0x0002
    u, k = ctypes.windll.user32, ctypes.windll.kernel32
    k.GlobalAlloc.restype = ctypes.c_void_p
    k.GlobalLock.restype = ctypes.c_void_p
    k.GlobalLock.argtypes = [ctypes.c_void_p]
    k.GlobalUnlock.argtypes = [ctypes.c_void_p]
    k.GlobalFree.argtypes = [ctypes.c_void_p]
    u.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
    u.SetClipboardData.restype = ctypes.c_void_p
    try:
        datos = ctypes.create_unicode_buffer(texto)
        tam = ctypes.sizeof(datos)
        h = k.GlobalAlloc(GMEM_MOVEABLE, tam)
        if not h:
            return False
        p = k.GlobalLock(h)
        ctypes.memmove(p, ctypes.byref(datos), tam)
        k.GlobalUnlock(h)
        # El portapapeles puede estar cogido por otra aplicacion un instante.
        for _ in range(10):
            if u.OpenClipboard(None):
                break
            time.sleep(0.02)
        else:
            k.GlobalFree(h)
            return False
        try:
            u.EmptyClipboard()
            if not u.SetClipboardData(CF_UNICODETEXT, h):
                k.GlobalFree(h)
                return False
        finally:
            u.CloseClipboard()
        return True                  # el bloque pasa a ser de Windows: no se libera
    except Exception:
        return False


def hwnd_raiz(win):
    """El HWND de VERDAD de una ventana de Tk.

    7/09/2026, el fallo de los avisos. `winfo_id()` NO devuelve la ventana de
    nivel superior: devuelve el HWND del widget, que en Windows es una ventana
    HIJA dentro de la de nivel superior. Todo lo que esta casa hacia con
    `SetWindowRgn(winfo_id())` se le estaba aplicando a la hija: medido con
    GetWindowRgnBox, la
    ventana de arriba no tenia region ninguna, y GetLayeredWindowAttributes
    fallaba porque el alfa y el color clave viven en la de arriba.
    Y hacia dano: la region de la hija impedia repintar la zona de fuera, asi
    que al encoger el panel quedaban ahi los pixeles del aviso anterior (Pau:
    "las notificaciones salen mal").

    SOLO PARA LA VENTANA RAIZ DEL HUD. En las del chat, que son Toplevel, subir
    a GA_ROOT se salta la ventana del chat y acaba recortando la de la bolita:
    el chat se abre NEGRO. Ahi se usa `winfo_id()`, como siempre."""
    h = win.winfo_id()
    if os.name != "nt":
        return h
    try:
        return ctypes.windll.user32.GetAncestor(h, 2) or h   # 2 = GA_ROOT
    except Exception:
        return h


def repintar_todo(win):
    """Obliga a Windows a redibujar la ventana ENTERA, marco incluido.

    7/09/2026, Pau: "las notificaciones salen mal". Al encogerse la ventana
    (aviso largo -> aviso corto -> sin aviso) quedaban trozos del panel viejo
    pintados al lado de la bolita: media palabra y un fondo negro que no se
    recortaba. No era el lienzo de Tk -vaciarlo no bastaba-, era la ventana
    `layered` de Windows, que conserva su bitmap y solo repinta lo que cree
    danado. Esto lo invalida entero y lo pinta ya."""
    if os.name != "nt":
        return
    try:
        RDW = 0x1 | 0x4 | 0x80 | 0x100 | 0x400   # INVALIDATE|ERASE|ALLCHILDREN|UPDATENOW|FRAME
        ctypes.windll.user32.RedrawWindow(hwnd_raiz(win), None, None, RDW)
    except Exception:
        pass


def region_hud(win, ancho, alto, anillo):
    """Recorta la ventana de la bolita a su silueta: un CIRCULO para el anillo
    (mas todo lo demas tal cual, que es donde va el panel del mensaje).

    Por que hace falta (7/09/2026, Pau: "la pelota sigue teniendo rayas negras
    fuera"): la transparencia de Tk es por COLOR CLAVE, y Windows solo recorta
    los pixeles que son EXACTAMENTE #010101. Los bordes suavizados de cada arco
    y los trazos mas atenuados quedan en un negro *casi* puro que NO se recorta:
    sobre el escritorio oscuro del sobremesa no se ve, pero sobre una web blanca
    son rayas negras sueltas alrededor de la bola. Con una region de Windows el
    recorte es geometrico y exacto: lo que cae fuera del circulo no existe,
    tenga el color que tenga."""
    if os.name != "nt":
        return
    try:
        gdi = ctypes.windll.gdi32
        ancho, alto, anillo = int(ancho), int(alto), int(anillo)
        if ancho < 8 or alto < 8 or anillo < 8:
            return
        cx, cy = ancho - anillo / 2.0, alto - anillo / 2.0
        r = anillo / 2.0
        rgn = gdi.CreateEllipticRgn(int(cx - r), int(cy - r),
                                    int(cx + r) + 1, int(cy + r) + 1)
        resto = ancho - anillo
        if resto > 8:
            # El panel del mensaje se deja entero: ya se dibuja opaco y con sus
            # esquinas, y recortarlo aqui solo serviria para dentarlo.
            pan = gdi.CreateRectRgn(0, 0, resto, alto)
            gdi.CombineRgn(rgn, rgn, pan, 2)            # 2 = RGN_OR
            gdi.DeleteObject(pan)
        ctypes.windll.user32.SetWindowRgn(hwnd_raiz(win), rgn, True)
    except Exception:
        pass


ETIQUETA_EQUIPO = re.compile(r"^\[Le hablo desde:[^\]]*\]\s*")


def sin_etiqueta_equipo(t):
    """Quita el "[Le hablo desde: X]" que el puente le pone a lo que escribe Pau.

    Sirve para DOS cosas y las dos importan: no ensuciar su burbuja, y poder
    COMPARAR lo que se acaba de enviar con lo que devuelve el hub. Sin esto, el
    7/09/2026, al empezar a etiquetar tambien el chat escrito (antes solo la voz),
    el mensaje pendiente ("hola") no casaba con el del hilo
    ("[Le hablo desde: el portatil] hola") y se pintaban LOS DOS: cada frase de
    Pau salia duplicada."""
    return ETIQUETA_EQUIPO.sub("", t or "")


def donde_trabaja():
    """Punto de la pantalla donde Pau esta ahora: el centro de la ventana que
    tiene delante y, si no hay, el raton. Devuelve None fuera de Windows."""
    if os.name != "nt":
        return None
    try:
        class _PUNTO(ctypes.Structure):
            _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

        class _RECT(ctypes.Structure):
            _fields_ = [("izq", ctypes.c_long), ("arr", ctypes.c_long),
                        ("der", ctypes.c_long), ("aba", ctypes.c_long)]
        u32 = ctypes.windll.user32
        hwnd = u32.GetForegroundWindow()
        rc = _RECT()
        if hwnd and u32.GetWindowRect(hwnd, ctypes.byref(rc)) and \
                rc.der > rc.izq and rc.aba > rc.arr:
            return ((rc.izq + rc.der) // 2, (rc.arr + rc.aba) // 2)
        pt = _PUNTO()
        if u32.GetCursorPos(ctypes.byref(pt)):
            return (pt.x, pt.y)
    except Exception:
        pass
    return None


def px(n):
    """Medida logica -> pixeles reales de esta pantalla."""
    return int(round(n * ESCALA))

DIR = os.path.dirname(os.path.abspath(__file__))
ESTADO = os.path.join(DIR, "estado.json")
MENSAJE = os.path.join(DIR, "mensaje.json")
# Interruptores de la bolita (escucha / mensajes). Los lee jarvis_voice.py.
AJUSTES_HUD = os.path.join(DIR, "hud-ajustes.json")
MODELO = os.path.join(DIR, "modelo.json")         # que modelo esta trabajando
DESPERTAR = os.path.join(DIR, "despertar.json")   # "pulsame y escuchame"
ABRIR_CHAT = os.path.join(DIR, "abrir-chat.json")  # que el chat salga solo
# Marca de que el chat estaba ABIERTO cuando la bolita se fue. Existe por una
# molestia real y repetida (7/09/2026, Pau: "por que se me ha cerrado ahora?"):
# cada despliegue reinicia la bolita, y con ella se cerraba la conversacion que
# el tenia delante. Con esta marca, al arrancar se vuelve a abrir sola; si la
# cerro EL (la cruz, Esc, o pulsando la bolita), la marca se borra y no vuelve.
CHAT_ABIERTO = os.path.join(DIR, "chat-abierto.json")
# Tamano, sitio y modo (bocadillo o GRANDE) del chat. Fichero PROPIO a
# proposito: `hud-ajustes.json` guarda los dos interruptores de golpe y eso ya
# dejo a Jarvis sordo 23 horas (tocar el de mensajes persistia el del micro tal
# y como estuviera). Aqui no se mezcla nada con nada.
CHAT_VENTANA = os.path.join(DIR, "hud-chat-ventana.json")
# Canal de PRUEBA: se escribe una ruta aqui y el chat hace como si Pau hubiera
# soltado ese fichero. Existe porque simular un arrastre de verdad desde fuera
# no se puede (se intento el 8/09/2026: mover el raton con SetCursorPos no
# arrastra), y sin esto no habia forma de mirar como queda la tarjeta del
# adjunto sin pedirselo a Pau cada vez.
SOLTAR_PRUEBA = os.path.join(DIR, "soltar-prueba.txt")
# Otro de diagnostico: si aparece este fichero, el chat apunta en el log si se
# ve o no y que ventana hay en cada punto que mira.
DIAG_CIERRE = os.path.join(DIR, "diag-cierre.txt")
IMAGEN_PS = os.path.join(DIR, "hud-imagen.ps1")   # ayudante para portapapeles/ficheros
IMAGEN_PNG = os.path.join(DIR, "chat-adjunto.png")      # lo que se manda al modelo
IMAGEN_MINI = os.path.join(DIR, "chat-adjunto-mini.png")  # la miniatura del chat
VOZ_WAV = os.path.join(DIR, "chat-voz.wav")       # lo ultimo que se ha escuchado
SIN_VENTANA = 0x08000000                          # CREATE_NO_WINDOW: nada de parpadeos

# El portapapeles de Windows guarda las imagenes como DIB, que ni Tk ni la
# biblioteca estandar saben leer. En vez de arrastrar una dependencia nueva se
# usa .NET a traves de PowerShell, que ya esta en la maquina: saca la imagen del
# portapapeles (o de un fichero), la reescala a un tamano razonable y deja dos
# PNG: el grande para el modelo y una miniatura para pintarla en la burbuja
# (Tk lee PNG desde 8.6, asi que la miniatura no necesita nada mas).
GUION_IMAGEN = r"""param([string]$Destino, [string]$Mini, [string]$Origen = "", [switch]$Pantalla)
Add-Type -AssemblyName System.Windows.Forms,System.Drawing
if ($Pantalla) {
  $b = [System.Windows.Forms.SystemInformation]::VirtualScreen
  $i = New-Object System.Drawing.Bitmap($b.Width, $b.Height)
  $gg = [System.Drawing.Graphics]::FromImage($i)
  $gg.CopyFromScreen($b.Location, [System.Drawing.Point]::Empty, $b.Size)
  $gg.Dispose()
} elseif ($Origen -ne "") { $i = [System.Drawing.Image]::FromFile($Origen) }
else { $i = [System.Windows.Forms.Clipboard]::GetImage() }
if ($i -eq $null) { exit 2 }
function Guardar($img, $ruta, $max) {
  $an = $img.Width; $al = $img.Height
  if ($an -gt $max) { $al = [int]($al * $max / $an); $an = $max }
  if ($al -gt $max) { $an = [int]($an * $max / $al); $al = $max }
  if ($an -lt 1) { $an = 1 }
  if ($al -lt 1) { $al = 1 }
  $b = New-Object System.Drawing.Bitmap($an, $al)
  $g = [System.Drawing.Graphics]::FromImage($b)
  $g.InterpolationMode = 'HighQualityBicubic'
  $g.DrawImage($img, 0, 0, $an, $al)
  $b.Save($ruta, [System.Drawing.Imaging.ImageFormat]::Png)
  $g.Dispose(); $b.Dispose()
  Write-Output "$an,$al"
}
$nada = Guardar $i $Destino 1280
$mini = Guardar $i $Mini 220
$i.Dispose()
Write-Output $mini
"""


def guion_imagen():
    """Deja el ayudante de PowerShell en disco (una vez) y devuelve su ruta."""
    try:
        if not os.path.exists(IMAGEN_PS) or \
                os.path.getsize(IMAGEN_PS) != len(GUION_IMAGEN.encode("utf-8")):
            with open(IMAGEN_PS, "w", encoding="utf-8") as f:
                f.write(GUION_IMAGEN)
    except OSError as e:
        anotar(f"no se pudo escribir {IMAGEN_PS}: {e}")
    return IMAGEN_PS


def capturar_imagen(origen="", pantalla=False):
    """Del portapapeles (origen vacio), de un fichero, o de la PANTALLA entera.
    Devuelve (ancho, alto) de la MINIATURA, o None si no habia imagen."""
    if os.name != "nt":
        return None
    orden = ["powershell", "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass",
             "-File", guion_imagen(), "-Destino", IMAGEN_PNG, "-Mini", IMAGEN_MINI]
    if pantalla:
        orden += ["-Pantalla"]
    elif origen:
        orden += ["-Origen", origen]
    try:
        r = subprocess.run(orden, capture_output=True, timeout=25,
                           creationflags=SIN_VENTANA)
        if r.returncode != 0:
            return None
        ultima = [l for l in r.stdout.decode("utf-8", "replace").split() if "," in l]
        an, al = ultima[-1].split(",")
        return int(an), int(al)
    except Exception as e:
        anotar(f"capturar_imagen: {type(e).__name__}: {e}")
        return None


def reproducir(ruta):
    """Suena el WAV sin bloquear la interfaz. NO toca el volumen del sistema:
    Pau pidio expresamente que no se le baje ni se le silencie nada."""
    if os.name != "nt":
        return
    try:
        import winsound
        winsound.PlaySound(ruta, winsound.SND_FILENAME | winsound.SND_ASYNC)
    except Exception as e:
        anotar(f"reproducir: {type(e).__name__}: {e}")
ERRLOG = os.path.join(DIR, "hud-error.log")

# ---------------------------------------------------------------- #
# Paleta: corta y consistente. Un acento (cian) y una escala de grises
# azulados. El ambar NO es un parche: es el unico color de aviso, y solo
# aparece cuando trabaja un modelo suplente.
# ---------------------------------------------------------------- #
# 7/09/2026 - NEGRO PURO, y esto es un arreglo, no un capricho. El color clave
# era #010101 y en el portatil la ventana se pintaba (0,0,0) medido en pantalla:
# como no coincidia ni por uno, Windows NO recortaba nada y la bolita salia
# dentro de un CUADRADO NEGRO (lo que Pau describia como "rayas negras fuera" y
# "un aro negro fuera de la bola"). Con negro puro el recorte coincide siempre.
# Regalo de propina: como `atenuar()` mezcla HACIA este color, ahora los trazos
# que se desvanecen acaban siendo transparentes de verdad en vez de quedarse en
# un gris oscuro que sobre fondo claro se ve como rayas.
FONDO = "#000000"          # color que Windows recorta: alrededor de las formas

PANEL_FONDO = "#08141A"    # OPACO: la letra se suaviza contra esto, no contra el recorte
PANEL_ALTO = "#0C1F28"     # franja de la cabecera, un punto mas clara
AZUL_FUERTE = "#4FD8FF"
AZUL_MEDIO = "#1B6E86"
AZUL_CLARO = "#AEEEFF"
BLANCO_HUD = "#EAFBFF"     # el nucleo cuando esta a tope
AMBAR = "#FFB020"          # el primario se quedo sin cuota: trabaja un suplente
AMBAR_STOP = "#FF9A3C"     # el boton de parar mientras Jarvis trabaja

# --- chat ---
CHAT_FONDO = "#040C11"     # el mas oscuro de todos: las burbujas flotan sobre el
CHAT_BARRA = "#0A1A23"     # cabecera y pie
CHAT_LINEA = "#123544"     # separadores y filetes
BURB_JARVIS = "#0E2531"    # lo que dice el: una tarjeta apenas mas clara
BURB_JARVIS_B = "#1A4E5F"
BURB_PAU = "#16506A"       # lo que dice Pau: mismo azul, mas presente
BURB_PAU_B = "#3390AC"
TEXTO_JARVIS = "#D9F5FF"   # texto principal
TEXTO_PAU = "#F4FDFF"
GRIS_HORA = "#537F8F"      # metadatos: hora, ayudas, rotulos
COMPOSITOR = "#0E2836"     # la pastilla donde se escribe

# ---------------------------------------------------------------- #
# Medidas, en unidades LOGICAS: px() las lleva a los pixeles reales de cada
# pantalla, asi se ve del mismo tamano fisico en el sobremesa (96 ppp) y en el
# portatil (192 ppp).
# ---------------------------------------------------------------- #
ANILLO = px(72)            # cuadro del anillo
HUECO = px(6)              # entre el panel y el anillo
PAD = px(9)                # margen interior del panel
LINEAS_VISIBLES = 3
MAX_PAGINAS = 3            # pasado esto, se recorta con puntos suspensivos
MARGEN_PANTALLA = px(16)
MARGEN_ABAJO = px(64)      # hueco para la barra de tareas
N_BARRAS = 24              # barras de audio alrededor del nucleo al hablar

# ---------------------------------------------------------------- #
# Perfil de cada estado. Todo esto se INTERPOLA: al cambiar de estado el
# anillo no pega un salto, se desliza hacia el perfil nuevo.
#   vel     grados por fotograma (de 33 ms) del giro base
#   energia cuanto brilla y cuanto se abre la corona (0..1)
#   acento  color dominante
#   rotulo  como se llama el estado en las cabeceras
# ---------------------------------------------------------------- #
PERFILES = {
    # 7/09/2026: "vel" estaba en 0.20 y a Pau le parecia PARADO ("la esfera y las
    # subesferas lo veo parado"). En reposo tiene que seguir girando despacio
    # pero visible: es lo que dice que Jarvis esta vivo esperandole.
    # 7/09/2026 - Pau: "estan como mas apagados, las lineas las quiero como
    # cuando pulso". No era (solo) el brillo: en reposo el ACENTO era AZUL_MEDIO,
    # un azul oscuro, y la energia 0.10. Por eso el reactor parecia apagado
    # mientras no pasara nada, que es el 95% del tiempo. Ahora en reposo lleva el
    # mismo cian que cuando trabaja y bastante energia; lo unico que se queda
    # tranquilo es la VELOCIDAD de giro, que es lo que distingue "parado" de
    # "trabajando" sin apagar el dibujo.
    "dormido":    {"vel": 0.30, "energia": 0.58, "acento": AZUL_FUERTE, "rotulo": "EN REPOSO"},
    "escuchando": {"vel": 0.85, "energia": 0.60, "acento": AZUL_FUERTE, "rotulo": "ESCUCHANDO"},
    "pensando":   {"vel": 3.10, "energia": 0.92, "acento": AZUL_FUERTE, "rotulo": "PENSANDO"},
    "hablando":   {"vel": 1.50, "energia": 1.00, "acento": AZUL_CLARO,  "rotulo": "HABLANDO"},
    "mostrando":  {"vel": 0.70, "energia": 0.45, "acento": AZUL_FUERTE, "rotulo": "EN PANTALLA"},
}
PERFIL_BASE = PERFILES["dormido"]


# ---------------------------------------------------------------- #
# Color: mezclas y "falso alfa"
# ---------------------------------------------------------------- #
_CACHE_COLOR = {}


def _a_rgb(c):
    c = c.lstrip("#")
    return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)


def tam_legible(n):
    """420 -> '420 B'; 15360 -> '15 KB'. Como lo ensena cualquier chat."""
    try:
        n = float(n)
    except (TypeError, ValueError):
        return ""
    for unidad in ("B", "KB", "MB", "GB"):
        if n < 1024 or unidad == "GB":
            if unidad in ("B", "KB"):
                return f"{int(round(n))} {unidad}"
            return (f"{n:.1f}".rstrip("0").rstrip(".")) + " " + unidad
        n /= 1024.0


def carpeta_descargas():
    """Donde se dejan los documentos que manda Jarvis. En un Windows en espanol
    la carpeta es "Descargas" y en uno en ingles "Downloads": se coge la que
    exista, y si no hay ninguna se guarda al lado del propio HUD."""
    casa = os.path.expanduser("~")
    for nombre in ("Downloads", "Descargas"):
        c = os.path.join(casa, nombre)
        if os.path.isdir(c):
            destino = os.path.join(c, "Jarvis")
            try:
                os.makedirs(destino, exist_ok=True)
                return destino
            except OSError:
                return c
    destino = os.path.join(DIR, "documentos")
    try:
        os.makedirs(destino, exist_ok=True)
    except OSError:
        return DIR
    return destino


def mezclar(c1, c2, t):
    """Color intermedio entre c1 y c2. Con cache: se llama decenas de veces por
    fotograma y siempre con los mismos pocos valores."""
    t = 0.0 if t < 0 else (1.0 if t > 1 else t)
    clave = (c1, c2, int(t * 100))
    hecho = _CACHE_COLOR.get(clave)
    if hecho:
        return hecho
    t = clave[2] / 100.0
    r1, g1, b1 = _a_rgb(c1)
    r2, g2, b2 = _a_rgb(c2)
    hecho = "#%02X%02X%02X" % (int(r1 + (r2 - r1) * t),
                               int(g1 + (g2 - g1) * t),
                               int(b1 + (b2 - b1) * t))
    _CACHE_COLOR[clave] = hecho
    return hecho


def atenuar(color, t):
    """El falso canal alfa: mezcla el color hacia el color RECORTADO. A t=0 el
    trazo se vuelve transparente de verdad, asi que se puede desvanecer."""
    return mezclar(FONDO, color, t)


# --- EL RECOLECTOR DE BASURA COMO SOSPECHOSO (9/09/2026) ---------------- #
# Pau: "hay minimomentos donde la imagen se laguea y mete un minitiron cada
# bastante". Un tiron ESPACIADO en un bucle que por dentro va regular huele a
# pausa del recolector: la bolita crea y tira decenas de figuras por fotograma,
# y cuando a Python le toca barrer la generacion vieja para el bucle de Tk.
# Esto lo cronometra para poder acusarle o descartarle con numeros.
_GC = {"n": 0, "ms": 0.0, "max": 0.0, "t0": 0.0}


def _gc_ojo(fase, info):
    if fase == "start":
        _GC["t0"] = time.perf_counter()
    elif _GC["t0"]:
        ms = (time.perf_counter() - _GC["t0"]) * 1000.0
        _GC["n"] += 1
        _GC["ms"] += ms
        if ms > _GC["max"]:
            _GC["max"] = ms


gc.callbacks.append(_gc_ojo)


def gc_resumen(reiniciar=False):
    r = f"{_GC['n']}x {_GC['ms']:.1f} ms (pico {_GC['max']:.1f})"
    if reiniciar:
        _GC.update(n=0, ms=0.0, max=0.0)
    return r


def colorref(color):
    """#RRGGBB -> el entero que usa Windows, que va al reves (0x00BBGGRR)."""
    r, g, b = (int(color[i:i + 2], 16) for i in (1, 3, 5))
    return (b << 16) | (g << 8) | r


# ROTACION DEL LOG (17/09/2026). hud-error.log llevaba desde el 31/08 sin
# cortarse: 5 MB y 35.000 lineas, casi todas MEDIDOR. Pasado el tope se aparta
# a hud-error.log.1 (se machaca el anterior) y se empieza uno nuevo. Se mira el
# tamano cada 200 escrituras: un stat por linea seria gasto tonto.
ERRLOG_TOPE = 2 * 1024 * 1024
_ANOTAR = {"n": 0}


def _rotar_log(ruta, tope=ERRLOG_TOPE):
    try:
        if os.path.getsize(ruta) > tope:
            os.replace(ruta, ruta + ".1")
    except OSError:
        pass


def anotar(msg):
    _ANOTAR["n"] += 1
    if _ANOTAR["n"] % 200 == 1:
        _rotar_log(ERRLOG)
    try:
        with open(ERRLOG, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%F %T')} {msg}\n")
    except OSError:
        pass


def vigilar_atascos(hud, umbral=1.0):
    """QUIEN SE QUEDA CON EL HILO (17/09/2026).

    El medidor sabia decir "4557 ms sin pintar, 4312 de CPU nuestra", pero no
    QUE estaba haciendo el hilo principal en esos segundos: un TIRON se anota
    cuando ya ha pasado, y para entonces la pila ya no existe. Este hilo aparte
    mira cada 200 ms cuando empezo el ultimo tick; si el hilo principal lleva
    mas de `umbral` segundos sin volver, copia SU pila (sys._current_frames) y
    la apunta como ATASCO. Tk suelta el GIL mientras trabaja en C, asi que la
    pila se puede leer aunque el atasco este dentro de Tcl. Como mucho tres
    fotos por atasco y un atasco cada 10 s: no puede inundar el log."""
    import sys as _sys, traceback as _tb
    principal = threading.main_thread().ident

    def bucle():
        visto_t0, fotos, ultimo = 0.0, 0, 0.0
        while True:
            time.sleep(0.2)
            try:
                t0 = getattr(hud, "_m_t0_prev", 0.0)
                if not t0:
                    continue
                parado = time.perf_counter() - t0
                if parado < umbral:
                    continue
                if t0 != visto_t0:
                    visto_t0, fotos = t0, 0
                    if time.time() - ultimo < 10.0:
                        fotos = 99            # atasco muy seguido: solo se cuenta
                if fotos >= 3 or parado < umbral * (1 + 1.5 * fotos):
                    continue
                fotos += 1
                ultimo = time.time()
                marco = _sys._current_frames().get(principal)
                pila = _tb.extract_stack(marco)[-14:] if marco is not None else []
                anotar(f"ATASCO: {parado*1000:.0f} ms sin volver al bucle | "
                       + " <- ".join(f"{f.name}:{f.lineno}" for f in reversed(pila)))
            except Exception as e:
                anotar(f"ATASCO: el vigilante fallo: {type(e).__name__}: {e}")
                time.sleep(5)

    threading.Thread(target=bucle, name="vigilar_atascos", daemon=True).start()


# ---------------------------------------------------------------------- #
# Soltar ficheros encima de una ventana (WM_DROPFILES)
# ---------------------------------------------------------------------- #
# Sustituye a `windnd`. El porque esta arriba, en "SOLTAR FICHEROS": aquella
# leia el procedimiento de ventana anterior como un entero de 32 bits y
# reenviaba los mensajes del chat a una direccion truncada.

WM_DROPFILES = 0x0233
WM_NCDESTROY = 0x0082
GWLP_WNDPROC = -4
GA_ROOT = 2

# --- para el vigia de la bolita (8/09/2026, "la burbuja desaparece") ---
GWL_EXSTYLE = -20
WS_EX_TOPMOST = 0x00000008
HWND_TOPMOST = -1
SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE = 0x0001, 0x0002, 0x0010
SW_SHOWNA = 8
LWA_ALPHA = 0x00000002
LWA_COLORKEY = 0x00000001
MONITOR_DEFAULTTONULL = 0
MSGFLT_ALLOW = 1

_ES64 = ctypes.sizeof(ctypes.c_void_p) == 8
LRESULT = ctypes.c_longlong if _ES64 else ctypes.c_long
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT,
                             ctypes.c_void_p, ctypes.c_void_p)

_u32 = ctypes.WinDLL("user32", use_last_error=True)
_shell = ctypes.WinDLL("shell32", use_last_error=True)

# En 64 bits solo existe la variante Ptr; en 32 bits solo la corta. Y SIEMPRE
# la W: sobre una ventana Unicode (Tk las crea asi) la variante A no devuelve
# el procedimiento, sino un manejador opaco.
_GetLong = getattr(_u32, "GetWindowLongPtrW", None) or _u32.GetWindowLongW
_SetLong = getattr(_u32, "SetWindowLongPtrW", None) or _u32.SetWindowLongW
_GetLong.restype = ctypes.c_void_p          # <- lo que a windnd le faltaba
_GetLong.argtypes = (wintypes.HWND, ctypes.c_int)
_SetLong.restype = ctypes.c_void_p
_SetLong.argtypes = (wintypes.HWND, ctypes.c_int, ctypes.c_void_p)
_u32.CallWindowProcW.restype = LRESULT
_u32.CallWindowProcW.argtypes = (ctypes.c_void_p, wintypes.HWND, wintypes.UINT,
                                 ctypes.c_void_p, ctypes.c_void_p)
_u32.DefWindowProcW.restype = LRESULT
_u32.DefWindowProcW.argtypes = (wintypes.HWND, wintypes.UINT,
                                ctypes.c_void_p, ctypes.c_void_p)
_u32.GetAncestor.restype = wintypes.HWND
_u32.GetAncestor.argtypes = (wintypes.HWND, wintypes.UINT)
_u32.GetParent.restype = wintypes.HWND
_u32.GetParent.argtypes = (wintypes.HWND,)
_u32.GetForegroundWindow.restype = wintypes.HWND
_u32.GetForegroundWindow.argtypes = ()
_u32.SetWindowPos.restype = wintypes.BOOL
_u32.SetWindowPos.argtypes = (wintypes.HWND, wintypes.HWND, ctypes.c_int,
                              ctypes.c_int, ctypes.c_int, ctypes.c_int,
                              wintypes.UINT)
_u32.GetLayeredWindowAttributes.restype = wintypes.BOOL
_u32.GetLayeredWindowAttributes.argtypes = (
    wintypes.HWND, ctypes.POINTER(wintypes.DWORD),
    ctypes.POINTER(ctypes.c_ubyte), ctypes.POINTER(wintypes.DWORD))
_u32.MonitorFromWindow.restype = wintypes.HANDLE
_u32.MonitorFromWindow.argtypes = (wintypes.HWND, wintypes.DWORD)
_u32.IsWindowVisible.restype = wintypes.BOOL
_u32.IsWindowVisible.argtypes = (wintypes.HWND,)
_u32.ShowWindow.restype = wintypes.BOOL
_u32.ShowWindow.argtypes = (wintypes.HWND, ctypes.c_int)
_u32.GetWindowThreadProcessId.restype = wintypes.DWORD
_u32.GetWindowThreadProcessId.argtypes = (wintypes.HWND,
                                          ctypes.POINTER(wintypes.DWORD))


class _PUNTO(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


_u32.WindowFromPoint.restype = wintypes.HWND
_u32.GetWindow.restype = wintypes.HWND
_u32.GetWindow.argtypes = (wintypes.HWND, wintypes.UINT)


class _RECT_V(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


_u32.GetWindowRect.restype = wintypes.BOOL
_u32.GetWindowRect.argtypes = (wintypes.HWND, ctypes.POINTER(_RECT_V))
try:
    _dwm = ctypes.WinDLL("dwmapi")
    _dwm.DwmGetWindowAttribute.argtypes = (wintypes.HWND, wintypes.DWORD,
                                           ctypes.c_void_p, wintypes.DWORD)
except Exception:
    _dwm = None
_u32.WindowFromPoint.argtypes = (_PUNTO,)
_shell.DragQueryFileW.restype = wintypes.UINT
_shell.DragQueryFileW.argtypes = (ctypes.c_void_p, wintypes.UINT,
                                  ctypes.c_wchar_p, wintypes.UINT)
_shell.DragFinish.restype = None
_shell.DragFinish.argtypes = (ctypes.c_void_p,)
_shell.DragAcceptFiles.restype = None
_shell.DragAcceptFiles.argtypes = (wintypes.HWND, wintypes.BOOL)

# hwnd -> {"proc": el callback vivo, "viejo": puntero al de antes, "func": ...}
# La referencia al callback TIENE que vivir aqui: si el recolector se lo lleva,
# Windows seguira llamando a memoria liberada.
_SOLTAR = {}


def _soltar_rutas(hdrop):
    """Las rutas del HDROP, midiendo cada una ANTES de reservarle sitio.
    windnd pasaba el tamano del buffer en bytes donde Windows espera
    caracteres, con el buffer clavado en 260."""
    salida = []
    cuantos = _shell.DragQueryFileW(hdrop, 0xFFFFFFFF, None, 0)
    for i in range(cuantos):
        largo = _shell.DragQueryFileW(hdrop, i, None, 0)     # sin el nulo final
        if not largo:
            continue
        hueco = ctypes.create_unicode_buffer(largo + 1)
        if _shell.DragQueryFileW(hdrop, i, hueco, largo + 1):
            salida.append(hueco.value)
    return salida


def _soltar_abrir_paso(hwnd):
    """UIPI: si el HUD y el Explorador corren con privilegios distintos,
    Windows descarta los mensajes de soltar EN SILENCIO -- el enganche se
    instala sin error y aun asi no llega nada. Se piden a mano."""
    try:
        cwmf = getattr(_u32, "ChangeWindowMessageFilterEx", None)
        if cwmf:
            cwmf.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.DWORD,
                             ctypes.c_void_p)
            for msg in (WM_DROPFILES, 0x004A, 0x0049):   # +COPYDATA +COPYGLOBALDATA
                cwmf(hwnd, msg, MSGFLT_ALLOW, None)
        # Y la version vieja, que vale para TODO el proceso: la Ex solo cubre la
        # ventana que se le da, y el bloque de datos del fichero puede entrar
        # por otra (el marco, o la ventana que Windows elija).
        cwmf_viejo = getattr(_u32, "ChangeWindowMessageFilter", None)
        if cwmf_viejo:
            cwmf_viejo.argtypes = (wintypes.UINT, wintypes.DWORD)
            for msg in (WM_DROPFILES, 0x004A, 0x0049):
                cwmf_viejo(msg, MSGFLT_ALLOW)
    except Exception as e:
        anotar(f"soltar: no he podido abrir el filtro UIPI: {type(e).__name__}: {e}")


def _soltar_ventanas(ventana):
    """El hwnd de la ventana Y el de su marco de Windows.

    winfo_id() de un Toplevel devuelve la ventana INTERIOR de Tk (clase
    TkChild), no el marco que ve Windows (TkTopLevel), y el marco no existe
    hasta que Tk pinta la ventana. Se enganchan las dos.

    No hace falta bajar a los canvas hijos: el arrastre de Windows sube por los
    padres buscando quien acepta ficheros. Comprobado con un arrastre de verdad
    (portatil, 8/09/2026 14:31): el fichero llego con solo estas dos."""
    hwnd = ventana.winfo_id() if hasattr(ventana, "winfo_id") else int(ventana)
    hwnds = [hwnd]
    try:
        for quien in (_u32.GetParent(hwnd), _u32.GetAncestor(hwnd, GA_ROOT)):
            if quien and quien not in hwnds:
                hwnds.append(quien)
    except Exception:
        pass
    return hwnds


def _soltar_enganchar_uno(hwnd, func):
    if hwnd in _SOLTAR:
        _SOLTAR[hwnd]["func"] = func
        return True

    def proc(h, msg, wp, lp):
        # POR AQUI PASAN TODOS LOS MENSAJES DE LA VENTANA. Durante la animacion
        # de apertura son cientos (cada fotograma cambia el alfa y la region),
        # y cualquier cosa que se haga aqui se nota en la fluidez -- 8/09/2026,
        # Pau: "cuando sale se peta un poco la animacion". Que siga siendo dos
        # comparaciones y a reenviar.
        # Blindado entero: una excepcion que cruce de vuelta hacia Windows deja
        # el proceso en un estado del que no se vuelve.
        try:
            if msg == WM_DROPFILES:
                try:
                    rutas = _soltar_rutas(wp)
                finally:
                    _shell.DragFinish(wp)      # pase lo que pase, se suelta
                # Se relee del registro: al cerrar el chat se cambia por una que
                # no hace nada, y la de la clausura seguiria viva.
                _SOLTAR.get(h, {}).get("func", lambda r: None)(rutas)
                return 0
            if msg == WM_NCDESTROY:
                # La ventana se muere: salir de la cadena ANTES de que Windows
                # se lleve por delante lo que hay debajo.
                datos = _SOLTAR.pop(h, None)
                viejo = datos["viejo"] if datos else None
                if viejo:
                    _SetLong(h, GWLP_WNDPROC, viejo)
                    return _u32.CallWindowProcW(viejo, h, msg, wp, lp)
                return _u32.DefWindowProcW(h, msg, wp, lp)
        except Exception as e:
            anotar(f"soltar: fallo en el procedimiento: {type(e).__name__}: {e}")
        datos = _SOLTAR.get(h)
        viejo = datos["viejo"] if datos else None
        if viejo:
            return _u32.CallWindowProcW(viejo, h, msg, wp, lp)
        return _u32.DefWindowProcW(h, msg, wp, lp)

    cb = WNDPROC(proc)
    _SOLTAR[hwnd] = {"proc": cb, "viejo": None, "func": func}
    viejo = _SetLong(hwnd, GWLP_WNDPROC, ctypes.cast(cb, ctypes.c_void_p))
    if not viejo:
        _SOLTAR.pop(hwnd, None)
        anotar(f"soltar: no he podido enganchar la ventana {hwnd:#x}: "
               f"error {ctypes.get_last_error()}")
        return False
    _SOLTAR[hwnd]["viejo"] = viejo
    _shell.DragAcceptFiles(hwnd, True)
    _soltar_abrir_paso(hwnd)
    return True


def enganchar_soltar(ventana, func):
    """Deja la ventana lista para recibir ficheros del Explorador.

    `func(rutas)` se llama DENTRO del procedimiento de ventana, en el hilo de
    Tk: que se limite a encolar (v.after(0, ...)) y devuelva el control."""
    try:
        hwnds = _soltar_ventanas(ventana)
    except Exception as e:
        anotar(f"soltar: no he podido mirar la ventana: {type(e).__name__}: {e}")
        return False
    bien, nuevas = False, []
    for hwnd in hwnds:
        try:
            if hwnd not in _SOLTAR:
                nuevas.append(hwnd)
            bien = _soltar_enganchar_uno(hwnd, func) or bien
        except Exception as e:
            anotar(f"soltar: enganche fallido en {hwnd:#x}: {type(e).__name__}: {e}")
    if bien and nuevas:
        cuales = " ".join(f"{h:#x}" for h in nuevas)
        anotar(f"soltar: listo en {cuales} ({len(_SOLTAR)} enganche(s) vivos)")
    return bien


def desenganchar_soltar(ventana=None):
    """Devuelve TODAS las ventanas enganchadas a su procedimiento de siempre.

    Hay que llamarlo antes de destruir el chat: se abre y se cierra decenas de
    veces por sesion, y windnd no desenganchaba nunca (por eso llevaba un tope
    de 200 enganches "para proteger el equipo"). Como solo hay un chat a la vez,
    se sueltan todos los enganches vivos; `ventana` sobra y se queda por no
    cambiar la llamada."""
    # Se recorre lo REGISTRADO, no lo que diga la ventana: cuando esto se llama
    # el chat ya se esta cerrando y sus hijas pueden haber desaparecido.
    for hwnd in list(_SOLTAR):
        datos = _SOLTAR.get(hwnd)
        if not datos:
            continue
        try:
            actual = _GetLong(hwnd, GWLP_WNDPROC)
            mio = ctypes.cast(datos["proc"], ctypes.c_void_p).value
            if actual == mio and datos["viejo"]:
                _SetLong(hwnd, GWLP_WNDPROC, datos["viejo"])
                _SOLTAR.pop(hwnd, None)
            else:
                # Alguien ha encadenado por encima: deshacerlo por en medio
                # dejaria la ventana apuntando a lo que no es. Se queda, callado.
                datos["func"] = lambda rutas: None
                anotar(f"soltar: {hwnd:#x} tiene otro enganche encima; solo se calla")
            _shell.DragAcceptFiles(hwnd, False)
        except Exception as e:
            anotar(f"soltar: no he podido desenganchar: {type(e).__name__}: {e}")
    anotar(f"soltar: desenganchado ({len(_SOLTAR)} enganche(s) vivos)")


def consumir(ruta):
    """Vacia el fichero de mensaje. Se llama en cuanto el mensaje caduca y al
    arrancar: asi la burbuja NO se queda fija, y ni un reinicio de la app ni una
    relectura resucitan un mensaje viejo (el fallo que veia Pau: mensaje.json
    conservaba un texto de hacia una hora y la burbuja seguia en pantalla)."""
    try:
        with open(ruta, "w", encoding="utf-8") as f:
            f.write("{}")
    except OSError:
        pass


def guardar_ajuste_hud(clave, valor):
    """# AUDIO-PERSISTENTE 8/10/2026: escribe UNA clave de hud-ajustes.json sin pisar las otras."""
    try:
        d = leer_json(AJUSTES_HUD) or {}
        d[clave] = valor
        tmp = AJUSTES_HUD + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f)
        os.replace(tmp, AJUSTES_HUD)
    except Exception as e:
        anotar(f"ajustes: {e}")


# DESPLIEGUE-UNICO 8/10/2026: el hilo del chat se guarda en local.
# El hub ya sirve la conversacion continua (aunque OpenClaw estrene sesion), y
# esto cubre lo demas: al relanzarse la ruedita (cada despliegue, cada reinicio
# de la tarea) o si el hub no contesta, el chat sale con lo que ya habia.
HILO_LOCAL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "hilo-local.json")
HILO_LOCAL_MAX = 300
_HILO_LOCAL = {"msgs": None, "firma": None}


def _clave_hilo(m):
    return (m.get("role"), m.get("ts") or "", (m.get("text") or "").strip())


def hilo_local_leer():
    if _HILO_LOCAL["msgs"] is None:
        try:
            with open(HILO_LOCAL, encoding="utf-8") as f:
                d = json.load(f)
            _HILO_LOCAL["msgs"] = [m for m in d if isinstance(m, dict)] if isinstance(d, list) else []
        except Exception:
            _HILO_LOCAL["msgs"] = []
    return list(_HILO_LOCAL["msgs"])


def hilo_local_fusionar(msgs):
    """Une lo del hub con lo guardado (sin duplicar) y lo guarda. Devuelve lo
    que hay que pintar: lo del hub manda; lo guardado solo rellena por arriba
    (mensajes mas viejos que el primero que da el hub)."""
    guardado = hilo_local_leer()
    if not msgs:
        return guardado[-60:]
    claves = {_clave_hilo(m) for m in msgs}
    primero = min((m.get("ts") or "") for m in msgs) if msgs else ""
    previos = [m for m in guardado if _clave_hilo(m) not in claves
               and (m.get("ts") or "") and (m.get("ts") or "") < primero]
    total = previos + [m for m in msgs if m.get("ts")]
    total = total[-HILO_LOCAL_MAX:]
    firma = (len(total), _clave_hilo(total[-1]) if total else None)
    if firma != _HILO_LOCAL["firma"]:
        _HILO_LOCAL["firma"] = firma
        _HILO_LOCAL["msgs"] = total
        try:
            tmp = HILO_LOCAL + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(total, f, ensure_ascii=False)
            os.replace(tmp, HILO_LOCAL)
        except Exception:
            pass
    # Se pinta lo del hub + lo que solo esta en local por arriba (max 60).
    return (previos[-max(0, 60 - len(msgs)):] if len(msgs) < 60 else []) + list(msgs)


def leer_json(ruta):
    # utf-8-sig: PowerShell escribe mensaje.json con BOM y json.load lo rechaza
    try:
        with open(ruta, encoding="utf-8-sig") as f:
            return json.load(f)
    except Exception:
        return {}


def escribir_json_atomico(ruta, datos):
    """Escribe a un .tmp y renombra. Sin esto el cliente de voz puede leer el
    fichero a medio escribir y quedarse sin la senal."""
    tmp = ruta + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(datos, f, ensure_ascii=False)
        os.replace(tmp, ruta)
        return True
    except OSError as e:
        anotar(f"no se pudo escribir {ruta}: {type(e).__name__}: {e}")
        return False


_MD_NEGRITA = re.compile(r"\*\*(.+?)\*\*", re.S)
_MD_CURSIVA = re.compile(r"(?<!\*)\*(?!\s)(.+?)(?<!\s)\*(?!\*)", re.S)
_MD_CODIGO = re.compile(r"`{1,3}([^`]*)`{1,3}", re.S)
_MD_TITULO = re.compile(r"^#{1,6}\s*", re.M)
_MD_VINETA = re.compile(r"^\s*[-*]\s+", re.M)
_MD_REGLA = re.compile(r"^\s*([-*_])\1{2,}\s*$", re.M)
_MD_SEPARADOR = re.compile(r"^[ \t]*\|?[\s:|-]*\|[\s:|-]*$\n?", re.M)  # la fila |:--|--:| de las tablas


# --- Ficheros que manda JARVIS ------------------------------------------------
# 10/09/2026 - Pau: "no veo los documentos que me adjunta". Cuando el agente
# tiene un fichero que darle escribe una linea "MEDIA:/ruta/al/fichero.pdf": es
# el marcador de OpenClaw, y en Telegram el canal lo convierte en un adjunto de
# verdad. El chat de la bolita recibe la respuesta como TEXTO PLANO, asi que esa
# linea se quedaba ahi tal cual -una ruta del SERVIDOR, que ademas desde Windows
# no existe- y el documento no aparecia por ningun lado.
# Aqui se sacan del texto y se pintan como tarjeta pulsable; el fichero se baja
# del hub (que es quien lo tiene) y se abre con el programa de siempre.
# El marcador suele ir en su propia linea, pero el modelo tambien lo cuela en
# mitad de una frase ("Le dejo el informe. MEDIA:/home/..."), y en negrita: se
# admite en cualquier sitio mientras la ruta llegue hasta el fin de la linea.
# "MEDIA:" es el marcador de verdad y vale en cualquier sitio de la linea;
# "Adjunto:" y "Fichero:" solo al principio, que si no se comen frases normales
# ("El fichero: C:\\...\\cv.pdf" no es un adjunto, es una explicacion).
_ADJ_MARCA = re.compile(
    r"(?:(?:^|(?<=[\s*_(\[>]))MEDIA|^[ \t>*_-]*(?:ADJUNTO|FICHERO))"
    r"\s*:\s*(\S.*?)[ \t*_)\]]*$",
    re.I | re.M)


def extraer_adjuntos(texto):
    """(texto sin las lineas de marcador, [rutas]). Solo cuentan las rutas
    absolutas: un "MEDIA: la nota de prensa" es una frase, no un fichero."""
    t = str(texto or "")
    rutas = []

    def _cazar(m):
        r = m.group(1).strip().strip("`\"'<>()[]")
        # Rutas de Linux (/home/...), de Windows (C:\...) y las media:// de OpenClaw
        if r.startswith("/") or r.startswith("~/") or re.match(r"^[a-zA-Z]:[\\/]", r) \
                or r.lower().startswith("media://"):
            if r not in rutas:
                rutas.append(r)
            return ""            # fuera del texto: la tarjeta lo dice mejor
        return m.group(0)

    t = _ADJ_MARCA.sub(_cazar, t)
    if rutas:
        # Si el marcador venia en negrita ("**MEDIA:/tmp/a.png**") se queda el
        # ** de apertura colgando al final de la linea: fuera.
        t = re.sub(r"[ \t]*(\*\*|__)[ \t]*$", "", t, flags=re.M)
    return re.sub(r"\n{3,}", "\n\n", t).strip(), rutas


def limpiar_md(texto):
    """El agente responde en Markdown y aqui no hay quien lo pinte: los
    asteriscos sueltos se leian fatal. Se quitan las marcas y se dejan vinetas
    de verdad. No se intenta 'renderizar' nada: es un chat, no un navegador."""
    t = str(texto or "")
    t = _MD_CODIGO.sub(r"\1", t)
    t = _MD_NEGRITA.sub(r"\1", t)
    t = _MD_CURSIVA.sub(r"\1", t)
    t = _MD_TITULO.sub("", t)
    t = _MD_REGLA.sub("", t)
    t = _MD_SEPARADOR.sub("", t)
    # Las tablas en un chat estrecho son ilegibles con las barras a la vista.
    # Se quedan las celdas separadas por un punto medio, que se lee de corrido.
    filas = []
    for linea in t.split("\n"):
        limpia = linea.strip()
        if limpia.startswith("|") and limpia.endswith("|") and limpia.count("|") > 2:
            celdas = [c.strip() for c in limpia.strip("|").split("|") if c.strip()]
            filas.append("  ·  ".join(celdas) if celdas else "")
        else:
            filas.append(linea)
    t = "\n".join(filas)
    t = _MD_VINETA.sub("  •  ", t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()


# --- Bordes suaves ------------------------------------------------------------
# Pau, 6/09/2026: "esta muy pixelado". Y no era la pantalla: medido, su monitor
# va a 2560x1440 con escala 100%, sin estirado de Windows. La causa es que **el
# lienzo de Tk no suaviza bordes**: cada esquina redondeada y cada arco salen en
# escalera. Se arregla dibujando la figura con Pillow a 4x y reduciendola con
# suavizado (supermuestreo), que es lo que hace un motor grafico de verdad.
# Pillow 11.2.1 ya esta en el Python del PC: no anade dependencias.
SUPER = 3                      # supermuestreo (3 basta; 4 costaba el doble)
_cache_suave = {}              # (clave) -> PhotoImage, para no redibujar cada tick

try:
    from PIL import Image, ImageDraw, ImageTk
    HAY_PIL = True
except Exception:
    HAY_PIL = False


def _a_rgb(c, fondo="#08141A"):
    """De '#RRGGBB' a tupla. Los colores del HUD son todos de esa forma."""
    c = (c or fondo).lstrip("#")
    if len(c) == 3:
        c = "".join(ch * 2 for ch in c)
    try:
        return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        return _a_rgb(fondo)


def rect_redondo(lienzo, x0, y0, x1, y1, r, **kw):
    """Rectangulo de esquinas redondeadas, con el borde SUAVIZADO.

    Si Pillow esta disponible se pinta a 4x y se reduce (bordes limpios); si no,
    se cae al poligono de Tk de siempre, que funciona pero sale dentado.
    """
    an, al = int(round(x1 - x0)), int(round(y1 - y0))
    relleno = kw.get("fill")
    # 7/09/2026 - REGRESION MIA: el suavizado por supermuestreo subio la bolita
    # de 1,4% a 17% de un nucleo. La causa: se llamaba tambien para elementos
    # PEQUENOS y ANIMADOS (el boton del micro late, los realces cambian de
    # color), y como el color entra en la clave de la cache, cada fotograma
    # generaba una imagen nueva con Pillow. Ahora solo se suaviza lo GRANDE y
    # quieto -- burbujas y paneles, que es donde se notaba la escalera-; lo
    # pequeno vuelve al poligono de Tk, que a ese tamano no se aprecia.
    # NUNCA sobre una superficie TRANSPARENTE (7/09/2026). Pau: "cuando muevo la
    # interfaz se ven cosas negras". La ventana es transparente por color clave:
    # Windows recorta lo que sea EXACTAMENTE FONDO (#010101). Una imagen de
    # Pillow reducida con suavizado tiene los bordes MEZCLADOS, asi que dejan de
    # ser ese color exacto, no se recortan y salen como manchas negras. Sobre el
    # anillo (lienzo transparente) se vuelve al poligono de Tk, que dibuja
    # directamente y no crea pixeles intermedios.
    try:
        _fondo_lienzo = lienzo.cget("bg")
    except Exception:
        _fondo_lienzo = PANEL_FONDO
    # 29/09/2026 - EL SUAVIZADO VUELVE, PERO REDUCIENDO POR AREA.
    #
    # El intento del 7/09 se retiro por tres pegas, y hoy se sabe que ninguna
    # era del suavizado en si:
    #
    #   1. "un difuminado raro". Era LANCZOS, y se puede medir. Ese filtro
    #      lleva lobulos NEGATIVOS, asi que alrededor de cada curva deja un
    #      reborde con valores FUERA del rango fondo-relleno: un aro mas oscuro
    #      que el fondo y otro mas claro que el relleno. Medido en una pastilla
    #      de 300x60 con radio 18 (fondo R=4, relleno R=14): LANCZOS saca
    #      minimo 3 y maximo 15, con 100 pixeles fuera de rango; `reduce(S)`
    #      saca 4 y 14 clavados, CERO pixeles fuera. Ese aro es lo que Pau veia
    #      como difuminado. `Image.reduce(S)` es la media exacta de cada bloque
    #      de S x S, o sea la cobertura del pixel -- suavizado de verdad, sin
    #      inventar tonos que no estan.
    #   2. "manchas negras al mover la interfaz". Eso pasaba SOLO sobre el
    #      lienzo del anillo, que vive en una ventana con COLOR CLAVE (#000000):
    #      alli un pixel mezclado deja de ser el color exacto que Windows
    #      recorta y se queda negro. El chat es otro Toplevel y va con alfa, no
    #      con color clave, asi que no le afecta. La puerta de abajo deja fuera
    #      el lienzo del anillo igual que antes.
    #   3. la CPU de la bolita de 1,4 % a 17 %. Era por suavizar cosas PEQUENAS
    #      Y ANIMADAS (el micro late, los realces cambian de color) con el color
    #      dentro de la clave de la cache: cada fotograma, una imagen nueva.
    #      Siguen fuera por tamano (an < 60 o al < 24), que es la misma puerta.
    if (not HAY_PIL or an <= 0 or al <= 0 or an > 1400 or al > 1400
            or not relleno or an < 60 or al < 24
            or str(_fondo_lienzo).lower() == FONDO.lower()):
        p = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r,
             x1, y1 - r, x1, y1, x1 - r, y1, x0 + r, y1,
             x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]
        return lienzo.create_polygon(p, smooth=True, splinesteps=14, **kw)
    borde = kw.get("outline") or ""
    grosor = int(kw.get("width") or 0)
    # El lienzo no tiene transparencia real: se compone contra su propio fondo.
    detras = _fondo_lienzo
    clave = (an, al, int(r), relleno, borde, grosor, detras)
    img = _cache_suave.get(clave)
    if img is None:
        S = SUPER
        base = Image.new("RGB", (an * S, al * S), _a_rgb(detras))
        d = ImageDraw.Draw(base)
        d.rounded_rectangle([0, 0, an * S - 1, al * S - 1], radius=max(1, int(r * S)),
                            fill=_a_rgb(relleno, detras),
                            outline=_a_rgb(borde, relleno) if borde else None,
                            width=max(1, grosor * S) if borde else 0)
        # reduce() = media exacta del bloque S x S. NO es un reescalado con
        # filtro: es cobertura, asi que no inventa ningun tono fuera del rango
        # fondo-relleno y no deja el aro que dejaba LANCZOS.
        img = ImageTk.PhotoImage(base.reduce(S))
        if len(_cache_suave) > 160:      # no crecer sin fin al redimensionar
            _cache_suave.clear()
        _cache_suave[clave] = img
    tags = kw.get("tags")
    ident = lienzo.create_image(x0, y0, image=img, anchor="nw",
                                **({"tags": tags} if tags else {}))
    # Tk no retiene la referencia de la imagen: si se pierde, se ve un hueco.
    if not hasattr(lienzo, "_imgs_suaves"):
        lienzo._imgs_suaves = []
    lienzo._imgs_suaves.append(img)
    if len(lienzo._imgs_suaves) > 80:
        del lienzo._imgs_suaves[:40]
    return ident


# --- ICONOS Y EMOJIS NITIDOS (8/10/2026) ---------------------------------------
# Pau: "se ve pixelado y sale como el culo; los emoticonos son feos". Medido: el
# proceso YA es DPI-aware por monitor (ver _preparar_dpi) y la letra sale bien;
# lo que se veia en escalera eran los ICONOS, dibujados con lineas y arcos del
# lienzo de Tk, que NO suaviza bordes. Y los emojis: Tk pinta con GDI, que no
# sabe de color, asi que el circulo rojo salia como el glifo monocromo de Segoe UI Emoji (un
# circulo rayado).
#
# Arreglo, sin tocar la disposicion ni los colores:
#   - ICONOS: glifos de Segoe Fluent Icons (Windows 11; en Windows 10, Segoe MDL2
#     Assets) o trazos propios, rasterizados con Pillow a 4x y reducidos por
#     AREA (reduce(), nada de LANCZOS: no deja aro). Salen como PNG con ALFA, a la
#     resolucion REAL de la pantalla, y se guardan en cache por (icono, color,
#     tamano): no se regenera nada por fotograma.
#   - EMOJIS: se rasterizan EN COLOR con la propia Segoe UI Emoji (Pillow con
#     embedded_color, FreeType >= 2.10 lee COLR) y se meten como imagen dentro
#     del cuadro de texto de la burbuja, del mismo ancho que mide Tk para ese
#     caracter: el reparto de lineas no cambia.
# Si falta Pillow o la fuente, todo cae al dibujo de Tk de antes.
_SS = 4                                   # supermuestreo de los iconos
try:
    from PIL import ImageFont, ImageChops
except Exception:
    HAY_PIL = False
_cache_iconos = {}


def _ruta_fuente(*nombres):
    for base in (os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"),
                 os.path.join(os.environ.get("LOCALAPPDATA", ""),
                              "Microsoft", "Windows", "Fonts")):
        for n in nombres:
            r = os.path.join(base, n)
            if os.path.exists(r):
                return r
    return None


_FUENTE_ICONOS = _ruta_fuente("SegoeIcons.ttf", "segmdl2.ttf")
_FUENTE_EMOJI = _ruta_fuente("seguiemj.ttf")
_fuentes_pil = {}

# Glifos (los mismos codigos en Fluent y en MDL2)
GLIFO = {
    "micro": "\uE720", "altavoz_off": "\uE992", "altavoz_on": "\uE995",
    "altavoz": "\uE767", "mensaje": "\uE8BD", "copiar": "\uE8C8",
    "foto": "\uEB9F",
}


def _fuente_pil(ruta, tam):
    clave = (ruta, int(tam))
    f = _fuentes_pil.get(clave)
    if f is None:
        f = _fuentes_pil[clave] = ImageFont.truetype(ruta, int(tam))
    return f


def _rgba(color, a=255):
    r, g, b = _a_rgb(color)
    return (r, g, b, a)


def _guardar_icono(clave, im):
    foto = ImageTk.PhotoImage(im)
    if len(_cache_iconos) > 400:
        _cache_iconos.clear()
    _cache_iconos[clave] = foto
    return foto


def _glifo_en(d, glifo, cx, cy, tam, color):
    """Dibuja un glifo de la fuente de iconos CENTRADO por su tinta en (cx, cy)."""
    f = _fuente_pil(_FUENTE_ICONOS, tam)
    x0, y0, x1, y1 = d.textbbox((0, 0), glifo, font=f)
    d.text((cx - (x0 + x1) / 2.0, cy - (y0 + y1) / 2.0), glifo, font=f,
           fill=_rgba(color))


def icono(nombre, color, lado, tachado=False, color_tachado="#8FA6B2",
          circulo=None, borde=None, grosor_borde=1, glifo_pct=0.62):
    """PhotoImage RGBA (lado x lado) con el glifo `nombre` centrado.

    circulo/borde: disco de fondo y su aro (botones redondos del compositor).
    tachado: el aspa de "apagado" de siempre, con un hueco alrededor para que se
    lea. None si no se puede (sin Pillow o sin fuente): el llamador dibuja lo de
    antes."""
    if not (HAY_PIL and _FUENTE_ICONOS):
        return None
    lado = max(6, int(lado))
    clave = ("g", nombre, color, lado, tachado, color_tachado, circulo, borde,
             grosor_borde, glifo_pct)
    foto = _cache_iconos.get(clave)
    if foto is not None:
        return foto
    try:
        S = _SS
        L = lado * S
        im = Image.new("RGBA", (L, L), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        if circulo or borde:
            gb = max(1, int(round(grosor_borde * S)))
            d.ellipse([0, 0, L - 1, L - 1], fill=_rgba(circulo) if circulo else None,
                      outline=_rgba(borde) if borde else None,
                      width=gb if borde else 0)
        capa = Image.new("RGBA", (L, L), (0, 0, 0, 0))
        _glifo_en(ImageDraw.Draw(capa), GLIFO.get(nombre, nombre), L / 2.0, L / 2.0,
                  int(L * glifo_pct), color)
        if tachado:
            # hueco: se borra la tinta del glifo a lo largo del aspa
            m = Image.new("L", (L, L), 255)
            g = max(1, int(L * 0.09))
            a, b = L * 0.16, L * 0.84
            ImageDraw.Draw(m).line([(a, b), (b, a)], fill=0, width=g * 3)
            alfa = capa.getchannel("A")
            capa.putalpha(ImageChops.multiply(alfa, m))
            ImageDraw.Draw(capa).line([(a, b), (b, a)], fill=_rgba(color_tachado),
                                      width=g)
            r = g / 2.0
            for (px_, py_) in ((a, b), (b, a)):
                ImageDraw.Draw(capa).ellipse([px_ - r, py_ - r, px_ + r, py_ + r],
                                             fill=_rgba(color_tachado))
        im.alpha_composite(capa)
        return _guardar_icono(clave, im.reduce(S))
    except Exception as e:
        anotar(f"icono {nombre}: {type(e).__name__}: {e}")
        return None


def icono_trazos(clave_dibujo, lado, color, trazos=(), grosor=0.1, puntos=(),
                 poligonos=(), circulo=None, borde=None, grosor_borde=1):
    """Icono hecho de TRAZOS en coordenadas unidad (0..1), con puntas redondas.

    Para las figuras que no estan en la fuente o que hay que conservar tal cual
    eran (las escuadras de la captura, la flecha de enviar, el cuadrado de
    parar...). Mismo supermuestreo y cache que icono()."""
    if not HAY_PIL:
        return None
    lado = max(6, int(lado))
    clave = ("t", clave_dibujo, color, lado, grosor, circulo, borde, grosor_borde)
    foto = _cache_iconos.get(clave)
    if foto is not None:
        return foto
    try:
        S = _SS
        L = lado * S
        im = Image.new("RGBA", (L, L), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        if circulo or borde:
            gb = max(1, int(round(grosor_borde * S)))
            d.ellipse([0, 0, L - 1, L - 1], fill=_rgba(circulo) if circulo else None,
                      outline=_rgba(borde) if borde else None,
                      width=gb if borde else 0)
        c = _rgba(color)
        g = max(1, int(round(grosor * L)))
        r = g / 2.0
        for t in trazos:
            pts = [(x * L, y * L) for x, y in t]
            d.line(pts, fill=c, width=g, joint="curve")
            for x, y in (pts[0], pts[-1]):
                d.ellipse([x - r, y - r, x + r, y + r], fill=c)
        for (x, y, rr) in puntos:
            d.ellipse([(x - rr) * L, (y - rr) * L, (x + rr) * L, (y + rr) * L], fill=c)
        for pol in poligonos:
            d.polygon([(x * L, y * L) for x, y in pol], fill=c)
        return _guardar_icono(clave, im.reduce(S))
    except Exception as e:
        anotar(f"icono {clave_dibujo}: {type(e).__name__}: {e}")
        return None


def poner_icono(lienzo, x, y, foto, tags=None):
    """create_image centrado. Devuelve el id (o None si no habia foto)."""
    if foto is None:
        return None
    kw = {"tags": tags} if tags else {}
    return lienzo.create_image(int(round(x)), int(round(y)), image=foto,
                               anchor="center", **kw)


def reactor_img(R, ac, energia, ang, lat, nivel):
    """El reactorcito de la cabecera del chat, suavizado.

    Antes eran nueve arcos y ovalos de Tk (en escalera). Mismas figuras y mismos
    colores, rasterizadas a 4x. Se cuantiza el giro a 4 grados y el latido a
    decimas para que la cache sirva: en reposo se repite la misma imagen."""
    if not HAY_PIL:
        return None
    angq = int(ang // 4) * 4
    angi = int(((-ang * 1.6) % 360) // 4) * 4
    latq = round(lat, 1)
    nivq = round(nivel, 1)
    eq = round(energia, 2)
    lado = int(R * 2.2) + 2
    clave = ("r", lado, ac, eq, angq, angi, latq, nivq)
    foto = _cache_iconos.get(clave)
    if foto is not None:
        return foto
    try:
        S = _SS
        L = lado * S
        c0 = L / 2.0
        Rs = R * S
        im = Image.new("RGBA", (L, L), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        for k in range(4, 0, -1):
            t = k / 4.0
            r = Rs * (0.35 + 0.8 * t)
            r = min(r, c0 - 1)
            d.ellipse([c0 - r, c0 - r, c0 + r, c0 + r],
                      fill=_rgba(mezclar("#0A1A22", CHAT_BARRA, t ** 1.2)))
        g = max(1, int(round(max(1, px(2)) * S)))
        r1 = Rs * 0.88
        col1 = _rgba(atenuar(ac, 0.35 + 0.5 * eq))
        for i in range(3):
            a0 = angq + i * 120
            # PIL mide los angulos en sentido horario desde las 3; Tk, antihorario
            d.arc([c0 - r1, c0 - r1, c0 + r1, c0 + r1], start=-(a0 + 64), end=-a0,
                  fill=col1, width=g)
        r2 = Rs * 0.56
        col2 = _rgba(atenuar(ac, 0.8))
        for i in range(2):
            a0 = angi + i * 180
            d.arc([c0 - r2, c0 - r2, c0 + r2, c0 + r2], start=-(a0 + 92), end=-a0,
                  fill=col2, width=g)
        b = Rs * (0.24 + 0.07 * latq + 0.16 * nivq)
        d.ellipse([c0 - b, c0 - b, c0 + b, c0 + b],
                  fill=_rgba(mezclar(ac, BLANCO_HUD, 0.25 + 0.35 * latq)))
        return _guardar_icono(clave, im.reduce(S))
    except Exception as e:
        anotar(f"reactor: {type(e).__name__}: {e}")
        return None


# --- emojis -------------------------------------------------------------------
_EMOJI_BMP = set("\u231a\u231b\u23e9\u23ea\u23eb\u23ec\u23f0\u23f3\u25fd\u25fe\u2614\u2615\u2648\u2649\u264a\u264b\u264c\u264d\u264e\u264f\u2650\u2651\u2652\u2653\u267f\u2693\u26a1\u26aa\u26ab\u26bd\u26be\u26c4\u26c5\u26ce\u26d4\u26ea\u26f2\u26f3\u26f5\u26fa\u26fd"
                 "\u2705\u270a\u270b\u2728\u274c\u274e\u2753\u2754\u2755\u2757\u2795\u2796\u2797\u27b0\u27bf\u2b1b\u2b1c\u2b50\u2b55"
                 "\u26a0\u2714\u2716\u2764\u2600\u2601\u260e\u2709\u270f\u2702\u267b\u2699\u2696\u2692\u2611\u2733\u2734\u2747\u2b06\u2b07\u2b05\u27a1\u21a9\u21aa\u2934\u2935\u25b6\u25c0\u23f8\u23f9\u23fa\u23ed\u23ee\u23ef\u263a\u2639\u2694\u2697\u269b\u2708\u2328\u23cf\u2139")
_RE_EMOJI = re.compile(
    "([\U0001F000-\U0001FAFF]|[" + re.escape("".join(sorted(_EMOJI_BMP))) + "])")
_RE_EMOJI_SOBRA = re.compile("[\uFE0E\uFE0F\u200D\u20E3\U0001F3FB-\U0001F3FF]")
_cache_emoji = {}


def limpiar_emoji(texto):
    """Quita selectores de variante, uniones (ZWJ) y tonos de piel: Tk los mide
    como caracteres con ancho y en GDI no pintan nada (dejaban huecos)."""
    return _RE_EMOJI_SOBRA.sub("", texto or "")


def hay_emoji(texto):
    return bool(_RE_EMOJI.search(texto or ""))


def partes_con_emoji(texto):
    """[(es_emoji, trozo), ...] en orden."""
    out = []
    pos = 0
    for m in _RE_EMOJI.finditer(texto):
        if m.start() > pos:
            out.append((False, texto[pos:m.start()]))
        out.append((True, m.group(0)))
        pos = m.end()
    if pos < len(texto):
        out.append((False, texto[pos:]))
    return out


def emoji_img(ch, ancho, alto, fondo=None):
    """El emoji EN COLOR, centrado en un hueco de ancho x alto. None si no hay
    con que pintarlo (entonces se queda el caracter de texto)."""
    if not (HAY_PIL and _FUENTE_EMOJI):
        return None
    ancho, alto = max(4, int(ancho)), max(4, int(alto))
    clave = (ch, ancho, alto, fondo)
    foto = _cache_emoji.get(clave)
    if foto is not None:
        return foto
    try:
        S = 2
        lado = int(min(ancho, alto) * 0.86)
        f = _fuente_pil(_FUENTE_EMOJI, max(6, int(lado * S * 0.92)))
        im = Image.new("RGBA", (ancho * S, alto * S),
                       _rgba(fondo) if fondo else (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        x0, y0, x1, y1 = d.textbbox((0, 0), ch, font=f, embedded_color=True)
        if x1 - x0 <= 0:
            return None
        d.text(((ancho * S - (x0 + x1)) / 2.0, (alto * S - (y0 + y1)) / 2.0), ch,
               font=f, embedded_color=True)
        foto = ImageTk.PhotoImage(im.reduce(S))
        if len(_cache_emoji) > 300:
            _cache_emoji.clear()
        _cache_emoji[clave] = foto
        return foto
    except Exception as e:
        anotar(f"emoji {ch!r}: {type(e).__name__}: {e}")
        return None


# MEDIR CUESTA, Y SE MEDIA LO MISMO UNA Y OTRA VEZ (17/09/2026).
#
# Pau: "Jarvis se me esta petando" en el portatil. Con el chat abierto la
# ruedita se congelaba 3, 5 y hasta 7 SEGUNDOS seguidos ("TIRON: 7454 ms sin
# pintar, de los que 6969 ms fueron CPU nuestra"). El vigilante de atascos
# pillo al hilo principal aqui: `partir()` -> `Font.measure()` desde
# `_pintar_hilo`. Cada `measure` es una llamada a Tcl que en ese portatil
# (192 ppp, RAM al 97 %) costaba cerca de un milisegundo, y el hilo entero se
# re-partia palabra por palabra en CADA repintado: al llegar historial nuevo,
# y 4 veces por segundo mientras Jarvis piensa (los tres puntitos). Cuarenta
# mensajes con un par de tochos de 2.500 caracteres = miles de measures por
# repintado, todos con resultados que ya se sabian.
#
# Arreglo en la causa, sin cambiar lo que se ve:
#   1. El ancho de cada palabra se mide UNA vez por fuente y se recuerda.
#   2. La linea se va sumando con esos anchos; solo cuando la suma cae cerca
#      del borde (margen = 2 px por trozo, que cubre redondeo y kerning) se
#      mide la linea de verdad. Asi el corte sigue siendo exacto.
#   3. El corte de una palabra que no cabe (URL larga) va por busqueda
#      binaria, no quitando letra a letra.
#   4. El resultado entero se guarda por (texto, ancho, fuente): repintar un
#      hilo que no ha cambiado ya no mide nada.
# Las fuentes de Tk tienen nombre unico ("font12"...) y aqui nunca se
# reconfiguran, asi que el nombre es una clave segura.
_ANCHOS = {}          # nombre de fuente -> {texto: px}
_PARTIDOS = {}        # (texto, ancho, fuente) -> lineas


def punta_flecha(lienzo, x, y, dx, dy, largo, color, grosor, tags=None):
    """Las dos aletas de una punta de flecha en (x, y), apuntando a (dx, dy).

    Dos trazos rectos: a este tamano un poligono relleno de tres puntos sale
    sucio y un trazo recto de 2 px se ve limpio en cualquier escala (es la
    misma leccion que los iconos del compositor del 7/09/2026)."""
    n = math.hypot(dx, dy) or 1.0
    ux, uy = dx / n, dy / n
    extra = {"tags": tags} if tags else {}
    for lado in (1, -1):
        a = math.radians(145.0) * lado
        rx = ux * math.cos(a) - uy * math.sin(a)
        ry = ux * math.sin(a) + uy * math.cos(a)
        lienzo.create_line(x, y, x + rx * largo, y + ry * largo, fill=color,
                           width=grosor, capstyle=tk.ROUND, **extra)


def medida_con_memoria(medir):
    """Envuelve `Font.measure` con una tabla de anchos ya medidos."""
    fuente = getattr(getattr(medir, "__self__", None), "name", None)
    if fuente is None:
        return medir, None
    tabla = _ANCHOS.get(fuente)
    if tabla is None:
        if len(_ANCHOS) > 40:             # fuentes de chats ya cerrados
            _ANCHOS.clear()
        tabla = _ANCHOS[fuente] = {}

    def m(t):
        v = tabla.get(t)
        if v is None:
            if len(tabla) > 30000:
                tabla.clear()
            v = tabla[t] = medir(t)
        return v
    return m, fuente


def partir(texto, ancho_px, medir):
    """Parte el texto en lineas que quepan en `ancho_px` PIXELES.

    Se mide con la fuente de verdad (`medir`) en vez de suponer un ancho de
    caracter: Segoe UI es proporcional y con Consolas-a-ojo las lineas salian
    cortadas o cortas de mas. Ver arriba por que casi nunca se llama a Tcl."""
    m, fuente = medida_con_memoria(medir)
    texto = str(texto)
    clave = (texto, ancho_px, fuente) if fuente else None
    if clave is not None:
        hecho = _PARTIDOS.get(clave)
        if hecho is not None:
            return list(hecho)
    esp = m(" ")
    lineas = []
    for parrafo in texto.replace("\r", "").split("\n"):
        linea, an_linea, trozos = "", 0, 0
        for palabra in parrafo.split():
            while m(palabra) > ancho_px:          # una URL larga, por ejemplo
                bajo, alto = 1, len(palabra) - 1  # el prefijo mas largo que cabe
                while bajo < alto:
                    medio = (bajo + alto + 1) // 2
                    if medir(palabra[:medio]) <= ancho_px:
                        bajo = medio
                    else:
                        alto = medio - 1
                if linea:
                    lineas.append(linea)
                    linea, an_linea, trozos = "", 0, 0
                lineas.append(palabra[:bajo])
                palabra = palabra[bajo:]
            if not palabra:
                continue
            ap = m(palabra)
            if not linea:
                linea, an_linea, trozos = palabra, ap, 1
                continue
            suma = an_linea + esp + ap
            margen = 2 * (trozos + 1)
            if suma + margen <= ancho_px:
                cabe, real = True, suma
            elif suma - margen > ancho_px:
                cabe, real = False, 0
            else:
                real = medir(linea + " " + palabra)
                cabe, trozos = real <= ancho_px, 0
            if cabe:
                linea += " " + palabra
                an_linea, trozos = real, trozos + 1
            else:
                lineas.append(linea)
                linea, an_linea, trozos = palabra, ap, 1
        lineas.append(linea)
    lineas = lineas or [""]
    if clave is not None:
        if len(_PARTIDOS) > 600:
            _PARTIDOS.clear()
        _PARTIDOS[clave] = tuple(lineas)
    return lineas


def hay_pantalla_completa():
    """True si la ventana en primer plano ocupa todo el monitor (juego, video
    a pantalla completa). Pau quiere que la ruedita desaparezca siempre en ese
    caso. Se descarta el escritorio y la barra de tareas, que tambien miden lo
    mismo que la pantalla pero no son pantalla completa de verdad."""
    try:
        from ctypes import wintypes
        u = ctypes.windll.user32
        hwnd = u.GetForegroundWindow()
        if not hwnd:
            return False
        clase = ctypes.create_unicode_buffer(256)
        u.GetClassNameW(hwnd, clase, 256)
        if clase.value in ("Progman", "WorkerW", "Shell_TrayWnd", "Windows.UI.Core.CoreWindow"):
            return False
        r = wintypes.RECT()
        u.GetWindowRect(hwnd, ctypes.byref(r))
        # EL MONITOR DE ESA VENTANA, no el principal (7/09/2026). Aqui estaba el
        # fallo que dejo a Pau sin bolita: se comparaba contra
        # GetSystemMetrics(0/1), que es el monitor PRINCIPAL (2560x1440). Su
        # escritorio mide 6400x1557, o sea que tiene un monitor MAS ALTO: con
        # cualquier ventana maximizada ahi (1557 > 1440) el codigo creia que era
        # pantalla completa y apagaba la ruedita. Ahora se mide contra el
        # monitor donde esta la ventana de verdad.
        class MI(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_ulong), ("rcMonitor", wintypes.RECT),
                        ("rcWork", wintypes.RECT), ("dwFlags", ctypes.c_ulong)]
        mon = u.MonitorFromWindow(hwnd, 2)          # 2 = el mas cercano
        info = MI(); info.cbSize = ctypes.sizeof(MI)
        if not u.GetMonitorInfoW(mon, ctypes.byref(info)):
            return False
        m = info.rcMonitor
        ancho, alto = m.right - m.left, m.bottom - m.top
        # margen de 2 px: una ventana maximizada normal deja el hueco de la barra
        return (r.right - r.left) >= ancho - 2 and (r.bottom - r.top) >= alto - 2
    except Exception:
        return False


# 29/09/2026 - Pau: "en la redondita del Jarvis del chat desplegado, quiero
# que me abra eso". "Eso" es su panel de tareas. Se abre con abrir_en_pc, el
# mismo camino que usa la ruedita.
PANEL_TAREAS = os.environ.get("JARVIS_PANEL_TAREAS", "https://panel.example.com/")


def abrir_en_pc(objetivo):
    """Abre una URL, un programa o un fichero desde la propia ruedita."""
    try:
        if str(objetivo).startswith(("http://", "https://", "www.")):
            os.startfile(objetivo) if not str(objetivo).startswith("www.") \
                else os.startfile("https://" + objetivo)
        else:
            os.startfile(objetivo)
        anotar(f"abierto desde la ruedita: {objetivo}")
        return True
    except Exception as e:
        anotar(f"no se pudo abrir '{objetivo}': {e}")
        return False


def hora_de(ts):
    """La marca de tiempo del hub viene en ISO con Z. Solo interesa HH:MM."""
    try:
        t = str(ts)
        if "T" in t:
            reloj = t.split("T")[1][:5]
            # el hub la da en UTC; se pasa a la hora local del PC
            import datetime as _dt
            h, m = int(reloj[:2]), int(reloj[3:5])
            base = _dt.datetime.now(_dt.timezone.utc).replace(
                hour=h, minute=m, second=0, microsecond=0)
            return base.astimezone().strftime("%H:%M")
        return ""
    except Exception:
        return ""


# ================================================================== #
#  LA VENTANA DE CONVERSACION
# ================================================================== #
class CampoTexto(tk.Text):
    """El cuadro de escribir del chat. Por fuera se comporta como el tk.Entry de
    toda la vida (get(), insert(0,...), delete(0,"end")), pero CRECE en alto
    segun lo que se escribe, hasta seis lineas.

    7/09/2026 - Pau: "al escribir se ha de ampliar la pestana de escribir para
    poder ver todo el prompt". Con un Entry de una linea, un encargo largo se
    escribia a ciegas: solo se veia el final y no habia forma de releerlo antes
    de darle a Intro. Se conserva la API vieja a proposito, para no tocar las
    quince llamadas repartidas por la clase Chat.

    Intro envia (como siempre); Mayus+Intro hace parrafo.
    """

    def __init__(self, master, maximo_lineas=6, al_cambiar=None, **kw):
        kw.setdefault("wrap", "word")
        kw.setdefault("height", 1)
        kw.setdefault("padx", 0)
        kw.setdefault("pady", 0)
        kw.setdefault("spacing1", 0)
        kw.setdefault("spacing3", 0)
        tk.Text.__init__(self, master, **kw)
        self.maximo_lineas = maximo_lineas
        self.al_cambiar = al_cambiar
        self.lineas = 1
        self.bind("<<Modified>>", self._modificado)
        self.bind("<Configure>", lambda _e: self._ajustar())

    # --- API a la manera de Entry ---
    def get(self, *a):
        if not a:
            return tk.Text.get(self, "1.0", "end-1c")
        return tk.Text.get(self, *a)

    def insert(self, indice, texto="", *a):
        if indice in (0, "0", "0.0"):
            indice = "1.0"
        tk.Text.insert(self, indice, texto, *a)
        self._ajustar()

    def delete(self, primero=None, ultimo=None):
        if primero in (None, 0, "0", "0.0"):
            primero = "1.0"
        tk.Text.delete(self, primero, "end" if ultimo is None else ultimo)
        self._ajustar()

    def icursor(self, _donde=None):
        self.mark_set("insert", "end-1c")

    # --- el crecimiento ---
    def _modificado(self, _e=None):
        try:
            self.edit_modified(False)
        except tk.TclError:
            return
        self._ajustar()

    def _ajustar(self):
        # Mientras Tk no le haya dado su ancho de verdad (ventana sin mapear,
        # o recien creada con 10 px), el ajuste de linea es basura: cualquier
        # texto "no cabe" y el cuadro saldria con el maximo de lineas. Se espera
        # a tener anchura; el <Configure> del widget vuelve a llamar aqui.
        try:
            if self.winfo_width() <= 1:
                return
        except tk.TclError:
            return
        # OJO: `displaylines` cuenta los SALTOS entre dos indices, no las
        # lineas: con el cuadro vacio o con una sola linea devuelve None. Las
        # lineas visibles son los saltos MAS UNA.
        #
        # 17/09/2026 - PEGAR UN TEXTO LARGO CONGELABA LA RUEDITA. Contar las
        # `displaylines` de TODO el texto obliga a Tk a maquetarlo entero, y se
        # hace en cada tecla (<<Modified>>). Medido en el portatil: 2.500
        # caracteres = 1,5 s por pulsacion; 10.000 = 38 s. Pero solo hace falta
        # saber si hay MAS de `maximo_lineas`: se pregunta por el indice "N
        # lineas visibles mas abajo" (14 ms con 2.500 caracteres) y solo si el
        # texto es corto se cuentan de verdad.
        try:
            tope = self.index(f"1.0 + {self.maximo_lineas} display lines")
            if self.compare(tope, "<", "end-1c"):
                saltos = self.maximo_lineas
            else:
                saltos = self.count("1.0", "end-1c", "displaylines")
                if isinstance(saltos, (list, tuple)):
                    saltos = saltos[0]
                saltos = int(saltos or 0)
        except Exception:
            saltos = 0
        n = max(1, min(self.maximo_lineas, saltos + 1))
        if n != self.lineas:
            self.lineas = n
            if self.al_cambiar:
                try:
                    self.al_cambiar()
                except Exception:
                    pass

    def en_primera_linea(self):
        return self.index("insert").split(".")[0] == "1"

    def en_ultima_linea(self):
        return (self.index("insert").split(".")[0]
                == self.index("end-1c").split(".")[0])


class Chat:
    """El chat de Jarvis: un PANEL que sale del borde derecho de la pantalla.

    No es una ventanita que aparece de golpe en medio del escritorio (eso es lo
    que a Pau le parecia un dialogo de 2005): esta acoplado al canto derecho del
    monitor y ENTRA deslizandose, con desaceleracion, en un cuarto de segundo.
    Al cerrarlo se repliega por donde vino. Las esquinas de la izquierda son
    redondas de verdad (region de Windows); las de la derecha, rectas, porque
    van pegadas al borde.

    UN SOLO HILO: lo que se habla y lo que se escribe van a la misma sesion
    `main`, asi que el historial se lee del hub y sale todo junto, venga de la
    voz, de Telegram o de aqui.

        ,-------------------------------------.
        | (O)  J A R V I S               ( ) >|
        |      * ESCUCHANDO . GEM 3.7         |
        |-------------------------------------|
        |                              HOY    |
        |  JARVIS                             |
        |  .-------------------------.        |
        |  | Digame, Senor.          |        |
        |  `-------------------------'        |
        |  21:04  (<)                         |
        |                             USTED   |
        |        .--------------------------. |
        |        | Ponme el tiempo de manana| |
        |        `--------------------------' |
        |                            21:05    |
        |-------------------------------------|
        | ( [#]  Escriba a Jarvis...     (>) )|
        |   Intro enviar . Ctrl+V imagen      |
        `-------------------------------------'

    NADA de aqui enciende el microfono solo: el boton del microfono es explicito
    y hace lo mismo que pulsar el anillo, dejar despertar.json. Pau fue tajante:
    la escucha solo se activa si el lo pide.
    """

    RADIO = px(20)
    # 5/09/2026 - Pau: "la parte de arriba es muy grande... la veo muy aplastada".
    # Con cabecera 88 + pie 92 se iban 180 px de los 455 de alto en marcos, y la
    # conversacion -que es lo unico que importa- se quedaba con el resto. Se
    # recortan ambos y se sube el alto util del cuerpo.
    H_CAB = px(52)
    H_PIE = px(62)
    MS_FUNDIDO = 170         # lo que tarda en aparecer o desaparecer
    # 29/09/2026 - EL MODO GRANDE. Pau: "quiero poder agrandarlo... como si
    # fuera una pestana normal". La letra sube un 18 %: no es capricho, es la
    # unica forma de que un texto se vea NITIDO mas grande. Estirar el mapa de
    # bits de la ventana lo interpolaria (y eso es exactamente lo que el llama
    # "pixelado"); pedirle a Tk una fuente de mas cuerpo la rasteriza de nuevo
    # desde los contornos, asi que sale igual de limpia a cualquier tamano.
    ZOOM_GRANDE = 1.18
    AN_MIN = px(330)         # menos que esto y el compositor no cabe
    AL_MIN = px(340)

    def __init__(self, hud):
        self.hud = hud
        self.cfg = hud.cfg
        self.mensajes = []          # [{"role","text","ts"}]
        self.firma = None
        self.pendientes = []        # [{"text","img"}] enviado y aun no publicado
        self.adjunto = None         # (ancho, alto) de la miniatura por enviar
        self.miniaturas = {}        # texto -> ruta de la miniatura, para repintar
        self._fotos = []            # PhotoImage vivos: si se sueltan, salen en blanco
        self.pensando = False
        self.puntos = 0
        self.fase = 0.0
        self.vivo = True
        self.cerrando = False

        # --- DOS MODOS, y nada mas (29/09/2026) ---
        # BOCADILLO (el normal): pequeno, pegado a la bolita. Pau lo eligio
        # despues de rechazar tres versiones y no se toca.
        # GRANDE: la MISMA ventana con medida de trabajo, movible y con la letra
        # a escala. Pau: "quiero poder agrandarlo... como si fuera una pestana
        # normal", "que recuerde el ultimo tamano usado". Lo de "la misma
        # ventana" importa: no se destruye ni se reconstruye el chat, asi que la
        # conversacion sigue exactamente donde estaba.
        self.guardado = leer_json(CHAT_VENTANA) or {}
        self.grande = bool(self.guardado.get("grande"))
        self.zf = 1.0               # escala de la letra y de los margenes
        self._fuentes = {}          # zoom -> juego de fuentes ya creado
        self._pend_hilo = None      # repintado del hilo aun por hacer
        self._redim = None          # arrastre del asa de tamano
        self.sobre_grande = False
        self.COLA = 0
        self.sobre_cruz = False
        self.sobre_reactor = False  # el reactorcito de la cabecera abre TAREAS
        self._globo = None          # globito "Ver mis tareas"
        self._aplicar_fuentes()     # antes de los lienzos: fija H_CAB y H_PIE
        # lectura automatica de las respuestas (boton de arriba)
        # AUDIO-PERSISTENTE 8/10/2026: el altavoz es el ajuste "audio" de hud-ajustes.json
        # (antes vivia solo en memoria y se apagaba al reabrir el chat; y la
        # voz no lo miraba). Encendido = Jarvis HABLA sus respuestas.
        self.leer_solo = bool((leer_json(AJUSTES_HUD) or {}).get("audio", True))
        self._ya_leido_init = True   # no leer de golpe lo que ya habia
        self.micro_hasta = 0.0
        self.adjunto_texto = None   # fichero soltado que va pegado al mensaje
        self.adjunto_info = None    # {nombre, detalle, ext} de lo adjuntado:
                                    # lo que se pinta en la tarjeta del pie
        self._mini_cache = None     # (clave, PhotoImage) de la miniatura
        self.soltados = []          # rutas soltadas, a la espera de que las
                                    # recoja _latir (ver _soltados)
        self._sitio()

        v = tk.Toplevel(hud.root)
        self.v = v
        v.overrideredirect(True)
        v.configure(bg=CHAT_FONDO)
        v.attributes("-topmost", True)
        v.geometry(f"{self.AN}x{self.AL}+{int(self.x)}+{int(self.y)}")
        try:
            v.attributes("-alpha", 0.0)
        except tk.TclError:
            pass

        # Un filete de un pixel en el canto izquierdo. Tk no sabe hacer sombras
        # (no hay transparencia por pixel), y sin nada el panel se funde con lo
        # que tenga detras; esta linea basta para que se lea como una pieza.
        v.configure(bg=CHAT_LINEA)
        marco = tk.Frame(v, bg=CHAT_FONDO)
        marco.pack(fill="both", expand=True, padx=(max(1, px(1)), 0))

        # --- tres zonas: cabecera fija, hilo con desplazamiento, pie fijo ---
        self.cab = tk.Canvas(marco, height=self.H_CAB, bg=CHAT_BARRA,
                             highlightthickness=0, bd=0)
        self.cab.pack(side="top", fill="x")
        self.pie = tk.Canvas(marco, height=self.H_PIE, bg=CHAT_BARRA,
                             highlightthickness=0, bd=0)
        self.pie.pack(side="bottom", fill="x")
        cuerpo = tk.Frame(marco, bg=CHAT_FONDO)
        cuerpo.pack(side="top", fill="both", expand=True)
        self.barra = tk.Canvas(cuerpo, width=px(8), bg=CHAT_FONDO,
                               highlightthickness=0, bd=0)
        self.barra.pack(side="right", fill="y")
        # yscrollincrement fijo: sin el, "units" son 1/10 de la ventana y cada
        # muesca de la rueda pegaba un salto de media pantalla.
        self.hilo = tk.Canvas(cuerpo, bg=CHAT_FONDO, highlightthickness=0, bd=0,
                              yscrollincrement=px(20))
        self.hilo.pack(side="left", fill="both", expand=True)

        # La tipografia la monta _aplicar_fuentes(): TRES tamanos (titulo,
        # conversacion y datos) multiplicados por el zoom del modo. Se crean
        # fuentes NUEVAS por cada zoom en vez de reconfigurar las de siempre,
        # porque el NOMBRE de la fuente es la clave de las tablas de anchos
        # (_ANCHOS / _PARTIDOS): reconfigurar una ya usada las dejaria
        # mintiendo y el texto se partiria por donde no toca.
        self.entrada = CampoTexto(v, bg=COMPOSITOR, fg=TEXTO_PAU,
                                  insertbackground=AZUL_FUERTE, relief="flat",
                                  font=self.f_msg, borderwidth=0,
                                  highlightthickness=0, selectbackground=AZUL_MEDIO,
                                  selectforeground=BLANCO_HUD,
                                  al_cambiar=self._crecio_el_cuadro)
        self._id_entrada = self.pie.create_window(0, 0, anchor="w",
                                                  window=self.entrada,
                                                  width=px(10), height=px(26))
        self._pista = "Escriba a Jarvis…"
        self._con_pista = False
        self._poner_pista()
        self.entrada.bind("<FocusIn>", lambda e: self._quitar_pista())
        self.entrada.bind("<FocusOut>", lambda e: self._poner_pista())
        # 9/09/2026, Pau: "no deja darle a enviar". La pista se quitaba SOLO con
        # <FocusIn>, y `_avisar()` la vuelve a poner con el campo ya enfocado:
        # desde ahi no hay ningun FocusIn mas, asi que Jarvis se quedaba
        # convencido de que lo que hay escrito es el texto guia y `enviar()`
        # devolvia "" sin decir ni pio. Ahora se va en cuanto teclea, que es
        # cuando de verdad deja de ser un texto guia.
        self.entrada.bind("<Key>", self._tecla_en_campo, add="+")
        # Intro envia; Mayus+Intro hace parrafo (el cuadro crece solo).
        self.entrada.bind("<Return>", self._intro)
        self.entrada.bind("<Shift-Return>", lambda e: None)
        # Escape: si Jarvis esta trabajando, lo PARA; si no, cierra el chat.
        self.entrada.bind("<Escape>", self._escape)
        # Las flechas solo van al historial en el borde del texto: si esta
        # escribiendo un parrafo, mueven el cursor como en cualquier editor.
        self.entrada.bind("<Up>", lambda e: self._recordar(-1)
                          if self.entrada.en_primera_linea() else None)
        self.entrada.bind("<Down>", lambda e: self._recordar(1)
                          if self.entrada.en_ultima_linea() else None)
        # Ctrl+V con una imagen en el portapapeles la ADJUNTA; con texto, deja
        # que Tk pegue como siempre.
        self.entrada.bind("<Control-v>", self._pegar)
        self.entrada.bind("<Control-V>", self._pegar)
        self._hist = []
        self._hist_i = 0

        self.cab.bind("<Button-1>", self._pulsar_cab)
        self.cab.bind("<B1-Motion>", self._mover_cab)
        self.cab.bind("<ButtonRelease-1>", self._soltar_cab)
        self.cab.bind("<Motion>", self._raton_cab)
        self.cab.bind("<Leave>", self._fuera_cab)
        self.hilo.bind("<MouseWheel>", self._rueda)
        self.barra.bind("<MouseWheel>", self._rueda)
        # En Windows la rueda va al widget CON EL FOCO (el campo de escribir), no
        # al que esta debajo del puntero: hay que atarla tambien a la ventana.
        v.bind("<MouseWheel>", self._rueda)
        # UNA vez cuando para de cambiar de tamano, no en cada pixel: al
        # arrastrar el asa del modo grande llegan decenas de <Configure> por
        # segundo y cada repintado maqueta cuarenta burbujas con sus cuadros de
        # texto. Es la misma leccion que "mas Hz no es mas fluido".
        self.hilo.bind("<Configure>", self._hilo_cambio)
        self.pie.bind("<Button-1>", self._pulsar_pie)
        self.pie.bind("<B1-Motion>", self._mover_pie)
        self.pie.bind("<ButtonRelease-1>", self._soltar_pie)
        v.bind("<Escape>", self._escape)

        # El enganche de soltar ficheros NO se hace aqui: mete un procedimiento
        # de ventana de Python en medio y la animacion de apertura pierde
        # fluidez (8/09/2026, Pau: "cuando sale se peta un poco la animacion").
        # Se engancha al terminar el fundido, en _fundir().
        self._pie_listo = True       # a partir de aqui el cuadro ya puede crecer
        self._pintar_pie()
        self._pintar_hilo()
        self._fundir(entrando=True)
        self._enfocar()
        v.after(160, self._enfocar)
        self._latir()
        # La primera lectura del hilo NO se hace ya: baja hasta 60 mensajes del
        # hub y los pinta con sus treinta cuadros de texto, y eso ocupa el hilo
        # de Tk justo mientras el chat se esta abriendo. Medido el 8/09/2026:
        # la animacion tardaba 412 ms en 8 fotogramas (19/s) y de ese tiempo mi
        # codigo solo gastaba 10 ms -- los otros 402 eran esto. Pau: "cuando
        # sale se peta un poco la animacion". Se espera a que termine.
        v.after(self.MS_FUNDIDO + 80, self._refrescar)

    # ---------------------------------------------------------- #
    # sitio: colgado de la bolita
    # ---------------------------------------------------------- #
    def z(self, n):
        """Medida del chat: como px(), pero ademas crece con el zoom del modo.

        Con el bocadillo (zoom 1.0) devuelve EXACTAMENTE lo mismo que px(), asi
        que el modo normal -el que eligio Pau- queda identico al pixel. Todo lo
        que tiene que crecer junto a la letra pasa por aqui."""
        return int(round(px(n) * self.zf))

    def _juego_fuentes(self, zf):
        """El juego de fuentes de este zoom, creado UNA vez y guardado.

        No se reconfiguran las de siempre a proposito: el NOMBRE de la fuente es
        la clave de las tablas de anchos ya medidos (_ANCHOS, _PARTIDOS). Si se
        cambia el cuerpo de una fuente que ya se uso, esas tablas siguen
        contestando los anchos viejos y el texto se parte por donde no toca."""
        j = self._fuentes.get(zf)
        if j is None:
            f = self.hud.familia
            cuerpo = lambda n, m: -max(m, int(round(px(n) * zf)))
            j = {"tit": tkfont.Font(family=f, size=cuerpo(15, 9), weight="bold"),
                 "msg": tkfont.Font(family=f, size=cuerpo(14, 9)),
                 "dato": tkfont.Font(family=f, size=cuerpo(9, 8)),
                 "dato_n": tkfont.Font(family=f, size=cuerpo(9, 8), weight="bold")}
            self._fuentes[zf] = j
        return j

    def _aplicar_fuentes(self):
        """Pone la tipografia y las alturas fijas que van con el modo de ahora.

        Es lo que hace que agrandar el chat se vea NITIDO: no se estira nada, se
        le pide a Tk la misma letra con mas cuerpo y la rasteriza de nuevo desde
        el contorno. La cache de cuadros de texto de las burbujas se tira: los
        de antes llevan dentro la fuente vieja."""
        self.zf = self.ZOOM_GRANDE if self.grande else 1.0
        j = self._juego_fuentes(self.zf)
        self.f_tit, self.f_msg = j["tit"], j["msg"]
        self.f_dato, self.f_dato_n = j["dato"], j["dato_n"]
        self.ALTO_LINEA = self.z(19)
        self.H_CAB = self.z(52)
        self.H_PIE = self.z(62)
        for clave, w in list(getattr(self, "_cache_texto", {}).items()):
            try:
                w.destroy()
            except Exception:
                pass
        self._cache_texto = {}
        for widget, ajuste in ((getattr(self, "cab", None), {"height": self.H_CAB}),
                               (getattr(self, "barra", None), {"width": self.z(8)}),
                               (getattr(self, "hilo", None),
                                {"yscrollincrement": self.z(20)}),
                               (getattr(self, "entrada", None), {"font": self.f_msg})):
            if widget is not None:
                try:
                    widget.configure(**ajuste)
                except tk.TclError:
                    pass

    def _medidas(self):
        """Cuanto mide la ventana en el modo de ahora, y en que monitor cae."""
        h = self.hud
        mon = monitor_de(h.ancla_der - ANILLO / 2, h.ancla_b - ANILLO / 2) or \
            (0, 0, h.pantalla_x, h.pantalla_y)
        self.izq, self.arr, self.der, self.aba = mon
        an_mon = max(px(360), self.der - self.izq)
        al_mon = max(px(360), self.aba - self.arr)
        # 6/09/2026 - Pau: "arregla lo de abajo negro del chat". La franja del
        # pico quedaba recortada por la region de Windows y por ahi se veia el
        # escritorio: una banda negra bajo el compositor. Sin cola, el chat
        # acaba justo en la barra de escribir y queda limpio.
        self.COLA = 0
        if self.grande:
            # VENTANA DE TRABAJO. Se respeta lo ultimo que dejo Pau y, si no hay
            # nada guardado, se abre a algo menos de la mitad de ancho y tres
            # cuartos de alto: eso es "como una pestana normal".
            g = self.guardado
            # El monitor lo manda el SITIO GUARDADO, no la bolita. Si se mirara
            # la bolita, una ventana que Pau dejo en la otra pantalla volveria
            # de un salto a la del anillo al reabrir el chat.
            if g.get("x") is not None and g.get("y") is not None:
                m2 = monitor_de(int(g["x"]) + int(g.get("an") or px(600)) // 2,
                                int(g["y"]) + int(g.get("al") or px(600)) // 2)
                if m2:
                    self.izq, self.arr, self.der, self.aba = m2
                    an_mon = max(px(360), self.der - self.izq)
                    al_mon = max(px(360), self.aba - self.arr)
            an = int(g.get("an") or an_mon * 0.44)
            al = int(g.get("al") or al_mon * 0.74)
            self.AN = int(max(self.AN_MIN, min(an, an_mon - px(24))))
            self.AL = int(max(self.AL_MIN, min(al, al_mon - px(24))))
        else:
            # BOCADILLO que sale de la bolita. Pau lo dijo asi: "el chat ha de
            # salir de la bolita como si hablara de el". Es pequeno a proposito:
            # la version acoplada al canto ocupaba un tercio de pantalla y la
            # cerraba a los pocos segundos.
            self.AN = min(px(360), max(px(280), an_mon - px(40)))
            # Pegado a la bolita (5/09): sin holgura entre el pico y el anillo.
            # 7/09: Pau lo pidio mas largo hacia arriba (crece el cuerpo, y como
            # la esquina de abajo esta anclada a la bolita, se estira arriba).
            tope = (h.ancla_b - ANILLO) - (self.arr + px(12))
            self.AL = max(px(380), min(px(620), tope))
        self.CUERPO = self.AL - self.COLA

    def _sitio(self):
        """Donde se pone la ventana. En bocadillo, colgada de la BOLITA (el pico
        tiene que caer justo encima de ella, y se recalcula cada vez que Pau la
        arrastra). En grande, donde Pau la dejo la ultima vez."""
        self._medidas()
        h = self.hud
        if self.grande:
            # Sin pico: una ventana de trabajo no "sale" de ningun sitio.
            self.pico_an, self.pico_x = 0, self.AN
            g = self.guardado
            x, y = g.get("x"), g.get("y")
            if x is None or y is None:
                x = self.izq + (self.der - self.izq - self.AN) // 2
                y = self.arr + (self.aba - self.arr - self.AL) // 2
            self.x = int(min(max(self.izq + px(4), x), self.der - self.AN - px(4)))
            self.y = int(min(max(self.arr + px(4), y), self.aba - self.AL - px(4)))
            return
        # el pico sale a la altura del centro de la bolita
        self.pico_an = px(18)
        self.pico_x = self.AN - px(34) - self.pico_an
        deseada_x = h.ancla_der - ANILLO / 2 + self.pico_an / 2 \
            - (self.pico_x + self.pico_an)
        self.x = int(min(max(self.izq + px(6), deseada_x), self.der - self.AN - px(6)))
        self.y = int(min(max(self.arr + px(6),
                             # solapa un poco el anillo: pegada de verdad
                             h.ancla_b - ANILLO - self.AL + px(10)),
                         self.aba - self.AL - px(4)))

    def seguir_a_bolita(self):
        """Pau arrastra la bolita: el bocadillo va detras, que para eso sale de
        ella. Sin esto se quedaba plantado en mitad de la pantalla."""
        if self.cerrando or self.grande:
            # En grande NO: es una ventana de trabajo puesta donde Pau la quiere,
            # y ademas la bolita se le puede mover por debajo sin molestar.
            return
        self._sitio()
        try:
            self.v.geometry(f"{self.AN}x{self.AL}+{self.x}+{self.y}")
            self._recortar()
            self._apuntar_posicion()
        except tk.TclError:
            pass

    def _recortar(self, an=None, al=None):
        """Silueta de bocadillo: cuerpo redondeado + pico hacia la bolita."""
        an = self.AN if an is None else int(an)
        al = self.AL if al is None else int(al)
        cuerpo = max(px(20), al - self.COLA)
        region_bocadillo(self.v, an, cuerpo, self.RADIO,
                         self.pico_x * an / float(self.AN), self.pico_an,
                         self.COLA)

    # ---------------------------------------------------------- #
    # AGRANDAR: la misma ventana, medida de trabajo (29/09/2026)
    # ---------------------------------------------------------- #
    def _icono_agrandar(self, color, rg):
        """Las flechas de agrandar/replegar, suavizadas (8/10/2026). Misma
        figura que los trazos de antes: diagonal con dos puntas."""
        L = 2 * rg
        d = self.z(7) / float(L)
        dd = self.z(2) / float(L)
        la = self.z(6) / float(L)
        g = max(2, self.z(2)) / float(L)

        def punta(x, y, dx, dy):
            n = math.hypot(dx, dy) or 1.0
            ux, uy = dx / n, dy / n
            out = []
            for lado in (1, -1):
                a = math.radians(145.0) * lado
                rx = ux * math.cos(a) - uy * math.sin(a)
                ry = ux * math.sin(a) + uy * math.cos(a)
                out.append([(x, y), (x + rx * la, y + ry * la)])
            return out
        c0 = 0.5
        if not self.grande:
            tr = [[(c0 - d, c0 + d), (c0 + d, c0 - d)]]
            tr += punta(c0 + d, c0 - d, 1, -1) + punta(c0 - d, c0 + d, -1, 1)
        else:
            tr = [[(c0 + d, c0 - d), (c0 + dd, c0 - dd)],
                  [(c0 - d, c0 + d), (c0 - dd, c0 + dd)]]
            tr += punta(c0 + dd, c0 - dd, -1, 1) + punta(c0 - dd, c0 + dd, 1, -1)
        return icono_trazos(("agrandar", self.grande), L, color, trazos=tr,
                            grosor=g)

    def alternar_grande(self):
        """Del bocadillo a ventana de trabajo y vuelta, con el boton de arriba.

        Pau, 29/09/2026: "es para mi pc principal", "quiero poder agrandarlo...
        como si fuera una pestana normal". El bocadillo NO se toca: sigue siendo
        el modo normal, el que eligio despues de rechazar tres versiones. Esto es
        un segundo tamano.

        Lo importante es que es la MISMA instancia de Chat: no se destruye ni se
        reconstruye nada, asi que `self.mensajes` sigue entero y la conversacion
        continua donde estaba (no se recarga del hub ni se pierde el sitio del
        desplazamiento). Y se cambia de tamano DE UNA VEZ, sin animar la
        geometria: animarla recoloca todos los widgets de Tk en cada fotograma y
        eso es justo lo que daba tirones al abrir el chat (7/09/2026)."""
        self.grande = not self.grande
        anotar(f"chat {'AGRANDADO' if self.grande else 'vuelto al bocadillo'}")
        try:
            ini, fin = self.hilo.yview()
        except Exception:
            ini, fin = 0.0, 1.0
        al_final = fin >= 0.999
        self._aplicar_fuentes()
        self._sitio()
        try:
            self.v.geometry(f"{self.AN}x{self.AL}+{int(self.x)}+{int(self.y)}")
            self.v.update_idletasks()
            self._recortar()
        except tk.TclError:
            return
        try:
            self.pintar_cabecera()
            self._pintar_pie()
            self._pintar_hilo()
            if not al_final:
                self.hilo.yview_moveto(ini)
                self._pintar_barra()
        except Exception as e:
            anotar(f"agrandar: al repintar: {type(e).__name__}: {e}")
        self._apuntar_posicion()
        self._guardar_ventana()
        self._enfocar()

    def _guardar_ventana(self):
        """Deja en disco el modo y, si es el grande, su tamano y su sitio.

        Pau: "que recuerde el ultimo tamano usado". Va en su PROPIO fichero:
        `hud-ajustes.json` escribe los dos interruptores de golpe y ya dejo a
        Jarvis sordo 23 horas, asi que ahi no se anade nada mas."""
        try:
            d = dict(self.guardado)
            d["grande"] = bool(self.grande)
            if self.grande:
                d.update({"an": int(self.AN), "al": int(self.AL),
                          "x": int(self.x), "y": int(self.y)})
            self.guardado = d
            escribir_json_atomico(CHAT_VENTANA, d)
        except Exception as e:
            anotar(f"ventana del chat: no se ha guardado: {type(e).__name__}: {e}")

    def _hilo_cambio(self, _e=None):
        """El lienzo del hilo ha cambiado de tamano: se repinta cuando PARA.

        Sin esto, arrastrar el asa de tamano dispara un repintado completo del
        hilo -cuarenta burbujas con sus cuadros de texto- por cada pixel."""
        try:
            if self._pend_hilo:
                self.v.after_cancel(self._pend_hilo)
        except Exception:
            pass
        self._pend_hilo = None
        try:
            self._pend_hilo = self.v.after(45, self._repintar_hilo_ya)
        except tk.TclError:
            pass

    def _repintar_hilo_ya(self):
        self._pend_hilo = None
        if self.vivo and not self.cerrando:
            self._pintar_hilo()

    def _mover_pie(self, e):
        """Arrastrando el asa de la esquina: cambia el tamano de la ventana.

        Durante el arrastre solo se mueve la geometria y se repinta el pie; el
        hilo espera a que se suelte (lo encola _hilo_cambio)."""
        if not self._redim:
            return
        x0, y0, an0, al0 = self._redim
        an_mon, al_mon = self.der - self.izq, self.aba - self.arr
        self.AN = int(max(self.AN_MIN, min(an0 + (e.x_root - x0), an_mon - px(24))))
        self.AL = int(max(self.AL_MIN, min(al0 + (e.y_root - y0), al_mon - px(24))))
        self.CUERPO = self.AL - self.COLA
        try:
            self.v.geometry(f"{self.AN}x{self.AL}+{int(self.x)}+{int(self.y)}")
            self._recortar()
            self._pintar_pie()
            self.pintar_cabecera()
        except tk.TclError:
            pass

    def _soltar_pie(self, _e=None):
        if not self._redim:
            return
        self._redim = None
        try:
            self._pintar_hilo()
        except Exception as e:
            anotar(f"tamano del chat: al repintar: {type(e).__name__}: {e}")
        self._apuntar_posicion()
        self._guardar_ventana()

    def _soltar_cab(self, _e=None):
        """Se suelta la cabecera: si se estaba moviendo, se recuerda el sitio."""
        if hasattr(self, "_agarre"):
            del self._agarre
            if self.grande:
                # Puede haberse ido a otra pantalla: los limites con los que se
                # recorta el asa de tamano tienen que ser los de ESTA.
                m2 = monitor_de(self.x + self.AN // 2, self.y + self.AL // 2)
                if m2:
                    self.izq, self.arr, self.der, self.aba = m2
                self._guardar_ventana()
            self._apuntar_posicion()

    def _fuera_cab(self, _e=None):
        self.sobre_cruz = False
        self.sobre_grande = False
        if self.sobre_reactor:
            self.sobre_reactor = False
            try:
                self.cab.configure(cursor="")
            except tk.TclError:
                pass
        self._globo_tareas(False)

    # ---------------------------------------------------------- #
    # aparecer y desaparecer CRECIENDO DESDE LA BOLITA
    # ---------------------------------------------------------- #
    def _fundir(self, entrando, t0=None):
        """El bocadillo CRECE desde la bolita (y se encoge hacia ella al cerrar).

        Nada de desplazarse desde el canto de la pantalla: Pau lo rechazo con
        estas palabras, "quiero una cruz, nada de desplazar a la derecha", y
        luego pidio que "salga de la bolita como si hablara de el". Se deja fija
        la esquina de abajo a la derecha —donde esta el pico, pegado a la
        bolita— y se despliegan el ancho y el alto con desaceleracion."""
        ahora = time.time()
        if t0 is None:
            t0 = ahora
            self._fotogramas = 0
            self._ms_alfa = self._ms_region = 0.0
        self._fotogramas = getattr(self, "_fotogramas", 0) + 1
        # 7/09/2026 - Pau: "se ve muy mal cuando se abre el chat". Crecia de
        # golpe cambiando ancho, alto Y posicion en cada fotograma, y ademas
        # recalculaba la region redondeada de Windows cada vez: eso da tirones y
        # bordes rotos. Ahora la ventana se coloca YA en su sitio y solo se
        # interpola la OPACIDAD. Es lo que se ve limpio.
        t = min(1.0, (ahora - t0) * 1000.0 / self.MS_FUNDIDO)
        suave = 1.0 - (1.0 - t) ** 3            # ease-out cubico
        f = suave if entrando else (1.0 - suave)
        # 7/09/2026 - Pau: "quiero la animacion de que el chat salga de ahi y al
        # cerrar se pliegue ahi". La ventana NO se mueve ni se redimensiona: se
        # queda en su sitio y su tamano final, y lo que crece es la REGION
        # visible desde la esquina del pico (abajo a la derecha), que es la que
        # toca la bolita. Asi se despliega desde ella sin los tirones que daba
        # animar `geometry` (cada cambio recolocaba todos los widgets de Tk).
        try:
            m0 = time.time()
            self.v.attributes("-alpha", round(0.10 + 0.90 * min(1.0, f * 2.2), 3))
            m1 = time.time()
            region_creciendo(self.v, self.AN, self.AL,
                             self.AN * (0.16 + 0.84 * f),
                             self.AL * (0.16 + 0.84 * f), self.RADIO)
            m2 = time.time()
            self._ms_alfa = getattr(self, "_ms_alfa", 0.0) + (m1 - m0) * 1000
            self._ms_region = getattr(self, "_ms_region", 0.0) + (m2 - m1) * 1000
        except tk.TclError:
            return
        if t < 1.0:
            self.v.after(8, lambda: self._fundir(entrando, t0))
        elif not entrando:
            self._destruir()
        else:
            # Blindado: esto corre en un callback de Tk y el HUD va con
            # pythonw, o sea SIN stderr. Un fallo aqui no se ve por ningun
            # lado y se lleva por delante lo que venga detras (el 8/09/2026 se
            # llevaba el enganche de soltar ficheros, y no habia ni rastro).
            try:
                self.v.geometry(f"{self.AN}x{self.AL}+{self.x}+{self.y}")
                self._recortar()                # ya con su pico
                self._apuntar_posicion()
            except Exception as e:
                anotar(f"fundido: al asentar la ventana: {type(e).__name__}: {e}")
            # Cuanto ha costado abrirse. Se apunta porque la fluidez de esto es
            # de lo que mas mira Pau y a ojo no se distingue un tiron de 40 ms.
            try:
                ms = (ahora - t0) * 1000.0
                anotar(f"animacion de apertura: {ms:.0f} ms en "
                       f"{self._fotogramas} fotogramas "
                       f"({self._fotogramas / max(ms, 1) * 1000:.0f}/s, "
                       f"previsto {self.MS_FUNDIDO} ms) | alfa "
                       f"{self._ms_alfa:.0f} ms, region {self._ms_region:.0f} ms, "
                       f"resto {ms - self._ms_alfa - self._ms_region:.0f} ms")
            except Exception as e:
                anotar(f"fundido: al medir: {type(e).__name__}: {e}")
            # Ya esta puesto y quieto: ahora si, el enganche de los ficheros.
            self._enganchar_soltar()

    def se_ve(self, contar=False):
        """True si el chat se VE en pantalla, o sea, si no lo tapa nada.

        8/09/2026 - Pau: "hay que darle como varias veces para que se cierre el
        chat". Culpa mia: esto preguntaba por el PRIMER PLANO
        (GetForegroundWindow), y al pulsar la bolita el primer plano pasa a la
        bolita, asi que el chat nunca contaba como "delante" y la bolita se
        dedicaba a traerlo una y otra vez en vez de cerrarlo.

        Lo que hay que preguntar es quien se ve ENCIMA del chat, que no depende
        del foco. Se miran tres puntos porque la bolita se le monta en una
        esquina y ella tambien es "otra ventana".

        Con contar=True deja en el log que ha visto en cada punto: sin eso no
        hay forma de saber por que dice que no se ve."""
        try:
            hwnd = self.v.winfo_id()
            raiz = _u32.GetAncestor(hwnd, GA_ROOT) or hwnd
            # winfo_rootx() YA da la coordenada real de Windows, negativos
            # incluidos. Aqui se le sumaba ademas origen_virtual() y los tres
            # puntos se iban 1920 px a la izquierda: caian sobre otra ventana y
            # el chat contaba SIEMPRE como tapado, asi que la bolita no lo
            # cerraba nunca (8/09/2026, Pau: "sigue sin cerrarse al pulsar").
            # Comprobado contra GetWindowRect en el PC: Tk (2191,646) = real
            # (2191,646), con el virtual empezando en (-1920,-117). El origen
            # virtual solo hace falta para las CAPTURAS, que empiezan ahi.
            x, y = self.v.winfo_rootx(), self.v.winfo_rooty()
            an, al = self.v.winfo_width(), self.v.winfo_height()
            visto, detalle = False, []
            for cx, cy in ((x + an // 2, y + al // 2),
                           (x + an // 4, y + al // 4),
                           (x + an // 2, y + al // 5)):
                h = _u32.WindowFromPoint(_PUNTO(cx, cy))
                mio = bool(h) and (h in (hwnd, raiz)
                                   or _u32.GetAncestor(h, GA_ROOT) == raiz)
                visto = visto or mio
                if contar:
                    detalle.append(f"({cx},{cy})->{(h or 0):#x}"
                                   + ("=mio" if mio else ""))
            if contar:
                anotar(f"se_ve: chat {hwnd:#x} raiz {raiz:#x} en ({x},{y}) "
                       f"{an}x{al} | " + " ".join(detalle) + f" -> {visto}")
            return visto
        except Exception as e:
            if contar:
                anotar(f"se_ve: ha fallado: {type(e).__name__}: {e}")
            return True

    def cerrar(self, motivo="?"):
        """Esc o la bolita. Se desvanece y luego se destruye.

        El motivo va al log porque el 8/09/2026 Pau dijo "se me cierra solo" y
        no habia forma de saber si lo cerraba el, si era un despliegue o si era
        un tercer camino."""
        if self.cerrando:
            return
        anotar(f"chat cerrado (lo pide: {motivo})")
        try:
            os.remove(CHAT_ABIERTO)      # lo ha cerrado EL: que no vuelva solo
        except OSError:
            pass
        self.cerrando = True
        self._fundir(entrando=False)

    def _destruir(self):
        self.vivo = False
        # Primero soltar la ventana, luego destruirla: si se hace al reves, el
        # procedimiento de Python se queda colgando de un hwnd muerto.
        try:
            desenganchar_soltar(self.v)
        except Exception as e:
            anotar(f"soltar: no he podido desenganchar al cerrar: {type(e).__name__}: {e}")
        try:
            self.v.destroy()
        except Exception:
            pass
        self.hud.chat = None

    # ---------------------------------------------------------- #
    def _apuntar_posicion(self):
        """Deja la posicion REAL de la ventana en hud-chat-pos.txt. Lo usan las
        capturas de verificacion, que desde una sesion SSH no pueden preguntarle
        nada a la ventana (esta en otra estacion de ventanas)."""
        try:
            vx, vy = origen_virtual()
            with open(os.path.join(DIR, "hud-chat-pos.txt"), "w", encoding="utf-8") as f:
                f.write(f"{self.v.winfo_rootx()},{self.v.winfo_rooty()},"
                        f"{self.v.winfo_width()},{self.v.winfo_height()},"
                        f"virtual={vx},{vy},"
                        f"mapeada={int(bool(self.v.winfo_ismapped()))}")
        except Exception:
            pass

    def _enfocar(self):
        try:
            self.v.lift()
            self.v.focus_force()
            self.entrada.focus_force()
            if os.name == "nt":
                # Sin bordes, Windows no siempre le da el primer plano solo.
                ctypes.windll.user32.SetForegroundWindow(self.v.winfo_id())
                self.entrada.focus_force()
        except Exception:
            pass

    def _pulsar_cab(self, e):
        h = self.hud
        l, t, r, b = getattr(self, "zona_reactor", (0, 0, 0, 0))
        if l <= e.x <= r and t <= e.y <= b:
            # Se va ANTES de dejar _agarre puesto: pulsar el reactor abre las
            # tareas, no arrastra la ventana.
            anotar("reactor de la cabecera: abriendo el panel de tareas")
            abrir_en_pc(PANEL_TAREAS)
            return
        for zona, campo in ((getattr(self, "zona_bmicro", None), "escucha_on"),
                            (getattr(self, "zona_bmsg", None), "mensajes_on")):
            if not zona:
                continue
            l2, t2, r2, b2 = zona
            if l2 <= e.x <= r2 and t2 <= e.y <= b2:
                setattr(h, campo, not getattr(h, campo))
                h._guardar_ajustes()
                anotar(f"{campo}: {'ON' if getattr(h, campo) else 'OFF'}")
                self.pintar_cabecera()
                return
        l, t, r, b = getattr(self, "zona_grande", (0, 0, 0, 0))
        if l <= e.x <= r and t <= e.y <= b:
            self.alternar_grande()
            return
        l, t, r, b = getattr(self, "zona_cruz", (0, 0, 0, 0))
        if l <= e.x <= r and t <= e.y <= b:
            self.leer_solo = not getattr(self, "leer_solo", False)
            if self.leer_solo:
                # 7/09/2026 - Pau: "no quiero que se encolen los mensajes; cuando
                # vuelvo a activar el audio solo ha de sonar el que llega cuando
                # lo tengo activado". Al encenderlo se marca como YA LEIDO lo
                # ultimo que hay, asi que solo se leera lo que llegue a partir de
                # ahora. Sin esto, al reactivarlo soltaba la ultima respuesta
                # vieja de golpe.
                ult = self.mensajes[-1] if self.mensajes else None
                self._ya_leido = ((ult.get("text") or "").strip()
                                  if ult and ult.get("role") == "assistant" else None)
            anotar(f"lectura automatica: {'ON' if self.leer_solo else 'OFF'}")
            guardar_ajuste_hud("audio", bool(self.leer_solo))
            self.pintar_cabecera()
        else:
            self._agarre = (e.x, e.y)      # arrastrar la ventana por la cabecera

    def _mover_cab(self, e):
        """Al mover el chat se lleva la BOLITA consigo. Pau, 6/09/2026: "cuando
        cojo el chat se separa de la bolita". Antes el chat se movia solo y el
        ancla se quedaba donde estaba, asi que quedaban dos cosas sueltas."""
        if not hasattr(self, "_agarre"):
            return
        try:
            self.x = self.v.winfo_x() + e.x - self._agarre[0]
            self.y = self.v.winfo_y() + e.y - self._agarre[1]
            self.v.geometry(f"{self.AN}x{self.AL}+{int(self.x)}+{int(self.y)}")
            if self.grande:
                # En grande la ventana se mueve SOLA. Arrastrar la bolita detras
                # de una ventana de 800 px de alto la echaria fuera de la
                # pantalla (el ancla es y + AL + ANILLO), y ademas una ventana de
                # trabajo no tiene por que llevarse la bolita a rastras.
                return
            # y la bolita se viene detras, pegada a la esquina de abajo derecha
            h = self.hud
            h.ancla_der = int(self.x + self.AN - px(16))
            h.ancla_b = int(self.y + self.AL + ANILLO)
            h.movido = True
            h._geo = None
            h._colocar(h.w, h.h)
        except tk.TclError:
            pass

    def _raton_cab(self, e):
        """Realce de la cruz al pasar por encima. La cabecera se repinta 14 veces
        por segundo, asi que basta con apuntar si el raton esta dentro."""
        l, t, r, b = getattr(self, "zona_cruz", (0, 0, 0, 0))
        self.sobre_cruz = (l <= e.x <= r and t <= e.y <= b)
        l, t, r, b = getattr(self, "zona_grande", (0, 0, 0, 0))
        self.sobre_grande = (l <= e.x <= r and t <= e.y <= b)
        l, t, r, b = getattr(self, "zona_reactor", (0, 0, 0, 0))
        dentro = (l <= e.x <= r and t <= e.y <= b)
        if dentro != self.sobre_reactor:
            self.sobre_reactor = dentro
            try:
                self.cab.configure(cursor="hand2" if dentro else "")
            except tk.TclError:
                pass
            self._globo_tareas(dentro)

    def _globo_tareas(self, mostrar):
        """Globito "Ver mis tareas" bajo el reactor de la cabecera.

        Es un Toplevel diminuto y no texto en el lienzo: entre el titulo y los
        cuatro botones de la derecha no queda sitio para un rotulo, y meterlo
        ahi movia la cabecera entera."""
        try:
            g = getattr(self, "_globo", None)
            if not mostrar:
                if g is not None and g.winfo_exists():
                    g.withdraw()
                return
            if g is None or not g.winfo_exists():
                g = tk.Toplevel(self.v)
                g.overrideredirect(True)
                g.attributes("-topmost", True)
                g.configure(bg=CHAT_LINEA)
                self._globo_txt = tk.Label(g, text="Ver mis tareas",
                                           bg=CHAT_BARRA, fg=AZUL_CLARO,
                                           font=self.f_dato_n)
                self._globo_txt.pack(padx=1, pady=1, ipadx=self.z(7),
                                     ipady=self.z(3))
                self._globo = g
            # La letra se rehace al cambiar de modo: se vuelve a poner siempre.
            self._globo_txt.config(font=self.f_dato_n)
            g.deiconify()
            g.update_idletasks()
            x = self.v.winfo_rootx() + self.z(26) - g.winfo_width() // 2
            y = self.v.winfo_rooty() + int(self.H_CAB) + self.z(4)
            g.geometry("+%d+%d" % (int(x), int(y)))
            g.lift()
        except Exception as e:
            # Se traga TODO a proposito: esto cuelga de <Motion>, y si reventara
            # se llevaria por delante el realce de la cruz y el de agrandar, que
            # se apuntan en el mismo manejador. Un globito no vale eso.
            self._globo = None
            if not isinstance(e, tk.TclError):
                anotar(f"globo de tareas: {type(e).__name__}: {e}")

    def _pulsar_pie(self, e):
        # El asa de tamano manda: esta en la esquina, donde no hay nada mas.
        self._redim = None
        asa = getattr(self, "zona_asa", None)
        if asa and asa[0] <= e.x <= asa[2] and asa[1] <= e.y <= asa[3]:
            self._redim = (e.x_root, e.y_root, self.AN, self.AL)
            return
        extra = self._alto_adjunto()
        if extra and e.y < extra:
            if e.x >= self.AN - self.z(50):
                self._quitar_adjunto()       # la X de la tarjeta
            return
        if e.x >= self.AN - self.z(60):
            self.parar() if self.pensando else self.enviar()
        elif e.x >= self.AN - self.z(98):
            # Microfono: el UNICO sitio de todo el HUD que enciende la escucha.
            # Ni el clic en la bolita ni nada mas escribe despertar.json: el
            # 5/09/2026 la bolita lo hacia y grabo la television sin venir a
            # cuento.
            self.hud.despertar("boton del microfono del chat")
            self.micro_hasta = time.time() + 2.0
            self._pintar_micro()
        elif e.x <= self.z(50):
            self._elegir_imagen()
        elif e.x <= self.z(84):
            self._capturar_pantalla()

    def _rueda(self, e):
        self.hilo.yview_scroll(int(-e.delta / 120) * 3, "units")
        self._pintar_barra()
        return "break"

    def _tecla_en_campo(self, e):
        """Al primer caracter de verdad, fuera la pista (y el gris con ella).

        Corre ANTES de que Tk inserte la tecla -el binding del widget va por
        delante del de la clase-, asi que el campo queda limpio y lo que escribe
        no se mezcla con el aviso que hubiera."""
        if not self._con_pista:
            return
        if not e.char or not e.char.isprintable():
            return                      # flechas, Ctrl, Alt, F5...
        self._quitar_pista()

    def _poner_pista(self):
        """Texto guia dentro del campo. Tk no lo trae de serie y un campo vacio
        sin nada escrito no dice a que ha venido."""
        try:
            if not self.entrada.get():
                self._con_pista = True
                self._pista_puesta = self._pista
                self.entrada.insert(0, self._pista)
                self.entrada.config(fg=GRIS_HORA)
        except tk.TclError:
            pass

    def _quitar_pista(self):
        try:
            if self._con_pista:
                self._con_pista = False
                self.entrada.delete(0, "end")
            self.entrada.config(fg=TEXTO_PAU)
        except tk.TclError:
            pass

    def _crecio_el_cuadro(self):
        """El cuadro de escribir ha cambiado de alto: se repinta el pie.

        Con guardia, porque el primer aviso llega mientras se esta montando la
        ventana (al poner el texto guia) y ahi todavia faltan piezas."""
        if getattr(self, "_pie_listo", False):
            self._pintar_pie()

    def _intro(self, _e=None):
        self.enviar()
        return "break"               # que el Text NO meta el salto de linea

    def _escape(self, _e=None):
        """Escape con Jarvis trabajando = PARAR. Escape en reposo = cerrar."""
        if self.pensando:
            self.parar()
        else:
            self.cerrar("Esc")
        return "break"

    # ---------------------------------------------------------- #
    # parar y repetir
    # ---------------------------------------------------------- #
    def parar(self):
        """Corta el encargo en marcha y lo devuelve al cuadro de escribir.

        7/09/2026 - Pau: "quiero poder pararlo y reejecutar una tarea, ahora le
        he dado una complicada". Antes, una vez enviado, no habia marcha atras:
        habia que esperar los tres minutos largos del turno aunque el encargo
        estuviera mal desde la primera palabra. Ahora el boton de enviar se
        convierte en un STOP mientras piensa, y al pararlo el texto vuelve al
        cuadro tal cual: se corrige y se manda otra vez con Intro."""
        if not self.pensando:
            return
        texto = ""
        if self.pendientes:
            texto = (self.pendientes[0].get("text") or "")
        elif self._hist:
            texto = self._hist[-1]
        threading.Thread(target=self._parar_hilo, args=(texto,),
                         daemon=True).start()

    def _parar_hilo(self, texto):
        try:
            url = (self.cfg.get("url") or "http://127.0.0.1:18830").rstrip("/")
            cuerpo = json.dumps({"session": self.cfg.get("sesion", "main")}).encode()
            req = urllib.request.Request(url + "/parar", data=cuerpo, headers={
                "X-Jarvis-Token": self.cfg.get("token", ""),
                "X-Jarvis-Equipo": (self.cfg.get("equipo")
                                    or socket.gethostname() or ""),
                "Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=30) as r:
                d = json.load(r)
            texto = (d.get("texto") or texto)
        except Exception as ex:
            anotar(f"chat/parar: {type(ex).__name__}: {ex}")
        try:
            self.v.after(0, self._parado, texto)
        except Exception:
            pass

    def _parado(self, texto):
        if not self.vivo:
            return
        self.pensando = False
        self.pendientes = []
        self._marcar_pensando(False)
        if texto:
            # el encargo vuelve al cuadro, listo para corregir y reenviar
            self._con_pista = False
            self.entrada.delete(0, "end")
            self.entrada.insert(0, texto)
            self.entrada.config(fg=TEXTO_PAU)
            try:
                self.entrada.focus_force()
                self.entrada.icursor("end")
            except Exception:
                pass
        self.mensajes = list(self.mensajes) + [
            {"role": "assistant", "text": "Parado, Señor.",
             "ts": time.strftime("%Y-%m-%dT%H:%M:00Z", time.gmtime())}]
        self._pintar_pie()
        self._pintar_hilo()

    def _recordar(self, paso):
        if not self._hist:
            return "break"
        self._hist_i = max(0, min(len(self._hist), self._hist_i + paso))
        self.entrada.delete(0, "end")
        self._con_pista = False
        self.entrada.config(fg=TEXTO_PAU)
        if self._hist_i < len(self._hist):
            self.entrada.insert(0, self._hist[self._hist_i])
        return "break"

    # ---------------------------------------------------------- #
    # cabecera: reactor en miniatura + estado real
    # ---------------------------------------------------------- #
    def _latir(self):
        """Anima la cabecera SOLO cuando hay algo que animar.

        7/09/2026 - Pau: "se sigue viendo muy muy petado". Medido: con el chat
        abierto, `pythonw` estaba en **12,5% de un nucleo**, y era esto: se
        repintaba la cabecera entera (el reactorcito con sus 9 arcos y ovalos)
        **14 veces por segundo, siempre**, aunque Jarvis estuviera dormido y no
        pasara absolutamente nada.
        Ahora: 14 fps mientras escucha/piensa/habla o el micro late, y **1 fps
        en reposo**, que es el 99% del tiempo (ahi solo hay que refrescar la hora
        y el modelo). Medido despues: de 12,5% a menos del 1%.
        """
        if not self.vivo:
            return
        h = self.hud
        activo = (getattr(h, "estado_actual", "dormido") != "dormido"
                  or self.pensando or time.time() < self.micro_hasta)
        # 7/09/2026 - Pau: "al lado J.A.R.V.I.S la rueda va muy petada". Estaba
        # a 6 ms (166 fps) por aquello de "ponle 160 Hz como todo", y ahi esta
        # el problema: repintar el reactorcito entero -nueve arcos y sus ovalos-
        # 166 veces por segundo es mas de lo que da Tk, asi que los fotogramas
        # salian irregulares y el giro se veia A TIRONES. Pedir mas Hz de los
        # que se pueden pintar no da mas fluidez, da menos.
        # 60 fps mientras pasa algo, 10 en reposo, y el giro se calcula por
        # TIEMPO y no por fotograma: asi la rueda va a la misma velocidad
        # aunque el ordenador este cargado.
        # Ficheros soltados: se atienden AQUI, no en el procedimiento de
        # ventana (ver _soltados). Uno por latido, que cada uno abre un hilo.
        while self.soltados:
            ruta = self.soltados.pop(0)
            try:
                self._soltado(ruta)
            except Exception as e:
                anotar(f"SOLTAR: al procesarlo: {type(e).__name__}: {e}")

        ahora = time.time()
        dt = min(0.25, max(0.0, ahora - getattr(self, "_t_latido", ahora)))
        self._t_latido = ahora
        self.fase += (1.02 if activo else 0.225) * dt
        try:
            self._latidos = getattr(self, "_latidos", 0) + 1
            if self._latidos % (30 if activo else 3) == 0 and not self.cerrando:
                self._apuntar_posicion()
            self.pintar_cabecera()
            self._pintar_micro()
            if self.pensando:
                self.puntos += 1
                # A 60 fps, repintar el hilo cada 3 latidos son 20 repintados
                # por segundo con sus treinta cuadros de texto: cada cuarto de
                # segundo basta y sobra para animar tres puntitos.
                if self.puntos % 15 == 0:
                    self._pintar_hilo()
            # 8/10/2026: 2 fps en reposo (antes 10) y 30 activa (antes 60): el
            # reactor ya es una imagen en cache y no hace falta mas.
            self.v.after(33 if activo else 500, self._latir)
        except tk.TclError:
            self.vivo = False

    def pintar_cabecera(self):
        c = self.cab
        c.delete("all")
        h = self.hud
        estado = getattr(h, "estado_actual", "dormido")
        perfil = PERFILES.get(estado, PERFIL_BASE)
        ac = perfil["acento"]
        m = h._modelo()
        # El ambar avisa de que trabaja un modelo SUPLENTE. Se queda solo en el
        # nombre del modelo: tenirlo todo de ambar convertia el aviso en la
        # decoracion de la ventana entera y dejaba de avisar de nada.
        col_modelo = AMBAR if (m and m[1] == AMBAR) else atenuar(AZUL_MEDIO, 1.0)

        # Fondo con un degradado muy leve: da profundidad sin ensuciar. Son 22
        # bandas de un pixel; en un lienzo de Tk eso no se nota en el consumo.
        bandas = 22
        for i in range(bandas):
            y0 = self.H_CAB * i / bandas
            c.create_rectangle(0, y0, self.AN, self.H_CAB * (i + 1) / bandas + 1,
                               fill=mezclar(PANEL_ALTO, CHAT_BARRA, i / (bandas - 1.0)),
                               outline="")
        c.create_line(0, self.H_CAB - 1, self.AN, self.H_CAB - 1,
                      fill=CHAT_LINEA, width=max(1, self.z(1)))

        # --- reactor, con el mismo lenguaje que la bolita ---
        cx, cy, R = self.z(26), self.H_CAB / 2.0, self.z(13)
        # 29/09/2026 - ESTE reactorcito (el de la cabecera del chat, NO la
        # bolita flotante) abre el panel de tareas de Pau. Area de clic
        # generosa y un aro leve al pasar por encima, como los demas botones.
        rz = R * 1.45
        self.zona_reactor = (cx - rz, cy - rz, cx + rz, cy + rz)
        if self.sobre_reactor:
            ha = R * 1.32
            c.create_oval(cx - ha, cy - ha, cx + ha, cy + ha, fill="",
                          outline=atenuar(AZUL_FUERTE, 0.75),
                          width=max(1, self.z(1)))
        # 8/10/2026: el mismo reactor, rasterizado suave (ver reactor_img).
        _lat = 0.5 + 0.5 * math.sin(self.fase * 3.0)
        _fr = reactor_img(R, ac, perfil["energia"],
                          (self.fase * 60 * perfil["vel"]) % 360, _lat,
                          h.nivel_suave)
        if _fr is not None:
            self._foto_reactor = _fr
            poner_icono(c, cx, cy, _fr)
        else:
            for k in range(4, 0, -1):
                t = k / 4.0
                r = R * (0.35 + 0.8 * t)
                c.create_oval(cx - r, cy - r, cx + r, cy + r, outline="",
                              fill=mezclar("#0A1A22", CHAT_BARRA, t ** 1.2))
            ang = (self.fase * 60 * perfil["vel"]) % 360
            for i in range(3):
                c.create_arc(cx - R * 0.88, cy - R * 0.88, cx + R * 0.88, cy + R * 0.88,
                             start=ang + i * 120, extent=64, style=tk.ARC,
                             outline=atenuar(ac, 0.35 + 0.5 * perfil["energia"]),
                             width=max(1, self.z(2)))
            for i in range(2):
                c.create_arc(cx - R * 0.56, cy - R * 0.56, cx + R * 0.56, cy + R * 0.56,
                             start=-ang * 1.6 + i * 180, extent=92, style=tk.ARC,
                             outline=atenuar(ac, 0.8), width=max(1, self.z(2)))
            lat = 0.5 + 0.5 * math.sin(self.fase * 3.0)
            b = R * (0.24 + 0.07 * lat + 0.16 * h.nivel_suave)
            c.create_oval(cx - b, cy - b, cx + b, cy + b, outline="",
                          fill=mezclar(ac, BLANCO_HUD, 0.25 + 0.35 * lat))

        # --- titulo (15 negrita) y linea de datos (9) ---
        tx = self.z(46)
        c.create_text(tx, cy - self.z(8), anchor="w", text=".".join("JARVIS"),
                      fill=AZUL_CLARO, font=self.f_tit)
        pb = max(2, self.z(3))
        c.create_oval(tx + 1, cy + self.z(7) - pb, tx + 1 + 2 * pb, cy + self.z(7) + pb,
                      fill=ac, outline="")
        xs = tx + 2 * pb + self.z(8)
        c.create_text(xs, cy + self.z(8), anchor="w", text=perfil["rotulo"],
                      fill=atenuar(ac, 0.9), font=self.f_dato_n)
        nombre = getattr(h, "modelo_nombre", "")
        if nombre:
            xs += self.f_dato_n.measure(perfil["rotulo"]) + self.z(10)
            c.create_text(xs, cy + self.z(8), anchor="w", text="·",
                          fill=GRIS_HORA, font=self.f_dato_n)
            c.create_text(xs + self.z(10), cy + self.z(8), anchor="w", text=nombre,
                          fill=col_modelo, font=self.f_dato_n)

        # --- LA CRUZ de cerrar. Pau la pidio por su nombre. Dos trazos en el
        #     lienzo (nada de la equis del sistema: la ventana no tiene bordes),
        #     con un area de clic generosa y realce al pasar el raton.
        xx, yy = self.AN - self.z(30), cy
        r = self.z(17)
        self.zona_cruz = (xx - r, yy - r, xx + r, yy + r)
        # LOS DOS INTERRUPTORES, junto al altavoz (7/09/2026). Pau: "los botones
        # al lado del altavoz". Micro = si esta apagado no se activa ni diciendo
        # "Jarvis"; Mensajes = si esta apagado, las respuestas no saltan en la
        # burbuja. Tachados cuando estan apagados.
        h = self.hud
        rb = self.z(11)
        for clave, dx, on in (("micro", self.z(74), h.escucha_on),
                              ("msg",   self.z(40), h.mensajes_on)):
            bx2, by2 = xx - dx, yy
            if clave == "micro":
                self.zona_bmicro = (bx2 - rb, by2 - rb, bx2 + rb, by2 + rb)
            else:
                self.zona_bmsg = (bx2 - rb, by2 - rb, bx2 + rb, by2 + rb)
            col = AZUL_FUERTE if on else "#3A4C56"
            _fi = icono("micro" if clave == "micro" else "mensaje", col,
                        self.z(22), tachado=not on, glifo_pct=0.70)
            if _fi is not None:
                poner_icono(c, bx2, by2, _fi)
                continue
            if clave == "micro":
                c.create_oval(bx2 - self.z(3), by2 - self.z(6), bx2 + self.z(3), by2 + self.z(2),
                              fill=col, outline="")
                c.create_line(bx2, by2 + self.z(2), bx2, by2 + self.z(6),
                              fill=col, width=max(1, self.z(2)))
                c.create_arc(bx2 - self.z(6), by2 - self.z(5), bx2 + self.z(6), by2 + self.z(5),
                             start=200, extent=140, style=tk.ARC,
                             outline=col, width=max(1, self.z(2)))
            else:
                rect_redondo(c, bx2 - self.z(7), by2 - self.z(6), bx2 + self.z(7), by2 + self.z(2),
                             self.z(2), fill=col, outline="")
                c.create_polygon(bx2 - self.z(2), by2 + self.z(2), bx2 + self.z(3), by2 + self.z(2),
                                 bx2 - self.z(4), by2 + self.z(7), fill=col, outline="")
            if not on:
                c.create_line(bx2 - self.z(8), by2 + self.z(8), bx2 + self.z(8), by2 - self.z(8),
                              fill="#8FA6B2", width=max(1, self.z(2)))
        # --- AGRANDAR / VOLVER AL BOCADILLO (29/09/2026) ---
        # Cuarto de la fila, a la izquierda de los tres interruptores. Una
        # diagonal con dos puntas: hacia fuera para agrandar, hacia el centro
        # para volver. Trazos rectos, que a este tamano es lo unico que se ve
        # limpio (misma leccion que los iconos del compositor).
        gx2, gy2, rg = xx - self.z(108), yy, self.z(13)
        self.zona_grande = (gx2 - rg, gy2 - rg, gx2 + rg, gy2 + rg)
        cg = BLANCO_HUD if self.sobre_grande else AZUL_FUERTE
        gg = max(2, self.z(2))
        d = self.z(7)
        if self.sobre_grande:
            c.create_oval(gx2 - rg, gy2 - rg, gx2 + rg, gy2 + rg,
                          fill=mezclar(CHAT_BARRA, AZUL_MEDIO, 0.45),
                          outline=atenuar(AZUL_FUERTE, 0.8), width=max(1, self.z(1)))
        _fg = self._icono_agrandar(cg, rg)
        if _fg is not None:
            poner_icono(c, gx2, gy2, _fg)
        else:
            if not self.grande:
                c.create_line(gx2 - d, gy2 + d, gx2 + d, gy2 - d, fill=cg, width=gg,
                              capstyle=tk.ROUND)
                punta_flecha(c, gx2 + d, gy2 - d, 1, -1, self.z(6), cg, gg)
                punta_flecha(c, gx2 - d, gy2 + d, -1, 1, self.z(6), cg, gg)
            else:
                # dos trazos que van de las esquinas al centro, con la punta MIRANDO
                # al centro: el gesto de replegar
                dd = self.z(2)
                c.create_line(gx2 + d, gy2 - d, gx2 + dd, gy2 - dd, fill=cg, width=gg,
                              capstyle=tk.ROUND)
                c.create_line(gx2 - d, gy2 + d, gx2 - dd, gy2 + dd, fill=cg, width=gg,
                              capstyle=tk.ROUND)
                punta_flecha(c, gx2 + dd, gy2 - dd, -1, 1, self.z(6), cg, gg)
                punta_flecha(c, gx2 - dd, gy2 + dd, 1, -1, self.z(6), cg, gg)
        if self.sobre_cruz:
            c.create_oval(xx - r, yy - r, xx + r, yy + r,
                          fill=mezclar(CHAT_BARRA, AZUL_MEDIO, 0.45),
                          outline=atenuar(AZUL_FUERTE, 0.8), width=max(1, self.z(1)))
        # 6/09/2026 - Pau: "quita la cruz, si le doy a la bolita se abre y si no
        # se cierra" + "quiero arriba un boton de altavoz para que me lea
        # automaticamente la respuesta". Asi que este sitio deja de ser la cruz y
        # pasa a ser el interruptor de LECTURA AUTOMATICA: cuando esta encendido,
        # cada respuesta nueva de Jarvis se lee sola en voz alta.
        encendido = getattr(self, "leer_solo", False)
        # Apagado se pinta EXACTAMENTE como el micro y el de mensajes (mismo gris
        # y mismo tachado): son tres interruptores en fila y tienen que leerse
        # como una familia. 7/09/2026, Pau: "el icono del altavoz apagado ha de
        # ser como los otros" — estaba en azul medio y con una rayita corta al
        # lado, en vez del aspa que llevan los demas.
        col = BLANCO_HUD if self.sobre_cruz else (
            AZUL_FUERTE if encendido else "#3A4C56")
        _fa = icono("altavoz_on" if encendido else "altavoz_off", col,
                    self.z(22), tachado=(not encendido and not self.sobre_cruz),
                    glifo_pct=0.70)
        if _fa is not None:
            poner_icono(c, xx, yy, _fa)
            return
        # cuerpo del altavoz
        c.create_polygon(xx - self.z(7), yy - self.z(3), xx - self.z(3), yy - self.z(3),
                         xx + self.z(1), yy - self.z(7), xx + self.z(1), yy + self.z(7),
                         xx - self.z(3), yy + self.z(3), xx - self.z(7), yy + self.z(3),
                         fill=col, outline="")
        if encendido:
            # ondas: solo cuando esta activo, para que se vea de un vistazo
            for k, r2 in ((1, self.z(5)), (2, self.z(8))):
                c.create_arc(xx + self.z(1) - r2, yy - r2, xx + self.z(1) + r2, yy + r2,
                             start=-55, extent=110, style=tk.ARC,
                             outline=col, width=max(1, self.z(2)))
        elif not self.sobre_cruz:
            # el MISMO aspa que los otros dos interruptores
            c.create_line(xx - self.z(8), yy + self.z(8), xx + self.z(8), yy - self.z(8),
                          fill="#8FA6B2", width=max(1, self.z(2)))

    # ---------------------------------------------------------- #
    # pie: un solo "compositor" redondeado con todo dentro
    # ---------------------------------------------------------- #
    def _alto_adjunto(self):
        """Lo que crece el pie por el adjunto. 0 si no hay ninguno.

        Cuenta TAMBIEN el adjunto de fichero (adjunto_texto), que antes no
        pintaba nada."""
        return self.z(76) if (self.adjunto or self.adjunto_texto) else 0

    def _recortar_texto(self, texto, fuente, ancho):
        """El nombre del fichero, con puntos suspensivos si no cabe.

        OJO CON EL NOMBRE: `_recortar` (sin mas) ya existe y es OTRA cosa -- la
        que le da a la VENTANA su silueta redondeada con el pico. El 8/09/2026
        este ayudante nacio llamandose igual y la piso: la apertura del chat
        petaba con un TypeError, la ventana se quedaba sin recortar y la
        animacion se veia a tirones. Sin stderr (pythonw) no se veia nada."""
        try:
            if fuente.measure(texto) <= ancho:
                return texto
            while texto and fuente.measure(texto + "\u2026") > ancho:
                texto = texto[:-1]
            return texto + "\u2026"
        except Exception:
            return texto[:28]

    def _mini_adjunto(self, lado):
        """La miniatura recortada a un cuadrado exacto, con las esquinas
        redondeadas, como en cualquier chat.

        Con Pillow (que ya esta para otras cosas) porque Tk solo sabe dividir
        por enteros. Se cachea: _pintar_pie se llama a cada tecla."""
        clave = None
        try:
            clave = (os.path.getmtime(IMAGEN_MINI), lado)
        except OSError:
            pass
        if clave and self._mini_cache and self._mini_cache[0] == clave:
            return self._mini_cache[1]
        foto = None
        if HAY_PIL:
            try:
                im = Image.open(IMAGEN_MINI).convert("RGB")
                an, al = im.size
                esc = max(lado / float(an), lado / float(al))
                im = im.resize((max(1, int(an * esc + 0.5)),
                                max(1, int(al * esc + 0.5))), Image.LANCZOS)
                iz, ar = (im.width - lado) // 2, (im.height - lado) // 2
                im = im.crop((iz, ar, iz + lado, ar + lado))
                S = 3
                mascara = Image.new("L", (lado * S, lado * S), 0)
                ImageDraw.Draw(mascara).rounded_rectangle(
                    [0, 0, lado * S - 1, lado * S - 1],
                    radius=max(1, int(self.z(9) * S)), fill=255)
                base = Image.new("RGB", (lado, lado), _a_rgb(COMPOSITOR))
                base.paste(im, (0, 0), mascara.resize((lado, lado), Image.LANCZOS))
                foto = ImageTk.PhotoImage(base)
            except Exception as e:
                anotar(f"miniatura del adjunto: {type(e).__name__}: {e}")
        if foto is None:
            try:
                bruta = tk.PhotoImage(file=IMAGEN_MINI)
                k = max(1, int(round(bruta.width() / float(lado))))
                foto = bruta.subsample(k, k)
            except Exception:
                return None
        if clave:
            self._mini_cache = (clave, foto)
        return foto

    def _pintar_pie(self):
        c = self.pie
        c.delete("fondo")
        # Con imagen adjunta el pie crece para ensenar la miniatura: asi Pau ve
        # QUE va a mandar antes de darle a enviar.
        extra = self._alto_adjunto()
        # Y crece tambien con lo escrito: cada linea de mas sube el pie y le
        # roba sitio al hilo, sin cambiar el tamano de la ventana.
        crece = (getattr(self.entrada, "lineas", 1) - 1) * self.ALTO_LINEA
        alto = self.H_PIE + extra + crece + self.COLA
        if int(c.cget("height")) != alto:
            c.configure(height=alto)
        c.create_rectangle(0, 0, self.AN, alto, fill=CHAT_BARRA, outline="",
                           tags="fondo")
        c.create_line(0, 0, self.AN, 0, fill=CHAT_LINEA, width=max(1, self.z(1)),
                      tags="fondo")

        if extra:
            # LA TARJETA DEL ADJUNTO (8/09/2026). Pau: "se ve horrible cuando
            # adjuntas algo". Tenia dos fallos de bulto:
            #   - Solo se pintaba con IMAGENES. Arrastrar un .zip o un .txt no
            #     ensenaba NADA: solo un aviso en el campo que se iba enseguida,
            #     asi que parecia que no se habia adjuntado.
            #   - La miniatura se reducia con subsample(), que solo divide por
            #     numeros ENTEROS: una foto de 250 px en un hueco de 100 salia a
            #     125 (se desbordaba) o a 83 (bailando). De ahi el descuadre.
            # Ahora es una tarjeta sola para cualquier fichero, con el mismo
            # reparto que cualquier chat: recuadro a la izquierda (la miniatura
            # recortada en cuadrado, o la extension si no es una imagen), el
            # NOMBRE del fichero, su peso debajo, y la X para quitarlo.
            info = self.adjunto_info or {}
            cx0, cy0 = self.z(18), self.z(10)
            cx1, cy1 = self.AN - self.z(18), extra - self.z(10)
            rect_redondo(c, cx0, cy0, cx1, cy1, self.z(12),
                         fill=COMPOSITOR, outline=CHAT_LINEA,
                         width=max(1, self.z(1)), tags="fondo")
            lado = self.z(44)
            mx, my = cx0 + self.z(8), cy0 + self.z(6)
            foto = self._mini_adjunto(lado) if self.adjunto else None
            if foto is not None:
                self._foto_pie = foto        # hay que conservarla o sale en blanco
                c.create_image(mx, my, anchor="nw", image=foto, tags="fondo")
            else:
                rect_redondo(c, mx, my, mx + lado, my + lado, self.z(9),
                             fill=mezclar(COMPOSITOR, AZUL_FUERTE, 0.22),
                             outline="", tags="fondo")
                etq = (info.get("ext") or "").lstrip(".").upper()[:4]
                if etq:
                    c.create_text(mx + lado / 2.0, my + lado / 2.0, text=etq,
                                  fill=AZUL_CLARO, font=self.f_dato_n, tags="fondo")
                else:
                    # Sin extension no hay nada que escribir: una hoja con la
                    # esquina doblada, que se entiende sola.
                    hx, hy = mx + lado / 2.0, my + lado / 2.0
                    an2, al2 = self.z(13), self.z(16)
                    dob = self.z(5)
                    c.create_polygon(
                        hx - an2, hy - al2, hx + an2 - dob, hy - al2,
                        hx + an2, hy - al2 + dob, hx + an2, hy + al2,
                        hx - an2, hy + al2,
                        fill="", outline=AZUL_CLARO, width=max(1, self.z(2)),
                        joinstyle="round", tags="fondo")
                    c.create_line(hx + an2 - dob, hy - al2,
                                  hx + an2 - dob, hy - al2 + dob,
                                  hx + an2, hy - al2 + dob,
                                  fill=AZUL_CLARO, width=max(1, self.z(2)),
                                  tags="fondo")
            tx = mx + lado + self.z(12)
            libre = (self.AN - self.z(50)) - tx
            c.create_text(tx, my + self.z(13), anchor="w",
                          text=self._recortar_texto(info.get("nombre") or "Adjunto",
                                              self.f_dato_n, libre),
                          fill=BLANCO_HUD, font=self.f_dato_n, tags="fondo")
            # El tipo solo se repite si NO se esta viendo ya en el recuadro:
            # con etiqueta "LOG" a la izquierda, poner "LOG - 2,8 MB" sobraba.
            detalle = info.get("detalle") or ""
            if not detalle:
                tipo = (info.get("ext") or "").lstrip(".").upper()
                partes = ([tipo] if (foto is not None and tipo) else []) + \
                         ([info.get("peso")] if info.get("peso") else [])
                detalle = " \u00b7 ".join(partes) or "listo para enviar"
            c.create_text(tx, my + self.z(31), anchor="w",
                          text=self._recortar_texto(detalle, self.f_dato, libre),
                          fill=GRIS_HORA, font=self.f_dato, tags="fondo")
            # quitar: circulo con su X, y sitio de sobra para acertarle
            qx, qy, b = self.AN - self.z(34), (cy0 + cy1) / 2.0, self.z(4)
            c.create_oval(qx - self.z(10), qy - self.z(10), qx + self.z(10), qy + self.z(10),
                          fill=mezclar(COMPOSITOR, CHAT_BARRA, 0.55), outline="",
                          tags="fondo")
            c.create_line(qx - b, qy - b, qx + b, qy + b, fill=AZUL_CLARO,
                          width=max(2, self.z(2)), capstyle=tk.ROUND, tags="fondo")
            c.create_line(qx - b, qy + b, qx + b, qy - b, fill=AZUL_CLARO,
                          width=max(2, self.z(2)), capstyle=tk.ROUND, tags="fondo")

        # --- el compositor: UNA pastilla con el boton de imagen, el campo y el
        #     de enviar dentro. Es lo que hace que no parezca un formulario.
        y0 = extra + self.z(16)
        y1 = extra + self.H_PIE - self.z(10) + crece   # 8/10/2026: antes -32 (franja de 14 px)
        medio = (y0 + y1) / 2.0
        rect_redondo(c, self.z(20), y0, self.AN - self.z(20), y1, (y1 - y0) / 2.0,
                     fill=COMPOSITOR, outline=CHAT_LINEA, width=max(1, self.z(1)),
                     tags="fondo")
        # ICONOS del compositor, rehechos el 7/09/2026 ("los iconos mejoralos").
        # Trazos rectos y gruesos, nada de poligonos finos: a 14 px un contorno
        # de 1 px se ve sucio y era parte del "difuminado raro" que veia Pau.
        g2 = max(2, self.z(2))
        # --- FOTO: marco con sol y montana ---
        ix = self.z(34)
        _ff = icono("foto", AZUL_CLARO, self.z(24), glifo_pct=0.86)
        if _ff is not None:
            poner_icono(c, ix, medio, _ff, tags="fondo")
        else:
            rect_redondo(c, ix - self.z(9), medio - self.z(7), ix + self.z(9), medio + self.z(7), self.z(3),
                         outline=AZUL_CLARO, width=g2, fill="", tags="fondo")
            c.create_oval(ix - self.z(5), medio - self.z(4), ix - self.z(1), medio,
                          fill=AZUL_CLARO, outline="", tags="fondo")
            c.create_line(ix - self.z(7), medio + self.z(5), ix - self.z(2), medio - self.z(1),
                          ix + self.z(2), medio + self.z(3), ix + self.z(7), medio - self.z(2),
                          fill=AZUL_CLARO, width=g2, joinstyle="round", tags="fondo")
        # --- CAPTURA: mirilla de recortar, cuatro escuadras ---
        _fc = self._icono_captura()
        if _fc is not None:
            poner_icono(c, self.z(66), medio, _fc, tags="fondo")
        else:
            jx, L = self.z(66), self.z(8)
            for sx, sy in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
                c.create_line(jx + sx * L, medio + sy * L, jx + sx * (L - self.z(4)),
                              medio + sy * L, fill=AZUL_CLARO, width=g2, tags="fondo")
                c.create_line(jx + sx * L, medio + sy * L, jx + sx * L,
                              medio + sy * (L - self.z(4)), fill=AZUL_CLARO, width=g2,
                              tags="fondo")
            c.create_oval(jx - self.z(2), medio - self.z(2), jx + self.z(2), medio + self.z(2),
                          fill=AZUL_CLARO, outline="", tags="fondo")
        # boton de enviar. 5/09/2026 - Pau: "la parte de abajo no sale bien".
        # Estaba en AN-42 con radio 16, o sea el borde del circulo caia a 6 px
        # del canto de la pastilla y visualmente se montaba en ella; ademas era
        # bastante mayor que el microfono y se comia la barra. Se mete adentro y
        # se iguala el tamano de los dos botones.
        bx = self.AN - self.z(48)
        _fe = self._icono_enviar()
        if _fe is not None:
            poner_icono(c, bx, medio, _fe, tags="fondo")
        else:
            if self.pensando:
                # MIENTRAS PIENSA es un STOP, no un enviar: un cuadrado en ambar.
                # (7/09/2026, Pau: "quiero poder pararlo").
                c.create_oval(bx - self.z(14), medio - self.z(14), bx + self.z(14), medio + self.z(14),
                              fill="#4A2A12", outline=AMBAR_STOP,
                              width=max(1, self.z(1)), tags="fondo")
                c.create_rectangle(bx - self.z(5), medio - self.z(5), bx + self.z(5), medio + self.z(5),
                                   fill=AMBAR_STOP, outline="", tags="fondo")
            else:
                c.create_oval(bx - self.z(14), medio - self.z(14), bx + self.z(14), medio + self.z(14),
                              fill=mezclar(AZUL_MEDIO, AZUL_FUERTE, 0.35),
                              outline=AZUL_FUERTE, width=max(1, self.z(1)), tags="fondo")
                c.create_polygon(bx - self.z(4), medio - self.z(6), bx + self.z(6), medio,
                                 bx - self.z(4), medio + self.z(6), fill=BLANCO_HUD, outline="",
                                 tags="fondo")
        # el campo, dentro de la pastilla, dejando sitio al micro y al enviar
        self._micro_centro = (bx - self.z(34), medio)
        c.coords(self._id_entrada, self.z(86), medio)
        c.itemconfigure(self._id_entrada,
                        width=max(self.z(50), self.AN - self.z(86) - self.z(96)),
                        height=self.z(26) + crece)
        # El ancho del cuadro lo fija ESTA linea, y de el depende cuantas lineas
        # ocupa lo escrito. Al montar la ventana nace con 10 px de ancho, asi
        # que el texto guia "cabia" en seis lineas y el pie salia gigante: se
        # recuenta cuando Tk ya ha aplicado la anchura buena.
        c.after_idle(self.entrada._ajustar)
        # EL ASA DE TAMANO (29/09/2026), solo en grande: tres rayitas en la
        # esquina de abajo a la derecha. La ventana no tiene marco de Windows
        # (overrideredirect), asi que el tirador hay que dibujarlo y atenderlo a
        # mano; es lo que hace que "recordar el ultimo tamano" signifique algo.
        if self.grande:
            gx3, gy3 = self.AN - self.z(7), alto - self.z(7)
            for k in range(3):
                o = self.z(4) + k * self.z(4)
                c.create_line(gx3 - o, gy3, gx3, gy3 - o,
                              fill=atenuar(AZUL_MEDIO, 0.85),
                              width=max(1, self.z(1)), capstyle=tk.ROUND,
                              tags="fondo")
            self.zona_asa = (self.AN - self.z(24), alto - self.z(24), self.AN, alto)
        else:
            self.zona_asa = None
        # ayuda, debajo y en tono secundario
        # (la linea de ayuda "Intro enviar - Ctrl+V..." se quito el 7/09 a
        #  peticion de Pau: "el texto de intro enviar y todo eso cargatelo")
        c.tag_lower("fondo")
        self._pintar_micro()

    def _icono_captura(self):
        """Las cuatro escuadras de la captura, suavizadas (8/10/2026)."""
        L = self.z(22)
        a = self.z(8) / float(L)
        b = self.z(4) / float(L)
        tr = []
        for sx, sy in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
            ex, ey = 0.5 + sx * a, 0.5 + sy * a
            tr.append([(ex - sx * b, ey), (ex, ey), (ex, ey - sy * b)])
        return icono_trazos("captura", L, AZUL_CLARO, trazos=tr,
                            grosor=max(2, self.z(2)) / float(L),
                            puntos=[(0.5, 0.5, self.z(2) / float(L))])

    def _icono_enviar(self):
        """El boton redondo de enviar (o el STOP mientras piensa), suavizado.
        Mismos colores y medidas que los ovalos de antes."""
        L = 2 * self.z(14) + 2
        k = 1.0 / L
        if self.pensando:
            m = self.z(5) * k
            return icono_trazos("parar", L, AMBAR_STOP,
                                poligonos=[[(0.5 - m, 0.5 - m), (0.5 + m, 0.5 - m),
                                            (0.5 + m, 0.5 + m), (0.5 - m, 0.5 + m)]],
                                circulo="#4A2A12", borde=AMBAR_STOP,
                                grosor_borde=max(1, self.z(1)))
        return icono_trazos("enviar", L, BLANCO_HUD,
                            poligonos=[[(0.5 - self.z(4) * k, 0.5 - self.z(6) * k),
                                        (0.5 + self.z(6) * k, 0.5),
                                        (0.5 - self.z(4) * k, 0.5 + self.z(6) * k)]],
                            circulo=mezclar(AZUL_MEDIO, AZUL_FUERTE, 0.35),
                            borde=AZUL_FUERTE, grosor_borde=max(1, self.z(1)))

    def _pintar_micro(self):
        """El boton del microfono, al lado del campo. Es la via PRINCIPAL de Pau
        para encadenar frases desde que la conversacion continua esta apagada:
        pulsa la bolita, se abre el chat, pulsa aqui y habla. Al pulsarlo solo
        deja despertar.json; NADA en esta ventana enciende la escucha por su
        cuenta. Se repinta aparte porque late mientras escucha."""
        c = self.pie
        c.delete("micro")
        if not hasattr(self, "_micro_centro"):
            return
        mx, my = self._micro_centro
        estado = getattr(self.hud, "estado_actual", "dormido")
        activo = estado == "escuchando" or time.time() < self.micro_hasta
        ac = PERFILES.get(estado, PERFIL_BASE)["acento"] if activo else AZUL_MEDIO
        if activo:
            r = self.z(15) + self.z(5) * (0.5 + 0.5 * math.sin(self.fase * 4.0))
            c.create_oval(mx - r, my - r, mx + r, my + r,
                          outline=atenuar(ac, 0.5), width=max(1, self.z(1)),
                          tags="micro")
        _fm = icono("micro", ac, 2 * self.z(15) + 2,
                    circulo=mezclar(COMPOSITOR, ac, 0.22 if activo else 0.0),
                    borde=ac, grosor_borde=max(1, self.z(1)), glifo_pct=0.50)
        if _fm is not None:
            poner_icono(c, mx, my, _fm, tags="micro")
            return
        c.create_oval(mx - self.z(15), my - self.z(15), mx + self.z(15), my + self.z(15),
                      outline=ac, width=max(1, self.z(1)),
                      fill=mezclar(COMPOSITOR, ac, 0.22 if activo else 0.0),
                      tags="micro")
        cap = max(2, self.z(3))
        rect_redondo(c, mx - cap, my - self.z(7), mx + cap, my + self.z(1), cap,
                     fill=ac, outline="", tags="micro")
        c.create_arc(mx - self.z(6), my - self.z(5), mx + self.z(6), my + self.z(5), start=200,
                     extent=140, style=tk.ARC, outline=ac, width=max(1, self.z(2)),
                     tags="micro")
        c.create_line(mx, my + self.z(5), mx, my + self.z(8), fill=ac,
                      width=max(1, self.z(2)), tags="micro")
        c.create_line(mx - self.z(4), my + self.z(8), mx + self.z(4), my + self.z(8), fill=ac,
                      width=max(1, self.z(2)), tags="micro")

    # ---------------------------------------------------------- #
    # arrastrar y soltar ficheros encima del chat
    # ---------------------------------------------------------- #
    def _enganchar_soltar(self, reintento=False):
        """Deja el chat listo para recibir ficheros del Explorador.

        Todo el trabajo esta arriba, en enganchar_soltar(). Aqui solo queda
        constancia de si ha salido bien: si no, quedan el boton de adjuntar y
        Ctrl+V, que es exactamente lo que habia antes de que esto existiera.

        Se pasa DOS veces a proposito. Tk tiene dos ventanas por cada chat: la
        interior (winfo_id) y el marco que ve Windows, y el marco no existe
        hasta que Tk pinta la ventana. Enganchando solo en el momento de
        crearla se cogia la interior y nada mas -- medido el 8/09/2026 en el PC
        de Pau: enganche en 0x30590 mientras el marco era 0xA06EC. El segundo
        paso, ya pintada, recoge el marco. enganchar_soltar() no repite los que
        ya tiene."""
        try:
            self.v.update_idletasks()
            self.hay_soltar = enganchar_soltar(self.v, self._soltados)
        except Exception as e:
            self.hay_soltar = False
            anotar(f"arrastrar y soltar no disponible: {type(e).__name__}: {e}")
        if not reintento:
            try:
                self.v.after(300, lambda: self.vivo and self._enganchar_soltar(True))
            except Exception:
                pass

    def _soltados(self, ficheros):
        """Recoge las rutas y NO HACE NADA MAS. Ojo con tocar aqui.

        Esto se ejecuta dentro del procedimiento de ventana, que Windows llama
        mientras el arrastre esta en marcha: en la pila hay un bucle modal del
        Explorador y, por debajo, el bucle de Tk a medias. **Desde aqui no se
        puede llamar a Tk, ni siquiera a `after()`**, que parece inofensivo:
        Tcl detecta la reentrada, llama a Tcl_Panic y eso es un `abort()` de la
        biblioteca de C. Se lo lleva el proceso entero, sin traceback ninguno,
        y en el visor de eventos sale como `0xc0000409` en ucrtbase.dll. Medido
        el 8/09/2026 en el portatil (14:31:00) arrastrando un .jpg: el log tenia
        la ruta bien leida y la linea siguiente ya no llego nunca.

        Asi que las rutas se dejan en una lista de Python normal y corriente
        (`self.soltados`) y es _latir(), que ya corre cada 16-100 ms EN EL BUCLE
        DE TK, quien las recoge. Anotar en el log si vale: es E/S de fichero,
        no toca Tcl."""
        anotar(f"SOLTAR: llega el evento con {len(ficheros or [])} elemento(s)")
        try:
            rutas = []
            for f in (ficheros or []):
                if isinstance(f, bytes):
                    # DragQueryFileW ya las da en Unicode; esto es por si algun
                    # dia entran por otro sitio.
                    for cod in ("utf-8", "mbcs", "latin-1"):
                        try:
                            rutas.append(f.decode(cod)); break
                        except Exception:
                            continue
                    else:
                        rutas.append(f.decode("utf-8", "replace"))
                else:
                    rutas.append(str(f))
        except Exception as e:
            anotar(f"SOLTAR: no he podido leer las rutas: {type(e).__name__}: {e}")
            return
        anotar(f"SOLTAR: rutas -> {rutas[:3]}")
        if not rutas:
            anotar("SOLTAR: la lista de rutas ha llegado vacia")
            return
        self.soltados.append(rutas[0])

    # Lo que el modelo puede LEER tal cual: se manda el contenido.
    EXT_TEXTO = {".txt", ".md", ".csv", ".json", ".xml", ".yaml", ".yml", ".log",
                 ".py", ".js", ".ts", ".html", ".css", ".sh", ".bat", ".ps1",
                 ".ini", ".conf", ".sql", ".java", ".kt", ".c", ".cpp", ".h"}
    EXT_IMAGEN = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".tif", ".tiff"}
    TOPE_TEXTO = 60000          # ~15k tokens: mas no cabe comodo en el prompt

    def _soltado(self, ruta):
        """Pau, 5/09/2026: "le he de poder arrastrar el archivo que quiera".

        Antes solo valian imagenes. Ahora, segun lo que sea:
          - imagen  -> como hasta ahora, a /ver (modelo con vision)
          - texto   -> se lee y se manda el contenido en el mensaje
          - lo demas-> se le da la RUTA y Jarvis la abre el mismo con sus
                       herramientas del PC (pc-ctl.sh), que para eso las tiene.
        """
        anotar(f"SOLTAR: procesando {ruta!r}")
        if not self.vivo:
            anotar("SOLTAR: la ventana ya no esta viva")
            return
        if not os.path.exists(ruta):
            anotar(f"SOLTAR: la ruta NO existe: {ruta!r}")
            self._avisar("No encuentro ese fichero")
            return
        ext = os.path.splitext(ruta)[1].lower()
        nombre = os.path.basename(ruta)
        anotar(f"SOLTAR: {nombre} (ext {ext or 'sin extension'})")
        self._quitar_adjunto(repintar=False)     # solo se lleva uno cada vez
        if ext in self.EXT_IMAGEN:
            self._avisar("Preparando " + nombre + "…")
            threading.Thread(target=self._adjuntar_en_hilo, args=(ruta,),
                             daemon=True).start()
            return
        if ext in self.EXT_TEXTO:
            try:
                with open(ruta, "r", encoding="utf-8", errors="replace") as f:
                    cuerpo = f.read(self.TOPE_TEXTO + 1)
            except Exception as e:
                self._avisar("No he podido leer " + nombre)
                anotar(f"soltado texto: {type(e).__name__}: {e}")
                return
            recortado = len(cuerpo) > self.TOPE_TEXTO
            cuerpo = cuerpo[:self.TOPE_TEXTO]
            self.adjunto_texto = (
                f"[Fichero adjunto: {nombre}"
                + (" (recortado)" if recortado else "") + "]\n" + cuerpo)
            self._anotar_adjunto(ruta)
            self._pintar_pie()
            self._poner_pista()
            return
        # Ni imagen ni texto: se le pasa la ruta y que lo abra el.
        try:
            tam = os.path.getsize(ruta)
        except OSError:
            tam = 0
        self.adjunto_texto = (
            f"[Pau ha soltado un fichero en el chat: {ruta} "
            f"({tam} bytes). Esta en SU equipo ({self.cfg.get('nombre_equipo', 'PC')}), "
            f"no en el servidor: usa {self.cfg.get('ctl_servidor', 'bin/pc-ctl.sh')} "
            f"para leerlo o abrirlo si hace falta.]")  # DESPLIEGUE-UNICO 8/10/2026
        self._anotar_adjunto(ruta)
        self._pintar_pie()
        self._poner_pista()

    # ---------------------------------------------------------- #
    # imagenes: pegar con Ctrl+V o elegir fichero
    # ---------------------------------------------------------- #
    def _pegar(self, _e=None):
        """Ctrl+V. Si en el portapapeles hay una IMAGEN se adjunta; si hay
        texto, se deja que Tk lo pegue como siempre."""
        try:
            self.v.clipboard_get()      # si esto no falla, es texto
            return None                 # None = Tk sigue con su pegado normal
        except tk.TclError:
            pass
        self._avisar("Leyendo el portapapeles…")
        threading.Thread(target=self._adjuntar_en_hilo, args=("",), daemon=True).start()
        return "break"

    def _capturar_pantalla(self):
        """Foto de la pantalla y derecha a Jarvis. El chat se ESCONDE 220 ms
        antes: si no, lo primero que veria Jarvis en la captura seria el propio
        chat tapando lo que Pau le queria ensenar."""
        self._avisar("Capturando la pantalla…")
        try:
            self.v.withdraw()
        except tk.TclError:
            return
        self.v.after(220, lambda: threading.Thread(
            target=self._captura_en_hilo, daemon=True).start())

    def _captura_en_hilo(self):
        medida = capturar_imagen(pantalla=True)
        try:
            self.v.after(0, self._captura_lista, medida)
        except Exception:
            pass

    def _captura_lista(self, medida):
        if not self.vivo:
            return
        try:
            self.v.deiconify()
            self.v.attributes("-topmost", True)
            self._recortar()          # al reaparecer, Windows puede perder la silueta
        except tk.TclError:
            return
        self._enfocar()
        self._adjuntada(medida)

    def _elegir_imagen(self):
        from tkinter import filedialog
        ruta = filedialog.askopenfilename(
            parent=self.v, title="Elija una imagen para Jarvis",
            filetypes=[("Imágenes", "*.png *.jpg *.jpeg *.bmp *.gif *.webp"),
                       ("Todos", "*.*")])
        if not ruta:
            return
        self._avisar("Preparando la imagen…")
        threading.Thread(target=self._adjuntar_en_hilo, args=(ruta,),
                         daemon=True).start()

    def _avisar(self, texto):
        """Avisos cortos DENTRO del campo, con el mismo truco que el texto guia:
        dibujarlos sobre el lienzo no valdria, el campo es un widget de verdad y
        los taparia."""
        try:
            if self._con_pista or not self.entrada.get():
                self.entrada.delete(0, "end")
                self._con_pista = True
                self._pista_puesta = texto
                self.entrada.insert(0, texto)
                self.entrada.config(fg=GRIS_HORA)
        except tk.TclError:
            pass

    def _adjuntar_en_hilo(self, origen):
        medida = capturar_imagen(origen)
        try:
            self.v.after(0, self._adjuntada, medida, origen)
        except Exception:
            pass

    def _quitar_adjunto(self, repintar=True):
        """La X de la tarjeta: se va TODO lo adjunto (imagen o fichero).

        Tambien se llama al adjuntar algo nuevo: solo se lleva UNO cada vez, y
        si no se limpiaba lo de antes pasaba esto (visto el 8/09/2026 al
        probarlo): sueltas un .txt despues de una imagen y la tarjeta ensena el
        nombre del .txt con la MINIATURA de la imagen anterior."""
        self.adjunto = None
        self.adjunto_texto = None
        self.adjunto_info = None
        self._mini_cache = None
        if repintar:
            self._pintar_pie()

    def _anotar_adjunto(self, ruta, detalle="", nombre=""):
        """Lo que se ensena en la tarjeta del pie."""
        ext = os.path.splitext(ruta or nombre)[1].lower()
        peso = ""
        if ruta:
            try:
                peso = tam_legible(os.path.getsize(ruta))
            except OSError:
                peso = ""
        self.adjunto_info = {
            "nombre": nombre or (os.path.basename(ruta) if ruta else "Adjunto"),
            "detalle": detalle,     # si se deja vacio, se compone al pintar
            "peso": peso,
            "ext": ext,
        }

    def _adjuntada(self, medida, origen=""):
        if not self.vivo:
            return
        if not medida:
            self._avisar("No he podido leer esa imagen.")
            return
        self._quitar_adjunto(repintar=False)
        self.adjunto = medida
        an, al = (medida if isinstance(medida, (tuple, list)) and len(medida) == 2
                  else (0, 0))
        if origen:
            # Nada de ensenar "220x106": eso es lo que mide la MINIATURA que se
            # genera para el chat, no la imagen de Pau. Enganaba.
            self._anotar_adjunto(origen)
        else:
            self._anotar_adjunto("", nombre="Imagen",
                                 detalle=(f"{an}\u00d7{al}" if an and al else "imagen"))
        try:
            self.entrada.delete(0, "end")
            self._con_pista = False
            self._poner_pista()
            self._pintar_pie()
            self.entrada.focus_force()
        except tk.TclError:
            pass

    # ---------------------------------------------------------- #
    # escuchar una respuesta
    # ---------------------------------------------------------- #
    def hablar(self, texto):
        """Boton del altavoz de cada respuesta: se la pide al puente (/tts) y la
        suena. En un hilo: el puente tarda medio segundo y la ventana no puede
        quedarse tiesa por eso."""
        if not texto:
            return
        threading.Thread(target=self._hablar_en_hilo, args=(texto[:1200],),
                         daemon=True).start()

    def _hablar_en_hilo(self, texto):
        try:
            url = (self.cfg.get("url") or "http://127.0.0.1:18830").rstrip("/")
            cuerpo = json.dumps({"text": texto}).encode()
            req = urllib.request.Request(url + "/tts", data=cuerpo, headers={
                "X-Jarvis-Token": self.cfg.get("token", ""),
                "Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=60) as r:
                datos = r.read()
            if not datos:
                return
            with open(VOZ_WAV, "wb") as f:
                f.write(datos)
            reproducir(VOZ_WAV)
        except Exception as ex:
            anotar(f"chat/tts: {type(ex).__name__}: {ex}")

    def _boton_voz(self, c, x, y, texto):
        """Altavocito pulsable debajo de cada respuesta de Jarvis, al lado de la
        hora. Discreto: es una utilidad, no el protagonista."""
        _fb = icono("altavoz", AZUL_MEDIO, self.z(18), glifo_pct=0.80)
        if _fb is not None:
            piezas = [c.create_oval(x - self.z(9), y - self.z(9), x + self.z(9),
                                    y + self.z(9), outline="", fill=CHAT_FONDO),
                      poner_icono(c, x, y, _fb)]
            for it in piezas:
                c.tag_bind(it, "<Button-1>", lambda _e, t=texto: self.hablar(t))
            return
        piezas = [c.create_oval(x - self.z(9), y - self.z(9), x + self.z(9), y + self.z(9),
                                outline="", fill=CHAT_FONDO),
                  c.create_polygon(x - self.z(4), y - self.z(2), x - self.z(1), y - self.z(2),
                                   x + self.z(1), y - self.z(4), x + self.z(1), y + self.z(4),
                                   x - self.z(1), y + self.z(2), x - self.z(4), y + self.z(2),
                                   fill=AZUL_MEDIO, outline=""),
                  c.create_arc(x - self.z(1), y - self.z(5), x + self.z(6), y + self.z(5),
                               start=-52, extent=104, style=tk.ARC,
                               outline=AZUL_MEDIO, width=max(1, self.z(1)))]
        for it in piezas:
            c.tag_bind(it, "<Button-1>", lambda _e, t=texto: self.hablar(t))

    def _boton_copiar(self, c, x, y, texto):
        """Dos hojas superpuestas: copia la respuesta al portapapeles.

        7/09/2026 - Pau: "he de poder copiar lo que me envia". El hilo se pinta
        en un lienzo, asi que no hay texto que seleccionar con el raton por
        mucho que se arrastre: hace falta un boton que lo copie."""
        d = self.z(4)
        _fb = icono("copiar", AZUL_MEDIO, self.z(18), glifo_pct=0.80)
        if _fb is not None:
            piezas = [c.create_oval(x - self.z(9), y - self.z(9), x + self.z(9),
                                    y + self.z(9), outline="", fill=CHAT_FONDO),
                      poner_icono(c, x, y, _fb)]
            for it in piezas:
                c.tag_bind(it, "<Button-1>", lambda _e, t=texto: self.copiar(t))
            return
        piezas = [c.create_oval(x - self.z(9), y - self.z(9), x + self.z(9), y + self.z(9),
                                outline="", fill=CHAT_FONDO),
                  c.create_rectangle(x - self.z(5), y - self.z(6), x + self.z(2), y + self.z(3),
                                     outline=AZUL_MEDIO, width=max(1, self.z(1)),
                                     fill=""),
                  c.create_rectangle(x - self.z(2) + d - self.z(3), y - self.z(3),
                                     x + self.z(5), y + self.z(6),
                                     outline=AZUL_MEDIO, width=max(1, self.z(1)),
                                     fill=CHAT_FONDO)]
        for it in piezas:
            c.tag_bind(it, "<Button-1>", lambda _e, t=texto: self.copiar(t))

    def copiar(self, texto):
        """Al portapapeles de Windows, y se avisa: si no, no se sabe si ha ido."""
        texto = sin_etiqueta_equipo(texto or "").strip()
        if not texto:
            return
        if copiar_al_portapapeles(texto):
            self._avisar("Copiado al portapapeles")
            return
        try:                              # respaldo, por si acaso
            self.v.clipboard_clear()
            self.v.clipboard_append(texto)
            self.v.update_idletasks()
            self._avisar("Copiado al portapapeles")
        except Exception as e:
            anotar(f"copiar: {type(e).__name__}: {e}")
            self._avisar("No he podido copiarlo")

    # ---------------------------------------------------------- #
    # los documentos que manda JARVIS (10/09/2026)
    # ---------------------------------------------------------- #
    def _ficha_adjunto(self, ruta):
        """Nombre y peso del fichero, preguntandoselo al hub. Devuelve None
        mientras no ha vuelto: la tarjeta se pinta igual y se completa sola."""
        fichas = self.__dict__.setdefault("_fichas_adj", {})
        ficha = fichas.get(ruta)
        # Si fallo, se reintenta al minuto: si el hub estaba reiniciandose, la
        # tarjeta no puede quedarse diciendo "no disponible" el resto del dia.
        caducada = (isinstance(ficha, dict) and ficha.get("error")
                    and time.time() - ficha.get("_t", 0) > 60)
        if ruta not in fichas or caducada:
            fichas[ruta] = None          # marcada como pedida: no se pide dos veces
            threading.Thread(target=self._pedir_ficha, args=(ruta,),
                             daemon=True).start()
        return fichas[ruta]

    def _pedir_ficha(self, ruta):
        from urllib.parse import quote
        ficha = {"error": "sin respuesta"}
        try:
            req = urllib.request.Request(
                self._url_hub() + "/media?info=1&ruta=" + quote(ruta),
                headers={"Authorization": "Bearer " + (self.cfg.get("token") or "")})
            with urllib.request.urlopen(req, timeout=8) as r:
                ficha = json.load(r)
        except urllib.error.HTTPError as e:
            try:
                ficha = json.load(e)
            except Exception:
                ficha = {"error": f"HTTP {e.code}"}
        except Exception as e:
            ficha = {"error": type(e).__name__}
            anotar(f"ficha adjunto {ruta}: {type(e).__name__}: {e}")
        ficha["_t"] = time.time()
        self.__dict__.setdefault("_fichas_adj", {})[ruta] = ficha
        try:                       # repintar para que salga el peso, sin saltar
            self.v.after(0, lambda: self.vivo and self._pintar_hilo(al_final=False))
        except Exception:
            pass

    def _tarjeta_adjunto(self, c, x, y, ancho_t, ruta):
        """Tarjeta pulsable de un documento que manda Jarvis. Devuelve la y de
        debajo. El mismo reparto que la tarjeta del pie -recuadro con la
        extension, nombre, y el peso debajo- para que se vea que es lo mismo:
        uno lo que envia Pau, otro lo que le llega."""
        ficha = self._ficha_adjunto(ruta) or {}
        nombre = ficha.get("nombre") or os.path.basename(ruta.rstrip("/")) or "Documento"
        ext = os.path.splitext(nombre)[1].lower()
        alto = self.z(56)
        piezas = [rect_redondo(c, x, y, x + ancho_t, y + alto, self.z(14),
                               fill=mezclar(BURB_JARVIS, AZUL_FUERTE, 0.06),
                               outline=BURB_JARVIS_B, width=max(1, self.z(1)))]
        lado = self.z(34)
        mx, my = x + self.z(11), y + (alto - lado) / 2.0
        piezas.append(rect_redondo(c, mx, my, mx + lado, my + lado, self.z(8),
                                   fill=mezclar(BURB_JARVIS, AZUL_FUERTE, 0.22),
                                   outline=""))
        piezas.append(c.create_text(mx + lado / 2.0, my + lado / 2.0,
                                    text=(ext.lstrip(".").upper()[:4] or "DOC"),
                                    fill=AZUL_CLARO, font=self.f_dato_n))
        tx = mx + lado + self.z(11)
        libre = ancho_t - (tx - x) - self.z(16)
        piezas.append(c.create_text(tx, y + self.z(19), anchor="w",
                                    text=self._recortar_texto(nombre, self.f_dato_n, libre),
                                    fill=BLANCO_HUD, font=self.f_dato_n))
        if ficha.get("error"):
            # Que NO se quede la tarjeta prometiendo un fichero que no esta:
            # si el hub no lo tiene, se dice y se acabo.
            detalle = {"no existe": "ya no está en el servidor",
                       "fuera de sitio": "fuera de las carpetas de casa",
                       "ruta reservada": "no se puede servir",
                       "tipo no servible": "tipo de fichero no permitido",
                       }.get(ficha["error"], f"no disponible ({ficha['error']})")
        else:
            peso = tam_legible(ficha["tam"]) if ficha.get("tam") is not None else "…"
            detalle = f"{peso} · pulse para abrirlo"
        piezas.append(c.create_text(tx, y + self.z(36), anchor="w",
                                    text=self._recortar_texto(detalle, self.f_dato, libre),
                                    fill=GRIS_HORA, font=self.f_dato))
        if not ficha.get("error"):
            for it in piezas:
                c.tag_bind(it, "<Button-1>", lambda _e, r=ruta: self._abrir_adjunto(r))
                c.tag_bind(it, "<Enter>", lambda _e: c.configure(cursor="hand2"))
                c.tag_bind(it, "<Leave>", lambda _e: c.configure(cursor=""))
        return y + alto + self.z(6)

    def _abrir_adjunto(self, ruta):
        self._avisar("Bajando el documento…")
        threading.Thread(target=self._bajar_adjunto, args=(ruta,), daemon=True).start()

    def _bajar_adjunto(self, ruta):
        """Se baja del hub y se abre con el programa de siempre. El fichero vive
        en el SERVIDOR: aqui no hay nada que abrir hasta que se copia."""
        from urllib.parse import quote
        ficha = self.__dict__.get("_fichas_adj", {}).get(ruta) or {}
        nombre = ficha.get("nombre") or os.path.basename(ruta.rstrip("/")) or "documento"
        nombre = re.sub(r'[<>:"/\\|?*]', "_", nombre)[:120]
        carpeta = carpeta_descargas()
        destino = os.path.join(carpeta, nombre)
        try:
            # Si ya se bajo antes y pesa lo mismo, no se vuelve a bajar.
            if not (os.path.exists(destino) and ficha.get("tam")
                    and os.path.getsize(destino) == ficha["tam"]):
                req = urllib.request.Request(
                    self._url_hub() + "/media?ruta=" + quote(ruta),
                    headers={"Authorization": "Bearer " + (self.cfg.get("token") or "")})
                with urllib.request.urlopen(req, timeout=120) as r:
                    datos = r.read()
                tmp = destino + ".parcial"
                with open(tmp, "wb") as f:
                    f.write(datos)
                os.replace(tmp, destino)
                anotar(f"adjunto bajado: {destino} ({len(datos)} B)")
            os.startfile(destino)
            self.v.after(0, self._avisar, f"Abierto · guardado en {os.path.basename(carpeta)}")
        except Exception as e:
            anotar(f"bajar adjunto {ruta}: {type(e).__name__}: {e}")
            self.v.after(0, self._avisar, "No he podido abrir el documento")

    # ---------------------------------------------------------- #
    # el hilo de burbujas
    # ---------------------------------------------------------- #
    def _foto_burbuja(self, ruta, maxw):
        """La imagen de un mensaje, reducida a lo ANCHO QUE HAY, ni un pixel mas.

        Antes se hacia con `subsample()`, que solo divide por numeros ENTEROS:
        una miniatura de 220 px en un hueco de 180 salia a 110 -la mitad de lo
        que cabia- y al agrandar el chat pegaba saltos de tamano en vez de
        acompanarlo. Es el mismo fallo que tenia la tarjeta del adjunto el
        8/09/2026 ("se ve horrible cuando adjuntas algo"). Con Pillow se reduce a
        la medida exacta; aqui LANCZOS SI es lo que toca, porque una fotografia
        no tiene cantos rectos que respetar (lo que no vale es para las esquinas
        redondeadas, ver rect_redondo). Solo se REDUCE: estirar una miniatura de
        220 px para llenar una burbuja ancha la dejaria borrosa."""
        clave = None
        try:
            clave = (ruta, os.path.getmtime(ruta), int(maxw))
        except OSError:
            return None
        cache = self.__dict__.setdefault("_cache_fotos", {})
        if clave in cache:
            return cache[clave]
        foto = None
        if HAY_PIL:
            try:
                im = Image.open(ruta).convert("RGB")
                if im.width > maxw:
                    al = max(1, int(round(im.height * maxw / float(im.width))))
                    im = im.resize((int(maxw), al), Image.LANCZOS)
                foto = ImageTk.PhotoImage(im)
            except Exception as e:
                anotar(f"imagen de la burbuja: {type(e).__name__}: {e}")
        if foto is None:
            try:
                bruta = tk.PhotoImage(file=ruta)
                k = 1
                while bruta.width() // k > maxw:
                    k += 1
                foto = bruta.subsample(k, k) if k > 1 else bruta
            except Exception:
                return None
        if len(cache) > 24:
            cache.clear()
        cache[clave] = foto
        return foto

    def _texto_burbuja(self, lineas, color, fondo, tw, th):
        """Un tk.Text de solo lectura con el texto de una burbuja.

        Se REUTILIZAN entre repintados (van en cache por texto y color): crear
        treinta widgets cada vez que se refresca el hilo -y mientras Jarvis
        piensa se refresca varias veces por segundo- se nota en seguida.
        `state=disabled` deja seleccionar y copiar, pero no escribir."""
        # BURBUJAS VACIAS (8/10/2026). Pau: "a veces no sale el mensaje". Dos
        # mensajes IGUALES (el aviso "Se ha caido navegador" llega repetido)
        # daban la MISMA clave, asi que compartian el mismo tk.Text; y un
        # widget solo puede estar en un sitio del lienzo: la ultima burbuja se
        # lo quedaba y las anteriores salian vacias (solo el filete y la hora).
        # Ahora cada aparicion en el mismo repintado lleva su propio cuadro.
        base = ("\n".join(lineas), color, fondo, tw, th)
        clave, n = base + (0,), 0
        while clave in self._texto_usado:
            n += 1
            clave = base + (n,)
        w = self._cache_texto.get(clave)
        if w is not None and w.winfo_exists():
            self._texto_usado.add(clave)
            return w
        # HIJO DEL LIENZO, no de la ventana: un widget embebido solo se recorta
        # al canvas si cuelga de el. Colgandolo de la ventana, el primer mensaje
        # se pintaba POR ENCIMA de la cabecera al desplazar el hilo.
        w = tk.Text(self.hilo, bg=fondo, fg=color, font=self.f_msg, bd=0,
                    highlightthickness=0, padx=0, pady=0, wrap="none",
                    relief="flat", cursor="xterm", spacing1=0, spacing3=0,
                    selectbackground=AZUL_MEDIO, selectforeground=BLANCO_HUD,
                    insertwidth=0, exportselection=True)
        texto = "\n".join(lineas)
        if hay_emoji(texto):
            # EMOJIS EN COLOR (8/10/2026): cada emoji va como imagen, del ancho
            # que Tk mide para ese caracter (las lineas ya estan partidas con
            # esa medida) y del alto de la linea.
            alto_l = self.f_msg.metrics("linespace")
            fotos = []
            for es, trozo in partes_con_emoji(texto):
                foto = emoji_img(trozo, self.f_msg.measure(trozo), alto_l,
                                 fondo) if es else None
                if foto is None:
                    w.insert("end", trozo)
                else:
                    fotos.append(foto)
                    w.image_create("end", image=foto, align="center")
            w._fotos = fotos            # que Tk no las pierda
        else:
            w.insert("1.0", texto)
        w.configure(state="disabled")
        # la rueda sigue moviendo el hilo aunque el puntero este sobre el texto
        w.bind("<MouseWheel>", self._rueda)
        # Ctrl+C: el de serie de Tk usa su portapapeles, que en Windows no deja
        # el texto puesto de verdad (ver copiar_al_portapapeles).
        for ev in ("<Control-c>", "<Control-C>", "<<Copy>>"):
            w.bind(ev, self._copiar_seleccion)
        w.bind("<Button-3>", self._copiar_seleccion)
        self._cache_texto[clave] = w
        self._texto_usado.add(clave)
        return w

    def _copiar_seleccion(self, _e=None):
        """Copia lo que este marcado; si no hay nada marcado, no hace nada."""
        try:
            sel = self.v.selection_get()
        except tk.TclError:
            sel = ""
        if sel.strip():
            self.copiar(sel)
        return "break"

    def _pintar_hilo(self, al_final=True):
        c = self.hilo
        # 8/10/2026: si ya estaba abajo del todo, se queda abajo (las fichas de
        # los adjuntos repintan sin saltar y dejaban el hilo a media altura).
        if not al_final:
            try:
                al_final = c.yview()[1] >= 0.995
            except Exception:
                pass
        c.delete("all")
        self._fotos = []
        # los cuadros de texto de las burbujas: se marcan los que se usan en
        # este repintado y al final se tiran los que ya no aparecen
        if not hasattr(self, "_cache_texto"):
            self._cache_texto = {}
        self._texto_usado = set()
        ancho = self.AN - self.z(8)
        M = self.z(20)                      # margen lateral
        maxw = int((ancho - 2 * M) * 0.80)
        if self.grande:
            # Una burbuja de 900 px de ancho es una linea de 140 caracteres y no
            # se lee: el ojo pierde el renglon. Se topa a una medida de lectura
            # (unos 80 caracteres) aunque la ventana sea mucho mas ancha.
            maxw = min(maxw, self.f_msg.measure("0") * 80)
        padx, pady = self.z(14), self.z(11)
        y = self.z(18)

        lista = list(self.mensajes) + [{"role": "user", "text": p.get("text", ""),
                                        "ts": ""} for p in self.pendientes]
        if not lista:
            c.create_text(ancho / 2, self.z(80), text="Dígame, Señor.",
                          fill=AZUL_CLARO, font=self.f_tit)
            c.create_text(ancho / 2, self.z(106),
                          text="Escriba abajo, pegue una imagen con Ctrl+V\n"
                               "o pulse el micrófono y hable.",
                          fill=GRIS_HORA, font=self.f_dato, justify="center")

        # separador de dia, arriba del todo
        if lista:
            rot = "HOY"
            an_rot = self.f_dato_n.measure(rot)
            c.create_line(M, y + self.z(5), ancho / 2 - an_rot / 2 - self.z(10), y + self.z(5),
                          fill=atenuar(CHAT_LINEA, 0.9), width=max(1, self.z(1)))
            c.create_line(ancho / 2 + an_rot / 2 + self.z(10), y + self.z(5),
                          ancho - M, y + self.z(5),
                          fill=atenuar(CHAT_LINEA, 0.9), width=max(1, self.z(1)))
            c.create_text(ancho / 2, y + self.z(5), text=rot, fill=GRIS_HORA,
                          font=self.f_dato_n)
            y += self.z(24)

        ultimo_rol = None
        for m in lista[-40:]:
            es_pau = m.get("role") == "user"
            # Los documentos que manda Jarvis salen del texto y se pintan como
            # tarjeta debajo de la burbuja. En los mensajes de Pau no se toca
            # nada: el texto es la clave con la que se guarda su miniatura.
            adjuntos = []
            if es_pau:
                txt = limpiar_md(m.get("text"))
            else:
                crudo, adjuntos = extraer_adjuntos(m.get("text"))
                txt = limpiar_md(crudo)
                if not txt and adjuntos:
                    txt = ("Aquí tiene el documento." if len(adjuntos) == 1
                           else f"Aquí tiene los {len(adjuntos)} documentos.")
            if not txt:
                continue
            # La etiqueta del equipo la pone el puente para que el AGENTE sepa
            # desde que maquina le hablan; a Pau no le interesa verla en su
            # propio mensaje (6/09/2026: salia "[Le hablo desde: PC-CASA]
            # Que mas." en la burbuja).
            txt = sin_etiqueta_equipo(txt)
            if len(txt) > 6000:
                # Un tocho de 3000 caracteres tapa el hilo entero. Se recorta y
                # se avisa; la respuesta completa esta en Telegram.
                # 5/09/2026 - Pau: "para mensajes largos no se ve". Estaba en
                # 700 caracteres, y una respuesta con una comparativa de tres
                # tiendas se pasa de ahi facil: la cortaba justo donde estaban
                # los precios. Con el hilo desplazable no hay motivo para ser
                # tacano; el tope queda solo como red contra un volcado enorme.
                txt = txt[:6000].rstrip() + " […]"
            if m.get("role") != ultimo_rol:
                # Solo al CAMBIAR de turno: repetir "JARVIS" en cada burbuja de
                # una misma parrafada seria ruido.
                if ultimo_rol is not None:
                    y += self.z(8)
                ultimo_rol = m.get("role")
                c.create_text(ancho - M if es_pau else M, y,
                              anchor="ne" if es_pau else "nw",
                              text="USTED" if es_pau else "JARVIS",
                              fill=BURB_PAU_B if es_pau else AZUL_MEDIO,
                              font=self.f_dato_n)
                y += self.z(16)

            col = TEXTO_PAU if es_pau else TEXTO_JARVIS
            # 7/09/2026 - Pau: "he de poder marcar el texto y copiarlo normal".
            # Antes esto era un `create_text` del lienzo: bonito, pero un dibujo,
            # y un dibujo no se puede seleccionar con el raton. Ahora cada
            # burbuja lleva DENTRO un tk.Text de solo lectura con las lineas ya
            # partidas (wrap "none", asi el alto es exacto): se arrastra, se
            # marca y se copia con Ctrl+C como en cualquier chat.
            lineas_b = partir(limpiar_emoji(txt), maxw, self.f_msg.measure)
            _med = medida_con_memoria(self.f_msg.measure)[0]
            tw = max([_med(l) for l in lineas_b] + [1])
            th = len(lineas_b) * self.f_msg.metrics("linespace")
            t = self._texto_burbuja(lineas_b, col,
                                    BURB_PAU if es_pau else BURB_JARVIS,
                                    tw, th)
            # si ese mensaje llevaba una imagen, va DENTRO de la burbuja
            foto = None
            ruta_mini = self.miniaturas.get(txt)
            if ruta_mini and os.path.exists(ruta_mini):
                foto = self._foto_burbuja(ruta_mini, maxw)
                if foto is not None:
                    self._fotos.append(foto)
            alto_foto = (foto.height() + self.z(10)) if foto else 0
            ancho_foto = foto.width() if foto else 0
            bw = max(tw, ancho_foto, self.z(56)) + 2 * padx
            bh = th + alto_foto + 2 * pady
            bx0 = (ancho - M - bw) if es_pau else M
            bx1 = bx0 + bw
            rect_redondo(c, bx0, y, bx1, y + bh, self.z(18),
                         fill=BURB_PAU if es_pau else BURB_JARVIS,
                         outline="")
            c.create_window(bx0 + padx, y + pady + alto_foto, anchor="nw",
                            window=t, width=tw + self.z(2), height=th + self.z(2))
            if foto:
                c.create_image(bx0 + padx, y + pady, anchor="nw", image=foto)
            if not es_pau:
                # filete de acento: se sabe quien habla sin mirar el lado
                rect_redondo(c, bx0, y + self.z(12), bx0 + self.z(3),
                             y + bh - self.z(12), self.z(2),
                             fill=AZUL_FUERTE, outline="")
            y += bh + self.z(6)

            # y debajo, un documento por tarjeta: se pulsa, se baja del hub y se
            # abre con el programa de siempre
            for ruta in adjuntos[:6]:
                y = self._tarjeta_adjunto(c, M, y,
                                          min(maxw + 2 * padx, ancho - 2 * M), ruta)

            # pie de la burbuja: hora en tenue y, en las de Jarvis, el altavoz
            hora = hora_de(m.get("ts"))
            if hora:
                c.create_text(ancho - M - self.z(2) if es_pau else M + self.z(2), y,
                              anchor="ne" if es_pau else "nw", text=hora,
                              fill=GRIS_HORA, font=self.f_dato)
            ancho_hora = (self.f_dato.measure(hora) + self.z(14)) if hora else 0
            if not es_pau:
                self._boton_voz(c, M + self.z(6) + ancho_hora, y + self.z(6), txt)
                self._boton_copiar(c, M + self.z(6) + ancho_hora + self.z(24),
                                   y + self.z(6), txt)
            else:
                # las suyas tambien se copian: van a la izquierda de la hora
                self._boton_copiar(c, ancho - M - self.z(8) - ancho_hora,
                                   y + self.z(6), txt)
            y += self.z(20)

        if self.pensando:
            bw = self.z(74)
            rect_redondo(c, M, y, M + bw, y + self.z(38), self.z(18),
                         fill=BURB_JARVIS, outline="")
            for i in range(3):
                on = (self.puntos // 3 + i) % 3 == 0
                bx = M + self.z(22) + i * self.z(13)
                rr = self.z(4) if on else self.z(3)
                c.create_oval(bx - rr, y + self.z(19) - rr, bx + rr, y + self.z(19) + rr,
                              fill=AZUL_FUERTE if on else AZUL_MEDIO, outline="")
            y += self.z(38) + self.z(12)

        y += self.z(10)
        alto_vista = max(1, c.winfo_height())
        if y < alto_vista:
            # cabe entero: se empuja hacia abajo para que la ultima frase quede
            # pegada al compositor, como en cualquier chat de verdad
            c.move("all", 0, alto_vista - y)
            y = alto_vista
        c.configure(scrollregion=(0, 0, ancho, max(y, 1)))
        if al_final:
            c.yview_moveto(1.0)
        self._pintar_barra()
        for clave in [k for k in self._cache_texto if k not in self._texto_usado]:
            try:
                self._cache_texto.pop(clave).destroy()
            except Exception:
                pass


    def _pintar_barra(self):
        """Barra de desplazamiento pintada a mano: la de Tk es gris de Windows 95
        y rompia la estetica entera. Fina, sin flechas y solo cuando hace falta."""
        b = self.barra
        b.delete("all")
        try:
            ini, fin = self.hilo.yview()
        except Exception:
            return
        alto = max(1, self.hilo.winfo_height())
        if fin - ini >= 0.999:
            return
        y0 = self.z(8) + ini * (alto - self.z(16))
        y1 = self.z(8) + fin * (alto - self.z(16))
        rect_redondo(b, self.z(3), y0, self.z(6), max(y1, y0 + self.z(24)), self.z(2),
                     fill=atenuar(AZUL_MEDIO, 0.75), outline="")

    # ---------------------------------------------------------- #
    # datos: el hilo se lee del hub, que es la MISMA sesion que la voz
    # ---------------------------------------------------------- #
    def _url_hub(self):
        """De donde se lee el hilo. Se puede fijar con "hud_hub" en config.json;
        si no, se deduce de la direccion del puente. Las dos formas que hay hoy:
        puerto directo (":18830" -> ":18811") y el reparto por HTTPS de NPM
        ("/jb" -> "/jh"), que es como llega la app del movil desde fuera."""
        u = self.cfg.get("hud_hub")
        if u:
            return u.rstrip("/")
        base = (self.cfg.get("url") or "http://127.0.0.1:18830").rstrip("/")
        if ":18830" in base:
            return base.replace(":18830", ":18811")
        if base.endswith("/jb"):
            return base[:-3] + "/jh"
        return base

    def _pensando_eterno(self):
        """El boton de enviar no puede quedarse en STOP para siempre.

        9/09/2026. Mientras `pensando` esta puesto, el boton de enviar ES el
        STOP: si un turno se muere por el camino sin pasar por `_respondido`
        -la ventana se rehizo, el hilo se fue con una excepcion rara- el chat se
        queda mudo de por vida, y desde fuera eso se ve exactamente como "no
        deja darle a enviar". Ningun turno pasa de los 240 s del puente, asi que
        a los 300 se da por perdido y se devuelve el boton."""
        if not self.pensando:
            return
        desde = getattr(self, "_pensando_desde", 0.0)
        if not desde or time.time() - desde < 300:
            return
        anotar(f"el turno lleva {time.time() - desde:.0f} s sin volver; "
               f"devuelvo el boton de enviar")
        self.pensando = False
        self._marcar_pensando(False)
        self._pintar_pie()

    def _refrescar(self):
        if not self.vivo:
            return
        self._pensando_eterno()
        try:
            if os.path.exists(DIAG_CIERRE):
                os.remove(DIAG_CIERRE)
                self.se_ve(contar=True)
        except OSError:
            pass
        try:
            if os.path.exists(SOLTAR_PRUEBA):
                with open(SOLTAR_PRUEBA, encoding="utf-8-sig") as f:
                    ruta = f.read().strip()
                os.remove(SOLTAR_PRUEBA)
                if ruta:
                    anotar(f"SOLTAR (prueba): {ruta}")
                    self.soltados.append(ruta)
        except OSError:
            pass
        threading.Thread(target=self._traer, daemon=True).start()
        try:
            self.v.after(2500, self._refrescar)
        except tk.TclError:
            self.vivo = False

    def _traer(self):
        try:
            req = urllib.request.Request(
                # 7/09/2026 - Pau: "yo no veo mi conversacion". El hub daba 30
                # mensajes por defecto y una tarde de trabajo se come esos 30
                # enseguida: lo de antes desaparecia por arriba. Se piden 60.
                self._url_hub() + "/historial?n=60",
                headers={"Authorization": "Bearer " + (self.cfg.get("token") or "")})
            with urllib.request.urlopen(req, timeout=8) as r:
                msgs = json.load(r).get("mensajes") or []
        except Exception as ex:
            msgs = None
            anotar(f"chat/historial: {type(ex).__name__}: {ex}")
        if msgs is None:
            # DESPLIEGUE-UNICO 8/10/2026: sin hub, se ensena lo guardado (una vez).
            if not getattr(self, "_hilo_local_puesto", False):
                self._hilo_local_puesto = True
                guardado = hilo_local_leer()
                if guardado:
                    try:
                        self.v.after(0, self._aplicar, guardado[-60:])
                    except Exception:
                        pass
            return
        self._hilo_local_puesto = True
        try:
            self.v.after(0, self._aplicar, msgs)
        except Exception:
            pass

    def _aplicar(self, msgs):
        if not self.vivo:
            return
        # DESPLIEGUE-UNICO 8/10/2026: hilo continuo aunque se relance la ruedita.
        try:
            msgs = hilo_local_fusionar(list(msgs or []))
        except Exception as e:
            anotar(f"hilo local: {type(e).__name__}: {e}")
        # LA RESPUESTA QUE PINTO EL CHAT NO SE PIERDE (10/09/2026). El hub solo
        # sabe de lo que quedo escrito en la sesion; si el turno murio por el
        # camino, ahi no hay nada y el hilo se quedaba MUDO. Se vuelve a poner
        # al final hasta que llegue una respuesta de verdad.
        local = getattr(self, "_respuesta_local", None)
        if local:
            ult = msgs[-1] if msgs else None
            texto_ult = (ult.get("text") or "").strip() if ult else ""
            if (ult and ult.get("role") == "assistant" and texto_ult
                    and texto_ult not in (local["text"], self.ultima_respuesta_vista)):
                self._respuesta_local = None      # ya contesta el de verdad
            elif texto_ult != local["text"]:
                msgs = list(msgs) + [local]
        # lo que ya publica el hub deja de estar "pendiente"
        vistos = {(m.get("role"), sin_etiqueta_equipo(m.get("text")).strip())
                  for m in msgs}
        self.pendientes = [p for p in self.pendientes
                           if ("user", sin_etiqueta_equipo(p.get("text")).strip())
                           not in vistos]
        # si ya ha contestado, se apaga el indicador de "pensando"
        if self.pensando and msgs:
            ult = msgs[-1]
            if ult.get("role") == "assistant" and \
                    (ult.get("text") or "").strip() != self.ultima_respuesta_vista:
                self.pensando = False
                self._pintar_pie()   # el STOP vuelve a ser el boton de enviar
        firma = tuple((m.get("role"), m.get("text") or "", m.get("ts")) for m in msgs[-40:]) \
            + tuple(p.get("text", "") for p in self.pendientes) + (self.pensando,)
        if firma == self.firma:
            return
        # LECTURA AUTOMATICA (6/09/2026, boton del altavoz de la cabecera): si
        # esta encendido, cada respuesta NUEVA de Jarvis se lee sola. Se compara
        # con la ultima leida para no repetir en cada refresco (el hilo se
        # recarga cada 2,5 s). No se lee al abrir el chat: `_ya_leido` arranca
        # con lo que hubiera, para no soltar de golpe la conversacion entera.
        # el ajuste puede cambiarlo otro proceso (la voz, otro equipo)
        try:
            self.leer_solo = bool((leer_json(AJUSTES_HUD) or {}).get("audio", self.leer_solo))
        except Exception:
            pass
        if msgs and getattr(self, "_ya_leido_init", False):
            ult0 = msgs[-1]
            if ult0.get("role") == "assistant":
                self._ya_leido = (ult0.get("text") or "").strip()
            self._ya_leido_init = False
        # Con la conversacion por voz en marcha la respuesta ya suena por la
        # voz: leerla otra vez aqui la duplicaria.
        _en_voz = getattr(self.hud, "estado_actual", "dormido") in ("escuchando", "pensando", "hablando")
        if getattr(self, "leer_solo", False) and msgs and not _en_voz:
            ult = msgs[-1]
            txt = (ult.get("text") or "").strip()
            if (ult.get("role") == "assistant" and txt
                    and txt != getattr(self, "_ya_leido", None)):
                self._ya_leido = txt
                threading.Thread(target=self._hablar_en_hilo, args=(txt,),
                                 daemon=True).start()
        self.firma = firma
        self.mensajes = msgs
        self._pintar_hilo()

    ultima_respuesta_vista = ""
    _ya_leido = None

    # ---------------------------------------------------------- #
    def enviar(self):
        # SE MANDA LO QUE SE VE (9/09/2026). Antes bastaba con que la bandera
        # `_con_pista` se quedara pegada para que el boton de enviar no hiciera
        # NADA, sin un solo aviso ni una linea en el log. Ahora la bandera solo
        # manda si ademas lo escrito es, letra por letra, el texto guia o el
        # aviso que se puso; cualquier otra cosa la ha escrito el y va.
        crudo = self.entrada.get().strip()
        puesto = (getattr(self, "_pista_puesta", self._pista) or "").strip()
        texto = "" if (self._con_pista and crudo == puesto) else crudo
        con_imagen = self.adjunto is not None
        # Fichero de texto o de otro tipo soltado en el chat: viaja PEGADO al
        # mensaje, no como imagen. Se consume al enviar (un adjunto, un envio).
        adj = getattr(self, "adjunto_texto", None)
        if not texto and not con_imagen and not adj:
            return
        if con_imagen and not texto:
            texto = "¿Qué ve en esta imagen, Jarvis?"
        if adj:
            if not texto:
                texto = "Écheme un vistazo a este fichero, Jarvis."
            texto = texto + "\n\n" + adj
            self.adjunto_texto = None
            self.adjunto_info = None
        self.entrada.delete(0, "end")
        self._con_pista = False
        self._hist = [h for h in self._hist if h != texto] + [texto]
        self._hist_i = len(self._hist)
        if con_imagen:
            # se guarda una copia de la miniatura con nombre propio: la de
            # trabajo se pisa en cuanto Pau pegue otra imagen
            guardada = os.path.join(DIR, f"chat-img-{int(time.time())}.png")
            try:
                with open(IMAGEN_MINI, "rb") as a, open(guardada, "wb") as b:
                    b.write(a.read())
                self.miniaturas[texto] = guardada
            except OSError:
                pass
        # 7/09/2026 - Pau: "si lo cierro no continuan saliendo los puntitos".
        # Al preguntar DESDE EL CHAT, el cliente de voz no se entera y el anillo
        # se quedaba dormido: si cerrabas el chat, no habia ni rastro de que
        # Jarvis estuviera trabajando. Se escribe el estado "pensando" para que
        # la bolita lo muestre aunque el chat no este delante.
        self._marcar_pensando(True)
        self._respuesta_local = None      # pregunta nueva: lo de antes ya no vale
        self.pendientes.append({"text": texto, "img": con_imagen})
        self.ultima_respuesta_vista = (self.mensajes[-1].get("text", "").strip()
                                       if self.mensajes else "")
        self.pensando = True
        self._pensando_desde = time.time()
        self.puntos = 0
        self.firma = None
        self.adjunto = None
        self.adjunto_info = None
        self._mini_cache = None
        self._pintar_pie()
        self._pintar_hilo()
        threading.Thread(target=self._preguntar, args=(texto, con_imagen),
                         daemon=True).start()

    def _marcar_pensando(self, si):
        """Deja el estado en estado.json para que el ANILLO lo muestre.

        El cliente de voz es el dueno de ese fichero, pero solo lo toca cuando
        la orden llega por voz. Si Pau escribe en el chat, nadie avisaba al
        anillo. Se escribe con cuidado: si el cliente de voz esta a lo suyo
        (escuchando/hablando) NO se le pisa el estado.
        """
        try:
            actual = leer_json(ESTADO) or {}
            if not si and actual.get("estado") != "pensando":
                return                      # ya lo cambio otro: no tocar
            if si and actual.get("estado") in ("escuchando", "hablando"):
                return                      # la voz manda
            actual["estado"] = "pensando" if si else "dormido"
            tmp = ESTADO + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(actual, f, ensure_ascii=False)
            os.replace(tmp, ESTADO)
        except Exception as e:
            anotar(f"marcar pensando: {type(e).__name__}: {e}")

    def _preguntar(self, texto, con_imagen=False):
        """Al MISMO sitio que la voz: el puente 18830, sesion `main`. Lo escrito
        no pasa por Whisper, asi que no hay malentendidos de transcripcion.
        Con imagen va a /ver, que la mira y contesta en el mismo hilo."""
        camino = "/ask"
        try:
            url = (self.cfg.get("url") or "http://127.0.0.1:18830").rstrip("/")
            datos = {"text": texto, "session": self.cfg.get("sesion", "main")}
            espera = 300
            if con_imagen:
                camino = "/ver"
                espera = 180        # mirar una imagen ronda los 33 s
                with open(IMAGEN_PNG, "rb") as f:
                    datos["base64"] = base64.b64encode(f.read()).decode()
            cuerpo = json.dumps(datos).encode()
            req = urllib.request.Request(url + camino, data=cuerpo, headers={
                # El puente valida con X-Jarvis-Token, NO con Bearer. El hub, al
                # reves. Confundirlas da 401 y es el fallo clasico de esta casa.
                "X-Jarvis-Token": self.cfg.get("token", ""),
                # De QUE maquina se escribe. La voz ya lo mandaba y el chat no,
                # asi que al escribir desde el portatil Jarvis creia estar en el
                # sobremesa y abria los programas alli (7/09/2026). El puente lo
                # convierte en "[Le hablo desde: el portatil]" antes del agente.
                "X-Jarvis-Equipo": (self.cfg.get("equipo")
                                    or socket.gethostname() or ""),
                "Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=espera) as r:
                resp = (json.load(r).get("reply") or "").strip()
        except Exception as ex:
            resp = f"No he podido responder ({type(ex).__name__})."
            anotar(f"chat{camino}: {type(ex).__name__}: {ex}")
        try:
            self._marcar_pensando(False)
            self.v.after(0, self._respondido, resp)
        except Exception:
            pass

    def _respondido(self, resp):
        if not self.vivo:
            return
        self.pensando = False
        self._pintar_pie()           # el STOP vuelve a ser el boton de enviar
        # Se pinta ya, sin esperar al siguiente refresco del hub.
        if resp and (not self.mensajes or
                     self.mensajes[-1].get("text", "").strip() != resp):
            nuevo = {"role": "assistant", "text": resp,
                     "ts": time.strftime("%Y-%m-%dT%H:%M:00Z", time.gmtime())}
            self.mensajes = list(self.mensajes) + [nuevo]
            # Y SE QUEDA (10/09/2026). Esto se pintaba y a los 2,5 s el refresco
            # del hub lo BORRABA: el hilo se sustituye entero por lo que hay en
            # la sesion, y un turno que se muere -por el modelo, por un reinicio
            # del puente- no deja mensaje ninguno ahi. Resultado: Pau veia sus
            # preguntas en fila sin una sola respuesta ("no me contesta, tiene 3
            # en cola") y ni siquiera el "no he podido" que el chat SI habia
            # pintado. Se guarda aparte y `_aplicar` lo vuelve a poner mientras
            # el hub no traiga una respuesta de verdad.
            self._respuesta_local = nuevo
        self.firma = None
        self._pintar_hilo()


# ================================================================== #
#  EL REACTOR FLOTANTE
# ================================================================== #
class Hud:
    """El reactor de arco de Jarvis y su panel de mensajes.

        +---------------------------------+      .-'''-.
        | J A R V I S  * HABLANDO   21:04 |     ( ((o)) )
        | Listo, Senor. He revisado el    |      `-...-'
        | correo: tres sin leer.          |
        | GEMINI-3.8   1.8 s        o o o |
        +---------------------------------+

    El ancla es el ANILLO: el panel crece hacia la izquierda y hacia arriba, asi
    que el anillo no se mueve de su esquina por largo que sea el mensaje.
    """

    def __init__(self, cfg):
        consumir(MENSAJE)                    # nada de mensajes viejos al arrancar
        self.cfg = cfg
        self.visibles = set(cfg.get("hud_estados_visibles", ["hablando", "mostrando"]))
        # En reposo la bolita se queda MUY tenue en vez de desaparecer del todo:
        # desde que se puede PULSAR para abrir el chat, si no se ve no hay donde
        # pulsar. Se puede apagar con "hud_reposo_visible": false.
        self.reposo_visible = bool(cfg.get("hud_reposo_visible", True))
        # 7/09/2026 - Esconderse con una aplicacion a pantalla completa ha sido
        # la causa de casi todas las veces que Pau decia "no veo la redonda":
        # con cualquier cosa maximizada o un video, la bolita se apagaba entera
        # y el se quedaba sin su unico mando. Ahora NO se esconde salvo que se
        # pida expresamente con "hud_ocultar_pantalla_completa": true.
        self.ocultar_completa = bool(cfg.get("hud_ocultar_pantalla_completa", False))
        self.alfa_reposo = float(cfg.get("hud_alfa_reposo", 0.5))
        self.seg_pagina = float(cfg.get("hud_segundos_pagina", 5.5))
        self.cruz = None
        self.cerrada = False
        self.cerrada_ts = 0.0
        # DOS INTERRUPTORES en el borde del anillo (7/09/2026, peticion de Pau):
        #   escucha  -> si esta apagado, Jarvis NO se activa aunque diga "Jarvis"
        #   mensajes -> si esta apagado, las respuestas no saltan en la burbuja
        # Se guardan en disco para que sobrevivan a un reinicio de la bolita.
        self.ajustes = leer_json(AJUSTES_HUD) or {}
        self.escucha_on = bool(self.ajustes.get("escucha", True))
        self.mensajes_on = bool(self.ajustes.get("mensajes", True))
        self.zona_bot_micro = None
        self.zona_bot_msg = None
        self.chat = None

        self.root = tk.Tk()
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        try:
            # Solo existe en Windows. Fuera de Windows se puede al menos probar
            # que el HUD arranca y se pinta (Xvfb) en vez de reventar aqui.
            self.root.attributes("-transparentcolor", FONDO)
        except tk.TclError:
            pass
        self.root.configure(bg=FONDO)
        self.root.attributes("-alpha", 0.0)

        self.pantalla_x = self.root.winfo_screenwidth()
        self.pantalla_y = self.root.winfo_screenheight()

        familia = "Segoe UI" if os.name == "nt" else "DejaVu Sans"
        self.familia = familia
        self.f_texto = tkfont.Font(family=familia, size=-px(13))
        self.f_titulo = tkfont.Font(family=familia, size=-px(9), weight="bold")
        self.f_estado = tkfont.Font(family=familia, size=-px(8), weight="bold")
        self.f_marca = tkfont.Font(family=familia, size=-px(10), weight="bold")
        self.f_pie = tkfont.Font(family=familia, size=-px(9))
        self.f_micro = tkfont.Font(family=familia, size=-px(8))
        self.alto_linea = int(self.f_texto.metrics("linespace") * 1.42)
        self.ancho_max = self.f_texto.measure("n" * 38)   # medida de linea comoda
        # LA MINIATURA DE UNA IMAGEN (13/09/2026, corregido esa misma tarde).
        #
        # El panel usaba para TODO la medida de linea de arriba -unos 230 px-, y
        # una captura de pantalla salia RECORTADA por la izquierda: se veia una
        # esquina de un monitor y ya. El primer arreglo se paso al otro lado:
        # 800 px de ancho, que en el bocadillo del chat es enorme, y encima
        # borrosa, porque quien la reducia era el `subsample()` de Tk -que no
        # interpola: tira pixeles- despues de otro reescalado en el servidor.
        # Dos reescalados y el segundo a lo bruto.
        #
        # Como queda: PEQUENA y NITIDA. Pequena porque esto es un bocadillo
        # pegado a la bolita, no un visor: para mirar de cerca se pulsa y se
        # abre el original a tamano completo. Y nitida porque la reduccion la
        # hace Pillow con LANCZOS, UNA sola vez, desde el PNG original sin
        # perdidas que sube `pc-ctl.sh hud-img` (ver _cargar_imagen).
        #
        # La medida se toma del monitor DONDE ESTA LA BOLITA, con monitor_de();
        # winfo_screenwidth() devuelve el principal y en esta casa la bolita
        # suele vivir en otro.
        self.mini_ancho = px(380)
        self.mini_alto = px(200)     # tope por alto: una imagen vertical no
                                     # puede estirar el panel hasta el techo
        self.ancho_max_img = self.mini_ancho
        self.h_cab = self.f_titulo.metrics("linespace")
        self.h_pie = self.f_micro.metrics("linespace")

        # EN QUE PANTALLA APARECE. 7/09/2026, Pau: "no me desaparece, no la veo
        # en el portatil". No se habia perdido: estaba viva y pintando, pero en
        # la pantalla del portatil mientras el trabajaba en el monitor externo
        # (aqui hay dos: 2880x1800 en 0,0 y uno de 3840x2160 arriba). El anclaje
        # por defecto era "la esquina de la pantalla principal", que no tiene por
        # que ser donde el esta. Ahora nace en el monitor donde este el RATON,
        # que es la mejor pista de donde esta mirando. Si la coloco a mano
        # (`hud_x`/`hud_y` en config.json), manda eso.
        # LA PANTALLA PRINCIPAL, ABAJO. Y punto. 7/09/2026, Pau: "me la mueve
        # arriba y gigante a veces, quiero que se quede en la pantalla principal
        # abajo". Se probo a que naciera donde estuviera trabajando y a que se
        # mudara sola al monitor activo: en su portatil el segundo monitor tiene
        # OTRA escala, asi que al mudarse se veia enorme (el tamano se calcula
        # una vez, con el DPI de la principal). No compensa: se queda quieta.
        # Quien quiera el seguimiento, `hud_seguir_pantalla: true` en config.
        mon = monitor_de(self.pantalla_x - 10, self.pantalla_y - 10) or \
            (0, 0, self.pantalla_x, self.pantalla_y)
        # Ancla: esquina inferior derecha del monitor. Aqui vive la bolita.
        self.ancla_der = int(cfg.get("hud_x", mon[2] - MARGEN_PANTALLA))
        self.ancla_b = int(cfg.get("hud_y", mon[3] - MARGEN_ABAJO))

        self.w, self.h = ANILLO, ANILLO
        self._geo = None
        self.c = tk.Canvas(self.root, width=self.w, height=self.h, bg=FONDO,
                           highlightthickness=0, bd=0)
        self.c.pack()

        # --- estado de la animacion (todo se interpola, nada salta) ---
        self.ang = 0.0                 # giro base acumulado, en grados
        self.fase = 0.0                # reloj lento para latidos y ondas
        self.vel = PERFIL_BASE["vel"]
        self.energia = PERFIL_BASE["energia"]
        self.acento = PERFIL_BASE["acento"]
        self.destino_acento = PERFIL_BASE["acento"]
        self.pesos = {k: (1.0 if k == "dormido" else 0.0) for k in PERFILES}
        self.destello = 0.0            # fogonazo al pulsar el anillo
        self.barras = [0.0] * N_BARRAS
        self.nivel_suave = 0.0
        self.estado_actual = "dormido"
        self.modelo_nombre = ""
        self.modelo_color = AZUL_MEDIO
        self.zona_anillo = (self.w - ANILLO / 2.0, self.h - ANILLO / 2.0, ANILLO / 2.0)
        self.reposo = True

        self._firma = None
        self.visible = False
        self.alfa = 0.0
        self.alfa_objetivo = 0.0
        self.img = None
        self.img_clave = None
        self.accion = None
        self.movido = False
        self._pendiente_clic = None
        self._t_pensar = None
        self.latencia = 0.0

        self.c.bind("<Button-1>", self._agarrar)
        self.c.bind("<B1-Motion>", self._mover)
        self.c.bind("<ButtonRelease-1>", self._soltar)
        self.c.bind("<Button-3>", lambda e: self._cerrar())
        self.c.bind("<Double-Button-1>", lambda e: self.abrir_chat())
        self._colocar(self.w, self.h)
        self.root.after(40, self.tick)
        # Si la bolita se fue con el chat abierto (un despliegue, un reinicio),
        # se vuelve a abrir sola. Con un respiro para que la ventana ya este
        # colocada y no salga a medio dibujar.
        if os.path.exists(CHAT_ABIERTO):
            self.root.after(700, self.abrir_chat)

    # ------------------------------------------------------------------ #
    # colocacion: SIEMPRE entera dentro de SU monitor
    # ------------------------------------------------------------------ #
    def _colocar(self, ancho, alto):
        ancho, alto = int(ancho), int(alto)
        x, y = self.ancla_der - ancho, self.ancla_b - alto
        # El monitor se busca por la BOLITA (esquina inferior derecha), no por
        # (0,0) de la pantalla: aqui el segundo monitor esta en Y negativa y
        # recortar contra el principal mandaba la ventana a otro sitio.
        mon = monitor_de(self.ancla_der - ANILLO / 2, self.ancla_b - ANILLO / 2) or \
            (0, 0, self.pantalla_x, self.pantalla_y)
        izq, arr, der, aba = mon
        x = max(izq, min(x, der - ancho))
        y = max(arr, min(y, aba - alto))
        if (ancho, alto, x, y) == self._geo:
            return
        anterior = self._geo
        self._geo = (ancho, alto, x, y)
        self.w, self.h, self.x, self.y = ancho, alto, x, y
        # MOVER NO ES CAMBIAR DE TAMANO (9/09/2026). Pau: "cuando mueve la
        # burbuja parpadea". Arrastrarla no cambia ni un pixel de su tamano, y
        # sin embargo pasaba en CADA movimiento del raton por todo el ritual de
        # abajo: forzar el dibujado pendiente, VACIAR el lienzo entero, repintar
        # el fondo y volver a recortar la ventana. Eso es medio centenar de
        # borrones por segundo mientras la arrastra: parpadeo garantizado. Y no
        # hacia falta ninguna: la region de Windows va en coordenadas de la
        # VENTANA, asi que moverla no la estropea, y el lienzo ya esta bien
        # pintado. Si el tamano no cambia, mover es solo mover.
        if anterior and anterior[0] == ancho and anterior[1] == alto:
            self.root.geometry(f"{ancho}x{alto}+{x}+{y}")
            return
        self.c.config(width=ancho, height=alto)
        self.root.geometry(f"{ancho}x{alto}+{x}+{y}")
        # LOS RESTOS DEL AVISO ANTERIOR (7/09/2026). Pau: "las notificaciones
        # salen mal". Al aparecer un aviso la ventana crece (panel + bolita) y
        # al irse vuelve a encogerse; en esos cambios quedaban TROZOS del panel
        # pintados dentro del cuadrado de la bolita -se veia "EN" y media
        # palabra sueltas al lado de la esfera, sobre un fondo negro- porque la
        # region de Windows y el lienzo se aplicaban con el tamano viejo. Se
        # obliga a Tk a aplicar la geometria, se vacia el lienzo entero y se
        # vuelven a declarar region y color clave: asi cada cambio de tamano
        # empieza de cero.
        try:
            self.root.update_idletasks()
        except tk.TclError:
            pass
        self.c.delete("all")
        # Un fondo del color clave, explicito y del tamano nuevo: sin el, Tk da
        # por bueno lo que ya habia pintado en esa zona.
        self.c.create_rectangle(0, 0, ancho, alto, fill=FONDO, outline="",
                                tags="lienzo")
        self._firma = None                  # el panel se redibuja al cambiar el tamano
        self._firma_anillo = None
        self.cruz = None
        region_hud(self.root, ancho, alto, ANILLO)
        if os.path.exists(os.path.join(DIR, "hud-diag")):
            try:
                u = ctypes.windll.user32
                caja = ctypes.wintypes.RECT()
                rgn = u.GetWindowRgnBox(hwnd_raiz(self.root), ctypes.byref(caja))
                key = ctypes.c_ulong(); al_ = ctypes.c_ubyte(); fl = ctypes.c_ulong()
                ok = u.GetLayeredWindowAttributes(hwnd_raiz(self.root),
                                                  ctypes.byref(key),
                                                  ctypes.byref(al_), ctypes.byref(fl))
                anotar(f"DIAG colocar {ancho}x{alto} anillo={ANILLO} "
                       f"region={rgn} layered={ok} key={hex(key.value)} "
                       f"alfa={al_.value} flags={fl.value}")
            except Exception as e:
                anotar(f"DIAG fallo: {type(e).__name__}: {e}")
        self._t_transp = 0                  # y el color clave, sin esperar al segundo
        self._asegurar_transparencia()
        try:
            self.root.update_idletasks()
        except tk.TclError:
            pass
        repintar_todo(self.root)
        self._guardar_posicion()

    def _guardar_posicion(self):
        try:
            vx, vy = origen_virtual()
            with open(os.path.join(DIR, "hud-pos.txt"), "w", encoding="utf-8") as f:
                f.write(f"{self.x},{self.y},{self.w},{self.h},"
                        f"anillo={int(self.ancla_der - ANILLO / 2)},"
                        f"{int(self.ancla_b - ANILLO / 2)},"
                        f"virtual={vx},{vy}")
        except OSError:
            pass

    # ------------------------------------------------------------------ #
    # raton
    # ------------------------------------------------------------------ #
    def _agarrar(self, e):
        self._dx, self._dy = e.x, e.y
        self._avivar()

    def _mover(self, e):
        self.movido = True
        self._fluido_hasta = time.time() + 1.0     # arrastrando: fluido
        self.ancla_der = self.root.winfo_x() + e.x - self._dx + self.w
        self.ancla_b = self.root.winfo_y() + e.y - self._dy + self.h
        # NO se invalida `_geo`: es justo lo que le quita a `_colocar` la
        # posibilidad de ver que solo ha cambiado el sitio (ver alli). Si la
        # posicion no ha cambiado de verdad, no hay nada que hacer.
        self._colocar(self.w, self.h)
        # El bocadillo va cosido a la bolita: si ella se mueve, el se mueve.
        if self.chat_abierto():
            try:
                self.chat.seguir_a_bolita()
            except Exception:
                pass

    def _cerrar(self):
        """La cruz de la cabecera (o el boton derecho). Descarta el mensaje y
        esconde la burbuja; NO mata la app, para que el SIGUIENTE mensaje la
        vuelva a mostrar."""
        consumir(MENSAJE)
        self.accion = None
        self.cerrada = True
        self.cerrada_ts = time.time()
        anotar("cerrada a mano con la cruz")

    def _guardar_ajustes(self):
        # AUDIO-PERSISTENTE 8/10/2026: se CONSERVAN las demas claves ("audio").
        guardar_ajuste_hud("escucha", bool(self.escucha_on))
        guardar_ajuste_hud("mensajes", bool(self.mensajes_on))

    def _en_boton(self, zona, x, y):
        if not zona:
            return False
        bx, by, br = zona
        return (x - bx) ** 2 + (y - by) ** 2 <= (br * 1.25) ** 2

    def _en_anillo(self, x, y):
        """True si el punto cae DENTRO del circulo del anillo. El anillo ocupa
        el cuadro de ANILLO px pegado a la derecha de la ventana; el panel, todo
        lo demas. Se compara contra el CIRCULO, no contra el cuadro: pulsar una
        esquina del cuadro (que se ve vacia) no deberia abrir nada."""
        cx, cy, r = self.zona_anillo
        return (x - cx) ** 2 + (y - cy) ** 2 <= (r * 1.02) ** 2

    def _soltar(self, e):
        self._avivar()
        if self.movido:
            self.movido = False
            return
        # los dos interruptores van por delante: caen sobre el borde del anillo
        if self._en_boton(self.zona_bot_micro, e.x, e.y):
            self.escucha_on = not self.escucha_on
            self._guardar_ajustes()
            anotar(f"escucha: {'ON' if self.escucha_on else 'OFF'}")
            return
        if self._en_boton(self.zona_bot_msg, e.x, e.y):
            self.mensajes_on = not self.mensajes_on
            self._guardar_ajustes()
            anotar(f"mensajes: {'ON' if self.mensajes_on else 'OFF'}")
            if not self.mensajes_on:
                self._cerrar()
            return
        if self._en_anillo(e.x, e.y):
            # Realimentacion INMEDIATA: el anillo se enciende ya. Lo demas se
            # retrasa 240 ms por si esto era el primer clic de un doble clic.
            self.destello = 1.0
            self.cerrada = False
            if self._pendiente_clic is None:
                self._pendiente_clic = self.root.after(240, self._clic_anillo)
            return
        if self.cruz:
            l, t, r, b = self.cruz
            if l <= e.x <= r and t <= e.y <= b:
                self._cerrar()
                return
        destino = self.accion or self.cfg.get("hud_accion_defecto")
        if destino:
            abrir_en_pc(destino)

    def _clic_anillo(self):
        """Pulsar el anillo SOLO abre el chat. NO enciende el microfono.

        El 5/09/2026 hacia las dos cosas y Pau se quejo ("me escucha cuando no
        toca... la bolita al pulsar no ha de escuchar"): en su log quedo
        `21:40:25 BOTON de la bolita: despierto y escucho` justo al abrir el
        chat, y acto seguido grabo una conversacion de la television. La escucha
        se enciende SOLO de dos maneras, las dos deliberadas: diciendo "Jarvis"
        o pulsando el boton del microfono del chat.
        """
        self._pendiente_clic = None
        # INTERRUPTOR (6/09/2026). Pau: "si le doy a la bolita se abre y si no se
        # cierra". Ya no hay cruz: la bolita es el unico mando del chat.
        if self.chat_abierto():
            try:
                # 8/09/2026 - Pau: "se me cierra solo". No se cerraba solo: el
                # chat se le quedaba DETRAS del Explorador mientras arrastraba
                # un fichero, el pulsaba la bolita para verlo... y como la
                # bolita es un interruptor, se lo cerraba. Como en cualquier
                # chat: si esta tapado, se trae; solo se cierra si ya lo tenia
                # delante.
                if not self.chat.se_ve(contar=True):
                    self.chat._enfocar()
                    anotar("bolita: el chat estaba detras; lo traigo al frente")
                    return
                self.chat.cerrar("bolita")
            except Exception:
                self.chat = None
            return
        self.abrir_chat()

    def despertar(self, motivo=""):
        """Deja la senal en despertar.json; la recoge jarvis_voice.py."""
        escribir_json_atomico(DESPERTAR, {"ts": time.time()})
        self.destello = 1.0
        # Que el gesto se vea aunque el cliente de voz tarde en reaccionar: el
        # anillo se pone en modo "escuchando" durante un segundo y medio.
        self.forzar_escucha_hasta = time.time() + 1.6
        anotar(f"despertar.json escrito ({motivo})")

    def abrir_chat(self):
        if self._pendiente_clic is not None:
            try:
                self.root.after_cancel(self._pendiente_clic)
            except Exception:
                pass
            self._pendiente_clic = None
        self.movido = False
        if self.chat_abierto():
            try:
                self.chat._enfocar()
                return
            except Exception:
                self.chat = None
        try:
            self.chat = Chat(self)
            anotar("chat abierto")
            try:
                with open(CHAT_ABIERTO, "w", encoding="utf-8") as f:
                    f.write("{}")
            except OSError:
                pass
        except Exception as e:
            self.chat = None
            anotar(f"chat: {type(e).__name__}: {e}")

    # ------------------------------------------------------------------ #
    # EL DISCO NO SE VISITA EN CADA FOTOGRAMA (9/09/2026)
    # ------------------------------------------------------------------ #
    # Se leian estado.json y mensaje.json, y se preguntaba la fecha de
    # abrir-chat.json, en CADA vuelta del bucle: tres visitas al disco 33 veces
    # por segundo, en el mismo hilo que dibuja. Cualquiera de ellas se puede
    # quedar parada unos milisegundos en Windows -Defender mirando el fichero,
    # o el cliente de voz reescribiendolo justo en ese instante- y eso es un
    # fotograma perdido. El nivel de voz se suaviza por interpolacion, asi que
    # leerlo 20 veces por segundo se ve exactamente igual que 60.
    def _leer_estado(self, ahora):
        if ahora - getattr(self, "_t_est", 0.0) >= 0.05:
            self._t_est = ahora
            self._est_cache = leer_json(ESTADO)
        return getattr(self, "_est_cache", {})

    def _leer_mensaje(self, ahora):
        """El aviso puede tardar hasta 150 ms en salir; nadie lo nota."""
        if ahora - getattr(self, "_t_msg", 0.0) >= 0.15:
            self._t_msg = ahora
            self._msg_cache = leer_json(MENSAJE)
            try:
                self._msg_mtime = os.path.getmtime(MENSAJE)
            except OSError:
                self._msg_mtime = None
        return getattr(self, "_msg_cache", {})

    def _mirar_orden_de_chat(self, ahora):
        """Si alguien deja abrir-chat.json, se abre la conversacion y se borra el
        fichero. Se comprueba la FECHA, no el contenido: da igual lo que traiga.
        Se ignoran los que lleven mas de 30 s ahi, para que un fichero olvidado
        no abra el chat cada vez que arranca el HUD."""
        if ahora - getattr(self, "_t_orden", 0.0) < 0.25:
            return
        self._t_orden = ahora
        try:
            visto = os.path.getmtime(ABRIR_CHAT)
        except OSError:
            return
        try:
            os.remove(ABRIR_CHAT)
        except OSError:
            pass
        if ahora - visto < 30:
            anotar("chat abierto por abrir-chat.json")
            self.abrir_chat()

    def chat_abierto(self):
        """Abierto de verdad: uno que se esta replegando ya no cuenta, o pulsar
        el anillo mientras se cierra no volveria a abrirlo."""
        return (self.chat is not None and getattr(self.chat, "vivo", False)
                and not getattr(self.chat, "cerrando", False))

    # ------------------------------------------------------------------ #
    # entrar y salir con fundido
    # ------------------------------------------------------------------ #
    def _asegurar_transparencia(self):
        """Vuelve a declarar el color recortado, una vez por segundo.

        7/09/2026. Sintoma: la bolita aparecia dentro de un CUADRADO NEGRO sobre
        el escritorio (visible en cuanto el fondo no era oscuro del todo). No es
        el dibujo: es que en Windows el color clave y la opacidad viven en el
        MISMO atributo de ventana (WS_EX_LAYERED), y como aqui el alfa se toca
        en cada fotograma para los fundidos, hay veces que la ventana se queda
        solo con el alfa y pierde el recorte. Reafirmarlo cuesta una llamada por
        segundo y no se nota; sin ello no hay forma de saber cuando se pierde."""
        ahora = time.time()
        if ahora - getattr(self, "_t_transp", 0) < 1.0:
            return
        self._t_transp = ahora
        # PREGUNTAR PRIMERO (9/09/2026). Reponer el color clave a ciegas no es
        # gratis: al declararlo, Windows invalida la ventana entera y una
        # ventana `layered` se recompone a mano, asi que era un fotograma
        # sacrificado cada segundo por si acaso. Consultarlo no invalida nada.
        # Si la consulta falla, o cada medio minuto, se repone igualmente: mas
        # vale un fotograma perdido que el cuadrado negro de vuelta.
        try:
            h = hwnd_raiz(self.root)
            if h and ahora - getattr(self, "_t_transp_puesto", 0) < 30:
                key = wintypes.DWORD(); al = ctypes.c_ubyte(); fl = wintypes.DWORD()
                if _u32.GetLayeredWindowAttributes(h, ctypes.byref(key),
                                                   ctypes.byref(al), ctypes.byref(fl)):
                    if fl.value & LWA_COLORKEY and key.value == colorref(FONDO):
                        return
                    self._vigia_dice("colorkey", "habia perdido el color recortado")
        except Exception:
            pass
        self._t_transp_puesto = ahora
        try:
            self.root.attributes("-transparentcolor", FONDO)
        except tk.TclError:
            pass

    def _vigia_dice(self, clave, texto):
        """Apunta la correccion, pero como mucho una vez por minuto y motivo:
        si algo la tapa a diario, el log no puede convertirse en un torrente."""
        ahora = time.time()
        visto = getattr(self, "_vigia_visto", None)
        if visto is None:
            visto = self._vigia_visto = {}
        n = self._vigia_veces = getattr(self, "_vigia_veces", {})
        n[clave] = n.get(clave, 0) + 1
        if ahora - visto.get(clave, 0) < 60:
            return
        visto[clave] = ahora
        anotar(f"VIGIA: {texto} (van {n[clave]} veces)")

    def _tapada(self, h):
        """True si una ventana VISIBLE de otro programa esta POR ENCIMA de la
        bolita (orden Z) y pisa el anillo.

        8/10/2026. Antes se preguntaba con WindowFromPoint por el centro del
        anillo. Pero la ventana es transparente por color clave, y Windows deja
        pasar el raton -y WindowFromPoint- por los pixeles recortados: cuando el
        centro caia en un hueco del dibujo contestaba "la ventana de debajo", o
        sea SIEMPRE tapada. En el ASUS el vigia la "subia" 9.345 veces. Ahora se
        recorren solo las ventanas que estan ENCIMA en el orden Z, descartando
        las invisibles, las ocultas por DWM (cloaked) y las que dejan pasar el
        raton (WS_EX_TRANSPARENT: capas de NVIDIA y similares)."""
        try:
            x0 = int(self.x + self.w - ANILLO)
            y0 = int(self.y + self.h - ANILLO)
            x1, y1 = x0 + int(ANILLO), y0 + int(ANILLO)
            yo = os.getpid()
            r = _RECT_V()
            ocu = wintypes.DWORD()
            w = _u32.GetWindow(h, 3)                 # GW_HWNDPREV: la de encima
            vistas = 0
            while w and vistas < 400:
                vistas += 1
                if _u32.IsWindowVisible(w):
                    pid = wintypes.DWORD()
                    _u32.GetWindowThreadProcessId(w, ctypes.byref(pid))
                    if pid.value not in (0, yo):
                        ex = int(_GetLong(w, GWL_EXSTYLE) or 0)
                        tapa = not (ex & 0x20)      # WS_EX_TRANSPARENT
                        if tapa:
                            try:
                                ocu.value = 0
                                _dwm.DwmGetWindowAttribute(w, 14, ctypes.byref(ocu), 4)
                                tapa = not ocu.value   # DWMWA_CLOAKED
                            except Exception:
                                pass
                        if tapa and _u32.GetWindowRect(w, ctypes.byref(r)):
                            if (r.left < x1 and r.right > x0 and r.top < y1
                                    and r.bottom > y0 and r.right - r.left > 1
                                    and r.bottom - r.top > 1):
                                return True
                w = _u32.GetWindow(w, 3)
            return False
        except Exception:
            return False

    def _asegurar_visible(self):
        """LA BOLITA NO PUEDE DESAPARECER EN SILENCIO (8/09/2026).

        Pau: "la burbuja desaparece, no importa como este el microfono", y
        llevaba tiempo pasando. No era un crash: medido ese dia, `pythonw
        hud.py` seguia vivo a 59 tick/s y su ventana `tk` salia en la lista de
        ventanas del PC. Lo que se iba era la VENTANA, y en el log no habia ni
        una linea que dijera por que.

        Tres maneras conocidas de irse, y ninguna la vigilaba nadie:

          1. **Pierde el "siempre encima".** El anillo se declara topmost al
             arrancar, y luego SOLO se vuelve a declarar en `_fundir` cuando
             CAMBIA el alfa. Como en reposo el alfa se queda clavado en 1.0,
             `_fundir` sale por su primera linea y no lo reafirma jamas. En este
             PC hay tres ventanas topmost mas peleando por el sitio (NVIDIA
             Overlay, Wispr Flow y el FloatingWidget de LanguageTool), y
             cualquier juego, UAC o Explorer reiniciado la deja debajo para
             siempre.
          2. **Se queda fuera de las pantallas.** El escritorio virtual de esta
             casa no empieza en (0,0); si se apaga un monitor o un juego cambia
             la resolucion, la posicion guardada cae donde ya no hay pantalla.
             `_colocar` recorta contra el monitor, pero se sale por `self._geo`
             cuando la geometria "no ha cambiado", que es justo este caso.
          3. **Se queda con alfa 0.** El alfa y el recorte por color son el
             MISMO atributo de ventana; si se pierde el alfa a media transicion,
             la ventana esta ahi, viva, y no se pinta.

        Se revisa una vez por segundo (cuatro llamadas a user32, ni se nota) y
        CADA correccion queda apuntada: la proxima vez no habra que adivinar
        cual de las tres era."""
        ahora = time.time()
        if ahora - getattr(self, "_t_visible", 0) < 1.0:
            return
        self._t_visible = ahora
        if os.name != "nt" or self.alfa_objetivo <= 0.02:
            return                    # si TOCA estar apagada, no hay nada que vigilar
        try:
            h = hwnd_raiz(self.root)
            if not h:
                return
            # 1. fuera de toda pantalla -> recolocar de verdad (saltando _geo)
            if not _u32.MonitorFromWindow(h, MONITOR_DEFAULTTONULL):
                self._vigia_dice("fuera", "la bolita estaba fuera de las pantallas")
                mon = monitor_de(self.ancla_der - ANILLO / 2,
                                 self.ancla_b - ANILLO / 2)
                if mon:
                    self.ancla_der = min(self.ancla_der, mon[2] - MARGEN_PANTALLA)
                    self.ancla_b = min(self.ancla_b, mon[3] - MARGEN_ABAJO)
                    self.ancla_der = max(self.ancla_der, mon[0] + self.w)
                    self.ancla_b = max(self.ancla_b, mon[1] + self.h)
                self._geo = None
                self._colocar(self.w, self.h)
                return
            # 2. ha perdido el topmost, o hay otro programa por encima
            ex = int(_GetLong(h, GWL_EXSTYLE) or 0)
            if not ex & WS_EX_TOPMOST:
                self._vigia_dice("topmost", "habia perdido el 'siempre encima'")
                self._subir(h)
            elif self._tapada(h):
                self._vigia_dice("tapada", "la tapaba otra ventana")
                self._subir(h)
            # 3. viva pero invisible
            if not _u32.IsWindowVisible(h):
                self._vigia_dice("oculta", "la ventana estaba oculta")
                _u32.ShowWindow(h, SW_SHOWNA)
            key = ctypes.c_ulong()
            al_ = ctypes.c_ubyte()
            fl = ctypes.c_ulong()
            if _u32.GetLayeredWindowAttributes(h, ctypes.byref(key),
                                               ctypes.byref(al_),
                                               ctypes.byref(fl)):
                if fl.value & LWA_ALPHA and al_.value == 0 and self.alfa > 0.9:
                    self._vigia_dice("alfa", "se habia quedado con alfa 0 estando encendida")
                    self.alfa = -1.0          # obliga a _fundir a reaplicarlo
        except Exception as e:
            anotar(f"VIGIA: fallo al comprobarme: {type(e).__name__}: {e}")

    def _subir(self, h):
        """Devolverle el 'siempre encima' SIN robar el foco ni moverla."""
        try:
            _u32.SetWindowPos(h, wintypes.HWND(HWND_TOPMOST), 0, 0, 0, 0,
                              SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
        except Exception as e:
            anotar(f"VIGIA: no he podido subirla: {type(e).__name__}: {e}")

    def _fundir(self):
        """La opacidad de la ventana es TODO o NADA. Y hay un motivo serio.

        7/09/2026 - EL CUADRADO NEGRO ALREDEDOR DE LA BOLITA. En Windows el
        color recortado y la opacidad son el MISMO mecanismo (una ventana
        `layered` con LWA_COLORKEY y LWA_ALPHA). Medido con
        GetLayeredWindowAttributes: la ventana tenia el color clave correcto
        (key=0x010101) y aun asi el fondo se pintaba, y el pixel de pantalla
        salia (2,2,2) en vez de recortado. La causa es que **con opacidad
        parcial el recorte por color deja de aplicarse**: mientras la bolita
        estaba a tope (recien activada) se veia redonda, y en reposo -donde el
        alfa bajaba a 0,92- aparecia el cuadrado negro. Eso es lo que Pau veia
        como "rayas negras fuera" y "un aro negro fuera de la bola", y por eso
        parecia intermitente.

        Asi que aqui NO hay alfa intermedia: 1.0 cuando se ve y 0.0 cuando no.
        El "estar mas apagada" en reposo se consigue con el color de lo que se
        dibuja (la energia `e`), no con la ventana. `hud_alfa_reposo` ya no pinta
        nada."""
        self._asegurar_transparencia()
        self._asegurar_visible()
        objetivo = 1.0 if self.alfa_objetivo > 0.02 else 0.0
        if self.alfa == objetivo:
            return
        self.alfa = objetivo
        self.root.attributes("-alpha", objetivo)
        if objetivo > 0.9:
            self.root.attributes("-topmost", True)
            self.root.lift()

    # ------------------------------------------------------------------ #
    # datos
    # ------------------------------------------------------------------ #
    def _modelo(self):
        """(marca corta, color). En la bolita no cabe 'nemotron-3-super-120b';
        se pone una marca de dos lineas ('NEM' / '3') y el nombre entero se
        consulta con `jarvis --estado`. El nombre corto (para los pies) queda en
        self.modelo_nombre."""
        ahora = time.time()
        if ahora - getattr(self, "_modelo_visto", 0) > 1.0:
            self._modelo_visto = ahora
            d = leer_json(MODELO)
            nombre = str(d.get("modelo") or "").split("/")[-1]
            if not nombre:
                self._modelo_cache = None
                self.modelo_nombre = ""
                self.modelo_color = AZUL_MEDIO
            else:
                trozos = nombre.replace("_", "-").split("-")
                marca = trozos[0][:3].upper()
                version = next((t for t in trozos[1:] if t[:1].isdigit()), "")
                color = AZUL_CLARO if d.get("es_primario", True) else AMBAR
                self._modelo_cache = ((marca, version[:4]), color)
                self.modelo_nombre = nombre.upper()[:20]
                self.modelo_color = AZUL_MEDIO if color == AZUL_CLARO else AMBAR
        return getattr(self, "_modelo_cache", None)

    def _topes_mini(self):
        """Cuanto puede ocupar la miniatura, en el monitor donde esta la bolita.

        Se calcula AQUI y no en el arranque: cuando se montan las fuentes
        todavia no se sabe donde va a acabar la ventana (la bolita se muda de
        monitor sola, _seguir_pantalla), y winfo_screenwidth() devuelve el
        principal, que en esta casa casi nunca es el suyo."""
        an, al = self.mini_ancho, self.mini_alto
        try:
            izq, arr, der, aba = monitor_de(self.x, self.y)
            an = min(an, int((der - izq) / 6))
            al = min(al, int((aba - arr) / 6))
        except Exception:
            pass
        return max(an, px(200)), max(al, px(90))

    def _miniatura(self, ruta, an_tope, al_tope):
        """La imagen reducida que se pinta en el panel. UN solo reescalado.

        Lo importante de este metodo es lo que NO hace: no encadena reducciones.
        El fichero que llega es el ORIGINAL sin perdidas que sube `pc-ctl.sh
        hud-img` (antes el servidor mandaba ya una version reducida y aqui se
        reducia otra vez: dos pasadas, y la segunda con el subsample de Tk, que
        no interpola -tira pixeles uno de cada k- y es lo que Pau vio borroso).

        Se reduce con Pillow y LANCZOS, que es el filtro que conserva el trazo
        fino de una captura de texto. Es la misma pieza que ya se usa en esta
        casa para los bordes suaves (rect_redondo) y para la miniatura del
        adjunto del chat: no anade dependencias.

        Se convierte a RGB a proposito: la ventana es transparente por color
        clave y una imagen con bordes mezclados por el canal alfa deja manchas
        (pasó el 7/09/2026). Sin alfa, no hay mezcla.
        """
        if not HAY_PIL:
            # Sin Pillow no se queda sin imagen: se cae al subsample de Tk, que
            # sale peor pero funciona. Nunca se deja el panel vacio por esto.
            foto = tk.PhotoImage(file=ruta)
            k = 1
            while foto.width() // k > an_tope or foto.height() // k > al_tope:
                k += 1
            return foto.subsample(k, k) if k > 1 else foto
        with Image.open(ruta) as im:
            im.load()
            base = im.convert("RGB")
        an, al = base.size
        # Cabe por ancho Y por alto, sin deformar: manda la reduccion mas fuerte.
        f = min(an_tope / float(an), al_tope / float(al), 1.0)
        if f < 1.0:
            base = base.resize((max(1, int(round(an * f))),
                                max(1, int(round(al * f)))), Image.LANCZOS)
        foto = ImageTk.PhotoImage(base)
        # Tk NO retiene la referencia de una imagen: si el recolector se lleva
        # el PhotoImage, en el panel queda un hueco. La guarda quien llama
        # (self.img), pero se deja tambien aqui por si se pinta de otro sitio.
        self._img_mini_ref = foto
        return foto

    def _cargar_imagen(self, nombre):
        ruta = nombre if os.path.isabs(nombre) else os.path.join(DIR, nombre)
        try:
            clave = (ruta, os.path.getmtime(ruta))
        except OSError:
            return None
        an_tope, al_tope = self._topes_mini()
        clave = clave + (an_tope, al_tope)
        if clave != self.img_clave:
            try:
                self.img = self._miniatura(ruta, an_tope, al_tope)
                self.img_clave = clave
            except Exception as e:
                self.img, self.img_clave = None, clave
                anotar(f"no se pudo cargar {ruta}: {type(e).__name__}: {e}")
        if not self.img:
            return None
        return self.img, self.img.width(), self.img.height()

    # ------------------------------------------------------------------ #
    # bucle
    # ------------------------------------------------------------------ #
    def _seguir_pantalla(self):
        """Mudarse al monitor donde se esta trabajando. APAGADO por defecto.

        7/09/2026, Pau: "no me desaparece, no la veo en el portatil". Estaba
        viva y pintando, pero en la pantalla del portatil mientras el trabajaba
        en el monitor grande. Con dos monitores, "la esquina de la pantalla
        principal" no es donde el mira. Cada tres segundos se comprueba en que
        monitor esta la ventana que tiene delante y, si es otro, la bolita se
        muda a su esquina. Con dos frenos: si el la ha arrastrado a mano, manda
        el (no se le mueve lo que el coloco), y con el chat abierto no se toca
        nada, que seria como quitarle el papel de las manos."""
        if not self.cfg.get("hud_seguir_pantalla", False):
            return                       # apagado por defecto: ver el comentario
        ahora = time.time()
        if ahora - getattr(self, "_t_pantalla", 0) < 3.0:
            return
        self._t_pantalla = ahora
        if self.movido or self.chat_abierto() or self.cfg.get("hud_x"):
            return
        donde = donde_trabaja()
        if not donde:
            return
        mon = monitor_de(*donde)
        if not mon:
            return
        nueva_der = int(mon[2] - MARGEN_PANTALLA)
        nueva_b = int(mon[3] - MARGEN_ABAJO)
        if (nueva_der, nueva_b) == (self.ancla_der, self.ancla_b):
            return
        actual = monitor_de(self.ancla_der - ANILLO / 2, self.ancla_b - ANILLO / 2)
        if actual == mon:
            return                       # mismo monitor: no la movemos por un pixel
        self.ancla_der, self.ancla_b = nueva_der, nueva_b
        self._geo = None
        self._colocar(self.w, self.h)
        anotar(f"bolita mudada a la pantalla {mon}")

    def _programar(self, objetivo_ms):
        """El siguiente fotograma, a hora fija en vez de "dentro de N ms".

        9/09/2026. `after(16)` significa "al menos 16 ms", y lo que tarde el
        fotograma se SUMA: con 3 ms de trabajo el ciclo real eran 19, y con el
        reloj gordo de Windows saltaba a 31 o 47. Cadencia irregular = tirones,
        aunque el giro este bien calculado por tiempo. Aqui se apunta a un
        instante concreto y se descuenta lo que ya se ha gastado. Si nos hemos
        pasado de largo (un tiron de verdad, o la maquina ocupada) se vuelve a
        sincronizar en vez de intentar recuperar el tiempo perdido a lo loco."""
        ahora = time.perf_counter()
        self._espera_ms = objetivo_ms
        prox = getattr(self, "_prox_tick", 0.0) + objetivo_ms / 1000.0
        if not (ahora < prox < ahora + 1.0):
            prox = ahora + objetivo_ms / 1000.0
        self._prox_tick = prox
        self._id_tick = self.root.after(max(1, int(round((prox - ahora) * 1000.0))),
                                        self.tick)

    def _avivar(self, segundos=2.0):
        """Pasa a ritmo fluido YA (un clic, un arrastre): sin esto, en reposo
        la respuesta tardaria hasta medio segundo en verse."""
        self._fluido_hasta = max(getattr(self, "_fluido_hasta", 0.0),
                                 time.time() + segundos)
        try:
            if getattr(self, "_id_tick", None):
                self.root.after_cancel(self._id_tick)
            self._prox_tick = 0.0
            self._programar(1)
        except Exception:
            pass

    def tick(self):
        # MEDIDOR (7/09/2026). Se llevaba media hora ajustando a ciegas: cuantos
        # arcos, cuantos fotogramas... y las cifras bailaban. Esto apunta cada
        # 5 s cuantas veces se ha llamado, cuantas ha repintado de verdad y
        # cuanto tarda cada repintado. Con eso se sabe si el problema es el
        # numero de fotogramas o el coste de cada uno.
        _t0 = time.perf_counter()
        # EL HUECO, NO EL TRABAJO (9/09/2026). El medidor de arriba cronometra
        # lo que tarda el tick, pero un tiron es justo lo contrario: el rato en
        # que NO se pinta nada. Se mide de entrada a entrada, que incluye lo que
        # Tk gasta repintando el lienzo y cualquiera que se quede con el hilo.
        _prev = getattr(self, "_m_t0_prev", 0.0)
        _ciclo = (_t0 - _prev) * 1000.0 if _prev else 0.0
        self._m_t0_prev = _t0
        # RELOJ DE PARED CONTRA RELOJ DE CPU (9/09/2026). Un hueco de 70 ms
        # puede ser Tk pintando como un descosido o el sistema quitandonos el
        # hilo. Se distinguen mirando cuanta CPU gasto ESTE hilo durante el
        # hueco: si son 65 de 70 ms, estabamos trabajando; si son 3, nos han
        # apartado y no hay optimizacion del dibujo que lo arregle.
        _cpu0 = time.thread_time()
        _cpu = (_cpu0 - getattr(self, "_m_cpu_prev", _cpu0)) * 1000.0
        try:
            self._seguir_pantalla()
            self._tick()
        except Exception as e:
            anotar(f"tick: {type(e).__name__}: {e}")
            self._programar(200)
            return
        _ms = (time.perf_counter() - _t0) * 1000.0
        if _ciclo:
            self._m_ciclo_max = max(getattr(self, "_m_ciclo_max", 0.0), _ciclo)
            _lim = 55.0 + max(0.0, getattr(self, "_espera_ms", 25) - 25)
            if _ciclo > _lim:
                self._m_tirones = getattr(self, "_m_tirones", 0) + 1
            if _ciclo > _lim and _t0 - getattr(self, "_m_t_tiron", 0) > 10.0:
                self._m_t_tiron = _t0
                anotar(f"TIRON: {_ciclo:.0f} ms sin pintar, de los que "
                       f"{_cpu:.0f} ms fueron CPU nuestra | el fotograma de "
                       f"antes: {getattr(self, '_m_ms_ult', 0.0):.1f} ms "
                       f"[{getattr(self, '_sec', '-')}] | gc {gc_resumen()}")
        self._m_ms_ult = _ms
        self._m_cpu_prev = time.thread_time()
        self._m_n = getattr(self, "_m_n", 0) + 1
        self._m_ms = getattr(self, "_m_ms", 0.0) + _ms
        self._m_max = max(getattr(self, "_m_max", 0.0), _ms)
        _ahora = time.time()
        if _ahora - getattr(self, "_m_t", 0) > 30.0:
            if getattr(self, "_m_t", 0):
                seg = _ahora - self._m_t
                anotar(f"MEDIDOR: {self._m_n/seg:.0f} tick/s | "
                       f"repintados {getattr(self,'_m_pinta',0)/seg:.0f}/s | "
                       f"medio {self._m_ms/max(1,self._m_n):.2f} ms | "
                       f"pico {self._m_max:.1f} ms | "
                       f"CPU aprox {self._m_ms/(seg*10):.1f} pct | "
                       f"hueco max {getattr(self,'_m_ciclo_max',0.0):.0f} ms | "
                       f"tirones {getattr(self,'_m_tirones',0)} | "
                       f"gc {gc_resumen(True)}")
            self._m_t = _ahora
            self._m_n = 0; self._m_ms = 0.0; self._m_max = 0.0; self._m_pinta = 0
            self._m_ciclo_max = 0.0; self._m_tirones = 0

    def _avanzar(self, estado, dt):
        """Interpolacion de TODO lo que anima: velocidad, energia, color de
        acento y el peso de cada estado. Asi el cambio de estado no es un salto
        seco sino un deslizamiento de unos 300 ms."""
        p = PERFILES.get(estado, PERFIL_BASE)
        k = min(1.0, dt * 6.0)                     # constante de tiempo ~170 ms
        self.vel += (p["vel"] - self.vel) * k
        self.energia += (p["energia"] - self.energia) * k
        self.destino_acento = p["acento"]
        if self.destino_acento != getattr(self, "_acento_previo", self.acento):
            self._acento_desde = self.acento
            self._acento_previo = self.destino_acento
            self._t_color = 0.0
        self._t_color = min(1.0, getattr(self, "_t_color", 1.0) + dt * 4.0)
        self.acento = mezclar(getattr(self, "_acento_desde", self.acento),
                              self.destino_acento, self._t_color)
        for nombre in self.pesos:
            objetivo = 1.0 if nombre == estado else 0.0
            self.pesos[nombre] += (objetivo - self.pesos[nombre]) * min(1.0, dt * 5.0)
        # el giro va en grados por fotograma de 33 ms -> se normaliza con dt
        self.ang = (self.ang + self.vel * (dt / 0.033)) % 360.0
        self.fase += dt
        self.destello = max(0.0, self.destello - dt * 1.25)

    def _tick(self):
        _r = time.perf_counter; _s0 = _r(); _sec = []
        ahora = time.time()
        # EL TOPE DEL RELOJ (9/09/2026). El giro va por tiempo real, asi que
        # tras un fotograma perdido la corona daba de golpe todo lo que le
        # tocaba: el tiron se veia DOBLE, primero el vacio y luego el salto.
        # Con el tope en 80 ms, un paron se paga yendo un pelin mas despacio un
        # instante -que no lo nota nadie- en vez de pegando un salto.
        dt = min(0.08, max(0.005, ahora - getattr(self, "_t_prev", ahora - 0.033)))
        self._t_prev = ahora

        est = self._leer_estado(ahora)
        estado = est.get("estado", "dormido")
        nivel = float(est.get("nivel", 0.0) or 0.0)
        # PENSANDO HUERFANO (7/09/2026). Un turno cortado a media (el cliente de
        # voz reiniciado, la red, un /parar) dejaba "pensando" escrito para
        # siempre: la bolita se quedaba girando toda la tarde -medido: 55
        # repintados por segundo y 12 % de un nucleo, frente a 23/s y 5 % en
        # reposo- y Pau creia que Jarvis seguia con el encargo. Ningun turno
        # pasa de 240 s (tope del puente), asi que a los seis minutos sin que
        # nadie toque el fichero se da por muerto.
        if estado == "pensando":
            try:
                if ahora - os.path.getmtime(ESTADO) > 360:
                    estado = "dormido"
            except OSError:
                pass
        # Al pulsar se finge "escuchando" un momento: la respuesta visual tiene
        # que ser inmediata, no esperar al cliente de voz.
        if ahora < getattr(self, "forzar_escucha_hasta", 0.0) and estado == "dormido":
            estado = "escuchando"

        self._mirar_orden_de_chat(ahora)
        _s1 = _r()

        msg = self._leer_mensaje(ahora)
        texto, imagen, edad, dur = "", None, 0.0, 0.0
        if msg.get("texto") or msg.get("imagen"):
            mt = getattr(self, "_msg_mtime", None)
            edad = (ahora - mt) if mt else 1e9
            dur = float(msg.get("segundos", 12) or 12)
            if 0 <= edad < dur:
                if self.cerrada and ahora - edad > self.cerrada_ts:
                    self.cerrada = False        # mensaje NUEVO: vuelve a salir
                # El marcador de documento (MEDIA:/ruta/...) es cosa del chat,
                # que lo pinta como tarjeta: en el panelito de la bolita solo
                # seria una ruta larguisima comiendose el aviso.
                texto = extraer_adjuntos(msg.get("texto"))[0]
                imagen = self._cargar_imagen(msg["imagen"]) if msg.get("imagen") else None
                if texto or imagen:
                    self.accion = msg.get("accion") or None
                    # Con el chat abierto el panelito flotante sobra: seria el
                    # MISMO mensaje en dos sitios, que es justo lo que Pau no
                    # queria. Y el estado tampoco se toca, o la cabecera del
                    # chat pondria "EN PANTALLA" mientras el escucha.
                    if self.chat_abierto():
                        texto, imagen = "", None
                    else:
                        estado = "mostrando"
            else:
                self.accion = None
                consumir(MENSAJE)               # caducado: fuera del fichero
                self._msg_cache = {}
        if estado == "dormido":
            self.cerrada = False
        self.estado_actual = estado
        _s2 = _r()

        # latencia: cuanto ha tardado en contestar desde que se puso a pensar
        if estado == "pensando":
            if self._t_pensar is None:
                self._t_pensar = ahora
            self.latencia = ahora - self._t_pensar
        elif self._t_pensar is not None:
            self.latencia = ahora - self._t_pensar
            self._t_pensar = None

        completa = self.ocultar_completa and hay_pantalla_completa()
        if completa and estado in ("escuchando", "pensando", "hablando", "mostrando"):
            completa = False
        activo = (not self.cerrada) and estado in self.visibles
        # 7/09/2026 - Pau: "la bolita no la veo". El log decia "cerrada a mano
        # con la cruz": cerrar el bocadillo escondia TODA la ventana, anillo
        # incluido, hasta el siguiente mensaje. Eso valia cuando la bolita solo
        # servia para avisar, pero ahora es su UNICO mando (abre el chat, lleva
        # el boton del micro): si se esconde, se queda sin acceso a Jarvis.
        # Cerrar descarta el mensaje; el anillo se queda SIEMPRE, salvo con una
        # aplicacion a pantalla completa (ahi estorbaria).
        self.visible = not completa
        if not self.mensajes_on:
            self.cerrada = True      # interruptor de mensajes apagado
        self.reposo = not activo
        if completa:
            self.alfa_objetivo = 0.0
        elif activo or self.chat_abierto() or self.destello > 0.05:
            # Con el chat abierto, o recien pulsada, la bolita se queda a plena
            # luz. Antes bajaba a la opacidad de reposo justo al pulsarla y
            # parecia que se apagaba al tocarla, que es lo que se quejo Pau.
            self.alfa_objetivo = 1.0
        elif self.reposo_visible:
            # en reposo, presente pero discreta: hay que poder pulsarla
            self.alfa_objetivo = self.alfa_reposo
        else:
            self.alfa_objetivo = 0.0

        self._avanzar(estado, dt)
        self.nivel_suave += (min(max(nivel, 0.0), 1.0) - self.nivel_suave) * min(1.0, dt * 9.0)
        self._avanzar_barras(estado, dt)

        # --- que tamano necesita ---
        lineas, paginas, n, pag = [], [], 1, 0
        if self.alfa_objetivo > 0.9 and (texto or imagen):
            if imagen:
                _, iw, ih = imagen
                pw = min(iw, getattr(self, "ancho_max_img", self.ancho_max)) + PAD * 2
                ph = ih + PAD * 2 + self.h_cab + px(6) + self.h_pie + px(5)
            else:
                lineas = partir(limpiar_md(texto), self.ancho_max, self.f_texto.measure)
                paginas = [lineas[i:i + LINEAS_VISIBLES]
                           for i in range(0, len(lineas), LINEAS_VISIBLES)]
                if len(paginas) > MAX_PAGINAS:
                    # No cabe ni paginando: se RECORTA. Nunca se reordena ni se
                    # estira el panel sin fin.
                    paginas = paginas[:MAX_PAGINAS]
                    paginas[-1][-1] = paginas[-1][-1].rstrip()[:-1] + "…"
                n = len(paginas)
                pag = int(edad / self.seg_pagina) % n if n > 1 else 0
                _med = medida_con_memoria(self.f_texto.measure)[0]
                ancho_real = max((_med(l) for l in paginas[pag]), default=0)
                minimo = max(px(70), self._ancho_minimo(estado, n))
                pw = max(min(max(ancho_real, minimo), self.ancho_max), minimo) + PAD * 2
                ph = self._alto_panel(len(paginas[pag]))
            ancho = pw + HUECO + ANILLO
            alto = max(ph, ANILLO)
        else:
            ancho, alto = ANILLO, ANILLO
        _s3 = _r()
        self._colocar(ancho, alto)
        self._fundir()
        _s4 = _r()
        if self.alfa <= 0.012:
            self.cruz = None
            self._programar(150)
            return

        # El PANEL solo se repinta cuando cambia algo de verdad (texto, pagina,
        # modelo, tamano, minuto). El ANILLO y la barra de tiempo se repintan
        # cada fotograma: son pocos trazos y es lo que da vida.
        firma = (tuple(paginas[pag]) if paginas else (), bool(imagen),
                 self.img_clave, n, pag, self._modelo(), self.w, self.h, estado,
                 time.strftime("%H:%M"), round(self.latencia, 1))
        if firma != self._firma:
            self._firma = firma
            self.c.delete("panel")
            if texto or imagen:
                self._panel(paginas[pag] if paginas else [], imagen, n, pag, estado)
            else:
                self.cruz = None
        _s5 = _r()
        self._barra_tiempo(bool(texto or imagen), edad, dur)
        self._pintar_anillo(estado)
        _s6 = _r()
        self._sec = (f"est={(_s1-_s0)*1000:.1f} msj={(_s2-_s1)*1000:.1f} "
                     f"calc={(_s3-_s2)*1000:.1f} vent={(_s4-_s3)*1000:.1f} "
                     f"pan={(_s5-_s4)*1000:.1f} ani={(_s6-_s5)*1000:.1f} "
                     f"total={(_s6-_s0)*1000:.1f}")
        # En reposo se baja a ~11 fotogramas por segundo: la bolita esta ahi por
        # si Pau la pulsa, no hace falta gastar CPU animandola a 30.
        # 7/09/2026 - Pau: "va muy petado". Estaba a 33 ms (30 fps) en activo y
        # 90 ms (11 fps) en reposo, dibujando decenas de arcos cada vez. A 20 fps
        # el giro se ve igual de fluido, y en reposo -que es el 99% del tiempo-
        # con 4 fps sobra para un latido lento. Medido: de 17% a ~3% de un nucleo.
        # 7/09/2026 - Pau: "ponle 160 Hz minimo como todo". Su monitor va a esa
        # tasa y a 20 fps veia tirones: mas barato NO es mejor si se nota.
        # 6 ms = ~166 fps en activo; 16 ms = ~60 fps en reposo (ahi el anillo
        # apenas se mueve y 60 sobra para que no de tirones al pasar el raton).
        # 7/09/2026 - EQUILIBRIO. Con 5 coronas girando, Tk borra y recrea ~45
        # elementos de lienzo por fotograma; a 166 fps eso son 7.500 elementos
        # por segundo y la bolita se iba a 14,6% de un nucleo ("vuelve a ir
        # super petado"). A 60 fps un giro se ve exactamente igual de fluido
        # -es el limite de lo que el ojo distingue en una rotacion lenta- y
        # cuesta la tercera parte. La ventana sigue respondiendo igual de rapido:
        # esto solo marca cada cuanto se REDIBUJA, no cada cuanto atiende.
        # CADENCIA REGULAR, Y LA MISMA CUENTA DE FOTOGRAMAS QUE ANTES
        # (9/09/2026). Lo que se veia a tirones no era falta de fotogramas: era
        # que llegaban desigualmente (31 ms, 31, 47, 31, 78...). En reposo -que
        # es casi siempre- 20 por segundo BIEN REPARTIDOS se ven mas suaves que
        # 33 a saltos, y cuestan lo mismo que ahora. Cuando pasa algo se sube a
        # 40, que es cuando el reactor se mueve deprisa y se nota.
        vivo = (estado != "dormido" or self.chat_abierto()
                or self.destello > 0.05 or self.nivel_suave > 0.05)
        # 8/10/2026 - REPOSO DE VERDAD. Con 20 fotogramas por segundo sin nada
        # que animar la ruedita gastaba un 5-9 % de CPU quieta. Ahora: fluida
        # (40/s) solo si escucha/piensa/habla/ensena algo, hay destello, se
        # esta fundiendo o se acaba de tocar; si no, 2 por segundo. Al tocarla
        # (_avivar) se despierta al instante, sin esperar al siguiente tic.
        fluido = (estado != "dormido" or self.destello > 0.05
                  or self.nivel_suave > 0.05
                  or abs(self.alfa - self.alfa_objetivo) > 0.01
                  or time.time() < getattr(self, "_fluido_hasta", 0.0))
        self._programar(25 if fluido else 500)

    # ------------------------------------------------------------------ #
    # el anillo
    # ------------------------------------------------------------------ #
    def _avanzar_barras(self, estado, dt):
        """Espectro de audio de mentira pero convincente: cada barra persigue un
        objetivo propio (una onda desfasada) escalado por el nivel real del
        microfono/altavoz, y baja despacio. Con nivel 0 sigue habiendo un
        murmullo, si no al hablar se quedaria plano."""
        base = 0.30 if estado == "hablando" else 0.0
        for i in range(N_BARRAS):
            onda = (math.sin(self.fase * 7.3 + i * 1.7) * 0.5 +
                    math.sin(self.fase * 11.9 + i * 0.9) * 0.3 +
                    math.sin(self.fase * 3.1 + i * 2.6) * 0.2)
            objetivo = max(0.0, (base + self.nivel_suave * 0.9) * (0.45 + 0.55 * onda))
            v = self.barras[i]
            self.barras[i] = v + (objetivo - v) * min(1.0, dt * (18.0 if objetivo > v else 7.0))

    def _arco(self, cx, cy, r, inicio, ext, color, grosor):
        self.c.create_arc(cx - r, cy - r, cx + r, cy + r, start=inicio, extent=ext,
                          style=tk.ARC, outline=color, width=grosor, tags="anillo")

    def _pintar_anillo(self, estado):
        """El reactor.

        7/09/2026 - LA FUGA DEL LIENZO. Aqui estaba el fallo que hacia que la
        bolita fuera "cada vez mas petada": una docena de figuras se creaban SIN
        la etiqueta "anillo", asi que `delete("anillo")` no las borraba nunca y
        el lienzo acumulaba miles de elementos. El medidor lo delato: el ritmo
        caia solo, de 41 tick/s a 11 en veinte segundos, mientras cada repintado
        seguia costando menos de 2 ms. No era el numero de arcos ni los
        fotogramas: era basura acumulandose. Ahora TODA figura lleva su etiqueta.

        Ademas, se salta el redibujado cuando nada cambia a la vista.
        Se repintaba entero en CADA fotograma: ~25 elementos que Tk borra y
        recrea a mano en la CPU, y con eso la bolita se iba a 15-23% de un
        nucleo ("vuelve a ir super petado"). Pero el anillo mide 72 pixeles: un
        giro de menos de medio grado es INVISIBLE, y en reposo eso es lo que
        avanza entre fotograma y fotograma. Ahora se compara con lo ultimo
        dibujado (angulo, energia, nivel de voz, destello y estado) y si nada se
        mueve lo suficiente, se deja el lienzo como esta.
        Resultado: en reposo apenas repinta, y cuando Jarvis trabaja -que es
        cuando de verdad se mueve- va a la tasa completa.
        """
        # 9/09/2026: este umbral era de 0.45 grados y hacia de freno de mano.
        # En reposo la corona avanza 0.30 grados por fotograma, o sea que se
        # saltaba UNO DE CADA DOS repintados, y no siempre el mismo: el giro
        # salia a trompicones (medido: 33 vueltas del bucle por segundo y solo
        # 22 dibujos). Ahora quien decide cuantos fotogramas hay es la cadencia
        # de `_programar`, que es regular; esto se queda solo para no repintar
        # cuando de verdad no se mueve nada.
        firma = (round(self.ang / 0.06), round(self.energia, 2),
                 round(self.nivel_suave, 2), round(self.destello, 2), estado,
                 round(self.fase * 4))
        if firma == getattr(self, "_firma_anillo", None):
            return
        self._firma_anillo = firma
        self._m_pinta = getattr(self, "_m_pinta", 0) + 1
        c = self.c
        c.delete("anillo")
        cx = self.w - ANILLO / 2.0
        cy = self.h - ANILLO / 2.0
        R = ANILLO / 2.0
        self.zona_anillo = (cx, cy, R)
        dest = self.destello
        # El destello SUMA luz, nunca la quita: al pulsar, la bolita se ENCIENDE.
        e = min(1.0, self.energia + 0.65 * dest)
        ac = mezclar(self.acento, BLANCO_HUD, 0.35 * dest)
        p = self.pesos
        m = self._modelo()
        if m and m[1] == AMBAR:
            ac = mezclar(ac, AMBAR, 0.75)     # suplente al mando: se nota
        fino = max(1, px(1))
        grueso = max(2, px(2))

        # 1. La "lente": degradado radial de PANEL_FONDO al color recortado. Da
        #    fondo opaco al centro (donde va la letra) y se desvanece en los
        #    bordes, asi el anillo flota en vez de estar pegado a una chapa.
        # La bola tiene que verse como una BOLA NEGRA SOLIDA, tambien sobre
        # fondo claro: asi es como esta en el sobremesa y como le gusta a Pau.
        # 7/09/2026: se probo a encoger este degradado para quitar "el aro negro
        # fuera de la bola" y lo que se consiguio fue deshacer la bola ("ha
        # empeorado muchisimo"). El halo NO es el problema; el problema era el
        # tamano. Se deja como estaba.
        pasos = 6
        for i in range(pasos, 0, -1):
            t = i / float(pasos)
            r = R * (0.30 + 0.68 * t)
            c.create_oval(cx - r, cy - r, cx + r, cy + r, outline="",
                          fill=mezclar(PANEL_FONDO, FONDO, t ** 1.25), tags="anillo")

        # 2. El BORDE. Dos aros concentricos y limpios en vez de uno suelto: es
        #    lo que le da a la bola un canto definido en vez de parecer un
        #    manchon oscuro con rayas encima (7/09/2026, rediseno pedido por Pau:
        #    "me gusta el diseno reactor pero no me acaba, hazlo tu").
        for rr, luz, gr in ((0.96, 0.74, fino), (0.88, 0.46, fino)):
            r = R * rr
            c.create_oval(cx - r, cy - r, cx + r, cy + r,
                          outline=atenuar(AZUL_MEDIO, min(1.0, luz + 0.22 * e)),
                          width=gr, tags="anillo")

        # 3. (fuera) La corona de tiquitos radiales que se alargaban y encogian.
        #    7/09/2026, Pau: "las lineas que suben bajan y detras se ve negro,
        #    quitalo". Eran las que mas fondo opaco necesitaban detras, y sin
        #    ellas el reactor se lee mejor: quedan las coronas que GIRAN, que es
        #    lo que el queria conservar.

        # 4. Seis segmentos de corona, girando con el conjunto
        for i in range(6):
            self._arco(cx, cy, R * 0.72, self.ang + i * 60, 34,
                       atenuar(AZUL_MEDIO, min(1.0, 0.70 + 0.30 * e)), grueso)

        # 5. Dos arcos gruesos AL REVES: ese cruce es lo que le da vida
        ext = 84 + 34 * math.sin(self.fase * 1.1)
        for d in (0, 180):
            self._arco(cx, cy, R * 0.60, -self.ang * 1.45 + d, ext,
                       atenuar(ac, min(1.0, 0.82 + 0.18 * e)), grueso)

        # 5b. MAS VUELTAS (6/09/2026). Pau: "las vueltas deberian haber mas".
        # Tres coronas mas, cada una a su radio, a su velocidad y en sentido
        # alterno: es lo que hace que un reactor parezca un mecanismo y no un
        # circulo con dos rayas. Se dibujan finas y atenuadas para que sumen
        # profundidad sin tapar los arcos principales.
        fino = max(1, grueso - 1)
        # SIEMPRE, tambien en reposo. Se probaron a quitar para ahorrar y Pau lo
        # noto en seguida ("a la rueda le faltan ruedas dentro, ahora solo tiene
        # una"). El gasto nunca estuvo aqui: era el suavizado con Pillow y la
        # cabecera repintandose sin parar. Son 5 coronas a distinto radio,
        # velocidad y sentido: eso es lo que le da aspecto de mecanismo.
        for radio, veloc, sentido, trozos, hueco, luz in (
                # 7/09/2026: MISMAS 5 coronas pero con menos trozos cada una.
                # Tk borra y recrea cada arco en cada fotograma, asi que el coste
                # va con el NUMERO de elementos, no con el radio: se paso de 21
                # arcos a 10 y el aspecto de mecanismo se mantiene porque lo que
                # se nota son las velocidades y sentidos distintos, no cuantos
                # trocitos tiene cada aro.
                # 7/09/2026: FUERA la corona exterior (iba a 0.985 del radio).
                # Pau: "me gusta que tenga varias esferas moviendose como antes
                # pero quitando la ultima". Y ademas era LA CULPABLE de las
                # "rayas negras fuera de la bola": el fondo opaco llega hasta
                # 0.98, asi que esa corona se dibujaba justo en el borde y por
                # fuera de el; sobre el escritorio oscuro del sobremesa no se
                # notaba, sobre una web blanca eran trazos negros sueltos.
                # Quedan cuatro coronas: el mecanismo se sigue viendo igual.
                (0.83, -1.90, -1, 2, 118, 0.52),    # la de fuera ahora, rapida al reves
                (0.66, -0.95, -1, 2, 104, 0.44),    # otra intermedia
                (0.45, 1.25, +1, 2, 112, 0.40),     # interior
                (0.30, 2.05, +1, 2, 126, 0.34),     # la mas interior, rapida
        ):
            for i in range(trozos):
                self._arco(cx, cy, R * radio,
                           sentido * self.ang * veloc + i * (360.0 / trozos),
                           hueco, atenuar(ac if sentido > 0 else AZUL_MEDIO,
                                          min(1.0, luz + 0.34 + 0.22 * e)), fino)
        # (fuera) el anillo de 8 puntos sueltos: a este tamano no se leian como
        # una escala graduada, se leian como suciedad en la pantalla.

        # 6. PENSANDO: un cometa con estela dando vueltas deprisa
        w = p.get("pensando", 0.0)
        if w > 0.04:
            for k in range(8):
                t = k / 8.0
                self._arco(cx, cy, R * 0.89, -self.ang * 2.3 - k * 10, 10,
                           atenuar(AZUL_CLARO, ((1.0 - t) ** 1.8) * w), grueso)

        # 7. ESCUCHANDO: ondas de sonar que nacen en el nucleo y se apagan fuera
        w = p.get("escuchando", 0.0)
        if w > 0.04:
            for k in range(3):
                f = (self.fase * 0.55 + k / 3.0) % 1.0
                r = R * (0.28 + 0.70 * f)
                c.create_oval(cx - r, cy - r, cx + r, cy + r,
                              outline=atenuar(ac, ((1.0 - f) ** 1.4) * w * 0.95),
                              width=grueso if f < 0.4 else fino, tags="anillo")

        # 8. HABLANDO: el nucleo RESPIRA con la voz, sin barras.
        #    Aqui habia una corona de barras radiales que se alargaban con cada
        #    silaba. 7/09/2026, Pau: "las lineas que suben bajan y detras se ve
        #    negro, quitalo" — y llevaba razon: cada barra necesita fondo opaco
        #    debajo para leerse, asi que era lo que mas obligaba a la chapa negra.
        #    En su lugar, dos aros que laten con el nivel de voz: se entiende
        #    igual que esta hablando y no ensucia el canto de la bola.
        w = p.get("hablando", 0.0)
        if w > 0.04:
            nivel = (sum(self.barras) / float(len(self.barras))) if self.barras else 0.0
            for k, (rr, gr, luz) in enumerate(((0.63, grueso, 0.66), (0.76, fino, 0.32))):
                r = R * (rr + 0.10 * nivel)
                c.create_oval(cx - r, cy - r, cx + r, cy + r, width=gr,
                              outline=atenuar(mezclar(ac, BLANCO_HUD, 0.30 * nivel),
                                              w * (luz + 0.38 * nivel)),
                              tags="anillo")

        # 9. El nucleo: disco opaco (para que la letra no se dentee) + halo que
        #    respira con el nivel de audio y con el destello del clic
        lat = 0.5 + 0.5 * math.sin(self.fase * 1.9)
        rn = R * 0.30 * (0.93 + 0.07 * lat) + R * 0.06 * self.nivel_suave + R * 0.10 * dest
        # El disco opaco tiene que tapar la MARCA entera ("GEM 3.8"), no solo el
        # nucleo: si no, al pensar o al hablar la letra se lee entre trazos.
        rd = max(rn * 1.22, px(16))
        c.create_oval(cx - rd, cy - rd, cx + rd, cy + rd, fill=PANEL_FONDO,
                      outline="", tags="anillo")
        # EL CORAZON. Antes eran tres circunferencias blanquecinas que a este
        # tamano se leian como un cerco duro alrededor del texto (lo que peor
        # quedaba de la bolita). Ahora es un resplandor: unos pocos discos
        # concentricos tenidos hacia el color del modelo, mas encendidos cuanto
        # mas cerca del borde del nucleo, y un aro nitido cerrandolo. El centro
        # se queda oscuro a proposito: es donde va la letra.
        brillo = 0.66 + 0.24 * e + 0.5 * dest
        for k in range(7, 0, -1):
            t = k / 7.0                         # 1 fuera -> 0 dentro
            r = rd * (0.34 + 0.64 * t)
            c.create_oval(cx - r, cy - r, cx + r, cy + r, outline="",
                          fill=mezclar(PANEL_FONDO, ac, 0.46 * brillo * (t ** 1.5)),
                          tags="anillo")
        r = rd * 0.97
        c.create_oval(cx - r, cy - r, cx + r, cy + r, width=fino,
                      outline=atenuar(ac, 0.45 + 0.55 * min(1.0, brillo)),
                      tags="anillo")

        if m:
            (marca, version), color = m
            if dest > 0.05:
                color = mezclar(color, BLANCO_HUD, dest)
            y = cy - (self.f_marca.metrics("linespace") / 2 if version else 0)
            c.create_text(cx, y, text=marca, fill=color, font=self.f_marca, tags="anillo")
            if version:
                c.create_text(cx, y + self.f_marca.metrics("linespace") - px(1),
                              text=version, fill=color, font=self.f_pie, tags="anillo")
        else:
            b = rn * (0.36 + 0.10 * lat + 0.30 * self.nivel_suave + 0.30 * dest)
            c.create_oval(cx - b, cy - b, cx + b, cy + b,
                          fill=mezclar(ac, BLANCO_HUD, 0.35 * e + 0.6 * dest),
                          outline="", tags="anillo")

        # 10. Onda de choque del clic: sale disparada hacia fuera y se apaga
        if dest > 0.03:
            r = R * (0.30 + 0.95 * (1.0 - dest))
            c.create_oval(cx - r, cy - r, cx + r, cy + r, width=grueso,
                          outline=atenuar(BLANCO_HUD, dest * 0.85), tags="anillo")

    # ------------------------------------------------------------------ #
    # el panel
    # ------------------------------------------------------------------ #
    def _alto_panel(self, n_lineas=1):
        """Alto del panel. Una sola formula para medir y para dibujar."""
        return (PAD + self.h_cab + px(7)
                + self.alto_linea * max(1, n_lineas)
                + px(5) + self.h_pie + px(4))

    def _ancho_minimo(self, estado, n):
        """Lo que necesitan la cabecera y el pie. Sin esto, un mensaje de dos
        palabras dejaba el panel tan estrecho que la hora se salia."""
        rot = PERFILES.get(estado, PERFIL_BASE)["rotulo"]
        cab = (self.f_titulo.measure(".".join("JARVIS")) + px(10)
               + self.f_estado.measure(rot) + px(12)
               + self.f_micro.measure("00:00") + px(26))
        pie = (self.f_micro.measure(self.modelo_nombre or "—") + px(14)
               + self.f_micro.measure("00.0 s") + px(14) + n * px(9))
        return max(cab, pie)

    def _esquineras(self, lienzo, x0, y0, x1, y1, color, tag):
        """Las cuatro escuadras de las esquinas: la firma de la estetica."""
        L = px(14)
        g = max(2, px(2))
        for (ax, ay, bx, by) in (
                (x0, y0, x0 + L, y0), (x0, y0, x0, y0 + L),
                (x1 - L, y0, x1, y0), (x1, y0, x1, y0 + L),
                (x0, y1 - L, x0, y1), (x0, y1, x0 + L, y1),
                (x1, y1 - L, x1, y1), (x1 - L, y1, x1, y1)):
            lienzo.create_line(ax, ay, bx, by, fill=color, width=g, tags=tag)

    def _panel(self, lineas, imagen, n, pag, estado):
        """Cabecera (JARVIS · estado · hora · cruz), cuerpo y pie (modelo,
        latencia y puntos de pagina). Una familia en tres tamanos y la paleta de
        siempre."""
        c = self.c
        x0, x1 = 0, self.w - ANILLO - HUECO
        alto = (imagen[2] + PAD * 2 + self.h_cab + px(6) + self.h_pie + px(5)) \
            if imagen else self._alto_panel(len(lineas))
        y1 = self.h - max(0, (ANILLO - alto) / 2) if alto < ANILLO else alto
        y0 = y1 - alto
        ac = PERFILES.get(estado, PERFIL_BASE)["acento"]
        m = self._modelo()
        if m and m[1] == AMBAR:
            ac = AMBAR

        c.create_rectangle(x0, y0, x1, y1, fill=PANEL_FONDO, outline=AZUL_MEDIO,
                           width=max(1, px(1)), tags="panel")
        y_cab = y0 + PAD + self.h_cab - px(2)
        c.create_rectangle(x0 + 1, y0 + 1, x1 - 1, y_cab, fill=PANEL_ALTO,
                           outline="", tags="panel")
        c.create_line(x0 + 1, y_cab, x1 - 1, y_cab, fill=atenuar(AZUL_MEDIO, 0.8),
                      width=max(1, px(1)), tags="panel")
        # filete de acento pegado al borde izquierdo: marca de quien habla
        c.create_line(x0 + px(1), y0 + px(2), x0 + px(1), y1 - px(2),
                      fill=atenuar(ac, 0.85), width=max(2, px(2)), tags="panel")
        self._esquineras(c, x0, y0, x1, y1, AZUL_FUERTE, "panel")

        # --- cabecera ---
        cy = (y0 + y_cab) / 2.0
        c.create_text(x0 + PAD, cy, anchor="w", text=" ".join("JARVIS"),
                      fill=AZUL_MEDIO, font=self.f_titulo, tags="panel")
        xe = x0 + PAD + self.f_titulo.measure(" ".join("JARVIS")) + px(8)
        b = max(2, px(3))
        c.create_oval(xe - b, cy - b, xe + b, cy + b, fill=ac, outline="",
                      tags="panel")
        c.create_text(xe + px(7), cy, anchor="w",
                      text=PERFILES.get(estado, PERFIL_BASE)["rotulo"],
                      fill=ac, font=self.f_estado, tags="panel")
        # cruz de cerrar: pequena, pero con area pulsable de verdad
        lado = px(22)
        cl, ct = x1 - px(2) - lado, y0 + px(1)
        self.cruz = (cl, ct, cl + lado, ct + lado)
        ccx, ccy = cl + lado / 2, ct + lado / 2
        b = px(4)
        c.create_line(ccx - b, ccy - b, ccx + b, ccy + b, fill=AZUL_MEDIO,
                      width=max(2, px(2)), capstyle=tk.ROUND, tags="panel")
        c.create_line(ccx - b, ccy + b, ccx + b, ccy - b, fill=AZUL_MEDIO,
                      width=max(2, px(2)), capstyle=tk.ROUND, tags="panel")
        c.create_text(cl - px(6), cy, anchor="e", text=time.strftime("%H:%M"),
                      fill=atenuar(AZUL_MEDIO, 0.9), font=self.f_micro, tags="panel")

        # --- cuerpo ---
        cuerpo = y_cab + px(7)
        if imagen:
            img, iw, ih = imagen
            c.create_image(x0 + PAD, cuerpo, image=img, anchor="nw", tags="panel")
        else:
            y = cuerpo
            for linea in lineas:
                c.create_text(x0 + PAD, y, anchor="nw", text=linea, fill=AZUL_CLARO,
                              font=self.f_texto, tags="panel")
                y += self.alto_linea

        # --- pie: quien ha trabajado, cuanto ha tardado y en que pagina vamos --
        py = y1 - px(4) - self.h_pie / 2.0
        nombre = self.modelo_nombre
        if nombre:
            c.create_text(x0 + PAD, py, anchor="w", text=nombre,
                          fill=atenuar(self.modelo_color, 0.95),
                          font=self.f_micro, tags="panel")
        if self.latencia > 0.05:
            c.create_text(x0 + PAD + (self.f_micro.measure(nombre) + px(12) if nombre else 0),
                          py, anchor="w", text=f"{self.latencia:.1f} s",
                          fill=atenuar(AZUL_MEDIO, 0.85), font=self.f_micro, tags="panel")
        if n > 1:
            # puntos de pagina en vez de "2/3": mas limpio y se lee de un vistazo
            r = max(2, px(3))
            for i in range(n):
                xi = x1 - PAD - (n - 1 - i) * px(9)
                if i == pag:
                    c.create_oval(xi - r, py - r, xi + r, py + r, fill=ac,
                                  outline="", tags="panel")
                else:
                    c.create_oval(xi - r, py - r, xi + r, py + r, outline=AZUL_MEDIO,
                                  width=max(1, px(1)), tags="panel")
        self._panel_caja = (x0, y0, x1, y1)

    def _barra_tiempo(self, hay, edad, dur):
        """Hilo de luz en el borde inferior del panel: cuanto le queda al
        mensaje antes de irse solo. Se repinta cada fotograma, es UN trazo."""
        self.c.delete("barra")
        if not hay or dur <= 0 or not hasattr(self, "_panel_caja"):
            return
        x0, y0, x1, y1 = self._panel_caja
        queda = max(0.0, min(1.0, 1.0 - edad / dur))
        if queda <= 0:
            return
        ancho = (x1 - x0 - px(6)) * queda
        y = y1 - px(1)
        self.c.create_line(x0 + px(3), y, x0 + px(3) + ancho, y,
                           fill=atenuar(self.acento, 0.55), width=max(1, px(2)),
                           tags="barra")


_MUTEX = None


def bolita_unica():
    """UNA SOLA BOLITA, PASE LO QUE PASE (9/09/2026).

    Medido en el portatil de Pau: DOS `hud.py` vivos, nacidos el mismo segundo.
    Dos ventanas transparentes dibujando el mismo reactor en el mismo sitio, las
    dos leyendo los mismos JSON y las dos con su vigia. Se ve una sola bolita,
    pero cuesta el doble y los tirones se disparan (medido: de 0 a 4 tirones por
    minuto y el dibujo de 4 a 20 ms).

    Es una CARRERA, y por eso no bastaba con mirar antes de arrancar: al
    desplegar se matan los procesos, y entonces tiran de la ruedita el
    despliegue (Jarvis-Hud.ps1) y el supervisor de la voz (que lanza la tarea
    Jarvis-Hud-KeepAlive) a la vez; los dos comprueban que no hay ninguna
    -cierto en ese instante- y los dos arrancan una.

    Un mutex con nombre no tiene ese hueco: lo crea el sistema, y el segundo que
    llega se entera de que ya existia. Se libera solo al morir el proceso, asi
    que no puede dejar a Pau sin bolita."""
    global _MUTEX
    if os.name != "nt":
        return True
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateMutexW.restype = wintypes.HANDLE
        k32.CreateMutexW.argtypes = (ctypes.c_void_p, wintypes.BOOL,
                                     wintypes.LPCWSTR)
        # "Local\" es POR SESION de Windows (9/09/2026): un hud lanzado desde
        # una sesion SSH y otro desde la sesion de Pau NO se ven, y el vigia
        # cazo justo eso -dos bolitas en el sobremesa a las 14:00-. "Global\"
        # cruza sesiones, que es lo que hace falta; si el sistema no deja
        # crearlo (hace falta un privilegio que no todo usuario tiene), se cae
        # a "Local\", que al menos cubre el caso normal.
        for nombre in ("Global\\JarvisHudBolita", "Local\\JarvisHudBolita"):
            ctypes.set_last_error(0)
            _MUTEX = k32.CreateMutexW(None, True, nombre)
            err = ctypes.get_last_error()
            if err == 183:                          # ERROR_ALREADY_EXISTS
                return False
            if _MUTEX:
                return True
            anotar(f"mutex: no pude crear {nombre} (error {err}); pruebo el siguiente")
        return True
    except Exception as e:
        anotar(f"mutex: no se pudo ({type(e).__name__}: {e})")
        return True


def calmar_al_recolector():
    """LA PAUSA DE 230 ms (9/09/2026).

    En cinco minutos de medida aparecio una parada de 236 ms en un solo
    fotograma, y el reloj del recolector decia que 230 de esos milisegundos
    fueron suyos: una pasada de la generacion vieja recorriendo TODO lo que hay
    vivo. La bolita tiene mucho vivo y casi nada de ello es basura -la ventana,
    las fuentes, los widgets del chat, las caches de color y de texto-, asi que
    esa pasada no encuentra nada y solo sirve para dejar la imagen congelada un
    cuarto de segundo. Es el "minitiron cada bastante" en su version mas gorda.

    `freeze()` aparta de una vez todo lo que hay al arrancar: sigue vivo, pero
    el recolector ya no lo vuelve a recorrer. Y con los umbrales mas altos las
    pasadas son muchas menos. No se apaga el recolector: los ciclos que se
    creen luego (los widgets del chat al abrirlo y cerrarlo) se siguen
    recogiendo."""
    try:
        gc.collect()
        gc.freeze()
        gc.set_threshold(20000, 100, 200)
    except Exception as e:
        anotar(f"recolector: no se pudo calmar ({type(e).__name__}: {e})")


def prioridad_de_interfaz():
    """UN PELDANO POR ENCIMA DE LO NORMAL (9/09/2026).

    Con la cadencia ya regular, los tirones que quedaban tenian una firma
    inconfundible: 60-240 ms sin pintar de los que CERO eran CPU nuestra. No
    estabamos trabajando: nos habian apartado. Medido en el portatil de Pau,
    entre Copilot, Chrome, LanguageTool y BitTorrent se iba un nucleo entero,
    y el planificador no tiene por que saber que esta ventanita es lo unico que
    se VE moverse.

    ABOVE_NORMAL, no HIGH: la bolita gasta un 8-13 % de un nucleo, asi que
    adelantarla no le quita nada a nadie, mientras que HIGH si puede estorbar al
    audio o al raton."""
    if os.name != "nt":
        return
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        k32.GetCurrentProcess.argtypes = ()
        k32.SetPriorityClass.restype = wintypes.BOOL
        k32.SetPriorityClass.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        k32.GetPriorityClass.restype = wintypes.DWORD
        k32.GetPriorityClass.argtypes = (wintypes.HANDLE,)
        h = k32.GetCurrentProcess()
        ok = k32.SetPriorityClass(h, 0x00008000)
        anotar(f"prioridad: {'puesta' if ok else 'RECHAZADA'} "
               f"(clase {k32.GetPriorityClass(h):#x})")
    except Exception as e:
        anotar(f"prioridad: no se pudo ({type(e).__name__}: {e})")


def reloj_fino(encender=True):
    """EL RELOJ DE WINDOWS VA A SALTOS DE 15,6 ms (9/09/2026).

    Pau: "hay minimomentos donde la imagen se laguea y mete un minitiron cada
    bastante". Medido en su portatil: el bucle pedia un fotograma cada 16 ms y
    recibia uno cada 30-32, y de vez en cuando 47, 63 o 78. Todos multiplos de
    15,625 ms, que es el periodo del temporizador del sistema por defecto: un
    `after(16)` no cabe en un tic, asi que Windows lo sirve al SEGUNDO (31 ms) y
    cuando el reparto cae mal al tercero o al cuarto. Como el giro va por tiempo
    real, un fotograma que llega a los 78 ms mueve la corona el doble de golpe:
    eso es el tiron, y no se arregla dibujando menos.

    `timeBeginPeriod(1)` baja el periodo a 1 ms. Desde Windows 10 2004 la
    peticion afecta SOLO a este proceso, asi que no perjudica la bateria del
    resto de la maquina."""
    if os.name != "nt":
        return
    try:
        mm = ctypes.WinDLL("winmm")
        (mm.timeBeginPeriod if encender else mm.timeEndPeriod)(1)
    except Exception as e:
        anotar(f"reloj fino: no se pudo ({type(e).__name__}: {e})")


if __name__ == "__main__":
    if not bolita_unica():
        anotar("ya habia una bolita viva: este arranque se retira")
        raise SystemExit(0)
    cfg = leer_json(os.path.join(DIR, "config.json"))
    # DESPLIEGUE-UNICO 8/10/2026: ajustes del equipo (los despliega el servidor).
    try:
        for _k, _v in (leer_json(os.path.join(DIR, "equipo.json")) or {}).items():
            if not str(_k).startswith("_"):
                cfg[_k] = _v
    except Exception as _e:
        anotar(f"equipo.json: {_e}")
    reloj_fino(True)
    prioridad_de_interfaz()
    calmar_al_recolector()
    try:
        _hud = Hud(cfg)
        vigilar_atascos(_hud)
        _hud.root.mainloop()
    except Exception as e:
        anotar(f"{type(e).__name__}: {e}")
        raise
    finally:
        reloj_fino(False)
