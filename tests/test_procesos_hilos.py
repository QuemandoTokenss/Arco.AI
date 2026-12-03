"""Proceso IA por las colas, hilos con LED y pulsador simulados, protección térmica y cierre."""
import multiprocessing as mp
import queue
import threading
import time

import pytest

from arco.estado import Cancelaciones, Estado
from arco.hardware import crear_hardware, simular_pulsacion
from arco.hilos import hilo_pulsador, hilo_respuestas, lanzar_repaso
from arco.ia import CANCELADA_EN_COLA, SIN_APUNTES, proceso_ia
from arco.motor import MotorOllama, MotorSimulado
from arco.termica import ALERTA_FIRMWARE, SIN_SENSOR, ProteccionTermica, leer_temperatura

from conftest import APUNTES


# Estos dobles usan funciones locales que no se pueden serializar.
contexto_ia = mp.get_context("fork") if "fork" in mp.get_all_start_methods() else None
pytestmark = pytest.mark.skipif(contexto_ia is None, reason="Los dobles de proceso necesitan fork")


class TermicaFija:
    """Sensor simulado que se puede cambiar desde la prueba (sin archivos)."""
    def __init__(self, valor):
        self.valor = contexto_ia.Value("d", valor)

    def __call__(self):
        return self.valor.value


def recoger(cola, hasta=("fin", "error", "enfriando"), limite=10):
    """Mensajes de UNA pregunta (ignora los avisos de motor y temperatura)."""
    mensajes = []
    while True:
        m = cola.get(timeout=limite)
        if m[0] in ("motor", "termica"):
            continue
        mensajes.append(m)
        if m[0] in hasta:
            return mensajes


_procesos = []


@pytest.fixture(autouse=True)
def limpiar_procesos():
    """Pase lo que pase en la prueba, el proceso IA se para (si no, pytest esperaría para siempre)."""
    yield
    while _procesos:
        p, preguntas, parar = _procesos.pop()
        parar.set()
        preguntas.put(None)
        p.join(timeout=3)
        if p.is_alive():
            p.terminate()
            p.join(timeout=2)


def arrancar_ia(**extra):
    preguntas, respuestas, parar = contexto_ia.Queue(), contexto_ia.Queue(), contexto_ia.Event()
    p = contexto_ia.Process(target=proceso_ia, args=(preguntas, respuestas, str(APUNTES), parar),
                           kwargs=extra)
    p.start()
    _procesos.append((p, preguntas, parar))
    return p, preguntas, respuestas, parar


def esperar_tipo(cola, tipo, limite=10):
    while True:
        m = cola.get(timeout=limite)
        if m[0] == tipo:
            return m


def apagar(p, preguntas, parar):
    parar.set()
    preguntas.put(None)
    p.join(timeout=5)
    assert p.exitcode == 0


# ---------------------------------------------------------------- proceso IA
def test_proceso_ia_simulado_por_las_colas(monkeypatch):
    monkeypatch.delenv("ARCO_IA_URL", raising=False)
    p, preguntas, respuestas, parar = arrancar_ia(termica=ProteccionTermica(lambda: None))
    motor = esperar_tipo(respuestas, "motor")
    assert motor[2]["modo"] == "simulado"
    assert esperar_tipo(respuestas, "termica")[2]["estado"] == "sin_sensor"   # sin sensor: se dice
    preguntas.put("comprobar")
    assert esperar_tipo(respuestas, "motor")[0] == "motor"
    preguntas.put((7, "qué es un fallo de página", False, None))
    mensajes = recoger(respuestas)
    assert mensajes[0][0] == "empieza" and mensajes[0][1] == 7
    assert mensajes[0][2]["fuentes"][0]["titulo"] == "Fallo de página"
    assert mensajes[-1] == ("fin", 7, None)                          # simulado: sin medidas inventadas
    apagar(p, preguntas, parar)


