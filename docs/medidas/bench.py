"""Medición comparable de ARCO.AI (antes/después).

Uso: python bench.py <release> <puerto> <etiqueta> <salida.json> [--auth] [--reps N]
- Arranca una instancia AISLADA (base de datos temporal) con la misma configuración que el servicio.
- Memoria: PSS (/proc/<pid>/smaps_rollup), que reparte las páginas compartidas y se puede sumar.
  Ollama corre como otro usuario: de él solo se puede leer RSS (se informa aparte, sin sumar).
- CPU del sistema con psutil.cpu_percent (media de la ventana), temperatura con vcgencmd.
- Generación: mismo prompt, N repeticiones, esperando a que la placa baje de 56 °C entre ellas.
"""
import http.cookiejar, json, os, statistics, subprocess, sys, tempfile, time, urllib.request

import psutil

release, puerto, etiqueta, salida = sys.argv[1], int(sys.argv[2]), sys.argv[3], sys.argv[4]
AUTH = "--auth" in sys.argv
REPS = int(sys.argv[sys.argv.index("--reps") + 1]) if "--reps" in sys.argv else 3
PROMPT = "¿Qué es la localidad espacial en la memoria caché?"
URL = f"http://127.0.0.1:{puerto}"
tmp = tempfile.mkdtemp(prefix="arco-bench-")
env = dict(os.environ, PYTHONPATH="/usr/lib/python3/dist-packages", PYTHONDONTWRITEBYTECODE="1",
           ARCO_HOST="127.0.0.1", ARCO_PUERTO=str(puerto), ARCO_SIMULAR="1",
           ARCO_IA_URL="http://127.0.0.1:11434", ARCO_IA_MODELO="qwen3:1.7b", ARCO_IA_HILOS="1",
           ARCO_IA_CONTEXTO="2048", ARCO_IA_KEEP_ALIVE="0", ARCO_REFRIGERACION_CONFIRMADA="1",
           ARCO_TEMP_PAUSA="73", ARCO_TEMP_CORTE="75", ARCO_DB=os.path.join(tmp, "arco.db"),
           ARCO_SECRETO_RUTA=os.path.join(tmp, "secreto"))
PY = "/home/pi/arquitutor/.venv/bin/python"

jar = http.cookiejar.CookieJar()
web = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
csrf = {"v": None}


def api(ruta, datos=None):
    cab = {"Content-Type": "application/json"}
    if csrf["v"]:
        cab["X-CSRF-Token"] = csrf["v"]
    req = urllib.request.Request(URL + ruta, data=None if datos is None else json.dumps(datos).encode(), headers=cab)
    t = time.perf_counter()
    with web.open(req, timeout=30) as r:
        cuerpo = json.loads(r.read() or b"{}")
    return cuerpo, (time.perf_counter() - t) * 1000


def pss(pid):
    try:
        with open(f"/proc/{pid}/smaps_rollup") as f:
            for linea in f:
                if linea.startswith("Pss:"):
                    return int(linea.split()[1]) / 1024
    except OSError:
        return None


def temp():
    return float(subprocess.run(["vcgencmd", "measure_temp"], capture_output=True, text=True).stdout.split("=")[1].split("'")[0])


def ollama_rss():
    return sum(p.info["memory_info"].rss for p in psutil.process_iter(["name", "memory_info"])
               if p.info["name"] and p.info["name"].startswith("ollama") and p.info["memory_info"]) / 2**20


def esperar_frio(limite=56, maximo=300):
    t0 = time.time()
    while temp() > limite and time.time() - t0 < maximo:
        time.sleep(5)


