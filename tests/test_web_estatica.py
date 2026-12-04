"""La página y sus archivos (HTML, CSS, JS y fuentes) se sirven y no dependen de Internet."""
import queue
import re

from arco.biblioteca import Biblioteca
from arco.estado import Estado
from arco.servidor import ESTATICOS, crear_app

from conftest import APUNTES, con_sesion


def cliente():
    return con_sesion(crear_app(Estado(), queue.Queue(), Biblioteca(APUNTES)).test_client())


def test_pagina_y_archivos():
    c = cliente()
    assert b"ARCO" in c.get("/").data
    for ruta in ("/static/app.js", "/static/laboratorio.js", "/static/estilo.css", "/static/fuentes/ibm-plex-sans-latin-400-normal.woff2"):
        assert c.get(ruta).status_code == 200, ruta


def test_sin_recursos_externos():
    """Todo funciona sin Internet: ni CDN ni fuentes remotas."""
    for archivo in ESTATICOS.rglob("*"):
        if archivo.suffix in (".html", ".css", ".js"):
            texto = archivo.read_text(encoding="utf8")
            assert not re.search(r"(src|href)=[\"']https?://|url\([\"']?https?://|import .* from [\"']https?://", texto), archivo.name


def test_peso_total_de_la_web():
    """La web es ligera para la Raspberry: menos de 340 KB contando las fuentes (90 KB) y las páginas de acceso y
    progreso. Límites anteriores: 250 KB (antes del centro de control) y 280 KB (antes de cuentas y tests)."""
    total = sum(f.stat().st_size for f in ESTATICOS.rglob("*") if f.is_file())
    assert total < 340 * 1024, total


def test_temas_traen_sus_apartados():
    """El diagrama dibuja una casilla por apartado: /api/temas los manda todos, sin repetir."""
    temas = cliente().get("/api/temas").get_json()
    apartados = [(t["id"], a) for t in temas for a in t["apartados"]]
    assert len(apartados) == len(set(apartados)) == len(Biblioteca(APUNTES).fragmentos) == 39
