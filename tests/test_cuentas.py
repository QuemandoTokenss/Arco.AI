"""Cuentas, seguridad, aislamiento entre usuarios, tests y algoritmo de dominio.

Cada prueba usa su PROPIA base de datos temporal (tmp_path): nunca toca la real.
"""
import os
import queue
import sqlite3
import time
from contextlib import closing

import pytest

from arco import aprendizaje, bd, banco
from arco.biblioteca import Biblioteca
from arco.estado import Estado
from arco.servidor import crear_app

from conftest import APUNTES, con_sesion

CLAVE = "clave-segura-123"


@pytest.fixture
def ruta(tmp_path):
    return tmp_path / "arco.db"


@pytest.fixture
def entorno(ruta):
    estado, cola = Estado(), queue.Queue()
    app = crear_app(estado, cola, Biblioteca(APUNTES), ruta_db=ruta)
    return app, estado, cola


def nuevo(app, nombre, clave=CLAVE):
    return con_sesion(app.test_client(), nombre, clave)


def anonimo(app):
    c = app.test_client()
    c.environ_base["HTTP_X_CSRF_TOKEN"] = c.get("/api/auth/yo").json["csrf"]
    return c


def sql(ruta, consulta, args=()):
    with closing(bd.conectar(ruta)) as con:
        return con.execute(consulta, args).fetchall()


# ---------------------------------------------------------------- registro e inicio de sesión
def test_registro_guarda_un_hash_seguro(entorno, ruta):
    app, _, _ = entorno
    c = anonimo(app)
    r = c.post("/api/auth/registro", json={"usuario": "ana", "contrasena": CLAVE, "confirmar": CLAVE})
    assert r.status_code == 201 and r.json["usuario"] == "ana"
    (h,), = sql(ruta, "SELECT hash FROM usuarios WHERE nombre = 'ana'")
    assert h.startswith("scrypt:") and CLAVE not in h
    datos = b"".join(open(f"{ruta}{s}", "rb").read() for s in ("", "-wal") if os.path.exists(f"{ruta}{s}"))
    assert CLAVE.encode() not in datos                                 # la contraseña no está en ningún sitio
    assert c.get("/api/estado").status_code == 200                     # ya tiene sesión


def test_usuario_duplicado_tambien_con_mayusculas(entorno):
    app, _, _ = entorno
    nuevo(app, "ana")
    for nombre in ("ana", "ANA"):
        r = anonimo(app).post("/api/auth/registro", json={"usuario": nombre, "contrasena": CLAVE, "confirmar": CLAVE})
        assert r.status_code == 409


@pytest.mark.parametrize("datos", [
    {"usuario": "ab", "contrasena": CLAVE, "confirmar": CLAVE},                 # nombre corto
    {"usuario": "x" * 33, "contrasena": CLAVE, "confirmar": CLAVE},             # nombre largo
    {"usuario": "ana maría", "contrasena": CLAVE, "confirmar": CLAVE},          # espacio y tilde
    {"usuario": "<script>", "contrasena": CLAVE, "confirmar": CLAVE},           # intento de XSS
    {"usuario": "ana", "contrasena": "corta", "confirmar": "corta"},            # contraseña corta
    {"usuario": "ana", "contrasena": "a" * 129, "confirmar": "a" * 129},        # contraseña larga
    {"usuario": "ana", "contrasena": CLAVE, "confirmar": CLAVE + "x"},          # no coinciden
    {"usuario": 5, "contrasena": CLAVE, "confirmar": CLAVE},                    # tipo incorrecto
    None,
])
def test_registro_valida_en_el_servidor(entorno, ruta, datos):
    app, _, _ = entorno
    r = anonimo(app).post("/api/auth/registro", json=datos)
    assert r.status_code == 400 and r.json["error"]
    assert sql(ruta, "SELECT COUNT(*) FROM usuarios")[0][0] == 0


def test_credenciales_incorrectas_mismo_mensaje(entorno):
    app, _, _ = entorno
    nuevo(app, "ana")
    mal = anonimo(app).post("/api/auth/entrar", json={"usuario": "ana", "contrasena": "otra-clave-1"})
    no_existe = anonimo(app).post("/api/auth/entrar", json={"usuario": "nadie", "contrasena": "otra-clave-1"})
    assert mal.status_code == no_existe.status_code == 401
    assert mal.json["error"] == no_existe.json["error"]                # no revela qué usuarios existen
    bien = anonimo(app).post("/api/auth/entrar", json={"usuario": "ANA", "contrasena": CLAVE})
    assert bien.status_code == 200 and bien.json["usuario"] == "ana"