def test_proceso_ia_con_ollama_falso(ollama_falso):
    p, preguntas, respuestas, parar = arrancar_ia(motor=MotorOllama(ollama_falso.url),
                                                  termica=ProteccionTermica(lambda: 50.0))
    assert esperar_tipo(respuestas, "motor")[2]["ok"]
    preguntas.put((1, "qué es la caché", False, None))
    mensajes = recoger(respuestas)
    assert "".join(m[2] for m in mensajes if m[0] == "trozo") == "La caché guarda bloques."
    assert mensajes[-1][0] == "fin" and mensajes[-1][2]["tokens"] == 40
    apagar(p, preguntas, parar)


def test_sin_apuntes_no_se_llama_al_modelo(ollama_falso):
    p, preguntas, respuestas, parar = arrancar_ia(motor=MotorOllama(ollama_falso.url),
                                                  termica=ProteccionTermica(lambda: 50.0))
    esperar_tipo(respuestas, "motor")
    preguntas.put((1, "¿Quién ganó el mundial de fútbol de 2010?", False, None))
    mensajes = recoger(respuestas)
    assert mensajes[0][2] == {"modo": "sin_apuntes", "fuentes": []}
    assert mensajes[1] == ("trozo", 1, SIN_APUNTES) and mensajes[-1] == ("fin", 1, None)
    assert ollama_falso.peticiones == []                              # Ollama no recibió nada
    apagar(p, preguntas, parar)


def test_repaso_busca_solo_en_su_tema():
    p, preguntas, respuestas, parar = arrancar_ia(termica=ProteccionTermica(lambda: None))
    esperar_tipo(respuestas, "motor")
    preguntas.put((1, "¿Qué es un fallo?", False, "memoria_virtual"))
    fuentes = recoger(respuestas)[0][2]["fuentes"]
    assert fuentes and all(f["tema"] == "memoria_virtual" for f in fuentes)
    apagar(p, preguntas, parar)


def test_un_fallo_del_motor_no_tumba_el_proceso_y_se_recupera(ollama_falso):
    p, preguntas, respuestas, parar = arrancar_ia(motor=MotorOllama("http://127.0.0.1:9", timeout=2),
                                                  termica=ProteccionTermica(lambda: None))
    assert not esperar_tipo(respuestas, "motor")[2]["ok"]
    for pid in (1, 2):
        preguntas.put((pid, "qué es la TLB", False, None))
        assert recoger(respuestas)[-1][0] == "error"
        motor = esperar_tipo(respuestas, "motor")                     # tras un error, vuelve a mirar
        assert not motor[2]["ok"] and "no responde" in motor[2]["detalle"]
    apagar(p, preguntas, parar)


def test_streaming_cortado_llega_como_error(ollama_falso):
    ollama_falso.cortar = True
    ollama_falso.trozos = ["La ", "caché ", "guarda bloques."]
    p, preguntas, respuestas, parar = arrancar_ia(motor=MotorOllama(ollama_falso.url),
                                                  termica=ProteccionTermica(lambda: 50.0))
    esperar_tipo(respuestas, "motor")
    preguntas.put((1, "qué es la caché", False, None))
    mensajes = recoger(respuestas)
    assert mensajes[-1][0] == "error" and "cortó" in mensajes[-1][2]
    assert any(m[0] == "trozo" for m in mensajes)                    # lo que llegó se conserva
    apagar(p, preguntas, parar)


# ---------------------------------------------------------------- protección térmica
def test_no_empieza_si_esta_caliente_y_avisa_al_enfriarse():
    sensor = TermicaFija(82.0)
    p, preguntas, respuestas, parar = arrancar_ia(termica=ProteccionTermica(sensor))
    esperar_tipo(respuestas, "motor")
    assert esperar_tipo(respuestas, "termica")[2]["estado"] == "enfriando"
    preguntas.put((1, "qué es la TLB", False, None))
    tipo, pid, info = recoger(respuestas)[-1]
    assert (tipo, pid, info["temperatura"]) == ("enfriando", 1, 82.0)
    sensor.valor.value = 65.0                                         # se enfría
    assert esperar_tipo(respuestas, "termica", limite=6)[2]["estado"] == "ok"
    preguntas.put((2, "qué es la TLB", False, None))
    assert recoger(respuestas)[-1][0] == "fin"
    apagar(p, preguntas, parar)


