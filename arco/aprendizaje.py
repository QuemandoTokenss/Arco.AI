"""Evaluación y seguimiento del aprendizaje. Todo se calcula en el servidor con SQL y reglas
fijas: ninguna estadística, corrección ni recomendación llama a Ollama.

Tres cosas distintas, que la web enseña por separado:
  1. Temario estudiado (actividad): preguntas al tutor por tema y tiempo de estudio activo.
     NO sube el dominio.
  2. Cobertura evaluada: cuántas preguntas DISTINTAS del banco ha respondido el alumno.
  3. Dominio estimado: solo a partir de respuestas a tests (evidencia objetiva).

ALGORITMO DE DOMINIO (determinista y explicable):
  Para cada pregunta distinta respondida se toman sus últimas K = 3 respuestas y se hace la
  media de aciertos (puntuación de la pregunta, de 0 a 1). Así:
    - repetir una pregunta no la hace pesar más: cada pregunta cuenta una vez;
    - lo reciente corrige lo antiguo (fallar ahora baja la nota de esa pregunta) sin borrar el historial.
  Dominio del tema = media de las puntuaciones de sus preguntas distintas, solo si hay al menos
  MIN_EVIDENCIA = 4 preguntas distintas respondidas; si no, «Sin evaluar» o «Evidencia insuficiente».
  Dominio global = media de los temas evaluados ponderada por su peso (todos pesan 1: no hay
  una ponderación oficial en el proyecto). Se enseña siempre junto a la cobertura.
  Es una estimación para estudiar, no una calificación oficial.
"""
import random
import secrets
import time
from contextlib import closing

from flask import g, jsonify, request

from . import bd

K_RECIENTES = 3
MIN_EVIDENCIA = 4
UMBRAL_REFUERZO = 0.6
UMBRAL_DOMINIO = 0.8
PREGUNTAS_POR_TEST_TEMA = 6
PREGUNTAS_POR_TEMA_EN_GLOBAL = 3
LATIDO_MAX_S = 150          # como mucho se suman 150 s entre dos latidos (inactividad no cuenta)
NUEVA_SESION_S = 300        # sin latidos durante 5 min = nueva sesión de estudio


def orden_opciones(semilla, pregunta_id, n):
    """Orden en que se enseñan las opciones: fijo para cada intento y pregunta, imprevisible sin la
    semilla (que no sale del servidor). Devuelve la lista de posiciones originales."""
    orden = list(range(n))
    random.Random(f"{semilla}:{pregunta_id}").shuffle(orden)
    return orden


# ------------------------------------------------------------------ cálculo del progreso
def calcular_progreso(con, usuario_id):
    temas = con.execute("SELECT t.id, t.titulo, t.peso, t.orden, COUNT(p.id) total FROM temas t "
                        "LEFT JOIN preguntas p ON p.tema_id = t.id AND p.activa = 1 "
                        "GROUP BY t.id ORDER BY t.orden").fetchall()
    puntuaciones = con.execute("""
        WITH ultimas AS (
            SELECT r.pregunta_id, p.tema_id, r.acierto,
                   ROW_NUMBER() OVER (PARTITION BY r.pregunta_id ORDER BY r.momento DESC, r.id DESC) AS n
            FROM respuestas_test r JOIN preguntas p ON p.id = r.pregunta_id
            WHERE r.usuario_id = ? AND p.activa = 1)
        SELECT tema_id, pregunta_id, AVG(acierto) AS puntuacion FROM ultimas
        WHERE n <= ? GROUP BY tema_id, pregunta_id""", (usuario_id, K_RECIENTES)).fetchall()
    por_tema = {}
    for fila in puntuaciones:
        por_tema.setdefault(fila["tema_id"], []).append(fila["puntuacion"])

    resultado = []
    for t in temas:
        notas = por_tema.get(t["id"], [])
        n = len(notas)
        dominio = sum(notas) / n if n >= MIN_EVIDENCIA else None
        if n == 0:
            estado = "sin_evaluar"
        elif dominio is None:
            estado = "evidencia_insuficiente"
        elif dominio < UMBRAL_REFUERZO:
            estado = "refuerzo"
        elif dominio < UMBRAL_DOMINIO:
            estado = "en_progreso"
        else:
            estado = "dominado"
        resultado.append({"id": t["id"], "titulo": t["titulo"], "peso": t["peso"], "distintas": n,
                          "total": t["total"], "cobertura": n / t["total"] if t["total"] else 0,
                          "dominio": dominio, "estado": estado, "faltan": max(0, MIN_EVIDENCIA - n)})
    evaluados = [t for t in resultado if t["dominio"] is not None]
    peso = sum(t["peso"] for t in evaluados)
    total_preguntas = sum(t["total"] for t in resultado)
    return {
        "temas": resultado,
        "dominio_global": sum(t["dominio"] * t["peso"] for t in evaluados) / peso if evaluados else None,
        "temas_evaluados": len(evaluados),
        "cobertura_global": sum(t["distintas"] for t in resultado) / total_preguntas if total_preguntas else 0,
        "min_evidencia": MIN_EVIDENCIA,
    }