def test_inyeccion_sql_en_el_login_no_entra(entorno, ruta):
    app, _, _ = entorno
    nuevo(app, "ana")
    for nombre in ("' OR '1'='1", "ana' --", "ana\"; DROP TABLE usuarios; --"):
        r = anonimo(app).post("/api/auth/entrar", json={"usuario": nombre, "contrasena": "' OR '1'='1"})
        assert r.status_code == 401
    assert sql(ruta, "SELECT COUNT(*) FROM usuarios")[0][0] == 1


def test_cerrar_sesion_invalida_la_cookie_anterior(entorno):
    app, _, _ = entorno
    c = nuevo(app, "ana")
    galleta = c.get_cookie("arco_sesion").value
    assert c.post("/api/auth/salir", json={}).status_code == 200
    assert c.get("/api/estado").status_code == 401
    robada = app.test_client()                                         # alguien que copió la cookie antes de salir
    robada.set_cookie("arco_sesion", galleta)
    assert robada.get("/api/estado").status_code == 401
    assert nuevo(app, "ana").get("/api/estado").status_code == 200     # volver a entrar funciona


def test_rutas_privadas_exigen_sesion(entorno):
    app, _, _ = entorno
    c = app.test_client()
    for ruta_api in ("/api/estado", "/api/progreso", "/api/metricas", "/api/conversaciones", "/api/historial",
                     "/api/sistema", "/api/temas"):
        r = c.get(ruta_api)
        assert r.status_code == 401 and r.json["motivo"] == "sin_sesion", ruta_api
    assert c.get("/").status_code == 302 and c.get("/").location.endswith("/entrar")
    assert c.get("/entrar").status_code == 200
    assert c.get("/static/entrar.js").status_code == 200


def test_csrf_y_origen(entorno):
    app, _, _ = entorno
    c = nuevo(app, "ana")
    token = c.environ_base.pop("HTTP_X_CSRF_TOKEN")
    assert c.post("/api/preguntar", json={"texto": "¿Qué es la TLB?"}).status_code == 403
    assert c.post("/api/preguntar", json={"texto": "¿Qué es la TLB?"}, headers={"X-CSRF-Token": "falso"}).status_code == 403
    r = c.post("/api/preguntar", json={"texto": "¿Qué es la TLB?"},
               headers={"X-CSRF-Token": token, "Origin": "http://atacante.example"})
    assert r.status_code == 403
    assert c.post("/api/preguntar", json={"texto": "¿Qué es la TLB?"}, headers={"X-CSRF-Token": token}).status_code == 200


def test_cookie_de_sesion_segura(entorno):
    app, _, _ = entorno
    r = anonimo(app).post("/api/auth/registro", json={"usuario": "ana", "contrasena": CLAVE, "confirmar": CLAVE})
    galleta = r.headers["Set-Cookie"]
    assert "HttpOnly" in galleta and "SameSite=Strict" in galleta


def test_limite_de_intentos(entorno):
    app, _, _ = entorno
    nuevo(app, "ana")
    nuevo(app, "beto")
    for _ in range(5):
        assert anonimo(app).post("/api/auth/entrar", json={"usuario": "ana", "contrasena": "mala-clave-1"}).status_code == 401
    bloqueado = anonimo(app).post("/api/auth/entrar", json={"usuario": "ana", "contrasena": CLAVE})
    assert bloqueado.status_code == 429 and bloqueado.json["motivo"] == "bloqueado"   # ni con la buena
    assert anonimo(app).post("/api/auth/entrar", json={"usuario": "beto", "contrasena": CLAVE}).status_code == 200


def test_persistencia_tras_reiniciar_flask(ruta):
    app1 = crear_app(Estado(), queue.Queue(), Biblioteca(APUNTES), ruta_db=ruta)
    c = nuevo(app1, "ana")
    galleta = c.get_cookie("arco_sesion").value
    app2 = crear_app(Estado(), queue.Queue(), Biblioteca(APUNTES), ruta_db=ruta)   # «reinicio»: misma base y misma clave
    otra = app2.test_client()
    otra.set_cookie("arco_sesion", galleta)
    assert otra.get("/api/progreso").status_code == 200                # la sesión sigue valiendo
    assert anonimo(app2).post("/api/auth/entrar", json={"usuario": "ana", "contrasena": CLAVE}).status_code == 200
    assert sql(ruta, "SELECT COUNT(*) FROM preguntas WHERE activa = 1")[0][0] == len(banco.PREGUNTAS)


