"""Utilidades comunes de las pruebas."""
import json
import os
import tempfile
import select
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

APUNTES = Path(__file__).resolve().parent.parent / "apuntes"
# Las pruebas nunca escriben en la base de datos real del proyecto (datos/arco.db)
os.environ.setdefault("ARCO_DB", str(Path(tempfile.mkdtemp(prefix="arco-pruebas-")) / "arco.db"))


class _OllamaFalso(BaseHTTPRequestHandler):
    """Imita la API de Ollama (/api/tags y /api/chat en streaming). No hay modelo."""
    modelos = ["qwen3:1.7b"]
    trozos = ["<think>esto no", " se muestra</think>", "La caché ", "guarda ", "bloques."]
    rechazar_think = False
    cortar = False      # True: manda dos trozos y cierra sin "done" (streaming interrumpido)
    retardo = 0.0       # segundos entre trozos (respuesta lenta)
    mudo = 0.0          # segundos SIN ENVIAR NADA antes de responder (Ollama bloqueado o cargando)
    mudo_tras_cabeceras = False  # True: manda las cabeceras HTTP y después se calla
    done_reason = "stop"  # "length": se acabaron los tokens (num_predict)
    peticiones = []
    cerradas = []       # momentos en que detectó que el cliente cortó durante el silencio

    def _callar(self):
        """Se calla `mudo` segundos. Devuelve True si el cliente corta la conexión mientras."""
        fin = time.monotonic() + self.mudo
        while time.monotonic() < fin:
            listo, _, _ = select.select([self.connection], [], [], 0.05)
            if listo:
                try:
                    cerrado = self.connection.recv(1, socket.MSG_PEEK) == b""
                except OSError:
                    cerrado = True
                if cerrado:
                    type(self).cerradas.append(time.monotonic())
                    return True
        return False

    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path == "/api/tags":
            self._json(200, {"models": [{"name": m} for m in self.modelos]})
        else:
            self._json(404, {"error": "no existe"})

    def do_POST(self):
        cuerpo = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        type(self).peticiones.append(cuerpo)
        if self.rechazar_think and "think" in cuerpo:
            return self._json(400, {"error": "think value not supported"})
        if cuerpo["model"] not in self.modelos:
            return self._json(404, {"error": f"model '{cuerpo['model']}' not found"})
        if self.mudo and not self.mudo_tras_cabeceras and self._callar():
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson")
        self.end_headers()
        self.wfile.flush()
        if self.mudo and self.mudo_tras_cabeceras and self._callar():
            return
        for i, t in enumerate(self.trozos):
            if self.cortar and i == 2:
                return  # se corta la conexión sin el mensaje final
            try:
                self.wfile.write(json.dumps({"message": {"content": t}, "done": False}).encode() + b"\n")
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                type(self).cliente_cerro = True  # el cliente cerró: Ollama dejaría de generar
                return
            time.sleep(self.retardo)
        final = {"message": {"content": ""}, "done": True, "done_reason": self.done_reason, "eval_count": 40, "eval_duration": 4_000_000_000,
                 "prompt_eval_duration": 500_000_000, "total_duration": 5_000_000_000, "load_duration": 0}
        self.wfile.write(json.dumps(final).encode() + b"\n")

    def _json(self, codigo, datos):
        datos = json.dumps(datos).encode()
        self.send_response(codigo)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(datos)))
        self.end_headers()
        self.wfile.write(datos)


@pytest.fixture
def ollama_falso():
    clase = type("OllamaFalso", (_OllamaFalso,), {"peticiones": [], "cerradas": []})
    servidor = ThreadingHTTPServer(("127.0.0.1", 0), clase)
    threading.Thread(target=servidor.serve_forever, daemon=True).start()
    clase.url = f"http://127.0.0.1:{servidor.server_port}"
    yield clase
    servidor.shutdown()


def con_sesion(cliente, nombre="alumno", clave="clave-de-prueba-1"):
    """Registra (o, si ya existe, inicia sesión) y deja el token CSRF puesto en el cliente de pruebas."""
    cliente.environ_base["HTTP_X_CSRF_TOKEN"] = cliente.get("/api/auth/yo").json["csrf"]
    r = cliente.post("/api/auth/registro", json={"usuario": nombre, "contrasena": clave, "confirmar": clave})
    if r.status_code == 409:
        r = cliente.post("/api/auth/entrar", json={"usuario": nombre, "contrasena": clave})
    assert r.status_code in (200, 201), r.json
    cliente.environ_base["HTTP_X_CSRF_TOKEN"] = r.json["csrf"]
    return cliente


def sesion_http(url, nombre="alumno", clave="clave-de-prueba-1"):
    """Para servidores reales: abre sesión con cookies y devuelve abrir(ruta_o_Request) que añade el CSRF."""
    import http.cookiejar
    import urllib.request
    from urllib.error import HTTPError
    abridor = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    estado = {}

    def abrir(peticion, timeout=5):
        if isinstance(peticion, str):
            peticion = urllib.request.Request(url + peticion if peticion.startswith("/") else peticion)
        if peticion.data is not None and "csrf" in estado:
            peticion.add_header("X-CSRF-Token", estado["csrf"])
        return abridor.open(peticion, timeout=timeout)

    def enviar(ruta, datos):
        return abrir(urllib.request.Request(url + ruta, data=json.dumps(datos).encode(),
                                            headers={"Content-Type": "application/json"}))
    estado["csrf"] = json.load(abrir("/api/auth/yo"))["csrf"]
    try:
        r = enviar("/api/auth/registro", {"usuario": nombre, "contrasena": clave, "confirmar": clave})
    except HTTPError as error:
        if error.code != 409:
            raise
        r = enviar("/api/auth/entrar", {"usuario": nombre, "contrasena": clave})
    estado["csrf"] = json.load(r)["csrf"]
    return abrir
