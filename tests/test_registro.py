"""Hilo 3: registro en SQLite (único escritor) y lectura de solo lectura para la web."""
import queue
import sqlite3
import threading
import time

from arco import registro
from arco.estado import Estado
from arco.hilos import hilo_respuestas


class LedFalso:
    is_lit = False

    def on(self):
        self.is_lit = True

    def off(self):
        self.is_lit = False


def test_guarda_respuestas_pulsaciones_y_medidas(tmp_path):
    ruta = tmp_path / "arco.db"
    cola, info = queue.Queue(), {}
    hilo = threading.Thread(target=registro.hilo_registro, args=(cola, ruta),
                            kwargs={"sesion": "s1", "periodo": 0.2, "estado_registro": info})
    hilo.start()
    cola.put(("respuesta", {"pregunta": "¿Qué es la TLB?", "origen": "web", "tema": None, "estado": "ok",
                            "modo": "ollama", "fuentes": [{"titulo": "TLB"}], "espera_s": 1.5, "total_s": 25.0,
                            "medidas": {"tokens": 120, "tokens_por_segundo": 5.1, "limite": True}}))
    cola.put(("pulsacion", True))
    cola.put(("pulsacion", False))
    time.sleep(0.5)                       # al menos una muestra periódica
    cola.put(None)
    hilo.join(3)
    assert not hilo.is_alive() and info["activo"] and info["escrituras"] >= 4
    r = registro.resumen(ruta, "s1")
    assert r["sesion"]["n"] == 1 and r["sesion"]["ok"] == 1 and r["sesion"]["limite"] == 1
    assert r["sesion"]["pulsaciones"] == {"aceptada": 1, "ignorada": 1}
    assert r["ultimas"][0]["pregunta"] == "¿Qué es la TLB?" and r["ultimas"][0]["tokens_s"] == 5.1
    assert len(r["serie"]) >= 1


def test_sin_base_de_datos_arco_sigue(tmp_path):
    """Si no se puede abrir (ruta imposible), el hilo consume la cola igualmente y lo dice."""
    malo = tmp_path / "un_fichero"
    malo.write_text("no soy una carpeta")
    cola, info = queue.Queue(), {}
    hilo = threading.Thread(target=registro.hilo_registro, args=(cola, malo / "arco.db"),
                            kwargs={"estado_registro": info})
    hilo.start()
    for _ in range(50):
        cola.put(("pulsacion", True))
    cola.put(None)
    hilo.join(3)
    assert not hilo.is_alive() and info["activo"] is False and info["motivo"]
    assert cola.empty()


def test_la_web_lee_mientras_el_hilo_escribe(tmp_path):
    """Lectores de solo lectura y un escritor a la vez (modo WAL): nadie se bloquea ni falla."""
    ruta = tmp_path / "arco.db"
    cola = queue.Queue()
    hilo = threading.Thread(target=registro.hilo_registro, args=(cola, ruta), kwargs={"periodo": 0.05})
    hilo.start()
    time.sleep(0.2)
    errores = []

    def leer():
        for _ in range(40):
            try:
                registro.resumen(ruta)
            except sqlite3.Error as e:
                errores.append(e)
    lectores = [threading.Thread(target=leer) for _ in range(3)]
    for t in lectores:
        t.start()
    for i in range(200):
        cola.put(("pulsacion", i % 2 == 0))
    for t in lectores:
        t.join(10)
    cola.put(None)
    hilo.join(5)
    assert errores == []
    assert sum(registro.resumen(ruta)["sesion"]["pulsaciones"].values()) == 200


def test_hilo_de_respuestas_manda_cada_respuesta_al_registro():
    estado, entrada, salida = Estado(), queue.Queue(), queue.Queue()
    pid = estado.nueva_pregunta("¿Qué es la caché?", "web")
    h = threading.Thread(target=hilo_respuestas, args=(entrada, estado, LedFalso(), salida))
    h.start()
    entrada.put(("empieza", pid, {"modo": "simulado", "fuentes": [{"tema": "memoria_cache", "titulo": "Para qué sirve la caché"}]}))
    entrada.put(("trozo", pid, "La caché..."))
    entrada.put(("fin", pid, None))
    entrada.put(None)
    h.join(3)
    tipo, dato = salida.get(timeout=1)
    assert tipo == "respuesta" and dato["pregunta"] == "¿Qué es la caché?" and dato["estado"] == "ok"
    assert dato["fuentes"][0]["titulo"] == "Para qué sirve la caché" and dato["espera_s"] is not None
    assert dato["tema"] == "memoria_cache"      # pregunta libre: se guarda el tema del primer apunte