def test_permisos_de_la_base_y_del_secreto(entorno, ruta):
    assert oct(os.stat(ruta).st_mode & 0o777) == "0o600"
    assert oct(os.stat(ruta.parent / "secreto_sesiones").st_mode & 0o777) == "0o600"


# ---------------------------------------------------------------- aislamiento entre usuarios
def test_chat_aislado_entre_usuarios(entorno, ruta):
    app, estado, cola = entorno
    ana, beto = nuevo(app, "ana"), nuevo(app, "beto")
    pid = ana.post("/api/preguntar", json={"texto": "¿Qué es la TLB?"}).json["id"]
    *_, usuario_tarea = cola.get_nowait()
    assert [m["texto"] for m in ana.get("/api/estado").json["mensajes"] if m["rol"] == "alumno"] == ["¿Qué es la TLB?"]
    vista_beto = beto.get("/api/estado").json
    assert vista_beto["mensajes"] == [] and vista_beto["ids"] == []
    sesion = vista_beto["sesion"]
    assert beto.post(f"/api/cancelar/{pid}", json={"sesion": sesion}).status_code == 409   # no puede cancelar lo ajeno
    ids = dict(sql(ruta, "SELECT nombre, id FROM usuarios"))
    assert usuario_tarea == ids["ana"] != ids["beto"]                 # la IA recibe el dueño de la pregunta


def test_conversaciones_e_historial_solo_propios(entorno, ruta):
    app, _, _ = entorno
    ana, beto = nuevo(app, "ana"), nuevo(app, "beto")
    ids = dict(sql(ruta, "SELECT nombre, id FROM usuarios"))
    with closing(bd.conectar(ruta)) as con, con:
        for nombre, pregunta in (("ana", "¿Qué es la TLB?"), ("beto", "¿Qué es el GIL?")):
            con.execute("INSERT INTO respuestas (momento, sesion, origen, tema, pregunta, estado, modo, usuario_id, texto)"
                        " VALUES (?, 's', 'web', NULL, ?, 'ok', 'ollama', ?, 'texto')", (time.time(), pregunta, ids[nombre]))
    assert [c["pregunta"] for c in ana.get("/api/conversaciones").json["conversaciones"]] == ["¿Qué es la TLB?"]
    assert [c["pregunta"] for c in beto.get("/api/conversaciones").json["conversaciones"]] == ["¿Qué es el GIL?"]
    ultimas = ana.get("/api/historial").json
    if ultimas.get("datos"):
        assert all(u["pregunta"] != "¿Qué es el GIL?" for u in ultimas["datos"]["ultimas"])


def test_conversaciones_paginadas(entorno, ruta):
    app, _, _ = entorno
    ana = nuevo(app, "ana")
    (uid,), = sql(ruta, "SELECT id FROM usuarios")
    with closing(bd.conectar(ruta)) as con, con:
        for i in range(25):
            con.execute("INSERT INTO respuestas (momento, sesion, pregunta, estado, usuario_id, texto) VALUES (?, 's', ?, 'ok', ?, 't')",
                        (time.time() + i, f"p{i}", uid))
    p1 = ana.get("/api/conversaciones?limite=10").json
    assert len(p1["conversaciones"]) == 10 and p1["mas"] and p1["conversaciones"][0]["pregunta"] == "p24"
    antes = p1["conversaciones"][-1]["id"]
    p2 = ana.get(f"/api/conversaciones?limite=10&antes={antes}").json
    assert p2["conversaciones"][0]["pregunta"] == "p14"
    assert len(ana.get("/api/conversaciones?limite=1000").json["conversaciones"]) <= 30   # tope del servidor


# ---------------------------------------------------------------- tests y corrección
def test_corregir_un_test_y_envios_duplicados(entorno, ruta):
    app, _, _ = entorno
    ana = nuevo(app, "ana")
    t = ana.post("/api/tests", json={"tema": "memoria_cache"}).json
    assert len(t["preguntas"]) == aprendizaje.PREGUNTAS_POR_TEST_TEMA
    assert all(p["tema"] == "memoria_cache" for p in t["preguntas"])
    assert all("correcta" not in p and "explicacion" not in p for p in t["preguntas"])   # la solución no viaja
    for p in t["preguntas"]:
        r = ana.post(f"/api/tests/{t['intento']}/responder", json={"pregunta": p["id"], "elegida": 0}).json
        repetida = ana.post(f"/api/tests/{t['intento']}/responder", json={"pregunta": p["id"], "elegida": 1}).json
        assert repetida["duplicada"] and repetida["acierto"] == r["acierto"]                 # cuenta la primera
        assert r["acierto"] == (r["correcta"] == 0)
    assert r["terminado"] and r["respondidas"] == len(t["preguntas"])
    assert sql(ruta, "SELECT COUNT(*) FROM respuestas_test")[0][0] == len(t["preguntas"])
    (aciertos,), = sql(ruta, "SELECT aciertos FROM intentos")
    assert aciertos == sum(sql(ruta, "SELECT acierto FROM respuestas_test")[i][0] for i in range(len(t["preguntas"])))


