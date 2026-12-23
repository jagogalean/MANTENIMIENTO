"""
Vista de campo (celular): lógica pura (database/campo.py) y pantallas con la base en memoria.
Los tramos de trabajo y la sesión persistente también se prueban en Postgres con tests/sql/test_14_vista_campo.sql.
"""
from datetime import date, datetime

import pytest

from database import campo as C

HOY = date(2026, 12, 17)
MAQUINAS = [
    {"id": 1, "nombre": "COEX R9", "codigo_jerarquico": "001"},
    {"id": 2, "nombre": "Extrusoras", "codigo_jerarquico": "001A", "parent_id": 1},
    {"id": 3, "nombre": "Reductor", "codigo_jerarquico": "001A01", "parent_id": 2},
    {"id": 4, "nombre": "LB1", "codigo_jerarquico": "010"},
]
REPUESTOS = [
    {"id": 10, "nombre": "Retén 45x62x8", "codigo_interno": "REP-0123", "stock_actual": 5, "stock_reservado": 1,
     "ubicacion": "Estante A3", "costo_unitario": 20000},
    {"id": 11, "nombre": "Rodamiento 6205", "codigo_interno": "REP-0200", "stock_actual": 0, "ubicacion": "B1"},
]


def _ot(i, **k):
    return {"id": i, "codigo": f"OT-2026-{i:04d}", "estado": "Pendiente", "etapa": "nueva", "maquina_id": 3,
            "tipo_mantenimiento": "Correctivo", "prioridad": "Media", **k}


# ------------------------------------------------------------------
# Roles y botones
# ------------------------------------------------------------------
def test_ruteo_por_rol():
    assert C.entra_a_campo(["tecnico"]) and C.entra_a_campo(["consulta"]) and C.entra_a_campo(["tecnico", "logistica"])
    assert not C.entra_a_campo(["admin"]) and not C.entra_a_campo(["logistica"]) and not C.entra_a_campo(["operador"])
    assert C.puede_usar_campo(["admin"]) and not C.puede_usar_campo(["gerente"])
    assert C.tiene_mas(["tecnico", "logistica"]) and C.tiene_mas(["admin"]) and not C.tiene_mas(["tecnico"])
    assert C.puede_trabajar(["tecnico"]) and not C.puede_trabajar(["consulta"])


def test_botones_de_inicio_por_rol_y_condicion():
    claves = lambda roles, ctx=None: [b["clave"] for b in C.botones_para(roles, ctx)]  # noqa: E731
    assert claves(["tecnico"]) == ["ots", "stock", "nueva"]
    assert claves(["tecnico"], {"parada_en_curso": True}) == ["ots", "stock", "nueva", "parada"]
    assert claves(["tecnico", "logistica"], {"tiene_mas": True}) == ["ots", "stock", "nueva", "mas"]
    assert claves(["consulta"]) == ["ots", "stock"]


def test_agregar_un_boton_es_una_linea(monkeypatch):
    nuevo = {"clave": "agenda", "texto": "Agenda", "icono": "📅", "roles": ("tecnico",), "destino": "agenda"}
    monkeypatch.setattr(C, "BOTONES", C.BOTONES + [nuevo])
    assert "agenda" in [b["clave"] for b in C.botones_para(["tecnico"])]


# ------------------------------------------------------------------
# Código / QR
# ------------------------------------------------------------------
def test_interpretar_codigo():
    ots = [_ot(5)]
    assert C.interpretar_codigo("001A01", ots, MAQUINAS, REPUESTOS) == {"tipo": "activo", "id": 3}
    assert C.interpretar_codigo("https://app/?activo=001A01", ots, MAQUINAS, REPUESTOS) == {"tipo": "activo", "id": 3}
    assert C.interpretar_codigo("OT-2026-0005", ots, MAQUINAS, REPUESTOS) == {"tipo": "ot", "id": 5}
    assert C.interpretar_codigo("2026-0005", ots, MAQUINAS, REPUESTOS)["tipo"] == "ot"
    assert C.interpretar_codigo("rep-0123", ots, MAQUINAS, REPUESTOS) == {"tipo": "repuesto", "id": 10}
    assert C.interpretar_codigo("https://app/?repuesto=11", ots, MAQUINAS, REPUESTOS) == {"tipo": "repuesto", "id": 11}
    assert C.interpretar_codigo("zzz no existe", ots, MAQUINAS, REPUESTOS)["tipo"] == "nada"


