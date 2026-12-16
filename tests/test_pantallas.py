"""
Pruebas de pantallas con la base en memoria (tests/fake_supabase.py).

Recorren los flujos reales de la OT como lo haría el coordinador:
crear, repararla él mismo, pasarla a un tercero, cotizar, aprobar en gerencia,
facturar y cerrar. Necesitan streamlit instalado (si no está, se saltan).
"""
import pytest

st = pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

from tests import fake_supabase  # noqa: E402

DB = fake_supabase.instalar()
SECRETS = {"SUPABASE_URL": "https://fake.supabase.co", "SUPABASE_KEY": "x", "SUPABASE_ANON_KEY": "x"}


def _secretos_de_prueba():
    """Archivo de secretos falso y temporal (fuera del repositorio) para importar la conexión."""
    import os
    import tempfile
    from streamlit import config
    ruta = os.path.join(tempfile.mkdtemp(), "secrets.toml")
    with open(ruta, "w") as f:
        f.write("".join(f'{k} = "{v}"\n' for k, v in SECRETS.items()))
    config.set_option("secrets.files", [ruta])


_secretos_de_prueba()
ADMIN = {"id": "u1", "nombre": "Coordinador", "rol": "admin", "tecnico_id": None}
GERENTE = {"id": "u2", "nombre": "Gerente", "rol": "gerente"}


def _base():
    DB.tablas.clear()
    DB.contador_ot = 0
    DB.nueva_fila("maquinas", {"id": 1, "nombre": "Extrusora COEX", "codigo": "EXT-01", "criticidad": "A",
                               "costo_hora_parada": 1_000_000, "seccion": "COEX"})
    DB.nueva_fila("terceros", {"id": 7, "contacto": "Electromecánica Pérez", "nombre": "Motores", "telefono": "0981 123456"})


def _sesion(at, usuario=ADMIN):
    for k, v in SECRETS.items():
        at.secrets[k] = v
    from database import conection as C
    at.session_state["maquinas"] = C.get_maquinas()
    at.session_state["terceros"] = C.get_terceros()
    at.session_state["ots"] = C.get_ots()
    for k in ("tecnicos", "repuestos", "ot_repuestos", "planes", "plan_ejecuciones", "plan_actividades", "fallas",
              "checklists", "documentos"):
        at.session_state[k] = []
    at.session_state["usuario_actual"] = usuario
    return at


def _pantalla_ots(usuario=ADMIN):
    def app(usuario):
        from views.ots import render_ots
        render_ots(usuario)
    return _sesion(AppTest.from_function(app, args=(usuario,), default_timeout=30), usuario)


def _crear_ot(**extra):
    from database import ots_servicio as S
    import streamlit as st_mod
    st_mod.session_state.clear()
    st_mod.session_state["ots"] = []
    codigo, _ = S.crear_ot({"maquina_id": 1, "tipo_mantenimiento": "Correctivo", "descripcion": "Ruido en rodamiento",
                            "estado": "Pendiente", "tecnico_id": None, **extra})
    return next(o for o in DB.tablas["ots"] if o["codigo"] == codigo)


def _boton(at, texto):
    return next(b for b in at.button if b.label == texto)


def _ot(codigo):
    return next(o for o in DB.tablas["ots"] if o["codigo"] == codigo)


def test_lista_vacia_y_alta_rapida_con_maquina_parada():
    _base()
    at = _pantalla_ots().run()
    assert not at.exception
    assert any("Todavía no hay órdenes" in i.value for i in at.info)
    ot = _crear_ot(descripcion="[MÁQUINA PARADA] Se cortó la correa")
    assert ot["maquina_parada"] is True and ot["fecha_inicio_parada"]
    assert ot["descripcion"] == "Se cortó la correa"          # la marca de texto ya no se guarda
    assert ot["etapa"] == "nueva" and ot["codigo"].endswith("-0001")
    assert any(e["ot_id"] == ot["id"] for e in DB.tablas["ot_eventos"])


