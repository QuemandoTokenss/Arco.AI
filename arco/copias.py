"""Copias de seguridad de la base de datos de ARCO.AI.

  python -m arco.copias crear  [carpeta]        copia en caliente (el servicio puede seguir en marcha)
  python -m arco.copias comprobar <copia.db>    integridad y recuento de filas
  python -m arco.copias restaurar <copia.db>    con el servicio PARADO; guarda antes la base actual

La copia usa la API de copia de SQLite (sqlite3.Connection.backup): respeta el WAL y los bloqueos,
así que el resultado es coherente aunque el hilo de registro esté escribiendo. Los archivos se
crean con permisos 600. La ruta de la base es ARCO_DB (por defecto, la del servicio).
"""
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path

from . import bd
from .registro import RUTA

CARPETA = Path(os.environ.get("ARCO_COPIAS", Path(RUTA).parent / "copias"))
TABLAS = ("usuarios", "intentos", "respuestas_test", "sesiones_estudio", "respuestas", "medidas")


def crear(carpeta=CARPETA):
    destino = Path(carpeta) / f"arco-{time.strftime('%Y%m%d-%H%M%S')}.db"
    Path(carpeta).mkdir(parents=True, exist_ok=True)
    os.chmod(carpeta, 0o700)
    bd.copia_de_seguridad(RUTA, destino)
    return destino


def comprobar(copia):
    with closing(sqlite3.connect(f"file:{copia}?mode=ro", uri=True)) as con:
        integridad = con.execute("PRAGMA integrity_check").fetchone()[0]
        existentes = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        filas = {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in TABLAS if t in existentes}
        version = con.execute("PRAGMA user_version").fetchone()[0]
    return integridad, version, filas


def servicio_activo():
    try:
        return subprocess.run(["systemctl", "--user", "is-active", "--quiet", "arco-ai-qwen.service"]).returncode == 0
    except OSError:
        return False


def restaurar(copia):
    integridad, _, _ = comprobar(copia)
    if integridad != "ok":
        raise SystemExit(f"La copia {copia} está dañada ({integridad}): no se restaura.")
    if servicio_activo():
        raise SystemExit("Para el servicio antes de restaurar: systemctl --user stop arco-ai-qwen.service")
    actual = Path(RUTA)
    if actual.exists():
        seguridad = crear(CARPETA / "antes-de-restaurar")
        print(f"Base actual guardada en {seguridad}")
    for sufijo in ("-wal", "-shm"):
        Path(f"{actual}{sufijo}").unlink(missing_ok=True)
    shutil.copyfile(copia, actual)
    os.chmod(actual, 0o600)
    print(f"Restaurada {copia} → {actual}. Arranca el servicio: systemctl --user start arco-ai-qwen.service")


if __name__ == "__main__":
    orden = sys.argv[1] if len(sys.argv) > 1 else ""
    if orden == "crear":
        destino = crear(sys.argv[2] if len(sys.argv) > 2 else CARPETA)
        print(destino, *comprobar(destino))
    elif orden == "comprobar" and len(sys.argv) == 3:
        print(*comprobar(sys.argv[2]))
    elif orden == "restaurar" and len(sys.argv) == 3:
        restaurar(sys.argv[2])
    else:
        print(__doc__)
        sys.exit(2)
