"""Memoria y CPU del navegador con la app abierta en reposo + carga de autenticación.
Uso: python navegador_y_auth.py <release> <puerto> <etiqueta> <salida.json> [--auth]
Motor simulado (sin inferencia): mide solo la web. PSS de Chromium = suma de PSS de sus procesos
(PSS reparte las páginas compartidas, así que sí se puede sumar)."""
import json, os, statistics, subprocess, sys, tempfile, threading, time, urllib.request, http.cookiejar
import psutil
from playwright.sync_api import sync_playwright

release, puerto, etiqueta, salida = sys.argv[1], int(sys.argv[2]), sys.argv[3], sys.argv[4]
AUTH = "--auth" in sys.argv
URL = f"http://127.0.0.1:{puerto}"
tmp = tempfile.mkdtemp()
env = dict(os.environ, PYTHONPATH="/usr/lib/python3/dist-packages", ARCO_SIMULAR="1", ARCO_IA_URL="simulado",
           ARCO_PUERTO=str(puerto), ARCO_DB=tmp + "/a.db")
proc = subprocess.Popen(["/home/pi/arquitutor/.venv/bin/python", "-m", "arco"], cwd=release, env=env,
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
time.sleep(5)


def pss(pid):
    try:
        for l in open(f"/proc/{pid}/smaps_rollup"):
            if l.startswith("Pss:"):
                return int(l.split()[1]) / 1024
    except OSError:
        return 0


def chromium():
    return [p for p in psutil.process_iter(["name", "cmdline"]) if p.info["name"] and "chrom" in p.info["name"]
            and any("playwright" in a for a in (p.info["cmdline"] or []))]


res = {"etiqueta": etiqueta}
try:
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path="/usr/bin/chromium")
        pg = b.new_page(viewport={"width": 1366, "height": 768})
        if AUTH:
            csrf = pg.request.get(URL + "/api/auth/yo").json()["csrf"]
            d = {"usuario": "medida", "contrasena": "clave-de-prueba-1", "confirmar": "clave-de-prueba-1"}
            pg.request.post(URL + "/api/auth/registro", data=d, headers={"X-CSRF-Token": csrf})
        pg.goto(URL)
        pg.wait_for_selector(".modulo", state="attached")
        pg.fill("#pregunta", "¿Qué es la TLB?"); pg.keyboard.press("Enter")       # modo conversación (modo estudio)
        pg.wait_for_selector(".msg.ia.ok")
        pg.wait_for_timeout(5000)
        cdp = pg.context.new_cdp_session(pg)
        cdp.send("Performance.enable")
        procesos = chromium()
        for q in procesos:
            q.cpu_percent(None)
        pg.wait_for_timeout(20000)                                                # 20 s en reposo con la página abierta
        cpu = sum(q.cpu_percent(None) for q in procesos if q.is_running())
        metricas = {m["name"]: m["value"] for m in cdp.send("Performance.getMetrics")["metrics"]}
        res["navegador"] = {"pss_chromium_mb": round(sum(pss(q.pid) for q in chromium()), 1),
                            "js_heap_usado_mb": round(metricas["JSHeapUsedSize"] / 2**20, 1),
                            "nodos_dom": int(metricas["Nodes"]), "cpu_chromium_reposo_pct": round(cpu, 1),
                            "procesos_chromium": len(procesos)}
        b.close()
    if AUTH:   # 5 inicios de sesión a la vez: latencia y pico de memoria del proceso web
        pico = [pss(proc.pid)]
        parar = threading.Event()
        def vigilar():
            while not parar.is_set():
                pico.append(pss(proc.pid)); time.sleep(0.02)
        threading.Thread(target=vigilar, daemon=True).start()
        tiempos = []
        def entrar():
            jar = http.cookiejar.CookieJar(); op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
            csrf = json.load(op.open(URL + "/api/auth/yo"))["csrf"]
            req = urllib.request.Request(URL + "/api/auth/entrar", data=json.dumps({"usuario": "medida", "contrasena": "clave-de-prueba-1"}).encode(),
                                         headers={"Content-Type": "application/json", "X-CSRF-Token": csrf})
            t = time.perf_counter(); op.open(req, timeout=60).read(); tiempos.append((time.perf_counter() - t) * 1000)
        base = pss(proc.pid)
        hilos = [threading.Thread(target=entrar) for _ in range(5)]
        t0 = time.perf_counter()
        for h in hilos: h.start()
        for h in hilos: h.join()
        total = (time.perf_counter() - t0) * 1000
        parar.set(); time.sleep(0.1)
        res["auth_5_simultaneos"] = {"latencia_ms": [round(x) for x in sorted(tiempos)], "total_ms": round(total),
                                     "pss_web_base_mb": round(base, 1), "pss_web_pico_mb": round(max(pico), 1)}
finally:
    proc.terminate(); proc.wait(timeout=20)
json.dump(res, open(salida, "w"), indent=1, ensure_ascii=False)
print(json.dumps(res, ensure_ascii=False, indent=1))
