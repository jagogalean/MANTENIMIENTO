"""
TNP y Four Panel (Fase 4): lectura del export, mapeo al árbol, agregaciones del Four Panel, MTBF/MTTR, Excel/PDF y
pantallas con la base en memoria. El upsert, el mapeo y la OT desde una acción también se prueban en Postgres con
tests/sql/test_13_tnp.sql.
"""
import io
from datetime import date, datetime

import pytest

from database import tnp as T

ENCABEZADO = ["Código", "Máquina", "Hora Inicio", "Hora Fin", "Minutos", "Usuario", "Turno", "Grupo", "Código",
              "SubCódigo", "Motivo", "Observaciones"]
FILAS = [
    [10891947, "LB1", "14/12/2026 14:45", "14/12/2026 15:45", 60, "APERALTA", "C", "Mantenimiento", "Extrusor Principal A",
     "Motor", "Parada de Máquina", "MTO CAMBIA CARBONES DEL MOTOR DEL EXT PPAL"],
    [20000001, "LB3", datetime(2026, 11, 3, 8, 0), datetime(2026, 11, 3, 10, 30), None, "X", "A", "Comercialización",
     "Cambio de producto", None, "Parada", "cambio de bobina"],
    [20000002, "LB3", datetime(2026, 11, 5, 8, 0), None, 90, "X", "A", "Mantenimiento", "Bobinador", "Cuchilla", "Parada",
     "cambio cuchilla"],
    [20000003, "LB3", datetime(2026, 11, 20, 8, 0), None, 30, "X", "B", "Mantenimiento", "Bobinador", "Rodillo", "Parada",
     "rodillo trabado"],
    [20000004, "LB3", datetime(2026, 10, 2, 8, 0), None, 120, "X", "B", "Mantenimiento", "Bobinador", "Cuchilla", "Parada", ""],
    [20000005, "LB3", datetime(2025, 6, 2, 8, 0), None, 600, "X", "B", "Mantenimiento", "Bobinador", "Cuchilla", "Parada", ""],
]
MAQUINAS = [
    {"id": 1, "nombre": "LB1", "codigo_jerarquico": "010"},
    {"id": 2, "nombre": "Extrusor principal A", "codigo_jerarquico": "010A", "parent_id": 1},
    {"id": 3, "nombre": "Motor del extrusor", "codigo_jerarquico": "010A01", "parent_id": 2},
    {"id": 4, "nombre": "LB3", "codigo_jerarquico": "011"},
    {"id": 5, "nombre": "Bobinador", "codigo_jerarquico": "011A", "parent_id": 4},
]


def _excel(filas=FILAS, titulo=True):
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    if titulo:
        ws.append(["Registro de paradas - export"])
        ws.append([])
    ws.append(ENCABEZADO)
    for f in filas:
        ws.append(f)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _registros():
    filas, _ = T.leer_export(_excel())
    return filas


# ------------------------------------------------------------------
# Lectura del export
# ------------------------------------------------------------------
def test_lee_el_export_con_las_dos_columnas_codigo():
    filas, avisos = T.leer_export(_excel())
    assert avisos == []
    assert len(filas) == 6
    f = filas[0]
    assert f["codigo_evento"] == 10891947 and f["maquina"] == "LB1"
    assert f["codigo"] == "Extrusor Principal A" and f["subcodigo"] == "Motor"
    assert f["inicio"] == datetime(2026, 12, 14, 14, 45) and f["minutos"] == 60
    assert filas[1]["minutos"] == 150          # sin minutos: se calcula con inicio y fin


def test_csv_xls_viejo_filas_incompletas_y_repetidas():
    texto = ";".join(ENCABEZADO) + "\n" + "1;LB1;14/12/2026 14:45;;15;u;A;Mantenimiento;C;S;M;obs\n" \
        + ";LB1;14/12/2026 14:45;;15;u;A;Mantenimiento;C;S;M;obs\n" + "1;LB1;14/12/2026 15:00;;20;u;A;Mantenimiento;C;S;M;otra\n"
    filas, avisos = T.leer_export(texto.encode("cp1252"))
    assert len(filas) == 1 and filas[0]["minutos"] == 20
    assert any("repetido" in a for a in avisos) and any("falta" in a for a in avisos)
    with pytest.raises(ValueError, match="xls"):
        T.leer_export(b"\xd0\xcf\x11\xe0" + b"0" * 100)
    with pytest.raises(ValueError, match="columnas"):
        T.leer_export(_excel([[1, 2, 3]], titulo=False)[:0] or b"a;b\n1;2\n")


