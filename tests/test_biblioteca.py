"""Biblioteca de apuntes y buscador: ranking esperado con preguntas reales."""
import pytest

from arco.biblioteca import Biblioteca, raices

from bateria import ADVERSARIAS, AMBIGUAS, BATERIA, FUERA_DE_TEMARIO, REFORMULADAS
from conftest import APUNTES

B = Biblioteca(APUNTES)


def test_carga_los_cuatro_temas_en_orden():
    assert list(B.temas) == ["rendimiento", "memoria_cache", "memoria_virtual", "paralelismo"]
    for t in B.temas.values():
        assert t.resumen and len(t.preguntas) >= 8, t.id


def test_cada_apartado_tiene_fuente_y_claves():
    for f in B.fragmentos:
        assert f.fuente.startswith(("ALUD", "Elaboración propia")), f.titulo
        assert f.claves, f.titulo
        assert "Fuente:" not in f.texto and "claves:" not in f.texto


@pytest.mark.parametrize("caso", BATERIA, ids=[c["pregunta"][:40] for c in BATERIA])
def test_bateria_primer_resultado_correcto(caso):
    """El PRIMER apartado es el esperado (no basta con que aparezca alguno)."""
    resultado = B.buscar(caso["pregunta"])
    assert resultado, "no encontró nada"
    assert resultado[0].titulo in caso["apartados"], [f.titulo for f in resultado]


def test_casos_que_fallaban_antes():
    """Los tres errores de la auditoría externa."""
    assert B.buscar("¿Cómo funciona la caché?")[0].titulo == "Para qué sirve la caché"
    assert B.buscar("¿Qué es la RAM?")[0].titulo == "Para qué sirve la caché"
    assert B.buscar("¿Puedes explicar el bit de desplazamiento?")[0].titulo.startswith("Partes de una dirección")


def test_sinonimos_academicos():
    assert raices("desplazamiento") == raices("offset")
    assert raices("aciertos") == raices("hit")
    assert raices("memoria principal") == raices("RAM") == raices("DRAM")
    assert raices("write-back") == raices("write back")
    assert raices("bits") == raices("bit") and raices("páginas") == raices("pagina")


@pytest.mark.parametrize("pregunta", FUERA_DE_TEMARIO + ["", "¿?", "hola"])
def test_fuera_del_temario_no_devuelve_nada(pregunta):
    assert B.buscar(pregunta) == []


def test_repaso_restringido_a_su_tema():
    for tema in B.temas:
        for _, pregunta in B.todas_las_preguntas(tema):
            resultado = B.buscar(pregunta, tema=tema)
            assert resultado, pregunta
            assert all(f.tema == tema for f in resultado), pregunta


def test_pocos_apartados_y_contexto_pequeno():
    for caso in BATERIA:
        r = B.buscar(caso["pregunta"])
        assert 1 <= len(r) <= 2
        assert len(r) == 1 or sum(len(f.texto) for f in r) <= 1600


def test_explicar_dice_por_que():
    e = B.explicar("¿Para qué sirve la TLB?")
    a = e["apartados"]
    assert a[0]["titulo"] == "TLB" and "tlb" in a[0]["anclas"] and a[0]["descartado"] is None
    assert a[0]["puntos"] > a[1]["puntos"]
    assert e["palabras"]["tlb"]["clase"] == "asignatura"


def test_explicar_dice_por_que_descarta():
    e = B.explicar("¿Cuántos registros tiene un procesador ARM?")
    assert e["palabras"]["arm"]["clase"] == "desconocida"
    assert all(a["descartado"] for a in e["apartados"])


# ---------------------------------------------------------------- FALLO A: falsos positivos
@pytest.mark.parametrize("pregunta", FUERA_DE_TEMARIO + ADVERSARIAS)
def test_fuera_de_los_apuntes_no_devuelve_nada(pregunta):
    """Negativas y adversarias: no se cita ningún apartado (y por tanto no se llama al modelo)."""
    assert B.buscar(pregunta) == [], [f.titulo for f in B.buscar(pregunta)]


@pytest.mark.parametrize("pregunta,titulo", REFORMULADAS)
def test_reformuladas_encuentran_su_apartado(pregunta, titulo):
    assert B.buscar(pregunta)[0].titulo == titulo


@pytest.mark.parametrize("pregunta,temas", AMBIGUAS)
def test_ambiguas_se_quedan_en_temas_razonables(pregunta, temas):
    r = B.buscar(pregunta)
    assert r and {f.tema for f in r} <= temas


def test_todas_las_preguntas_de_repaso_tienen_apuntes():
    """Ninguna pregunta de repaso se queda sin apartado, ni con tema ni sin él."""
    for tema, pregunta in B.todas_las_preguntas():
        assert B.buscar(pregunta, tema=tema), pregunta
        assert B.buscar(pregunta), pregunta


def test_una_palabra_desconocida_no_basta_para_tumbar_una_buena_pregunta():
    assert B.buscar("¿Qué es la TLB en un Cortex-A76?")[0].titulo == "TLB"


def test_solo_un_numero_no_es_suficiente():
    assert B.buscar("64") == [] and B.buscar("2010") == []


def test_ejemplos_numericos_de_los_apuntes():
    """Cifras clave comprobadas contra ALUD (ver docs/fuentes_alud.md)."""
    texto = {f.titulo: f.texto for f in B.fragmentos}
    assert "1 + 0,05 × 12 = 1,6 ns" in texto["Tiempo medio de acceso (AMAT)"]
    assert "2,92 ns" in texto["Tiempo medio de acceso (AMAT)"]
    assert "speedup 2,5" in texto["Ley de Amdahl"]
    assert "5,44" in texto["De los fallos de caché al CPI"]
    assert "32 − 9 − 6 = 17 bits" in texto["Partes de una dirección: etiqueta, índice y offset"]
    assert "6 fallos en total" in texto["Reemplazo de páginas"]
