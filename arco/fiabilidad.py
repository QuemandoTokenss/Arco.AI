"""Comprobaciones deterministas de fiabilidad de una respuesta (sin modelo).

`cifras_sin_fuente`: busca las cifras de la respuesta que NO aparecen ni en los
apuntes que se le dieron al modelo ni en la pregunta. No dice que estén mal
(pueden ser cálculos correctos), dice que no salen de la fuente y que el alumno
debe comprobarlas. Es barato y no depende de que el modelo «obedezca».
"""
import re
from decimal import Decimal

from .biblioteca import normalizar

NUMERO = re.compile(r"(?<![\w.,])\d+(?:[.,]\d+)?(?![\w])")
VALOR = r"(?<![\w.,+\-−])([0-9]{1,6}(?:[.,][0-9]{1,6})?)"


def _decimal(coincidencia):
    return Decimal(coincidencia.group(1).replace(",", "."))


def _formato(valor):
    return f"{valor:.6f}".rstrip("0").rstrip(".").replace(".", ",")


def _exacto(valor):
    return format(valor.normalize(), "f").replace(".", ",")


def calculo_comprobado(pregunta, fragmentos):
    """Resuelve casos de una etapa con datos explícitos en la pregunta y fórmula en su fuente."""
    if re.search(r"[-−+]\s*[0-9]", pregunta):
        return None
    titulos = {f.titulo for f in fragmentos}
    texto = normalizar(pregunta)
    cantidad = len(NUMERO.findall(texto))
    if titulos & {"Ley de Amdahl", "Amdahl aplicado al paralelismo"} and cantidad == 2:
        porcentaje = re.search(
            VALOR + r"\s*%\s+(?:del\s+(?:tiempo|programa)\b|de\s+(?:su\s+tiempo|un\s+programa)\b)", texto,
        )
        factor = re.search(VALOR + r"(?:\s+veces\b|\s*×)", texto)
        if factor is None:
            factor = re.search(r"\bfactor\s+(?:de\s+)?" + VALOR + r"\b", texto)
        if porcentaje and factor and not re.search(r"\bno\s+$", texto[:factor.start()]):
            f, s = _decimal(porcentaje) / 100, _decimal(factor)
            if 0 <= f <= 1 and s >= 1:
                tiempo = (1 - f) + f / s
                aceleracion = 1 / tiempo
                resultado = _formato(aceleracion)
                operador = "=" if Decimal(resultado.replace(",", ".")) * tiempo == 1 else "≈"
                resumen = resultado if operador == "=" else f"≈ {resultado}"
                return (f"**Cálculo comprobado: {resumen}×.**\n\n"
                        f"Con f = {_exacto(f)} del tiempo original y s = {_exacto(s)}, "
                        f"la parte que queda igual es {_exacto(1 - f)}. "
                        f"La aceleración total es 1 / ({_exacto(1 - f)} + {_exacto(f)} / {_exacto(s)}) "
                        f"{operador} {resultado}×.")
    if ("Tiempo medio de acceso (AMAT)" in titulos and cantidad == 3
            and not re.search(r"\b(?:multinivel|[2-9] niveles|dos niveles|l[1-9])\b", texto)):
        acierto = re.search(VALOR + r"\s*ns\s+(?:de\s+)?acierto\b", texto)
        fallos = re.search(VALOR + r"\s*%\s+(?:de\s+)?fallos\b", texto)
        penalizacion = re.search(VALOR + r"\s*ns\s+(?:de\s+)?penalizacion\b", texto)
        if acierto and fallos and penalizacion:
            a, f, p = _decimal(acierto), _decimal(fallos) / 100, _decimal(penalizacion)
            if 0 <= f <= 1:
                amat = a + f * p
                resultado = _formato(amat)
                operador = "=" if Decimal(resultado.replace(",", ".")) == amat else "≈"
                resumen = resultado if operador == "=" else f"≈ {resultado}"
                return (f"**Cálculo comprobado: {resumen} ns.**\n\n"
                        f"AMAT = tiempo de acierto + tasa de fallos × penalización por fallo "
                        f"= {_exacto(a)} ns + {_exacto(f)} × {_exacto(p)} ns {operador} {resultado} ns.")
    return None


def regla_comprobada(pregunta, fragmentos):
    """Resuelve comparaciones concretas cuya regla está explícita en los apuntes."""
    texto = normalizar(pregunta)
    titulos = {f.titulo for f in fragmentos}
    if ("Políticas de escritura" in titulos and all(re.search(rf"\b{nombre}\b", texto) for nombre in ("wthru", "wback"))
            and re.search(r"\b(?:diferencia|compara|comparar|frente a|vs|ventaja)\b", texto)):
        return (
            "**Regla comprobada: la diferencia es cuándo se actualiza el nivel inferior.**\n\n"
            "En un acierto, **write-through** envía la escritura a la caché y al nivel inferior. "
            "**Write-back** actualiza la copia en caché y marca la línea como sucia (D = 1). "
            "Si esa línea sale, se escribe su contenido en el nivel inferior. "
            "Varias escrituras en la misma línea pueden así convertirse en una sola actualización hacia abajo."
        )
    if not ("TLB" in titulos and "tlb" in texto and "dram" in texto
            and re.search(r"\b(?:dos|2)\s+(?:lecturas?|accesos?)\b", texto)):
        return None
    return (
        "**Regla comprobada: no hay un número fijo de lecturas que evite un acierto en la TLB.**\n\n"
        "Un acierto reutiliza la traducción y evita consultar la tabla de páginas. "
        "Todavía queda acceder al dato. En el ejemplo de los apuntes, con una tabla de un nivel "
        "y sin cachés, un fallo requiere dos accesos a DRAM, uno para la traducción y otro para el dato. "
        "En esas mismas condiciones, un acierto requiere solo el acceso al dato, así que ahorra uno."
    )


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