res = {"etiqueta": etiqueta, "release": os.path.basename(release), "prompt": PROMPT, "reps": REPS}
proc = subprocess.Popen([PY, "-m", "arco"], cwd=release, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
try:
    for _ in range(80):
        try:
            api("/api/sistema"); break
        except OSError:
            time.sleep(0.25)
    if AUTH:
        yo, _ = api("/api/auth/yo"); csrf["v"] = yo["csrf"]
        r, ms = api("/api/auth/registro", {"usuario": "bench", "contrasena": "contrasena-de-prueba-1", "confirmar": "contrasena-de-prueba-1"})
        csrf["v"] = r["csrf"]; res["registro_ms"] = round(ms, 1)
        api("/api/auth/salir", {}); yo, _ = api("/api/auth/yo"); csrf["v"] = yo["csrf"]
        r, ms = api("/api/auth/entrar", {"usuario": "bench", "contrasena": "contrasena-de-prueba-1"})
        csrf["v"] = r["csrf"]; res["login_ms"] = round(ms, 1)
    esperar_frio()
    time.sleep(15)                                   # arranque terminado, Ollama sin modelo cargado (keep_alive 0)
    hijos = psutil.Process(proc.pid).children(recursive=True)
    p_ia = next((h.pid for h in hijos if "python" in h.name()), None)
    psutil.cpu_percent(None); time.sleep(20)
    res["reposo"] = {"cpu_sistema_pct": psutil.cpu_percent(None), "pss_web_mb": round(pss(proc.pid), 1),
                     "pss_ia_mb": round(pss(p_ia), 1) if p_ia else None,
                     "mem_disponible_mb": psutil.virtual_memory().available // 2**20,
                     "swap_usada_mb": psutil.swap_memory().used // 2**20, "temp_c": temp(),
                     }
    # latencia de consultas principales (media de 20)
    lat = {}
    rutas = ["/api/estado?desde=0", "/api/temas", "/api/historial"] + (["/api/progreso", "/api/conversaciones"] if AUTH else [])
    for ruta in rutas:
        ms = [api(ruta)[1] for _ in range(20)]
        lat[ruta] = {"media_ms": round(statistics.mean(ms), 2), "p95_ms": round(sorted(ms)[18], 2)}
    res["latencias"] = lat
    # generación
    gens = []
    for i in range(REPS):
        esperar_frio()
        t_ini = temp()
        version = api("/api/estado?desde=0")[0]["version"]
        psutil.cpu_percent(None)
        t0 = time.perf_counter()
        pid = api("/api/preguntar", {"texto": PROMPT})[0]["id"]
        primer = None; cpus = []; temps = []; min_disp = 10**9; max_swap = 0; pico_web = 0
        while True:
            time.sleep(0.25)
            f = api(f"/api/estado?desde=0")[0]
            m = next((x for x in f["mensajes"] if x["id"] == pid and x["rol"] == "ia"), None)
            if m and m["texto"] and primer is None:
                primer = time.perf_counter() - t0
            if len(cpus) < 1000 and int((time.perf_counter() - t0) * 4) % 4 == 0:
                cpus.append(psutil.cpu_percent(None)); temps.append(temp())
                vm = psutil.virtual_memory(); min_disp = min(min_disp, vm.available // 2**20); max_swap = max(max_swap, psutil.swap_memory().used // 2**20); pico_web = max(pico_web, pss(proc.pid) or 0)
            if m and m["estado"] in ("ok", "error", "enfriando"):
                break
            if time.perf_counter() - t0 > 400:
                break
        md = (m or {}).get("medidas") or {}
        gens.append({"estado": m and m["estado"], "ttft_cliente_s": primer and round(primer, 2),
                     "total_cliente_s": round(time.perf_counter() - t0, 1),
                     "tokens": md.get("tokens"), "tokens_s": md.get("tokens_por_segundo"),
                     "carga_modelo_s": md.get("carga_modelo_s"), "leer_pregunta_s": md.get("leer_pregunta_s"),
                     "cpu_sistema_media_pct": round(statistics.mean(cpus), 1) if cpus else None,
                     "temp_inicio_c": t_ini, "temp_max_c": max(temps) if temps else None,
                     "mem_disponible_min_mb": min_disp, "swap_max_mb": max_swap, "pss_web_pico_mb": round(pico_web, 1)})
        print(etiqueta, "rep", i + 1, gens[-1], flush=True)
    res["generaciones"] = gens
    db = env["ARCO_DB"]
    res["db_bytes"] = sum(os.path.getsize(db + s) for s in ("", "-wal", "-shm") if os.path.exists(db + s))
    res["pss_web_final_mb"] = round(pss(proc.pid), 1)
finally:
    proc.terminate(); proc.wait(timeout=30)
json.dump(res, open(salida, "w"), indent=1, ensure_ascii=False)
print(json.dumps({k: v for k, v in res.items() if k != "generaciones"}, ensure_ascii=False, indent=1))
