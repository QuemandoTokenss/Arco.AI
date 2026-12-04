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
from multiprocessing.connection import wait

from .estado import ColaLlena, EquipoCaliente, ProcesoIADetenido, TelemetriaBloqueada

ESPERA = 0.2  # cada cuánto mira el hilo del pulsador si debe terminar (s)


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


def hilo_pulsador(pulsador, cola_preguntas, estado, preguntas, parar, registro=None):
    """Hilo 1: espera al botón físico y lanza una pregunta de repaso.

    Las dos esperas (pulsar y soltar) tienen tiempo límite para poder mirar el
    Event `parar`: si se cierra el programa con el botón apretado, el hilo sale igual.
    """
    while not parar.is_set():
        if not pulsador.wait_for_press(timeout=ESPERA):
            continue
        usuario = estado.usuario_pulsador()        # la pregunta es de quien está usando la web
        try:
            if usuario is None:
                aceptada = False                   # nadie ha iniciado sesión: la pulsación se ignora
            else:
                lanzar_repaso(estado, cola_preguntas, preguntas, "pulsador", usuario=usuario)
                aceptada = True
        except (ColaLlena, EquipoCaliente, ProcesoIADetenido, TelemetriaBloqueada):
            aceptada = False                       # se ve en la web; no se encola nada
        estado.registrar_pulsacion(aceptada=aceptada)
        if registro is not None:
            registro.put(("pulsacion", aceptada))  # el hilo 3 lo guarda en la base de datos
        while pulsador.is_pressed and not parar.is_set():  # una pulsación = una pregunta
            pulsador.wait_for_release(timeout=ESPERA)


def hilo_respuestas(cola_respuestas, estado, led, registro=None, sentinel=None, parar=None):
    """Hilo 2: recibe lo que manda la IA, lo guarda en el estado y controla el LED.

    Es el ÚNICO hilo que escribe en el LED, así no hace falta protegerlo. Después de
    cada cambio copia en el estado lo que hay realmente en el GPIO (led.is_lit), y
    eso es lo que dibuja la web.
    """
    def led_a(encender):
        led.on() if encender else led.off()
        estado.poner_led(bool(led.is_lit))

    while True:
        try:
            mensaje = cola_respuestas.get(timeout=1 if sentinel is not None else None)
        except queue.Empty:
            if not wait([sentinel], timeout=0) or parar.is_set():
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
        if tipo == "motor":
            estado.poner_motor(dato)
        elif tipo == "termica":
            estado.poner_termica(dato)
        elif tipo == "empieza":
            led_a(True)
            estado.empezar(pid, dato)
        elif tipo == "trozo":
            estado.anadir(pid, dato)
        elif tipo in ("fin", "error", "enfriando"):
            quedan = estado.terminar(pid, medidas=dato if tipo == "fin" else None,
                                     error=dato if tipo == "error" else None,
                                     enfriando=dato if tipo == "enfriando" else None)
            if not quedan:
                led_a(False)
            if registro is not None:
                resumen = estado.resumen(pid)
                if resumen:
                    registro.put(("respuesta", resumen))   # el hilo 3 lo escribe en la microSD
