from arco import estado as estado_modulo
from arco.estado import CONTROL_TEST_S, Estado


def test_gestos_solo_llegan_a_la_cuenta_y_ventana_propietarias():
    estado = Estado()
    assert estado.configurar_control_test(1, "ventana-a", "activar")
    control = estado.control_test(1)
    estado.gesto_test(control, "avanzar")
    estado.gesto_test(control, "confirmar")

    assert estado.foto(usuario=2, control_test="ventana-a")["acciones_test"] == []
    assert estado.foto(usuario=1, control_test="ventana-b")["acciones_test"] == []
    assert [a["gesto"] for a in estado.foto(usuario=1, control_test="ventana-a")["acciones_test"]] == [
        "avanzar", "confirmar",
    ]


def test_una_pulsacion_iniciada_en_otra_ventana_no_se_transfiere():
    estado = Estado()
    estado.configurar_control_test(1, "ventana-a", "activar")
    antigua = estado.control_test(1)
    estado.configurar_control_test(2, "ventana-b", "activar")

    assert not estado.configurar_control_test(1, "ventana-a", "renovar")
    estado.configurar_control_test(1, "ventana-a", "salir")
    estado.gesto_test(antigua, "confirmar")
    assert estado.control_test(1) == (2, "ventana-b")
    assert estado.foto(usuario=2, control_test="ventana-b")["acciones_test"] == []


def test_el_control_caduca_si_la_ventana_no_renueva(monkeypatch):
    momento = 100
    monkeypatch.setattr(estado_modulo.time, "monotonic", lambda: momento)
    estado = Estado()
    estado.configurar_control_test(1, "ventana", "activar")
    control = estado.control_test(1)
    momento += CONTROL_TEST_S - 1
    assert estado.configurar_control_test(1, "ventana", "renovar")
    momento += CONTROL_TEST_S
    assert estado.control_test(1) is None
    assert not estado.configurar_control_test(1, "ventana", "renovar")
    estado.gesto_test(control, "confirmar")
    assert estado.foto(usuario=1, control_test="ventana")["acciones_test"] == []
