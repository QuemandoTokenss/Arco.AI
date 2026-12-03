"""Cuentas de usuario: registro, inicio y cierre de sesión. Todo local, sin Internet.

Contraseñas: werkzeug.security con su método por defecto, scrypt (N = 2¹⁵, r = 8, p = 1).
scrypt es «memory-hard»: cada cálculo usa unos 32 MiB de RAM a propósito (encarece los ataques
con GPU). En una placa de 4 GB que comparte la RAM con el modelo, por eso solo se permite UN
cálculo de hash a la vez (semáforo): diez inicios de sesión simultáneos no suman 320 MiB.

Sesión: cookie firmada de Flask (HttpOnly, SameSite=Strict; Secure si se sirve por HTTPS).
Guarda el id del usuario, su «generación» de sesión y el token CSRF. Al cerrar sesión la
generación sube en la base de datos: cualquier cookie anterior de ese usuario deja de valer.

CSRF: toda petición que cambia algo (POST) debe llevar la cabecera X-CSRF-Token con el token
de la sesión. Una web ajena no puede poner esa cabecera sin permiso CORS, y además la cookie
es SameSite=Strict. Si llega cabecera Origin, debe ser la de esta misma web.

Fuerza bruta: 5 fallos por nombre de usuario en 10 minutos bloquean ese nombre; 30 fallos en
total en 10 minutos bloquean los inicios de sesión (protege la CPU de la placa). Los registros
nuevos también tienen un límite por hora. Contadores en memoria: no escriben en la microSD.
"""
import hmac
import os
import re
import secrets
import sqlite3
import threading
import time
from collections import deque
from contextlib import closing
from datetime import timedelta
from pathlib import Path

from flask import g, jsonify, redirect, request, session
from werkzeug.security import check_password_hash, generate_password_hash

from . import bd

NOMBRE = re.compile(r"[A-Za-z0-9_.-]{3,32}")
MIN_CLAVE, MAX_CLAVE = 8, 128
VENTANA = 600                  # s
FALLOS_POR_NOMBRE = 5
FALLOS_GLOBALES = 30
REGISTROS_POR_HORA = 20
METODOS_SEGUROS = ("GET", "HEAD", "OPTIONS")
PUBLICAS = ("/entrar", "/static/", "/api/auth/")


class Ocupado(Exception):
    """Hay otro cálculo de hash en curso y no ha terminado a tiempo."""


class Limitador:
    """Cuenta sucesos recientes por clave dentro de una ventana deslizante. Seguro entre hilos."""

    def __init__(self, maximo, ventana, max_claves=2000):
        self.maximo, self.ventana, self.max_claves = maximo, ventana, max_claves
        self._sucesos = {}
        self._lock = threading.Lock()

    def _limpiar(self, clave, ahora):
        cola = self._sucesos.get(clave)
        while cola and cola[0] <= ahora - self.ventana:
            cola.popleft()
        if cola is not None and not cola:
            del self._sucesos[clave]
        return self._sucesos.get(clave)

    def espera(self, clave):
        """Segundos que faltan para poder volver a intentarlo (0 = permitido)."""
        with self._lock:
            ahora = time.monotonic()
            cola = self._limpiar(clave, ahora)
            if cola and len(cola) >= self.maximo:
                return int(cola[0] + self.ventana - ahora) + 1
            return 0

    def anotar(self, clave):
        with self._lock:
            ahora = time.monotonic()
            self._limpiar(clave, ahora)
            if len(self._sucesos) >= self.max_claves:          # memoria acotada: se olvida la clave más vieja
                self._sucesos.pop(next(iter(self._sucesos)))
            self._sucesos.setdefault(clave, deque()).append(ahora)

    def olvidar(self, clave):
        with self._lock:
            self._sucesos.pop(clave, None)


_hashing = threading.BoundedSemaphore(1)
_ficticio = {}


