"""Consulta los apuntes desde la terminal."""

import argparse
from pathlib import Path

from .biblioteca import Biblioteca

APUNTES = Path(__file__).resolve().parents[1] / "apuntes"


def main():
    parser = argparse.ArgumentParser(description="Consulta los apuntes de ARCO AI")
    parser.add_argument("pregunta", nargs="?", default="¿Qué es la TLB?")
    args = parser.parse_args()
    for fragmento in Biblioteca(APUNTES).buscar(args.pregunta):
        print(f"{fragmento.titulo}: {fragmento.texto}")


if __name__ == "__main__":
    main()