def test_camino_lo_reparo_yo_hasta_cerrar():
    _base()
    ot = _crear_ot(maquina_parada=True)
    at = _pantalla_ots()
    at.session_state["ot_sel_codigo"] = ot["codigo"]
    at.run()
    assert not at.exception, at.exception
    _boton(at, "Lo reparo yo").click().run()
    assert _ot(ot["codigo"])["etapa"] == "en_reparacion"
    assert _ot(ot["codigo"])["estado"] == "En Ejecucion"

    at.session_state["ot_sel_codigo"] = ot["codigo"]
    at.run()
    _boton(at, "Terminado: a prueba").click().run()
    assert _ot(ot["codigo"])["etapa"] == "en_prueba"

    # Cierre con datos (la ventana de cierre)
    from database import ots_servicio as S
    modo = fake_supabase.sembrar_modos(DB)[0]["id"]
    ok, msg = S.cerrar_trabajo(_ot(ot["codigo"]), ADMIN, "Se cambió el rodamiento 6204", "Desgaste normal", 2.5)
    assert not ok and "síntoma" in msg and "modo de falla" in msg            # correctiva sin datos: no cierra
    assert _ot(ot["codigo"])["estado"] != "Completada"
    ok, _ = S.cerrar_trabajo(_ot(ot["codigo"]), ADMIN, "Se cambió el rodamiento 6204", "Rodamiento gastado por horas de uso",
                             2.5, sintoma="Ruido metálico en el rodamiento", modo_falla_id=modo, especialidad="Mecánica")
    fila = _ot(ot["codigo"])
    assert ok and fila["etapa"] == "cerrada" and fila["estado"] == "Completada" and fila["fecha_fin"]
    assert fila["maquina_parada"] is False and fila["horas_paro"] >= 0       # la parada se cerró sola
    assert fila["trabajo_realizado"].startswith("Se cambió") and fila["horas_trabajadas"] == 2.5


def test_camino_tercero_cotizacion_aprobacion_gerencia_y_factura():
    _base()
    from database import ots_servicio as S
    ot = _crear_ot()
    ok, _ = S.mover_etapa(ot, "cotizando", ADMIN, esperando_a="Electromecánica Pérez",
                          extra={"responsable": "tercero", "proveedor_id": 7})
    assert ok and _ot(ot["codigo"])["estado"] == "Bloqueada"

    # El expediente en Cotizando muestra WhatsApp al proveedor y permite enviar a gerencia
    at = _pantalla_ots()
    at.session_state["ot_sel_codigo"] = ot["codigo"]
    at.run()
    assert not at.exception, at.exception
    assert _boton(at, "Enviar a gerencia").disabled                    # sin cotizaciones todavía

    S.agregar_cotizacion(_ot(ot["codigo"]), ADMIN, 7, "Electromecánica Pérez", 3_500_000, plazo="5 días")
    S.agregar_cotizacion(_ot(ot["codigo"]), ADMIN, None, "Taller Sosa", 4_200_000)
    ok, _ = S.enviar_a_aprobacion(_ot(ot["codigo"]), ADMIN)
    assert ok and _ot(ot["codigo"])["etapa"] == "por_aprobar" and _ot(ot["codigo"])["esperando_a"] == "Gerencia"

    # Gerencia aprueba desde su Inicio
    def inicio(usuario):
        from views.inicio import render_inicio
        render_inicio(usuario, {}, None)
    at_g = _sesion(AppTest.from_function(inicio, args=(GERENTE,), default_timeout=30), GERENTE)
    at_g.run()
    assert not at_g.exception, at_g.exception
    aprobar = [b for b in at_g.button if b.label == "Aprobar"]
    assert len(aprobar) == 2
    aprobar[0].click().run()
    cots = DB.tablas["ot_cotizaciones"]
    assert sorted(c["estado"] for c in cots) == ["Aprobada", "Rechazada"]
    aprobada = next(c for c in cots if c["estado"] == "Aprobada")
    assert aprobada["decidido_por"] == "Gerente" and aprobada["decidido_en"]
    fila = _ot(ot["codigo"])
    assert fila["etapa"] == "programada" and fila["responsable"] == "tercero"

    # El tercero trabaja, termina y falta la factura
    S.mover_etapa(_ot(ot["codigo"]), "en_reparacion", ADMIN)
    modo = fake_supabase.sembrar_modos(DB)[0]["id"]
    S.cerrar_trabajo(_ot(ot["codigo"]), ADMIN, "Rebobinado del motor", "Bobinado quemado por sobrecarga", falta_factura=True,
                     sintoma="El motor no arranca y huele a quemado", modo_falla_id=modo)
    assert _ot(ot["codigo"])["etapa"] == "por_facturar" and _ot(ot["codigo"])["estado"] == "Completada"
    S.cargar_factura(_ot(ot["codigo"]), ADMIN, aprobada["monto"], "001-001-0001234")
    fila = _ot(ot["codigo"])
    assert fila["etapa"] == "cerrada" and fila["costo_factura_tercero"] == aprobada["monto"]
    tipos = [e["tipo"] for e in DB.tablas["ot_eventos"] if e["ot_id"] == fila["id"]]
    assert "aprobacion" in tipos and tipos.count("cotizacion") == 2


