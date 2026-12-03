"""Rutas de Flask con el cliente de pruebas (sin red ni procesos)."""
import queue
from multiprocessing import Array

import pytest

from arco.biblioteca import Biblioteca
from arco.estado import Cancelaciones, Estado
from arco.hardware import crear_hardware
from arco.servidor import crear_app

from conftest import APUNTES, con_sesion


@pytest.fixture
def entorno():
    estado, cola = Estado(), queue.Queue()
    led, pulsador, _ = crear_hardware(simular=True)
    app = crear_app(estado, cola, Biblioteca(APUNTES), pulsador, simulado=True)
    yield con_sesion(app.test_client()), estado, cola, pulsador
    led.close()
    pulsador.close()


def test_cancelacion_en_cola_respeta_sesion_y_es_idempotente():
    estado = Estado(cancelacion=Cancelaciones(Array("Q", 3)))
    cliente = con_sesion(crear_app(estado, queue.Queue(), Biblioteca(APUNTES)).test_client())
    pid = cliente.post("/api/preguntar", json={"texto": "¿Qué es la TLB?"}).json["id"]
    ruta = f"/api/cancelar/{pid}"
    assert cliente.post(ruta, json={"sesion": "anterior"}).status_code == 409
    assert cliente.post(ruta, json={"sesion": estado.sesion}).status_code == 202
    assert cliente.post(ruta, json={"sesion": estado.sesion}).status_code == 202
    assert estado.foto()["pendientes"] == 1 and estado.cancelacion.solicitada(pid)
    estado.terminar(pid, error="Cancelada")
    assert cliente.post(ruta, json={"sesion": estado.sesion}).status_code == 409


def test_preguntar_mete_en_la_cola(entorno):
    cliente, estado, cola, _ = entorno
    r = cliente.post("/api/preguntar", json={"texto": "  ¿Qué es la TLB?  ", "detalle": True})
    assert r.status_code == 200
    tarea = cola.get_nowait()
    assert tarea[:5] == (r.json["id"], "¿Qué es la TLB?", True, None, "web")
    assert isinstance(tarea[5], int)          # el usuario de la sesión: separa el contexto del chat en la IA
    assert estado.foto()["pendientes"] == 1


@pytest.mark.parametrize("cuerpo", [{}, {"texto": ""}, {"texto": "   "}, {"texto": "x" * 501}, None])
def test_preguntas_no_validas(entorno, cuerpo):
    cliente, _, cola, _ = entorno
    r = cliente.post("/api/preguntar", json=cuerpo) if cuerpo is not None else cliente.post("/api/preguntar", data="no json")
    assert r.status_code == 400 and "error" in r.json
    assert cola.empty()


def test_temas_y_apunte(entorno):
    cliente = entorno[0]
    temas = cliente.get("/api/temas").json
    assert len(temas) == 4 and all(t["preguntas"] for t in temas)
    a = cliente.get("/api/apunte", query_string={"tema": "rendimiento", "titulo": "Ley de Amdahl"}).json
    assert "Speedup" in a["texto"] and "ALUD" in a["fuente"]
    assert cliente.get("/api/apunte", query_string={"tema": "x", "titulo": "y"}).status_code == 404


def test_repaso_por_tema(entorno):
    cliente, estado, cola, _ = entorno
    r = cliente.post("/api/repaso", json={"tema": "memoria_virtual"})
    pid, texto, _, tema, origen, usuario = cola.get_nowait()
    assert origen == "repaso" and isinstance(usuario, int)
    assert tema == "memoria_virtual"
    assert pid == r.json["id"]
    assert texto in Biblioteca(APUNTES).temas["memoria_virtual"].preguntas
    assert estado.foto()["mensajes"][0]["origen"] == "repaso"


def test_estado_y_metricas(entorno):
    cliente = entorno[0]
    e = cliente.get("/api/estado").json
    assert e["simulado"] is True and e["mensajes"] == [] and "version" in e
    m = cliente.get("/api/metricas").json
    assert 0 <= m["cpu"] <= 100 and m["memoria_total_mb"] > 0 and m["cpu_nucleos"]


def test_metricas_de_procesos_reales():
    """La instrumentación mide los procesos de verdad: este, un hijo (el «proceso IA») y Ollama si existe."""
    import multiprocessing as mp
    import os
    import time
    from arco import metricas
    hijo = mp.Process(target=time.sleep, args=(3,))
    hijo.start()
    try:
        metricas.leer(hijo.pid)
        time.sleep(0.2)
        web, ia, ollama = metricas.leer(hijo.pid)["procesos"]
        assert web["id"] == "web" and web["pids"] == [os.getpid()] and web["memoria_mb"] > 0
        assert ia["id"] == "ia" and ia["pids"] == [hijo.pid] and ia["memoria_mb"] > 0
        assert ollama["id"] == "ollama"          # en este equipo no hay Ollama: lista vacía, sin inventar
    finally:
        hijo.terminate()
        hijo.join()
    hijo.join()
    assert metricas.leer(hijo.pid)["procesos"][1]["pids"] == []   # proceso terminado: no se muestra