def test_corta_una_respuesta_si_llega_al_limite(ollama_falso):
    ollama_falso.trozos = [f"palabra{i} " for i in range(60)]
    ollama_falso.retardo = 0.1                                       # 6 s de respuesta
    sensor = TermicaFija(60.0)
    p, preguntas, respuestas, parar = arrancar_ia(motor=MotorOllama(ollama_falso.url),
                                                  termica=ProteccionTermica(sensor))
    esperar_tipo(respuestas, "motor")
    preguntas.put((1, "qué es la caché", False, None))
    esperar_tipo(respuestas, "trozo")
    sensor.valor.value = 86.0                                         # se calienta a mitad de respuesta
    mensajes = recoger(respuestas)
    tipo, _, info = mensajes[-1]
    assert tipo == "enfriando" and info["cortada"] and info["temperatura"] == 86.0
    trozos = [m for m in mensajes if m[0] == "trozo"]
    assert len(trozos) < 59                                           # no llegó al final
    apagar(p, preguntas, parar)


def test_parar_interrumpe_una_respuesta_en_marcha(ollama_falso):
    ollama_falso.trozos = [f"palabra{i} " for i in range(100)]
    ollama_falso.retardo = 0.1
    p, preguntas, respuestas, parar = arrancar_ia(motor=MotorOllama(ollama_falso.url),
                                                  termica=ProteccionTermica(lambda: 50.0))
    esperar_tipo(respuestas, "motor")
    preguntas.put((1, "qué es la caché", False, None))
    esperar_tipo(respuestas, "trozo")
    inicio = time.monotonic()
    parar.set()
    p.join(timeout=5)
    assert p.exitcode == 0 and time.monotonic() - inicio < 2
    assert recoger(respuestas)[-1][0] == "error"                      # avisa de la interrupción


# ---------------------------------------------------------------- hilos, LED y pulsador
@pytest.fixture
def placa():
    led, pulsador, _ = crear_hardware(simular=True)
    yield led, pulsador
    led.close()
    pulsador.close()


def test_hilos_pulsador_respuestas_y_led(placa):
    led, pulsador = placa
    estado = Estado()
    estado.marcar_activo(7)               # hay un alumno usando la web: las pulsaciones son suyas
    cola_preguntas, cola_respuestas = queue.Queue(), queue.Queue()
    parar = threading.Event()
    hilos = [
        threading.Thread(target=hilo_pulsador,
                         args=(pulsador, cola_preguntas, estado, [("memoria_cache", "¿Qué es la caché?")], parar)),
        threading.Thread(target=hilo_respuestas, args=(cola_respuestas, estado, led)),
    ]
    for h in hilos:
        h.start()

    simular_pulsacion(pulsador)
    pid, texto, detalle, tema, origen, usuario = cola_preguntas.get(timeout=2)
    assert (origen, usuario) == ("pulsador", 7)                      # la pregunta es del alumno activo
    assert (texto, detalle, tema) == ("¿Qué es la caché?", False, "memoria_cache")
    assert estado.foto()["pulsaciones"] == 1 and estado.foto()["mensajes"][0]["origen"] == "pulsador"

    assert not led.is_lit
    cola_respuestas.put(("empieza", pid, {"modo": "simulado", "fuentes": []}))
    cola_respuestas.put(("trozo", pid, "Guarda bloques."))
    time.sleep(0.2)
    assert led.is_lit and estado.foto()["led"] is True               # la web ve lo mismo que el GPIO
    cola_respuestas.put(("fin", pid, None))
    time.sleep(0.2)
    assert not led.is_lit and estado.foto()["led"] is False
    assert estado.foto()["mensajes"][-1]["texto"] == "Guarda bloques."

    parar.set()                                                       # cierre: Event + None + join
    cola_respuestas.put(None)
    for h in hilos:
        h.join(timeout=2)
        assert not h.is_alive()