# ------------------------------------------------------------------
# OTs
# ------------------------------------------------------------------
def test_mis_ots_orden_y_contador():
    planes = {7: {"id": 7, "proxima_ejecucion": "2026-12-10"}}
    ots = [_ot(1, tecnico_id=9), _ot(2, creado_por="Juan Pérez", prioridad="Alta"),
           _ot(3, tecnico_id=9, tipo_mantenimiento="Preventivo", plan_id=7), _ot(4, tecnico_id=8),
           _ot(5, tecnico_id=9, estado="Completada", etapa="cerrada"), _ot(6, tecnico_id=9, maquina_parada=True)]
    mias = C.mis_ots(ots, 9, "Juan Pérez")
    assert {o["id"] for o in mias} == {1, 2, 3, 6}
    orden = [o["id"] for o in C.ordenar_ots(mias, planes, HOY, 9, "Juan Pérez")]
    assert orden[0] == 6 and orden[1] == 2                      # parada primero, después prioridad Alta
    assert C.atraso_dias(ots[2], planes, HOY) == 7
    assert [o["id"] for o in C.filtrar_ots(mias, "Atrasadas", planes, HOY)] == [3]
    assert [o["id"] for o in C.filtrar_ots(mias, "Preventivas", planes, HOY)] == [3]
    assert C.contador_ots(ots, planes, HOY, 9, "Juan Pérez") == (4, 1)


def test_ficha_activo_mias_primero_fallas_y_repuestos():
    ots = [_ot(1, tecnico_id=8, maquina_id=3, prioridad="Alta"), _ot(2, tecnico_id=9, maquina_id=3),
           _ot(3, maquina_id=4), _ot(4, maquina_id=3, estado="Completada", etapa="cerrada", fecha_fin="2026-11-02T10:00:00",
                                     sintoma="pierde aceite", causa="retén gastado", trabajo_realizado="cambio de retén")]
    fallas = [{"id": 1, "maquina_id": 2, "fecha_deteccion": "2026-10-01", "descripcion": "ruido", "causa_raiz": "x"}]
    instalados = [{"activo_id": 3, "repuesto_id": 10, "cantidad": 2}]
    f = C.ficha_activo(2, MAQUINAS, ots, fallas, REPUESTOS, instalados, {}, HOY, 9, "Juan")
    assert f["codigo"] == "001A" and "COEX R9" in f["ruta"]
    assert [x["ot"]["id"] for x in f["correctivas"]] == [2, 1]   # la mía primero aunque la otra sea Alta
    assert f["mi_ot"]["id"] == 2
    assert f["fallas"][0]["solucion"] == "cambio de retén" and len(f["fallas"]) == 2
    assert f["repuestos"][0]["disponible"] == 4 and f["repuestos"][0]["ubicacion"] == "Estante A3"


def test_horas_resumen_y_neto():
    tramos = [{"usuario": "Juan", "inicio": "2026-12-17T08:00:00", "fin": "2026-12-17T10:00:00"},
              {"usuario": "Juan", "inicio": "2026-12-17T11:00:00", "fin": None}]
    ahora = datetime(2026, 12, 17, 11, 30)
    assert C.horas_tramos(tramos, ahora) == 2.5
    assert C.tramo_abierto(tramos, "juan") is tramos[1]
    usados = [{"ot_id": 1, "repuesto_id": 10, "cantidad_usada": 2, "costo_unitario": 20000},
              {"ot_id": 1, "repuesto_id": 10, "cantidad_usada": -1, "costo_unitario": 20000},
              {"ot_id": 2, "repuesto_id": 11, "cantidad_usada": 1}]
    assert C.neto_por_repuesto(1, usados) == {10: 1}
    r = C.resumen_cierre(_ot(1), usados, REPUESTOS, tramos, ahora)
    assert r["repuestos"] == [{"nombre": "Retén 45x62x8", "cantidad": 1, "costo": 20000.0}] and r["horas"] == 2.5


def test_comprimir_foto_achica_y_pasa_a_jpg():
    pytest.importorskip("PIL")
    import io
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (4000, 3000), (120, 30, 30)).save(buf, format="PNG")
    contenido, tipo = C.comprimir_foto(buf.getvalue())
    assert tipo == "image/jpeg"
    assert max(Image.open(io.BytesIO(contenido)).size) == 1600
    assert C.comprimir_foto(b"no es una imagen") == (b"no es una imagen", None)


