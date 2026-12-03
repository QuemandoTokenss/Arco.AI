"""Hilo 3 del proceso 1: registro de la sesión en una base de datos SQLite.

Por qué un hilo propio: escribir en la microSD es E/S bloqueante (puede tardar
decenas de milisegundos). Si lo hicieran Flask o el hilo de respuestas, la web o
el LED se retrasarían. Este hilo es el ÚNICO que escribe en la base de datos:
los demás le mandan eventos por una cola (queue.Queue) y siguen con lo suyo.
La web lee con conexiones de solo lectura (SQLite admite lectores concurrentes
con un escritor gracias al modo WAL).

Qué guarda (solo en la placa, nada sale de ella):
  respuestas: pregunta, tema, origen, estado, apuntes usados, tiempos y medidas de Ollama
  medidas:    cada 30 s, temperatura, CPU y memoria (para ver la evolución)
  eventos:    pulsaciones del botón (aceptadas o ignoradas)

Mensajes de la cola: ("respuesta", dict) · ("pulsacion", bool) · None = terminar.
"""
import json
import os
import queue
import sqlite3
import time
from pathlib import Path

import psutil

from . import bd
from .termica import leer_temperatura

RUTA = Path(os.environ.get("ARCO_DB", Path(__file__).resolve().parent.parent / "datos" / "arco.db"))
PERIODO = float(os.environ.get("ARCO_DB_PERIODO", 30))   # segundos entre medidas guardadas

ESQUEMA = """
CREATE TABLE IF NOT EXISTS respuestas (
    id INTEGER PRIMARY KEY AUTOINCREMENT, momento REAL NOT NULL, sesion TEXT NOT NULL,
    origen TEXT, tema TEXT, pregunta TEXT, estado TEXT, modo TEXT, fuentes TEXT,
    espera_s REAL, total_s REAL, tokens INTEGER, tokens_s REAL, limite INTEGER, sin_fuente TEXT, error TEXT);
CREATE TABLE IF NOT EXISTS medidas (
    momento REAL NOT NULL, sesion TEXT NOT NULL, temperatura REAL, cpu REAL, memoria REAL);
CREATE TABLE IF NOT EXISTS eventos (
    momento REAL NOT NULL, sesion TEXT NOT NULL, tipo TEXT, detalle TEXT);
CREATE INDEX IF NOT EXISTS respuestas_momento ON respuestas(momento);
CREATE INDEX IF NOT EXISTS medidas_momento ON medidas(momento);
"""


def abrir(ruta):
    bd.migrar(ruta)                             # esquema al día (no borra nada); WAL activado
    con = bd.conectar(ruta)                     # conexión propia de este hilo, con claves foráneas
    con.execute("PRAGMA synchronous=NORMAL")    # menos escrituras en la microSD
    return con


