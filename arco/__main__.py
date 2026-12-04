"""Arranque de ARCO.AI:  python -m arco

  Proceso 1 (este): servidor web Flask
      + hilo del pulsador   (espera el botón -> pregunta de repaso)
      + hilo de respuestas  (recibe la IA -> estado + LED)
      + hilo de registro    (guarda el historial del chat y las muestras en SQLite)
  Proceso 2: el proceso IA (busca en los apuntes, vigila la temperatura y
             pide la respuesta a Ollama, que es quien ejecuta el modelo)
  Entre procesos: cola_preguntas y cola_respuestas (multiprocessing.Queue)
  Señal de cierre para todos: el Event `parar` (multiprocessing.Event)

La web y el proceso IA se ejecutan en el mismo equipo. Ollama puede estar
en ese equipo o en otro equipo accesible mediante un enlace privado.
"""
import multiprocessing as mp
import os
import queue
import signal
import threading
from pathlib import Path
from urllib.parse import urlsplit

from . import bd
from .biblioteca import Biblioteca
from .estado import MAX_PENDIENTES, Cancelaciones, Estado
from .hardware import (PIN_LED, PIN_LED_2, PIN_PULSADOR, PIN_PULSADOR_2,
                       abrir_segundo_modulo, crear_hardware, es_raspberry)
from .hilos import hilo_pulsador, hilo_respuestas
from .ia import proceso_ia
from .registro import RUTA as RUTA_DB, hilo_registro
from .servidor import crear_app

APUNTES = Path(__file__).resolve().parent.parent / "apuntes"


def configurar():
    """Valores por defecto según dónde se ejecuta."""
    en_raspberry = es_raspberry()
    simulado = os.environ.get("ARCO_SIMULAR") == "1" or not en_raspberry
    url = os.environ.get("ARCO_IA_URL", "").strip()
    os.environ["ARCO_IA_URL"] = "" if url.lower() == "simulado" else url
    return simulado


def al_recibir_sigterm(*_):
    """SIGTERM (lo envía scripts/arrancar_raspberry.sh al cerrar) = mismo cierre que Ctrl+C."""
    raise KeyboardInterrupt