# ------------------------------------------------------------------
# Pantallas
# ------------------------------------------------------------------
st = pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

from tests.test_pantallas import ADMIN, DB, SECRETS, _sesion  # noqa: E402

TECNICO = {"id": "u9", "nombre": "Juan Pérez", "rol": "tecnico", "tecnico_id": 9}
TEC_LOG = {"id": "u10", "nombre": "Ana Gómez", "rol": "tecnico,logistica", "tecnico_id": 10}
CONSULTA = {"id": "u11", "nombre": "Pedro", "rol": "consulta", "tecnico_id": None}


def _planta():
    DB.tablas.clear()
    DB.contador_ot = 0
    for m in MAQUINAS:
        DB.nueva_fila("maquinas", dict(m))
    for r in REPUESTOS:
        DB.nueva_fila("repuestos", dict(r))
    DB.nueva_fila("tecnicos", {"id": 9, "nombre": "Juan Pérez"})
    DB.nueva_fila("activo_repuestos", {"activo_id": 3, "repuesto_id": 10, "cantidad": 2})
    from tests.fake_supabase import sembrar_modos
    sembrar_modos(DB)
    DB.contador_ot = 1
    DB.nueva_fila("ots", _ot(1, tecnico_id=8, descripcion="Ruido en la caja", prioridad="Alta"))
    DB.nueva_fila("ots", _ot(2, tecnico_id=9, descripcion="Pierde aceite el reductor"))
    DB.contador_ot = 2


def _campo(usuario, roles):
    def app(usuario, roles):
        from views.campo import render_campo
        render_campo(usuario, roles)

    at = _sesion(AppTest.from_function(app, args=(usuario, roles), default_timeout=60), usuario)
    from database import conection as K
    at.session_state["repuestos"] = K.get_repuestos()
    at.session_state["tecnicos"] = K.get_tecnicos()
    at.session_state["ot_repuestos"] = []
    return at


def _app(usuario):
    at = AppTest.from_file("../app.py", default_timeout=60)
    for k, v in SECRETS.items():
        at.secrets[k] = v
    at.session_state["usuario_actual"] = usuario
    return at


def _boton(at, inicio):
    return next(b for b in at.button if b.label.startswith(inicio))


def _etiquetas(at):
    return [b.label for b in at.button]


def test_tecnico_entra_a_la_vista_de_campo_sin_menu_lateral():
    _planta()
    at = _app(TECNICO)
    at.run()
    assert not at.exception, at.exception
    etiquetas = _etiquetas(at)
    assert any(e.startswith("🛠️  OTs") and "(1)" in e for e in etiquetas)
    assert any(e.startswith("➕  Nueva correctiva") for e in etiquetas)
    assert not any(e.startswith("⋯") for e in etiquetas)          # solo técnico: sin «Más»
    assert "Actualizar datos" not in etiquetas                     # la barra lateral de escritorio no se dibuja
    assert any("Hola, Juan · Técnico" in m.value for m in at.markdown)


def test_coordinador_pasa_a_campo_y_vuelve():
    _planta()
    at = _app(ADMIN)
    at.run()
    assert not at.exception, at.exception
    _boton(at, "Vista de campo").click()
    at.run()
    assert not at.exception, at.exception
    assert any(e.startswith("🛠️  OTs") for e in _etiquetas(at))
    _boton(at, "🖥️  Vista completa").click()
    at.run()
    assert not at.exception, at.exception
    assert "Actualizar datos" in _etiquetas(at)


def test_tecnico_y_logistica_ve_mas():
    _planta()
    at = _app(TEC_LOG)
    at.run()
    assert not at.exception, at.exception
    _boton(at, "⋯  Más").click()
    at.run()
    assert not at.exception, at.exception
    assert "Vista de campo" in _etiquetas(at)                     # ya está en la vista de escritorio con sus roles


