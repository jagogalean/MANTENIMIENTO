"""Tests de la carga de planillas (database/planillas_auto.py): el Excel manda."""
import io
from datetime import date, datetime, time, timedelta

import openpyxl

from database import planillas_auto as A
from database import productividad_logica as P
from database.productividad_planilla import COLUMNAS

HOY = P.hoy_paraguay()
AYER = HOY - timedelta(days=1)


def excel_productividad(filas):
    libro = openpyxl.Workbook()
    hoja = libro.active
    hoja.title = "Producción"
    hoja.append(COLUMNAS)
    for f in filas:
        hoja.append([f.get(c) for c in COLUMNAS])
    buf = io.BytesIO()
    libro.save(buf)
    return buf.getvalue()


def turno(operador="Juan Benítez", dia=AYER, ini=time(6, 0), fin=time(14, 0), kg=1000, op="4501", **extra):
    return {"Día": datetime.combine(dia, time()) if isinstance(dia, date) else dia, "No. OP": op, "Operador": operador,
            "Hora Inicio de Turno": ini, "Hora fin de Turno": fin, "Kilos Producidos": kg, "Maquina": "COEX", **extra}


def existente(id_, operador="Juan Benítez", fecha=AYER, ini="06:00:00", fin="14:00:00", **extra):
    return {"id": id_, "fecha": fecha.isoformat(), "operador": operador, "hora_inicio": ini, "hora_fin": fin, **extra}


def acciones(plan):
    return [(o["accion"], o["turno"]["operador"]) for o in plan["operaciones"]]


def test_turnos_nuevos_se_crean():
    xl = excel_productividad([turno(), turno("Carlos Duarte", ini=time(14, 0), fin=time(22, 0), kg=800)])
    plan = A.planificar_productividad(xl, [], usuario_nombre="Luis Caballero (automático)")
    assert acciones(plan) == [("crear", "Juan Benítez"), ("crear", "Carlos Duarte")]
    p = plan["operaciones"][0]["payload"]
    assert p["id"] is None and p["kg_producidos"] == 1000 and p["excel_hash"] and p["usuario"].endswith("(automático)")
    assert not plan["errores"]


def test_el_excel_manda_actualiza_lo_que_cambio_y_no_toca_lo_igual():
    xl = excel_productividad([turno(), turno("Carlos Duarte", ini=time(14, 0), fin=time(22, 0), kg=800)])
    primera = A.planificar_productividad(xl, [])
    hash_juan = primera["operaciones"][0]["payload"]["excel_hash"]
    hash_carlos = primera["operaciones"][1]["payload"]["excel_hash"]
    en_app = [existente(1, excel_hash=hash_juan),
              existente(2, "carlos duarte", ini="14:00:00", fin="22:00:00", excel_hash=hash_carlos, observaciones="Nota de la app")]
    assert acciones(A.planificar_productividad(xl, en_app)) == [("igual", "Juan Benítez"), ("igual", "Carlos Duarte")]

    corregido = excel_productividad([turno(), turno("Carlos Duarte", ini=time(14, 0), fin=time(22, 0), kg=950)])
    plan = A.planificar_productividad(corregido, en_app)
    assert acciones(plan) == [("igual", "Juan Benítez"), ("actualizar", "Carlos Duarte")]
    op = plan["operaciones"][1]
    assert op["id"] == 2 and op["payload"]["id"] == 2 and op["payload"]["kg_producidos"] == 950
    assert op["payload"]["observaciones"] == "Nota de la app"          # las notas de la app no se pisan


def test_turno_cargado_a_mano_se_reemplaza_por_el_del_excel():
    xl = excel_productividad([turno(kg=1200)])
    plan = A.planificar_productividad(xl, [existente(9, excel_hash=None)])
    assert acciones(plan) == [("actualizar", "Juan Benítez")] and plan["operaciones"][0]["id"] == 9


def test_horario_corregido_en_el_excel_actualiza_el_mismo_turno():
    xl = excel_productividad([turno(ini=time(6, 30), fin=time(14, 30))])
    plan = A.planificar_productividad(xl, [existente(5)])
    assert acciones(plan) == [("actualizar", "Juan Benítez")] and plan["operaciones"][0]["id"] == 5
    assert plan["operaciones"][0]["payload"]["hora_inicio"] == "06:30:00"


def test_se_superpone_con_dos_turnos_de_la_app_es_error():
    xl = excel_productividad([turno(ini=time(6, 0), fin=time(18, 0))])
    plan = A.planificar_productividad(xl, [existente(1, ini="06:30:00", fin="10:00:00"),
                                           existente(2, ini="10:00:00", fin="14:00:00")])
    assert not plan["operaciones"] and "Se superpone con 2 turnos" in plan["errores"][0]["motivo"]


def test_repetido_dentro_del_excel_se_carga_una_vez():
    xl = excel_productividad([turno(), turno(ini=time(7, 0), fin=time(15, 0), op="4502")])
    plan = A.planificar_productividad(xl, [])
    assert acciones(plan) == [("crear", "Juan Benítez")] and "dos veces" in plan["errores"][0]["motivo"]


def test_dia_mal_escrito_usa_la_fecha_de_la_falla():
    falla = datetime.combine(AYER, time(8, 0))
    xl = excel_productividad([turno(dia=datetime(2022, AYER.month, AYER.day), **{"Fecha inicio de Fallas": falla}),
                              turno("Carlos Duarte", dia="31/09/2026", **{"Fecha inicio de Fallas": falla}),
                              turno("Pedro Ramírez", dia="31/09/2026")])
    plan = A.planificar_productividad(xl, [])
    assert [o["turno"]["fecha"] for o in plan["operaciones"]] == [AYER, AYER]
    assert len([a for a in plan["avisos"] if "se usó la fecha de la falla" in a]) == 2
    assert any("Pedro" in e["motivo"] or "Falta" in e["motivo"] for e in plan["errores"])   # sin fecha válida: no se carga


def test_turnos_de_la_app_que_no_estan_en_el_excel_no_se_borran_se_informan():
    xl = excel_productividad([turno()])
    plan = A.planificar_productividad(xl, [existente(1), existente(7, "Otro Operador")])
    assert [e["id"] for e in plan["solo_en_app"]] == [7]
    resumen = A.resumen_resultado(plan, guardados=0, fallas=[])
    assert resumen["solo_en_app"] == 1 and resumen["actualizados"] == 1


def test_planificacion_misma_fila_que_la_app():
    libro = openpyxl.Workbook()
    hoja = libro.active
    hoja.title = "PEDIDOS"
    hoja.append(["Cliente", "Producto", "Kg solicitados"])
    hoja.append(["Acme", "Film 20µ", 1500])
    libro.create_sheet("DESARROLLOS").append(["Cliente", "Producto"])
    buf = io.BytesIO()
    libro.save(buf)
    fila = A.preparar_planificacion(buf.getvalue(), "Planilla.xlsx", "Luis Caballero (automático)")
    assert fila["archivo"] == "Planilla.xlsx" and fila["resumen"]["pedidos"] == 1 and fila["resumen"]["desarrollos"] == 0
    assert set(fila) == {"archivo", "cargado_por", "pedidos", "desarrollos", "resumen"}


def test_huella():
    assert A.huella(b"a") == A.huella(b"a") != A.huella(b"b")
