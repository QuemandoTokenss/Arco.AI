"""Pausa a 75 °C, corte a 78 °C y rearme por debajo de 70 °C."""
import os
import re
import subprocess
from pathlib import Path

SENSOR = Path(os.environ.get("ARCO_SENSOR_TEMP", "/sys/class/thermal/thermal_zone0/temp"))
LIMITE_CORTE = 78
PAUSA = min(75, float(os.environ.get("ARCO_TEMP_PAUSA", 75)))
REANUDA = float(os.environ.get("ARCO_TEMP_REANUDA", 70))
CORTE = min(LIMITE_CORTE, float(os.environ.get("ARCO_TEMP_CORTE", LIMITE_CORTE)))
SIN_SENSOR = "Sensor térmico no disponible. La inferencia se ha bloqueado para proteger la Raspberry."
SIN_FIRMWARE = "Telemetría del firmware no disponible. La inferencia local está bloqueada."
ALERTA_FIRMWARE = "El firmware señala alimentación, frecuencia o temperatura anómalas."
BLOQUEOS = {"sin_sensor": SIN_SENSOR, "sin_firmware": SIN_FIRMWARE, "alerta_firmware": ALERTA_FIRMWARE}


def leer_temperatura(sensor=None):
    """Temperatura en °C, o None si no hay sensor."""
    try:
        t = int(Path(sensor or SENSOR).read_text().strip()) / 1000
        return t if -40 <= t <= 150 else None
    except (OSError, ValueError):
        return None


def leer_alertas_firmware():
    """Devuelve los cuatro bits de estado actual o None si no se pueden leer."""
    try:
        salida = subprocess.check_output(["vcgencmd", "get_throttled"], text=True,
                                         stderr=subprocess.DEVNULL, timeout=0.5)
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return None
    lectura = re.fullmatch(r"throttled=(0x[0-9a-fA-F]+)", salida.strip())
    return int(lectura[1], 16) & 0xF if lectura else None


class ProteccionTermica:
    def __init__(self, leer=leer_temperatura, pausa=PAUSA, reanuda=REANUDA, corte=CORTE,
                 leer_firmware=None):
        if not reanuda < pausa <= corte <= LIMITE_CORTE:
            raise ValueError(f"Umbrales incoherentes: {reanuda=} < {pausa=} <= {corte=} <= {LIMITE_CORTE}")
        self.leer = leer
        self.leer_firmware = leer_firmware
        self.pausa, self.reanuda, self.corte = pausa, reanuda, corte
        self.enfriando = False

    def estado(self):
        """"ok", "enfriando" o "sin_sensor", con la temperatura y los umbrales."""
        t = self.leer()
        firmware = self.leer_firmware() if self.leer_firmware else 0
        if firmware:
            self.enfriando = True
            nombre = "alerta_firmware"
        elif firmware is None:
            nombre = "sin_firmware"
        elif t is None:
            nombre = "sin_sensor"
        else:
            if self.enfriando and t < self.reanuda:
                self.enfriando = False
            elif not self.enfriando and t >= self.pausa:
                self.enfriando = True
            nombre = "enfriando" if self.enfriando else "ok"
        return {"estado": nombre, "temperatura": t,
                "pausa": self.pausa, "reanuda": self.reanuda, "corte": self.corte}

    def motivo_de_corte(self, sensor_obligatorio=False):
        """Haz una sola lectura y conserva la causa aunque el sensor se recupere."""
        t = self.leer()
        if t is not None and t >= self.corte:
            self.enfriando = True
            return "calor"
        if t is None and sensor_obligatorio:
            return "sin_sensor"
        firmware = self.leer_firmware() if self.leer_firmware else 0
        if firmware is None:
            return "sin_firmware"
        if firmware:
            self.enfriando = True
            return "alerta_firmware"
        return None

    def hay_que_cortar(self):
        return self.motivo_de_corte() is not None