def hilo_registro(cola, ruta=RUTA, sesion=None, periodo=PERIODO, estado_registro=None):
    """Bucle del hilo. `estado_registro` (dict) cuenta a la web si funciona o por qué no."""
    sesion = sesion or time.strftime("%Y%m%d-%H%M%S")
    info = estado_registro if estado_registro is not None else {}
    try:
        con = abrir(ruta)
        info.update(activo=True, ruta=str(ruta), sesion=sesion, motivo=None)
    except (OSError, sqlite3.Error) as error:   # sin base de datos ARCO.AI sigue funcionando
        con = None
        info.update(activo=False, ruta=str(ruta), sesion=sesion, motivo=str(error))
    psutil.cpu_percent(interval=None)
    while True:
        try:
            evento = cola.get(timeout=periodo)   # bloquea sin gastar CPU
        except queue.Empty:
            evento = ("muestra", None)
        if evento is None:
            break
        if con is None:
            continue                             # se consumen los eventos aunque no se guarden
        tipo, dato = evento
        try:
            ahora = time.time()
            if tipo == "respuesta":
                medidas = dato.get("medidas") or {}
                uid = dato.get("usuario")
                escritura = con.execute(
                    "INSERT INTO respuestas (momento, sesion, origen, tema, pregunta, estado, modo, fuentes, espera_s,"
                    " total_s, tokens, tokens_s, limite, sin_fuente, error, usuario_id, texto)"
                    " SELECT ?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,? "
                    "WHERE ? IS NULL OR EXISTS (SELECT 1 FROM usuarios WHERE id = ?)",
                    (ahora, sesion, dato.get("origen"), dato.get("tema"), dato.get("pregunta"), dato.get("estado"),
                     dato.get("modo"), json.dumps([f["titulo"] for f in dato.get("fuentes", [])], ensure_ascii=False),
                     dato.get("espera_s"), dato.get("total_s"), medidas.get("tokens"), medidas.get("tokens_por_segundo"),
                     int(bool(medidas.get("limite"))), json.dumps(medidas.get("sin_fuente") or [], ensure_ascii=False),
                     dato.get("error"), uid, (dato.get("texto") or "")[:8000], uid, uid))
                if not escritura.rowcount:
                    con.rollback()
                    continue
            elif tipo == "pulsacion":
                con.execute("INSERT INTO eventos VALUES (?,?,?,?)",
                            (ahora, sesion, "pulsacion", "aceptada" if dato else "ignorada"))
            elif tipo == "muestra":
                con.execute("INSERT INTO medidas VALUES (?,?,?,?,?)",
                            (ahora, sesion, leer_temperatura(), psutil.cpu_percent(interval=None),
                             psutil.virtual_memory().percent))
            con.commit()
            info["escrituras"] = info.get("escrituras", 0) + 1
        except sqlite3.Error as error:          # disco lleno, base de datos bloqueada...
            con.rollback()
            info.update(activo=False, motivo=str(error))
    if con is not None:
        con.close()


def resumen(ruta=RUTA, sesion=None, horas=2, usuario=None):
    """Lo que enseña la web. Conexión de SOLO LECTURA: nunca bloquea al hilo que escribe."""
    ruta = Path(ruta)
    if not ruta.exists():
        return None
    con = sqlite3.connect(f"file:{ruta}?mode=ro", uri=True, timeout=2)
    try:
        con.row_factory = sqlite3.Row
        # las respuestas y su resumen son SOLO del usuario; la temperatura y la CPU son de la placa
        condiciones, args = ["usuario_id IS ?"], [usuario]
        if sesion:
            condiciones.append("sesion = ?"); args.append(sesion)
        filtro, args = "WHERE " + " AND ".join(condiciones), tuple(args)
        total = con.execute(f"SELECT COUNT(*) n, SUM(estado='ok' AND modo NOT IN ('sin_apuntes')) ok,"
                            f" SUM(modo='sin_apuntes') fuera, SUM(estado='error') errores,"
                            f" SUM(estado='enfriando') calor, AVG(tokens_s) tokens_s, AVG(espera_s) espera,"
                            f" SUM(limite) limite FROM respuestas {filtro}", args).fetchone()
        por_tema = con.execute(f"SELECT tema, COUNT(*) n FROM respuestas {filtro} GROUP BY tema", args).fetchall()
        ultimas = con.execute(f"SELECT momento, origen, tema, pregunta, estado, modo, tokens_s, total_s, limite"
                              f" FROM respuestas {filtro} ORDER BY id DESC LIMIT 12", args).fetchall()
        desde = time.time() - horas * 3600
        serie = con.execute("SELECT momento, temperatura, cpu FROM medidas WHERE momento > ? ORDER BY momento",
                            (desde,)).fetchall()
        pulsaciones = con.execute("SELECT detalle, COUNT(*) n FROM eventos" + (" WHERE sesion = ?" if sesion else "")
                                  + " GROUP BY detalle", (sesion,) if sesion else ()).fetchall()
        total_historico = con.execute("SELECT COUNT(*) FROM respuestas WHERE usuario_id IS ?", (usuario,)).fetchone()[0]
    finally:
        con.close()
    return {
        "sesion": dict(total) | {"pulsaciones": {r["detalle"]: r["n"] for r in pulsaciones}},
        "por_tema": {r["tema"] or "libre": r["n"] for r in por_tema},
        "ultimas": [dict(r) for r in ultimas],
        "serie": [[round(r["momento"]), r["temperatura"], r["cpu"]] for r in serie],
        "historico": total_historico,
    }
