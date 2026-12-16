"""
Árbol de activos (Fase 1): reglas de códigos, carga por Excel y pantallas.

Las reglas de la base (bloqueos, historial, permisos) se prueban en Postgres con tests/sql/test_08_arbol.sql;
acá se prueba la lógica de Python y las pantallas con la base en memoria (las RPC están imitadas en fake_supabase).
"""
import pytest

from database import arbol as A


# ------------------------------------------------------------------
# Lógica pura
# ------------------------------------------------------------------
def _maq(i, nombre, codigo=None, padre=None, activo=True):
    return {"id": i, "nombre": nombre, "codigo": codigo or f"M{i}", "codigo_jerarquico": codigo, "parent_id": padre,
            "activo": activo}


ARBOL = [
    _maq(1, "COEX R9", "001"),
    _maq(2, "Extrusoras", "001A", 1),
    _maq(3, "Reductor", "001A01", 2),
    _maq(4, "Rodamiento", "001A01a", 3),
    _maq(5, "Bobinadora", "001B", 1),
    _maq(6, "Compresor", "002"),
    _maq(7, "Viejo", "001C", 1, activo=False),
]


@pytest.mark.parametrize("nivel,n,esperado", [(1, 1, "001"), (1, 12, "012"), (2, 1, "A"), (2, 26, "Z"), (3, 1, "01"),
                                              (4, 2, "b"), (5, 99, "99"), (6, 3, "c")])
def test_segmentos_por_nivel(nivel, n, esperado):
    assert A.segmento(nivel, n) == esperado


def test_siguiente_codigo_usa_el_primer_hueco():
    assert A.siguiente_codigo("001", 2, {"001A", "001C"}) == "001B"
    assert A.siguiente_codigo("001A", 3, {"001A01"}) == "001A02"
    assert A.siguiente_codigo("", 1, {"001", "002"}) == "003"
    assert A.siguiente_codigo("001", 2, {f"001{chr(64 + n)}" for n in range(1, 27)}) is None


def test_codigo_valido_respeta_el_formato_del_nivel():
    assert A.codigo_valido("001A01", "001A", 3)
    assert not A.codigo_valido("001A1", "001A", 3)
    assert not A.codigo_valido("001B01", "001A", 3)
    assert not A.codigo_valido("00101", "001", 2)


def test_rutas_etiquetas_y_busqueda_sin_tildes():
    arbol = A.Arbol(ARBOL)
    assert arbol.etiqueta(4) == "001A01a · COEX R9 › Extrusoras › Reductor › Rodamiento"
    assert arbol.raiz(4) == 1 and arbol.nivel(4) == 4
    assert set(arbol.descendientes(2)) == {2, 3, 4}
    assert arbol.buscar("extrusoras rodamiento") == [4]
    assert 7 not in arbol.opciones(solo_activos=True)
    assert arbol.opciones(solo_activos=True)[:4] == [1, 2, 3, 4]


def test_validar_arbol_asigna_codigos_y_detecta_errores():
    filas = [
        {"codigo_padre": "001A", "nombre": "Motor principal"},
        {"codigo_padre": "001A02", "nombre": "Ventilador"},           # padre creado en la fila anterior
        {"codigo_padre": "", "nombre": "Generador"},
        {"codigo_padre": "999", "nombre": "Huérfano"},
        {"codigo_padre": "001", "nombre": "Mal codificado", "codigo": "00101"},
        {"codigo_padre": "001C", "nombre": "Bajo un nodo de baja"},
        {"codigo_padre": "001", "nombre": ""},
    ]
    r = A.validar_arbol(filas, ARBOL)
    assert [x["codigo"] for x in r[:3]] == ["001A02", "001A02a", "003"]
    assert all(not x["errores"] for x in r[:3])
    assert "No existe el padre «999»" in r[3]["errores"][0]
    assert "no respeta la regla" in r[4]["errores"][0]
    assert "dado de baja" in r[5]["errores"][0]
    assert "Falta el nombre." in r[6]["errores"]


def test_tareas_se_agrupan_por_maquina_y_frecuencia():
    filas = [
        {"codigo_nodo": "001A01", "tipo_tarea": "Lubricación", "descripcion": "Engrasar", "frecuencia_dias": 30,
         "lubricante": "Grasa EP2", "cantidad": "20 g"},
        {"codigo_nodo": "001B", "tipo_tarea": "Inspección", "descripcion": "Ver correas", "frecuencia_dias": 30},
        {"codigo_nodo": "002", "tipo_tarea": "Inspección", "descripcion": "Purgar", "frecuencia_dias": 7},
        {"codigo_nodo": "XYZ", "tipo_tarea": "Inspección", "descripcion": "Nada", "frecuencia_dias": 7},
        {"codigo_nodo": "001A", "tipo_tarea": "Inventada", "descripcion": "Algo", "frecuencia_dias": 0},
    ]
    tareas = A.validar_tareas(filas, ARBOL)
    assert [bool(t["errores"]) for t in tareas] == [False, False, False, True, True]
    grupos = A.agrupar_tareas(tareas, [{"id": 50, "maquina_id": 6, "nombre_plan": A.nombre_plan(7)}])
    por_clave = {(g["maquina_id"], g["frecuencia_dias"]): g for g in grupos}
    assert len(por_clave[(1, 30)]["tareas"]) == 2 and por_clave[(1, 30)]["plan_id"] is None
    assert por_clave[(6, 7)]["plan_id"] == 50          # se suma al plan que ya existe
    fila = A.fila_actividad(tareas[0], 99)
    assert fila["plan_id"] == 99 and fila["activo_id"] == 3 and fila["lubricante"] == "Grasa EP2"


