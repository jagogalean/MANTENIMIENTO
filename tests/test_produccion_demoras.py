"""
Producción para Ventas: fecha estimada con demoras, entregas por partes, saldos y la tarjeta corta.
La tabla y sus permisos también se prueban en Postgres con tests/sql/test_15_produccion_demoras.sql.
"""
from datetime import datetime

import pytest

from database import produccion_demoras as DM
from database import produccion_logica as L

AHORA = datetime(2026, 12, 21, 13, 0)
COLUMNAS = ["Fecha comprometida de entrega", "Fecha planificada de inicio", "Fecha planificada de fin", "Fecha de finalización real",
            "Proceso", "FECHA DE ENVIO S/ REMISION", "N°  OC", "Codigo", "OP", "Cliente", "Referencia", "KG Solicitado",
            "Total KG Producido", "Saldo Pendiente a Producir", "KG Entregado al cliente", "Saldo Prod. disponible para entrega",
            "Estado de entrega", "MAQUINA"]


def _fila(**k):
    base = {"Cliente": "MEGAPACK", "N°  OC": 1744, "Codigo": "BLB29EibM", "Referencia": "710.6.600", "OP": 1801, "MAQUINA": "RFH9",
            "KG Solicitado": 2000, "Total KG Producido": 0, "Proceso": "Pendiente",
            "Fecha planificada de inicio": "2026-12-21T06:00:00", "Fecha planificada de fin": "2026-12-22T10:13:00",
            "Fecha comprometida de entrega": "2026-12-24T00:00:00"}
    return {c: None for c in COLUMNAS} | base | k


def _fila_vigente(**k):
    """Pedido que todavía no terminó según el reloj real (las pantallas usan ui.ahora())."""
    from datetime import timedelta
    hoy = datetime.now().replace(hour=6, minute=0, second=0, microsecond=0)
    return _fila(**{"Fecha planificada de inicio": hoy.isoformat(),
                    "Fecha planificada de fin": (hoy + timedelta(days=2)).isoformat(),
                    "Fecha comprometida de entrega": (hoy + timedelta(days=4)).isoformat()} | k)


def _r(**k):
    return L.resumen_fila(_fila(**k), COLUMNAS, AHORA)


def _demora(**k):
    return {"id": 1, "maquina": "RFH9", "causa": "mantenimiento", "horas_estimadas": 72, "inicio": "2026-12-21T08:00:00",
            "fin": None, "pedido": None} | k


def test_resumen_trae_maquina_comprometida_y_clave():
    r = _r()
    assert r["maquina"] == "RFH9" and r["comprometida"] == datetime(2026, 12, 24) and r["clave"] == "op:1801"
    assert L.clave_pedido(None, 1744.0, "BLB29EibM", "MEGAPACK") == "oc:1744|blb29eibm|megapack"


def test_falta_repuesto_corre_tres_dias_la_maquina():
    a = DM.ajuste(_r(), [_demora()], AHORA)
    assert a["horas"] == 72 and a["fin_estimado"] == datetime(2026, 12, 25, 10, 13)
    assert a["riesgo"]                                         # se pasa del 24/12 comprometido
    assert DM.texto_ajuste(a) == "+3 días por mantenimiento"


def test_demora_de_otra_maquina_o_posterior_al_fin_no_afecta():
    assert DM.ajuste(_r(), [_demora(maquina="CIOLA")], AHORA) is None
    assert DM.ajuste(_r(), [_demora(inicio="2026-12-23T00:00:00")], AHORA) is None
    assert DM.ajuste(_r(Proceso="Finalizado"), [_demora()], AHORA) is None
    # demora de un pedido puntual
    assert DM.ajuste(_r(), [_demora(pedido="op:9999")], AHORA) is None
    assert DM.ajuste(_r(), [_demora(pedido="op:1801", maquina="otra")], AHORA)["horas"] == 72


