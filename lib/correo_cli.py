#!/usr/bin/env python3
# correo_cli.py — La linea de comandos del correo de Jarvis. Ver bin/correo.sh.

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import correo_api as api


def p(*a):
    print(*a, flush=True)


def cmd_cliente(args):
    if args.fichero:
        with open(args.fichero) as f:
            d = json.load(f)
    else:
        # Sin fichero: se teclean los dos datos. Sirve cuando el JSON se ha
        # descargado en otro equipo y no apetece moverlo (ni pegarlo en un chat).
        import getpass
        p("Pega los dos datos de la pantalla de Google (Clientes -> tu cliente):")
        cid = input("  client_id> ").strip()
        csec = getpass.getpass("  client_secret> (no se ve) ").strip()
        if not cid or not csec:
            raise api.ErrorCorreo("faltan datos; no he guardado nada")
        d = {"installed": {"client_id": cid, "client_secret": csec,
                           "redirect_uris": ["http://localhost"]}}
    if not (d.get("installed") or d.get("web")):
        raise api.ErrorCorreo("ese JSON no parece un client_secret de Google")
    if d.get("web"):
        p("AVISO: es un cliente de tipo 'Web'. Para esto hace falta uno de tipo")
        p("       'Aplicacion de escritorio'. Puede que el alta falle.")
    api.llavero_guardar("correo.oauth-cliente", json.dumps(d, separators=(",", ":")))
    cid, _ = api.cliente_oauth()
    p(f"Cliente OAuth guardado en el llavero (client_id {cid[:24]}...).")
    p("El fichero suelto del home ya no hace falta: puedes borrarlo.")


def cmd_alta(args):
    alias = args.alias
    verificador, reto = api._pkce()
    p("")
    p(f"  ALTA DE LA CUENTA '{alias}'")
    p("  " + "-" * 66)
    p("  1. Abre esta URL en tu navegador (logueado con LA CUENTA QUE DAS DE ALTA):")
    p("")
    p("     " + api.url_autorizacion(reto))
    p("")
    p("  2. Si sale 'Google no ha verificado esta aplicacion':")
    p("     Configuracion avanzada -> Ir a (no seguro). Es tu app, es normal.")
    p("")
    p("  3. Acepta el permiso. El navegador acabara en una pagina que NO CARGA")
    p("     ('localhost rechazo la conexion'). Es lo esperado: el codigo esta en")
    p("     la URL de la barra de direcciones.")
    p("")
    p("  4. Copia la URL ENTERA de la barra y pegala aqui:")
    p("")
    pegado = input("  URL o codigo> ").strip()
    if not pegado:
        raise api.ErrorCorreo("no has pegado nada; alta cancelada")
    codigo = api.extraer_codigo(pegado)
    refresh, acceso = api.canjear_codigo(codigo, verificador)

    import requests
    r = requests.get(api.API + "/profile", timeout=30,
                     headers={"Authorization": f"Bearer {acceso}"})
    if r.status_code != 200:
        raise api.ErrorCorreo(f"el token vale pero Gmail no responde: {api._explica(r)}")
    email = r.json()["emailAddress"]

    ya = {a: api.cuenta(a).get("email") for a in api.cuentas()}
    for otro, correo_otro in ya.items():
        if correo_otro == email and otro != alias:
            p(f"\n  AVISO: '{otro}' ya apunta a {email}. Vas a tener la misma cuenta")
            p(f"         dos veces. Si te has equivocado de sesion de Google, corta")
            p(f"         con Ctrl-C y repite eligiendo la cuenta correcta.")
            if input("  Guardar de todas formas? [s/N] ").strip().lower() != "s":
                raise api.ErrorCorreo("alta cancelada")

    api.llavero_guardar(f"correo.{alias}",
                        json.dumps({"email": email, "refresh_token": refresh},
                                   separators=(",", ":")))
    p("")
    p(f"  LISTO. '{alias}' = {email}")
    p(f"  Compruebalo:  correo.sh bandeja {alias}")
    p(f"  Para revocar: myaccount.google.com/permissions (entrando con esa cuenta)")


def cmd_cuentas(args):
    cs = api.cuentas()
    if not cs:
        p("No hay ninguna cuenta dada de alta todavia.")
        p("Empieza por:  correo.sh alta principal")
        return
    p(f"{'ALIAS':<14} {'CORREO':<34} ESTADO")
    for a in cs:
        c = api.cuenta(a)
        try:
            pr = api.perfil(a)
            estado = f"OK · {pr.get('messagesTotal', '?')} mensajes"
        except api.ErrorCorreo as e:
            estado = "ROTA · " + str(e).splitlines()[0][:60]
        p(f"{a:<14} {c.get('email', '?'):<34} {estado}")


