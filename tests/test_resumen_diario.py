"""Tests del resumen diario por correo (database/resumen_diario.py)."""
from datetime import datetime

from database import resumen_diario as R

AHORA = datetime(2026, 12, 2, 7, 0)       # miércoles


def datos(**extra):
    base = {
        "maquinas": [{"id": 1, "nombre": "Extrusora COEX", "costo_hora_parada": 1_000_000},
                     {"id": 2, "nombre": "Bobinadora", "costo_hora_parada": 0}],
        "ots": [], "planes": [], "repuestos": [], "avisos": [], "cotizaciones": [],
    }
    base.update(extra)
    return base


def test_dia_tranquilo():
    asunto, html, texto = R.armar_resumen(datos(), AHORA)
    assert asunto == "Mantenimiento · miércoles 02/12 · todo en orden"
    assert "Todo en orden" in html


def test_dia_con_problemas_en_orden_de_importancia():
    ots = [
        {"id": 1, "codigo": "OT-2026-0001", "maquina_id": 1, "estado": "En Ejecucion", "etapa": "en_reparacion",
         "maquina_parada": True, "fecha_inicio_parada": "2026-12-01T19:00:00", "fecha_inicio": "2026-12-01T19:00:00"},
        {"id": 2, "codigo": "OT-2026-0002", "maquina_id": 2, "estado": "Bloqueada", "etapa": "cotizando",
         "esperando_a": "Electromecánica Pérez", "fecha_prometida": "2026-11-30", "etapa_desde": "2026-11-27T10:00:00"},
        {"id": 3, "codigo": "OT-2026-0003", "maquina_id": 2, "estado": "Bloqueada", "etapa": "por_aprobar",
         "esperando_a": "Gerencia", "etapa_desde": "2026-12-01T10:00:00"},
        {"id": 4, "codigo": "OT-2026-0004", "maquina_id": 1, "estado": "Completada", "etapa": "cerrada",
         "fecha_inicio": "2026-12-01T08:00:00", "fecha_fin": "2026-12-01T15:00:00", "trabajo_realizado": "Cambio de correa"},
    ]
    cotis = [{"ot_id": 3, "monto": 3_500_000, "moneda": "PYG", "proveedor": "Taller Sosa", "recomendada": True,
              "creado_en": "2026-12-01T10:00:00"}]
    planes = [{"id": 9, "maquina_id": 1, "nombre_plan": "Lubricación", "proxima_ejecucion": "2026-11-25"},
              {"id": 10, "maquina_id": 2, "nombre_plan": "Limpieza", "proxima_ejecucion": "2026-12-05"}]
    repuestos = [{"nombre": "Rodamiento 6204", "stock_actual": 0, "stock_minimo": 2},
                 {"nombre": "Tornillo", "stock_actual": 5, "stock_minimo": 0}]
    avisos = [{"equipo_id": 1, "descripcion": "Pierde aceite", "prioridad": "Alta", "fecha_reporte": "2026-12-02T06:00:00"}]
    asunto, html, texto = R.armar_resumen(datos(ots=ots, cotizaciones=cotis, planes=planes, repuestos=repuestos,
                                                avisos=avisos), AHORA, "https://app")
    assert asunto == ("Mantenimiento · miércoles 02/12 · 1 parada(s), 1 promesa(s) vencida(s), "
                      "1 por aprobar, 1 aviso(s) QR")
    orden = [texto.index(t) for t in ("MÁQUINAS PARADAS", "PROMESAS VENCIDAS", "COTIZACIONES ESPERANDO A GERENCIA",
                                      "AVISOS POR QR", "PREVENTIVOS VENCIDOS", "PREVENTIVOS DE LOS PRÓXIMOS 7 DÍAS",
                                      "STOCK BAJO MÍNIMO", "AYER")]
    assert orden == sorted(orden)
    assert "parada hace 12 h" in texto and "Gs. 12.000.000" in texto          # 12 h × 1.000.000
    assert "Electromecánica Pérez prometió para el 30/11" in texto
    assert "(recomendada)" in texto
    assert "ESPERANDO A OTROS" not in texto        # la vencida y la de gerencia ya salen en su sección
    assert "Rodamiento 6204: 0 de mínimo 2 (SIN STOCK)" in texto and "Tornillo" not in texto
    assert "Terminada: OT-2026-0004" in texto and "Cambio de correa" in texto
    assert "https://app" in html


def test_html_escapa_lo_que_escribe_la_gente():
    avisos = [{"equipo_id": 1, "descripcion": "<script>x</script>", "fecha_reporte": "2026-12-02T06:00:00"}]
    _, html, _ = R.armar_resumen(datos(avisos=avisos), AHORA)
    assert "<script>" not in html and "&lt;script&gt;" in html


def test_leer_datos_con_la_base_en_memoria():
    from tests.fake_supabase import FakeSupabase
    db = FakeSupabase()
    db.nueva_fila("maquinas", {"id": 1, "nombre": "Extrusora"})
    db.nueva_fila("solicitudes_falla", {"equipo_id": 1, "estado": "Pendiente"})
    db.nueva_fila("solicitudes_falla", {"equipo_id": 1, "estado": "Descartado"})
    db.nueva_fila("ot_cotizaciones", {"ot_id": 1, "estado": "Aprobada"})
    d = R.leer_datos(db)
    assert len(d["avisos"]) == 1 and d["cotizaciones"] == [] and d["maquinas"][0]["nombre"] == "Extrusora"


def test_destinatarios():
    assert R.destinatarios_de("a@x.com; b@x.com", ["c@x.com"]) == ["a@x.com", "b@x.com"]
    assert R.destinatarios_de("", ["c@x.com"]) == ["c@x.com"]
