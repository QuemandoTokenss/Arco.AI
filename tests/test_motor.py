"""Cliente de Ollama (contra un Ollama falso) y motor simulado."""
import threading
import time
from http.server import ThreadingHTTPServer

import pytest

from arco.biblioteca import Biblioteca
from arco.fiabilidad import calculo_comprobado
from arco.motor import Cancelada, FiltroPensamiento, MotorOllama, MotorSimulado, construir_mensajes, crear_motor

from bateria import BATERIA
from conftest import APUNTES, _OllamaFalso


def fragmentos(pregunta="qué es la caché"):
    return Biblioteca(APUNTES).buscar(pregunta)


@pytest.mark.parametrize("instruccion", ["", " Responde en una frase y con el cálculo."])
def test_amdahl_verifica_una_fraccion_del_programa_y_un_factor_explicito(instruccion):
    pregunta = "Según Amdahl, si acelero el 80 % de un programa por un factor 4, ¿cuál es la aceleración total?" + instruccion
    assert "2,5×" in calculo_comprobado(pregunta, fragmentos(pregunta))


def test_ollama_streaming_quita_el_pensamiento_y_mide(ollama_falso):
    motor = MotorOllama(ollama_falso.url, "qwen3:1.7b")
    assert motor.comprobar()["ok"]
    texto = "".join(motor.generar("¿Qué es la caché?", fragmentos()))
    assert texto == "La caché guarda bloques."
    assert motor.estadisticas == {"tokens": 40, "tokens_por_segundo": 10.0, "leer_pregunta_s": 0.5,
                                  "total_s": 5.0, "carga_modelo_s": 0.0,
                                  "limite": False}


def test_ollama_recibe_opciones_que_limitan_memoria_y_calor(ollama_falso):
    motor = MotorOllama(ollama_falso.url, "qwen3:1.7b", max_tokens=100, tokens_ampliada=150,
                        contexto=1024, hilos=1)
    pregunta = "¿Qué es la caché?"
    apuntes = fragmentos(pregunta)
    list(motor.generar(pregunta, apuntes, detalle=False))
    list(motor.generar(pregunta, apuntes, detalle=True))
    list(motor.generar("hola", [], detalle=True))
    corta, ampliada, saludo = ollama_falso.peticiones[-3:]
    assert corta["stream"] is True and corta["think"] is False
    assert corta["options"]["num_ctx"] == 1024 and corta["options"]["num_thread"] == 1
    assert corta["options"]["num_predict"] == 100 and ampliada["options"]["num_predict"] == 150
    assert saludo["options"]["num_predict"] == 96


def test_ollama_ocupado_entrega_el_error_sin_esperar_al_cierre():
    liberar = threading.Event()

    class Ocupado(_OllamaFalso):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(503)
            self.end_headers()
            self.wfile.write(b"model busy")
            self.wfile.flush()
            liberar.wait(3)

    servidor = ThreadingHTTPServer(("127.0.0.1", 0), Ocupado)
    hilo = threading.Thread(target=servidor.serve_forever, daemon=True)
    hilo.start()
    try:
        motor = MotorOllama(f"http://127.0.0.1:{servidor.server_port}", timeout=0.5)
        with pytest.raises(RuntimeError, match="Ollama respondió 503: model busy"):
            list(motor.generar("¿Qué es la caché?", fragmentos()))
    finally:
        liberar.set()
        servidor.shutdown()
        servidor.server_close()
        hilo.join()


def test_streaming_cortado_es_un_error(ollama_falso):
    ollama_falso.cortar = True
    ollama_falso.trozos = ["La ", "caché ", "guarda bloques."]
    trozos = []
    with pytest.raises(RuntimeError, match="cortó la respuesta"):
        for t in MotorOllama(ollama_falso.url).generar("hola", []):
            trozos.append(t)
    assert trozos  # lo que llegó antes del corte sí se entregó


def test_ollama_sin_opcion_think_reintenta(ollama_falso):
    ollama_falso.rechazar_think = True
    texto = "".join(MotorOllama(ollama_falso.url).generar("hola", []))
    assert "bloques" in texto
    assert "think" not in ollama_falso.peticiones[-1]


def test_ollama_sin_el_modelo(ollama_falso):
    motor = MotorOllama(ollama_falso.url, "otro:7b")
    estado = motor.comprobar()
    assert not estado["ok"] and "qwen3:1.7b" in estado["detalle"]
    with pytest.raises(RuntimeError, match="404"):
        list(motor.generar("hola", []))