def recomendaciones(progreso, fallos_recientes):
    """Reglas sencillas y explicables, en orden de prioridad."""
    temas = progreso["temas"]
    salida = []
    refuerzo = sorted((t for t in temas if t["estado"] == "refuerzo"), key=lambda t: t["dominio"])
    for t in refuerzo[:2]:
        salida.append({"tipo": "refuerzo", "tema": t["id"],
                       "texto": f"Refuerza {t['titulo']}: tu dominio estimado es del {round(t['dominio'] * 100)} %. "
                                "Repasa los apartados de las preguntas falladas y repite el test."})
    pendientes = [t for t in temas if t["estado"] in ("sin_evaluar", "evidencia_insuficiente")]
    for t in pendientes[:2]:
        texto = (f"Empieza a evaluar {t['titulo']}: todavía no has hecho ningún test de este tema."
                 if t["estado"] == "sin_evaluar" else
                 f"Completa {t['titulo']}: responde {t['faltan']} pregunta{'s' if t['faltan'] != 1 else ''} "
                 "distinta más para tener una estimación fiable.")
        salida.append({"tipo": "pendiente", "tema": t["id"], "texto": texto})
    for f in fallos_recientes[:2]:
        salida.append({"tipo": "apartado", "tema": f["tema_id"], "apartado": f["apartado"],
                       "texto": f"Vuelve a leer «{f['apartado']}»: fallaste la última vez que te lo preguntaron."})
    if not salida and progreso["temas_evaluados"] == len(temas):
        salida.append({"tipo": "global", "tema": None,
                       "texto": "Todos los temas están evaluados y sin refuerzos pendientes: haz un test global para comprobarlo."})
    return salida[:4]


def _segundos_estudio(con, usuario_id):
    return con.execute("SELECT COALESCE(SUM(activo_s), 0) FROM sesiones_estudio WHERE usuario_id = ?",
                       (usuario_id,)).fetchone()[0]


