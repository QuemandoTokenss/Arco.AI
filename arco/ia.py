"""Proceso 2: el proceso de la IA.

Qué hace: recibe preguntas por una cola, busca los apartados de los apuntes,
comprueba la temperatura, pide la respuesta a Ollama y la va devolviendo a
trozos por otra cola.

Qué NO hace: el modelo NO se ejecuta aquí. La inferencia (el cálculo pesado) la
hace Ollama, que es otro programa de la Raspberry con sus propios hilos en C++.
Este proceso pasa casi todo el tiempo esperando: a la cola o a la red.

Por qué es un proceso aparte (y no un hilo del servidor):
  - Separa responsabilidades: el proceso 1 atiende la web y el GPIO; este, la IA.
  - Aísla fallos: si una petición a Ollama se cuelga o falla, la web, el LED y el
    pulsador siguen respondiendo; y al cerrar se puede terminar sin riesgo.
  - Ordena el trabajo: atiende las preguntas DE UNA EN UNA, así nunca hay dos
    generaciones a la vez peleando por la RAM y la temperatura de la placa.
  - Es el patrón de la Práctica 3 (el «Auditor»): trabajo aparte + multiprocessing.Queue.

Colas:
  cola_preguntas  (entrada): (id, texto, detalle, tema[, "web"]) · "comprobar" · None = terminar
  cola_respuestas (salida):
      ("motor", None, {modo, ok, detalle})    ¿responde Ollama? (al arrancar, al pedir
                                              "comprobar", tras un error y cuando vuelve)
      ("termica", None, {estado, temperatura, umbrales})   cuando cambia
      ("empieza", id, {fuentes, modo})        la IA ha cogido la pregunta -> LED encendido
      ("trozo", id, texto)                    la respuesta va llegando
      ("fin", id, medidas)                    medidas reales de Ollama (None si simulado)
      ("error", id, motivo) / ("enfriando", id, termica)    -> LED apagado si no queda nada
"""
import os
import queue
import re
import signal
import threading
from collections import deque
from time import monotonic

from .biblioteca import Biblioteca, es_saludo, normalizar
from .fiabilidad import calculo_comprobado, cifras_sin_fuente, regla_tlb_comprobada
from .motor import Cancelada, SIN_APUNTES, crear_motor
from .termica import BLOQUEOS, ProteccionTermica, leer_alertas_firmware

VIGILANCIA = 2.0  # mientras espera preguntas, cada cuánto mira temperatura y cierre (s)
GENERACION_CANCELADA = "Generación cancelada. Se conserva el texto que llegó."
CANCELADA_EN_COLA = "Generación cancelada antes de procesar la consulta."
PERIODO_VIGILANTE = 1.0  # mientras se espera a Ollama, cada cuánto mira temperatura y cierre (s)


class Vigilante(threading.Thread):
    """Hilo del proceso IA que vigila MIENTRAS se espera a Ollama.

    Antes, la temperatura solo se miraba cuando llegaba un trozo de respuesta: si
    Ollama tardaba en escribir el primer token (cargando el modelo, leyendo el
    contexto o colgado), nadie vigilaba. Este hilo mira cada segundo la
    temperatura y el Event de cierre y, si hace falta, llama a motor.cancelar(),
    que corta el socket aunque no llegue nada. El hilo principal del proceso, que
    estaba bloqueado leyendo, se despierta con el corte y avisa a la web.
    """

    def __init__(self, motor, termica, parar, periodo=PERIODO_VIGILANTE, sensor_obligatorio=False,
                 cancelada=None, plazo=None):
        super().__init__(name="vigilante", daemon=True)  # daemon: solo por si el proceso muere; se para con terminar()
        self.motor, self.termica, self.parar, self.periodo = motor, termica, parar, periodo
        self.sensor_obligatorio = sensor_obligatorio
        self.cancelada = cancelada
        self.plazo = plazo
        self.motivo = None
        self._fin = threading.Event()

    def run(self):
        while not self._fin.wait(self.periodo):
            if self.parar.is_set():
                self.motivo = "cierre"
            else:
                self.motivo = self.termica.motivo_de_corte(self.sensor_obligatorio)
            if not self.motivo and self.cancelada is not None and self.cancelada():
                self.motivo = "usuario"
            if not self.motivo and self.plazo is not None and monotonic() >= self.plazo:
                self.motivo = "plazo"
            if self.motivo:
                self.motor.cancelar()
                return

    def terminar(self):
        self._fin.set()
        self.join()


