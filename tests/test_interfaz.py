"""Interfaz en un navegador real (Chromium con Playwright).

Cada servidor de estas pruebas ejecuta los dos procesos de ARCO.AI con el
GPIO simulado. La IA puede ser el motor simulado, un Ollama falso (tests/conftest.py,
no ejecuta ningún modelo) o una dirección donde no escucha nadie.
Si Playwright o su Chromium no están instalados, estas pruebas se SALTAN (no fallan):
    pip install playwright && python -m playwright install chromium
`python scripts/comprobar_entorno.py` dice qué falta.
"""
import os
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from conftest import _OllamaFalso

sync_api = pytest.importorskip("playwright.sync_api")
RAIZ = Path(__file__).resolve().parent.parent
TAMANOS = [(1920, 1080), (1366, 768), (1280, 720), (1024, 600), (800, 480), (390, 844)]


class OllamaLento(_OllamaFalso):
    """Responde despacio, como la Raspberry: así se ven los estados intermedios."""
    trozos = ["La **caché** guarda ", "copias de los datos ", "que la CPU usará pronto.\n\n",
              "Funciona gracias a la **localidad**.\n\n", "- **Acierto:** el dato está.\n",
              "- **Fallo:** se trae el bloque.\n\n", "¿Por qué se trae un bloque entero?"]
    retardo = 0.35
    peticiones = []


