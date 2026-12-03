"""Consulta los apuntes desde la terminal."""

import argparse
import multiprocessing as mp
import os
from contextlib import contextmanager
from pathlib import Path

from .consulta import buscar
from .hardware import crear_hardware, simular_pulsacion

APUNTES = Path(__file__).resolve().parents[1] / "apuntes"


def main():
    parser = argparse.ArgumentParser(description="Consulta los apuntes de ARCO AI")
    parser.add_argument("pregunta", nargs="?", default="¿Qué es la TLB?")
    parser.add_argument("--gpio", action="store_true", help="Prueba el LED y el pulsador simulados")
    parser.add_argument("--web", action="store_true", help="Inicia la interfaz web")
    args = parser.parse_args()
    if args.web:
        servir()
        return
    if args.gpio:
        led, pulsador, _ = crear_hardware(True)
        try:
            pulsador.when_pressed = led.on
            simular_pulsacion(pulsador)
            assert led.is_lit
            print("Pulsador detectado y LED encendido")
        finally:
            led.close()
            pulsador.close()
        return
    for titulo, texto in consulta(args.pregunta):
        print(f"{titulo}: {texto}")


def consulta(pregunta):
    with _cola() as resultados:
        proceso = mp.Process(target=buscar, args=(APUNTES, pregunta, resultados))
        proceso.start()
        try:
            return resultados.get(timeout=5)
        finally:
            proceso.join(timeout=1)
            if proceso.is_alive():
                proceso.terminate()
                proceso.join()


@contextmanager
def _cola():
    resultados = mp.Queue()
    try:
        yield resultados
    finally:
        resultados.close()


def servir():
    from flask import Flask, render_template_string, request

    app = Flask(__name__)

    @app.get("/")
    def inicio():
        pregunta = request.args.get("pregunta", "").strip()
        fragmentos = consulta(pregunta[:400]) if pregunta else []
        return render_template_string(
            """<title>ARCO AI</title><h1>ARCO AI</h1>
            <form><label>Pregunta <input name="pregunta" value="{{ pregunta }}"></label>
            <button>Consultar</button></form>
            {% for titulo, texto in fragmentos %}<h2>{{ titulo }}</h2><p>{{ texto }}</p>{% endfor %}""",
            pregunta=pregunta, fragmentos=fragmentos,
        )

    app.run(host="127.0.0.1", port=int(os.environ.get("ARCO_PUERTO", 5000)))


if __name__ == "__main__":
    main()