def proceso_ia(cola_preguntas, cola_respuestas, carpeta_apuntes, parar, motor=None, termica=None,
               sensor_obligatorio=False, vigilar_firmware=False, cancelacion=None, comprobacion=None):
    # Ctrl+C llega a todo el grupo de procesos; el cierre lo organiza el proceso 1.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    biblioteca = Biblioteca(carpeta_apuntes)
    motor = motor or crear_motor()
    termica = termica or ProteccionTermica(leer_firmware=leer_alertas_firmware if vigilar_firmware else None)
    duracion = max(1, min(float(os.environ.get("ARCO_IA_MAX_DURACION", 180)), 300))
    ultimo = {"termica": None}
    conversacion = deque(maxlen=2)
    ultimas_fuentes = []

    def avisar_motor():
        info = {"modo": motor.modo, **motor.comprobar()}
        cola_respuestas.put(("motor", None, info))
        return info["ok"]

    def avisar_termica():
        """Envía el estado térmico solo si ha cambiado. Devuelve el estado."""
        info = termica.estado()
        if info["estado"] != ultimo["termica"]:
            ultimo["termica"] = info["estado"]
            cola_respuestas.put(("termica", None, info))
        return info

    motor_ok = avisar_motor()
    avisar_termica()
    while not parar.is_set():
        if comprobacion is not None and comprobacion.is_set():
            comprobacion.clear()
            motor_ok = avisar_motor()
        try:
            tarea = cola_preguntas.get(timeout=VIGILANCIA)  # bloquea sin gastar CPU
        except queue.Empty:
            avisar_termica()             # p. ej. avisar de que ya se ha enfriado
            continue
        if tarea is None:
            break
        if tarea == "comprobar":         # la web pide volver a mirar si Ollama responde
            motor_ok = avisar_motor()
            continue
        pid, texto, detalle, tema, *origen = tarea
        web = origen == ["web"]

        def cancelada_por_usuario():
            return cancelacion is not None and cancelacion.solicitada(pid)

        if cancelada_por_usuario():
            cola_respuestas.put(("error", pid, CANCELADA_EN_COLA))
            continue

        info = avisar_termica()
        if info["estado"] == "enfriando":
            cola_respuestas.put(("enfriando", pid, info))
            continue
        nombre = info["estado"]
        if nombre in BLOQUEOS and (nombre != "sin_sensor" or sensor_obligatorio):
            cola_respuestas.put(("error", pid, BLOQUEOS[nombre]))
            continue

        saludo = not tema and es_saludo(texto)
        pregunta_modelo = texto
        fragmentos = [] if saludo else biblioteca.buscar(texto, tema=tema)
        if web and not fragmentos and conversacion and not saludo:
            seguimiento = re.fullmatch(
                r"(?:si(?: claro)?|adelante|vale|ok|(?:si\s+)?explica(?:melo|lo)(?: con mas detalle)?|"
                r"(?:y )?por que|(?:ponme |dame )?un ejemplo|mas detalles?)",
                " ".join(re.findall(r"[a-z0-9]+", normalizar(texto))),
            )
            if seguimiento:
                fragmentos = ultimas_fuentes
                pregunta_anterior, respuesta_anterior = conversacion[-1]
                if not fragmentos and es_saludo(pregunta_anterior) and "amdahl" in respuesta_anterior.lower():
                    pregunta_modelo = "¿Qué dice la ley de Amdahl? Explícala en una frase sin fórmulas ni ejemplos."
                    fragmentos = biblioteca.buscar(pregunta_modelo)
        regla = regla_tlb_comprobada(pregunta_modelo, fragmentos) if motor.modo == "ollama" else None
        modo = "verificado" if regla else motor.modo if fragmentos or saludo else "sin_apuntes"
        cola_respuestas.put(("empieza", pid, {"modo": modo, "fuentes": [f.para_web() for f in fragmentos]}))
        if modo == "sin_apuntes":
            cola_respuestas.put(("trozo", pid, SIN_APUNTES))
            cola_respuestas.put(("fin", pid, None))
            continue

        if cancelada_por_usuario():
            cola_respuestas.put(("error", pid, CANCELADA_EN_COLA))
            continue
        if regla:
            cola_respuestas.put(("trozo", pid, regla))
            cola_respuestas.put(("fin", pid, None))
            if web:
                conversacion.append((texto[:350], regla[:450]))
                ultimas_fuentes = fragmentos
            continue
        historial = [
            mensaje
            for pregunta, respuesta_anterior in conversacion
            for mensaje in ({"role": "user", "content": pregunta},
                            {"role": "assistant", "content": respuesta_anterior})
        ] if web else []
        calculo = calculo_comprobado(pregunta_modelo, fragmentos) if motor.modo == "ollama" else None
        generador = motor.generar(pregunta_modelo, fragmentos, detalle, historial, calculo)

        vigilante = Vigilante(motor, termica, parar, sensor_obligatorio=sensor_obligatorio,
                              cancelada=cancelada_por_usuario, plazo=monotonic() + duracion)
        vigilante.start()
        respuesta = []
        try:
            if calculo:
                cola_respuestas.put(("trozo", pid, calculo))
            for trozo in generador:
                respuesta.append(trozo)
                if not calculo:
                    cola_respuestas.put(("trozo", pid, trozo))
                if vigilante.motivo:
                    raise Cancelada()
            vigilante.terminar()
            if vigilante.motivo:         # cortada justo al acabar
                raise Cancelada()
            if not any(trozo.strip() for trozo in respuesta):
                raise RuntimeError("Ollama terminó sin generar texto. Puedes reintentar la pregunta.")
            medidas = motor.estadisticas
            texto_generado = "".join(respuesta)
            if calculo:
                if not any(c.isdigit() for c in texto_generado) and not (medidas or {}).get("limite"):
                    cola_respuestas.put(("trozo", pid, "\n\n" + texto_generado.strip()))
                    texto_generado = calculo + "\n\n" + texto_generado.strip()
                else:
                    texto_generado = calculo
                    if medidas and medidas.get("limite"):
                        medidas = dict(medidas, limite=False)
            dudosas = cifras_sin_fuente(texto_generado, fragmentos, texto) if fragmentos and not calculo else []
            if dudosas:
                medidas = dict(medidas or {}, sin_fuente=dudosas)
            cola_respuestas.put(("fin", pid, medidas))
            if web:
                conversacion.append((texto[:350], texto_generado[:450]))
                ultimas_fuentes = fragmentos
            if not motor_ok:             # Ollama ha vuelto: avisamos a la web
                motor_ok = avisar_motor()
        except Exception as error:
            vigilante.terminar()
            generador.close()            # cierra la conexión: Ollama deja de generar
            if vigilante.motivo == "calor":
                info = avisar_termica()
                cola_respuestas.put(("enfriando", pid, dict(info, cortada=True)))
            elif vigilante.motivo in BLOQUEOS:
                avisar_termica()
                cola_respuestas.put(("error", pid, BLOQUEOS[vigilante.motivo]))
            elif vigilante.motivo == "usuario":
                cola_respuestas.put(("error", pid, GENERACION_CANCELADA))
            elif vigilante.motivo == "plazo":
                cola_respuestas.put(("error", pid, f"Se alcanzó el límite de {duracion:g} s para la generación."))
            elif vigilante.motivo == "cierre" or parar.is_set():
                cola_respuestas.put(("error", pid, "ARCO.AI se está cerrando."))
            else:                        # un fallo del motor no debe tumbar el proceso
                cola_respuestas.put(("error", pid, str(error) or error.__class__.__name__))
                motor_ok = avisar_motor()
