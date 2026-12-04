"""Estado compartido entre los hilos del proceso 1 (servidor web).

Lo usan a la vez:
  - los hilos con los que Flask atiende la web (escriben preguntas, leen todo),
  - el hilo del pulsador (escribe preguntas de repaso y pulsaciones),
  - el hilo de respuestas (escribe lo que llega de la IA y el estado del LED).
Por eso TODOS los métodos toman el mismo Lock antes de tocar nada.

Estados de una respuesta:
  en_cola -> activa (la IA la ha cogido: busca en los apuntes y Ollama lee la pregunta)
          -> escribiendo (ya llega texto) -> ok | error | enfriando
"""
import os
import threading
import time
from collections import deque
from uuid import uuid4

from .termica import BLOQUEOS, SIN_SENSOR

MAX_MENSAJES = 40   # conversación reciente POR USUARIO en memoria (el historial completo está en SQLite)
MAX_TOTAL = 400     # tope global de mensajes en memoria, por muchos usuarios que haya
ACTIVO_S = 1800     # el pulsador físico pregunta para quien haya usado la web en los últimos 30 min
CONTROL_TEST_S = 30  # el control caduca si la ventana desaparece sin avisar
TODOS = object()    # foto()/cancelar sin filtrar por usuario (pruebas y procesos internos)
MAX_PENDIENTES = int(os.environ.get("ARCO_MAX_PENDIENTES", 3))


class Cancelaciones:
    """Un espacio compartido por cada petición pendiente, tanto en cola como activa."""

    def __init__(self, ids):
        self.ids = ids

    def pedir(self, pid):
        with self.ids.get_lock():
            if pid in self.ids:
                return True
            for i, valor in enumerate(self.ids):
                if valor == 0:
                    self.ids[i] = pid
                    return True
        return False

    def solicitada(self, pid):
        with self.ids.get_lock():
            return pid in self.ids

    def quitar(self, pid):
        with self.ids.get_lock():
            for i, valor in enumerate(self.ids):
                if valor == pid:
                    self.ids[i] = 0
                    break


class ColaLlena(Exception):
    """Ya hay demasiadas preguntas esperando a la IA."""


class EquipoCaliente(Exception):
    """La protección térmica no deja empezar respuestas nuevas."""


class TelemetriaBloqueada(Exception):
    """La lectura obligatoria falta o indica una anomalía."""


class PreguntaDuplicada(Exception):
    """La misma pregunta web ya tiene una respuesta pendiente."""


class ProcesoIADetenido(Exception):
    """El trabajador ya no puede consumir preguntas."""