def main():
    simulado = configurar()
    host = os.environ.get("ARCO_HOST", "127.0.0.1")
    puerto = int(os.environ.get("ARCO_PUERTO", 5000))
    biblioteca = Biblioteca(APUNTES)
    preguntas = biblioteca.todas_las_preguntas()
    bd.migrar(RUTA_DB, biblioteca)   # esquema y banco de preguntas al día ANTES de arrancar hilos (nunca borra datos)

    cola_preguntas = mp.Queue()
    cola_respuestas = mp.Queue()
    parar = mp.Event()  # una sola señal de cierre para los hilos y el proceso IA

    cancelacion = Cancelaciones(mp.Array("Q", MAX_PENDIENTES))
    comprobacion = mp.Event()

    url_motor = os.environ["ARCO_IA_URL"]
    sensor_obligatorio = es_raspberry() and bool(url_motor)
    vigilar_firmware = (
        sensor_obligatorio and os.environ.get("ARCO_IA_PRUEBAS") != "1"
        and urlsplit(url_motor).hostname in {"localhost", "127.0.0.1", "::1"}
    )
    if vigilar_firmware and os.environ.get("ARCO_REFRIGERACION_CONFIRMADA") != "1":
        raise SystemExit("La inferencia en la Raspberry requiere refrigeración comprobada y prueba autorizada. "
                         "Usa scripts/operar_pi.sh.")

    # Proceso 2: se crea antes de abrir los GPIO para que no los herede.
    ia = mp.Process(target=proceso_ia, name="ARCO-IA",
                    args=(cola_preguntas, cola_respuestas, str(APUNTES), parar),
                    kwargs={"sensor_obligatorio": sensor_obligatorio, "vigilar_firmware": vigilar_firmware,
                            "cancelacion": cancelacion, "comprobacion": comprobacion})
    ia.start()

    estado = Estado(sensor_obligatorio=sensor_obligatorio, cancelacion=cancelacion)
    led, pulsador, gpio = crear_hardware(simulado)
    if gpio["aviso"]:
        print(f"AVISO: {gpio['aviso']}", flush=True)
    simulado = gpio["simulado"]
    led_extra = pulsador_extra = aviso_modulo_extra = None
    if os.environ.get("ARCO_SEGUNDO_MODULO") == "1":
        try:
            led_extra, pulsador_extra = abrir_segundo_modulo()
        except Exception as error:
            aviso_modulo_extra = f"Segundo módulo desactivado: {error}"
            print(f"AVISO: {aviso_modulo_extra}", flush=True)
    cola_registro = queue.Queue()     # dentro del proceso 1: basta una cola de hilos
    estado_registro = {}
    hilos = [
        threading.Thread(target=hilo_pulsador, name="pulsador",
                         args=(pulsador, cola_preguntas, estado, preguntas, parar, cola_registro)),
        threading.Thread(target=hilo_respuestas, name="respuestas",
                         args=(cola_respuestas, estado, led, cola_registro, ia.sentinel, parar, led_extra)),
        threading.Thread(target=hilo_registro, name="registro",
                         args=(cola_registro, RUTA_DB), kwargs={"estado_registro": estado_registro}),
    ]
    if pulsador_extra is not None:
        hilos.append(threading.Thread(target=hilo_pulsador, name="pulsador-2",
                                     args=(pulsador_extra, cola_preguntas, estado, preguntas, parar, cola_registro, 2)))
    for h in hilos:
        h.start()

    signal.signal(signal.SIGTERM, al_recibir_sigterm)
    signal.signal(signal.SIGINT, al_recibir_sigterm)
    app = crear_app(estado, cola_preguntas, biblioteca, pulsador, simulado, (PIN_LED, PIN_PULSADOR), ia.pid,
                    aviso_gpio=gpio["aviso"], registro=(RUTA_DB, estado_registro),
                    comprobacion=comprobacion, pulsador_extra=pulsador_extra,
                    pines_extra=(PIN_LED_2, PIN_PULSADOR_2), aviso_modulo_extra=aviso_modulo_extra,
                    al_fallar_test=lambda: cola_respuestas.put(("test_incorrecto", None, None)))
    print(f"ARCO.AI en http://localhost:{puerto}  ·  GPIO {'simulado' if simulado else 'real'}"
          f"  ·  IA {os.environ.get('ARCO_IA_URL') or 'simulada'}  ·  proceso IA pid {ia.pid}", flush=True)
    try:
        app.run(host=host, port=puerto, threaded=True, use_reloader=False)
    except KeyboardInterrupt:
        pass
    finally:
        codigo = cerrar(parar, cola_preguntas, cola_respuestas, ia, hilos, led, pulsador, cola_registro,
                        led_extra, pulsador_extra)
        if codigo:
            os._exit(codigo)  # algo no terminó: salir igualmente, ya avisado


def cerrar(parar, cola_preguntas, cola_respuestas, ia, hilos, led, pulsador, cola_registro=None,
           led_extra=None, pulsador_extra=None):
    """Cierre ordenado y comprobado. Devuelve 0 si todo terminó bien."""
    signal.signal(signal.SIGINT, signal.SIG_IGN)   # un segundo Ctrl+C no corta el cierre a medias
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    parar.set()                    # 1. todos dejan de aceptar trabajo
    cola_preguntas.put(None)       # 2. despierta al proceso IA si estaba esperando
    ia.join(timeout=5)
    forzado = ia.is_alive()
    if forzado:                    # p. ej. esperando la primera palabra de Ollama
        ia.terminate()             #    cerrar su conexión hace que Ollama deje de generar
        ia.join(timeout=2)
    cola_respuestas.put(None)      # 3. el hilo de respuestas procesa lo pendiente, apaga el LED y sale
    for h in hilos:
        if h.name != "registro":
            h.join(timeout=3)
    if cola_registro is not None:  # 4. el registro guarda lo último que le hayan mandado y cierra la base de datos
        cola_registro.put(None)
    for h in hilos:
        h.join(timeout=3)
    vivos = [h.name for h in hilos if h.is_alive()]
    led.off()                      # 5. LED apagado y GPIO liberados
    led.close()
    pulsador.close()
    if led_extra is not None:
        led_extra.off()
        led_extra.close()
        pulsador_extra.close()
    for cola in (cola_preguntas, cola_respuestas):
        cola.close()
        cola.cancel_join_thread()  # no esperar a datos que ya nadie va a leer
    ok = not vivos and not ia.is_alive()
    print("Cierre: hilos " + ("terminados" if not vivos else f"SIN TERMINAR: {', '.join(vivos)}")
          + f" · proceso IA {'terminado a la fuerza' if forzado else 'terminado'} (código {ia.exitcode})"
          + " · LED apagado · GPIO liberados", flush=True)
    return 0 if ok else 1


if __name__ == "__main__":
    main()
