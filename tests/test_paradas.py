"""
Paradas programadas y Acuerdo de parada (Fase 2): reglas y pantallas con la base en memoria.
Las reglas de la base (atomicidad, reservas, permisos) se prueban en Postgres con tests/sql/test_10_paradas.sql.
"""
import io
from datetime import date, datetime

import pytest

from database import arbol as A
from database import ot_etapas as E
from database import paradas as P

MAQUINAS = [
    {"id": 1, "nombre": "COEX R9", "codigo_jerarquico": "001"},
    {"id": 2, "nombre": "Planta baja", "codigo_jerarquico": "001A", "parent_id": 1},
    {"id": 3, "nombre": "Extrusoras", "codigo_jerarquico": "001A01", "parent_id": 2},
    {"id": 4, "nombre": "Piso 3", "codigo_jerarquico": "001D", "parent_id": 1},
    {"id": 5, "nombre": "Compresor", "codigo_jerarquico": "002"},
]
PARADA = {"id": 10, "nombre": "TPM R9 enero", "tipo_parada": "TPM", "fecha": "2027-01-20", "hora_inicio": "06:00:00",
          "duracion_h": 8, "estado": "Planificación", "linea_id": 1}


def _item(i, bloque="Planificado", prioridad="B", activo=3, **extra):
    return {"id": i, "parada_id": 10, "bloque": bloque, "prioridad": prioridad, "activo_id": activo, "estado": "Pendiente",
            "descripcion": f"Trabajo {i}", "duracion_h": 2, "costo_gs": 100000, "costo_usd": 0, **extra}


# ------------------------------------------------------------------
# Reglas
# ------------------------------------------------------------------
def test_seccion_sale_del_nivel_2_del_arbol():
    arbol = A.Arbol(MAQUINAS)
    assert P.seccion(arbol, 3) == "Planta baja"            # componente de nivel 3 → su sección de nivel 2
    assert P.seccion(arbol, 2) == "Planta baja"
    assert P.seccion(arbol, 1) == "COEX R9"                # la raíz misma
    assert P.raiz(arbol, 3) == "COEX R9" and P.raiz(arbol, 5) == "Compresor"
    assert P.seccion(arbol, 999) == "Sin equipo"


def test_acuerdo_tres_bloques_por_seccion_y_prioridad():
    arbol = A.Arbol(MAQUINAS)
    items = [_item(1, prioridad="C"), _item(2, prioridad="A"), _item(3, activo=4), _item(4, "Autónomo"),
             _item(5, "Seguridad", estado="Cancelado")]
    ac = P.acuerdo(items, arbol)
    assert list(ac) == ["Planificado", "Autónomo", "Seguridad"]
    assert [s for s, _ in ac["Planificado"]] == ["Planta baja", "Piso 3"]       # orden del árbol
    assert [i["id"] for i in ac["Planificado"][0][1]] == [2, 1]                  # A antes que C
    assert ac["Seguridad"] == []                                                 # cancelados no salen


def test_indicadores_e_insumos_con_alerta_de_demora():
    items = [_item(1), _item(2), _item(3, estado="Cancelado")]
    reps = [{"id": 1, "item_id": 1, "repuesto_id": 50, "cantidad": 2, "cantidad_reservada": 2, "estado_compra": "Reservado"},
            {"id": 2, "item_id": 2, "repuesto_id": 51, "cantidad": 3, "cantidad_reservada": 1, "estado_compra": "Pendiente"},
            {"id": 3, "item_id": 2, "repuesto_id": None, "texto": "Retén 40x62", "cantidad": 1, "cantidad_reservada": 0,
             "estado_compra": "Pendiente"}]
    ind = P.indicadores(items, reps)
    assert ind["trabajos"] == 2 and ind["horas"] == 4 and ind["costo_gs"] == 200000 and ind["pct_listos"] == 50
    repuestos = [{"id": 50, "nombre": "Sello", "stock_actual": 2, "stock_reservado": 2},
                 {"id": 51, "nombre": "Filtro", "stock_actual": 1, "stock_reservado": 1, "lead_time_dias": 30}]
    ins = P.insumos(items, reps, repuestos, PARADA, date(2027, 1, 1))         # faltan 19 días < 30 de demora
    filtro = next(f for f in ins if f["nombre"] == "Filtro")
    assert filtro["falta"] == 2 and filtro["alerta"]
    assert next(f for f in ins if f["nombre"] == "Retén 40x62")["falta"] == 1
    assert not next(f for f in ins if f["nombre"] == "Sello")["alerta"]
    assert not P.insumos(items, reps, repuestos, PARADA, date(2026, 11, 1))[0]["alerta"]   # hay tiempo