def test_suma_causas():
    demoras = [_demora(), _demora(id=2, causa="materia_prima", horas_estimadas=120, inicio="2026-12-21T09:00:00")]
    a = DM.ajuste(_r(), demoras, AHORA)
    assert a["por_causa"] == {"mantenimiento": 72, "materia_prima": 120}
    assert DM.texto_ajuste(a) == "+3 días por mantenimiento · +5 días por falta de materia prima"
    assert DM.causas_texto(a) == "mantenimiento y falta de materia prima"


def test_demora_abierta_que_se_pasa_de_lo_estimado_cuenta_lo_real():
    d = _demora(horas_estimadas=8, inicio="2026-12-21T01:00:00")         # ya lleva 12 h
    assert DM.horas_demora(d, AHORA) == 12
    assert DM.ajuste(_r(), [d], AHORA)["horas"] == 12                     # y sigue sumando mientras no vuelva a producir
    assert DM.texto_horas(8) == "8 h" and DM.texto_horas(36) == "1,5 días" and DM.texto_horas(24) == "1 día"


def test_demora_que_ya_paso_sigue_corriendo_la_fecha_hasta_que_la_planilla_cambie():
    """La planilla se republica sola con la misma fecha: la demora no se pierde aunque ya hayan pasado sus días."""
    ahora = datetime(2026, 12, 28, 10, 57)
    d = _demora(horas_estimadas=48, inicio="2026-12-21T08:00:00", fin="2026-12-23T08:00:00", creado_en="2026-12-21T12:00:00")
    bases = {1: {"op:1801": datetime(2026, 12, 22, 10, 13)}}             # fin cuando se cargó la demora
    r = L.resumen_fila(_fila(), COLUMNAS, ahora)
    a = DM.ajuste(r, [d], ahora, bases)
    assert a["fin_original"] == datetime(2026, 12, 22, 10, 13) and a["fin_estimado"] == datetime(2026, 12, 24, 10, 13)
    assert DM.texto_ajuste(a) == "+2 días por mantenimiento"
    # Luis pone una fecha nueva en la planilla (29/12): manda la planilla y no se suma dos veces
    nueva = L.resumen_fila(_fila(**{"Fecha planificada de fin": "2026-12-29T10:00:00"}), COLUMNAS, ahora)
    assert DM.ajuste(nueva, [d], ahora, bases) is None
    # corrió solo un día: falta el otro día de la demora
    un_dia = L.resumen_fila(_fila(**{"Fecha planificada de fin": "2026-12-23T10:13:00"}), COLUMNAS, ahora)
    a = DM.ajuste(un_dia, [d], ahora, bases)
    assert a["horas"] == 24 and a["fin_estimado"] == datetime(2026, 12, 24, 10, 13)


def test_sin_produccion_no_cuentan_sabado_ni_domingo():
    jueves = datetime(2026, 12, 24, 10, 0)
    assert DM.sumar_horas(jueves, 72) == datetime(2026, 12, 29, 10, 0)              # jue -> mar (salta sáb. y dom.)
    assert DM.sumar_horas(jueves, 72, habiles=False) == datetime(2026, 12, 27, 10, 0)
    assert DM.sumar_horas(datetime(2026, 12, 26, 9, 0), 24) == datetime(2026, 12, 29, 0, 0)   # cargada en sábado
    ahora = datetime(2026, 12, 23, 12, 0)
    programado = L.resumen_fila(_fila(**{"Fecha planificada de inicio": "2026-12-23T18:00:00",
                                         "Fecha planificada de fin": "2026-12-24T10:00:00"}), COLUMNAS, ahora)
    a = DM.ajuste(programado, [_demora(inicio="2026-12-23T08:00:00", horas_estimadas=72)], ahora)
    assert a["fin_estimado"] == datetime(2026, 12, 29, 10, 0)
    # ya se está produciendo: la planta trabaja el fin de semana y cuentan los días corridos
    en_maquina = L.resumen_fila(_fila(**{"Fecha planificada de inicio": "2026-12-23T06:00:00", "Fecha planificada de fin": "2026-12-24T10:00:00",
                                         "Total KG Producido": 500}), COLUMNAS, ahora)
    a = DM.ajuste(en_maquina, [_demora(inicio="2026-12-23T08:00:00", horas_estimadas=72)], ahora)
    assert a["fin_estimado"] == datetime(2026, 12, 27, 10, 0)