def test_para_rpc_y_resumen_de_carga():
    filas = _registros()
    js = T.para_rpc(filas)
    assert js[0]["inicio"] == "2026-12-14 14:45:00" and js[2]["fin"] is None
    res = T.resumen_carga(filas, {10891947})
    assert res["nuevos"] == 5 and res["ya_cargados"] == 1 and res["lineas"] == ["LB1", "LB3"]


# ------------------------------------------------------------------
# Mapeo de causas
# ------------------------------------------------------------------
def test_mapeo_mas_especifico_gana():
    mapeos = [{"maquina": "LB1", "codigo": None, "subcodigo": None, "activo_id": 1},
              {"maquina": "LB1", "codigo": "Extrusor Principal A", "subcodigo": None, "activo_id": 2},
              {"maquina": "lb1", "codigo": "extrusor principal a", "subcodigo": "MOTOR", "activo_id": 3}]
    assert T.resolver_activo(mapeos, "LB1", "Extrusor Principal A", "Motor") == 3
    assert T.resolver_activo(mapeos, "LB1", "Extrusor Principal A", "Tornillo") == 2
    assert T.resolver_activo(mapeos, "LB1", "Otra", None) == 1
    assert T.resolver_activo(mapeos, "LB9", "Otra", None) is None


def test_pares_sin_mapear_y_lineas_sin_raiz():
    regs = _registros()
    mapeos = [{"maquina": "LB3", "codigo": None, "subcodigo": None, "activo_id": 4},
              {"maquina": "LB3", "codigo": "Bobinador", "subcodigo": None, "activo_id": 5}]
    pares = T.pares_sin_mapear(regs, mapeos)
    assert [(p["maquina"], p["codigo"]) for p in pares] == [("LB3", "Cambio de producto"), ("LB1", "Extrusor Principal A")]
    assert T.maquinas_sin_raiz(regs, mapeos) == ["LB1"]


# ------------------------------------------------------------------
# Four Panel
# ------------------------------------------------------------------
def test_four_panel_mensual_top_causas_y_acciones():
    regs = _registros()
    objetivos = [{"linea": "LB3", "anio": 2026, "mes": 11, "horas": 3}, {"linea": "LB3", "anio": 2026, "mes": 10, "horas": 3}]
    acciones = [{"id": 1, "linea": "LB3", "anio": 2026, "mes": 11, "codigo": "bobinador", "issue": "Cuchilla",
                 "estado": "Pendiente"}]
    fp = T.four_panel(regs, "LB3", 2026, 11, objetivos, [{"linea": "LB3", "anio": 2024, "horas": 50}], acciones)
    assert fp["horas_mes"] == 4.5                      # 2,5 + 1,5 + 0,5
    assert fp["mensual"][10]["objetivo"] == 3 and fp["mensual"][10]["diferencia"] == 1.5
    assert fp["horas_acumuladas"] == 6.5 and fp["objetivo_acumulado"] == 6
    assert [t["codigo"] for t in fp["top"]] == ["Cambio de producto", "Bobinador"]
    bob = fp["top"][1]
    assert bob["con_accion"] and bob["subcodigos"] == {"Cuchilla": 1.5, "Rodillo": 0.5}
    assert fp["causas"][0] == {"codigo": "Bobinador", "horas": 4.0, "por_mes": [0] * 9 + [2.0, 2.0, 0]}
    assert fp["anteriores"] == [{"anio": 2024, "horas": 50, "origen": "cargado a mano"},
                                {"anio": 2025, "horas": 10.0, "origen": "registro"}]
    # solo grupo Mantenimiento
    fp_mto = T.four_panel(regs, "LB3", 2026, 11, objetivos, solo_mantenimiento=True)
    assert fp_mto["horas_mes"] == 2.0 and [t["codigo"] for t in fp_mto["top"]] == ["Bobinador"]


def test_mtbf_mttr_suma_al_componente_y_a_la_maquina():
    regs = _registros()
    for r in regs:
        r["activo_id"] = 3 if r["maquina"] == "LB1" else (5 if r["codigo"] == "Bobinador" else 4)
    filas = {f["activo_id"]: f for f in T.mtbf_mttr(regs, MAQUINAS, date(2026, 10, 1), date(2026, 12, 31))}
    assert filas[5]["eventos"] == 3 and filas[5]["horas_paro"] == 4.0
    assert filas[4]["eventos"] == 3                   # la comercial no cuenta
    assert filas[5]["mttr_h"] == round(4 / 3, 2)
    horas = (datetime(2026, 12, 31, 23, 59, 59, 999999) - datetime(2026, 10, 1)).total_seconds() / 3600
    assert filas[5]["mtbf_h"] == round((horas - 4) / 3, 1)
    assert filas[1]["eventos"] == 1 and filas[3]["mttr_h"] == 1.0