def test_proxima_parada_abierta_y_gantt():
    hoy = date(2027, 1, 1)
    paradas = [dict(PARADA, id=1, fecha="2026-12-01"), dict(PARADA, id=2, fecha="2027-03-01"),
               dict(PARADA, id=3, fecha="2027-02-01"), dict(PARADA, id=4, fecha="2027-01-15", estado="Cerrada")]
    assert P.proxima_abierta(paradas, hoy)["id"] == 3
    barras = P.gantt(PARADA, [_item(1, duracion_h=3), _item(2, inicio_plan="2027-01-20T10:00:00", fin_plan="2027-01-20T12:00:00")])
    assert barras[0]["inicio"] == datetime(2027, 1, 20, 6) and barras[0]["fin"] == datetime(2027, 1, 20, 9)
    assert barras[1]["inicio"].hour == 10


def test_excel_y_pdf_del_acuerdo():
    from openpyxl import load_workbook
    arbol = A.Arbol(MAQUINAS)
    items = [_item(1, prioridad="A"), _item(2, "Autónomo", tarjeta_numero="E22", tarjeta_color="Roja"), _item(3, "Seguridad")]
    reps = [{"id": 1, "item_id": 1, "repuesto_id": 50, "cantidad": 2, "cantidad_reservada": 1, "estado_compra": "Pendiente"}]
    repuestos = [{"id": 50, "nombre": "Sello", "codigo_interno": "REP-1", "stock_actual": 1, "stock_reservado": 1}]
    wb = load_workbook(io.BytesIO(P.excel_parada(PARADA, items, reps, repuestos, arbol, {}, "COEX R9", date(2027, 1, 1))))
    assert wb.sheetnames == ["Acuerdo", "Gantt", "Insumos"]
    texto = " ".join(str(c.value) for fila in wb["Acuerdo"].iter_rows() for c in fila if c.value)
    assert "PLANIFICADO" in texto and "AUTÓNOMO" in texto and "SEGURIDAD" in texto and "E22" in texto
    assert str(wb["Acuerdo"].page_setup.paperSize) == str(wb["Acuerdo"].PAPERSIZE_A3)
    assert wb["Insumos"]["E2"].value == 1                                         # falta 1
    pdf = P.pdf_parada(dict(PARADA, estado="Cerrada"), items, reps, repuestos, arbol, {}, "COEX R9", date(2027, 1, 1))
    assert pdf[:4] == b"%PDF"


def test_cierre_e_historial():
    items = [_item(1, estado="Realizado"), _item(2, estado="No realizado"), _item(3, estado="Cancelado")]
    r = P.reporte_cierre(items)
    assert len(r["realizados"]) == 1 and len(r["no_realizados"]) == 1 and r["pct"] == 50
    cerrada = dict(PARADA, estado="Cerrada", inicio_real="2027-01-20T06:00:00", fin_real="2027-01-20T16:30:00")
    fila = P.historial([cerrada], items)[0]
    assert fila["Trabajos"] == 2 and fila["Realizados"] == 1 and fila["Horas reales"] == 10.5 and fila["Horas estimadas"] == 8