def test_cierre_con_el_pulsador_mantenido(placa):
    """Si se cierra con el botón apretado, el hilo NO se queda esperando a que lo suelten."""
    _, pulsador = placa
    estado, cola, parar = Estado(), queue.Queue(), threading.Event()
    estado.marcar_activo(7)
    h = threading.Thread(target=hilo_pulsador, args=(pulsador, cola, estado, [("t", "¿P?")], parar))
    h.start()
    pulsador.pin.drive_low()                                          # apretado y sin soltar
    cola.get(timeout=2)
    time.sleep(0.3)
    assert h.is_alive()
    parar.set()
    h.join(timeout=1)
    assert not h.is_alive()
    assert cola.empty()                                               # mantenerlo no repite la pregunta
    pulsador.pin.drive_high()


def test_pulsaciones_rapidas_no_desbordan_la_cola(placa):
    _, pulsador = placa
    estado = Estado(max_pendientes=3)
    estado.marcar_activo(7)
    cola, parar = queue.Queue(), threading.Event()
    h = threading.Thread(target=hilo_pulsador, args=(pulsador, cola, estado, [("t", "¿P?")], parar))
    h.start()
    for _ in range(10):
        simular_pulsacion(pulsador)
        time.sleep(0.08)                                              # más que el antirrebote (50 ms)
    time.sleep(0.3)
    parar.set()
    h.join(timeout=1)
    f = estado.foto()
    assert cola.qsize() == 3 and f["pendientes"] == 3                 # nunca más de lo permitido
    assert f["pulsaciones"] >= 4 and f["pulsacion_aceptada"] is False # las demás se vieron y se rechazaron


def test_led_sigue_encendido_si_quedan_preguntas(placa):
    led, _ = placa
    estado = Estado()
    estado.marcar_activo(7)               # hay un alumno usando la web: las pulsaciones son suyas
    cola = queue.Queue()
    h = threading.Thread(target=hilo_respuestas, args=(cola, estado, led))
    h.start()
    a, b = estado.nueva_pregunta("a", "web"), estado.nueva_pregunta("b", "web")
    cola.put(("empieza", a, {"modo": "simulado", "fuentes": []}))
    cola.put(("fin", a, None))
    time.sleep(0.2)
    assert led.is_lit                                                 # b sigue pendiente
    cola.put(("enfriando", b, {"estado": "enfriando", "temperatura": 81.0}))
    cola.put(None)
    h.join(timeout=2)
    assert not led.is_lit and estado.foto()["led"] is False


def test_lanzar_repaso_respeta_el_tema():
    estado, cola = Estado(max_pendientes=50), queue.Queue()
    preguntas = [("cache", "¿Caché?"), ("virtual", "¿TLB?")]
    for _ in range(10):
        lanzar_repaso(estado, cola, preguntas, "repaso", tema="virtual")
        assert cola.get_nowait()[1:] == ("¿TLB?", False, "virtual", "repaso", None)


def test_sensor_de_archivo_en_proceso(tmp_path):
    """El sensor simulado por archivo (ARCO_SENSOR_TEMP) funciona igual que el real."""
    f = tmp_path / "temp"
    f.write_text("81000")
    t = ProteccionTermica(lambda: leer_temperatura(f))
    assert t.estado()["estado"] == "enfriando"


# ---------------------------------------------------------------- FALLO B: vigilancia mientras Ollama no escribe nada
def esperar_cierre_visto(ollama, limite=3):
    t = time.monotonic()
    while not ollama.cerradas and time.monotonic() - t < limite:
        time.sleep(0.05)
    return bool(ollama.cerradas)


