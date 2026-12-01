"""Tests de database/indicadores.py (lógica pura). Correr con:  python -m pytest -q"""
from datetime import date

from database import indicadores as I

MAQ = [{"id": 1, "nombre": "Extrusora"}, {"id": 2, "nombre": "Bobinadora"}]
NOV = (date(2026, 11, 1), date(2026, 12, 1))   # 30 días = 720 h por máquina


def ot(**kw):
    base = {"id": kw.pop("id", 1), "maquina_id": 1, "tipo_mantenimiento": "Correctivo", "estado": "Completada",
            "fecha_inicio": "2026-11-10T08:00:00", "fecha_fin": "2026-11-10T12:00:00", "horas_paro": 0}
    base.update(kw)
    return base


def test_sin_ots_disponibilidad_total_y_sin_mtbf():
    k = I.kpis_periodo(MAQ, [], *NOV)
    assert k["horas_periodo"] == 1440
    assert k["disponibilidad"] == 100.0
    assert k["mtbf"] is None and k["mttr"] is None and k["fallas"] == 0


def test_kpis_basicos():
    ots = [ot(id=1, horas_paro=10), ot(id=2, horas_paro=30, fecha_inicio="2026-11-20T00:00:00",
                                       fecha_fin="2026-11-22T00:00:00")]
    k = I.kpis_periodo(MAQ, ots, *NOV)
    assert k["horas_paro"] == 40
    assert k["fallas"] == 2
    assert k["disponibilidad"] == round(100 * 1400 / 1440, 1)
    assert k["mtbf"] == 700.0
    assert k["mttr"] == 20.0
    assert k["tiempo_resolucion"] == 26.0        # (4 h + 48 h) / 2


def test_paro_historico_no_contamina_el_periodo():
    vieja = ot(id=9, horas_paro=5000, fecha_inicio="2025-01-05T00:00:00", fecha_fin="2025-01-06T00:00:00")
    k = I.kpis_periodo(MAQ, [vieja], *NOV)
    assert k["disponibilidad"] == 100.0 and k["horas_paro"] == 0


def test_preventivas_no_cuentan_como_falla_pero_si_su_paro():
    prev = ot(id=3, tipo_mantenimiento="Preventivo", horas_paro=8)
    k = I.kpis_periodo(MAQ, [prev], *NOV)
    assert k["fallas"] == 0 and k["horas_paro"] == 8 and k["mtbf"] is None


def test_kpis_de_una_maquina():
    ots = [ot(id=1, maquina_id=1, horas_paro=72), ot(id=2, maquina_id=2, horas_paro=5)]
    k = I.kpis_periodo(MAQ, ots, *NOV, maquina_id=1)
    assert k["horas_periodo"] == 720 and k["horas_paro"] == 72 and k["disponibilidad"] == 90.0


def test_costo_ot_incluye_terceros_y_separa_lucro_cesante():
    o = ot(id=5, costo_mano_obra=100, costo_factura_tercero=1000, costo_flete_logistica=50, costo_lucro_cesante=9999)
    c = I.costo_ot(o, {5: 200})
    assert c["total"] == 1350 and c["lucro_cesante"] == 9999


def test_costo_repuestos_usa_costo_del_consumo_si_existe():
    repuestos = [{"id": 7, "costo_unitario": 500}]
    consumos = [{"ot_id": 1, "repuesto_id": 7, "cantidad_usada": 2},
                {"ot_id": 1, "repuesto_id": 7, "cantidad_usada": 1, "costo_unitario": 300}]
    assert I.costo_repuestos_por_ot(consumos, repuestos) == {1: 1300}


def test_costos_por_maquina_y_gasto_por_mes():
    ots = [ot(id=1, maquina_id=1, costo_factura_tercero=1000), ot(id=2, maquina_id=2, costo_mano_obra=10)]
    filas = I.costos_por_maquina(MAQ, ots, [], [])
    assert [f["nombre"] for f in filas] == ["Extrusora", "Bobinadora"]
    assert I.gasto_por_mes(ots, [], [])["2026-11-01"]["terceros"] == 1000


def test_periodos():
    assert I.periodo_mes(date(2026, 12, 15)) == (date(2026, 12, 1), date(2027, 1, 1))
    assert I.periodo_anio(date(2026, 3, 3)) == (date(2026, 1, 1), date(2027, 1, 1))