def test_inicio_del_coordinador_muestra_esperando_a_otros():
    _base()
    from database import ots_servicio as S
    ot = _crear_ot()
    S.mover_etapa(ot, "cotizando", ADMIN, esperando_a="Electromecánica Pérez", fecha_prometida="2020-01-01")

    def inicio(usuario):
        from views.inicio import render_inicio
        render_inicio(usuario, {}, [])
    at = _sesion(AppTest.from_function(inicio, args=(ADMIN,), default_timeout=30))
    at.run()
    assert not at.exception, at.exception
    assert any("Esperando a otros" in s.value for s in at.subheader)


def test_bitacora_con_nota():
    _base()
    ot = _crear_ot()
    at = _pantalla_ots()
    at.session_state["ot_sel_codigo"] = ot["codigo"]
    at.run()
    at.text_area[0].input("Llamé a Pérez, viene el jueves").run()
    _boton(at, "Agregar").click().run()
    assert not at.exception, at.exception
    assert any(e.get("texto") == "Llamé a Pérez, viene el jueves" for e in DB.tablas["ot_eventos"])


def test_app_completa_arranca_para_el_coordinador():
    _base()
    at = AppTest.from_file("../app.py", default_timeout=60)
    for k, v in SECRETS.items():
        at.secrets[k] = v
    at.session_state["usuario_actual"] = ADMIN
    at.run()
    assert not at.exception, at.exception
    assert any(b.label == "Nueva OT" for b in at.sidebar.button)


@pytest.mark.parametrize("etapa", ["nueva", "diagnostico", "cotizando", "por_aprobar", "esperando_repuesto",
                                   "programada", "en_reparacion", "en_prueba", "por_facturar", "cerrada"])
def test_expediente_se_ve_en_todas_las_etapas(etapa):
    _base()
    from database import ots_servicio as S
    ot = _crear_ot(maquina_parada=True, responsable="tercero", proveedor_id=7)
    S.agregar_cotizacion(ot, ADMIN, 7, "Electromecánica Pérez", 1_000_000)
    S.mover_etapa(ot, etapa, ADMIN, esperando_a="Electromecánica Pérez", fecha_prometida="2020-01-01")
    for usuario in (ADMIN, GERENTE):
        at = _pantalla_ots(usuario)
        at.session_state["ot_sel_codigo"] = ot["codigo"]
        at.run()
        assert not at.exception, (etapa, usuario["rol"], at.exception)
    if etapa == "por_aprobar":
        assert any(b.label == "Aprobar" for b in at.button)        # gerencia aprueba desde el expediente