def test_preventivo_entra_en_la_parada_solo_si_le_toca():
    mensual = {"id": 1, "maquina_id": 3, "frecuencia_dias": 30, "horas_parada": 3, "proxima_ejecucion": "2027-02-10"}
    semestral = {"id": 2, "maquina_id": 3, "frecuencia_dias": 180, "horas_parada": 4.5, "proxima_ejecucion": "2027-03-15"}
    compra = {"id": 3, "maquina_id": 3, "frecuencia_dias": 365, "tipo": "Compra", "proxima_ejecucion": "2027-02-01"}
    sin_parada = {"id": 4, "maquina_id": 3, "frecuencia_dias": 7, "horas_parada": 0, "proxima_ejecucion": "2027-02-01"}
    compresor = {"id": 5, "maquina_id": 5, "frecuencia_dias": 90, "horas_parada": 2, "proxima_ejecucion": "2027-02-01"}
    assert P.margen_plan(30) == 15 and P.margen_plan(180) == 30 and P.margen_plan(7) == 3
    assert P.plan_toca(mensual, "2027-01-30")                 # vence 11 días después: entra
    assert not P.plan_toca(mensual, "2027-01-20")             # vence 21 días después: todavía no
    assert P.plan_toca(semestral, "2027-02-20") and not P.plan_toca(semestral, "2027-02-10")
    assert P.plan_toca({"frecuencia_dias": 30}, "2027-01-01")  # sin fecha: entra
    arbol = A.Arbol(MAQUINAS)
    parada = {**PARADA, "fecha": "2027-01-30"}
    items = [{"origen_tipo": "plan", "origen_id": 2, "estado": "Pendiente", "parada_id": 99}]
    filas = P.preventivos_para(parada, [mensual, semestral, compra, sin_parada, compresor], arbol, items)
    assert [f["plan"]["id"] for f in filas] == [1, 2]          # solo la línea de la parada, sin compras ni «sin parada»
    assert filas[0]["toca"] and filas[1]["en_parada"] == 99
    assert [f["plan"]["id"] for f in P.preventivos_para(parada, [sin_parada], arbol, [], solo_con_parada=False)] == [4]
    plantillas = [{"tipo_parada": "Cambio", "linea_id": 1, "plan_id": 1}, {"tipo_parada": "Cambio", "linea_id": 1, "plan_id": 2},
                  {"tipo_parada": "Cambio", "linea_id": None, "descripcion": "LOTO"}, {"tipo_parada": "TPM", "plan_id": 1}]
    assert P.tareas_fijas_previstas(plantillas, [mensual, semestral], "Cambio", 1, "2027-01-30") == (1, 1, 1)


def test_sugerir_fechas_no_usa_feriados_ni_fines_de_semana():
    from database import programacion as pg
    planes = [{"id": i, "maquina_id": 1, "frecuencia_dias": 365, "horas_hombre": 1, "horas_parada": 3} for i in range(1, 6)]
    feriados = [date(2027, 2, 2), date(2027, 2, 3)]
    fechas = pg.sugerir_fechas(planes, {1: {"linea": "R9"}}, date(2027, 2, 1), feriados=feriados)
    assert all(f.weekday() < 5 and f not in feriados and f >= date(2027, 2, 1) for f in fechas.values())


def test_la_ot_diferida_no_cuenta_como_atrasada():
    from database import ots_servicio as S
    ot = {"estado": "Diferida a parada", "etapa": "diferida", "fecha_prometida": "2020-01-01"}
    assert E.esta_abierta(ot) and E.esta_diferida(ot) and not E.en_curso(ot)
    assert not E.promesa_vencida(ot, date(2027, 1, 1))
    assert E.etapa_de({"estado": "Diferida a parada"}) == "diferida"
    assert "diferida" not in E.MANUALES
    assert "Diferir a parada" in S.validar_cambio_estado({"estado": "Pendiente"}, "Diferida a parada")


# ------------------------------------------------------------------
# Pantallas (base en memoria)
# ------------------------------------------------------------------
st = pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

from tests.test_pantallas import ADMIN, DB, _base, _sesion  # noqa: E402

TECNICO = {"id": "u3", "nombre": "Juan", "rol": "tecnico", "tecnico_id": 1}