def test_pedido_atrasado_con_demora_nueva_se_corre_desde_la_demora():
    ahora = datetime(2026, 12, 28, 10, 0)
    r = L.resumen_fila(_fila(), COLUMNAS, ahora)                          # tenía que terminar el 22/12
    a = DM.ajuste(r, [_demora(inicio="2026-12-28T08:00:00", horas_estimadas=24)], ahora)
    assert a["fin_estimado"] == datetime(2026, 12, 29, 8, 0) and a["fin_original"] == datetime(2026, 12, 22, 10, 13)
    assert DM.ajuste(r, [_demora(inicio="2026-12-30T08:00:00")], ahora) is None     # demora futura, sin efecto todavía


def test_entrega_parcial_saldo_y_alerta():
    parcial = _r(**{"Total KG Producido": 1500, "KG Entregado al cliente": 800, "Saldo Prod. disponible para entrega": 700,
                    "Fecha de finalización real": "2026-12-17T00:00:00"})
    assert DM.entrega_parcial(parcial)
    assert DM.alerta_saldo(parcial, AHORA) == 4                           # listo desde el 17 y no lo retira
    assert DM.alerta_saldo(parcial, AHORA, {"alerta_saldo_dias": 5}) is None
    assert not DM.entrega_parcial(_r(**{"KG Entregado al cliente": 2000}))

    chico = _r(Proceso="Finalizado", **{"Total KG Producido": 1950})
    s = DM.saldo_pendiente(chico, [chico])
    assert s["kg"] == 50 and not s["grande"] and s["sugerencia"] == "baja"

    grande = _r(Proceso="Finalizado", **{"Total KG Producido": 1512.8})
    siguiente = _r(OP=1850, **{"N°  OC": 1800, "Fecha planificada de inicio": "2026-12-28T06:00:00",
                              "Fecha planificada de fin": "2026-12-29T06:00:00"})
    s = DM.saldo_pendiente(grande, [grande, siguiente])
    assert s["grande"] and s["sugerencia"] == "siguiente_pedido" and s["siguiente"]["oc"] == 1800
    assert DM.saldo_pendiente(_r(), [_r()]) is None                      # no terminado: todavía no hay saldo


def test_maquina_normalizada():
    assert DM.norm_maquina("CARNEVALLI 1 (EXT4)") == DM.norm_maquina("Carnevalli 1") == "carnevalli1"


# ------------------------------------------------------------------
# Pantallas
# ------------------------------------------------------------------
st = pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

from tests.test_pantallas import DB, SECRETS  # noqa: E402

VENTAS = {"id": "u5", "nombre": "Ventas", "rol": "ventas"}
PLANIF = {"id": "u6", "nombre": "Luis", "rol": "planificacion"}


def _publicar(*filas):
    DB.tablas.clear()
    from datetime import timedelta, timezone
    publicado = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
    DB.nueva_fila("produccion_planillas", {"archivo": "Plan.xlsx", "cargado_por": "Luis", "creado_en": publicado,
                                           "pedidos": {"columnas": COLUMNAS, "filas": list(filas)},
                                           "desarrollos": {"columnas": [], "filas": []}})
    for i, (n, causa, h, orden) in enumerate([("Mantenimiento: se repara en planta", "mantenimiento", 8, 1),
                                              ("Mantenimiento: falta repuesto", "mantenimiento", 72, 2),
                                              ("Mantenimiento: repuesto importado (Alemania)", "mantenimiento", 360, 3),
                                              ("Falta de materia prima", "materia_prima", 120, 4)], start=1):
        DB.nueva_fila("tipos_demora", {"id": i, "nombre": n, "causa": causa, "horas": h, "orden": orden, "activo": True})
    from database import produccion_db as db
    for f in (db.ultima, db.demoras, db.saldos, db.parametros, db.tipos_demora):
        f.clear()