def test_cotizaciones_de_la_ot_pasan_al_comparativo_y_vuelven_a_la_ot():
    _base()
    from database import ots_servicio as S
    ot = _crear_ot()
    S.mover_etapa(ot, "cotizando", ADMIN, esperando_a="Electromecánica Pérez")
    S.agregar_cotizacion(_ot(ot["codigo"]), ADMIN, 7, "Electromecánica Pérez", 3_500_000, plazo="5 días",
                         archivo=("cot_perez.pdf", b"%PDF-1.4 prueba", "application/pdf"))
    S.agregar_cotizacion(_ot(ot["codigo"]), ADMIN, None, "Taller Sosa", 4_200_000)

    # 1) Desde la OT: el comparativo arranca precargado (con el archivo)
    datos = S.datos_para_comparativo(_ot(ot["codigo"]), "Extrusora COEX")
    assert [c["proveedor"] for c in datos["cotis"]] == ["Electromecánica Pérez", "Taller Sosa"]
    assert datos["cotis"][0]["archivo_bytes"] == b"%PDF-1.4 prueba" and datos["cotis"][0]["ot_cotizacion_id"]

    def comparativo(usuario):
        from views.comparativo_cotizaciones import render_comparativo_cotizaciones
        render_comparativo_cotizaciones(usuario)
    at = _sesion(AppTest.from_function(comparativo, args=(ADMIN,), default_timeout=30))
    at.session_state["cmp_desde_ot"] = datos
    at.run()
    assert not at.exception, at.exception
    assert at.session_state["cmp_ot_sel"] == ot["id"]
    assert len(at.session_state["cmp_cotis"]) == 2
    assert at.text_input(key="cmp_objeto").value == "Ruido en rodamiento"

    # 2) Al enviar a Compras (con una tercera cotización agregada en el comparativo), todo vuelve a la OT
    cotis = datos["cotis"] + [{"proveedor": "Industrias Benítez", "monto": 3_900_000, "moneda": "PYG",
                               "alcance": "Incluye mano de obra", "plazo_entrega": "7 días"}]
    DB.nueva_fila("comparativos_cotizacion", {"id": 50, "codigo": "INF-2026-0001", "informe_pdf_path": "50/Informe.pdf"})
    ok, _ = S.vincular_comparativo(_ot(ot["codigo"]), 50, "INF-2026-0001", cotis, "Electromecánica Pérez", ADMIN,
                                   b"%PDF informe", "Informe_INF-2026-0001.pdf")
    cots = [c for c in DB.tablas["ot_cotizaciones"] if c["ot_id"] == ot["id"]]
    assert ok and len(cots) == 3                                   # no se duplicaron las 2 que ya estaban
    assert [c["proveedor"] for c in cots if c["recomendada"]] == ["Electromecánica Pérez"]
    assert all(c["comparativo_id"] == 50 for c in cots)
    fila = _ot(ot["codigo"])
    assert fila["etapa"] == "por_aprobar" and fila["esperando_a"] == "Gerencia"
    assert any("INF-2026-0001" in (e.get("texto") or "") and e.get("archivo_path") for e in DB.tablas["ot_eventos"])

    # 3) Gerencia ve la recomendada primero, con el informe
    def inicio(usuario):
        from views.inicio import render_inicio
        render_inicio(usuario, {}, None)
    at_g = _sesion(AppTest.from_function(inicio, args=(GERENTE,), default_timeout=30), GERENTE).run()
    assert not at_g.exception, at_g.exception
    textos = [m.value for m in at_g.markdown]
    primera = next(t for t in textos if "PYG" in t)
    assert "Electromecánica Pérez" in primera and "Recomendada" in primera


BOTONES_DE_EDICION = {"+ Nueva OT", "Lo reparo yo", "Agregar", "Guardar datos", "Guardar costos", "Guardar",
                      "Terminado: a prueba", "Enviar a gerencia", "Empezó el trabajo", "Descontar del stock"}


@pytest.mark.parametrize("etapa", ["nueva", "cotizando", "por_aprobar", "en_reparacion", "por_facturar", "cerrada"])
def test_gerencia_ve_la_ot_pero_no_la_modifica(etapa):
    _base()
    from database import ots_servicio as S
    ot = _crear_ot(maquina_parada=True, proveedor_id=7)
    S.agregar_nota(ot, "Se desarmó el reductor", ADMIN)
    S.agregar_cotizacion(ot, ADMIN, 7, "Electromecánica Pérez", 1_000_000)
    S.mover_etapa(ot, etapa, ADMIN, esperando_a="Electromecánica Pérez")
    at = _pantalla_ots(GERENTE)
    at.session_state["ot_sel_codigo"] = ot["codigo"]
    at.run()
    assert not at.exception, at.exception
    etiquetas = {b.label for b in at.button}
    assert not (etiquetas & BOTONES_DE_EDICION), etiquetas & BOTONES_DE_EDICION
    assert not [t for t in at.toggle if t.label == "Máquina parada"]
    assert not at.text_area                                         # nada para escribir...
    assert [t.label for t in at.text_input] == (["Motivo"] if etapa == "por_aprobar" else [])   # ...salvo el motivo de un rechazo
    assert any("Se desarmó el reductor" in m.value for m in at.markdown)   # pero ve la bitácora
    assert ("Aprobar" in etiquetas) == (etapa == "por_aprobar")     # y aprueba cuando le toca


def test_gerencia_ve_la_lista_sin_boton_de_nueva_ot():
    _base()
    _crear_ot()
    at = _pantalla_ots(GERENTE).run()
    assert not at.exception and not [b for b in at.button if b.label == "+ Nueva OT"]
    assert len(at.dataframe) == 1