def test_las_opciones_se_barajan(entorno):
    app, _, _ = entorno
    ana = nuevo(app, "ana")
    posiciones = set()
    for _ in range(6):
        t = ana.post("/api/tests", json={"tema": "rendimiento"}).json
        p = t["preguntas"][0]
        r = ana.post(f"/api/tests/{t['intento']}/responder", json={"pregunta": p["id"], "elegida": 0}).json
        posiciones.add(r["correcta"])
    assert len(posiciones) > 1                     # la correcta no está siempre en la misma posición


def test_respuestas_no_validas_o_ajenas(entorno):
    app, _, _ = entorno
    ana, beto = nuevo(app, "ana"), nuevo(app, "beto")
    t = ana.post("/api/tests", json={"tema": "paralelismo"}).json
    p = t["preguntas"][0]["id"]
    url = f"/api/tests/{t['intento']}/responder"
    assert beto.post(url, json={"pregunta": p, "elegida": 0}).status_code == 404            # test de otro
    assert ana.post(url, json={"pregunta": "r01", "elegida": 0}).status_code == 400         # no está en el test
    assert ana.post(url, json={"pregunta": p, "elegida": 9}).status_code == 400
    assert ana.post(url, json={"pregunta": p, "elegida": True}).status_code == 400
    assert ana.post(url, json={"pregunta": p, "elegida": "0"}).status_code == 400
    assert ana.post(url, json={"pregunta": p, "elegida": 0, "acierto": True, "puntuacion": 100}).status_code == 200
    assert ana.post("/api/tests", json={"tema": "inventado"}).status_code == 400


def test_test_global_cubre_todos_los_temas(entorno):
    app, _, _ = entorno
    t = nuevo(app, "ana").post("/api/tests", json={}).json
    assert {p["tema"] for p in t["preguntas"]} == {"rendimiento", "memoria_cache", "memoria_virtual", "paralelismo"}


# ---------------------------------------------------------------- algoritmo de dominio
def preparar(ruta, respuestas_por_pregunta, usuario="ana"):
    """respuestas_por_pregunta: {pregunta_id: [1, 0, ...]} en orden cronológico."""
    bd.migrar(ruta, Biblioteca(APUNTES))
    with closing(bd.conectar(ruta)) as con, con:
        uid = con.execute("INSERT INTO usuarios (nombre, hash, creado) VALUES (?, 'scrypt:x', 0)", (usuario,)).lastrowid
        momento = 1000.0
        for pid, resultados in respuestas_por_pregunta.items():
            for acierto in resultados:
                i = con.execute("INSERT INTO intentos (usuario_id, empezado, num_preguntas, semilla) VALUES (?, ?, 1, ?)",
                                (uid, momento, "0" * 32)).lastrowid
                con.execute("INSERT INTO intento_preguntas VALUES (?, ?, 0)", (i, pid))
                con.execute("INSERT INTO respuestas_test (intento_id, pregunta_id, usuario_id, elegida, acierto, momento)"
                            " VALUES (?, ?, ?, 0, ?, ?)", (i, pid, uid, acierto, momento))
                momento += 1
    with closing(bd.conectar(ruta)) as con:
        return aprendizaje.calcular_progreso(con, uid)


def tema(progreso, id_):
    return next(t for t in progreso["temas"] if t["id"] == id_)


def test_sin_respuestas_todo_sin_evaluar(ruta):
    p = preparar(ruta, {})
    assert p["dominio_global"] is None and p["temas_evaluados"] == 0 and p["cobertura_global"] == 0
    assert {t["estado"] for t in p["temas"]} == {"sin_evaluar"}


def test_una_sola_pregunta_no_da_100(ruta):
    p = preparar(ruta, {"c01": [1]})
    c = tema(p, "memoria_cache")
    assert c["dominio"] is None and c["estado"] == "evidencia_insuficiente" and c["faltan"] == 3
    assert p["dominio_global"] is None


