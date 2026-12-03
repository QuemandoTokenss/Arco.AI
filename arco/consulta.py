"""Proceso de consulta para separar el trabajo del punto de entrada."""

from .biblioteca import Biblioteca


def buscar(apuntes, pregunta, resultados):
    fragmentos = Biblioteca(apuntes).buscar(pregunta)
    resultados.put([(f.titulo, f.texto) for f in fragmentos])