def cmd_quien(args):
    pr = api.perfil(args.alias)
    p(f"{pr['emailAddress']} · {pr.get('messagesTotal')} mensajes · "
      f"{pr.get('threadsTotal')} conversaciones")


def _pinta(ms, alias):
    if not ms:
        p("(nada)")
        return
    for m in ms:
        marca = "*" if m["no_leido"] else " "
        p(f"{marca} [{m['id']}] {m['fecha'][:22]}")
        p(f"    De: {m['de'][:70]}")
        p(f"    {m['asunto'][:74]}")
        if m["resumen"]:
            p(f"    | {m['resumen'][:120]}")
        p("")
    p(f"{len(ms)} mensaje(s). '*' = sin leer. Para el texto: correo.sh leer {alias} <id>")


def cmd_bandeja(args):
    _pinta(api.listar(args.alias, "in:inbox", args.n), args.alias)


def cmd_nuevos(args):
    _pinta(api.listar(args.alias, "in:inbox is:unread", args.n), args.alias)


def cmd_buscar(args):
    _pinta(api.listar(args.alias, " ".join(args.consulta), args.n), args.alias)


def cmd_leer(args):
    m = api.leer(args.alias, args.id)
    p(f"De:     {m['de']}")
    p(f"Para:   {m['para']}")
    p(f"Fecha:  {m['fecha']}")
    p(f"Asunto: {m['asunto']}")
    p("-" * 70)
    p(m["cuerpo"][:args.max] or "(sin cuerpo en texto)")
    if len(m["cuerpo"]) > args.max:
        p(f"\n[...cortado: {len(m['cuerpo'])} caracteres en total]")


def cmd_enviar(args):
    cuerpo = args.cuerpo
    if cuerpo == "-":
        cuerpo = sys.stdin.read()
    r = api.enviar(args.alias, args.para, args.asunto, cuerpo, args.responder_a)
    p(f"Enviado desde {api.cuenta(args.alias)['email']} a {args.para} (id {r.get('id')})")


def cmd_leido(args):
    api.etiquetar(args.alias, args.id, quitar=["UNREAD"])
    p(f"{args.id}: marcado como leido")


def cmd_no_leido(args):
    api.etiquetar(args.alias, args.id, anadir=["UNREAD"])
    p(f"{args.id}: marcado como NO leido")


def cmd_archivar(args):
    api.etiquetar(args.alias, args.id, quitar=["INBOX"])
    p(f"{args.id}: archivado (fuera de la bandeja, sigue en Todos)")


def main():
    ap = argparse.ArgumentParser(prog="correo.sh", add_help=True)
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("cliente")
    s.add_argument("fichero", nargs="?",
                   help="client_secret_*.json; sin el, pide client_id y secret por teclado")
    s.set_defaults(f=cmd_cliente)
    s = sub.add_parser("alta"); s.add_argument("alias"); s.set_defaults(f=cmd_alta)
    s = sub.add_parser("cuentas"); s.set_defaults(f=cmd_cuentas)
    s = sub.add_parser("quien"); s.add_argument("alias"); s.set_defaults(f=cmd_quien)

    for nombre, fn in (("bandeja", cmd_bandeja), ("nuevos", cmd_nuevos)):
        s = sub.add_parser(nombre)
        s.add_argument("alias"); s.add_argument("n", nargs="?", type=int, default=15)
        s.set_defaults(f=fn)

    s = sub.add_parser("buscar")
    s.add_argument("alias"); s.add_argument("consulta", nargs="+")
    s.add_argument("-n", type=int, default=15); s.set_defaults(f=cmd_buscar)

    s = sub.add_parser("leer")
    s.add_argument("alias"); s.add_argument("id")
    s.add_argument("--max", type=int, default=4000); s.set_defaults(f=cmd_leer)

    s = sub.add_parser("enviar")
    s.add_argument("alias"); s.add_argument("para"); s.add_argument("asunto")
    s.add_argument("cuerpo"); s.add_argument("--responder-a", dest="responder_a")
    s.set_defaults(f=cmd_enviar)

    for nombre, fn in (("leido", cmd_leido), ("no-leido", cmd_no_leido),
                       ("archivar", cmd_archivar)):
        s = sub.add_parser(nombre)
        s.add_argument("alias"); s.add_argument("id"); s.set_defaults(f=fn)

    args = ap.parse_args()
    try:
        args.f(args)
    except api.ErrorCorreo as e:
        print(f"correo: {e}", file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        print("\ncancelado", file=sys.stderr)
        sys.exit(130)


if __name__ == "__main__":
    main()