class Estado:
    def __init__(self, max_pendientes=MAX_PENDIENTES, *, sensor_obligatorio=False, cancelacion=None):
        self._lock = threading.Lock()
        self._aviso = threading.Condition(self._lock)   # despierta a quien espera un cambio (la web)
        self.max_pendientes = max_pendientes
        self.sesion = uuid4().hex
        self._mensajes = []        # en orden: alumno, ia, alumno, ia...
        self._respuestas = {}      # id -> mensaje de la IA (para ir añadiendo texto)
        self._ia_detenida = False
        self._pendientes = set()   # ids que la IA aún no ha terminado
        self._siguiente_id = 1
        self._version = 0          # sube con cada cambio; cada mensaje guarda la suya en "v"
        self._motor = {"modo": "arrancando", "ok": False, "detalle": "Arrancando la IA…"}
        self._termica = {"estado": "sin_datos", "temperatura": None}
        self.sensor_obligatorio = sensor_obligatorio
        self.cancelacion = cancelacion
        self._led = False          # lo que el hilo de respuestas ha escrito en el GPIO
        self._pulsaciones = 0      # pulsaciones reales del botón físico (o simulado)
        self._pulsacion_aceptada = True
        self._activo = (None, 0.0)  # (usuario, momento) del último uso de la web: dueño de las pulsaciones
        self._pulsadores = {}
        self._eventos_pulsador = deque(maxlen=12)
        self._usuarios_simulacion = {}
        self._control_test = None
        self._acciones_test = deque(maxlen=32)

    # ------------------------------------------------------------ ayudas internas (con el Lock ya tomado)
    def _cambio(self, *mensajes):
        self._version += 1
        self._aviso.notify_all()
        for m in mensajes:
            m["v"] = self._version

    def _recortar(self, usuario):
        """Memoria acotada: como mucho MAX_MENSAJES por usuario y MAX_TOTAL en total.
        Se quitan las preguntas terminadas más antiguas (con su respuesta); nunca una pendiente."""
        def quitar(condicion, sobran):
            for m in list(self._mensajes):
                if sobran <= 0:
                    break
                if m["rol"] == "alumno" and condicion(m) and m["id"] not in self._pendientes:
                    self._mensajes = [x for x in self._mensajes if x["id"] != m["id"]]
                    self._respuestas.pop(m["id"], None)
                    sobran -= 2
        propios = sum(1 for m in self._mensajes if m.get("usuario") == usuario)
        quitar(lambda m: m.get("usuario") == usuario, propios - MAX_MENSAJES)
        quitar(lambda m: True, len(self._mensajes) - MAX_TOTAL)

    # ------------------------------------------------------------ preguntas
    def nueva_pregunta(self, texto, origen, detalle=False, tema=None, *, evitar_duplicado=False, usuario=None):
        """Guarda la pregunta y un hueco para su respuesta. Devuelve el id.

        Lanza ColaLlena si ya hay max_pendientes esperando y EquipoCaliente si la
        protección térmica está activa: así la cola nunca crece sin límite.
        """
        with self._lock:
            if self._ia_detenida:
                raise ProcesoIADetenido(self._motor["detalle"])
            nombre = self._termica["estado"]
            if nombre == "enfriando":
                raise EquipoCaliente(self._termica.get("temperatura"))
            if nombre in ("sin_datos", "sin_sensor") and self.sensor_obligatorio:
                raise TelemetriaBloqueada(SIN_SENSOR)
            if nombre in ("alerta_firmware", "sin_firmware"):
                raise TelemetriaBloqueada(BLOQUEOS[nombre])
            if evitar_duplicado:
                for m in reversed(self._mensajes):
                    if (m["rol"] == "alumno" and m["id"] in self._pendientes and m.get("usuario") == usuario
                            and (m["texto"], m["origen"], m["detalle"], m["tema"]) == (texto, origen, detalle, tema)):
                        raise PreguntaDuplicada(m["id"])
            if len(self._pendientes) >= self.max_pendientes:
                raise ColaLlena(len(self._pendientes))
            pid = self._siguiente_id
            self._siguiente_id += 1
            alumno = {"id": pid, "rol": "alumno", "texto": texto, "origen": origen,
                      "detalle": detalle, "tema": tema, "usuario": usuario}
            respuesta = {"id": pid, "rol": "ia", "texto": "", "estado": "en_cola",
                         "fuentes": [], "modo": None, "origen": origen, "tema": tema,
                         "creada": time.time(), "usuario": usuario}
            self._mensajes += [alumno, respuesta]
            self._recortar(usuario)
            self._respuestas[pid] = respuesta
            self._pendientes.add(pid)
            self._cambio(alumno, respuesta)
            return pid

    def solicitar_cancelacion(self, pid, sesion, usuario=TODOS):
        """Marca una respuesta pendiente de la sesión (y del usuario) y conserva su plaza hasta el acuse de P2."""
        with self._lock:
            r = self._respuestas.get(pid)
            if self.cancelacion is None or sesion != self.sesion or not r or pid not in self._pendientes:
                return False
            if usuario is not TODOS and r.get("usuario") != usuario:
                return False
            if r.get("modo") == "sin_apuntes":
                return False
            if not self.cancelacion.pedir(pid):
                return False
            r["cancelacion_pedida"] = True
            self._cambio(r)
            return True

    def perder_proceso_ia(self):
        with self._lock:
            motivo = "El proceso IA se detuvo. Reinicia ARCO.AI para volver a preguntar."
            self._ia_detenida = True
            self._motor.update(ok=False, detalle=motivo)
            ids = tuple(self._pendientes)
            mensajes = [self._respuestas[pid] for pid in ids if pid in self._respuestas]
            self._pendientes.clear()
            if self.cancelacion is not None:
                for pid in ids:
                    self.cancelacion.quitar(pid)
            for r in mensajes:
                r.update(estado="error", error=motivo)
            self._cambio(*mensajes)
            return ids

    def empezar(self, pid, info):
        with self._lock:
            r = self._respuestas.get(pid)
            if r:
                r.update(estado="activa", fuentes=info["fuentes"], modo=info["modo"], desde=time.time())
                self._cambio(r)

    def anadir(self, pid, trozo):
        with self._lock:
            r = self._respuestas.get(pid)
            if r:
                r["texto"] += trozo
                r["estado"] = "escribiendo"
                self._cambio(r)

    def terminar(self, pid, error=None, medidas=None, enfriando=None):
        """Marca la respuesta como acabada. Devuelve True si quedan otras pendientes."""
        with self._lock:
            self._pendientes.discard(pid)
            if self.cancelacion is not None:
                self.cancelacion.quitar(pid)
            r = self._respuestas.get(pid)
            if r:
                r["estado"] = "enfriando" if enfriando else "error" if error else "ok"
                if error:
                    r["error"] = error
                if enfriando:
                    r["termica"] = enfriando
                if medidas:
                    r["medidas"] = medidas
                r["texto"] = r["texto"].strip()
                self._cambio(r)
            else:
                self._cambio()
            return bool(self._pendientes)

    # ------------------------------------------------------------ IA, temperatura, LED y pulsador
    def poner_motor(self, info):
        with self._lock:
            self._motor = dict(info)
            self._cambio()

    def poner_termica(self, info):
        with self._lock:
            self._termica = dict(info)
            self._cambio()

    def poner_led(self, encendido):
        with self._lock:
            if self._led != encendido:
                self._led = encendido
                self._cambio()

    def poner_pulsador(self, modulo, pulsado):
        with self._lock:
            info = self._pulsadores.setdefault(modulo, {"pulsado": False, "detectadas": 0, "aceptadas": 0})
            if info["pulsado"] != pulsado:
                info["pulsado"] = pulsado
                self._cambio()

    def registrar_pulsacion(self, aceptada, modulo=1, motivo=None, usuario=None):
        with self._lock:
            self._pulsaciones += 1
            self._pulsacion_aceptada = aceptada
            info = self._pulsadores.setdefault(modulo, {"pulsado": False, "detectadas": 0, "aceptadas": 0})
            info["detectadas"] += 1
            info["aceptadas"] += int(aceptada)
            self._eventos_pulsador.appendleft((usuario, {"numero": self._pulsaciones, "modulo": modulo,
                                                         "aceptada": aceptada, "motivo": motivo}))
            self._cambio()

    def marcar_activo(self, usuario):
        with self._lock:
            self._activo = (usuario, time.time())

    def olvidar_usuario(self, usuario):
        with self._lock:
            if self._activo[0] == usuario:
                self._activo = (None, 0)
            if self._control_test is not None and self._control_test[0][0] == usuario:
                self._control_test = None
                self._acciones_test.clear()
                self._cambio()

    def poner_usuario_simulacion(self, modulo, usuario):
        with self._lock:
            if usuario is None:
                self._usuarios_simulacion.pop(modulo, None)
            else:
                self._usuarios_simulacion[modulo] = usuario

    def usuario_pulsador(self, modulo=1):
        """Dueño de una pulsación del botón físico: el último usuario que usó la web (30 min)."""
        with self._lock:
            if modulo in self._usuarios_simulacion:
                return self._usuarios_simulacion[modulo]
            usuario, momento = self._activo
            return usuario if usuario is not None and time.time() - momento <= ACTIVO_S else None

    def configurar_control_test(self, usuario, vista, accion):
        with self._lock:
            control = (usuario, vista)
            actual = self._control_test
            ahora = time.monotonic()
            if accion == "activar":
                self._control_test = (control, ahora + CONTROL_TEST_S)
                if actual is None or actual[0] != control:
                    self._acciones_test.clear()
                    self._cambio()
                return True
            if accion == "renovar":
                if actual is None or actual[0] != control or actual[1] <= ahora:
                    return False
                self._control_test = (control, ahora + CONTROL_TEST_S)
                return True
            if actual is not None and actual[0] == control:
                self._control_test = None
                self._acciones_test.clear()
                self._cambio()
            return True

    def control_test(self, modulo):
        with self._lock:
            if self._control_test is None:
                return None
            control, vence = self._control_test
            if time.monotonic() >= vence:
                return None
            simulado = self._usuarios_simulacion.get(modulo)
            return control if simulado is None or control[0] == simulado else None

    def gesto_test(self, control, gesto):
        with self._lock:
            if self._control_test is None:
                return
            activo, vence = self._control_test
            if activo == control and time.monotonic() < vence:
                self._cambio()
                self._acciones_test.append({"numero": self._version, "gesto": gesto})

    def ia_trabajando(self):
        with self._lock:
            return bool(self._pendientes)

    def resumen(self, pid):
        """Copia de una respuesta terminada con su pregunta, para el registro (hilo 3)."""
        with self._lock:
            r = self._respuestas.get(pid)
            if not r:
                return None
            pregunta = next((m for m in self._mensajes if m["id"] == pid and m["rol"] == "alumno"), {})
            ahora = time.time()
            fuentes = r.get("fuentes", [])
            tema = r.get("tema") or (fuentes[0].get("tema") if fuentes else None)   # pregunta libre: tema del 1.er apunte
            return {"pregunta": pregunta.get("texto"), "origen": r.get("origen"), "tema": tema,
                    "usuario": r.get("usuario"), "texto": r.get("texto", ""),
                    "detalle": pregunta.get("detalle"), "estado": r["estado"], "modo": r.get("modo"),
                    "fuentes": [dict(f) for f in fuentes], "medidas": dict(r.get("medidas") or {}),
                    "error": r.get("error"),
                    "espera_s": round(r["desde"] - r["creada"], 2) if r.get("desde") else None,
                    "total_s": round(ahora - r["creada"], 2)}

    # ------------------------------------------------------------ lectura para la web
    def esperar_cambio(self, desde, segundos):
        """Espera (sin gastar CPU) a que haya algo posterior a la versión `desde`.

        La web pregunta «¿hay algo nuevo desde la versión N?» y el servidor no
        contesta hasta que lo hay o pasan unos segundos. Así no hace falta
        preguntar varias veces por segundo cuando no pasa nada, y una pulsación
        del botón aparece en la pantalla al instante.
        """
        with self._aviso:
            return self._aviso.wait_for(lambda: self._version > desde, timeout=segundos)

    def foto(self, desde=0, usuario=TODOS, control_test=None):
        """Copia del estado para la web. Fuera del Lock nadie modifica la copia.

        Con `desde` solo se envían los mensajes que han cambiado después de esa
        versión (más «ids» para saber cuáles siguen existiendo). Así, mientras la IA
        escribe, la web recibe solo la respuesta que crece y no toda la conversación.
        """
        with self._lock:
            return {
                "version": self._version,
                "sesion": self.sesion,
                "mensajes": [dict(m, fuentes=list(m.get("fuentes", [])))
                             for m in self._mensajes if m.get("v", 0) > desde
                             and (usuario is TODOS or m.get("usuario") == usuario)],
                "ids": [m["id"] for m in self._mensajes if m["rol"] == "alumno"
                        and (usuario is TODOS or m.get("usuario") == usuario)],
                "pendientes": len(self._pendientes),
                "ia_detenida": self._ia_detenida,
                "max_pendientes": self.max_pendientes,
                "motor": dict(self._motor),
                "termica": dict(self._termica),
                "led": self._led,
                "pulsaciones": self._pulsaciones,
                "pulsacion_aceptada": self._pulsacion_aceptada,
                "pulsadores": {numero: dict(info) for numero, info in self._pulsadores.items()},
                "eventos_pulsador": [dict(evento) for dueño, evento in self._eventos_pulsador
                                     if usuario is TODOS or dueño == usuario],
                "acciones_test": [dict(a) for a in self._acciones_test]
                    if control_test and self._control_test and self._control_test[0] == (usuario, control_test) else [],
                "hora": time.time(),
            }
