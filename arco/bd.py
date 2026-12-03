"""Base de datos relacional de ARCO.AI (SQLite, un solo archivo en la microSD).

Por qué SQLite y no PostgreSQL: pocos usuarios a la vez, pocos datos y una placa de 4 GB
donde el modelo de IA tiene prioridad. SQLite es una biblioteca dentro del propio proceso:
no añade un servidor permanente (ni su RAM, ni sus procesos, ni su puerto).

Reglas de uso (las cumplen todos los módulos):
  - Una conexión por petición o por hilo, nunca una global compartida entre hilos.
  - PRAGMA foreign_keys = ON en CADA conexión (SQLite lo trae desactivado por compatibilidad).
  - Modo WAL: lectores y un escritor a la vez; busy_timeout para esperar un bloqueo breve.
  - Transacciones cortas; nunca abiertas mientras Ollama genera.
  - Consultas siempre parametrizadas (?): ningún dato del usuario se concatena en el SQL.

Migraciones: PRAGMA user_version guarda la versión del esquema. Cada migración se aplica
una vez, en orden y dentro de una transacción. Arrancar el servidor NUNCA borra datos.
"""
import json
import os
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from . import banco

ESPERA_BLOQUEO_MS = 5000

# Versión 1: tablas que ya creaba el hilo de registro (se crean aquí también para que una
# base de datos nueva tenga el esquema completo). Versión 2: usuarios y aprendizaje.
MIGRACIONES = {
    1: """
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
""",
    2: """
CREATE TABLE usuarios (
    id            INTEGER PRIMARY KEY,
    nombre        TEXT NOT NULL UNIQUE COLLATE NOCASE CHECK (length(nombre) BETWEEN 3 AND 32),
    hash          TEXT NOT NULL CHECK (hash LIKE 'scrypt:%' OR hash LIKE 'pbkdf2:%'),
    creado        REAL NOT NULL,
    ultimo_acceso REAL,
    sesion_gen    INTEGER NOT NULL DEFAULT 0 CHECK (sesion_gen >= 0)
);
CREATE TABLE temas (
    id          TEXT PRIMARY KEY,
    titulo      TEXT NOT NULL,
    descripcion TEXT NOT NULL,
    orden       INTEGER NOT NULL UNIQUE,
    peso        REAL NOT NULL DEFAULT 1 CHECK (peso > 0)
);
CREATE TABLE preguntas (
    id          TEXT PRIMARY KEY,
    tema_id     TEXT NOT NULL REFERENCES temas(id),
    enunciado   TEXT NOT NULL,
    correcta    INTEGER NOT NULL CHECK (correcta BETWEEN 0 AND 5),
    explicacion TEXT NOT NULL,
    apartado    TEXT NOT NULL,
    dificultad  INTEGER NOT NULL CHECK (dificultad BETWEEN 1 AND 3),
    activa      INTEGER NOT NULL DEFAULT 1 CHECK (activa IN (0, 1))
);
CREATE INDEX preguntas_tema ON preguntas(tema_id) WHERE activa = 1;
CREATE TABLE opciones (
    pregunta_id TEXT NOT NULL REFERENCES preguntas(id) ON DELETE CASCADE,
    posicion    INTEGER NOT NULL CHECK (posicion BETWEEN 0 AND 5),
    texto       TEXT NOT NULL,
    PRIMARY KEY (pregunta_id, posicion)
) WITHOUT ROWID;
CREATE TABLE intentos (
    id            INTEGER PRIMARY KEY,
    usuario_id    INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
    tema_id       TEXT REFERENCES temas(id),            -- NULL = test global
    empezado      REAL NOT NULL,
    terminado     REAL,
    num_preguntas INTEGER NOT NULL CHECK (num_preguntas BETWEEN 1 AND 40),
    aciertos      INTEGER CHECK (aciertos BETWEEN 0 AND num_preguntas),
    semilla       TEXT NOT NULL CHECK (length(semilla) = 32)  -- baraja las opciones; nunca sale del servidor
);
CREATE INDEX intentos_usuario ON intentos(usuario_id, empezado);
CREATE TABLE intento_preguntas (
    intento_id  INTEGER NOT NULL REFERENCES intentos(id) ON DELETE CASCADE,
    pregunta_id TEXT NOT NULL REFERENCES preguntas(id),
    orden       INTEGER NOT NULL CHECK (orden >= 0),
    PRIMARY KEY (intento_id, pregunta_id)
) WITHOUT ROWID;
CREATE TABLE respuestas_test (
    id          INTEGER PRIMARY KEY,
    intento_id  INTEGER NOT NULL,
    pregunta_id TEXT NOT NULL,
    usuario_id  INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
    elegida     INTEGER NOT NULL CHECK (elegida BETWEEN 0 AND 5),
    acierto     INTEGER NOT NULL CHECK (acierto IN (0, 1)),
    momento     REAL NOT NULL,
    UNIQUE (intento_id, pregunta_id),                   -- un envío duplicado no cuenta dos veces
    FOREIGN KEY (intento_id, pregunta_id) REFERENCES intento_preguntas(intento_id, pregunta_id) ON DELETE CASCADE
);
CREATE INDEX respuestas_test_usuario ON respuestas_test(usuario_id, pregunta_id, momento);
CREATE TABLE sesiones_estudio (
    id            INTEGER PRIMARY KEY,
    usuario_id    INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
    inicio        REAL NOT NULL,
    ultimo_latido REAL NOT NULL CHECK (ultimo_latido >= inicio),
    activo_s      REAL NOT NULL DEFAULT 0 CHECK (activo_s >= 0)
);
CREATE INDEX sesiones_usuario ON sesiones_estudio(usuario_id, ultimo_latido);
-- Conversaciones: cada respuesta del tutor ya se registraba; ahora con su dueño y su texto.
ALTER TABLE respuestas ADD COLUMN usuario_id INTEGER REFERENCES usuarios(id) ON DELETE SET NULL;
ALTER TABLE respuestas ADD COLUMN texto TEXT;
CREATE INDEX respuestas_usuario ON respuestas(usuario_id, id);
""",
    3: """
ALTER TABLE usuarios ADD COLUMN administrador INTEGER NOT NULL DEFAULT 0 CHECK (administrador IN (0,1));
ALTER TABLE usuarios ADD COLUMN cambio_clave INTEGER NOT NULL DEFAULT 0 CHECK (cambio_clave IN (0,1));
ALTER TABLE usuarios ADD COLUMN desactivado INTEGER NOT NULL DEFAULT 0 CHECK (desactivado IN (0,1));
CREATE TABLE secuencia_usuario (unica INTEGER PRIMARY KEY CHECK (unica = 1), ultimo INTEGER NOT NULL);
INSERT INTO secuencia_usuario VALUES (1, (SELECT COALESCE(MAX(id), 0) FROM usuarios));
""",
}
VERSION_ESQUEMA = max(MIGRACIONES)