def test_excel_y_pdf_del_four_panel():
    import openpyxl
    regs = _registros()
    acciones = [{"id": 1, "linea": "LB3", "anio": 2026, "mes": 11, "codigo": "Bobinador", "issue": "Cuchilla gastada",
                 "accion": "Cambiar proveedor", "responsable": "Javier", "fecha_compromiso": "2026-12-20",
                 "estado": "En proceso", "ot_codigo": "OT-2026-0001"}]
    fp = T.four_panel(regs, "LB3", 2026, 11, [{"linea": "LB3", "anio": 2026, "mes": 11, "horas": 3}], None, acciones)
    wb = openpyxl.load_workbook(io.BytesIO(T.excel_four_panel(fp, T.filtrar(regs, "LB3", 2026), MAQUINAS)))
    assert wb.sheetnames == ["Four Panel", "TNP mensual", "Top 10", "Causas del año", "Plan de acción", "Datos"]
    assert len(wb["Four Panel"]._charts) == 3
    assert "LB3" in wb["Four Panel"]["C1"].value and "NOVIEMBRE 2026" in wb["Four Panel"]["C1"].value
    mensual = list(wb["TNP mensual"].iter_rows(values_only=True))
    assert mensual[11] == ("LB3", 2026, 11, 4.5, 3, 1.5)
    datos = list(wb["Datos"].iter_rows(values_only=True))
    assert datos[0][:3] == ("codigo_evento", "maquina", "inicio") and len(datos) == 5
    assert wb["Plan de acción"]["K2"].value == "En proceso"
    pdf = T.pdf_four_panel(fp)
    assert pdf[:4] == b"%PDF"


def test_no_se_carga_desde_la_vista_publica():
    import pathlib
    raiz = pathlib.Path(__file__).resolve().parents[1]
    for archivo in ("views/vista_publica.py", "database/conection_publica.py"):
        texto = (raiz / archivo).read_text(encoding="utf-8")
        assert "registro_paradas" not in texto and "tnp" not in texto.lower()


# ------------------------------------------------------------------
# Pantallas (base en memoria)
# ------------------------------------------------------------------
st = pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

from tests.test_pantallas import ADMIN, DB, _base, _sesion  # noqa: E402

GERENTE = {"id": "u9", "nombre": "Gerencia", "rol": "gerente"}


@pytest.fixture(autouse=True)
def _limpio():
    st.cache_data.clear()
    yield
    st.cache_data.clear()
    DB.tablas.clear()


def _planta(cargar=True):
    _base()
    DB.tablas["maquinas"].clear()
    for m in MAQUINAS:
        DB.nueva_fila("maquinas", dict(m, activo=True))
    if cargar:
        from tests.fake_supabase import _tnp_guardar_mapeo, _tnp_importar
        _tnp_guardar_mapeo(DB, "LB1", None, None, 1)
        _tnp_guardar_mapeo(DB, "LB3", None, None, 4)
        _tnp_importar(DB, T.para_rpc(_registros()), "export.xlsx", "Javier")


def test_importar_dos_veces_no_duplica_y_mapear_reubica():
    _planta(cargar=False)
    from database import tnp_db
    filas = T.para_rpc(_registros())
    assert tnp_db.importar(filas, "a.xlsx", "Javier") == {"nuevos": 6, "actualizados": 0, "total": 6}
    assert tnp_db.importar(filas, "a.xlsx", "Javier") == {"nuevos": 0, "actualizados": 6, "total": 6}
    assert len(DB.tablas["registro_paradas"]) == 6
    # sin mapeo: sin nodo; la línea a la raíz; el par exacto al motor
    assert all(r["activo_id"] is None for r in DB.tablas["registro_paradas"])
    tnp_db.guardar_mapeo("LB1", None, None, 1)
    r = tnp_db.guardar_mapeo("LB1", "Extrusor Principal A", "Motor", 3, "Javier")
    assert r == {"reubicados": 1}
    evento = next(x for x in DB.tablas["registro_paradas"] if x["codigo_evento"] == 10891947)
    assert evento["activo_id"] == 3
    # quitar el mapeo: vuelve a la raíz
    tnp_db.guardar_mapeo("LB1", "Extrusor Principal A", "Motor", None)
    assert evento["activo_id"] == 1