def test_consulta_solo_ve_stock_sin_botones_de_trabajo():
    _planta()
    at = _campo(CONSULTA, ["consulta"])
    at.run()
    assert not at.exception, at.exception
    etiquetas = _etiquetas(at)
    assert not any("Nueva correctiva" in e for e in etiquetas)
    _boton(at, "📦  Stock").click()
    at.run()
    at.text_input(key="campo_stock_q").set_value("reten")
    at.run()
    assert any("Retén 45x62x8" in m.value for m in at.markdown)
    _boton(at, "Ver").click()
    at.run()
    assert not at.exception, at.exception
    assert not any("Descontar" in e for e in _etiquetas(at))
    assert {m.label: m.value for m in at.metric}["Disponible"] == "4"


def test_qr_del_activo_abre_la_ficha_con_mis_ots_primero():
    _planta()
    at = _campo(TECNICO, ["tecnico"])
    at.query_params["activo"] = "001A"
    at.run()
    assert not at.exception, at.exception
    assert any("COEX R9" in m.value for m in at.markdown)
    abrir = [b.key for b in at.button if b.key and b.key.startswith("campo_act_ot_")]
    assert abrir == ["campo_act_ot_2", "campo_act_ot_1"]
    assert any(e.startswith("Continuar OT-2026-0002") for e in _etiquetas(at))


def test_correctiva_desde_el_celular_con_repuesto_y_cierre():
    _planta()
    at = _campo(TECNICO, ["tecnico"])
    at.run()
    _boton(at, "➕  Nueva correctiva").click()
    at.run()
    assert not at.exception, at.exception
    at.text_input(key="campo_nueva_0_cod").set_value("001A01")
    at.run()
    at.text_area(key="campo_nueva_0_desc").set_value("Ruido metálico en el reductor")
    at.radio(key="campo_nueva_0_parada").set_value("Sí")
    at.run()
    _boton(at, "Crear y empezar").click()
    at.run()
    assert not at.exception, at.exception
    ot = next(o for o in DB.tablas["ots"] if o.get("descripcion") == "Ruido metálico en el reductor")
    assert ot["maquina_id"] == 3 and ot["tecnico_id"] == 9 and ot["maquina_parada"] and ot["creado_por"] == "Juan Pérez"
    assert at.session_state["campo_pantalla"] == "ot"

    _boton(at, "▶ Iniciar el trabajo").click()
    at.run()
    assert not at.exception, at.exception
    assert any(t["ot_id"] == ot["id"] and not t["fin"] for t in DB.tablas["ot_tiempos"])

    # el retén está instalado en el reductor: aparece sugerido sin buscar
    assert at.selectbox(key=f"campo_rep_sel_{ot['id']}").value == 10
    _boton(at, "Descontar del stock").click()
    at.run()
    assert not at.exception, at.exception
    usado = [c for c in DB.tablas["ot_repuestos"] if c["ot_id"] == ot["id"]]
    assert usado and usado[0]["activo_id"] == 3 and usado[0]["costo_unitario"] == 20000
    assert next(r for r in DB.tablas["repuestos"] if r["id"] == 10)["stock_actual"] == 4

    _boton(at, "✅ Terminar y cerrar la OT").click()
    at.run()
    assert not at.exception, at.exception
    assert any("Retén 45x62x8" in m.value for m in at.markdown)           # resumen antes de confirmar
    k = f"campo_cierre_{ot['id']}"
    # sin los datos obligatorios no cierra
    _boton(at, "Cerrar la OT").click()
    at.run()
    assert any("falta" in e.value for e in at.error)
    at.text_area(key=f"{k}_sint").set_value("ruido metálico al arrancar")
    at.text_area(key=f"{k}_causa").set_value("retén gastado, entró polvo al rodamiento")
    at.text_area(key=f"{k}_trab").set_value("se cambió el retén")
    at.selectbox(key=f"{k}_modo").set_value(at.selectbox(key=f"{k}_modo").options[0] and
                                            DB.tablas["modos_falla"][0]["id"])
    at.run()
    _boton(at, "Cerrar la OT").click()
    at.run()
    assert not at.exception, at.exception
    cerrada = next(o for o in DB.tablas["ots"] if o["id"] == ot["id"])
    assert cerrada["estado"] == "Completada" and not cerrada["maquina_parada"]
    assert cerrada["trabajo_realizado"] == "se cambió el retén"
    assert all(t["fin"] for t in DB.tablas["ot_tiempos"] if t["ot_id"] == ot["id"])
    assert at.session_state["campo_pantalla"] == "inicio"


