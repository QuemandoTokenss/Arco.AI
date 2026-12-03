"""Estado compartido: estados de una respuesta, límites, concurrencia y sincronización."""
import threading

import pytest

from arco.estado import MAX_MENSAJES, ColaLlena, EquipoCaliente, Estado


def test_flujo_de_una_respuesta():
    e = Estado()
    pid = e.nueva_pregunta("¿Qué es la TLB?", "web")
    foto = e.foto()
    assert foto["pendientes"] == 1 and foto["mensajes"][1]["estado"] == "en_cola"
    e.empezar(pid, {"modo": "simulado", "fuentes": [{"titulo": "TLB"}]})
    assert e.foto()["mensajes"][1]["estado"] == "activa"            # la IA la ha cogido, aún sin texto
    e.anadir(pid, "Una ")
    e.anadir(pid, "caché. ")
    assert e.foto()["mensajes"][1]["estado"] == "escribiendo"
    assert e.terminar(pid, medidas={"tokens": 3}) is False
    r = e.foto()["mensajes"][1]
    assert (r["estado"], r["texto"], r["medidas"]) == ("ok", "Una caché.", {"tokens": 3})
    assert e.foto()["pendientes"] == 0


def test_error_y_enfriando_quedan_registrados():
    e = Estado()
    a, b = e.nueva_pregunta("a", "web"), e.nueva_pregunta("b", "web")
    e.terminar(a, error="Ollama no responde")
    e.terminar(b, enfriando={"temperatura": 82.0})
    ra, rb = [m for m in e.foto()["mensajes"] if m["rol"] == "ia"]
    assert ra["estado"] == "error" and "Ollama" in ra["error"]
    assert rb["estado"] == "enfriando" and rb["termica"]["temperatura"] == 82.0


def test_la_cola_tiene_limite():
    e = Estado(max_pendientes=2)
    e.nueva_pregunta("a", "web")
    e.nueva_pregunta("b", "web")
    with pytest.raises(ColaLlena):
        e.nueva_pregunta("c", "web")
    assert e.foto()["pendientes"] == 2 and len(e.foto()["mensajes"]) == 4  # no se guardó la rechazada


def test_no_acepta_preguntas_mientras_se_enfria():
    e = Estado()
    e.poner_termica({"estado": "enfriando", "temperatura": 81.0, "reanuda": 70})
    with pytest.raises(EquipoCaliente):
        e.nueva_pregunta("a", "web")
    e.poner_termica({"estado": "ok", "temperatura": 65.0})
    assert e.nueva_pregunta("a", "web") == 1


def test_el_limite_aguanta_hilos_a_la_vez():
    """20 hilos preguntan a la vez con límite 3: entran exactamente 3 (el Lock evita pasarse)."""
    e = Estado(max_pendientes=3)
    aceptadas, rechazadas, lock = [], [], threading.Lock()
    salida = threading.Barrier(20)

    def preguntar():
        salida.wait()
        try:
            pid = e.nueva_pregunta("x", "web")
            with lock:
                aceptadas.append(pid)
        except ColaLlena:
            with lock:
                rechazadas.append(1)

    hilos = [threading.Thread(target=preguntar) for _ in range(20)]
    for h in hilos:
        h.start()
    for h in hilos:
        h.join()
    assert len(aceptadas) == 3 and len(rechazadas) == 17 and e.foto()["pendientes"] == 3


def test_led_y_pulsaciones():
    e = Estado()
    v = e.foto()["version"]
    e.poner_led(True)
    e.poner_led(True)                  # sin cambio real: no sube la versión
    assert e.foto()["led"] is True and e.foto()["version"] == v + 1
    e.registrar_pulsacion(aceptada=False)
    f = e.foto()
    assert f["pulsaciones"] == 1 and f["pulsacion_aceptada"] is False


def test_foto_incremental_solo_lo_que_cambia():
    e = Estado()
    a = e.nueva_pregunta("a", "web")
    e.nueva_pregunta("b", "web")
    v = e.foto()["version"]
    e.anadir(a, "texto")
    f = e.foto(desde=v)
    assert [m["id"] for m in f["mensajes"]] == [a] and f["mensajes"][0]["rol"] == "ia"
    assert f["ids"] == [1, 2]          # sigue diciendo qué preguntas existen


def test_no_guarda_historial_infinito():
    e = Estado()
    for i in range(100):
        e.terminar(e.nueva_pregunta(f"p{i}", "web"))
    assert len(e.foto()["mensajes"]) == MAX_MENSAJES


def test_foto_es_una_copia():
    e = Estado()
    e.nueva_pregunta("x", "web")
    e.foto()["mensajes"][0]["texto"] = "cambiado"
    assert e.foto()["mensajes"][0]["texto"] == "x"


def test_muchos_hilos_a_la_vez_sin_perder_datos():
    """8 hilos escriben y 2 leen a la vez: con el Lock no se pierde ni se repite nada."""
    e = Estado(max_pendientes=100)
    ids, ids_lock = [], threading.Lock()
    parar = threading.Event()

    def escritor():
        for _ in range(400):
            pid = e.nueva_pregunta("hola", "web")
            for trozo in ("a", "b", "c"):
                e.anadir(pid, trozo)
            e.terminar(pid)
            with ids_lock:
                ids.append(pid)

    def lector():
        while not parar.is_set():
            for m in e.foto()["mensajes"]:
                assert m["rol"] in ("alumno", "ia")

    lectores = [threading.Thread(target=lector) for _ in range(2)]
    escritores = [threading.Thread(target=escritor) for _ in range(8)]
    for h in lectores + escritores:
        h.start()
    for h in escritores:
        h.join()
    parar.set()
    for h in lectores:
        h.join()
    assert sorted(ids) == list(range(1, 3201))
    assert all(m["texto"] == "abc" for m in e.foto()["mensajes"] if m["rol"] == "ia")
    assert e.foto()["pendientes"] == 0


def test_espera_larga_despierta_con_un_cambio():
    """La web espera novedades sin preguntar en bucle: el Lock + Condition la despierta."""
    import threading
    import time
    e = Estado()
    v = e.foto()["version"]
    threading.Timer(0.2, lambda: e.registrar_pulsacion(True)).start()
    t0 = time.monotonic()
    assert e.esperar_cambio(v, 5) is True
    assert time.monotonic() - t0 < 2
    assert e.esperar_cambio(e.foto()["version"], 0.1) is False   # sin cambios: vence el plazo