@pytest.fixture(autouse=True)
def _limpio():
    st.cache_data.clear()
    yield
    st.cache_data.clear()
    DB.tablas.clear()


def _planta():
    """R9 (001) › Planta baja › Extrusoras, un sello con 3 en stock, una parada TPM y una OT sobre las extrusoras."""
    _base()
    DB.tablas["maquinas"][0].update({"nombre": "COEX R9", "codigo_jerarquico": "001", "nivel": 1, "tipo_nodo": "Maquina",
                                     "activo": True})
    from database import arbol_db as AD
    pb = AD.crear_nodo(1, "Planta baja")["id"]
    ext = AD.crear_nodo(pb, "Extrusoras")["id"]
    for n, (nombre, aclara) in enumerate([("TPM", False), ("Otros motivos", True)]):
        DB.nueva_fila("tipos_parada", {"nombre": nombre, "requiere_aclaracion": aclara, "activo": True, "orden": n})
    DB.nueva_fila("plantillas_parada", {"tipo_parada": "TPM", "linea_id": None, "bloque": "Seguridad",
                                        "descripcion": "Bloqueo y etiquetado de tableros", "prioridad": "A", "activo": True})
    DB.nueva_fila("repuestos", {"id": 50, "nombre": "Sello mecánico 35", "codigo_interno": "REP-0900", "stock_actual": 3,
                                "stock_reservado": 0, "costo_unitario": 80000, "lead_time_dias": 60})
    from database import paradas_db as D
    r = D.crear_parada("TPM R9 enero", "TPM", "2027-01-20", "06:00", 8, 1, usuario="Javier")
    from database import ots_servicio as S
    st.session_state.clear()
    st.session_state["ots"] = []
    codigo, _ = S.crear_ot({"maquina_id": ext, "tipo_mantenimiento": "Correctivo", "descripcion": "Cambiar sello cañón B"})
    ot = next(o for o in DB.tablas["ots"] if o["codigo"] == codigo)
    return r["parada_id"], ext, ot


def _pantalla(funcion, *args, usuario=ADMIN, extra=None):
    at = _sesion(AppTest.from_function(funcion, args=args, default_timeout=30), usuario)
    from database import conection as C
    at.session_state["repuestos"] = C.get_repuestos()
    for k, v in (extra or {}).items():
        at.session_state[k] = v
    return at.run()


def _app_paradas(usuario):
    from views.paradas import render_paradas
    render_paradas(usuario)


def _app_campo(usuario):
    from views.paradas import render_parada_campo
    render_parada_campo(usuario)


def _app_expediente(usuario, ot_id):
    from views.ot_expediente import render_expediente
    from database.conection import get_ots
    render_expediente(next(o for o in get_ots() if o["id"] == ot_id), usuario)


def _textos(at):
    return " ".join(str(x.value) for x in list(at.markdown) + list(at.caption))


def test_crear_parada_carga_las_tareas_fijas_y_pide_aclaracion():
    from database import paradas_db as D
    pid, _, _ = _planta()
    assert [i["descripcion"] for i in DB.tablas["parada_items"] if i["parada_id"] == pid] == ["Bloqueo y etiquetado de tableros"]
    with pytest.raises(D.ErrorParada, match="aclarar"):
        D.crear_parada("Rara", "Otros motivos", "2027-02-01")


