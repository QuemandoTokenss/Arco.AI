"""Prueba contra el Ollama REAL. Solo se ejecuta si se indica dónde está:
    ARCO_IA_URL=http://127.0.0.1:11434 python -m pytest tests/test_ollama_real.py -s
Usa la misma configuración que ARCO.AI (ARCO_IA_HILOS, ARCO_IA_TOKENS…).
La batería completa de preguntas se evalúa con scripts/evaluar_tutor.py.
"""
import os
import time

import pytest

from arco.biblioteca import Biblioteca
from arco.motor import crear_motor

from conftest import APUNTES

URL = os.environ.get("ARCO_IA_URL", "")
pytestmark = pytest.mark.skipif(not URL or URL == "simulado", reason="sin ARCO_IA_URL: no hay Ollama real")


def test_ollama_real_responde_en_espanol_y_mide():
    motor = crear_motor()
    estado = motor.comprobar()
    assert estado["ok"], estado["detalle"]
    pregunta = "¿Para qué sirve la TLB?"
    inicio = time.perf_counter()
    texto = "".join(motor.generar(pregunta, Biblioteca(APUNTES).buscar(pregunta)))
    total = time.perf_counter() - inicio
    print(f"\n{texto}\n\n{motor.estadisticas} · {total:.1f} s medidos")
    assert len(texto) > 40 and "<think>" not in texto
    assert motor.estadisticas and motor.estadisticas["tokens"] > 0