def test_vigila_el_calor_aunque_ollama_no_envie_ni_un_token(ollama_falso):
    """Ollama se queda 30 s callado (ni cabeceras). A los 1,5 s el sensor llega a 78 °C:
    la respuesta se corta en segundos, la conexión se cierra y el proceso se recupera."""
    ollama_falso.mudo = 30
    sensor = TermicaFija(60.0)
    p, preguntas, respuestas, parar = arrancar_ia(motor=MotorOllama(ollama_falso.url),
                                                   termica=ProteccionTermica(leer=sensor))
    esperar_tipo(respuestas, "motor")
    inicio = time.monotonic()
    preguntas.put((1, "¿Qué es la caché?", False, None))
    esperar_tipo(respuestas, "empieza")
    time.sleep(1.5)
    sensor.valor.value = 78.0
    final = recoger(respuestas, limite=10)[-1]
    assert final[0] == "enfriando" and final[2]["cortada"] is True
    assert time.monotonic() - inicio < 6, "no debe esperar los 30 s de silencio"
    assert esperar_cierre_visto(ollama_falso), "Ollama debe ver la conexión cerrada"
    # recuperación: se enfría y Ollama vuelve a contestar
    ollama_falso.mudo = 0
    sensor.valor.value = 60.0
    time.sleep(2.5)
    preguntas.put((2, "¿Qué es la caché?", False, None))
    assert recoger(respuestas)[-1][0] == "fin"
    assert p.is_alive()
    apagar(p, preguntas, parar)


def test_calor_con_cabeceras_y_sin_tokens(ollama_falso):
    """Variante: Ollama manda las cabeceras HTTP y se calla (como mientras carga el modelo)."""
    ollama_falso.mudo, ollama_falso.mudo_tras_cabeceras = 30, True
    sensor = TermicaFija(60.0)
    p, preguntas, respuestas, parar = arrancar_ia(motor=MotorOllama(ollama_falso.url),
                                                   termica=ProteccionTermica(leer=sensor))
    preguntas.put((1, "¿Qué es la TLB?", False, None))
    esperar_tipo(respuestas, "empieza")
    sensor.valor.value = 90.0
    inicio = time.monotonic()
    assert recoger(respuestas, limite=10)[-1][0] == "enfriando"
    assert time.monotonic() - inicio < 4
    assert esperar_cierre_visto(ollama_falso)
    apagar(p, preguntas, parar)


def test_cierre_durante_un_silencio_de_ollama(ollama_falso):
    """Ctrl+C / SIGTERM mientras Ollama está callado: no hay que esperar 30 s ni el timeout."""
    ollama_falso.mudo = 30
    p, preguntas, respuestas, parar = arrancar_ia(motor=MotorOllama(ollama_falso.url),
                                                   termica=ProteccionTermica(leer=lambda: None))
    preguntas.put((1, "¿Qué es la caché?", False, None))
    esperar_tipo(respuestas, "empieza")
    inicio = time.monotonic()
    parar.set()
    final = recoger(respuestas, limite=5)[-1]
    assert final[0] == "error" and "cerrando" in final[2]
    preguntas.put(None)
    p.join(timeout=5)
    assert p.exitcode == 0 and time.monotonic() - inicio < 5


def test_silencio_mas_largo_que_el_timeout_es_un_error_recuperable(ollama_falso):
    ollama_falso.mudo, ollama_falso.mudo_tras_cabeceras = 30, True
    p, preguntas, respuestas, parar = arrancar_ia(motor=MotorOllama(ollama_falso.url, timeout=1.5),
                                                   termica=ProteccionTermica(leer=lambda: None))
    preguntas.put((1, "¿Qué es la caché?", False, None))
    final = recoger(respuestas, limite=10)[-1]
    assert final[0] == "error" and "no ha enviado nada en 1.5 s" in final[2]
    ollama_falso.mudo = 0
    preguntas.put((2, "¿Qué es la caché?", False, None))
    assert recoger(respuestas)[-1][0] == "fin"
    apagar(p, preguntas, parar)


