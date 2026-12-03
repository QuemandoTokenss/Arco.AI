"""Métricas de la Raspberry: CPU, memoria, temperatura y procesos (datos reales del sistema).

Los procesos que se miden son los de la arquitectura de ARCO.AI:
  - el servidor web (este proceso, con sus hilos),
  - el proceso IA (hijo de este),
  - Ollama, que es quien ejecuta el modelo (servicio aparte; puede tener varios
    procesos: el servidor y el «runner» que carga el modelo).
La CPU de cada proceso se da en % de la CPU total, igual que el indicador general.
"""
import threading
import time

import psutil

from .termica import leer_temperatura

NUCLEOS = psutil.cpu_count() or 1
HILOS_PROPIOS = ("pulsador", "respuestas", "registro")
_cache = {}                       # pid -> psutil.Process (cpu_percent necesita el mismo objeto)
_ollama = {"cuando": 0.0, "pids": []}


def _proceso(pid):
    p = _cache.get(pid)
    if p is None:
        p = _cache[pid] = psutil.Process(pid)
        p.cpu_percent(interval=None)  # la primera lectura siempre es 0: arranca la medida
    return p


def _medir(pids):
    """Suma CPU (% del total) y memoria residente de una lista de procesos."""
    cpu = memoria = 0.0
    vivos = []
    for pid in pids:
        try:
            p = _proceso(pid)
            with p.oneshot():
                cpu += p.cpu_percent(interval=None) / NUCLEOS
                memoria += p.memory_info().rss
            vivos.append(pid)
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            _cache.pop(pid, None)
    return vivos, round(cpu, 1), round(memoria / 2**20)


def _pids_ollama():
    """Busca los procesos de Ollama cada 10 s (recorrer todos los procesos cuesta algo)."""
    if time.monotonic() - _ollama["cuando"] > 10:
        _ollama["cuando"] = time.monotonic()
        _ollama["pids"] = [p.pid for p in psutil.process_iter(["name"])
                           if (p.info["name"] or "").lower().startswith("ollama")]
    return _ollama["pids"]


def procesos(pid_ia=None):
    resultado = []
    web, cpu, mem = _medir([psutil.Process().pid])
    hilos = [h.name for h in threading.enumerate() if h.name in HILOS_PROPIOS and h.is_alive()]
    resultado.append({"id": "web", "pids": web, "cpu": cpu, "memoria_mb": mem, "hilos": hilos})
    ia, cpu, mem = _medir([pid_ia] if pid_ia else [])
    resultado.append({"id": "ia", "pids": ia, "cpu": cpu, "memoria_mb": mem})
    ollama, cpu, mem = _medir(_pids_ollama())
    if not ollama:
        _ollama["cuando"] = 0.0  # si no se encuentra, se vuelve a buscar en la próxima lectura
    resultado.append({"id": "ollama", "pids": ollama, "cpu": cpu, "memoria_mb": mem})
    return resultado


def leer(pid_ia=None):
    memoria = psutil.virtual_memory()
    return {
        "cpu": psutil.cpu_percent(interval=None),
        "cpu_nucleos": psutil.cpu_percent(interval=None, percpu=True),
        "memoria": memoria.percent,
        "memoria_usada_mb": round(memoria.used / 2**20),
        "memoria_disponible_mb": round(memoria.available / 2**20),
        "memoria_total_mb": round(memoria.total / 2**20),
        "temperatura": leer_temperatura(),
        "procesos": procesos(pid_ia),
    }
