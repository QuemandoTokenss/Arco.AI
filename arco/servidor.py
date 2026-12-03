"""Rutas de la web (Flask). Se ejecuta en el hilo principal del proceso 1.

Seguridad (la web solo escucha en 127.0.0.1, dentro de la propia placa):
  - Cabeceras: CSP sin scripts externos ni en línea, nosniff, sin marcos, sin referer.
  - Solo se aceptan peticiones con Host local (evita ataques de «DNS rebinding»).
  - Cuerpos de 16 KB como mucho; preguntas de 1 a 500 caracteres; temas validados.
  - Errores de /api siempre en JSON y en español, sin trazas internas.
  - Como mucho 8 esperas largas a la vez: nadie puede agotar los hilos de Flask.
"""
import os
import re
import threading
from pathlib import Path

from flask import Flask, g, jsonify, redirect, request, send_from_directory
from werkzeug.exceptions import HTTPException

from . import VERSION, administracion, aprendizaje, bd, cuentas, metricas, registro as registro_db, termica
from .estado import ColaLlena, EquipoCaliente, PreguntaDuplicada, ProcesoIADetenido, TelemetriaBloqueada
from .hardware import MANTENER_PULSADOR, modelo_placa, simular_pulsacion
from .hilos import lanzar_repaso

ESTATICOS = Path(__file__).parent / "static"
MAX_LONGITUD = 500
MAX_ESPERAS = 8
CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
       "font-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; "
       "frame-ancestors 'none'")


def hosts_permitidos():
    host = os.environ.get("ARCO_HOST", "127.0.0.1")
    if host in ("0.0.0.0", "::"):
        return None                       # se ha decidido escuchar en todas: no se filtra
    extra = [h.strip() for h in os.environ.get("ARCO_HOSTS", "").split(",") if h.strip()]
    return {"localhost", "127.0.0.1", "[::1]", host, *extra}


def grados(valor):
    """82.4 -> «82,4»; 70.0 -> «70» (formato español)."""
    if valor is None:
        return "?"
    return f"{valor:.1f}".replace(".", ",").removesuffix(",0")


def rechazo(error, estado):
    """Respuesta clara cuando no se puede aceptar otra pregunta."""
    if isinstance(error, ProcesoIADetenido):
        return jsonify(error=str(error), motivo="ia_detenida"), 503
    if isinstance(error, TelemetriaBloqueada):
        return jsonify(error=str(error), motivo="telemetria_bloqueada"), 503
    if isinstance(error, EquipoCaliente):
        t = estado.foto()["termica"]
        return jsonify(error=f"La Raspberry está a {grados(t.get('temperatura'))} °C. Para no forzarla, ARCO.AI "
                             f"no responde hasta que baje de {grados(t.get('reanuda'))} °C. Tu pregunta sigue escrita.",
                       motivo="enfriando"), 503
    return jsonify(error=f"Ya hay {estado.max_pendientes} preguntas esperando. Espera a que termine alguna.",
                   motivo="cola_llena"), 429