def test_simulado_tambien_se_puede_cancelar():
    motor = MotorSimulado(retardo=0.05)
    sensor = TermicaFija(60.0)
    p, preguntas, respuestas, parar = arrancar_ia(motor=motor, termica=ProteccionTermica(leer=sensor))
    preguntas.put((1, "¿Qué es la caché?", True, None))
    esperar_tipo(respuestas, "trozo")
    sensor.valor.value = 88.0
    assert recoger(respuestas, limite=10)[-1][0] == "enfriando"
    apagar(p, preguntas, parar)



def test_sensor_obligatorio_antes_y_durante_la_inferencia(tmp_path, ollama_falso):
    sensor = tmp_path / "temp"
    p, preguntas, respuestas, parar = arrancar_ia(motor=MotorOllama(ollama_falso.url),
                                                   termica=ProteccionTermica(leer=lambda: leer_temperatura(sensor)),
                                                   sensor_obligatorio=True)
    preguntas.put((1, "¿Qué es la caché?", False, None))
    assert recoger(respuestas)[-1] == ("error", 1, SIN_SENSOR)
    assert not ollama_falso.peticiones

    sensor.write_text("60000")
    ollama_falso.mudo = 30
    preguntas.put((2, "¿Qué es la caché?", False, None))
    esperar_tipo(respuestas, "empieza")
    limite = time.monotonic() + 3
    while not ollama_falso.peticiones and time.monotonic() < limite:
        time.sleep(0.01)
    assert ollama_falso.peticiones
    sensor.unlink()
    assert recoger(respuestas, limite=4)[-1] == ("error", 2, SIN_SENSOR)
    assert esperar_cierre_visto(ollama_falso)

    sensor.write_text("60000")
    ollama_falso.mudo = 0
    preguntas.put((3, "¿Qué es la caché?", False, None))
    assert recoger(respuestas)[-1][0] == "fin"
    apagar(p, preguntas, parar)


def test_alerta_firmware_cancela_antes_del_primer_token(ollama_falso):
    ollama_falso.mudo = 30
    firmware = TermicaFija(0)
    p, preguntas, respuestas, parar = arrancar_ia(motor=MotorOllama(ollama_falso.url),
                                                   termica=ProteccionTermica(lambda: 55, leer_firmware=firmware),
                                                   sensor_obligatorio=True)
    preguntas.put((1, "¿Qué es la TLB?", False, None))
    esperar_tipo(respuestas, "empieza")
    limite = time.monotonic() + 3
    while not ollama_falso.peticiones and time.monotonic() < limite:
        time.sleep(0.01)
    assert ollama_falso.peticiones
    firmware.valor.value = 4
    assert recoger(respuestas, limite=4)[-1] == ("error", 1, ALERTA_FIRMWARE)
    assert esperar_cierre_visto(ollama_falso)
    apagar(p, preguntas, parar)


def test_ollama_sin_texto_es_error_y_puede_reintentar(ollama_falso):
    ollama_falso.trozos = [" ", "<think>Interno</think>"]
    p, preguntas, respuestas, parar = arrancar_ia(motor=MotorOllama(ollama_falso.url))
    preguntas.put((1, "¿Qué es la TLB?", False, None))
    assert "sin generar texto" in recoger(respuestas)[-1][2]
    ollama_falso.trozos = ["La TLB guarda traducciones."]
    preguntas.put((2, "¿Qué es la TLB?", False, None))
    assert recoger(respuestas)[-1][0] == "fin"
    apagar(p, preguntas, parar)