# ------------------------------------------------------------------ rutas
def instalar(app, ruta_db, al_fallar_test=None):

    def leer():
        return closing(bd.conectar(ruta_db, solo_lectura=True))

    def escribir():
        return closing(bd.conectar(ruta_db))

    @app.get("/api/progreso")
    def progreso():
        uid = g.usuario["id"]
        with leer() as con:
            datos = calcular_progreso(con, uid)
            totales = con.execute("SELECT COUNT(*) respondidas, COUNT(DISTINCT pregunta_id) distintas,"
                                  " COALESCE(SUM(acierto), 0) aciertos FROM respuestas_test WHERE usuario_id = ?",
                                  (uid,)).fetchone()
            intentos = con.execute("SELECT i.id, i.tema_id, t.titulo, i.terminado, i.num_preguntas, i.aciertos "
                                   "FROM intentos i LEFT JOIN temas t ON t.id = i.tema_id "
                                   "WHERE i.usuario_id = ? AND i.terminado IS NOT NULL "
                                   "ORDER BY i.terminado DESC LIMIT 10", (uid,)).fetchall()
            ultimas = con.execute("SELECT p.enunciado, p.tema_id, p.apartado, r.acierto, r.momento FROM respuestas_test r "
                                  "JOIN preguntas p ON p.id = r.pregunta_id WHERE r.usuario_id = ? "
                                  "ORDER BY r.momento DESC, r.id DESC LIMIT 8", (uid,)).fetchall()
            fallos = con.execute("""
                SELECT p.tema_id, p.apartado FROM respuestas_test r JOIN preguntas p ON p.id = r.pregunta_id
                WHERE r.usuario_id = ? AND r.id IN (SELECT MAX(id) FROM respuestas_test WHERE usuario_id = ? GROUP BY pregunta_id)
                  AND r.acierto = 0 GROUP BY p.apartado ORDER BY MAX(r.momento) DESC LIMIT 3""", (uid, uid)).fetchall()
            actividad = con.execute("SELECT tema, COUNT(*) n FROM respuestas WHERE usuario_id = ? AND estado = 'ok' "
                                    "AND modo <> 'sin_apuntes' AND tema IS NOT NULL GROUP BY tema", (uid,)).fetchall()
            estudio_s = _segundos_estudio(con, uid)
        datos.update(
            respondidas=totales["respondidas"], distintas=totales["distintas"],
            tasa_aciertos=totales["aciertos"] / totales["respondidas"] if totales["respondidas"] else None,
            intentos=[{"id": i["id"], "tema": i["tema_id"], "titulo": i["titulo"] or "Test global",
                       "fecha": i["terminado"], "aciertos": i["aciertos"], "total": i["num_preguntas"]} for i in intentos],
            ultimas=[dict(u) for u in ultimas],
            actividad={a["tema"]: a["n"] for a in actividad},
            estudio_s=round(estudio_s),
            recomendaciones=recomendaciones(datos, [dict(f) for f in fallos]),
        )
        return jsonify(datos)

    @app.post("/api/tests")
    def nuevo_test():
        datos = request.get_json(silent=True)
        tema = datos.get("tema") if isinstance(datos, dict) else None
        uid = g.usuario["id"]
        with escribir() as con:
            if tema is not None and (not isinstance(tema, str)
                                     or not con.execute("SELECT 1 FROM temas WHERE id = ?", (tema,)).fetchone()):
                return jsonify(error="Ese tema no existe."), 400
            # prioridad: preguntas nunca respondidas, después las falladas la última vez, después el resto
            candidatas = con.execute("""
                SELECT p.id, p.tema_id,
                       (SELECT acierto FROM respuestas_test r WHERE r.usuario_id = ? AND r.pregunta_id = p.id
                        ORDER BY r.momento DESC, r.id DESC LIMIT 1) AS ultima
                FROM preguntas p WHERE p.activa = 1 AND (? IS NULL OR p.tema_id = ?)""", (uid, tema, tema)).fetchall()
            azar = random.Random(secrets.randbits(64))
            prioridad = lambda c: (0 if c["ultima"] is None else 1 if c["ultima"] == 0 else 2, azar.random())  # noqa: E731
            if tema:
                elegidas = sorted(candidatas, key=prioridad)[:PREGUNTAS_POR_TEST_TEMA]
            else:
                elegidas = []
                for t in sorted({c["tema_id"] for c in candidatas}):
                    elegidas += sorted((c for c in candidatas if c["tema_id"] == t), key=prioridad)[:PREGUNTAS_POR_TEMA_EN_GLOBAL]
            azar.shuffle(elegidas)
            if not elegidas:
                return jsonify(error="No hay preguntas para ese test."), 404
            semilla = secrets.token_hex(16)
            cur = con.execute("INSERT INTO intentos (usuario_id, tema_id, empezado, num_preguntas, semilla) VALUES (?, ?, ?, ?, ?)",
                              (uid, tema, time.time(), len(elegidas), semilla))
            intento = cur.lastrowid
            con.executemany("INSERT INTO intento_preguntas (intento_id, pregunta_id, orden) VALUES (?, ?, ?)",
                            [(intento, c["id"], i) for i, c in enumerate(elegidas)])
            con.commit()
            filas = con.execute(
                "SELECT p.id, p.tema_id, p.enunciado, p.dificultad, o.texto "
                "FROM intento_preguntas ip JOIN preguntas p ON p.id = ip.pregunta_id "
                "JOIN opciones o ON o.pregunta_id = p.id WHERE ip.intento_id = ? ORDER BY ip.orden, o.posicion",
                (intento,),
            ).fetchall()
            agrupadas = {}
            for fila in filas:
                grupo = agrupadas.setdefault(fila["id"], {"p": fila, "opciones": []})
                grupo["opciones"].append(fila["texto"])
            preguntas = []
            for grupo in agrupadas.values():
                p, opciones = grupo["p"], grupo["opciones"]
                orden = orden_opciones(semilla, p["id"], len(opciones))
                preguntas.append({"id": p["id"], "tema": p["tema_id"], "enunciado": p["enunciado"],
                                  "dificultad": p["dificultad"], "opciones": [opciones[i] for i in orden]})
        return jsonify(intento=intento, tema=tema, preguntas=preguntas), 201

    @app.post("/api/tests/<int:intento>/responder")
    def responder(intento):
        datos = request.get_json(silent=True)
        if not isinstance(datos, dict) or not isinstance(datos.get("pregunta"), str) \
                or not isinstance(datos.get("elegida"), int) or isinstance(datos.get("elegida"), bool):
            return jsonify(error="Envía «pregunta» (texto) y «elegida» (número de opción)."), 400
        uid, pid, elegida = g.usuario["id"], datos["pregunta"], datos["elegida"]
        with escribir() as con:
            i = con.execute("SELECT id, semilla, num_preguntas, terminado FROM intentos WHERE id = ? AND usuario_id = ?",
                            (intento, uid)).fetchone()
            if not i:                                   # de otro usuario o inexistente: mismo mensaje
                return jsonify(error="Ese test no existe."), 404
            p = con.execute("SELECT p.id, p.correcta, p.explicacion, p.apartado, p.tema_id FROM intento_preguntas ip "
                            "JOIN preguntas p ON p.id = ip.pregunta_id WHERE ip.intento_id = ? AND ip.pregunta_id = ?",
                            (intento, pid)).fetchone()
            if not p:
                return jsonify(error="Esa pregunta no forma parte de este test."), 400
            n = con.execute("SELECT COUNT(*) FROM opciones WHERE pregunta_id = ?", (pid,)).fetchone()[0]
            if not 0 <= elegida < n:
                return jsonify(error="Esa opción no existe."), 400
            orden = orden_opciones(i["semilla"], pid, n)
            con.execute("BEGIN IMMEDIATE")
            previa = con.execute("SELECT elegida, acierto FROM respuestas_test WHERE intento_id = ? AND pregunta_id = ?",
                                 (intento, pid)).fetchone()
            duplicada = previa is not None
            if duplicada:                               # doble clic o reenvío: cuenta la primera respuesta
                original, acierto = previa["elegida"], previa["acierto"]
            else:
                original = orden[elegida]
                acierto = int(original == p["correcta"])
                con.execute("INSERT INTO respuestas_test (intento_id, pregunta_id, usuario_id, elegida, acierto, momento) "
                            "VALUES (?, ?, ?, ?, ?, ?)", (intento, pid, uid, original, acierto, time.time()))
            hechas = con.execute("SELECT COUNT(*), COALESCE(SUM(acierto), 0) FROM respuestas_test WHERE intento_id = ?",
                                 (intento,)).fetchone()
            terminado = hechas[0] >= i["num_preguntas"]
            if terminado:
                con.execute("UPDATE intentos SET terminado = COALESCE(terminado, ?), aciertos = ? WHERE id = ?",
                            (time.time(), hechas[1], intento))
            con.execute("COMMIT")
        if not duplicada and not acierto and al_fallar_test is not None:
            al_fallar_test()
        return jsonify(acierto=bool(acierto), duplicada=duplicada, correcta=orden.index(p["correcta"]),
                       elegida=orden.index(original), explicacion=p["explicacion"], apartado=p["apartado"],
                       tema=p["tema_id"], respondidas=hechas[0], aciertos=hechas[1], total=i["num_preguntas"],
                       terminado=terminado)

    @app.post("/api/actividad")
    def actividad():
        """Latido de estudio (la web lo manda cada 2 min SOLO si el alumno ha interactuado y la
        pestaña está visible). Una escritura pequeña cada 2 min por alumno activo."""
        uid, ahora = g.usuario["id"], time.time()
        with escribir() as con, con:
            s = con.execute("SELECT id, ultimo_latido FROM sesiones_estudio WHERE usuario_id = ? "
                            "ORDER BY ultimo_latido DESC LIMIT 1", (uid,)).fetchone()
            if s and ahora - s["ultimo_latido"] <= NUEVA_SESION_S:
                con.execute("UPDATE sesiones_estudio SET ultimo_latido = ?, activo_s = activo_s + ? WHERE id = ?",
                            (ahora, min(ahora - s["ultimo_latido"], LATIDO_MAX_S), s["id"]))
            else:
                con.execute("INSERT INTO sesiones_estudio (usuario_id, inicio, ultimo_latido) VALUES (?, ?, ?)",
                            (uid, ahora, ahora))
        return jsonify(ok=True)

    @app.get("/api/conversaciones")
    def conversaciones():
        """Historial del propio alumno, paginado hacia atrás (?antes=<id>&limite=<n>)."""
        antes = request.args.get("antes", type=int)
        limite = min(max(request.args.get("limite", 15, type=int), 1), 30)
        with leer() as con:
            filas = con.execute("SELECT id, momento, tema, pregunta, substr(texto, 1, 4000) texto, modo, estado "
                                "FROM respuestas WHERE usuario_id = ? AND (? IS NULL OR id < ?) "
                                "ORDER BY id DESC LIMIT ?", (g.usuario["id"], antes, antes, limite + 1)).fetchall()
        return jsonify(conversaciones=[dict(f) for f in filas[:limite]], mas=len(filas) > limite)
