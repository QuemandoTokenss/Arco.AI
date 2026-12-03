from contextlib import closing

from arco import administracion, aprendizaje, bd
from test_interfaz import abrir, arrancar, navegador, parar, sync_api


def test_led_en_test_solo_con_respuesta_incorrecta(navegador, tmp_path):
    base = tmp_path / "led.db"
    proc, url = arrancar(5193, "simulado", ARCO_DB=str(base))
    pagina = None
    try:
        pagina = abrir(navegador, url, usuario="pulsador_led")
        pagina.click("#abrirProgreso")
        pagina.click("[data-test=memoria_cache]")
        sync_api.expect(pagina.locator("[data-control-estado]")).to_have_text("Pulsador listo.")
        csrf = pagina.request.get(url + "/api/auth/yo").json()["csrf"]
        cabeceras = {"X-CSRF-Token": csrf}

        def pulsar(mantener=False):
            r = pagina.request.post(url + "/api/simular-pulsador", headers=cabeceras, data={"mantener": mantener})
            assert r.ok

        def led():
            return pagina.request.get(url + "/api/estado").json()["led"]

        with closing(bd.conectar(base, solo_lectura=True)) as con:
            intento, semilla = con.execute("SELECT id, semilla FROM intentos").fetchone()
            preguntas = con.execute(
                "SELECT p.id, p.correcta, (SELECT count(*) FROM opciones o WHERE o.pregunta_id = p.id) "
                "FROM intento_preguntas ip JOIN preguntas p ON p.id = ip.pregunta_id "
                "WHERE ip.intento_id = ? ORDER BY ip.orden LIMIT 2", (intento,)
            ).fetchall()
        for i, (pid, correcta, cantidad) in enumerate(preguntas):
            orden = aprendizaje.orden_opciones(semilla, pid, cantidad)
            elegida = (orden.index(correcta) + i) % cantidad
            for _ in range(elegida):
                pulsar()
            sync_api.expect(pagina.locator(".test-opcion.en-foco b")).to_have_text("ABCDEF"[elegida])
            pulsar(mantener=True)
            sync_api.expect(pagina.locator(".test-correccion.bien" if i == 0 else ".test-correccion.mal")).to_be_visible()
            assert led() is bool(i)
            if i == 0:
                pulsar(mantener=True)
                sync_api.expect(pagina.locator("#progresoTitulo")).to_have_text("Pregunta 2 de 6")
        pagina.wait_for_timeout(1700)
        assert led()
        pagina.wait_for_timeout(1400)
        assert not led()
        repetida = pagina.request.post(f"{url}/api/tests/{intento}/responder", headers=cabeceras,
                                      data={"pregunta": pid, "elegida": elegida})
        assert repetida.json()["duplicada"] and not led()
    finally:
        if pagina is not None:
            pagina.close()
        parar(proc)


def test_panel_admin_y_borrado_personal(navegador, tmp_path):
    base = tmp_path / "cuentas.db"
    proc, url = arrancar(5194, "simulado", ARCO_DB=str(base))
    paginas = []
    clave_inicial = "clave-inicial-de-prueba"
    try:
        assert administracion.inicializar(base, clave_inicial)
        alumno = abrir(navegador, url, usuario="cuenta_alumno")
        paginas.append(alumno)
        assert alumno.request.get(url + "/api/admin/resumen").status == 403
        otro = abrir(navegador, url, usuario="cuenta_independiente")
        paginas.append(otro)
        admin = navegador.new_page()
        paginas.append(admin)
        admin.goto(url)
        admin.locator("#usuario").fill("admin")
        admin.locator("#contrasena").fill(clave_inicial)
        admin.get_by_role("button", name="Entrar").click()
        admin.wait_for_url(url + "/admin")
        sync_api.expect(admin.get_by_role("heading", name="Cambiar contraseña")).to_be_visible()
        assert admin.request.get(url + "/api/admin/usuarios").status == 403
        admin.locator('[name="actual"]').fill(clave_inicial)
        admin.locator('[name="nueva"]').fill("nueva-clave-de-fixture")
        admin.get_by_role("button", name="Guardar contraseña").click()
        sync_api.expect(admin.get_by_role("button", name="Renombrar cuenta_alumno")).to_be_visible()
        admin.get_by_role("button", name="Desactivar cuenta_alumno").click()
        admin.locator("#adminAccionEnviar").click()
        sync_api.expect(admin.get_by_role("button", name="Reactivar cuenta_alumno")).to_be_visible()
        assert alumno.request.get(url + "/api/estado").status == 401
        admin.get_by_role("button", name="Reactivar cuenta_alumno").click()
        admin.locator("#adminAccionEnviar").click()
        sync_api.expect(admin.get_by_role("button", name="Desactivar cuenta_alumno")).to_be_visible()
        admin.get_by_role("button", name="Eliminar cuenta_alumno").click()
        admin.locator("#adminAccionValor").fill("cuenta_alumno")
        admin.locator("#adminAccionEnviar").click()
        sync_api.expect(admin.get_by_role("button", name="Eliminar cuenta_alumno")).to_have_count(0)
        otro.locator("#botonUsuario").click()
        otro.get_by_role("menuitem", name="Eliminar mi cuenta").click()
        dialogo = otro.get_by_role("dialog", name="Eliminar mi cuenta")
        dialogo.locator('[name="confirmar"]').fill("cuenta_independiente")
        dialogo.locator('[name="contrasena"]').fill("clave-de-prueba-1")
        dialogo.get_by_role("button", name="Eliminar mi cuenta").click()
        otro.wait_for_url(url + "/entrar")
        assert otro.request.get(url + "/api/estado").status == 401
        with closing(bd.conectar(base, solo_lectura=True)) as con:
            assert [r["nombre"] for r in con.execute("SELECT nombre FROM usuarios")] == ["admin"]
            assert con.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        for pagina in paginas:
            pagina.close()
        parar(proc)
