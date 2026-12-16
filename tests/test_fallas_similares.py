"""
Historial y aviso de fallas similares (Fase 3): reglas y pantallas con la base en memoria.
La búsqueda real (pg_trgm + unaccent) y el bloqueo en la base se prueban en Postgres con
tests/sql/test_12_fallas_similares.sql; acá se usa la misma idea en Python (buscar_local).
"""
import io
from datetime import date

import pytest

from database import fallas_similares as F

MAQUINAS = [
    {"id": 1, "nombre": "COEX R9", "codigo_jerarquico": "001"},
    {"id": 2, "nombre": "Tren de arrastre", "codigo_jerarquico": "001A", "parent_id": 1},
    {"id": 3, "nombre": "Reductor principal", "codigo_jerarquico": "001A01", "parent_id": 2},
    {"id": 4, "nombre": "Motor de arrastre", "codigo_jerarquico": "001A02", "parent_id": 2},
    {"id": 5, "nombre": "Colapsador", "codigo_jerarquico": "001B", "parent_id": 1},
    {"id": 6, "nombre": "Compresor", "codigo_jerarquico": "002"},
]
MODOS = [{"id": 1, "nombre": "Fuga"}, {"id": 2, "nombre": "Desgaste"}]


def _ot(i, maquina, descripcion, **extra):
    return {"id": i, "codigo": f"OT-2026-{i:04d}", "maquina_id": maquina, "tipo_mantenimiento": "Correctivo",
            "estado": "Completada", "descripcion": descripcion, "fecha_fin": f"2026-0{i}-10T10:00:00", **extra}


OTS = [
    _ot(1, 3, "Perdida de aceite en reductor", sintoma="Mancha de aceite debajo", causa="Retén gastado",
        trabajo_realizado="Se cambió el retén 45x62x8", modo_falla_id=1),
    _ot(2, 6, "Cambio de aceite del compresor", sintoma="Aceite oscuro", causa="Aceite vencido",
        trabajo_realizado="Se cambió el aceite", modo_falla_id=2),
    _ot(3, 6, "Compresor pierde aceite por el reductor", sintoma="Pierde aceite el reductor", causa="Junta vencida",
        trabajo_realizado="Se cambió la junta", modo_falla_id=1),
    {**_ot(4, 3, "Cambio de aceite del reductor"), "tipo_mantenimiento": "Preventivo"},
    {**_ot(5, 3, "Pierde aceite el reductor otra vez"), "estado": "En Ejecucion"},
]
FALLAS = [{"id": 9, "maquina_id": 5, "descripcion": "Colapsador con pérdida de aceite hidráulico", "sintomas": "Charco",
           "causa_raiz": "Manguera fisurada", "accion": "Cambiar manguera", "fecha_deteccion": "2026-03-01"}]


# ------------------------------------------------------------------
# Reglas
# ------------------------------------------------------------------
def test_normalizar_sin_tildes_mayusculas_ni_palabras_vacias():
    assert F.normalizar("Pérdida de ACEITE en el Reductor!!") == "perdida aceite reductor"
    assert F.normalizar(None) == ""


def test_no_se_cierra_una_correctiva_sin_sintoma_causa_solucion_y_modo():
    ot = {"maquina_id": 3, "tipo_mantenimiento": "Correctivo"}
    assert F.faltan_datos_cierre(ot) == ["síntoma", "causa", "solución", "modo de falla"]
    completo = {"sintoma": "Mancha de aceite", "causa": "Retén gastado", "trabajo_realizado": "Cambio de retén",
                "modo_falla_id": 1}
    assert F.faltan_datos_cierre(ot, completo) == []
    assert F.faltan_datos_cierre({**ot, "maquina_id": None}, completo) == ["equipo"]
    assert F.faltan_datos_cierre({"tipo_mantenimiento": "Preventivo"}) == []
    from database import ots_servicio as S
    error = S._falta_cierre({**ot, "estado": "En Ejecucion"}, "Completada", {"trabajo_realizado": "x"})
    assert error and "síntoma" in error
    assert S._falta_cierre({**ot, "estado": "Completada"}, "Completada") is None      # ya cerrada: no molesta


def test_pierde_aceite_encuentra_perdida_de_aceite_con_su_solucion():
    r = F.buscar_local("pierde aceite el reductor", 3, OTS, FALLAS, MAQUINAS, MODOS, limite=10)
    assert r[0]["codigo"] == "OT-2026-0001" and r[0]["relacion"] == "Mismo equipo"
    assert r[0]["solucion"] == "Se cambió el retén 45x62x8" and r[0]["modo_falla"] == "Fuga"
    assert r[0]["ruta"] == "COEX R9 › Tren de arrastre › Reductor principal"
    codigos = [x["codigo"] for x in r]
    assert "OT-2026-0003" in codigos                    # otra máquina, pero muy parecida
    assert "OT-2026-0002" not in codigos                # otra máquina y poco parecida
    assert "OT-2026-0004" not in codigos and "OT-2026-0005" not in codigos   # preventivo / abierta


