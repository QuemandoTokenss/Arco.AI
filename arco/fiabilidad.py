"""Comprobaciones deterministas de fiabilidad de una respuesta (sin modelo).

`cifras_sin_fuente`: busca las cifras de la respuesta que NO aparecen ni en los
apuntes que se le dieron al modelo ni en la pregunta. No dice que estén mal
(pueden ser cálculos correctos), dice que no salen de la fuente y que el alumno
debe comprobarlas. Es barato y no depende de que el modelo «obedezca».
"""
import re

NUMERO = re.compile(r"(?<![\w.,])\d+(?:[.,]\d+)?(?![\w])")


def _clave(numero):
    n = numero.replace(",", ".")
    if "." in n:
        n = n.rstrip("0").rstrip(".")
    return n.lstrip("0") or "0"


def cifras_sin_fuente(respuesta, fragmentos, pregunta=""):
    fuente = pregunta + " " + " ".join(f"{f.titulo} {f.texto}" for f in fragmentos)
    conocidas = {_clave(n) for n in NUMERO.findall(fuente)}
    resultado = []
    for n in NUMERO.findall(respuesta):
        clave = _clave(n)
        if "." not in clave and int(clave) <= 10:   # 0-10: pasos, listas… demasiado ruido
            continue
        if clave not in conocidas and n not in resultado:
            resultado.append(n)
    return resultado[:6]
