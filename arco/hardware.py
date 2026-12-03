"""LED y pulsador con gpiozero (funciona en la Raspberry Pi 5 con lgpio).

Si no estamos en una Raspberry, gpiozero usa pines simulados (MockFactory)
para poder probar todo en un portátil. Si estamos en la Raspberry pero los
GPIO no se pueden abrir (otro programa los está usando, falta lgpio, permisos),
ARCO.AI NO se cae: sigue con pines simulados y lo dice en la web y en la consola.
"""
import os
from pathlib import Path

PIN_LED = int(os.environ.get("ARCO_PIN_LED", 17))
PIN_PULSADOR = int(os.environ.get("ARCO_PIN_PULSADOR", 27))


def modelo_placa():
    """Nombre de la placa según Linux, p. ej. «Raspberry Pi 5 Model B Rev 1.0». None si no es una placa."""
    modelo = Path("/proc/device-tree/model")
    return modelo.read_text(errors="ignore").strip("\x00\n ") if modelo.exists() else None


def es_raspberry():
    return "Raspberry" in (modelo_placa() or "")


def _abrir():
    from gpiozero import LED, Button
    led = LED(PIN_LED)
    try:
        pulsador = Button(PIN_PULSADOR, bounce_time=0.05)  # pull-up interno: pulsado = 0
    except Exception:
        led.close()
        raise
    return led, pulsador


def _simular():
    from gpiozero import Device
    from gpiozero.pins.mock import MockFactory
    Device.pin_factory = MockFactory()
    return _abrir()


def crear_hardware(simular):
    """Devuelve (led, pulsador, info). info = {"simulado": bool, "aviso": texto o None}."""
    if simular:
        return (*_simular(), {"simulado": True, "aviso": None})
    try:
        return (*_abrir(), {"simulado": False, "aviso": None})
    except Exception as error:   # GPIO ocupado, sin lgpio, sin permisos...
        aviso = f"GPIO real no disponible ({error.__class__.__name__}: {error}). Se usan pines simulados."
        return (*_simular(), {"simulado": True, "aviso": aviso})


def simular_pulsacion(pulsador):
    """Solo en modo simulado: baja y sube el pin como si alguien pulsara."""
    pulsador.pin.drive_low()
    pulsador.pin.drive_high()
