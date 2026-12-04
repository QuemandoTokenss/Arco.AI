"""Los dos hilos del proceso 1 (servidor web).

Los dos pasan casi todo el tiempo BLOQUEADOS esperando algo (el botón o la
cola). Por eso van en hilos aparte: así el servidor web nunca espera por
ellos, y mientras esperan no gastan CPU.

Cierre ordenado (Práctica 3 y chuleta: «daemon=True no sustituye un cierre
ordenado con Event + join()»): ninguno es demonio y los dos terminan solos
cuando se activa el Event `parar` (pulsador) o llega None por la cola (respuestas).
"""
import queue
import random
from time import monotonic
from multiprocessing.connection import wait

from .estado import ColaLlena, EquipoCaliente, ProcesoIADetenido, TelemetriaBloqueada
from .hardware import ANTIRREBOTE_PULSADOR, MANTENER_PULSADOR

MUESTREO_PULSADOR = 0.01
AVISO_TEST_S = 1.5


def lanzar_repaso(estado, cola_preguntas, preguntas, origen, tema=None, usuario=None):
    """Elige una pregunta de repaso y la manda a la IA.

    La usan el pulsador físico y el botón «Practicar» de la web: un único camino.
    preguntas: lista de (tema, pregunta). Puede lanzar ColaLlena o EquipoCaliente.
    """
    candidatas = [(t, p) for t, p in preguntas if not tema or t == tema] or preguntas
    tema, texto = random.choice(candidatas)
    pid = estado.nueva_pregunta(texto, origen, tema=tema, usuario=usuario)
    cola_preguntas.put((pid, texto, False, tema, origen, usuario))  # el tema limita la búsqueda en los apuntes
    return pid


def hilo_pulsador(pulsador, cola_preguntas, estado, preguntas, parar, registro=None, modulo=1):
    """Encola repasos o envía gestos a la vista activa de un test."""
    estable = candidato = False
    desde = monotonic()
    control = None
    mantenida = False
    inicio = 0
    estado.poner_pulsador(modulo, False)
    motivos = {
        ColaLlena: "Cola llena",
        EquipoCaliente: "Pausa por temperatura",
        ProcesoIADetenido: "Proceso del tutor detenido",
        TelemetriaBloqueada: "Protección de la placa activa",
    }
    while not parar.wait(MUESTREO_PULSADOR):
        pulsado = pulsador.is_pressed
        ahora = monotonic()
        if pulsado != candidato:
            candidato, desde = pulsado, ahora
        if estable and candidato and control is not None and not mantenida and ahora - inicio >= MANTENER_PULSADOR:
            estado.gesto_test(control, "confirmar")
            mantenida = True
        if candidato == estable or ahora - desde < ANTIRREBOTE_PULSADOR:
            continue
        # Con lgpio el evento de GPIO Zero podía seguir activo tras soltar el pin.
        # Solo una liberación medida y estable rearma la siguiente pulsación.
        estable = candidato
        estado.poner_pulsador(modulo, estable)
        if not estable:
            if control is not None and not mantenida:
                estado.gesto_test(control, "confirmar" if desde - inicio >= MANTENER_PULSADOR else "avanzar")
            control = None
            continue
        control = estado.control_test(modulo)
        if control is not None:
            inicio, mantenida = desde, False
            continue
        usuario = estado.usuario_pulsador(modulo)
        motivo = "Nadie ha iniciado sesión" if usuario is None else None
        if usuario is not None:
            try:
                lanzar_repaso(estado, cola_preguntas, preguntas, "pulsador", usuario=usuario)
            except (ColaLlena, EquipoCaliente, ProcesoIADetenido, TelemetriaBloqueada) as error:
                motivo = motivos[type(error)]
        aceptada = motivo is None
        estado.registrar_pulsacion(aceptada, modulo, motivo, usuario)
        if registro is not None:
            registro.put(("pulsacion", aceptada))  # el hilo 3 lo guarda en la base de datos


def hilo_respuestas(cola_respuestas, estado, led, registro=None, sentinel=None, parar=None, led_extra=None):
    """Hilo 2: recibe lo que manda la IA, lo guarda en el estado y controla el LED.

    Es el ÚNICO hilo que escribe en el LED, así no hace falta protegerlo. Después de
    cada cambio copia en el estado lo que hay realmente en el GPIO (led.is_lit), y
    eso es lo que dibuja la web.
    """
    def led_a(encender):
        led.on() if encender else led.off()
        if led_extra is not None:
            led_extra.on() if encender else led_extra.off()
        estado.poner_led(bool(led.is_lit))

    tutor_encendido = False
    aviso_hasta = None
    while True:
        restante = None if aviso_hasta is None else aviso_hasta - monotonic()
        if restante is not None and restante <= 0:
            aviso_hasta = restante = None
            led_a(tutor_encendido)
        espera = 1 if sentinel is not None else None
        if restante is not None:
            espera = restante if espera is None else min(espera, restante)
        try:
            mensaje = cola_respuestas.get(timeout=espera)
        except queue.Empty:
            if sentinel is None or not wait([sentinel], timeout=0) or parar.is_set():
                continue
            afectados = estado.perder_proceso_ia()
            led_a(False)
            if registro is not None:
                for pid in afectados:
                    resumen = estado.resumen(pid)
                    if resumen:
                        registro.put(("respuesta", resumen))
            return
        if mensaje is None:              # aviso de cierre
            led_a(False)
            break
        tipo, pid, dato = mensaje
        if tipo == "test_incorrecto":
            aviso_hasta = monotonic() + AVISO_TEST_S
            led_a(True)
        elif tipo == "motor":
            estado.poner_motor(dato)
        elif tipo == "termica":
            estado.poner_termica(dato)
        elif tipo == "empieza":
            tutor_encendido = True
            led_a(True)
            estado.empezar(pid, dato)
        elif tipo == "trozo":
            estado.anadir(pid, dato)
        elif tipo in ("fin", "error", "enfriando"):
            quedan = estado.terminar(pid, medidas=dato if tipo == "fin" else None,
                                     error=dato if tipo == "error" else None,
                                     enfriando=dato if tipo == "enfriando" else None)
            if not quedan:
                tutor_encendido = False
                if aviso_hasta is None:
                    led_a(False)
            if registro is not None:
                resumen = estado.resumen(pid)
                if resumen:
                    registro.put(("respuesta", resumen))   # el hilo 3 lo escribe en la microSD
