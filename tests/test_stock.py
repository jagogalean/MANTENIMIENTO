"""
Stock vinculado al árbol (Fase 1B): reglas, y pantallas con la base en memoria.
Las reglas de la base (bloqueos, reservas, permisos) se prueban en Postgres con tests/sql/test_09_stock.sql.
"""
from datetime import date

import pytest

from database import arbol as A
from database import stock as K


def _rep(i, nombre, fisico=0, reservado=0, minimo=0, **extra):
    return {"id": i, "nombre": nombre, "codigo_interno": f"REP-{i:04d}", "stock_actual": fisico, "stock_reservado": reservado,
            "stock_minimo": minimo, "costo_unitario": 1000, **extra}


MAQUINAS = [
    {"id": 1, "nombre": "COEX R9", "codigo": "R9", "codigo_jerarquico": "001", "criticidad": "A"},
    {"id": 2, "nombre": "Extrusoras", "codigo": "R9-EXT", "codigo_jerarquico": "001A", "parent_id": 1},
    {"id": 3, "nombre": "Motor", "codigo": "001A01", "codigo_jerarquico": "001A01", "parent_id": 2},
    {"id": 4, "nombre": "Compresor", "codigo": "PER", "codigo_jerarquico": "002", "criticidad": "C"},
]


# ------------------------------------------------------------------
# Reglas
# ------------------------------------------------------------------
def test_disponible_y_estado_usan_lo_reservado():
    r = _rep(1, "Rodamiento", fisico=5, reservado=4, minimo=2)
    assert (K.fisico(r), K.reservado(r), K.disponible(r)) == (5, 4, 1)
    assert K.bajo_minimo(r) and K.estado(r) == "Bajo mínimo"
    assert K.estado(_rep(2, "X", fisico=3, reservado=3)) == "Todo reservado"
    assert K.estado(_rep(3, "X")) == "Sin stock"
    assert not K.bajo_minimo(_rep(4, "Ferretería", fisico=0, minimo=0))          # sin mínimo no avisa
    assert K.bajo_minimo(_rep(5, "Crítico", fisico=0, critico=True))              # crítico sí
    assert K.cantidad_a_pedir(_rep(6, "X", fisico=1, minimo=4)) == 4


def test_consumo_y_minimo_sugerido():
    movs = [{"repuesto_id": 1, "tipo": "Salida", "cantidad": 30, "fecha": "2026-06-01T10:00:00+00:00"},
            {"repuesto_id": 1, "tipo": "Devolución", "cantidad": 5, "fecha": "2026-06-02T10:00:00+00:00"},
            {"repuesto_id": 1, "tipo": "Salida", "cantidad": 99, "fecha": "2024-01-01T10:00:00+00:00"},   # fuera del año
            {"repuesto_id": 1, "tipo": "Entrada", "cantidad": 50, "fecha": "2026-06-03T10:00:00+00:00"}]
    consumo = K.consumo_por_repuesto(movs, date(2026, 12, 16))
    assert consumo == {1: 25}
    assert K.minimo_sugerido(25, 365, 30) == 4          # 25/365 × 30 × 1,5 = 3,08 → 4
    assert K.minimo_sugerido(25, 365, None) is None and K.minimo_sugerido(0, 365, 30) is None


def test_parecidos_encuentra_el_duplicado():
    repuestos = [_rep(1, "Rodamiento 6205 2RS"), _rep(2, "Correa A42"), _rep(3, "Rodamiento 6310")]
    encontrados = K.parecidos("rodamiento 6205", repuestos)
    assert encontrados[0][0]["id"] == 1
    assert all(r["id"] != 2 for r, _ in encontrados)
    assert K.parecidos("ab", repuestos) == []


def test_sugeridos_del_equipo_y_sus_componentes_y_criticos():
    arbol = A.Arbol(MAQUINAS)
    instalados = [{"activo_id": 3, "repuesto_id": 10}, {"activo_id": 2, "repuesto_id": 11}, {"activo_id": 4, "repuesto_id": 12}]
    assert set(K.sugeridos_para(arbol, 2, instalados)) == {10, 11}
    assert K.sugeridos_para(arbol, 3, instalados) == [10]
    repuestos = [_rep(12, "Filtro"), _rep(10, "Rodamiento"), _rep(11, "Acople", fisico=2)]
    assert [r["id"] for r in K.ordenar_con_sugeridos(repuestos, [10])] == [10, 11, 12]
    criticos = K.criticos_sugeridos(repuestos, instalados, arbol)      # el motor está en la R9 (criticidad A) y no hay
    assert [(r["id"], nodos) for r, nodos in criticos] == [(10, [3])]