def test_diferir_aviso_qr_y_verlo_en_el_backlog_con_su_ruta():
    from database import paradas_db as D
    pid, ext, _ = _planta()
    aviso = DB.nueva_fila("solicitudes_falla", {"equipo_id": ext, "descripcion": "Pierde aceite", "estado": "Pendiente"})
    r = D.diferir(None, "aviso", aviso["id"], "Pierde aceite el reductor", motivo="Hay que parar la máquina",
                  repuestos=[{"repuesto_id": 50, "cantidad": 2}], usuario="Javier")
    assert r["parada_id"] == pid and r["reservados"] == 2
    assert aviso["estado"] == "Diferido a parada"
    rep = next(x for x in DB.tablas["repuestos"] if x["id"] == 50)
    assert (rep["stock_actual"], rep["stock_reservado"]) == (3, 2)
    at = _pantalla(_app_paradas, ADMIN)
    assert not at.exception, at.exception
    textos = _textos(at)
    assert "Pierde aceite el reductor" in textos
    assert "COEX R9 › Planta baja › Extrusoras" in textos                      # ruta del árbol
    assert [t.label for t in at.tabs] == ["Backlog", "Acuerdo", "Insumos", "Gantt y descargas", "Resultado e historial",
                                          "Tareas fijas"]


def test_diferir_una_ot_la_saca_de_los_pendientes():
    from database import paradas_db as D
    from database.conection import get_ots
    _, _, ot = _planta()
    D.diferir(None, "ot", ot["id"], "Cambiar sello cañón B", usuario="Javier")
    ot = next(o for o in get_ots() if o["id"] == ot["id"])
    assert ot["estado"] == "Diferida a parada" and ot["esperando_a"] == "TPM R9 enero"
    assert not E.en_curso(ot)
    at = _pantalla(_app_expediente, ADMIN, ot["id"])
    assert not at.exception, at.exception
    assert "Diferida a parada" in _textos(at)
    assert any(b.label == "Sí, sacar" for b in at.button)


def test_boton_diferir_en_la_ot_abre_el_dialogo():
    _, _, ot = _planta()
    at = _pantalla(_app_expediente, ADMIN, ot["id"])
    assert not at.exception, at.exception
    next(b for b in at.button if b.label == "Diferir a parada").click()
    at.run()
    assert not at.exception, at.exception
    assert any(b.label == "Diferir a la parada" for b in at.button)
    parada = next(s for s in at.selectbox if s.label == "Parada *")
    assert "TPM R9 enero" in str(parada.format_func(parada.value))          # por defecto, la próxima parada abierta
    assert next(t for t in at.text_area if t.label == "Trabajo a hacer *").value == "Cambiar sello cañón B"
    # (el guardado del diálogo es D.diferir, probado arriba: AppTest no reabre el diálogo al hacer clic adentro)


def test_pedir_compra_de_un_faltante_desde_insumos():
    from database import paradas_db as D
    pid, ext, _ = _planta()
    D.diferir(pid, "manual", None, "Cambiar sellos", activo_id=ext, repuestos=[{"repuesto_id": 50, "cantidad": 5}])
    at = _pantalla(_app_paradas, ADMIN)
    assert not at.exception, at.exception
    assert any("No llegan a tiempo" in str(e.value) for e in at.error)          # demora 60 días
    next(b for b in at.button if b.key and b.key.startswith("ins_sc_")).click()
    at.run()
    assert not at.exception, at.exception
    sc = DB.tablas["solicitudes_compra"][-1]
    assert sc["repuesto_id"] == 50 and sc["cantidad"] == 2 and sc["fecha_necesaria"] == "2027-01-20"
    assert DB.tablas["parada_item_repuestos"][-1]["estado_compra"] == "Solicitado"


def test_exportar_gantt_excel_y_pdf():
    from database import paradas_db as D
    pid, ext, _ = _planta()
    D.diferir(pid, "manual", None, "Cambiar sellos", activo_id=ext, duracion_h=3)
    at = _pantalla(_app_paradas, ADMIN)
    next(b for b in at.button if b.label == "Preparar Excel y PDF del acuerdo").click()
    at.run()
    assert not at.exception, at.exception
    assert len(at.get("download_button")) == 2


