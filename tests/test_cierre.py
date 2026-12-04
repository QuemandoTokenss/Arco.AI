"""Cierre real del programa completo (python -m arco) con señales.

Comprueba de verdad: código de salida, mensaje de cierre, que el proceso IA ha
terminado y que no queda ningún proceso hijo. Funciona en Linux (como la Pi).
"""
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import psutil
import pytest

from conftest import _OllamaFalso, sesion_http

RAIZ = Path(__file__).resolve().parent.parent
pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="señales POSIX")


def arrancar(puerto, ia_url="simulado", heredar_sigint_ignorado=False):
    entorno = dict(os.environ, ARCO_SIMULAR="1", ARCO_IA_URL=ia_url, ARCO_IA_PRUEBAS="1", ARCO_PUERTO=str(puerto),
                   PYTHONUNBUFFERED="1")
    comando = [sys.executable, "-m", "arco"]
    if heredar_sigint_ignorado:
        comando = ["sh", "-c", 'trap "" INT; exec "$@"', "arco", *comando]
    proc = subprocess.Popen(comando, cwd=RAIZ, env=entorno,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            start_new_session=True)  # su propio grupo, como en una terminal
    for _ in range(60):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{puerto}/api/auth/yo", timeout=1)
            break
        except OSError:
            time.sleep(0.2)
    hijos = psutil.Process(proc.pid).children(recursive=True)
    assert hijos, "el proceso IA debería existir"
    return proc, hijos


def comprobar_cierre(proc, hijos, limite=10):
    salida, _ = proc.communicate(timeout=limite)
    assert proc.returncode == 0, salida
    assert "Cierre: hilos terminados" in salida and "LED apagado" in salida, salida
    for h in hijos:
        try:
            assert not h.is_running() or h.status() == psutil.STATUS_ZOMBIE, f"queda vivo {h.pid}"
        except psutil.NoSuchProcess:
            pass  # El proceso puede desaparecer entre is_running() y status().
    return salida


def test_sigterm_como_el_script_de_arranque():
    proc, hijos = arrancar(5181)
    proc.send_signal(signal.SIGTERM)
    salida = comprobar_cierre(proc, hijos)
    assert "proceso IA terminado (código 0)" in salida


def test_ctrl_c_llega_a_todo_el_grupo():
    """Ctrl+C en una terminal envía SIGINT al grupo entero (también al proceso IA)."""
    proc, hijos = arrancar(5182, heredar_sigint_ignorado=True)
    try:
        os.killpg(proc.pid, signal.SIGINT)
        salida = comprobar_cierre(proc, hijos)
        assert "Traceback" not in salida
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.communicate(timeout=12)      # el proceso IA no muere con un error a medias


def test_cierre_con_una_respuesta_en_marcha():
    class Lento(_OllamaFalso):
        trozos = [f"palabra{i} " for i in range(200)]
        retardo = 0.1                      # 20 s de respuesta
    ollama = ThreadingHTTPServer(("127.0.0.1", 0), Lento)
    threading.Thread(target=ollama.serve_forever, daemon=True).start()
    proc = None
    try:
        proc, hijos = arrancar(5183, f"http://127.0.0.1:{ollama.server_port}")
        peticion = urllib.request.Request("http://127.0.0.1:5183/api/preguntar", method="POST",
                                          data=b'{"texto": "\\u00bfQu\\u00e9 es la cach\\u00e9?"}',
                                          headers={"Content-Type": "application/json"})
        sesion_http("http://127.0.0.1:5183")(peticion, timeout=5)
        time.sleep(1.5)                    # ya está escribiendo
        inicio = time.monotonic()
        proc.send_signal(signal.SIGTERM)
        comprobar_cierre(proc, hijos)
        assert time.monotonic() - inicio < 8
    finally:
        if proc is not None and proc.poll() is None:   # si algo falla antes, no dejar el servidor huérfano
            proc.kill()
        ollama.shutdown()


def test_puerto_ocupado_devuelve_error_y_libera_recursos():
    with socket.create_server(("127.0.0.1", 0)) as ocupado:
        entorno = dict(os.environ, ARCO_SIMULAR="1", ARCO_IA_URL="simulado",
                       ARCO_PUERTO=str(ocupado.getsockname()[1]))
        proceso = subprocess.run([sys.executable, "-m", "arco"], cwd=RAIZ, env=entorno,
                                 capture_output=True, text=True, timeout=10)
    assert proceso.returncode != 0
    assert "Cierre: hilos terminados" in proceso.stdout
    assert "proceso IA terminado (código 0)" in proceso.stdout


def test_caida_de_p2_libera_la_cola_y_rechaza_nuevas_preguntas():
    import json
    from urllib.error import HTTPError

    class Silencioso(_OllamaFalso):
        mudo = 30

    puerto = 5186
    ollama = ThreadingHTTPServer(("127.0.0.1", 0), Silencioso)
    hilo = threading.Thread(target=ollama.serve_forever, daemon=True)
    hilo.start()
    proc, hijos = arrancar(puerto, f"http://127.0.0.1:{ollama.server_port}")
    url = f"http://127.0.0.1:{puerto}"
    peticion = urllib.request.Request(url + "/api/preguntar", data=b'{"texto":"Que es la TLB"}',
                                      headers={"Content-Type": "application/json"})
    abrir = sesion_http(url)
    try:
        with abrir(peticion, timeout=5) as r:
            assert r.status == 200
        with abrir("/api/metricas", timeout=2) as r:
            procesos = json.load(r)["procesos"]
        pid_ia, = next(proceso["pids"] for proceso in procesos if proceso["id"] == "ia")
        psutil.Process(pid_ia).kill()
        limite = time.monotonic() + 6
        while time.monotonic() < limite:
            with abrir("/api/estado", timeout=2) as r:
                vista = json.load(r)
            if vista["ia_detenida"]:
                break
            time.sleep(0.05)
        assert vista["ia_detenida"] and not vista["motor"]["ok"]
        assert vista["pendientes"] == 0 and not vista["led"]
        assert any(m["estado"] == "error" for m in vista["mensajes"] if m["rol"] == "ia")
        with pytest.raises(HTTPError) as fallo:
            abrir(peticion, timeout=2)
        assert fallo.value.code == 503
    finally:
        proc.terminate()
        comprobar_cierre(proc, hijos)
        ollama.shutdown()
        ollama.server_close()