def test_repetir_una_pregunta_no_infla(ruta):
    p = preparar(ruta, {"c01": [1] * 20, "c02": [0], "c03": [0], "c04": [0]})
    c = tema(p, "memoria_cache")
    assert c["distintas"] == 4 and c["dominio"] == pytest.approx(0.25)   # c01 cuenta una vez
    assert c["estado"] == "refuerzo"


def test_lo_reciente_corrige_lo_antiguo(ruta):
    p = preparar(ruta, {"c01": [0, 0, 0, 1, 1, 1], "c02": [1, 1, 1, 1, 0], "c03": [1], "c04": [1]})
    c = tema(p, "memoria_cache")
    # c01: últimas 3 = 1,1,1 → 1 · c02: últimas 3 = 1,1,0 → 2/3 · c03 y c04 → 1
    assert c["dominio"] == pytest.approx((1 + 2 / 3 + 1 + 1) / 4)


def test_dominio_global_y_cobertura(ruta):
    p = preparar(ruta, {"c01": [1], "c02": [1], "c03": [1], "c04": [1],      # caché: 100 %
                        "v01": [0], "v02": [0], "v03": [1], "v04": [1],      # virtual: 50 %
                        "r01": [1]})                                         # rendimiento: insuficiente
    assert p["temas_evaluados"] == 2
    assert p["dominio_global"] == pytest.approx(0.75)                       # media de los temas evaluados
    assert p["cobertura_global"] == pytest.approx(9 / len(banco.PREGUNTAS))
    assert tema(p, "rendimiento")["estado"] == "evidencia_insuficiente"
    assert tema(p, "memoria_cache")["estado"] == "dominado" and tema(p, "memoria_virtual")["estado"] == "refuerzo"
    recos = aprendizaje.recomendaciones(p, [])
    assert recos[0]["tipo"] == "refuerzo" and recos[0]["tema"] == "memoria_virtual"


def test_las_preguntas_retiradas_no_cuentan(ruta):
    preparar(ruta, {"c01": [1], "c02": [1], "c03": [1], "c04": [1]})
    with closing(bd.conectar(ruta)) as con, con:
        con.execute("UPDATE preguntas SET activa = 0 WHERE id = 'c04'")
        uid = con.execute("SELECT id FROM usuarios").fetchone()[0]
    with closing(bd.conectar(ruta)) as con:
        c = tema(aprendizaje.calcular_progreso(con, uid), "memoria_cache")
    assert c["distintas"] == 3 and c["dominio"] is None


def test_progreso_por_la_api_es_del_usuario(entorno):
    app, _, _ = entorno
    ana, beto = nuevo(app, "ana"), nuevo(app, "beto")
    t = ana.post("/api/tests", json={"tema": "paralelismo"}).json
    for p in t["preguntas"]:
        ana.post(f"/api/tests/{t['intento']}/responder", json={"pregunta": p["id"], "elegida": 0})
    assert ana.get("/api/progreso").json["respondidas"] == len(t["preguntas"])
    vacio = beto.get("/api/progreso").json
    assert vacio["respondidas"] == 0 and vacio["dominio_global"] is None and vacio["intentos"] == []


# ---------------------------------------------------------------- sesiones de estudio
def test_tiempo_de_estudio_sin_inactividad(entorno, ruta):
    app, _, _ = entorno
    ana = nuevo(app, "ana")
    ana.post("/api/actividad", json={})
    with closing(bd.conectar(ruta)) as con, con:                       # el último latido fue hace 100 s
        con.execute("UPDATE sesiones_estudio SET inicio = inicio - 100, ultimo_latido = ultimo_latido - 100")
    ana.post("/api/actividad", json={})
    (activo,), = sql(ruta, "SELECT activo_s FROM sesiones_estudio")
    assert 99 <= activo <= 101
    with closing(bd.conectar(ruta)) as con, con:                       # 2 h sin latidos: no es estudio
        con.execute("UPDATE sesiones_estudio SET inicio = inicio - 7200, ultimo_latido = ultimo_latido - 7200")
    ana.post("/api/actividad", json={})
    filas = sql(ruta, "SELECT activo_s FROM sesiones_estudio ORDER BY id")
    assert len(filas) == 2 and filas[1][0] == 0 and 99 <= filas[0][0] <= 101