def test_iniciar_genera_ots_marcar_ok_y_cerrar_con_reporte():
    from database import paradas_db as D
    pid, ext, ot = _planta()
    D.diferir(pid, "ot", ot["id"], "Cambiar sello cañón B", repuestos=[{"repuesto_id": 50, "cantidad": 2}])
    D.diferir(pid, "manual", None, "Revisar ruido en reductor", activo_id=ext)
    at = _pantalla(_app_paradas, ADMIN)
    next(b for b in at.button if b.label == "Sí, empezar").click()
    at.run()
    assert not at.exception, at.exception
    assert next(p for p in DB.tablas["paradas"] if p["id"] == pid)["estado"] == "En curso"
    nuevas = [o for o in DB.tablas["ots"] if o.get("origen") == "parada"]
    assert len(nuevas) == 1 and nuevas[0]["descripcion"].startswith("[Parada TPM R9 enero]")
    assert next(o for o in DB.tablas["ots"] if o["id"] == ot["id"])["etapa"] == "programada"
    from tests.fake_supabase import _reservado_para
    assert _reservado_para(DB, 50, ot["id"], None) == 2 and _reservado_para(DB, 50, None, pid) == 0   # la reserva pasó a la OT

    # el técnico marca OK la tarea de seguridad desde el celular
    st.cache_data.clear()
    at = _pantalla(_app_campo, TECNICO)
    assert not at.exception, at.exception
    caja = next(c for c in at.checkbox if "Bloqueo y etiquetado" in c.label)
    caja.check()
    at.run()
    assert not at.exception, at.exception
    seg = next(i for i in DB.tablas["parada_items"] if i["descripcion"].startswith("Bloqueo"))
    assert seg["ok"] is True

    # la OT de origen se cerró; se cierra la parada
    next(o for o in DB.tablas["ots"] if o["id"] == ot["id"]).update({"estado": "Completada", "etapa": "cerrada"})
    seg["estado"] = "Realizado"
    r = D.cerrar(pid, "Javier")
    assert r["realizados"] == 2 and r["no_realizados"] == 1
    at = _pantalla(_app_paradas, ADMIN)
    assert not at.exception, at.exception
    assert any(m.label == "Cumplimiento" and m.value == "67 %" for m in at.metric)

    # los no realizados pasan a la próxima con un clic
    D.crear_parada("TPM R9 marzo", "TPM", "2027-03-20", "06:00", 8, 1)
    st.cache_data.clear()
    at = _pantalla(_app_paradas, ADMIN, extra={"parada_sel_id": pid})
    next(b for b in at.button if b.label == "Pasarlos").click()
    at.run()
    assert not at.exception, at.exception
    movido = next(i for i in DB.tablas["parada_items"] if i.get("item_anterior_id"))
    assert movido["origen_tipo"] == "ot" and movido["descripcion"] == "Revisar ruido en reductor"
    assert next(o for o in DB.tablas["ots"] if o["id"] == movido["origen_id"])["etapa"] == "diferida"


def test_gerencia_ve_las_paradas_sin_botones():
    from tests.test_pantallas import GERENTE
    _planta()
    at = _pantalla(_app_paradas, GERENTE)
    assert not at.exception, at.exception
    assert not any(b.label in ("+ Nueva parada", "Sí, empezar", "Confirmar la parada") for b in at.button)
    assert "Tareas fijas" not in [t.label for t in at.tabs]


