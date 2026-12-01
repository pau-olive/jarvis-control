#!/usr/bin/env python3
"""imagen-entrega.py — Lo unico que toca los pixeles de una imagen de Jarvis.

13/09/2026. Pau: "los adjuntos tienen que verse, y con buena resolucion".

Antes cada sitio reescalaba por su cuenta y a ojo, y siempre hacia abajo:
  - `pc-ctl.sh screenshot` metia la pantalla (6400x1440) en 1600 px y JPEG 70
  - `pc-ctl.sh hud-img` la pasaba por ffmpeg a 420 px de ancho
  - la app del movil encoge a 1280 px lo que MANDA Pau
El resultado era una captura de 1600x360 con cuadraditos de JPEG: se veia "algo"
pero no se leia ni un titulo de ventana.

La regla de la casa, desde hoy:
  - El ORIGINAL no se toca nunca. Se guarda tal cual sale de la maquina.
  - Cada canal recibe la MEJOR version que ese canal aguanta, derivada del
    original, no de una copia ya estropeada.
  - Si hay que reducir, se reduce con LANCZOS y se dice cuanto; nunca se baja la
    calidad de la imagen entera para que quepa.

Ordenes:
  convertir <origen> <destino> [ancho]   copia/convierte (ancho 0 = nativo)
  medida    <fichero>                    "ANCHOxALTO bytes formato"
  para-telegram <origen> <carpeta_tmp>   imprime: <ruta> <foto|documento>
  para-bolita   <origen> <destino> [ancho_max]
"""
import os
import sys

from PIL import Image

# Topes reales de Telegram para sendPhoto: 10 MB, y ancho+alto <= 10000. Por
# encima de eso hay que mandarlo como DOCUMENTO. Y aunque quepa, Telegram
# recomprime las fotos: una captura de pantalla ancha llega ilegible. Por eso el
# criterio de abajo no es solo "cabe o no cabe".
# 8/10/2026 noche: 1280 (antes 2560). Telegram reduce las FOTOS a 1280 px de lado: una captura del
# Chrome de Jarvis (1920x1032) llegaba encogida. Por encima de 1280 va como DOCUMENTO, entera.
TG_FOTO_LADO_MAX = 1280
TG_FOTO_BYTES_MAX = 5 * 1024 * 1024
TG_DOC_BYTES_MAX = 50 * 1024 * 1024

# La bolita del PC es un panel de esquina: una imagen de 6400 px no cabe ni
# aunque se quiera. Se ensena una vista previa comoda y, al pulsarla, se abre el
# fichero de verdad a tamano completo (eso lo hace pc-ctl.sh con la "accion").
BOLITA_ANCHO = 800


def abrir(ruta):
    im = Image.open(ruta)
    im.load()
    return im


def guardar(im, destino, calidad=95):
    ext = os.path.splitext(destino.lower())[1]
    if ext in (".jpg", ".jpeg"):
        # subsampling=0 -> croma sin diezmar. Es LO QUE HACE que el texto fino y
        # los bordes de colores no se emborronen; el 4:2:0 de serie se carga
        # justo lo que hay que leer en una captura de pantalla.
        im.convert("RGB").save(destino, "JPEG", quality=calidad,
                               subsampling=0, optimize=True)
    else:
        im.save(destino, "PNG", optimize=True)
    return destino


def redimensionar(im, ancho):
    """A lo ancho, con LANCZOS. Nunca agranda: agrandar no anade informacion."""
    if not ancho or im.width <= ancho:
        return im
    alto = max(1, round(im.height * ancho / im.width))
    return im.resize((ancho, alto), Image.LANCZOS)


def cmd_convertir(origen, destino, ancho=0):
    im = redimensionar(abrir(origen), int(ancho or 0))
    guardar(im, destino)
    print("%dx%d %d bytes" % (im.width, im.height, os.path.getsize(destino)))


def cmd_medida(ruta):
    im = abrir(ruta)
    print("%dx%d %d bytes %s" % (im.width, im.height, os.path.getsize(ruta), im.format))


def cmd_para_telegram(origen, tmpdir):
    """Decide como va a Telegram e imprime '<ruta> <foto|documento>'.

    Una captura de pantalla se manda como DOCUMENTO a proposito: Telegram no
    toca los documentos, asi que llega el PNG entero y se puede ampliar hasta
    leer el texto. Como foto llegaria recomprimida y reducida, que es justo de
    lo que se quejaba Pau. Las imagenes pequenas si van como foto, que se ven
    de un vistazo sin descargar nada.
    """
    im = abrir(origen)
    tam = os.path.getsize(origen)
    grande = max(im.width, im.height) > TG_FOTO_LADO_MAX or tam > TG_FOTO_BYTES_MAX
    if not grande:
        print("%s foto" % origen)
        return
    ruta = origen
    if tam > TG_DOC_BYTES_MAX:
        # Ni como documento cabe. Se reduce a la mitad de lado hasta que entre,
        # que es mejor que bajarle la calidad a la imagen entera.
        os.makedirs(tmpdir, exist_ok=True)
        ruta = os.path.join(tmpdir, "tg-" + os.path.basename(origen))
        ancho = im.width
        while True:
            ancho = int(ancho * 0.75)
            guardar(redimensionar(im, ancho), ruta)
            if os.path.getsize(ruta) <= TG_DOC_BYTES_MAX or ancho < 1000:
                break
    print("%s documento" % ruta)


def cmd_para_bolita(origen, destino, ancho_max=BOLITA_ANCHO):
    """La vista previa del panel de la bolita. PNG: el HUD lo pinta con
    tk.PhotoImage, que solo lee PNG/GIF y ademas lo pinta pixel a pixel, asi que
    el tamano del fichero ES el tamano en pantalla."""
    im = redimensionar(abrir(origen), int(ancho_max or BOLITA_ANCHO))
    if not destino.lower().endswith(".png"):
        destino = os.path.splitext(destino)[0] + ".png"
    guardar(im, destino)
    print("%s %dx%d" % (destino, im.width, im.height))


ORDENES = {
    "convertir": cmd_convertir,
    "medida": cmd_medida,
    "para-telegram": cmd_para_telegram,
    "para-bolita": cmd_para_bolita,
}

if __name__ == "__main__":
    if len(sys.argv) < 2 or sys.argv[1] not in ORDENES:
        print(__doc__)
        sys.exit(1)
    try:
        ORDENES[sys.argv[1]](*sys.argv[2:])
    except TypeError:
        print("imagen-entrega: argumentos mal para '%s'" % sys.argv[1], file=sys.stderr)
        sys.exit(1)