def crear_usuario(con, nombre, hash_clave, ahora, *, administrador=False, cambio_clave=False):
    """Reserva identificadores que no se reutilizan después de eliminar cuentas."""
    uid = con.execute(
        "UPDATE secuencia_usuario SET ultimo = max(ultimo, (SELECT COALESCE(MAX(id), 0) FROM usuarios)) + 1 "
        "WHERE unica = 1 RETURNING ultimo"
    ).fetchone()[0]
    con.execute(
        "INSERT INTO usuarios (id, nombre, hash, creado, ultimo_acceso, administrador, cambio_clave) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (uid, nombre, hash_clave, ahora, ahora, administrador, cambio_clave),
    )
    return uid


def borrar_usuario(con, uid):
    con.execute("DELETE FROM respuestas WHERE usuario_id = ?", (uid,))
    con.execute("DELETE FROM usuarios WHERE id = ?", (uid,))


def conectar(ruta, solo_lectura=False):
    """Conexión nueva, configurada. Quien la abre la cierra (with closing(...))."""
    ruta = Path(ruta)
    if solo_lectura:
        con = sqlite3.connect(f"file:{ruta}?mode=ro", uri=True, timeout=ESPERA_BLOQUEO_MS / 1000)
    else:
        con = sqlite3.connect(ruta, timeout=ESPERA_BLOQUEO_MS / 1000)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.execute(f"PRAGMA busy_timeout = {ESPERA_BLOQUEO_MS}")
    return con


def _sentencias(script):
    """Parte un script SQL en sentencias completas (respeta comentarios y cadenas con «;»)."""
    salida, actual = [], ""
    for linea in script.splitlines(keepends=True):
        actual += linea
        if sqlite3.complete_statement(actual):
            salida.append(actual.strip())
            actual = ""
    if actual.strip():
        salida.append(actual.strip())
    return salida


def _proteger(ruta):
    """El archivo y sus compañeros WAL/SHM solo los puede leer el usuario del servicio (600)."""
    for sufijo in ("", "-wal", "-shm"):
        p = Path(f"{ruta}{sufijo}")
        if p.exists():
            os.chmod(p, 0o600)