# ---------------------------------------------------------------- integridad y migraciones
def test_integridad_referencial(ruta):
    bd.migrar(ruta, Biblioteca(APUNTES))
    with closing(bd.conectar(ruta)) as con:
        with pytest.raises(sqlite3.IntegrityError):
            con.execute("INSERT INTO intentos (usuario_id, empezado, num_preguntas, semilla) VALUES (999, 0, 1, ?)", ("0" * 32,))
        with pytest.raises(sqlite3.IntegrityError):
            con.execute("INSERT INTO preguntas (id, tema_id, enunciado, correcta, explicacion, apartado, dificultad)"
                        " VALUES ('x', 'tema_inventado', 'e', 0, 'x', 'a', 1)")
        with pytest.raises(sqlite3.IntegrityError):
            con.execute("INSERT INTO usuarios (nombre, hash, creado) VALUES ('ana', 'en claro', 0)")   # solo hashes
    preparar(ruta, {"c01": [1]}, usuario="beto")
    with closing(bd.conectar(ruta)) as con, con:
        con.execute("DELETE FROM usuarios WHERE nombre = 'beto'")                                      # borra en cascada
        assert con.execute("SELECT COUNT(*) FROM respuestas_test").fetchone()[0] == 0
        assert con.execute("SELECT COUNT(*) FROM intentos").fetchone()[0] == 0
        assert con.execute("PRAGMA foreign_key_check").fetchall() == []


def test_migrar_una_base_antigua_conserva_los_datos(tmp_path):
    ruta = tmp_path / "antigua.db"
    with closing(sqlite3.connect(ruta)) as con, con:                   # esquema de la versión anterior (sin user_version)
        con.executescript("""
            CREATE TABLE respuestas (id INTEGER PRIMARY KEY AUTOINCREMENT, momento REAL NOT NULL, sesion TEXT NOT NULL,
              origen TEXT, tema TEXT, pregunta TEXT, estado TEXT, modo TEXT, fuentes TEXT, espera_s REAL, total_s REAL,
              tokens INTEGER, tokens_s REAL, limite INTEGER, sin_fuente TEXT, error TEXT);
            CREATE TABLE medidas (momento REAL NOT NULL, sesion TEXT NOT NULL, temperatura REAL, cpu REAL, memoria REAL);
            CREATE TABLE eventos (momento REAL NOT NULL, sesion TEXT NOT NULL, tipo TEXT, detalle TEXT);
            INSERT INTO respuestas (momento, sesion, pregunta, estado) VALUES (1, 's', '¿Qué es la TLB?', 'ok');
            INSERT INTO medidas VALUES (1, 's', 50, 10, 30);""")
    bd.migrar(ruta, Biblioteca(APUNTES))
    bd.migrar(ruta, Biblioteca(APUNTES))                               # idempotente
    with closing(bd.conectar(ruta)) as con:
        assert con.execute("PRAGMA user_version").fetchone()[0] == bd.VERSION_ESQUEMA
        assert tuple(con.execute("SELECT pregunta, usuario_id FROM respuestas").fetchone()) == ("¿Qué es la TLB?", None)
        assert con.execute("SELECT COUNT(*) FROM medidas").fetchone()[0] == 1
        assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_copia_de_seguridad_y_restauracion(tmp_path):
    ruta = tmp_path / "arco.db"
    preparar(ruta, {"c01": [1]})
    copia = bd.copia_de_seguridad(ruta, tmp_path / "copias" / "arco-copia.db")
    assert oct(os.stat(copia).st_mode & 0o777) == "0o600"
    with closing(bd.conectar(copia)) as con:
        assert con.execute("SELECT COUNT(*) FROM respuestas_test").fetchone()[0] == 1
        assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_el_banco_cita_apartados_reales():
    biblioteca = Biblioteca(APUNTES)
    apartados = {(f.tema, f.titulo) for f in biblioteca.fragmentos}
    ids = [p["id"] for p in banco.PREGUNTAS]
    assert len(ids) == len(set(ids))
    for p in banco.PREGUNTAS:
        assert (p["tema"], p["apartado"]) in apartados, p["id"]
        assert len(set(p["opciones"])) == len(p["opciones"]) and 0 <= p["correcta"] < len(p["opciones"])
    por_tema = {}
    for p in banco.PREGUNTAS:
        por_tema[p["tema"]] = por_tema.get(p["tema"], 0) + 1
    assert set(por_tema) == set(biblioteca.temas) and min(por_tema.values()) >= aprendizaje.PREGUNTAS_POR_TEST_TEMA