def _con_semaforo(funcion, *args):
    if not _hashing.acquire(timeout=15):
        raise Ocupado()
    try:
        return funcion(*args)
    finally:
        _hashing.release()


def calcular_hash(clave):
    return _con_semaforo(generate_password_hash, clave)


def comprobar_hash(hash_guardado, clave):
    return _con_semaforo(check_password_hash, hash_guardado, clave)


def hash_ficticio():
    """Para usuarios que no existen se comprueba igualmente un hash: mismo tiempo de respuesta."""
    if "h" not in _ficticio:
        _ficticio["h"] = generate_password_hash(secrets.token_hex(16))
    return _ficticio["h"]


def clave_secreta(ruta):
    """Clave de firma de las cookies: aleatoria, persistente (las sesiones sobreviven a un reinicio)
    y solo legible por el usuario del servicio. Nunca va al repositorio."""
    ruta = Path(ruta)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(ruta, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(secrets.token_hex(32))
    except FileExistsError:
        pass
    os.chmod(ruta, 0o600)
    clave = ruta.read_text().strip()
    if len(clave) < 32:
        raise RuntimeError(f"La clave secreta de {ruta} es demasiado corta")
    return clave


def _validar(datos, registro):
    if not isinstance(datos, dict):
        return None, "Envía un JSON con «usuario» y «contrasena»."
    nombre, clave = datos.get("usuario"), datos.get("contrasena")
    if not isinstance(nombre, str) or not isinstance(clave, str):
        return None, "Escribe tu nombre de usuario y tu contraseña."
    nombre = nombre.strip()
    if registro:
        if not NOMBRE.fullmatch(nombre):
            return None, "El nombre de usuario debe tener entre 3 y 32 caracteres: letras sin tilde, números, punto, guion o guion bajo."
        if not MIN_CLAVE <= len(clave) <= MAX_CLAVE:
            return None, f"La contraseña debe tener entre {MIN_CLAVE} y {MAX_CLAVE} caracteres."
        if datos.get("confirmar") != clave:
            return None, "Las dos contraseñas no coinciden."
    elif not 1 <= len(nombre) <= 64 or not 1 <= len(clave) <= MAX_CLAVE:
        return None, "Usuario o contraseña incorrectos."
    return (nombre, clave), None


def instalar(app, ruta_db, ruta_secreto=None, al_inhabilitar=None):
    """Configura la sesión y añade las rutas /api/auth/* y la protección de todas las demás."""
    ruta_secreto = ruta_secreto or os.environ.get("ARCO_SECRETO_RUTA") or Path(ruta_db).parent / "secreto_sesiones"
    app.secret_key = clave_secreta(ruta_secreto)
    app.config.update(SESSION_COOKIE_NAME="arco_sesion", SESSION_COOKIE_HTTPONLY=True,
                      SESSION_COOKIE_SAMESITE="Strict",
                      SESSION_COOKIE_SECURE=os.environ.get("ARCO_COOKIE_SEGURA") == "1",
                      PERMANENT_SESSION_LIFETIME=timedelta(hours=12))
    # Caché de «este id con esta generación sigue siendo válido»: evita abrir SQLite en cada petición
    # (la espera larga de /api/estado llega a 4 por segundo mientras la IA escribe). Solo este proceso
    # cambia sesion_gen, y al hacerlo borra la entrada; aun así cada entrada caduca a los 30 s.
    validas, validas_lock = {}, threading.Lock()

    def invalidar(uid):
        with validas_lock:
            validas.pop(uid, None)
        if al_inhabilitar is not None:
            al_inhabilitar(uid)

    def usuario_de(uid, gen):
        ahora = time.monotonic()
        with validas_lock:
            v = validas.get(uid)
        if v and v[0] == gen and ahora - v[2] < 30:
            return dict(v[1])
        with closing(bd.conectar(ruta_db, solo_lectura=True)) as con:
            fila = con.execute("SELECT id, nombre, sesion_gen, administrador, cambio_clave FROM usuarios "
                               "WHERE id = ? AND desactivado = 0", (uid,)).fetchone()
        if not fila or fila["sesion_gen"] != gen:
            return None
        with validas_lock:
            if len(validas) > 1000:
                validas.clear()
            usuario = {"id": uid, "nombre": fila["nombre"], "administrador": bool(fila["administrador"]),
                       "cambio_clave": bool(fila["cambio_clave"])}
            validas[uid] = (gen, usuario, ahora)
        return dict(usuario)

    por_nombre = Limitador(FALLOS_POR_NOMBRE, VENTANA)
    global_ = Limitador(FALLOS_GLOBALES, VENTANA)
    registros = Limitador(REGISTROS_POR_HORA, 3600)

    def token_csrf():
        if "csrf" not in session:
            session["csrf"] = secrets.token_urlsafe(32)
        return session["csrf"]

    def abrir_sesion(usuario_id, nombre, gen, administrador=False):
        session.clear()                       # nada de la sesión anterior sobrevive (fijación de sesión)
        session.permanent = True
        session.update(uid=usuario_id, gen=gen, csrf=secrets.token_urlsafe(32))
        return jsonify(usuario=nombre, csrf=session["csrf"], administrador=bool(administrador))

    @app.before_request
    def proteger():
        g.usuario = None
        ruta = request.path
        # 1. CSRF en todo lo que cambia algo (también en /api/auth/*)
        if request.method not in METODOS_SEGUROS:
            origen = request.headers.get("Origin")
            if origen and origen.split("://", 1)[-1] != request.host:
                return jsonify(error="Origen no permitido."), 403
            enviado = request.headers.get("X-CSRF-Token", "")
            if not enviado or not hmac.compare_digest(enviado, session.get("csrf", "")):
                return jsonify(error="La sesión ha caducado. Recarga la página.", motivo="csrf"), 403
        # 2. ¿quién es? (la cookie solo dice un id; la base de datos confirma que sigue valiendo)
        uid = session.get("uid")
        if uid is not None:
            g.usuario = usuario_de(uid, session.get("gen"))
            if g.usuario is None:
                session.clear()
        # 3. todo lo privado exige sesión
        if g.usuario is None and not (ruta == "/" or ruta.startswith(PUBLICAS)):
            if ruta.startswith("/api/"):
                return jsonify(error="Inicia sesión para continuar.", motivo="sin_sesion"), 401
            return redirect("/entrar")

    @app.get("/api/auth/yo")
    def yo():
        return jsonify(usuario=g.usuario["nombre"] if g.usuario else None, csrf=token_csrf(),
                       administrador=bool(g.usuario and g.usuario["administrador"]),
                       cambio_clave=bool(g.usuario and g.usuario["cambio_clave"]))

    @app.post("/api/auth/registro")
    def registrar():
        validos, error = _validar(request.get_json(silent=True), registro=True)
        if error:
            return jsonify(error=error), 400
        if registros.espera("todos"):
            return jsonify(error="Se han creado muchas cuentas en la última hora. Inténtalo más tarde."), 429
        nombre, clave = validos
        if nombre.lower() == "admin":
            return jsonify(error="Ese nombre está reservado."), 409
        with closing(bd.conectar(ruta_db, solo_lectura=True)) as con:
            if con.execute("SELECT 1 FROM usuarios WHERE nombre = ?", (nombre,)).fetchone():
                return jsonify(error="Ese nombre de usuario ya existe."), 409
        try:
            hash_nuevo = calcular_hash(clave)
        except Ocupado:
            return jsonify(error="El servidor está ocupado. Inténtalo en unos segundos."), 503
        try:
            with closing(bd.conectar(ruta_db)) as con, con:
                usuario_id = bd.crear_usuario(con, nombre, hash_nuevo, time.time())
        except sqlite3.IntegrityError:          # dos registros simultáneos con el mismo nombre
            return jsonify(error="Ese nombre de usuario ya existe."), 409
        registros.anotar("todos")
        return abrir_sesion(usuario_id, nombre, 0), 201

    @app.post("/api/auth/entrar")
    def entrar():
        validos, error = _validar(request.get_json(silent=True), registro=False)
        if error:
            return jsonify(error=error), 400
        nombre, clave = validos
        clave_limite = nombre.lower()
        espera = max(por_nombre.espera(clave_limite), global_.espera("todos"))
        if espera:
            return jsonify(error=f"Demasiados intentos fallidos. Espera {max(1, round(espera / 60))} min y vuelve a probar.",
                           motivo="bloqueado", espera_s=espera), 429
        with closing(bd.conectar(ruta_db, solo_lectura=True)) as con:
            fila = con.execute("SELECT id, nombre, hash, sesion_gen, administrador FROM usuarios "
                               "WHERE nombre = ? AND desactivado = 0", (nombre,)).fetchone()
        try:
            correcta = comprobar_hash(fila["hash"] if fila else hash_ficticio(), clave) and fila is not None
        except Ocupado:
            return jsonify(error="El servidor está ocupado. Inténtalo en unos segundos."), 503
        if not correcta:
            por_nombre.anotar(clave_limite)
            global_.anotar("todos")
            return jsonify(error="Usuario o contraseña incorrectos."), 401
        por_nombre.olvidar(clave_limite)
        with closing(bd.conectar(ruta_db)) as con, con:
            con.execute("UPDATE usuarios SET ultimo_acceso = ? WHERE id = ?", (time.time(), fila["id"]))
        return abrir_sesion(fila["id"], fila["nombre"], fila["sesion_gen"], fila["administrador"])

    @app.post("/api/auth/salir")
    def salir():
        if g.usuario:
            with closing(bd.conectar(ruta_db)) as con, con:
                con.execute("UPDATE usuarios SET sesion_gen = sesion_gen + 1 WHERE id = ?", (g.usuario["id"],))
            invalidar(g.usuario["id"])
        session.clear()
        return jsonify(ok=True, csrf=token_csrf())

    @app.post("/api/auth/eliminar")
    def eliminar():
        if not g.usuario or g.usuario["administrador"]:
            return jsonify(error="Esta cuenta no se puede eliminar aquí."), 403
        datos = request.get_json(silent=True) or {}
        if not isinstance(datos, dict) or datos.get("confirmar") != g.usuario["nombre"]:
            return jsonify(error="Escribe el nombre de tu cuenta para confirmar."), 400
        uid = g.usuario["id"]
        error = validar_clave(uid, datos.get("contrasena"))
        if error is not None:
            return error
        with closing(bd.conectar(ruta_db)) as con, con:
            bd.borrar_usuario(con, uid)
        invalidar(uid)
        session.clear()
        return jsonify(ok=True)

    def validar_clave(uid, clave):
        if not isinstance(clave, str) or not 1 <= len(clave) <= MAX_CLAVE:
            return jsonify(error="Introduce la contraseña actual."), 400
        etiqueta = f"verificar:{uid}"
        if por_nombre.espera(etiqueta):
            return jsonify(error="Demasiados intentos. Espera antes de volver a probar."), 429
        with closing(bd.conectar(ruta_db, solo_lectura=True)) as con:
            fila = con.execute("SELECT hash FROM usuarios WHERE id = ? AND desactivado = 0", (uid,)).fetchone()
        try:
            correcta = fila and comprobar_hash(fila["hash"], clave)
        except Ocupado:
            return jsonify(error="Servidor ocupado. Vuelve a intentarlo."), 503
        if not correcta:
            por_nombre.anotar(etiqueta)
            return jsonify(error="Contraseña incorrecta."), 403
        por_nombre.olvidar(etiqueta)
        return None

    return {"por_nombre": por_nombre, "global": global_, "registros": registros,
            "invalidar": invalidar, "validar_clave": validar_clave, "abrir_sesion": abrir_sesion}