def migrar(ruta, biblioteca=None):
    """Crea o actualiza el esquema sin borrar nada y sincroniza temas y preguntas. Idempotente."""
    ruta = Path(ruta)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(ruta.parent, 0o700) if ruta.parent.stat().st_uid == os.getuid() else None
    with closing(conectar(ruta)) as con:
        con.execute("PRAGMA journal_mode = WAL")
        con.execute("PRAGMA synchronous = NORMAL")         # en WAL es seguro ante cortes del proceso
        version = con.execute("PRAGMA user_version").fetchone()[0]
        for numero in sorted(MIGRACIONES):
            if numero <= version:
                continue
            # SQLite no admite «ADD COLUMN» si la columna ya existe: se comprueba antes
            sentencias = _sentencias(MIGRACIONES[numero])
            con.execute("BEGIN IMMEDIATE")              # exclusivo para escribir: otro proceso o hilo espera
            if con.execute("PRAGMA user_version").fetchone()[0] >= numero:
                con.execute("ROLLBACK")                  # otro la aplicó mientras esperábamos
                continue
            columnas = {r[1] for r in con.execute("PRAGMA table_info(respuestas)")}
            try:
                for s in sentencias:
                    s_sin_comentarios = "\n".join(l for l in s.splitlines() if not l.strip().startswith("--")).strip()
                    if not s_sin_comentarios:
                        continue
                    if s_sin_comentarios.upper().startswith("ALTER TABLE RESPUESTAS ADD COLUMN"):
                        if s_sin_comentarios.split()[5] in columnas:
                            continue
                    con.execute(s_sin_comentarios)
                con.execute(f"PRAGMA user_version = {numero}")
                con.execute("COMMIT")
            except Exception:
                con.execute("ROLLBACK")
                raise
        if biblioteca is not None:
            sembrar(con, biblioteca)
    _proteger(ruta)


def sembrar(con, biblioteca):
    """Temas desde los apuntes reales y preguntas desde banco.py (UPSERT: nunca borra respuestas)."""
    temas = list(biblioteca.temas.values())
    ids_temas = {t.id for t in temas}
    con.execute("BEGIN IMMEDIATE")
    try:
        for i, t in enumerate(temas):
            # el orden de los apuntes es único; se aparta temporalmente para poder reordenar sin choques
            con.execute("UPDATE temas SET orden = -orden - 1000 WHERE id = ? AND orden <> ?", (t.id, t.orden))
        for t in temas:
            con.execute("INSERT INTO temas (id, titulo, descripcion, orden) VALUES (?, ?, ?, ?) "
                        "ON CONFLICT(id) DO UPDATE SET titulo = excluded.titulo, descripcion = excluded.descripcion,"
                        " orden = excluded.orden", (t.id, t.titulo, t.resumen, t.orden))
        apartados = {(f.tema, f.titulo) for f in biblioteca.fragmentos}
        vigentes = []
        for p in banco.PREGUNTAS:
            if p["tema"] not in ids_temas or (p["tema"], p["apartado"]) not in apartados:
                raise ValueError(f"La pregunta {p['id']} cita un apartado que no está en los apuntes")
            if not 2 <= len(p["opciones"]) <= 6 or not 0 <= p["correcta"] < len(p["opciones"]):
                raise ValueError(f"La pregunta {p['id']} tiene opciones mal formadas")
            con.execute("INSERT INTO preguntas (id, tema_id, enunciado, correcta, explicacion, apartado, dificultad, activa)"
                        " VALUES (?, ?, ?, ?, ?, ?, ?, 1) ON CONFLICT(id) DO UPDATE SET tema_id = excluded.tema_id,"
                        " enunciado = excluded.enunciado, correcta = excluded.correcta, explicacion = excluded.explicacion,"
                        " apartado = excluded.apartado, dificultad = excluded.dificultad, activa = 1",
                        (p["id"], p["tema"], p["enunciado"], p["correcta"], p["explicacion"], p["apartado"], p["dificultad"]))
            con.execute("DELETE FROM opciones WHERE pregunta_id = ?", (p["id"],))
            con.executemany("INSERT INTO opciones (pregunta_id, posicion, texto) VALUES (?, ?, ?)",
                            [(p["id"], i, texto) for i, texto in enumerate(p["opciones"])])
            vigentes.append(p["id"])
        # las preguntas retiradas del banco se desactivan (sus respuestas antiguas se conservan)
        con.execute(f"UPDATE preguntas SET activa = 0 WHERE id NOT IN ({','.join('?' * len(vigentes))})", vigentes)
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise


def copia_de_seguridad(ruta, destino):
    """Copia consistente en caliente (API de copia de SQLite: respeta WAL y bloqueos)."""
    destino = Path(destino)
    destino.parent.mkdir(parents=True, exist_ok=True)
    with closing(conectar(ruta)) as origen, closing(sqlite3.connect(destino)) as copia:
        origen.backup(copia)
        copia.execute("PRAGMA integrity_check")
    os.chmod(destino, 0o600)
    return destino


def ahora():
    return time.time()


def json_lista(valor):
    try:
        return json.loads(valor) if valor else []
    except ValueError:
        return []
