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