def test_desde_una_accion_se_crea_una_ot_vinculada():
    _planta()
    from database import tnp_db
    a = tnp_db.guardar_accion({"linea": "LB3", "anio": 2026, "mes": 11, "codigo": "Bobinador", "issue": "Cuchilla",
                               "accion": "Cambiar proveedor", "estado": "Pendiente", "activo_id": 5}, usuario="Javier")
    r = tnp_db.accion_crear_ot(a["id"], "Javier")
    ot = next(o for o in DB.tablas["ots"] if o["id"] == r["ot_id"])
    assert ot["maquina_id"] == 5 and ot["origen"] == "tnp" and ot["descripcion"].startswith("[TNP LB3 11/2026] Cuchilla")
    accion = next(x for x in DB.tablas["acciones_tnp"] if x["id"] == a["id"])
    assert accion["ot_id"] == ot["id"] and accion["estado"] == "En proceso"
    with pytest.raises(tnp_db.ErrorTNP):
        tnp_db.accion_crear_ot(a["id"], "Javier")
    with pytest.raises(tnp_db.ErrorTNP, match="Falta el issue"):
        tnp_db.guardar_accion({"linea": "LB3", "anio": 2026, "mes": 11, "issue": " "})


def test_pantalla_four_panel_coordinador():
    _planta()
    from database import tnp_db
    tnp_db.guardar_objetivo("LB3", 2026, 11, 3)
    tnp_db.guardar_accion({"linea": "LB3", "anio": 2026, "mes": 11, "codigo": "Bobinador", "issue": "Cuchilla gastada",
                           "estado": "Pendiente"})

    def app(usuario):
        from views.tnp import render_tnp
        render_tnp(usuario)
    at = _sesion(AppTest.from_function(app, args=(ADMIN,), default_timeout=60))
    at.run()
    assert not at.exception, at.exception
    assert [t.label for t in at.tabs] == ["Four Panel", "Cargar registro", "Mapeo de causas", "Objetivos", "MTBF / MTTR"]
    at.selectbox(key="fp_linea").set_value("LB3")
    at.selectbox(key="fp_anio").set_value(2026)
    at.selectbox(key="fp_mes").set_value(11)
    at.run()
    assert not at.exception, at.exception
    valores = {m.label: m.value for m in at.metric}
    assert valores["TNP noviembre"] == "4.5 h" and valores["Objetivo del mes"] == "3.0 h"
    assert any(b.label == "Nueva acción" for b in at.button)
    # pares sin mapear en la pestaña de mapeo
    assert any("Cambio de producto" in str(o) for s in at.selectbox if s.key == "tnp_par" for o in s.options)


def test_pantalla_gerencia_solo_mira():
    _planta()

    def app(usuario):
        from views.tnp import render_tnp
        render_tnp(usuario)
    at = _sesion(AppTest.from_function(app, args=(GERENTE,), default_timeout=60), GERENTE)
    at.run()
    assert not at.exception, at.exception
    assert [t.label for t in at.tabs] == ["Four Panel", "MTBF / MTTR"]
    assert not any(b.label in ("Nueva acción", "Crear OT") for b in at.button)


def test_historial_del_nodo_incluye_las_paradas_de_mantenimiento():
    _planta()
    from database import tnp_db
    tnp_db.guardar_mapeo("LB1", "Extrusor Principal A", "Motor", 3)

    def app():
        import streamlit as st_

        from database import arbol as A
        from views.arbol import _historial
        arbol = A.Arbol(st_.session_state["maquinas"])
        _historial(arbol, A.subarbol_ids(st_.session_state["maquinas"], 3))
    at = _sesion(AppTest.from_function(app, default_timeout=60))
    at.run()
    assert not at.exception, at.exception
    tabla = at.dataframe[0].value
    assert "Parada LB1 #10891947" in list(tabla["Qué"])
    assert "CARBONES" in tabla.iloc[0]["Detalle"]


def test_app_completa_tiene_tnp_en_el_menu():
    _planta()
    from tests.test_pantallas import SECRETS
    at = AppTest.from_file("../app.py", default_timeout=60)
    for k, v in SECRETS.items():
        at.secrets[k] = v
    at.session_state["usuario_actual"] = ADMIN
    at.run()
    assert not at.exception, at.exception