def test_gerencia_ve_la_ficha_de_la_maquina_sin_editarla():
    _base()
    _crear_ot()

    def maquinas(lectura):
        from views.maquinas import render_maquinas
        render_maquinas(solo_lectura=lectura)
    for lectura in (True, False):
        at = _sesion(AppTest.from_function(maquinas, args=(lectura,), default_timeout=30))
        at.session_state["maq_sel_id"] = 1
        at.run()
        assert not at.exception, at.exception
        etiquetas = {b.label for b in at.button}
        pestanas = [t.label for t in at.tabs]
        if lectura:
            assert pestanas == ["Resumen", "Documentos (0)"]
            assert not {"Guardar cambios", "+ Nueva máquina", "Agregar documento"} & etiquetas
            assert not at.text_input
        else:
            assert "Datos" in pestanas and "Guardar cambios" in etiquetas


def test_app_completa_arranca_para_gerencia():
    _base()
    at = AppTest.from_file("../app.py", default_timeout=60)
    for k, v in SECRETS.items():
        at.secrets[k] = v
    at.session_state["usuario_actual"] = GERENTE
    at.run()
    assert not at.exception, at.exception
    assert not any(b.label == "Nueva OT" for b in at.sidebar.button)       # el alta rápida es del coordinador


LOGISTICA = {"id": "u3", "nombre": "Luis Caballero", "rol": "logistica"}


def _productividad(usuario, con_carga_auto):
    _base()
    from datetime import datetime, timezone, timedelta as td
    from database import cargas_db
    cargas_db.ultima.clear()
    if con_carga_auto:
        DB.nueva_fila("cargas_automaticas", {"planilla": "productividad", "automatica": True, "cargado_por": "Luis Caballero",
                                             "equipo": "PC-LUIS", "resultado": {"creados": 3, "actualizados": 1},
                                             "creado_en": (datetime.now(timezone.utc) - td(hours=2)).isoformat()})

    def app(u):
        from views.productividad import render_productividad
        render_productividad(u)
    return _sesion(AppTest.from_function(app, args=(usuario,), default_timeout=30), usuario).run()


def test_productividad_muestra_la_ultima_carga_y_apaga_la_carga_manual():
    at = _productividad(LOGISTICA, con_carga_auto=True)
    assert not at.exception, at.exception
    assert any("Última carga automática" in c.value and "3 nuevos · 1 actualizados" in c.value for c in at.caption)
    opciones = at.radio(key="prod_seccion").options
    assert "📝 Cargar turno" not in opciones and "📥 Subir planilla" in opciones


def test_productividad_sin_carga_automatica_mantiene_la_carga_manual():
    at = _productividad(LOGISTICA, con_carga_auto=False)
    assert not at.exception, at.exception
    assert "📝 Cargar turno" in at.radio(key="prod_seccion").options
    assert not any("Última carga automática" in c.value for c in at.caption)


def test_produccion_muestra_la_ultima_carga_automatica():
    _base()
    from database import cargas_db
    cargas_db.ultima.clear()
    DB.nueva_fila("cargas_automaticas", {"planilla": "planificacion", "automatica": True, "cargado_por": "Luis Caballero",
                                         "resultado": {"pedidos": 12, "desarrollos": 3}})

    def app():
        from views.produccion import render_produccion
        render_produccion({"nombre": "Ventas", "rol": "ventas"})
    at = _sesion(AppTest.from_function(app, default_timeout=30)).run()
    assert not at.exception, at.exception
    assert any("12 pedidos · 3 desarrollos" in c.value for c in at.caption)


def test_al_abrir_la_app_se_procesan_las_planillas_recibidas(tmp_path):
    _base()
    from tests.test_cargador import guardar_productividad
    from database import cargas_db
    cargas_db.hay_recibidas.clear()
    archivo = tmp_path / "p.xlsx"
    guardar_productividad(archivo, kg=777)
    ruta = "productividad/20261203T150000__Productividad.xlsx"
    DB.archivos[("planillas-entrantes", ruta)] = archivo.read_bytes()
    DB.duenos[("planillas-entrantes", ruta)] = "Luis Caballero"
    at = AppTest.from_file("../app.py", default_timeout=60)
    for k, v in SECRETS.items():
        at.secrets[k] = v
    at.session_state["usuario_actual"] = ADMIN
    at.run()
    assert not at.exception, at.exception
    assert {t["kg_producidos"] for t in DB.tablas["prod_turnos"]} == {777}
    assert DB.tablas["cargas_automaticas"][-1]["cargado_por"] == "Luis Caballero"
    assert not [k for k in DB.archivos if k[0] == "planillas-entrantes"]