def test_ollama_apagado():
    motor = MotorOllama("http://127.0.0.1:9", timeout=2)
    assert not motor.comprobar()["ok"]
    with pytest.raises(RuntimeError, match="No se puede conectar"):
        list(motor.generar("hola", []))


def test_filtro_pensamiento_con_etiquetas_partidas():
    f = FiltroPensamiento()
    trozos = ["Hola <th", "ink>pienso", "...</thi", "nk> mundo"]
    assert "".join(f(t) for t in trozos) == "Hola  mundo"


def test_mensajes_incluyen_solo_los_apuntes_buscados():
    mensajes = construir_mensajes("¿Qué es la TLB?", fragmentos("TLB"))
    assert mensajes[0]["role"] == "system" and "SOLO los apuntes" in mensajes[0]["content"]
    assert "TLB" in mensajes[1]["content"]
    assert len(mensajes[1]["content"]) < 3500


def test_respuesta_breve_respeta_formato_y_condiciones_de_la_tlb():
    pregunta = "Explica la TLB en una frase."
    instrucciones, entrada = construir_mensajes(pregunta, fragmentos("TLB"))
    assert "límite menor que pida el alumno" in instrucciones["content"]
    assert "Evita preguntas de seguimiento" in instrucciones["content"]
    assert entrada["content"].endswith(pregunta)
    assert "tabla de un nivel y sin cachés" in entrada["content"]


def test_simulado_devuelve_los_apuntes_tal_cual():
    m = MotorSimulado(retardo=0)
    fr = fragmentos("ley de amdahl")
    corta = "".join(m.generar("x", fr)).strip()
    assert corta == fr[0].texto.split("\n\n")[0]
    assert "No encuentro" in "".join(m.generar("x", []))


def test_crear_motor_segun_configuracion(monkeypatch):
    monkeypatch.delenv("ARCO_IA_URL", raising=False)
    assert isinstance(crear_motor(), MotorSimulado)
    monkeypatch.setenv("ARCO_IA_URL", " simulado ")
    assert isinstance(crear_motor(), MotorSimulado)
    monkeypatch.setenv("ARCO_IA_URL", "http://192.0.2.10:11434")
    monkeypatch.setenv("ARCO_IA_CONTEXTO", "1536")
    motor = crear_motor()
    assert isinstance(motor, MotorOllama) and motor.modelo == "qwen3:1.7b" and motor.contexto == 1536
    # valores por defecto pensados para ~5 tokens/s y poca temperatura (pruebas de Hugo)
    assert (motor.hilos, motor.max_tokens, motor.tokens_ampliada) == (1, 128, 192)
    monkeypatch.setenv("ARCO_IA_HILOS", "2")
    monkeypatch.setenv("ARCO_IA_TOKENS", "96")
    assert (crear_motor().hilos, crear_motor().max_tokens) == (2, 96)


@pytest.mark.parametrize("caso", BATERIA, ids=[c["pregunta"][:40] for c in BATERIA])
def test_bateria_el_contexto_tiene_los_datos(caso):
    """Lo que recibe el modelo (apuntes buscados + pregunta) contiene los datos para responder bien."""
    contexto = construir_mensajes(caso["pregunta"], Biblioteca(APUNTES).buscar(caso["pregunta"]))[1]["content"]
    for dato in caso["en_apuntes"]:
        assert dato in contexto, dato


def test_cancelar_corta_aunque_ollama_no_haya_enviado_nada(ollama_falso):
    """FALLO B en el cliente: otro hilo cancela mientras se espera la primera línea."""
    ollama_falso.mudo = 30
    motor = MotorOllama(ollama_falso.url)
    trozos = motor.generar("¿Qué es la caché?", fragmentos())
    threading.Timer(0.5, motor.cancelar).start()
    inicio = time.monotonic()
    with pytest.raises(Cancelada):
        list(trozos)
    assert time.monotonic() - inicio < 3


def test_cancelar_antes_de_empezar_y_reutilizar(ollama_falso):
    motor = MotorOllama(ollama_falso.url)
    motor.cancelar()                                 # una cancelación vieja no afecta a la siguiente
    assert "".join(motor.generar("¿Qué es la caché?", fragmentos())) == "La caché guarda bloques."


def test_respuesta_cortada_por_el_limite_de_tokens(ollama_falso):
    ollama_falso.done_reason = "length"
    motor = MotorOllama(ollama_falso.url)
    list(motor.generar("¿Qué es la caché?", fragmentos()))
    assert motor.estadisticas["limite"] is True