def arrancar(puerto, ia_url, **extra):
    entorno = dict(os.environ, ARCO_SIMULAR="1", ARCO_IA_URL=ia_url, ARCO_PUERTO=str(puerto), **extra)
    proc = subprocess.Popen([sys.executable, "-m", "arco"], cwd=RAIZ, env=entorno,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    url = f"http://127.0.0.1:{puerto}"
    for _ in range(60):
        try:
            urllib.request.urlopen(url + "/api/sistema", timeout=1)
            break
        except OSError:
            time.sleep(0.2)
    return proc, url


def parar(proc):
    proc.terminate()
    proc.wait(timeout=15)


def servir_ollama(clase, puerto):
    s = ThreadingHTTPServer(("127.0.0.1", puerto), clase)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s


@pytest.fixture(scope="module")
def servidor():                      # motor simulado: respuestas rápidas con el texto de los apuntes
    proc, url = arrancar(5077, "simulado")
    yield url
    parar(proc)


@pytest.fixture(scope="module")
def servidor_lento():                # Ollama falso y lento
    OllamaLento.peticiones = []
    falso = servir_ollama(OllamaLento, 11971)
    proc, url = arrancar(5079, "http://127.0.0.1:11971")
    yield url
    parar(proc)
    falso.shutdown()


@pytest.fixture(scope="module")
def navegador():
    with sync_api.sync_playwright() as p:
        try:
            ejecutable = os.environ.get("ARCO_TEST_CHROMIUM")
            b = p.chromium.launch(executable_path=ejecutable)
        except Exception as error:   # Playwright instalado pero sin su Chromium
            pytest.skip(f"Chromium de Playwright no disponible ({type(error).__name__}). "
                        "Instálalo con: python -m playwright install chromium")
        yield b
        b.close()


def entrar(pg, url, usuario="alumno", clave="clave-de-prueba-1"):
    """Abre sesión por la API (page.request comparte las cookies con la página)."""
    csrf = pg.request.get(url + "/api/auth/yo").json()["csrf"]
    datos = {"usuario": usuario, "contrasena": clave, "confirmar": clave}
    r = pg.request.post(url + "/api/auth/registro", data=datos, headers={"X-CSRF-Token": csrf})
    if r.status == 409:
        r = pg.request.post(url + "/api/auth/entrar", data=datos, headers={"X-CSRF-Token": csrf})
    assert r.ok, r.text()


def abrir(navegador, url, ancho=1280, alto=800, usuario="alumno", **opciones):
    # wait_for_function de Playwright evalúa texto (eval) y la CSP de ARCO.AI lo prohíbe, como debe.
    # Por eso estas pruebas la saltan; test_csp_real abre la web CON la CSP y comprueba que nada choca.
    opciones.setdefault("bypass_csp", True)
    pg = navegador.new_page(viewport={"width": ancho, "height": alto}, **opciones)
    entrar(pg, url, usuario)
    pg.errores = []
    pg.on("console", lambda m: pg.errores.append(m.text)
          if m.type == "error" and "status of 4" not in m.text and "status of 5" not in m.text else None)
    pg.on("pageerror", lambda e: pg.errores.append(str(e)))
    pg.goto(url)
    pg.wait_for_function("document.documentElement.dataset.estado !== 'arrancando'", timeout=10000)
    pg.wait_for_selector(".modulo", state="attached")
    return pg


def estado(pg):
    return pg.evaluate("document.documentElement.dataset.estado")


def esperar_estado(pg, valor, segundos=20):
    pg.wait_for_function(f"document.documentElement.dataset.estado === '{valor}'", timeout=segundos * 1000)


def esperar_respuesta(pg, n):
    """Espera a que la respuesta número n (desde 1) esté terminada."""
    pg.wait_for_function(f"document.querySelectorAll('.msg.ia.ok, .msg.ia.error, .msg.ia.enfriando').length >= {n}",
                         timeout=20000)


def caja(pg, selector):
    return pg.locator(selector).first.bounding_box()


@pytest.fixture
def pagina(navegador, servidor):
    pg = abrir(navegador, servidor)
    yield pg
    assert pg.errores == []
    pg.close()


# ---------------------------------------------------------------- primera visita
def test_primera_visita_portada(pagina):
    pg = pagina
    assert pg.evaluate("document.documentElement.dataset.modo") == "portada"
    assert pg.locator(".modulo").count() == 4
    titulos = pg.locator(".modulo h2").all_inner_texts()
    assert titulos == ["Rendimiento", "Memoria caché", "Memoria virtual", "Paralelismo"]
    assert caja(pg, "#chip")["width"] >= 180           # el procesador es el protagonista
    assert pg.locator("#zocalo #chip").count() == 1
    assert pg.locator("#comprobaciones").count() == 0                  # la portada ya no lleva la línea de comprobaciones
    assert estado(pg) == "listo"
    assert pg.locator(".consola").is_hidden()


def test_pregunta_escrita_y_fuentes(pagina):
    pg = pagina
    pg.fill("#pregunta", "¿Qué es la TLB?")
    pg.keyboard.press("Enter")
    esperar_respuesta(pg, 1)
    assert pg.evaluate("document.documentElement.dataset.modo") == "conversacion"
    assert pg.locator("#ranuraDado #chip").count() == 1   # el procesador pasa a la columna derecha
    ultima = pg.locator(".msg.ia").last
    assert "TLB" in ultima.inner_text()
    assert ultima.locator(".etiqueta.simulada").count() == 1   # el modo simulado se dice siempre
    assert ultima.locator(".fuentes button").count() >= 1
    assert pg.input_value("#pregunta") == ""


def test_pregunta_de_ejemplo(navegador, servidor):
    pg = abrir(navegador, servidor)
    pg.evaluate("document.documentElement.dataset.modo = 'portada'")   # la portada aunque haya historial
    n = pg.locator(".msg.ia").count()
    pregunta = pg.locator(".modulo .ejemplo").nth(2).inner_text()
    pg.locator(".modulo .ejemplo").nth(2).click()
    esperar_respuesta(pg, n + 1)
    assert pregunta in pg.locator(".msg.alumno").last.inner_text()
    assert pg.errores == []
    pg.close()


def test_visita_posterior_recupera_la_conversacion(pagina):
    pg = pagina                      # ya hay preguntas de las pruebas anteriores
    assert pg.evaluate("document.documentElement.dataset.modo") == "conversacion"
    assert pg.locator(".msg.alumno").count() >= 2
    assert pg.locator(".consola").is_visible()
    assert pg.locator(".portada").is_hidden()


# ---------------------------------------------------------------- repaso
def test_repaso_por_tema_con_velo(pagina):
    pg = pagina
    n = pg.locator(".msg.ia").count()
    pg.locator("#practicar button", has_text="Memoria virtual").click()
    esperar_respuesta(pg, n + 1)
    tarjeta = pg.locator(".msg.alumno.repaso").last
    assert "Repaso de Memoria virtual" in tarjeta.inner_text()
    respuesta = pg.locator(".msg.ia.de-repaso").last
    assert respuesta.locator(".velo").is_visible()          # primero se piensa
    assert respuesta.locator(".cuerpo").is_hidden()
    respuesta.locator(".mostrar").click()
    assert respuesta.locator(".cuerpo").is_visible()
    assert respuesta.locator(".fuentes button").first.inner_text().startswith("Memoria virtual")
    # «Otra pregunta de Memoria virtual» mantiene el tema
    otra = respuesta.locator(".otra")
    assert "Memoria virtual" in otra.inner_text()
    otra.click()
    esperar_respuesta(pg, n + 2)
    assert "Repaso de Memoria virtual" in pg.locator(".msg.alumno.repaso").last.inner_text()


def test_pulsador_simulado(pagina):
    pg = pagina
    n = pg.locator(".msg.ia").count()
    pg.click("#abrirCentro")
    pg.click("#pulsador")
    pg.wait_for_function("document.getElementById('pulsadorTexto').textContent.startsWith('Pulsado')")
    pg.keyboard.press("Escape")
    esperar_respuesta(pg, n + 1)
    assert "Pulsador de la placa" in pg.locator(".msg.alumno.repaso").last.inner_text()


def test_diagnostico_simulado_respeta_cuentas(navegador, tmp_path):
    proc, url = arrancar(5191, "simulado", ARCO_SEGUNDO_MODULO="1", ARCO_DB=str(tmp_path / "pulsadores.db"))
    paginas = []
    try:
        for modulo, nombre in ((1, "alumno_uno"), (2, "alumno_dos")):
            pagina = abrir(navegador, url, ancho=390, alto=844, usuario=nombre)
            paginas.append(pagina)
            pagina.locator("#abrirCentro").click()
            pagina.get_by_role("button", name="Probar pulsadores").click()
            panel = pagina.get_by_role("dialog", name="Prueba de pulsadores")
            panel.get_by_role("button", name=f"Simular pulsador {modulo}").click()
            sync_api.expect(panel.locator(f'[data-modulo="{modulo}"] .cuenta-pulsador')).to_have_text(
                "1 detectadas · 1 enviadas al tutor"
            )
            elemento = panel.locator("#eventosPulsador li")
            sync_api.expect(elemento).to_have_text(f"#{modulo} · Módulo {modulo} · repaso enviado")
            pagina.keyboard.press("Escape")
            esperar_respuesta(pagina, 1)
            sync_api.expect(pagina.locator(".msg.ia")).to_have_count(1)
            assert pagina.errores == []
        assert paginas[0].request.get(url + "/api/estado").json()["ids"] == [1]
        assert paginas[1].request.get(url + "/api/estado").json()["ids"] == [2]
    finally:
        for pagina in paginas:
            pagina.close()
        parar(proc)


def test_pulsador_navega_y_responde_en_el_test(navegador, tmp_path):
    proc, url = arrancar(5192, "simulado", ARCO_DB=str(tmp_path / "test-pulsador.db"))
    pg = None
    try:
        pg = abrir(navegador, url, usuario="pulsador_test")
        pg.click("#abrirProgreso")
        pg.click("[data-test=memoria_cache]")
        sync_api.expect(pg.locator("[data-control-estado]")).to_have_text("Pulsador listo.")
        csrf = pg.request.get(url + "/api/auth/yo").json()["csrf"]

        def pulsar(mantener=False):
            respuesta = pg.request.post(url + "/api/simular-pulsador",
                                        data={"mantener": mantener}, headers={"X-CSRF-Token": csrf})
            assert respuesta.ok

        sync_api.expect(pg.locator(".test-opcion.en-foco b")).to_have_text("A")
        for letra in ("B", "C"):
            pulsar()
            sync_api.expect(pg.locator(".test-opcion.en-foco b")).to_have_text(letra)
        assert pg.request.get(url + "/api/progreso").json()["respondidas"] == 0
        pulsar(mantener=True)
        sync_api.expect(pg.locator(".test-correccion.bien, .test-correccion.mal")).to_be_visible()
        assert pg.request.get(url + "/api/progreso").json()["respondidas"] == 1
        assert pg.request.get(url + "/api/estado").json()["mensajes"] == []
        pulsar(mantener=True)
        sync_api.expect(pg.locator("#progresoTitulo")).to_have_text("Pregunta 2 de 6")
        sync_api.expect(pg.locator(".test-opcion.en-foco b")).to_have_text("A")
        pg.click("[data-salir]")
        pulsar()
        esperar_respuesta(pg, 1)
        assert pg.errores == []
    finally:
        if pg is not None:
            pg.close()
        parar(proc)


def test_cajon_de_apuntes_y_teclado(pagina):
    pg = pagina
    boton = pg.locator(".msg.ia .fuentes button:visible").first
    boton.click()
    dialogo = pg.locator("#dialogoFuente")
    dialogo.wait_for(state="visible")
    assert pg.inner_text("#fuenteRef").strip() != ""
    pg.keyboard.press("Escape")
    dialogo.wait_for(state="hidden")
    assert pg.evaluate("document.activeElement.closest('.fuentes') !== null")   # el foco vuelve
    pg.keyboard.press("/")
    assert pg.evaluate("document.activeElement.id") == "pregunta"


# ---------------------------------------------------------------- respuesta lenta: estados, LED y opciones de Ollama
def test_respuesta_lenta_estados_y_led(navegador, servidor_lento):
    pg = abrir(navegador, servidor_lento)
    pg.fill("#pregunta", "¿Cómo funciona la caché?")
    pg.keyboard.press("Enter")
    esperar_estado(pg, "generando")
    pg.wait_for_function("document.getElementById('led').classList.contains('encendido')")
    assert "palabras" in pg.inner_text("#consolaDetalle")
    assert pg.locator(".msg.ia.escribiendo").count() == 1
    esperar_estado(pg, "listo")
    pg.wait_for_function("!document.getElementById('led').classList.contains('encendido')")
    assert "tokens/s" in pg.locator(".msg.ia .medida").last.inner_text()
    peticion = OllamaLento.peticiones[-1]
    assert peticion["options"]["num_thread"] == 1 and peticion["options"]["num_predict"] == 128
    # la explicación ampliada pide más tokens
    pg.locator(".msg.ia .ampliar").last.click()
    pg.wait_for_selector(".msg.alumno .amp")
    esperar_respuesta(pg, 2)
    assert OllamaLento.peticiones[-1]["options"]["num_predict"] == 192
    assert pg.locator(".msg.ia .etiqueta").last.inner_text() == "Explicación ampliada"
    assert pg.errores == []
    pg.close()


# ---------------------------------------------------------------- fallo y reconexión
def test_fallo_de_ollama_y_reconexion(navegador):
    proc, url = arrancar(5081, "http://127.0.0.1:11972")   # aún no escucha nadie
    try:
        pg = abrir(navegador, url)
        esperar_estado(pg, "error")
        pg.click("#abrirCentro")                                 # modo estudio: «Volver a comprobar» está en el centro
        assert pg.locator("#cComprobar").is_visible()
        pg.keyboard.press("Escape")
        pg.wait_for_function("!document.getElementById('dialogoCentro').open")
        pg.fill("#pregunta", "¿Qué es el CPI?")
        pg.keyboard.press("Enter")
        pg.wait_for_selector(".msg.ia.error")
        aviso = pg.locator(".msg.ia.error .aviso-msg")
        assert "Ollama" in aviso.inner_text()
        # Ollama vuelve: «Volver a comprobar» y «Reintentar»
        falso = servir_ollama(_OllamaFalso, 11972)
        try:
            pg.click("#abrirCentro")
            pg.click("#cComprobar")
            esperar_estado(pg, "listo")
            pg.keyboard.press("Escape")
            pg.locator(".msg.ia.error .reintentar").click()
            pg.wait_for_selector(".msg.ia.ok")
            assert "bloques" in pg.locator(".msg.ia.ok").last.inner_text()
        finally:
            falso.shutdown()
        assert pg.errores == []
        pg.close()
    finally:
        parar(proc)


# ---------------------------------------------------------------- protección térmica (sensor simulado con un fichero)
def test_enfriamiento_rechaza_y_se_recupera(navegador, tmp_path):
    sensor = tmp_path / "temp"
    sensor.write_text("55000")
    proc, url = arrancar(5082, "simulado", ARCO_SENSOR_TEMP=str(sensor))
    try:
        pg = abrir(navegador, url)
        pg.wait_for_function("document.getElementById('temp').textContent === '55,0'", timeout=8000)
        sensor.write_text("82500")
        esperar_estado(pg, "enfriando", 10)
        assert pg.evaluate("document.documentElement.dataset.calor") == "1"   # ahorro de movimiento
        pg.fill("#pregunta", "¿Qué es la TLB?")
        pg.keyboard.press("Enter")
        pg.wait_for_selector("#aviso.calor")
        assert "82,5 °C" in pg.inner_text("#aviso")
        assert pg.input_value("#pregunta") == "¿Qué es la TLB?"       # la pregunta no se pierde
        assert "Enfriándose" in pg.inner_text("#tempPalabra")
        sensor.write_text("61000")
        esperar_estado(pg, "listo", 10)
        pg.click("#botonEnviar")
        esperar_respuesta(pg, 1)
        assert pg.errores == []
        pg.close()
    finally:
        parar(proc)


# ---------------------------------------------------------------- movimiento reducido
def test_movimiento_reducido(navegador, servidor):
    pg = abrir(navegador, servidor, reduced_motion="reduce")
    animaciones = pg.evaluate("""[...document.querySelectorAll('#chip *, .estado-barra i, .msg')]
        .map(e => getComputedStyle(e).animationName).filter(n => n !== 'none')""")
    assert animaciones == []
    # todo sigue funcionando sin animaciones
    n = pg.locator(".msg.ia").count()
    pg.fill("#pregunta", "¿Qué es el GIL?")
    pg.keyboard.press("Enter")
    esperar_respuesta(pg, n + 1)
    assert pg.errores == []
    pg.close()


# ---------------------------------------------------------------- tamaños de pantalla
@pytest.mark.parametrize("ancho,alto", TAMANOS)
def test_tamanos_sin_desbordes(navegador, servidor, ancho, alto):
    pg = abrir(navegador, servidor, ancho, alto)
    for modo in ("portada", "conversacion"):
        pg.evaluate(f"document.documentElement.dataset.modo = '{modo}'")
        # nada se sale por la derecha (salvo dentro de una fila con desplazamiento propio)
        fuera = pg.evaluate("""[...document.querySelectorAll('body *')].filter(e => {
            const r = e.getBoundingClientRect();
            if (!r.width || r.right <= innerWidth + 1) return false;
            for (let a = e.parentElement; a; a = a.parentElement)
              if (['auto', 'scroll'].includes(getComputedStyle(a).overflowX)) return false;
            return true }).map(e => e.className)""")
        assert fuera == [], f"{modo}: se salen por la derecha {fuera}"
        assert pg.evaluate("document.scrollingElement.scrollWidth <= innerWidth")
    pg.evaluate("document.documentElement.dataset.modo = 'portada'")
    # botones con tamaño suficiente para tocarlos
    pequenos = pg.evaluate("""[...document.querySelectorAll('button')].filter(b => {
        const r = b.getBoundingClientRect(); return r.width && r.height && r.height < 32 && !b.classList.contains('ejemplo') }).length""")
    assert pequenos == 0
    # los cuatro temas caben a la vista en pantallas de 1024×600 o más
    if alto >= 600 and ancho >= 1024:
        redactor = caja(pg, "#formulario")
        for i in range(4):
            m = pg.locator(".modulo").nth(i).bounding_box()
            assert m["y"] + m["height"] <= redactor["y"] + 1, f"el módulo {i} queda tapado"
    assert pg.errores == []
    pg.close()


# ---------------------------------------------------------------- el procesador vivo
def test_diagrama_vivo_sigue_al_backend(navegador, servidor_lento):
    pg = abrir(navegador, servidor_lento)
    version = pg.text_content("#dVersion")
    n = pg.locator(".msg.ia").count()
    pg.fill("#pregunta", "¿Qué es la localidad de la caché?")
    pg.keyboard.press("Enter")
    esperar_estado(pg, "generando")
    # mientras escribe: etapa WB ocupada por esta pregunta, vigilante vivo, LED encendido, apunte en uso
    pg.wait_for_function("document.querySelector('[data-etapa=WB]').classList.contains('llena')")
    assert pg.text_content("[data-etapa=WB] .ocupa").startswith("#")
    assert pg.locator("#bVigilante.vivo").count() == 1
    pg.wait_for_function("document.querySelector('.led-dado').classList.contains('encendido')")
    assert pg.locator("#celdas .celda.activa").count() >= 1
    assert pg.text_content("#dOllama") == "envía texto"
    esperar_respuesta(pg, n + 1)
    pg.wait_for_function("!document.querySelector('[data-etapa=WB]').classList.contains('llena')")
    assert pg.locator("#bVigilante.vivo").count() == 0                 # el hilo vigilante ya no existe
    assert pg.locator("#celdas .celda.usada").count() >= 1             # el apartado queda «cargado»
    assert pg.locator("#celdas .celda").count() == 39                  # una casilla por apartado
    assert pg.text_content("#dVersion") != version                       # el Lock ha protegido cambios
    assert "fallo" in pg.inner_text("#dadoInfo")                       # aciertos y fallos de la metáfora
    assert pg.errores == []
    pg.close()


def test_bloques_del_diagrama_dicen_que_codigo_son(pagina):
    pg = pagina
    etiquetas = pg.evaluate("[...document.querySelectorAll('#chip .bloque')].map(b => b.getAttribute('aria-label'))")
    assert len(etiquetas) == 13 and all(etiquetas)
    pg.click("#abrirCentro")
    pg.focus("#bRegistro")
    assert "arco/registro.py" in pg.inner_text("#dadoInfo")
    pg.focus("#bVigilante")
    assert "Vigilante" in pg.inner_text("#dadoInfo")
    assert pg.locator(".dado-leyenda").count() == 0                    # sin leyenda: la metáfora la explica cada bloque
    pg.focus("#bCache")
    assert "Metáfora" in pg.inner_text("#dadoInfo")


def test_ampliar_el_diagrama(pagina):
    pg = pagina
    pg.evaluate("document.documentElement.dataset.modo === 'conversacion' || document.querySelector('.modulo .ejemplo').click()")
    pg.wait_for_function("document.documentElement.dataset.modo === 'conversacion'")
    pg.evaluate("document.querySelector('#interruptorPanel').click()")   # modo monitorización
    pg.click("#ranuraDado")
    assert pg.locator("#ranuraAmpliada #chip").count() == 1
    assert caja(pg, "#chip")["width"] > 400
    pg.keyboard.press("Escape")
    pg.wait_for_function("document.querySelector('#ranuraDado #chip') !== null")


# ---------------------------------------------------------------- laboratorio (ejemplos de los apuntes)
def test_laboratorio_cache(pagina):
    pg = pagina
    pg.set_viewport_size({"width": 800, "height": 480})
    pg.click("#abrirLab")
    pg.wait_for_selector("#labBits .etq")
    texto = pg.inner_text("#labBits")
    assert "17 bits" in texto and "9 bits" in texto and "6 bits" in texto   # ejemplo de los apuntes
    pg.click("[data-sec=secuencial]")
    assert "87,5 %" in pg.inner_text("#labTasa")                            # 1 fallo y 7 aciertos
    pg.click("[data-sec=conflicto]")
    assert pg.locator("#labTraza li.fallo").count() == 6
    pg.select_option("#labVias", "4")
    assert "19 bits" in pg.inner_text("#labBits") and "7 bits" in pg.inner_text("#labBits")
    assert pg.locator("#labTraza li.fallo").count() == 2                   # con 4 vías solo fallan al principio
    # paso a paso: cada acceso explica por qué acierta o falla, y la tabla de líneas se actualiza
    pg.click("#labPasoAPaso")
    pg.click("#labSiguiente")
    assert "vía libre" in pg.inner_text("#labTasa") or "vacía" in pg.inner_text("#labTasa")
    pg.click("#labSiguiente")
    assert "Paso 2 de 6" in pg.inner_text("#labTasa")
    assert pg.locator("#labLineas tr.elegida").count() == 1
    pg.click("#labReiniciar")
    assert pg.locator("#labTraza li").count() == 0
    pg.fill("#labFallos", "5")
    pg.dispatch_event("#labFallos", "input")
    assert "1,60 ns" in pg.inner_text("#labAmat")
    assert pg.locator("#lab").evaluate("(e) => e.scrollWidth <= e.clientWidth + 1")
    pg.keyboard.press("Escape")


def test_laboratorio_memoria_virtual_y_amdahl(pagina):
    pg = pagina
    pg.set_viewport_size({"width": 800, "height": 480})
    pg.click("#abrirLab")
    pg.wait_for_selector("#pestana-virtual")
    pg.click("#pestana-virtual")
    pg.click("[data-dir='0x00005F20']")
    assert "TLB miss" in pg.inner_text("#mvResultado") and "0x0002AF20" in pg.inner_text("#mvResultado")
    pg.click("[data-dir='0x00005004']")
    assert "TLB hit" in pg.inner_text("#mvResultado")                      # misma página: ya está en la TLB
    pg.click("[data-dir='0x000073E0']")
    assert "fallo de página" in pg.inner_text("#mvResultado")
    pg.click("#pestana-amdahl")
    assert pg.locator("#lab").evaluate("(e) => e.scrollWidth <= e.clientWidth + 1")
    assert "2,50×" in pg.inner_text("#amRes")                              # f = 0,80 y s = 4
    pg.click("[data-f='0.95']")
    assert "5,93×" in pg.inner_text("#amRes") and "74 %" in pg.inner_text("#amRes")
    pg.locator(".fuente-lab button", has_text="Amdahl aplicado al paralelismo").click()
    pg.locator("#dialogoFuente").wait_for(state="visible")
    assert pg.inner_text("#fuenteTitulo") == "Amdahl aplicado al paralelismo"
    pg.keyboard.press("Escape")
    pg.keyboard.press("Escape")


def test_laboratorio_envia_los_valores_al_tutor(pagina):
    pg = pagina
    casos = [
        ("#pestana-cache", "#labCuentas", lambda: pg.select_option("#labVias", "4"),
         ("4 vías", "19 bits", "0x00008040")),
        ("#pestana-cache", "#labAmat", lambda: pg.fill("#labFallos", "10"),
         ("10,0 %", "2,20 ns")),
        ("#pestana-virtual", "#mvResultado", lambda: pg.click("[data-dir='0x000073E0']"),
         ("0x000073E0", "V=0", "fallo de TLB")),
        ("#pestana-amdahl", "#amRes", lambda: pg.click("[data-f='0.95']"),
         ("0.95", "8 núcleos", "5,93×")),
    ]
    for pestana, resultado, preparar, esperado in casos:
        pg.click("#abrirLab")
        pg.click(pestana)
        preparar()
        with pg.expect_request(lambda r: r.url.endswith("/api/preguntar")) as envio:
            pg.click(resultado + " + button")
        datos = envio.value.post_data_json
        assert not datos["detalle"]
        assert all(dato in datos["texto"] for dato in esperado)
        assert not pg.locator("#dialogoLab").is_visible()


# ---------------------------------------------------------------- historial (SQLite)
def test_historial(pagina):
    pg = pagina
    if not pg.locator(".msg.ia.ok").count():
        pg.locator(".modulo .ejemplo").first.click()
        esperar_respuesta(pg, 1)
    pg.wait_for_timeout(500)
    pg.click("#abrirHistorial")
    pg.wait_for_selector("#historial dl")
    assert int(pg.inner_text("#historial dd >> nth=0")) >= 1
    assert pg.locator("#historial table tbody tr").count() >= 1
    pg.keyboard.press("Escape")


# ---------------------------------------------------------------- fiabilidad visible: límite de tokens y cifras sin fuente
class OllamaCifras(_OllamaFalso):
    trozos = ["La caché ", "guarda bloques y ", "tarda 37 ns en responder"]
    done_reason = "length"
    peticiones = []


def test_avisos_de_fiabilidad_y_copiar(navegador):
    falso = servir_ollama(OllamaCifras, 11973)
    proc, url = arrancar(5083, "http://127.0.0.1:11973")
    try:
        pg = abrir(navegador, url)
        esperar_estado(pg, "listo")
        pg.fill("#pregunta", "¿Qué es la caché?")
        pg.keyboard.press("Enter")
        esperar_respuesta(pg, 1)
        respuesta = pg.locator(".msg.ia").last
        assert respuesta.locator(".nota-msg.limite").is_visible()
        cifras = respuesta.locator(".nota-msg.cifras")
        assert cifras.is_visible() and "37" in cifras.inner_text()
        respuesta.locator(".copiar").click()
        pg.wait_for_function("['Copiada', 'No se ha podido copiar'].includes(document.querySelector('.msg.ia .copiar').textContent)")
        assert pg.errores == []
        pg.close()
    finally:
        parar(proc)
        falso.shutdown()


# ---------------------------------------------------------------- la CSP real no rompe nada
def test_csp_real(navegador, servidor):
    """Con la Content-Security-Policy activa: carga, laboratorio (import dinámico), historial y una pregunta."""
    pg = navegador.new_page(viewport={"width": 1366, "height": 768})
    entrar(pg, servidor)
    avisos = []
    pg.on("console", lambda m: avisos.append(m.text) if m.type in ("error", "warning") else None)
    pg.on("pageerror", lambda e: avisos.append(str(e)))
    respuesta = pg.goto(servidor)
    assert "script-src 'self'" in respuesta.headers["content-security-policy"]
    pg.wait_for_selector(".modulo", state="attached")
    pg.wait_for_selector("#celdas .celda", state="attached")
    pg.click("#abrirLab")
    pg.wait_for_selector("#labBits .etq")
    pg.keyboard.press("Escape")
    pg.click("#abrirHistorial")
    pg.wait_for_selector("#historial dl, #historial .vacio")
    pg.keyboard.press("Escape")
    pg.click("#abrirProgreso")                                       # import dinámico de progreso.js con la CSP
    pg.wait_for_selector(".prog-temas .prog-tema")
    pg.click("#cerrarProgreso")
    n = pg.locator(".msg.ia.ok").count()
    pg.fill("#pregunta", "¿Qué es la memoria virtual?")
    pg.keyboard.press("Enter")
    pg.locator(".msg.ia.ok").nth(n).wait_for(timeout=20000)
    assert [a for a in avisos if "Content Security Policy" in a or "Refused" in a] == []
    assert avisos == []
    pg.close()


def test_cancelar_antes_del_primer_token(navegador):
    class Silencioso(_OllamaFalso):
        mudo = 30
        mudo_tras_cabeceras = True
        peticiones = []
        cerradas = []

    falso = servir_ollama(Silencioso, 11977)
    proc, url = arrancar(5087, "http://127.0.0.1:11977", ARCO_IA_PRUEBAS="1")
    pg = None
    try:
        pg = abrir(navegador, url)
        pg.fill("#pregunta", "¿Qué es la TLB?")
        pg.keyboard.press("Enter")
        pg.wait_for_selector(".msg.ia.activa .cancelar")
        pg.wait_for_function("document.querySelector('#dOllama').textContent === 'modo simulado'")
        assert pg.locator("#bOllama.trabaja").count() == 0
        pg.locator(".msg.ia.activa .cancelar").click()
        pg.wait_for_selector(".msg.ia.error")
        assert "Generación cancelada" in pg.locator(".msg.ia.error").inner_text()
        assert Silencioso.cerradas
        Silencioso.mudo = 0
        pg.fill("#pregunta", "¿Qué es la TLB?")
        pg.keyboard.press("Enter")
        pg.wait_for_selector(".msg.ia.ok")
        assert "Demostración simulada" in pg.locator(".msg.ia.ok").inner_text()
    finally:
        if pg is not None:
            pg.close()
        parar(proc)
        falso.shutdown()
        falso.server_close()


# ---------------------------------------------------------------- centro de control y modo estudio
def peticiones_metricas(pg):
    lista = []
    pg.on("request", lambda r: lista.append(time.time()) if "/api/metricas" in r.url else None)
    return lista


def a_conversacion(pg):
    pg.evaluate("document.documentElement.dataset.modo === 'conversacion' || document.querySelector('.modulo .ejemplo').click()")
    pg.wait_for_function("document.documentElement.dataset.modo === 'conversacion'")


def test_modo_estudio_por_defecto(pagina):
    pg = pagina
    a_conversacion(pg)
    assert pg.evaluate("document.documentElement.classList.contains('panel-lateral')") is False
    assert pg.locator(".instrumentos").is_hidden()
    assert caja(pg, ".mensajes")["width"] > 900                     # el chat aprovecha el hueco del panel
    assert pg.locator("#ampliarDado").count() == 0
    assert pg.get_attribute("#interruptorPanel", "aria-checked") == "false"


def test_centro_de_control_abre_y_cierra(pagina):
    pg = pagina
    a_conversacion(pg)
    mensajes = pg.locator(".msg").count()
    for cerrar in ("escape", "x", "fuera"):
        pg.click("#abrirCentro")
        assert pg.evaluate("document.getElementById('dialogoCentro').open")
        pg.wait_for_function("/^\\d+$/.test(document.getElementById('cCpu').textContent)")   # datos reales de /api/metricas
        assert pg.locator("#ranuraCentro #chip").count() == 1
        c = caja(pg, "#dialogoCentro")
        assert c["width"] < 1280 and c["height"] < 800                 # no ocupa toda la pantalla
        if cerrar == "escape":
            pg.keyboard.press("Escape")
        elif cerrar == "x":
            pg.click("#cerrarCentro")
        else:
            pg.mouse.click(5, 795)
        pg.wait_for_function("!document.getElementById('dialogoCentro').open")
        assert pg.locator("#ranuraDado #chip").count() == 1           # el chip vuelve a su sitio
    assert pg.locator(".msg").count() == mensajes                       # la conversación sigue intacta


def test_interruptor_del_panel_y_preferencia(pagina):
    pg = pagina
    a_conversacion(pg)
    n = pg.locator(".msg").count()
    pg.click("#abrirCentro")
    pg.click("#interruptorPanel")
    assert pg.get_attribute("#interruptorPanel", "aria-checked") == "true"
    pg.keyboard.press("Escape")
    pg.wait_for_function("!document.getElementById('dialogoCentro').open")
    assert pg.locator(".instrumentos").is_visible()
    assert pg.locator("#ranuraDado #chip").is_visible()
    assert pg.locator(".ranura-dado .dado-pie").is_hidden()            # sin explicación ni leyenda en el panel compacto
    assert pg.locator(".msg").count() == n
    pg.reload()
    pg.wait_for_selector(".modulo", state="attached")
    assert pg.evaluate("document.documentElement.classList.contains('panel-lateral')")   # se recuerda
    pg.click("#abrirCentro")
    pg.click("#interruptorPanel")
    pg.keyboard.press("Escape")
    pg.reload()
    pg.wait_for_selector(".modulo", state="attached")
    assert not pg.evaluate("document.documentElement.classList.contains('panel-lateral')")


def test_placa_del_panel_abre_el_diagrama(pagina):
    pg = pagina
    a_conversacion(pg)
    pg.evaluate("document.querySelector('#interruptorPanel').click()")
    assert pg.evaluate("document.getElementById('dado').inert")        # sin selección de bloques en el panel
    assert pg.get_attribute("#ranuraDado", "title") == "Explorar Raspberry Pi"
    pg.focus("#ranuraDado")
    pg.keyboard.press("Enter")
    assert pg.locator("#ranuraAmpliada #chip").count() == 1
    assert not pg.evaluate("document.getElementById('dado').inert")   # en el ampliado sí se exploran los bloques
    pg.focus("#bVigilante")
    assert "Vigilante" in pg.inner_text("#dadoInfo")
    pg.keyboard.press("Escape")
    pg.wait_for_function("document.querySelector('#ranuraDado #chip') !== null")


def test_telemetria_solo_cuando_se_ve(pagina):
    pg = pagina
    a_conversacion(pg)
    lista = peticiones_metricas(pg)
    pg.wait_for_timeout(4500)
    assert lista == []                                                   # modo estudio: ninguna petición
    pg.click("#abrirCentro")
    pg.wait_for_function("document.getElementById('dialogoCentro').open")
    pg.wait_for_timeout(600)
    assert len(lista) == 1                                               # al abrir, al momento
    pg.evaluate("document.querySelector('#interruptorPanel').click()")  # panel y centro a la vez
    pg.wait_for_timeout(6200)
    assert 3 <= len(lista) <= 5                                          # un solo reloj de 2 s, sin duplicados
    pg.keyboard.press("Escape")
    pg.evaluate("document.querySelector('#interruptorPanel').click() || true")
    pg.wait_for_function("!document.getElementById('dialogoCentro').open")


def test_placa_de_la_portada_abre_el_diagrama(pagina):
    pg = pagina
    if pg.evaluate("document.documentElement.dataset.modo") != "portada":
        pg.click(".marca")                                               # el logo lleva a la portada
    pg.wait_for_function("document.querySelector('#zocalo #chip') !== null")
    assert pg.evaluate("document.getElementById('dado').inert")          # sin selección de bloques en la portada
    assert pg.locator("#zocalo .dado-pie").is_hidden()                   # ni descripción debajo
    pg.click("#zocalo")
    assert pg.locator("#ranuraAmpliada #chip").count() == 1
    pg.focus("#bOllama")
    assert "Ollama" in pg.inner_text("#dadoInfo")                        # la explicación está en el ampliado
    pg.keyboard.press("Escape")
    pg.wait_for_function("document.querySelector('#zocalo #chip') !== null")
    assert pg.evaluate("document.getElementById('dado').inert")
    assert pg.locator(".modulo").count() == 4


def test_boton_raspberry_a_la_derecha(pagina):
    pg = pagina
    assert pg.evaluate("document.querySelector('.barra').lastElementChild.id") == "abrirCentro"
    assert caja(pg, "#abrirCentro")["x"] > caja(pg, ".estado-barra")["x"]


# ---------------------------------------------------------------- acceso, Mi progreso y tests
def test_pantalla_de_acceso_registro_y_errores(navegador, servidor):
    pg = navegador.new_page(viewport={"width": 1280, "height": 800})
    errores = []
    pg.on("pageerror", lambda e: errores.append(str(e)))
    pg.goto(servidor)
    assert pg.url.endswith("/entrar")                                  # sin sesión: pantalla de acceso
    pg.fill("#usuario", "nadie")
    pg.fill("#contrasena", "clave-incorrecta")
    pg.click("#enviarAcceso")
    pg.wait_for_selector("#errorAcceso:not([hidden])")
    assert "incorrectos" in pg.inner_text("#errorAcceso")
    pg.click("#tabRegistro")
    assert pg.locator("#campoConfirmar").is_visible()
    pg.fill("#usuario", "nuevo_alumno")
    pg.fill("#contrasena", "clave-de-prueba-1")
    pg.fill("#confirmar", "otra-distinta-1")
    pg.click("#enviarAcceso")
    assert "no coinciden" in pg.inner_text("#errorAcceso")             # aviso antes de enviar
    pg.click(".ojo[data-para=contrasena]")
    assert pg.get_attribute("#contrasena", "type") == "text"           # mostrar contraseña
    pg.fill("#confirmar", "clave-de-prueba-1")
    pg.click("#enviarAcceso")
    pg.wait_for_url(servidor + "/")
    pg.wait_for_selector(".modulo", state="attached")
    assert "nuevo_alumno" in pg.inner_text("#titulo")                  # bienvenida personalizada
    pg.click("#botonUsuario")
    pg.click("#menuSalir")
    pg.wait_for_url("**/entrar")
    assert errores == []
    pg.close()


def test_mi_progreso_y_un_test_completo(navegador, servidor):
    pg = abrir(navegador, servidor, usuario="estudiante_test")
    pg.click("#abrirProgreso")
    pg.wait_for_selector(".prog-bienvenida")                           # usuario nuevo: estado inicial sin datos
    assert pg.locator(".prog-tema").count() == 4
    assert "Sin evaluar" in pg.inner_text(".prog-resumen")
    pg.click("[data-test=memoria_cache]")
    for i in range(6):
        pg.wait_for_selector(".test-opcion")
        pg.locator(".test-opcion").first.click()
        pg.wait_for_selector(".test-correccion.bien, .test-correccion.mal")
        assert pg.locator(".test-opcion.correcta").count() == 1
        pg.click("[data-siguiente]")
    pg.wait_for_selector(".test-final")
    pg.click("[data-panel]")
    pg.wait_for_selector(".prog-temas")
    tarjeta = pg.locator(".prog-tema", has_text="Memoria caché")
    assert "6/12 preguntas distintas" in tarjeta.inner_text()
    assert pg.locator(".prog-ultimas li").count() == 6
    assert pg.errores == []
    pg.close()


def test_dos_usuarios_no_ven_lo_mismo(navegador, servidor):
    a = abrir(navegador, servidor, usuario="usuaria_a")
    b = abrir(navegador, servidor, usuario="usuario_b")
    a.fill("#pregunta", "¿Qué es el CPI?")
    a.keyboard.press("Enter")
    a.wait_for_selector(".msg.ia.ok")
    b.wait_for_timeout(800)
    assert b.locator(".msg").count() == 0                              # B no ve la conversación de A
    assert b.evaluate("document.documentElement.dataset.modo") == "portada"
    a.close()
    b.close()