def test_plantillas_de_excel_se_leen_de_vuelta():
    pytest.importorskip("openpyxl")
    arbol = A.leer_plantilla(A.plantilla_arbol())
    assert arbol and set(A.COLUMNAS_ARBOL) <= set(arbol[0]) and arbol[0]["nombre"]
    tareas = A.leer_plantilla(A.plantilla_tareas())
    assert tareas and set(A.COLUMNAS_TAREAS) <= set(tareas[0]) and tareas[0]["frecuencia_dias"] == 30


def test_codigos_de_respuesta():
    assert A.es_negativo(-12) and not A.es_negativo(9) and not A.es_negativo(None)
    assert A.texto_codigo(-12, "Desgaste") == "−12 · Desgaste"
    assert len(A.CODIGOS_RESPUESTA) == 12


# ------------------------------------------------------------------
# Pantallas (base en memoria)
# ------------------------------------------------------------------
st = pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

from tests.test_pantallas import ADMIN, DB, GERENTE, _base, _sesion  # noqa: E402


@pytest.fixture(autouse=True)
def _cache_limpia():
    """Las pantallas cachean OTs y máquinas: se limpia para no contaminar las otras pruebas."""
    st.cache_data.clear()
    yield
    st.cache_data.clear()
    DB.tablas.clear()


def _con_arbol():
    """La base de prueba con la máquina 1 como raíz 001 y dos niveles debajo (creados por la RPC imitada)."""
    _base()
    DB.tablas["maquinas"][0].update({"codigo_jerarquico": "001", "nivel": 1, "tipo_nodo": "Maquina", "activo": True,
                                     "parent_id": None})
    from database import arbol_db as D
    conj = D.crear_nodo(1, "Extrusoras")
    sub = D.crear_nodo(conj["id"], "Reductor")
    return conj, sub


def _pantalla_arbol(usuario=ADMIN):
    def app(usuario):
        from views.arbol import render_arbol
        render_arbol(usuario)
    return _sesion(AppTest.from_function(app, args=(usuario,), default_timeout=30), usuario)


def test_rpc_imitada_genera_codigos_y_mueve_con_historial():
    conj, sub = _con_arbol()
    assert (conj["codigo_jerarquico"], sub["codigo_jerarquico"]) == ("001A", "001A01")
    from database import arbol_db as D
    otra = D.crear_nodo(None, "Compresor")
    assert otra["codigo_jerarquico"] == "002"
    r = D.mover_nodo(conj["id"], otra["id"])
    assert r["codigo_jerarquico"] == "002A"
    assert next(m for m in DB.tablas["maquinas"] if m["id"] == sub["id"])["codigo_jerarquico"] == "002A01"
    assert {h["codigo_anterior"] for h in DB.tablas["historial_codigos_activos"]} == {"001A", "001A01"}
    with pytest.raises(D.ErrorArbol):
        D.mover_nodo(otra["id"], sub["id"])                 # debajo de sí mismo


def test_pantalla_del_arbol_para_el_coordinador():
    _con_arbol()
    at = _pantalla_arbol().run()
    assert not at.exception, at.exception
    assert [t.label for t in at.tabs] == ["Árbol", "Carga masiva", "Códigos de respuesta"]
    assert any(b.label == "+ Máquina" for b in at.button)
    assert not at.warning                                    # el SQL "está aplicado" (hay codigo_jerarquico)


def test_ficha_del_nodo_con_historial_de_ots_del_subarbol():
    conj, sub = _con_arbol()
    from database import ots_servicio as S
    import streamlit as st_mod
    st_mod.session_state.clear()
    st_mod.session_state["ots"] = []
    S.crear_ot({"maquina_id": sub["id"], "tipo_mantenimiento": "Correctivo", "descripcion": "Pierde aceite el reductor"})
    at = _pantalla_arbol()
    at.session_state["arbol_sel_id"] = conj["id"]
    at.run()
    assert not at.exception, at.exception
    assert at.subheader[0].value == "001A · Extrusoras"
    assert [t.label for t in at.tabs][:2] == ["Componentes (1)", "Historial"]
    assert {"+ Agregar componente", "Editar", "Mover"} <= {b.label for b in at.button}
    assert any("Pierde aceite" in str(df.value.to_dict()) for df in at.dataframe)