def test_preventivos_del_plan_en_la_parada_y_el_plan_avanza_al_cerrar():
    from database import paradas_db as D
    pid, ext, _ = _planta()
    DB.nueva_fila("tipos_parada", {"nombre": "Cambio de filtro / tareas fijas", "requiere_aclaracion": False, "activo": True, "orden": 5})
    vence = DB.nueva_fila("planes_preventivos", {"maquina_id": ext, "nombre_plan": "Preventivo Mensual", "frecuencia_dias": 30,
                                                 "tipo": "Mantenimiento", "horas_hombre": 8.25, "horas_parada": 3,
                                                 "costo_estimado": 648000, "proxima_ejecucion": "2027-02-08"})
    lejos = DB.nueva_fila("planes_preventivos", {"maquina_id": ext, "nombre_plan": "Preventivo Semestral", "frecuencia_dias": 180,
                                                 "tipo": "Mantenimiento", "horas_hombre": 6.75, "horas_parada": 4.5,
                                                 "costo_estimado": 0, "proxima_ejecucion": "2027-06-01"})
    DB.nueva_fila("plan_actividades", {"plan_id": vence["id"], "actividad": "Revisar resistencias"})
    for plan in (vence, lejos):
        DB.nueva_fila("plantillas_parada", {"tipo_parada": "Cambio de filtro / tareas fijas", "linea_id": 1, "plan_id": plan["id"],
                                            "bloque": "Planificado", "descripcion": plan["nombre_plan"], "prioridad": "B",
                                            "activo": True})
    r = D.crear_parada("Filtro R9 febrero", "Cambio de filtro / tareas fijas", "2027-02-03", "06:00", 6, 1, usuario="Javier")
    assert r["preventivos"] == 1 and r["preventivos_no_vencen"] == 1
    nueva = r["parada_id"]
    item = next(i for i in DB.tablas["parada_items"] if i["parada_id"] == nueva)
    assert item["origen_tipo"] == "plan" and item["origen_id"] == vence["id"] and item["duracion_h"] == 3

    # «Traer preventivos» en la otra parada: el semestral sí se puede traer, el mensual ya está en otra
    st.cache_data.clear()
    at = _pantalla(_app_paradas, ADMIN, extra={"parada_sel_id": pid, "planes": DB.tablas["planes_preventivos"]})
    assert not at.exception, at.exception
    assert any(b.label.startswith("Traer ") for b in at.button)
    assert D.traer_planes(pid, [vence["id"], lejos["id"]], "Javier") == 1
    assert any(i["origen_tipo"] == "plan" and i["origen_id"] == lejos["id"] and i["parada_id"] == pid
               for i in DB.tablas["parada_items"])

    # empieza la parada: OT «Preventivo» con el plan; se hace y al cerrar el plan avanza
    st.session_state["planes"] = DB.tablas["planes_preventivos"]
    D.iniciar(nueva, "Javier")
    ot = next(o for o in DB.tablas["ots"] if o.get("plan_id") == vence["id"])
    assert ot["tipo_mantenimiento"] == "Preventivo" and "Revisar resistencias" in ot["descripcion"]
    item["estado"] = "Realizado"
    r = D.cerrar(nueva, "Javier", fin=datetime(2027, 2, 3, 14, 0))
    assert r["planes_avanzados"] == 1 and r["planes_con_error"] == 0
    assert next(o for o in DB.tablas["ots"] if o["id"] == ot["id"])["estado"] == "Completada"
    plan = next(p for p in DB.tablas["planes_preventivos"] if p["id"] == vence["id"])
    assert plan["proxima_ejecucion"] == "2027-03-10" and plan["ultima_ejecucion"] == "2027-02-03"
    assert any(e.get("plan_id") == vence["id"] for e in DB.tablas["plan_ejecuciones"])


def test_ot_en_la_compu_carga_horario_de_parada_de_ayer_a_hoy():
    from datetime import timedelta

    from views import ui
    _, _, ot = _planta()
    fin = ui.ahora().replace(second=0, microsecond=0) - timedelta(hours=1)
    inicio = fin - timedelta(hours=20)
    at = _pantalla(_app_expediente, ADMIN, ot["id"])
    assert not at.exception, at.exception
    k = f"exp_hpar_{ot['id']}"
    at.date_input(key=f"{k}_di").set_value(inicio.date())
    at.time_input(key=f"{k}_hi").set_value(inicio.time())
    at.date_input(key=f"{k}_df").set_value(fin.date())
    at.time_input(key=f"{k}_hf").set_value(fin.time())
    at.run()
    assert any("20.0 h de parada" in m.value for m in at.markdown)
    next(b for b in at.button if b.key == f"{k}_ok").click()
    at.run()
    assert not at.exception, at.exception
    guardada = next(o for o in DB.tablas["ots"] if o["id"] == ot["id"])
    assert guardada["horas_paro"] == 20 and not guardada["maquina_parada"]
    assert guardada["fecha_fin_parada"] == fin.isoformat()
