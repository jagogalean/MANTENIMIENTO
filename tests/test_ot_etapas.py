"""Tests de database/ot_etapas.py (reglas puras de las etapas de una OT)."""
from datetime import date, datetime

from database import ot_etapas as E

AHORA = datetime(2026, 11, 20, 10, 0)


def test_etapa_deducida_para_ots_viejas():
    assert E.etapa_de({"estado": "Completada"}) == "cerrada"
    assert E.etapa_de({"estado": "Pendiente"}) == "nueva"
    assert E.etapa_de({"estado": "Pendiente", "etapa": "cotizando"}) == "cotizando"


def test_pasar_a_cotizando_bloquea_y_espera_al_proveedor():
    p = E.patch_etapa({"estado": "Pendiente"}, "cotizando", AHORA, esperando_a="Electromecánica Pérez",
                      fecha_prometida=date(2026, 11, 22))
    assert p["estado"] == "Bloqueada"
    assert p["esperando_a"] == "Electromecánica Pérez"
    assert p["fecha_prometida"] == "2026-11-22"
    assert "Electromecánica Pérez" in p["motivo_bloqueo"]


def test_por_aprobar_espera_a_gerencia_por_defecto():
    p = E.patch_etapa({"estado": "Bloqueada"}, "por_aprobar", AHORA)
    assert p["esperando_a"] == "Gerencia"


def test_en_reparacion_no_espera_a_nadie():
    p = E.patch_etapa({"estado": "Bloqueada", "esperando_a": "X", "fecha_prometida": "2026-11-01"}, "en_reparacion", AHORA)
    assert p["estado"] == "En Ejecucion" and p["esperando_a"] is None and p["fecha_prometida"] is None
    assert p["motivo_bloqueo"] is None


def test_terminar_cierra_la_parada_y_pone_fecha_fin():
    ot = {"estado": "En Ejecucion", "maquina_parada": True, "fecha_inicio_parada": "2026-11-19T10:00:00"}
    p = E.patch_etapa(ot, "por_facturar", AHORA)
    assert p["estado"] == "Completada" and p["fecha_fin"] == AHORA.isoformat()
    assert p["maquina_parada"] is False and p["horas_paro"] == 24.0


def test_reabrir_borra_fecha_fin():
    p = E.patch_etapa({"estado": "Completada", "fecha_fin": "2026-11-19T10:00:00"}, "en_reparacion", AHORA)
    assert p["fecha_fin"] is None


def test_de_por_facturar_a_cerrada_conserva_fecha_fin():
    p = E.patch_etapa({"estado": "Completada", "fecha_fin": "2026-11-19T10:00:00"}, "cerrada", AHORA)
    assert "fecha_fin" not in p


def test_parada_suma_horas_previas():
    ot = {"maquina_parada": True, "fecha_inicio_parada": "2026-11-20T08:00:00", "horas_paro": 1.5}
    assert E.patch_parada(ot, False, AHORA)["horas_paro"] == 3.5
    assert E.patch_parada({"maquina_parada": False}, True, AHORA)["fecha_inicio_parada"] == AHORA.isoformat()
    assert E.patch_parada({"maquina_parada": False}, False, AHORA) == {}


def test_promesa_vencida_y_dias_en_etapa():
    ot = {"etapa": "cotizando", "fecha_prometida": "2026-11-18", "etapa_desde": "2026-11-15T09:00:00"}
    assert E.promesa_vencida(ot, AHORA.date())
    assert E.dias_en_etapa(ot, AHORA) == 5
    assert not E.promesa_vencida({**ot, "etapa": "cerrada"}, AHORA.date())


def test_whatsapp_paraguay():
    assert E.telefono_whatsapp("0981 123-456") == "595981123456"
    assert E.telefono_whatsapp("+595 981 123456") == "595981123456"
    assert E.telefono_whatsapp("981123456") == "595981123456"
    assert E.telefono_whatsapp("123") is None
    assert E.link_whatsapp("0981123456", "Hola OT-1").startswith("https://wa.me/595981123456?text=Hola%20OT-1")