def test_relacion_con_el_arbol():
    assert F.relacion(3, 3, MAQUINAS) == "Mismo equipo"
    assert F.relacion(4, 3, MAQUINAS) == "Mismo conjunto"       # hermanos
    assert F.relacion(3, 2, MAQUINAS) == "Mismo conjunto"       # el padre
    assert F.relacion(5, 3, MAQUINAS) == "Misma máquina"
    assert F.relacion(6, 3, MAQUINAS) == "Otra máquina"
    assert F.relacion(None, 3, MAQUINAS) == "Sin equipo elegido"


def test_busca_tambien_en_fallas_del_rca_y_excluye_la_ot_actual():
    r = F.buscar_local("perdida de aceite hidraulico", 5, OTS, FALLAS, MAQUINAS, MODOS)
    assert any(x["origen"] == "falla" and x["falla_id"] == 9 for x in r)
    r = F.buscar_local("pierde aceite el reductor", 3, OTS, FALLAS, MAQUINAS, MODOS, excluir_ot_id=1)
    assert all(x["ot_id"] != 1 for x in r)
    assert F.buscar_local("ab", 3, OTS, FALLAS, MAQUINAS, MODOS) == []


def test_historial_filtros_y_excel():
    filas = F.historial(OTS, FALLAS, MAQUINAS, MODOS, [])
    assert [f["codigo"] for f in filas][:2] == ["OT-2026-0003", "Falla #9"]          # más nuevas primero
    assert len(filas) == 4                                                           # 3 correctivas + 1 falla
    from database import arbol as A
    sub = A.subarbol_ids(MAQUINAS, 2)
    assert [f["codigo"] for f in F.filtrar(filas, activos=sub)] == ["OT-2026-0001"]
    assert len(F.filtrar(filas, modos_ids={1})) == 2
    assert len(F.filtrar(filas, desde=date(2026, 2, 1), hasta=date(2026, 3, 31))) == 3
    assert [f["origen"] for f in F.filtrar(filas, origenes={"falla"})] == ["falla"]
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(F.excel_historial(filas, "Coordinador")))
    ws = wb["Historial de fallas"]
    assert ws.cell(1, 9).value == "sintoma" and ws.max_row == 5
    assert "HistorialFallas" in ws.tables


def test_el_qr_publico_no_usa_el_historial():
    """El formulario público anónimo no muestra antecedentes (ni importa los módulos que los buscan)."""
    import pathlib
    raiz = pathlib.Path(__file__).resolve().parents[1]
    for archivo in ("views/vista_publica.py", "database/conection_publica.py", "views/ronda_publica.py"):
        texto = (raiz / archivo).read_text(encoding="utf-8")
        assert "fallas_similares" not in texto and "cierre_falla" not in texto and "rpc_buscar_fallas" not in texto


# ------------------------------------------------------------------
# Pantallas (base en memoria)
# ------------------------------------------------------------------
st = pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

from tests import fake_supabase  # noqa: E402
from tests.test_pantallas import ADMIN, DB, _base, _sesion  # noqa: E402

TECNICO = {"id": "u3", "nombre": "Juan", "rol": "tecnico", "tecnico_id": 1}


@pytest.fixture(autouse=True)
def _limpio():
    st.cache_data.clear()
    yield
    st.cache_data.clear()
    DB.tablas.clear()


def _planta():
    _base()
    DB.tablas["maquinas"].clear()
    for m in MAQUINAS:
        DB.nueva_fila("maquinas", dict(m, activo=True))
    modos = fake_supabase.sembrar_modos(DB)
    fuga = next(m["id"] for m in modos if m["nombre"] == "Fuga")
    for o in OTS[:3]:
        DB.nueva_fila("ots", dict(o, modo_falla_id=fuga if o["modo_falla_id"] == 1 else modos[0]["id"]))
    DB.nueva_fila("ots", {"id": 20, "codigo": "OT-2026-0020", "maquina_id": 3, "tipo_mantenimiento": "Correctivo",
                          "estado": "En Ejecucion", "etapa": "en_reparacion", "descripcion": "Pierde aceite el reductor",
                          "tecnico_id": 1, "fecha_inicio": "2026-12-16T08:00:00"})
    return fuga


def _texto(at):
    return " ".join([m.value for m in at.markdown] + [e.label for e in at.expander])


