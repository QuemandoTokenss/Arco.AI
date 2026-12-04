"""Administración local de cuentas de ARCO y estado de la placa."""
import argparse
import re
import shutil
import sys
import time
from contextlib import closing
from getpass import getpass
from pathlib import Path

import psutil
from flask import abort, g, jsonify, request, send_from_directory

from . import bd, cuentas, termica


def instalar(app, ruta_db, acceso, static, estado):
    def permiso(cambiar=False, pagina=False):
        if not g.usuario or not g.usuario["administrador"]:
            if pagina:
                abort(403)
            return jsonify(error="Solo el administrador tiene acceso."), 403
        if g.usuario["cambio_clave"] and not cambiar:
            return jsonify(error="Cambia la contraseña inicial antes de administrar cuentas."), 403
        return None

    @app.get("/admin")
    def panel_admin():
        permiso(cambiar=True, pagina=True)
        return send_from_directory(static, "admin.html")

    @app.post("/api/admin/clave")
    def cambiar_clave():
        error = permiso(cambiar=True)
        if error:
            return error
        datos = request.get_json(silent=True)
        nueva = datos.get("nueva") if isinstance(datos, dict) else None
        if not isinstance(nueva, str) or not 12 <= len(nueva) <= cuentas.MAX_CLAVE or nueva == datos.get("actual"):
            return jsonify(error="Elige una contraseña distinta de al menos 12 caracteres."), 400
        uid = g.usuario["id"]
        error = acceso["validar_clave"](uid, datos.get("actual"))
        if error is not None:
            return error
        try:
            nuevo_hash = cuentas.calcular_hash(nueva)
        except cuentas.Ocupado:
            return jsonify(error="Servidor ocupado. Vuelve a intentarlo."), 503
        with closing(bd.conectar(ruta_db)) as con, con:
            fila = con.execute(
                "UPDATE usuarios SET hash = ?, cambio_clave = 0, sesion_gen = sesion_gen + 1 "
                "WHERE id = ? AND administrador = 1 RETURNING sesion_gen",
                (nuevo_hash, uid),
            ).fetchone()
        acceso["invalidar"](uid)
        return acceso["abrir_sesion"](uid, g.usuario["nombre"], fila["sesion_gen"], True)

    @app.get("/api/admin/resumen")
    def resumen():
        error = permiso()
        if error:
            return error
        disco = shutil.disk_usage(Path(ruta_db).parent)
        ram = psutil.virtual_memory()
        foto = estado.foto(usuario=g.usuario["id"])
        with closing(bd.conectar(ruta_db, solo_lectura=True)) as con:
            total, desactivadas = con.execute(
                "SELECT COUNT(*), COALESCE(SUM(desactivado), 0) FROM usuarios WHERE administrador = 0"
            ).fetchone()
        return jsonify(cuentas=total, desactivadas=desactivadas, disco_libre=disco.free, disco_total=disco.total,
                       ram_disponible=ram.available, ram_total=ram.total, temperatura=termica.leer_temperatura(),
                       motor=foto["motor"]["modo"], motor_listo=foto["motor"]["ok"], pendientes=foto["pendientes"])

    @app.get("/api/admin/usuarios")
    def usuarios():
        error = permiso()
        if error:
            return error
        desde = min(2**63 - 1, max(0, request.args.get("desde", 0, type=int)))
        termino = request.args.get("q", "")[:32].strip().lower()
        with closing(bd.conectar(ruta_db, solo_lectura=True)) as con:
            filas = con.execute(
                "SELECT id, nombre, creado, ultimo_acceso, desactivado FROM usuarios "
                "WHERE administrador = 0 AND id > ? AND instr(lower(nombre), ?) > 0 "
                "ORDER BY id LIMIT 41", (desde, termino),
            ).fetchall()
        return jsonify(usuarios=[dict(f) for f in filas[:40]], siguiente=filas[39]["id"] if len(filas) > 40 else None)

    @app.post("/api/admin/usuarios/<int:uid>")
    def cambiar_usuario(uid):
        error = permiso()
        if error:
            return error
        datos = request.get_json(silent=True)
        if not isinstance(datos, dict) or uid > 2**63 - 1:
            return jsonify(error="Solicitud no válida."), 400
        accion, nombre = datos.get("accion"), datos.get("nombre")
        if accion not in ("renombrar", "desactivar", "activar", "eliminar"):
            return jsonify(error="Acción no válida."), 400
        if accion == "renombrar" and (not isinstance(nombre, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{3,32}", nombre)
                                      or nombre.lower() == "admin"):
            return jsonify(error="El nombre debe tener entre 3 y 32 caracteres y no estar reservado."), 400
        with closing(bd.conectar(ruta_db)) as con, con:
            con.execute("BEGIN IMMEDIATE")
            fila = con.execute("SELECT nombre FROM usuarios WHERE id = ? AND administrador = 0", (uid,)).fetchone()
            if fila is None:
                return jsonify(error="La cuenta no existe o es administradora."), 404
            if accion == "eliminar":
                if datos.get("confirmar") != fila["nombre"]:
                    return jsonify(error="Escribe el nombre exacto de la cuenta para eliminarla."), 400
                bd.borrar_usuario(con, uid)
            elif accion == "renombrar":
                if con.execute("SELECT 1 FROM usuarios WHERE nombre = ? AND id <> ?", (nombre, uid)).fetchone():
                    return jsonify(error="Ese nombre de usuario ya existe."), 409
                con.execute("UPDATE usuarios SET nombre = ?, sesion_gen = sesion_gen + 1 WHERE id = ?", (nombre, uid))
            else:
                con.execute("UPDATE usuarios SET desactivado = ?, sesion_gen = sesion_gen + 1 WHERE id = ?",
                            (accion == "desactivar", uid))
        acceso["invalidar"](uid)
        return jsonify(ok=True)


def inicializar(ruta_db, clave):
    if not clave or len(clave) > cuentas.MAX_CLAVE:
        raise ValueError("Contraseña inicial no válida")
    bd.migrar(ruta_db)
    hash_clave = cuentas.calcular_hash(clave)
    with closing(bd.conectar(ruta_db)) as con, con:
        con.execute("BEGIN IMMEDIATE")
        if con.execute("SELECT 1 FROM usuarios WHERE nombre = ?", ("admin",)).fetchone():
            return False
        bd.crear_usuario(con, "admin", hash_clave, time.time(), administrador=True, cambio_clave=True)
    return True


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Provisiona la cuenta local admin leyendo la clave de stdin.")
    parser.add_argument("base", type=Path)
    args = parser.parse_args()
    clave = getpass("Contraseña inicial de admin: ") if sys.stdin.isatty() else sys.stdin.readline().rstrip("\n")
    print("Cuenta admin creada." if inicializar(args.base, clave)
          else "La cuenta admin ya existe. Se conservó su configuración.")