def test_anular_un_repuesto_lo_devuelve():
    _planta()
    from database import stock_db as SD
    SD.movimiento(10, "Salida", 2, "Juan Pérez", ot_id=2)
    at = _campo(TECNICO, ["tecnico"])
    at.session_state["ot_repuestos"] = list(DB.tablas["ot_repuestos"])
    at.session_state["campo_pantalla"] = "ot"
    at.session_state["campo_ot_id"] = 2
    at.run()
    assert not at.exception, at.exception
    _boton(at, "Anular").click()
    at.run()
    assert not at.exception, at.exception
    assert next(r for r in DB.tablas["repuestos"] if r["id"] == 10)["stock_actual"] == 5
    assert C.neto_por_repuesto(2, DB.tablas["ot_repuestos"]) == {}


def test_ot_de_otro_es_solo_lectura():
    _planta()
    at = _campo(TECNICO, ["tecnico"])
    at.session_state["campo_pantalla"] = "ot"
    at.session_state["campo_ot_id"] = 1
    at.run()
    assert not at.exception, at.exception
    assert not any("Iniciar" in e or "Descontar" in e for e in _etiquetas(at))
    assert any("Solo lectura" in c.value for c in at.caption)


def test_parada_en_curso_ok_con_usuario():
    _planta()
    DB.nueva_fila("paradas", {"id": 1, "nombre": "Parada LB1 diciembre", "estado": "En curso", "fecha": "2026-12-17"})
    DB.nueva_fila("parada_items", {"id": 1, "parada_id": 1, "bloque": "Planificado", "prioridad": "A", "activo_id": 3,
                                   "descripcion": "Cambiar retén", "responsable": "Juan Pérez", "estado": "Planificado"})
    DB.nueva_fila("parada_items", {"id": 2, "parada_id": 1, "bloque": "Seguridad", "prioridad": "B", "activo_id": 4,
                                   "descripcion": "Revisar guardas", "responsable": "Otro", "estado": "Planificado"})
    from database import paradas_db as D
    D.paradas.clear()
    D.items.clear()
    D.item_repuestos.clear()
    at = _campo(TECNICO, ["tecnico"])
    at.run()
    _boton(at, "🏭  Parada en curso").click()
    at.run()
    assert not at.exception, at.exception
    assert any("Cambiar retén" in m.value for m in at.markdown)
    assert not any("Revisar guardas" in m.value for m in at.markdown)      # por defecto, solo mis trabajos
    _boton(at, "✅ OK").click()
    at.run()
    assert not at.exception, at.exception
    item = next(i for i in DB.tablas["parada_items"] if i["id"] == 1)
    assert item["estado"] == "Realizado" and item["ok_usuario"] == "Juan Pérez" and item["ok_en"]


def test_sesion_persistente_crear_validar_y_cerrar():
    _planta()
    from database import campo_db as CD
    token = CD.crear_sesion("u9", agente="Android Chrome")
    assert token and len(token) > 30
    fila = DB.tablas["sesiones_app"][0]
    assert fila["token_hash"] == CD.hash_token(token) and token not in str(fila)      # en la base solo el hash
    assert CD.validar_sesion(token) == "u9"
    assert CD.validar_sesion("x" * 40) is None
    CD.cerrar_sesion(token)
    assert CD.validar_sesion(token) is None and not DB.tablas["sesiones_app"]


def test_sesion_vencida_se_borra():
    _planta()
    from database import campo_db as CD
    token = CD.crear_sesion("u9")
    DB.tablas["sesiones_app"][0]["expira_en"] = "2020-01-01T00:00:00+00:00"
    assert CD.validar_sesion(token) is None and not DB.tablas["sesiones_app"]


def test_tiempos_de_trabajo_por_rpc():
    _planta()
    from database import campo_db as CD
    CD.tiempo(2, "iniciar", "Juan Pérez", 9, momento=datetime(2026, 12, 17, 8, 0))
    CD.tiempo(2, "iniciar", "Juan Pérez", 9, momento=datetime(2026, 12, 17, 8, 30))        # no duplica
    r = CD.tiempo(2, "pausar", "Juan Pérez", 9, momento=datetime(2026, 12, 17, 10, 0))
    assert r == {"abierto": False, "horas": 2.0, "tramos": 1}
    assert next(o for o in DB.tablas["ots"] if o["id"] == 2)["horas_trabajadas"] == 2.0