def test_pulsador_simulado(entorno):
    cliente, _, _, pulsador = entorno
    vistos = []
    pulsador.when_pressed = lambda: vistos.append(1)
    assert cliente.post("/api/simular-pulsador").status_code == 200
    assert vistos == [1]


def test_sin_simulacion_no_hay_ruta_de_pulsador():
    led, pulsador, _ = crear_hardware(simular=True)
    app = crear_app(Estado(), queue.Queue(), Biblioteca(APUNTES), pulsador, simulado=False)
    assert con_sesion(app.test_client()).post("/api/simular-pulsador").status_code in (404, 405)
    led.close()
    pulsador.close()


def test_sistema_para_el_arranque(entorno):
    s = entorno[0].get("/api/sistema").json
    assert (s["temas"], s["simulado"], s["pin_led"], s["pin_pulsador"]) == (4, True, 17, 27)
    assert s["apartados"] > 30 and s["apartados_alud"] == s["apartados"] - 1 and s["preguntas"] > 40 and s["max_pendientes"] == 3
    assert s["termica"] == {"pausa": 75.0, "reanuda": 70.0, "corte": 78.0}


def test_comprobar_pide_al_proceso_ia(entorno):
    cliente, _, cola, _ = entorno
    assert cliente.post("/api/comprobar").status_code == 200
    assert cola.get_nowait() == "comprobar"


def test_cola_llena_responde_429(entorno):
    cliente, estado, cola, _ = entorno
    for i in range(estado.max_pendientes):
        assert cliente.post("/api/preguntar", json={"texto": f"p{i}"}).status_code == 200
    r = cliente.post("/api/preguntar", json={"texto": "una más"})
    assert r.status_code == 429 and r.json["motivo"] == "cola_llena" and "Espera" in r.json["error"]
    assert cliente.post("/api/repaso", json={}).status_code == 429
    assert cola.qsize() == estado.max_pendientes


def test_enfriando_responde_503_con_explicacion(entorno):
    cliente, estado, cola, _ = entorno
    estado.poner_termica({"estado": "enfriando", "temperatura": 82.5, "reanuda": 70.0})
    r = cliente.post("/api/preguntar", json={"texto": "¿Qué es la TLB?"})
    assert r.status_code == 503 and r.json["motivo"] == "enfriando"
    assert "82,5 °C" in r.json["error"] and "70 °C" in r.json["error"]
    assert cola.empty()


def test_estado_incremental(entorno):
    cliente, estado, _, _ = entorno
    cliente.post("/api/preguntar", json={"texto": "a"})
    v = cliente.get("/api/estado").json["version"]
    assert cliente.get(f"/api/estado?desde={v}").json["mensajes"] == []
    estado.anadir(1, "hola")
    cambios = cliente.get(f"/api/estado?desde={v}").json
    assert [m["rol"] for m in cambios["mensajes"]] == ["ia"] and cambios["ids"] == [1]


def test_telemetria_obligatoria_bloquea_admision_y_rearma(entorno):
    cliente, estado, cola, _ = entorno
    estado.sensor_obligatorio = True
    for nombre in ("sin_datos", "sin_sensor", "sin_firmware", "alerta_firmware"):
        estado.poner_termica({"estado": nombre, "temperatura": None})
        for ruta, datos in (("preguntar", {"texto": "¿Qué es la TLB?"}), ("repaso", {})):
            r = cliente.post(f"/api/{ruta}", json=datos)
            assert r.status_code == 503 and r.json["motivo"] == "telemetria_bloqueada"
    assert cola.empty()
    estado.poner_termica({"estado": "ok", "temperatura": 63})
    assert cliente.post("/api/preguntar", json={"texto": "¿Qué es la TLB?"}).status_code == 200


def test_una_pregunta_duplicada_reutiliza_la_peticion_pendiente(entorno):
    cliente, estado, cola, _ = entorno
    ruta = "/api/preguntar"
    a = cliente.post(ruta, json={"texto": "¿Qué es la TLB?"}).json["id"]
    b = cliente.post(ruta, json={"texto": " ¿Qué es la TLB? "}).json["id"]
    assert a == b and cola.qsize() == 1
    c = cliente.post(ruta, json={"texto": "¿Qué es la TLB?", "detalle": True}).json["id"]
    assert c != a and cola.qsize() == 2
    estado.terminar(a)
    d = cliente.post(ruta, json={"texto": "¿Qué es la TLB?"}).json["id"]
    assert d not in (a, c) and cola.qsize() == 3


def test_estado_con_espera_larga(entorno):
    import threading
    import time
    cliente, estado, _, _ = entorno
    v = cliente.get("/api/estado").json["version"]
    threading.Timer(0.3, lambda: estado.poner_led(True)).start()
    t0 = time.monotonic()
    r = cliente.get(f"/api/estado?desde={v}&esperar=10").json
    assert r["led"] is True and r["version"] > v and time.monotonic() - t0 < 3


