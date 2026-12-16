"""Plan anual de preventivos por sector y máquina (Calendario → Plan anual por sector)."""
import io
from datetime import date

import pytest

from database import arbol as A
from database import mapa_preventivos as MP

MAQUINAS = [
    {"id": 1, "nombre": "COEX R9", "codigo_jerarquico": "001"},
    {"id": 2, "nombre": "Planta baja", "codigo_jerarquico": "001A", "parent_id": 1},
    {"id": 3, "nombre": "Extrusoras", "codigo_jerarquico": "001A01", "parent_id": 2},
    {"id": 4, "nombre": "Reductor", "codigo_jerarquico": "001A0101", "parent_id": 3},
    {"id": 5, "nombre": "Bobinadora", "codigo_jerarquico": "001E", "parent_id": 1},
    {"id": 6, "nombre": "Aire comprimido", "codigo_jerarquico": "002"},
    {"id": 7, "nombre": "Compresor", "codigo_jerarquico": "002A", "parent_id": 6},
    {"id": 8, "nombre": "Montacargas", "codigo_jerarquico": "005"},
]
PLANES = [
    {"id": 1, "maquina_id": 3, "nombre_plan": "Preventivo Mensual", "frecuencia_dias": 30, "tipo": "Mantenimiento",
     "horas_hombre": 8, "horas_parada": 3, "costo_estimado": 600000, "proxima_ejecucion": "2027-02-08"},
    {"id": 2, "maquina_id": 4, "nombre_plan": "Preventivo Anual", "frecuencia_dias": 365, "tipo": "Mantenimiento",
     "horas_hombre": 60, "horas_parada": 60, "costo_estimado": 42000000, "proxima_ejecucion": "2027-12-13"},
    {"id": 3, "maquina_id": 5, "nombre_plan": "Preventivo Semanal", "frecuencia_dias": 7, "tipo": "Mantenimiento",
     "horas_hombre": 0.5, "proxima_ejecucion": "2027-02-02"},
    {"id": 4, "maquina_id": 7, "nombre_plan": "Servicio trimestral", "frecuencia_dias": 90, "tipo": "Tercerizado",
     "horas_hombre": 2, "costo_estimado": 2500000, "proxima_ejecucion": "2027-02-05"},
    {"id": 5, "maquina_id": 7, "nombre_plan": "Compras (Anual)", "frecuencia_dias": 365, "tipo": "Compra",
     "costo_estimado": 3000000, "proxima_ejecucion": "2027-09-01"},
    {"id": 6, "maquina_id": 8, "nombre_plan": "Sin fecha", "frecuencia_dias": 30},
]


def _mapa(**kw):
    return MP.armar_mapa(PLANES, A.Arbol(MAQUINAS), [{"plan_id": 3, "fecha_realizada": "2027-02-03"}], 2027, **kw)


def test_sectores_y_maquinas_en_el_orden_del_arbol():
    mapa = _mapa()
    assert [s["sector"] for s in mapa] == ["COEX R9 › General", "COEX R9 › Planta baja", "Aire comprimido", "Montacargas"]
    pb = mapa[1]["maquinas"]
    assert [m["nombre"] for m in pb] == ["Extrusoras"]                       # el componente (reductor) va con su máquina
    assert [f["plan"] for f in pb[0]["planes"]] == ["Preventivo Mensual", "Preventivo Anual"]
    assert [f["plan"] for f in mapa[2]["maquinas"][0]["planes"]] == ["Servicio trimestral", "Compras (Anual)"]
    assert mapa[2]["maquinas"][0]["planes"][0]["ejecucion"] == "Tercero"
    assert mapa[3]["maquinas"][0]["planes"][0]["programadas"] == []          # sin fecha: no se inventa nada
    assert [s["sector"] for s in _mapa(incluir_compras=False)][2] == "Aire comprimido"


def test_fechas_semanas_totales_y_realizados():
    mapa = _mapa()
    mensual = mapa[1]["maquinas"][0]["planes"][0]
    assert mensual["programadas"][0] == date(2027, 2, 8) and mensual["veces"] == 11 and mensual["costo_anual"] == 6600000
    assert MP.celdas_mes(mensual, 1) == {} and MP.celdas_mes(mensual, 2) == {2: ("08", False)}
    semanal = mapa[0]["maquinas"][0]["planes"][0]
    assert MP.celdas_mes(semanal, 2)[1] == ("✓", True)                       # el 03/02 se hizo
    tot = MP.totales_por_mes(mapa)
    assert tot[1]["eventos"] == 0                                           # enero libre
    assert tot[12]["hp"] >= 60 and tot[12]["costo"] >= 42000000
    assert sum(r["eventos"] for r in MP.resumen_por_sector(mapa)) == sum(t["eventos"] for t in tot.values())
    assert MP.frecuencia(45)[0] == "Cada 45 días" and MP.frecuencia(365, "Compra")[1] == "C"
    vista = MP.tabla_vista(mapa)
    feb_semanal = next(v for v in vista if v["Plan"] == "Preventivo Semanal")["FEB"]
    assert feb_semanal == "4× (✓1)"                                         # 02, 09, 16, 23 (+ el 03 realizado)


def test_excel_y_pdf_del_plan_anual():
    openpyxl = pytest.importorskip("openpyxl")
    mapa = _mapa()
    wb = openpyxl.load_workbook(io.BytesIO(MP.excel_mapa(mapa, 2027, generado_por="Javier")))
    assert wb.sheetnames == ["Plan anual 2027", "Resumen por sector", "Datos"]
    ws = wb["Plan anual 2027"]
    assert ws.cell(1, 3).value == "PLAN ANUAL DE MANTENIMIENTO PREVENTIVO 2027"
    assert str(ws.page_setup.paperSize) == "8" and ws.page_setup.orientation == "landscape"
    textos = [str(c.value) for fila in ws.iter_rows() for c in fila if c.value]
    assert "SECTOR: COEX R9 › PLANTA BAJA" in textos and "FEBRERO" in textos and "PREVENTIVOS PROGRAMADOS" in textos
    assert wb["Datos"].tables                                               # tabla con nombre para Power BI
    pytest.importorskip("reportlab")
    assert MP.pdf_mapa(mapa, 2027).startswith(b"%PDF")


def test_pantalla_del_plan_anual():
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest

    def app():
        from views.calendario import render_calendario
        render_calendario(mostrar_titulo=False)

    at = AppTest.from_function(app, default_timeout=30)
    at.session_state["maquinas"] = MAQUINAS
    at.session_state["planes"] = PLANES
    at.session_state["plan_ejecuciones"] = []
    at.session_state["plan_actividades"] = []
    at.session_state["usuario_actual"] = {"nombre": "Javier", "rol": "admin"}
    at.run()
    assert not at.exception, at.exception
    at.number_input(key="plan_anual_anio").set_value(2027).run()
    assert not at.exception, at.exception
    assert any(m.label == "Preventivos en el año" and int(m.value) > 0 for m in at.metric)
    next(b for b in at.button if b.label.startswith("Preparar Excel")).click().run()
    assert not at.exception, at.exception
    assert at.session_state["plan_anual_archivos"][0] == 2027