def test_gerencia_ve_el_arbol_sin_modificarlo():
    conj, _ = _con_arbol()
    at = _pantalla_arbol(GERENTE)
    at.session_state["arbol_sel_id"] = conj["id"]
    at.run()
    assert not at.exception, at.exception
    assert not {"+ Agregar componente", "Editar", "Mover", "Dar de baja", "+ Máquina"} & {b.label for b in at.button}


def test_lista_de_maquinas_muestra_solo_raices_y_suma_las_ots_de_componentes():
    conj, sub = _con_arbol()
    from database import ots_servicio as S
    import streamlit as st_mod
    st_mod.session_state.clear()
    st_mod.session_state["ots"] = []
    S.crear_ot({"maquina_id": sub["id"], "tipo_mantenimiento": "Correctivo", "descripcion": "Ruido"})

    def app():
        from views.maquinas import render_maquinas
        render_maquinas()
    at = _sesion(AppTest.from_function(app, default_timeout=30)).run()
    assert not at.exception, at.exception
    df = at.dataframe[0].value
    assert list(df["Máquina"]) == ["Extrusora COEX"]
    assert int(df["OTs abiertas"].iloc[0]) == 1 and int(df["Componentes"].iloc[0]) == 2


def test_pasos_del_preventivo_con_codigo_negativo_abren_la_correctiva():
    conj, sub = _con_arbol()
    DB.nueva_fila("planes_preventivos", {"id": 40, "maquina_id": 1, "nombre_plan": "Preventivo cada 30 días",
                                         "frecuencia_dias": 30})
    DB.nueva_fila("plan_actividades", {"id": 1, "plan_id": 40, "actividad": "Medir vibración del reductor",
                                       "activo_id": sub["id"], "tipo_tarea": "Inspección"})
    DB.nueva_fila("plan_actividades", {"id": 2, "plan_id": 40, "actividad": "Limpiar filtros"})
    from database import ots_servicio as S
    import streamlit as st_mod
    st_mod.session_state.clear()
    st_mod.session_state["ots"] = []
    codigo, _ = S.crear_ot({"maquina_id": 1, "tipo_mantenimiento": "Preventivo", "descripcion": "Preventivo mensual",
                            "plan_id": 40})
    ot = next(o for o in DB.tablas["ots"] if o["codigo"] == codigo)

    def app(usuario, ot_id):
        from views.ot_expediente import render_expediente
        from database.conection import get_ots
        render_expediente(next(o for o in get_ots() if o["id"] == ot_id), usuario)

    def pantalla():
        at = _sesion(AppTest.from_function(app, args=(ADMIN, ot["id"]), default_timeout=30))
        at.session_state["plan_actividades"] = list(DB.tablas["plan_actividades"])
        return at.run()

    at = pantalla()
    assert not at.exception, at.exception
    assert at.tabs[0].label == "Pasos del preventivo (2)"
    caja = next(s for s in at.selectbox if s.label == "Código de respuesta")
    caja.set_value(-12)
    next(b for b in at.button if b.label == "Guardar pasos").click()
    at.run()
    assert not at.exception, at.exception
    paso = DB.tablas["ot_pasos"][0]
    assert paso["codigo_respuesta"] == -12 and paso["activo_id"] == sub["id"] and len(DB.tablas["ot_pasos"]) == 1

    at = pantalla()
    next(b for b in at.button if b.label == "Crear OT correctiva").click()
    at.run()
    assert not at.exception, at.exception
    correctiva = next(o for o in DB.tablas["ots"] if o["codigo"] != codigo)
    assert correctiva["maquina_id"] == sub["id"] and correctiva["tipo_mantenimiento"] == "Correctivo"
    assert codigo in correctiva["descripcion"]
    assert DB.tablas["ot_pasos"][0]["ot_correctiva_id"] == correctiva["id"]


def test_ot_sin_plan_no_muestra_pasos():
    _base()
    from database import ots_servicio as S
    import streamlit as st_mod
    st_mod.session_state.clear()
    st_mod.session_state["ots"] = []
    codigo, _ = S.crear_ot({"maquina_id": 1, "tipo_mantenimiento": "Correctivo", "descripcion": "Algo"})

    def app(usuario, codigo):
        from views.ot_expediente import render_expediente
        from database.conection import get_ots
        render_expediente(next(o for o in get_ots() if o["codigo"] == codigo), usuario)
    at = _sesion(AppTest.from_function(app, args=(ADMIN, codigo), default_timeout=30)).run()
    assert not at.exception, at.exception
    assert at.tabs[0].label == "Bitácora"