# ---------------------------------------------------------------- seguridad y robustez de la API
def test_cabeceras_de_seguridad(entorno):
    r = entorno[0].get("/")
    csp = r.headers["Content-Security-Policy"]
    assert "script-src 'self'" in csp and "frame-ancestors 'none'" in csp and "unsafe-eval" not in csp
    assert r.headers["X-Content-Type-Options"] == "nosniff" and r.headers["X-Frame-Options"] == "DENY"
    assert entorno[0].get("/api/estado").headers["Cache-Control"] == "no-store"


def test_host_ajeno_rechazado(entorno):
    """Protección frente a DNS rebinding: una web de fuera no puede hablar con la API local."""
    r = entorno[0].get("/api/estado", headers={"Host": "atacante.example:5000"})
    assert r.status_code == 403
    assert entorno[0].get("/api/estado", headers={"Host": "localhost:5000"}).status_code == 200


def test_cuerpo_demasiado_grande(entorno):
    r = entorno[0].post("/api/preguntar", data="x" * 20000, content_type="application/json")
    assert r.status_code == 413 and "demasiado grande" in r.json["error"]


@pytest.mark.parametrize("cuerpo", [{"texto": 42}, {"texto": ["¿Qué es la TLB?"]}, ["texto"]])
def test_tipos_no_validos(entorno, cuerpo):
    cliente, _, cola, _ = entorno
    assert cliente.post("/api/preguntar", json=cuerpo).status_code == 400 and cola.empty()


@pytest.mark.parametrize("tema", ["tema_desconocido", [], {}])
def test_repaso_con_tema_inexistente(entorno, tema):
    cliente, _, cola, _ = entorno
    r = cliente.post("/api/repaso", json={"tema": tema})
    assert r.status_code == 400 and cola.empty()


def test_rutas_api_inexistentes_en_json(entorno):
    r = entorno[0].get("/api/no-existe")
    assert r.status_code == 404 and r.json["error"] == "Esa ruta no existe."
    assert entorno[0].get("/api/preguntar").status_code == 405


def test_esperas_largas_limitadas(entorno):
    """Con 8 esperas en curso, la novena contesta al momento en vez de ocupar otro hilo."""
    import threading
    import time
    from arco.servidor import MAX_ESPERAS
    cliente, estado, _, _ = entorno
    v = estado.foto()["version"]
    hilos = [threading.Thread(target=cliente.get, args=(f"/api/estado?desde={v}&esperar=3",)) for _ in range(MAX_ESPERAS)]
    for h in hilos:
        h.start()
    time.sleep(0.3)
    t0 = time.monotonic()
    assert cliente.get(f"/api/estado?desde={v}&esperar=3").status_code == 200
    assert time.monotonic() - t0 < 1
    estado.poner_led(True)          # despierta a los ocho
    for h in hilos:
        h.join(5)
    assert not any(h.is_alive() for h in hilos)


def test_gpio_ocupado_no_tumba_arco(monkeypatch):
    """En la Pi, si los GPIO no se pueden abrir (ocupados, sin lgpio), se sigue con simulados y se avisa."""
    from arco import hardware
    original, llamadas = hardware._abrir, []

    def falla_la_primera():
        llamadas.append(1)
        if len(llamadas) == 1:
            raise OSError("GPIO busy")
        return original()
    monkeypatch.setattr(hardware, "_abrir", falla_la_primera)
    led, pulsador, info = hardware.crear_hardware(simular=False)
    assert info["simulado"] is True and "GPIO real no disponible" in info["aviso"] and "GPIO busy" in info["aviso"]
    app = crear_app(Estado(), queue.Queue(), Biblioteca(APUNTES), pulsador, simulado=True, aviso_gpio=info["aviso"])
    assert "GPIO busy" in con_sesion(app.test_client()).get("/api/sistema").json["aviso_gpio"]
    led.close()
    pulsador.close()


def test_historial_lee_la_base_de_datos(tmp_path):
    import threading
    from arco import registro
    ruta, cola, info = tmp_path / "arco.db", queue.Queue(), {}
    h = threading.Thread(target=registro.hilo_registro, args=(cola, ruta), kwargs={"sesion": "s", "estado_registro": info})
    h.start()
    cola.put(("pulsacion", True))
    cola.put(None)
    h.join(3)
    led, pulsador, _ = crear_hardware(simular=True)
    app = crear_app(Estado(), queue.Queue(), Biblioteca(APUNTES), pulsador, simulado=True, registro=(ruta, info))
    r = con_sesion(app.test_client()).get("/api/historial").json
    assert r["activo"] and r["datos"]["sesion"]["pulsaciones"] == {"aceptada": 1}
    led.close()
    pulsador.close()


def test_estado_de_otra_sesion_devuelve_la_foto_completa(entorno):
    cliente, estado, _, _ = entorno
    cliente.get("/api/temas")                 # primera petición con sesión: este alumno pasa a ser el activo
    usuario = estado.usuario_pulsador()
    estado.nueva_pregunta("¿Qué es AMAT?", "web", usuario=usuario)
    foto = cliente.get("/api/estado?sesion=anterior&desde=100&esperar=20").json
    assert foto["sesion"] == estado.sesion
    assert [m["rol"] for m in foto["mensajes"]] == ["alumno", "ia"]