def _app(usuario):
    def app(usuario):
        from views.produccion import render_produccion
        render_produccion(usuario)
    at = AppTest.from_function(app, args=(usuario,), default_timeout=60)
    for k, v in SECRETS.items():
        at.secrets[k] = v
    return at


def test_tarjeta_corta_para_ventas_con_demora():
    _publicar(_fila(**{"Fecha planificada de inicio": "2026-12-01T06:00:00", "Fecha planificada de fin": "2027-01-10T10:13:00"}))
    from views import ui
    DB.nueva_fila("demoras_produccion", _demora(inicio=(ui.ahora().replace(microsecond=0) - __import__("datetime").timedelta(hours=1)).isoformat()))
    at = _app(VENTAS)
    at.run()
    assert not at.exception, at.exception
    textos = " ".join(m.value for m in at.markdown)
    assert "MEGAPACK" in textos and "OC 1744" in textos and "BLB29EibM" in textos
    assert "3 días por mantenimiento" in textos and "No llega a la fecha comprometida" in textos
    assert "Saldo Pendiente a Producir" not in textos                     # el detalle completo no está en la tarjeta
    assert any(b.label == "Ver todo el pedido" for b in at.button)
    assert any("RFH9" in e.value for e in at.error)                       # aviso de máquina demorada
    assert not any(b.label in ("Registrar demora", "Cargar demora") for b in at.button)    # Ventas no carga demoras


def test_detalle_del_pedido_y_decision_del_saldo():
    fila = _fila(Proceso="Finalizado", **{"Total KG Producido": 1512.8, "Fecha de finalización real": "2026-12-15T00:00:00"})
    _publicar(fila)

    def app(fila):
        from datetime import datetime
        from database import produccion_demoras as DM
        from database import produccion_logica as L
        from tests.test_produccion_demoras import COLUMNAS
        from views import produccion as V
        ahora = datetime(2026, 12, 21, 13, 0)
        r = L.resumen_fila(fila, COLUMNAS, ahora)
        V._enriquecer([(fila, r)], ahora, [], {}, DM.PARAMETROS)
        V.detalle_pedido(fila, r, COLUMNAS, ahora, {"nombre": "Luis"}, True)

    at = AppTest.from_function(app, args=(fila,), default_timeout=60)
    for k, v in SECRETS.items():
        at.secrets[k] = v
    at.run()
    assert not at.exception, at.exception
    textos = " ".join(m.value for m in at.markdown)
    assert "Quedó un saldo de 487,2 kg sin producir" in textos and "grande" in textos
    assert "Saldo Pendiente a Producir" in textos                          # toda la planilla en el detalle
    next(b for b in at.button if b.label == "Dar de baja").click()
    at.run()
    assert DB.tablas["saldos_produccion"][0]["decision"] == "baja"
    assert DB.tablas["saldos_produccion"][0]["clave"] == "op:1801"


def test_planificacion_registra_y_cierra_una_demora():
    _publicar(_fila_vigente())
    at = _app(PLANIF)
    at.run()
    at.segmented_control(key="prod_modo").set_value("Demoras")
    at.run()
    assert not at.exception, at.exception
    at.selectbox(key="prod_dem_0_tipo").set_value(at.selectbox(key="prod_dem_0_tipo").options[1] and
                                                  DB.tablas["tipos_demora"][1])
    at.run()
    assert not at.exception, at.exception
    assert any("Corre 1 pedido(s) 3 días" in c.value for c in at.caption)
    next(b for b in at.button if b.label == "Registrar demora").click()
    at.run()
    assert not at.exception, at.exception
    d = DB.tablas["demoras_produccion"][0]
    assert d["maquina"] == "RFH9" and d["horas_estimadas"] == 72 and d["causa"] == "mantenimiento" and d["creado_por"] == "Luis"
    next(b for b in at.button if b.label == "Terminó: volvió a producir").click()
    at.run()
    assert DB.tablas["demoras_produccion"][0]["fin"]