# ------------------------------------------------------------------
# Parada cargada después: desde (día y hora) – hasta (día y hora)
# ------------------------------------------------------------------
def _ayer_y_hoy():
    from datetime import timedelta

    from views import ui
    ahora = ui.ahora().replace(second=0, microsecond=0)
    fin = ahora - timedelta(hours=1)
    return fin - timedelta(hours=20), fin


def test_cargar_horario_de_parada_que_empezo_ayer():
    from datetime import timedelta

    from database import ots_servicio as S
    _planta()
    inicio, fin = _ayer_y_hoy()
    ot = next(o for o in DB.tablas["ots"] if o["id"] == 2)
    ok, msg = S.cargar_horario_parada(ot, inicio, fin, TECNICO)
    assert ok, msg
    ot = next(o for o in DB.tablas["ots"] if o["id"] == 2)
    assert ot["horas_paro"] == 20 and not ot["maquina_parada"]
    assert ot["fecha_inicio_parada"] == inicio.isoformat() and ot["fecha_fin_parada"] == fin.isoformat()
    assert any("20.0 h de parada" in (e.get("texto") or "") for e in DB.tablas["ot_eventos"])
    # errores claros
    assert not S.cargar_horario_parada(ot, fin, inicio, TECNICO)[0]
    assert "futuro" in S.cargar_horario_parada(ot, inicio, fin + timedelta(days=2), TECNICO)[1]
    # sigue parada desde ayer
    ok, _ = S.cargar_horario_parada(ot, inicio, None, TECNICO)
    ot = next(o for o in DB.tablas["ots"] if o["id"] == 2)
    assert ok and ot["maquina_parada"] and ot["fecha_fin_parada"] is None


def test_celular_carga_horario_desde_hasta():
    _planta()
    inicio, fin = _ayer_y_hoy()
    at = _campo(TECNICO, ["tecnico"])
    at.session_state["campo_pantalla"] = "ot"
    at.session_state["campo_ot_id"] = 2
    at.run()
    assert not at.exception, at.exception
    k = "campo_pini_2"
    at.date_input(key=f"{k}_ini_d").set_value(inicio.date())
    at.time_input(key=f"{k}_ini_h").set_value(inicio.time())
    at.date_input(key=f"{k}_fin_d").set_value(fin.date())
    at.time_input(key=f"{k}_fin_h").set_value(fin.time())
    at.run()
    next(b for b in at.button if b.key == f"{k}_ok").click()
    at.run()
    assert not at.exception, at.exception
    ot = next(o for o in DB.tablas["ots"] if o["id"] == 2)
    assert ot["horas_paro"] == 20 and not ot["maquina_parada"]


def test_cerrar_ot_con_parada_que_termino_antes():
    _planta()
    inicio, fin = _ayer_y_hoy()
    ot = next(o for o in DB.tablas["ots"] if o["id"] == 2)
    ot.update({"maquina_parada": True, "fecha_inicio_parada": inicio.isoformat()})
    at = _campo(TECNICO, ["tecnico"])
    at.session_state["campo_pantalla"] = "cerrar"
    at.session_state["campo_ot_id"] = 2
    at.run()
    assert not at.exception, at.exception
    at.radio(key="campo_cierre_parada_2").set_value("Otro día u hora")
    at.run()
    at.date_input(key="campo_cierre_pfin_2_d").set_value(fin.date())
    at.time_input(key="campo_cierre_pfin_2_h").set_value(fin.time())
    k = "campo_cierre_2"
    at.text_area(key=f"{k}_sint").set_value("pierde aceite por el retén")
    at.text_area(key=f"{k}_causa").set_value("retén endurecido por temperatura")
    at.text_area(key=f"{k}_trab").set_value("se cambió el retén y se limpió")
    at.selectbox(key=f"{k}_modo").set_value(DB.tablas["modos_falla"][0]["id"])
    at.run()
    _boton(at, "Cerrar la OT").click()
    at.run()
    assert not at.exception, at.exception
    cerrada = next(o for o in DB.tablas["ots"] if o["id"] == 2)
    assert cerrada["estado"] == "Completada" and not cerrada["maquina_parada"]
    assert cerrada["horas_paro"] == 20 and cerrada["fecha_fin_parada"] == fin.isoformat()
