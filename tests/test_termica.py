"""Protección térmica con un sensor simulado (un archivo, igual que el de Linux)."""
import pytest

from arco.termica import ProteccionTermica, leer_alertas_firmware, leer_temperatura


def sensor(tmp_path, grados):
    f = tmp_path / "temp"
    f.write_text(str(int(grados * 1000)))
    return f


def test_lee_el_formato_de_linux(tmp_path):
    assert leer_temperatura(sensor(tmp_path, 54.3)) == 54.3
    assert leer_temperatura(tmp_path / "no_existe") is None


def test_pausa_con_histeresis(tmp_path):
    f = sensor(tmp_path, 60)
    t = ProteccionTermica(lambda: leer_temperatura(f))
    assert t.estado()["estado"] == "ok"
    f.write_text("75000")
    assert t.estado()["estado"] == "enfriando"
    f.write_text("74000")                       # ha bajado, pero no lo bastante
    assert t.estado()["estado"] == "enfriando"
    f.write_text("69900")
    e = t.estado()
    assert e["estado"] == "ok" and e["temperatura"] == 69.9 and e["reanuda"] == 70


def test_corte_durante_una_respuesta(tmp_path):
    f = sensor(tmp_path, 77.999)
    t = ProteccionTermica(lambda: leer_temperatura(f))
    assert not t.hay_que_cortar()
    f.write_text("78000")
    assert t.hay_que_cortar()
    assert t.estado()["estado"] == "enfriando"


def test_sin_sensor_no_finge_proteccion():
    t = ProteccionTermica(lambda: None)
    e = t.estado()
    assert e["estado"] == "sin_sensor" and e["temperatura"] is None
    assert not t.hay_que_cortar()


def test_umbrales_incoherentes():
    with pytest.raises(ValueError):
        ProteccionTermica(lambda: 50, pausa=70, reanuda=75, corte=85)
    with pytest.raises(ValueError):
        ProteccionTermica(lambda: 50, pausa=75, reanuda=70, corte=79)


def test_sensor_ausente_no_borra_la_histeresis(tmp_path):
    f = sensor(tmp_path, 86)
    t = ProteccionTermica(lambda: leer_temperatura(f))
    assert t.estado()["estado"] == "enfriando"
    f.unlink()
    assert t.estado()["estado"] == "sin_sensor"
    f.write_text("75000")
    assert t.estado()["estado"] == "enfriando"


def test_lee_alertas_actuales_e_ignora_el_historial(monkeypatch):
    monkeypatch.setattr("subprocess.check_output", lambda *a, **kw: "throttled=0x50000\n")
    assert leer_alertas_firmware() == 0
    monkeypatch.setattr("subprocess.check_output", lambda *a, **kw: "throttled=0x50005\n")
    assert leer_alertas_firmware() == 5
    monkeypatch.setattr("subprocess.check_output", lambda *a, **kw: "lectura inválida")
    assert leer_alertas_firmware() is None


def test_estado_rearma_solo_con_firmware_sano_y_temperatura_baja(tmp_path):
    f = sensor(tmp_path, 73)
    alertas = 1
    t = ProteccionTermica(lambda: leer_temperatura(f), leer_firmware=lambda: alertas)
    assert t.motivo_de_corte() == "alerta_firmware"
    assert t.estado()["estado"] == "alerta_firmware"
    alertas = None
    assert t.motivo_de_corte() == "sin_firmware"
    assert t.estado()["estado"] == "sin_firmware"
    alertas = 0
    assert t.estado()["estado"] == "enfriando"
    f.write_text("69000")
    assert t.estado()["estado"] == "ok"