def test_costo_de_repuestos_suma_al_componente_y_a_la_maquina():
    consumos = [{"ot_id": 1, "repuesto_id": 10, "cantidad_usada": 2, "costo_unitario": 5000, "activo_id": 3},
                {"ot_id": 1, "repuesto_id": 10, "cantidad_usada": -1, "costo_unitario": 5000, "activo_id": 3},
                {"ot_id": 2, "repuesto_id": 11, "cantidad_usada": 1, "activo_id": None}]
    ots = [{"id": 1, "maquina_id": 3}, {"id": 2, "maquina_id": 4}]
    arbol = A.Arbol(MAQUINAS)
    assert K.costo_repuestos_de(consumos, ots, arbol.descendientes(3)) == 5000
    assert K.costo_repuestos_de(consumos, ots, arbol.descendientes(1)) == 5000          # la máquina raíz también
    assert K.costo_repuestos_de(consumos, ots, [4], [{"id": 11, "costo_unitario": 700}]) == 700


def test_carga_masiva_de_repuestos_por_nodo():
    pytest.importorskip("openpyxl")
    filas = A.leer_plantilla(K.plantilla_activo_repuestos())
    assert filas and set(K.COLUMNAS_ACTIVO_REPUESTOS) <= set(filas[0])
    repuestos = [_rep(123, "Rodamiento 6205 2RS")]
    r = K.validar_activo_repuestos([
        {"codigo_nodo": "001A01", "codigo_repuesto": "REP-0123", "cantidad": 2},
        {"codigo_nodo": "001A01", "codigo_repuesto": "rep-0123", "cantidad": 1},       # repetida
        {"codigo_nodo": "999", "codigo_repuesto": "REP-0123", "cantidad": 1},
        {"codigo_nodo": "001A", "codigo_repuesto": "NOEXISTE", "cantidad": "x"},
    ], MAQUINAS, repuestos)
    assert r[0]["errores"] == [] and r[0]["activo_id"] == 3 and r[0]["cantidad"] == 2
    assert "repetida" in r[1]["errores"][0]
    assert "No existe el nodo «999»" in r[2]["errores"][0]
    assert len(r[3]["errores"]) == 2


def test_excel_de_movimientos_y_pdf_de_etiquetas():
    pytest.importorskip("openpyxl")
    arbol = A.Arbol(MAQUINAS)
    filas = K.filas_movimientos([{"repuesto_id": 1, "tipo": "Salida", "cantidad": 2, "fecha": "2026-12-16T12:00:00+00:00",
                                  "activo_id": 3, "ot_id": 5}], [_rep(1, "Rodamiento")], [{"id": 5, "codigo": "OT-1"}], arbol)
    assert filas[0]["Equipo"].startswith("001A01") and filas[0]["OT"] == "OT-1"
    assert K.excel_movimientos(filas, "Javier")[:2] == b"PK"
    pytest.importorskip("reportlab")
    from views.repuestos import pdf_etiquetas
    assert pdf_etiquetas([_rep(i, f"Repuesto {i}", ubicacion="Estante 1") for i in range(1, 30)],
                         "https://app.example")[:4] == b"%PDF"


# ------------------------------------------------------------------
# Pantallas (base en memoria)
# ------------------------------------------------------------------
st = pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

from tests.test_pantallas import ADMIN, DB, _base, _sesion  # noqa: E402


@pytest.fixture(autouse=True)
def _limpio():
    st.cache_data.clear()
    yield
    st.cache_data.clear()
    DB.tablas.clear()


def _con_stock():
    """Máquina 1 como raíz 001 con un componente, un repuesto con 10 y una OT sobre el componente."""
    _base()
    DB.tablas["maquinas"][0].update({"codigo_jerarquico": "001", "nivel": 1, "tipo_nodo": "Maquina", "activo": True})
    from database import arbol_db as D
    comp = D.crear_nodo(1, "Reductor")["id"]
    DB.nueva_fila("repuestos", {"id": 50, "nombre": "Rodamiento 6205 2RS", "codigo_interno": "REP-0123", "stock_actual": 10,
                                "stock_reservado": 0, "stock_minimo": 2, "costo_unitario": 50000, "ubicacion": "Estante 1"})
    DB.nueva_fila("activo_repuestos", {"activo_id": comp, "repuesto_id": 50, "cantidad_instalada": 2})
    from database import ots_servicio as S
    import streamlit as st_mod
    st_mod.session_state.clear()
    st_mod.session_state["ots"] = []
    codigo, _ = S.crear_ot({"maquina_id": comp, "tipo_mantenimiento": "Correctivo", "descripcion": "Ruido en el reductor"})
    ot = next(o for o in DB.tablas["ots"] if o["codigo"] == codigo)
    return comp, ot


def _rep50():
    return next(r for r in DB.tablas["repuestos"] if r["id"] == 50)


def _pantalla(funcion, *args, extra=None):
    at = _sesion(AppTest.from_function(funcion, args=args, default_timeout=30))
    from database import conection as C
    at.session_state["repuestos"] = C.get_repuestos()
    at.session_state["ot_repuestos"] = C.get_ot_repuestos()
    for k, v in (extra or {}).items():
        at.session_state[k] = v
    return at.run()


def _app_repuestos(modo):
    from views.repuestos import render_repuestos
    render_repuestos(modo_consulta=modo)