def test_cancelar_en_cola_no_llama_a_ollama_y_libera_la_plaza(ollama_falso):
    cancelacion = Cancelaciones(contexto_ia.Array("Q", 3))
    estado = Estado(cancelacion=cancelacion)
    primero = estado.nueva_pregunta("¿Qué es la caché?", "web")
    segundo = estado.nueva_pregunta("¿Qué es la TLB?", "web")
    assert estado.solicitar_cancelacion(primero, estado.sesion)
    assert estado.solicitar_cancelacion(segundo, estado.sesion)
    p, preguntas, respuestas, parar = arrancar_ia(motor=MotorOllama(ollama_falso.url), cancelacion=cancelacion)
    for pid, texto in ((primero, "¿Qué es la caché?"), (segundo, "¿Qué es la TLB?")):
        preguntas.put((pid, texto, False, None))
        assert recoger(respuestas) == [("error", pid, CANCELADA_EN_COLA)]
        estado.terminar(pid, error=CANCELADA_EN_COLA)
        assert not cancelacion.solicitada(pid)
    assert not ollama_falso.peticiones and estado.foto()["pendientes"] == 0
    preguntas.put((3, "¿Qué es la TLB?", False, None))
    assert recoger(respuestas)[-1][0] == "fin"
    assert len(ollama_falso.peticiones) == 1
    apagar(p, preguntas, parar)


def test_plazo_total_corta_ollama_silencioso(monkeypatch, ollama_falso):
    monkeypatch.setenv("ARCO_IA_MAX_DURACION", "1")
    ollama_falso.mudo = 30
    p, preguntas, respuestas, parar = arrancar_ia(motor=MotorOllama(ollama_falso.url),
                                                   termica=ProteccionTermica(lambda: 50))
    preguntas.put((1, "¿Qué es la TLB?", False, None))
    final = recoger(respuestas, limite=5)[-1]
    assert final[0] == "error" and "límite de 1 s" in final[2]
    assert esperar_cierre_visto(ollama_falso)
    apagar(p, preguntas, parar)


def test_saludo_usa_ollama_sin_inventar_fuentes(ollama_falso):
    p, preguntas, respuestas, parar = arrancar_ia(motor=MotorOllama(ollama_falso.url),
                                                   termica=ProteccionTermica(lambda: 50))
    preguntas.put((1, "¡hOLA!", False, None))
    mensajes = recoger(respuestas)
    assert mensajes[0] == ("empieza", 1, {"modo": "ollama", "fuentes": []})
    assert mensajes[-1][0] == "fin"
    assert ollama_falso.peticiones[0]["options"]["num_predict"] == 96
    preguntas.put((2, "Hola, ¿cómo cambio la dirección IP del router?", False, None))
    mensajes = recoger(respuestas)
    assert mensajes[0][2] == {"modo": "sin_apuntes", "fuentes": []}
    assert len(ollama_falso.peticiones) == 1
    apagar(p, preguntas, parar)


def test_contexto_del_chat_separado_por_usuario(ollama_falso):
    """Las continuaciones («sí, explícamelo») usan SOLO la conversación del mismo usuario."""
    p, preguntas, respuestas, parar = arrancar_ia(motor=MotorOllama(ollama_falso.url),
                                                  termica=ProteccionTermica(lambda: 50.0))
    esperar_tipo(respuestas, "motor")
    preguntas.put((1, "qué es la caché", False, None, "web", 1)); recoger(respuestas)         # usuario 1
    preguntas.put((2, "qué es la TLB", False, None, "web", 2)); recoger(respuestas)           # usuario 2
    preguntas.put((3, "sí, explícamelo", False, None, "web", 2)); recoger(respuestas)         # usuario 2 continúa
    contenido = " ".join(m["content"] for m in ollama_falso.peticiones[-1]["messages"])
    assert "qué es la TLB" in contenido and "qué es la caché" not in contenido
    preguntas.put((4, "sí, explícamelo", False, None, "web", 3))                              # usuario 3, sin historia
    assert recoger(respuestas)[0][2]["modo"] == "sin_apuntes"                                # no hereda nada ajeno
    apagar(p, preguntas, parar)