def test_cargar_demora_desde_la_tarjeta_del_pedido():
    _publicar(_fila_vigente(), _fila_vigente(OP=1802, **{"N°  OC": 1745}))
    at = _app(PLANIF)
    at.run()
    assert not at.exception, at.exception
    assert sum(b.label == "Cargar demora" for b in at.button) == 2

    def app(fila):
        from database import produccion_logica as L
        from tests.test_produccion_demoras import COLUMNAS
        from views import produccion as V
        from views import ui
        r = L.resumen_fila(fila, COLUMNAS, ui.ahora())
        V.formulario_demora_pedido(r, {"nombre": "Javier"})

    at = AppTest.from_function(app, args=(_fila_vigente(),), default_timeout=60)
    for k, v in SECRETS.items():
        at.secrets[k] = v
    at.run()
    assert not at.exception, at.exception
    k = "prod_dem_ped_0"
    at.selectbox(key=f"{k}_tipo").set_value(DB.tablas["tipos_demora"][3])            # falta de materia prima
    at.run()
    assert any("Corre 1 pedido(s) 5 días" in c.value for c in at.caption)           # solo este pedido
    at.radio(key=f"{k}_alcance").set_value("Toda la máquina (todos sus pedidos pendientes)")
    at.run()
    assert any("Corre 2 pedido(s) 5 días" in c.value for c in at.caption)
    at.radio(key=f"{k}_alcance").set_value("Solo este pedido")
    at.run()
    next(b for b in at.button if b.label == "Registrar demora").click()
    at.run()
    d = DB.tablas["demoras_produccion"][0]
    assert d["pedido"] == "op:1801" and d["causa"] == "materia_prima" and d["horas_estimadas"] == 120 and d["creado_por"] == "Javier"


def test_tarjeta_atrasada_dice_por_que_y_la_fecha_nueva_aunque_la_planilla_se_republique():
    """Caso real: pedido que tenía que terminar hace días, demora ya terminada, y la planilla subida de nuevo sola."""
    from datetime import timedelta, timezone

    from views import ui
    ahora = ui.ahora().replace(second=0, microsecond=0)
    fin = (ahora - timedelta(days=3)).replace(hour=19, minute=33)
    fila = _fila(**{"Fecha planificada de inicio": (fin - timedelta(days=2)).isoformat(), "Fecha planificada de fin": fin.isoformat(),
                    "Fecha comprometida de entrega": (ahora + timedelta(days=10)).isoformat()})
    _publicar(fila)
    utc = datetime.now(timezone.utc)
    DB.tablas["produccion_planillas"][0]["creado_en"] = (utc - timedelta(days=5)).isoformat()      # la planilla de antes
    DB.nueva_fila("produccion_planillas", {"archivo": "Plan.xlsx", "cargado_por": "Luis (automático)",   # se volvió a subir igual
                                           "creado_en": (utc - timedelta(minutes=3)).isoformat(),
                                           "pedidos": {"columnas": COLUMNAS, "filas": [fila]},
                                           "desarrollos": {"columnas": [], "filas": []}})
    DB.nueva_fila("demoras_produccion", _demora(inicio=(fin - timedelta(days=1)).isoformat(), horas_estimadas=120,
                                                fin=(fin + timedelta(days=4)).isoformat(),
                                                creado_en=(utc - timedelta(days=4)).isoformat()))
    from database import produccion_db as db
    db.versiones.clear()
    db.version.clear()
    at = _app(VENTAS)
    at.run()
    assert not at.exception, at.exception
    textos = " ".join(m.value for m in at.markdown)
    nuevo = L.fecha_amigable(DM.sumar_horas(fin, 120), ahora)              # no se estaba produciendo: sin sáb. ni dom.
    assert f"Tenía que terminar {L.fecha_amigable(fin, ahora)}, pero por mantenimiento pasó para {nuevo}" in textos, textos
    assert "5 días por mantenimiento" in textos and "consultá a planta" not in textos