def test_el_expediente_de_una_ot_abierta_muestra_esto_ya_paso():
    _planta()

    def app(usuario):
        from views.ots import render_ots
        render_ots(usuario)
    at = _sesion(AppTest.from_function(app, args=(ADMIN,), default_timeout=30))
    at.session_state["ot_sel_codigo"] = "OT-2026-0020"
    at.run()
    assert not at.exception, at.exception
    texto = _texto(at)
    assert "Esto ya pasó" in texto and "Se cambió el retén 45x62x8" in texto and "Mismo equipo" in texto
    assert "Cambio de aceite del compresor" not in texto


def test_bandeja_qr_muestra_antecedentes_al_tecnico():
    _planta()
    DB.nueva_fila("solicitudes_falla", {"equipo_id": 3, "descripcion": "pierde aceite el reductor", "prioridad": "Media",
                                        "estado": "Pendiente", "operario": "Ana"})

    def app():
        from views.solicitudes_falla import render_solicitudes_falla
        render_solicitudes_falla()
    at = _sesion(AppTest.from_function(app, default_timeout=30))
    at.run()
    assert not at.exception, at.exception
    assert "Esto ya pasó" in _texto(at) and "Retén gastado" in _texto(at)


def test_mis_ots_completar_una_correctiva_pide_los_datos_de_la_falla():
    fuga = _planta()
    DB.nueva_fila("tecnicos", {"id": 1, "nombre": "Juan", "especialidad": "Mecánica"})

    def app(usuario):
        from views.mis_ots import render_mis_ots
        render_mis_ots(usuario)
    at = _sesion(AppTest.from_function(app, args=(TECNICO,), default_timeout=30), TECNICO)
    at.run()
    assert not at.exception, at.exception
    next(b for b in at.button if b.label == "Completar").click().run()
    assert not at.exception, at.exception
    ot = next(o for o in DB.tablas["ots"] if o["id"] == 20)
    assert ot["estado"] == "En Ejecucion"                                 # abre la ventana, todavía no cierra
    assert any(t.label.startswith("Síntoma") for t in at.text_area)
    # (AppTest no reabre el diálogo al hacer clic adentro: se prueba el diálogo solo)

    def dialogo(ot_id):
        from tests.fake_supabase import FAKE
        from views.mis_ots import _dialogo_completar
        _dialogo_completar(next(o for o in FAKE.tablas["ots"] if o["id"] == ot_id))
    at = _sesion(AppTest.from_function(dialogo, args=(20,), default_timeout=30), TECNICO)
    at.run()
    assert not at.exception, at.exception
    # sin datos no cierra
    next(b for b in at.button if b.key == "mis_cierre_ok_20").click().run()
    assert any("falta" in e.value for e in at.error)
    assert next(o for o in DB.tablas["ots"] if o["id"] == 20)["estado"] == "En Ejecucion"
    # con los datos, sí
    next(t for t in at.text_area if t.label.startswith("Síntoma")).set_value("Mancha de aceite en el piso")
    next(t for t in at.text_area if t.label.startswith("Causa")).set_value("Retén del eje gastado")
    next(t for t in at.text_area if t.label.startswith("Solución")).set_value("Se cambió el retén")
    next(s for s in at.selectbox if s.label == "Modo de falla *").set_value(fuga)
    next(b for b in at.button if b.key == "mis_cierre_ok_20").click().run()
    ot = next(o for o in DB.tablas["ots"] if o["id"] == 20)
    assert ot["estado"] == "Completada" and ot["sintoma"] == "Mancha de aceite en el piso"
    assert ot["modo_falla_id"] == fuga and ot["trabajo_realizado"] == "Se cambió el retén"


def test_pantalla_historial_busqueda_filtros_y_excel():
    _planta()

    def app(usuario):
        from views.historial_fallas import render_historial_fallas
        render_historial_fallas(usuario)
    at = _sesion(AppTest.from_function(app, args=(ADMIN,), default_timeout=30))
    at.run()
    assert not at.exception, at.exception
    assert at.metric[0].value == "3"                       # 3 OTs correctivas cerradas
    at.text_input(key="hist_texto").set_value("perdida aceite reductor").run()
    assert not at.exception, at.exception
    tabla = at.dataframe[0].value
    assert tabla.iloc[0]["Código"] in ("OT-2026-0001", "OT-2026-0003") and "Parecido" in tabla.columns
    assert "OT-2026-0002" not in set(tabla["Código"])
    # catálogo de modos de falla editable (coordinador)
    assert any(b.label == "Guardar modos de falla" for b in at.button)


def test_app_completa_tiene_el_historial_en_el_menu():
    _planta()
    from tests.test_pantallas import SECRETS
    at = AppTest.from_file("../app.py", default_timeout=60)
    for k, v in SECRETS.items():
        at.secrets[k] = v
    at.session_state["usuario_actual"] = ADMIN
    at.run()
    assert not at.exception, at.exception
    import pathlib
    assert "historial-fallas" in (pathlib.Path(__file__).resolve().parents[1] / "app.py").read_text(encoding="utf-8")