def crear_app(estado, cola_preguntas, biblioteca, pulsador=None, simulado=False, pines=(17, 27), pid_ia=None,
              aviso_gpio=None, registro=None, comprobacion=None, ruta_db=None, pulsador_extra=None,
              pines_extra=(23, 22), aviso_modulo_extra=None, al_fallar_test=None):
    app = Flask(__name__, static_folder=str(ESTATICOS), static_url_path="/static")
    ruta_db = ruta_db or (registro[0] if registro else registro_db.RUTA)
    bd.migrar(ruta_db, biblioteca)        # esquema y banco de preguntas al día; nunca borra datos
    app.config["MAX_CONTENT_LENGTH"] = 16 * 1024
    preguntas = biblioteca.todas_las_preguntas()
    permitidos = hosts_permitidos()
    esperas = threading.BoundedSemaphore(MAX_ESPERAS)
    modulos = [{"numero": 1, "pin_led": pines[0], "pin_pulsador": pines[1]}]
    if pulsador_extra is not None:
        modulos.append({"numero": 2, "pin_led": pines_extra[0], "pin_pulsador": pines_extra[1]})

    @app.before_request
    def solo_local():
        if permitidos is not None and request.host.rsplit(":", 1)[0] not in permitidos \
                and request.host not in permitidos:
            return jsonify(error="Host no permitido."), 403

    app.limitadores = cuentas.instalar(app, ruta_db, al_inhabilitar=estado.olvidar_usuario)
    administracion.instalar(app, ruta_db, app.limitadores, ESTATICOS, estado)
    aprendizaje.instalar(app, ruta_db, al_fallar_test)

    @app.before_request
    def anotar_usuario_activo():
        if g.get("usuario") and not g.usuario["administrador"]:
            estado.marcar_activo(g.usuario["id"])    # dueño de las pulsaciones del botón físico

    def uid():
        return g.usuario["id"]

    @app.after_request
    def cabeceras(respuesta):
        respuesta.headers["Content-Security-Policy"] = CSP
        respuesta.headers["X-Content-Type-Options"] = "nosniff"
        respuesta.headers["X-Frame-Options"] = "DENY"
        respuesta.headers["Referrer-Policy"] = "no-referrer"
        if request.path.startswith("/api/"):
            respuesta.headers["Cache-Control"] = "no-store"
        return respuesta

    @app.errorhandler(HTTPException)
    def error_http(error):
        if not request.path.startswith("/api/"):
            return error
        mensajes = {404: "Esa ruta no existe.", 405: "Método no permitido.",
                    413: "La petición es demasiado grande."}
        return jsonify(error=mensajes.get(error.code, error.name)), error.code

    @app.errorhandler(Exception)
    def error_interno(error):
        app.logger.exception("Error no previsto")
        return jsonify(error="Error interno del servidor de ARCO.AI. Mira la consola."), 500

    @app.get("/")
    def inicio():
        if not g.usuario:
            return redirect("/entrar")
        if g.usuario["administrador"]:
            return redirect("/admin")
        return send_from_directory(ESTATICOS, "index.html")

    @app.get("/entrar")
    def pantalla_entrar():
        if g.usuario:
            return redirect("/")
        return send_from_directory(ESTATICOS, "entrar.html")

    @app.get("/api/sistema")
    def sistema():
        """Datos para la secuencia de arranque de la web."""
        placa = modelo_placa()
        return jsonify(version=VERSION, temas=len(biblioteca.temas), apartados=len(biblioteca.fragmentos),
                       apartados_alud=sum(f.fuente.startswith("ALUD") for f in biblioteca.fragmentos),
                       placa=placa,
                       preguntas=len(preguntas), simulado=simulado,
                       pin_led=pines[0], pin_pulsador=pines[1],
                       modulos_pulsador=modulos, aviso_modulo_extra=aviso_modulo_extra,
                       mantener_pulsador_s=MANTENER_PULSADOR,
                       sensor=termica.leer_temperatura() is not None,
                       sensor_simulado=os.environ.get("ARCO_SENSOR_SIMULADO") == "1",
                       sensor_obligatorio=estado.sensor_obligatorio,
                       termica={"pausa": termica.PAUSA, "reanuda": termica.REANUDA, "corte": termica.CORTE},
                       max_pendientes=estado.max_pendientes, aviso_gpio=aviso_gpio)

    @app.post("/api/comprobar")
    def comprobar():
        """Pide al proceso IA que vuelva a comprobar si Ollama responde."""
        if estado.foto()["ia_detenida"]:
            return jsonify(error="El proceso IA se detuvo. Reinicia ARCO.AI."), 503
        if comprobacion is None:
            cola_preguntas.put("comprobar")
        else:
            comprobacion.set()
        return jsonify(ok=True)

    @app.post("/api/cancelar/<int:pid>")
    def cancelar(pid):
        datos = request.get_json(silent=True)
        if not isinstance(datos, dict) or not isinstance(datos.get("sesion"), str):
            return jsonify(error="Falta la sesión actual de ARCO.AI."), 400
        if not estado.solicitar_cancelacion(pid, datos["sesion"], usuario=uid()):
            return jsonify(error="La respuesta ya no está en curso."), 409
        return jsonify(ok=True), 202

    @app.get("/api/temas")
    def temas():
        return jsonify([{"id": t.id, "titulo": t.titulo, "resumen": t.resumen,
                         "preguntas": t.preguntas[:3], "num_preguntas": len(t.preguntas),
                         "apartados": [f.titulo for f in biblioteca.fragmentos if f.tema == t.id]}
                        for t in biblioteca.temas.values()])

    @app.get("/api/apunte")
    def apunte():
        """El apartado completo de los apuntes, para que el alumno consulte la fuente."""
        tema, titulo = request.args.get("tema"), request.args.get("titulo")
        for f in biblioteca.fragmentos:
            if f.tema == tema and f.titulo == titulo:
                return jsonify(f.para_web() | {"texto": f.texto})
        return jsonify(error="Ese apartado no está en los apuntes."), 404

    @app.post("/api/preguntar")
    def preguntar():
        datos = request.get_json(silent=True)
        if not isinstance(datos, dict) or not isinstance(datos.get("texto"), str):
            return jsonify(error="Envía un JSON con el campo «texto»."), 400
        texto = " ".join(datos["texto"].split())     # sin saltos ni espacios repetidos
        if not texto or len(texto) > MAX_LONGITUD:
            return jsonify(error=f"La pregunta debe tener entre 1 y {MAX_LONGITUD} caracteres."), 400
        detalle = bool(datos.get("detalle"))
        try:
            pid = estado.nueva_pregunta(texto, "web", detalle, evitar_duplicado=True, usuario=uid())
        except PreguntaDuplicada as error:
            return jsonify(id=error.args[0])
        except (ColaLlena, EquipoCaliente, ProcesoIADetenido, TelemetriaBloqueada) as error:
            return rechazo(error, estado)
        cola_preguntas.put((pid, texto, detalle, None, "web", uid()))   # el usuario separa el contexto del chat
        return jsonify(id=pid)

    @app.post("/api/repaso")
    def repaso():
        if not preguntas:
            return jsonify(error="No hay preguntas de repaso en los apuntes."), 404
        datos = request.get_json(silent=True)
        tema = datos.get("tema") if isinstance(datos, dict) else None
        if tema is not None and (not isinstance(tema, str) or tema not in biblioteca.temas):
            return jsonify(error="Ese tema no existe."), 400
        try:
            return jsonify(id=lanzar_repaso(estado, cola_preguntas, preguntas, "repaso", tema, usuario=uid()))
        except (ColaLlena, EquipoCaliente, ProcesoIADetenido, TelemetriaBloqueada) as error:
            return rechazo(error, estado)

    @app.get("/api/estado")
    def ver_estado():
        desde = request.args.get("desde", 0, type=int)
        esperar = min(request.args.get("esperar", 0, type=float), 25.0)
        sesion = request.args.get("sesion")
        if sesion is not None and sesion != estado.sesion:
            desde, esperar = 0, 0
        if esperar > 0 and esperas.acquire(blocking=False):   # espera larga: contesta en cuanto cambia algo
            try:
                estado.esperar_cambio(desde, esperar)
            finally:
                esperas.release()
        datos = estado.foto(desde=desde, usuario=uid(), control_test=request.args.get("control_test"))
        datos["simulado"] = simulado
        datos["usuario"] = g.usuario["nombre"]
        return jsonify(datos)

    @app.post("/api/tests/pulsador")
    def control_test():
        datos = request.get_json(silent=True)
        if not isinstance(datos, dict):
            return jsonify(error="Falta la ventana del test."), 400
        vista, accion = datos.get("vista"), datos.get("accion")
        if not isinstance(vista, str) or not re.fullmatch(r"[a-f0-9]{32}", vista) or accion not in (
            "activar", "renovar", "salir"
        ):
            return jsonify(error="Control del pulsador no válido."), 400
        if not estado.configurar_control_test(uid(), vista, accion):
            return jsonify(error="El pulsador ya no está asociado a este test."), 409
        return jsonify(ok=True)

    @app.get("/api/historial")
    def historial():
        """Resumen de la base de datos SQLite (lo escribe el hilo de registro; aquí solo se lee)."""
        if registro is None:
            return jsonify(activo=False, motivo="Registro no configurado.")
        ruta, info = registro
        try:
            datos = registro_db.resumen(ruta, info.get("sesion"), usuario=uid())
        except Exception as error:   # base de datos bloqueada o dañada: la web sigue
            return jsonify(activo=False, motivo=f"No se puede leer la base de datos: {error}")
        return jsonify(activo=info.get("activo", False), motivo=info.get("motivo"),
                       escrituras=info.get("escrituras", 0), datos=datos)

    @app.get("/api/metricas")
    def ver_metricas():
        return jsonify(metricas.leer(pid_ia))

    if simulado and pulsador is not None:
        simulaciones = {1: threading.Lock(), 2: threading.Lock()}

        @app.post("/api/simular-pulsador")
        @app.post("/api/simular-pulsador/<int:modulo>")
        def pulsar(modulo=1):
            dispositivo = {1: pulsador, 2: pulsador_extra}.get(modulo)
            if dispositivo is None:
                return jsonify(error="Ese módulo no está configurado."), 404
            cerrojo = simulaciones[modulo]
            if not cerrojo.acquire(blocking=False):
                return jsonify(error="Ya se está simulando una pulsación de ese módulo."), 409
            try:
                estado.poner_usuario_simulacion(modulo, uid())
                datos = request.get_json(silent=True)
                mantener = isinstance(datos, dict) and datos.get("mantener") is True
                simular_pulsacion(dispositivo, mantener)
            finally:
                estado.poner_usuario_simulacion(modulo, None)
                cerrojo.release()
            return jsonify(ok=True)

    return app