def _app_expediente(usuario, ot_id):
    from views.ot_expediente import render_expediente
    from database.conection import get_ots
    render_expediente(next(o for o in get_ots() if o["id"] == ot_id), usuario)


def _app_arbol(usuario):
    from views.arbol import render_arbol
    render_arbol(usuario)


def test_ficha_del_repuesto_entrada_y_donde_se_usa():
    comp, _ = _con_stock()
    at = _pantalla(_app_repuestos, False, extra={"rep_sel_id": 50})
    assert not at.exception, at.exception
    assert [t.label for t in at.tabs] == ["Movimiento", "Historial", "Dónde se usa", "Datos", "QR"]
    assert [m.value for m in at.metric][:3] == ["10", "0", "10"]
    assert any("001A · Extrusora COEX › Reductor" in str(df.value.to_dict()) for df in at.dataframe)       # dónde se usa
    next(n for n in at.number_input if n.label == "Cantidad").set_value(5)
    next(b for b in at.button if b.label == "Registrar entrada").click()
    at.run()
    assert not at.exception, at.exception
    assert _rep50()["stock_actual"] == 15
    assert DB.tablas["movimientos_stock"][-1]["tipo"] == "Entrada" and DB.tablas["movimientos_stock"][-1]["usuario"] == "Coordinador"


def test_salida_desde_la_ot_descuenta_y_el_costo_va_al_componente_y_a_la_maquina():
    comp, ot = _con_stock()
    at = _pantalla(_app_expediente, ADMIN, ot["id"])
    assert not at.exception, at.exception
    caja = next(s for s in at.selectbox if s.label == "Repuesto del almacén")
    assert caja.options[0].startswith("★ REP-0123")                      # sugerido: está instalado en el equipo de la OT
    caja.set_value(50)
    next(n for n in at.number_input if n.label == "Cantidad").set_value(3)
    at.run()
    next(b for b in at.button if b.label == "Descontar del stock").click()
    at.run()
    assert not at.exception, at.exception
    assert _rep50()["stock_actual"] == 7
    consumo = DB.tablas["ot_repuestos"][0]
    assert consumo["activo_id"] == comp and consumo["costo_unitario"] == 50000
    # la ficha de la máquina raíz muestra el gasto de su componente
    at = _pantalla(_app_arbol, ADMIN, extra={"arbol_sel_id": 1})
    assert not at.exception, at.exception
    assert any(m.label.startswith("Gasto en repuestos") and "150.000" in m.value for m in at.metric)


def test_reserva_baja_el_disponible_pero_no_el_fisico():
    from database import stock_db as SD
    _, ot = _con_stock()
    SD.movimiento(50, "Reserva", 8, "Javier", ot_id=ot["id"])
    assert (_rep50()["stock_actual"], _rep50()["stock_reservado"]) == (10, 8)
    with pytest.raises(SD.ErrorStock, match="No alcanza"):
        SD.movimiento(50, "Salida", 5, "Javier", destino="Uso general de planta")
    SD.movimiento(50, "Salida", 8, "Javier", ot_id=ot["id"])           # la OT usa lo suyo
    assert (_rep50()["stock_actual"], _rep50()["stock_reservado"]) == (2, 0)
    with pytest.raises(SD.ErrorStock):
        SD.movimiento(50, "Salida", 1, "Javier")                       # sin OT ni destino


def test_aviso_de_duplicado_al_crear():
    from database import stock_db as SD
    _con_stock()
    encontrados = SD.parecidos("rodamiento 6205", list(DB.tablas["repuestos"]))
    assert encontrados and encontrados[0][0]["codigo_interno"] == "REP-0123"


def test_qr_de_la_etiqueta_abre_la_ficha_para_el_tecnico():
    _con_stock()
    at = _pantalla(_app_repuestos, True, extra={"qr_repuesto_id": 50})
    assert not at.exception, at.exception
    assert any(b.label == "← Buscar otro" for b in at.button)
    assert [m.value for m in at.metric][:3] == ["10", "0", "10"]
    assert not any(b.label.startswith("Registrar") for b in at.button)        # el técnico solo consulta


def test_pedir_compra_crea_la_solicitud_precargada():
    from database import stock_db as SD
    _con_stock()
    r = dict(_rep50(), stock_actual=1)
    SD.crear_solicitud_compra(r, K.cantidad_a_pedir(r), "Javier")
    sc = DB.tablas["solicitudes_compra"][0]
    assert sc["repuesto_id"] == 50 and sc["cantidad"] == 2 and sc["estado"] == "Pendiente" and "Reposición" in sc["justificacion"]


def test_ficha_del_nodo_muestra_sus_repuestos():
    comp, _ = _con_stock()
    at = _pantalla(_app_arbol, ADMIN, extra={"arbol_sel_id": comp})
    assert not at.exception, at.exception
    assert "Repuestos" in [t.label for t in at.tabs]
    assert any("Rodamiento 6205 2RS" in str(df.value.to_dict()) for df in at.dataframe)
