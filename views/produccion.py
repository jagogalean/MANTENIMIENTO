"""
Producción para Ventas: la Planilla de Planificación de la Producción, fácil de leer.

· Ventas (solo mira): una tarjeta corta por pedido (cliente, estado, OC, producto, avance y cuándo termina);
  al tocarla se abre todo el pedido. Fecha estimada con las demoras de planta, entregas por partes y saldos.
· Coordinador de producción (rol «planificacion») y Coordinador de mantenimiento: además cargan la planilla,
  cargan las demoras (mantenimiento / falta de materia prima) desde la tarjeta de cada pedido o desde «Demoras»,
  y deciden qué se hace con los saldos.
"""
import pandas as pd
import streamlit as st

from database import produccion_db as db
from database import produccion_demoras as DM
from database import produccion_logica as L
from views import ui

_CSS = """
<style>
.st-key-prod_vista p, .st-key-prod_vista li {font-size:1.08rem}
.st-key-prod_vista h3 {font-size:1.35rem}
.st-key-prod_vista [data-testid="stMetricValue"], .st-key-prod_vista [data-testid="stMetricValue"] p {font-size:1.9rem; font-weight:600}
.st-key-prod_vista [data-testid="stMetricLabel"] p {font-size:1rem}
</style>
"""

ORDEN_ESTADO = {L.ATRASADO: 0, L.EN_PRODUCCION: 1, L.PROGRAMADO: 2, L.SIN_FECHA: 3, L.TERMINADO: 4}


def render_produccion(usuario=None):
    usuario = usuario or st.session_state.get("usuario_actual") or {}
    puede_cargar = usuario.get("rol") in ("admin", "planificacion")
    st.markdown(_CSS, unsafe_allow_html=True)
    from database import cargas_db
    texto_auto = cargas_db.texto_ultima("planificacion")
    if texto_auto:
        st.caption(texto_auto)
    if puede_cargar:
        modo = st.segmented_control("Modo", ["Ver producción", "Demoras", "Cargar planilla"], default="Ver producción",
                                    key="prod_modo", label_visibility="collapsed") or "Ver producción"
        if modo == "Cargar planilla":
            _cargar(usuario)
            return
        if modo == "Demoras":
            _demoras(usuario)
            return
    _ver(usuario, puede_cargar)


# ----------------------------------------------------------------
# Carga (coordinador de producción)
# ----------------------------------------------------------------
def _cargar(usuario):
    ui.encabezado("Cargar planilla de producción", "Arrastrá la planilla de planificación: se revisa y, si está bien, se publica para Ventas.")
    n = st.session_state.get("prod_up_n", 0)
    archivo = st.file_uploader("Planilla de Planificación de la Producción o PROGRAMACIÓN EXTRUSIÓN (.xlsx)", type=["xlsx", "xlsm"], key=f"prod_up_{n}")
    if archivo is not None:
        try:
            datos = L.leer_planilla(archivo.getvalue())
        except ValueError as e:
            st.error(str(e))
            datos = None
        if datos:
            ahora = ui.ahora()
            st.success(f"Leída: {len(datos['pedidos']['filas'])} pedidos y {len(datos['desarrollos']['filas'])} desarrollos.")
            for a in datos["avisos"]:
                st.warning(a)
            atrasados = [L.resumen_fila(f, datos[h]["columnas"], ahora) for h in L.HOJAS for f in datos[h]["filas"]]
            atrasados = [r for r in atrasados if r["estado"] == L.ATRASADO]
            if atrasados:
                st.warning(f"{len(atrasados)} fila(s) siguen pendientes con la fecha de fin ya pasada: Ventas las verá como «Atrasado». "
                           "Si ya terminaron, poné «Finalizado» en Proceso antes de publicar.")
            for h, titulo in L.HOJAS.items():
                if datos[h]["filas"]:
                    with st.expander(f"Ver {titulo.lower()} leídos ({len(datos[h]['filas'])})"):
                        st.dataframe(_tabla(datos[h], ahora), hide_index=True, width="stretch")
            if st.button("Publicar para Ventas", type="primary", key="prod_publicar"):
                try:
                    db.publicar(datos, archivo.name, usuario.get("nombre") or "")
                except Exception as e:
                    st.error(f"No se pudo publicar: {e}. Revisá que se haya corrido sql/produccion.sql en Supabase.")
                    return
                st.session_state["prod_up_n"] = n + 1
                st.session_state["prod_flash"] = "Planilla publicada. Ventas ya ve esta versión."
                st.rerun()
    if st.session_state.get("prod_flash"):
        st.success(st.session_state.pop("prod_flash"))
    st.subheader("Publicaciones anteriores")
    try:
        hist = db.historial()
    except Exception as e:
        ui.error_amigable("No se pudo leer el historial de publicaciones.", e)
        return
    if not hist:
        ui.estado_vacio("Todavía no se publicó ninguna planilla.")
        return
    st.dataframe(pd.DataFrame([{"Fecha": L.fecha_amigable(_local(h.get("creado_en")), ui.ahora()), "Archivo": h.get("archivo"),
                                "Cargó": h.get("cargado_por"), "Pedidos": (h.get("resumen") or {}).get("pedidos"),
                                "Desarrollos": (h.get("resumen") or {}).get("desarrollos")} for h in hist]),
                 hide_index=True, width="stretch")


def _local(valor):
    """Hora de la base (UTC) -> hora de Asunción, sin zona."""
    d = L.a_datetime(str(valor).replace("Z", "+00:00")) if valor else None
    if d and d.tzinfo:
        try:
            from zoneinfo import ZoneInfo
            d = d.astimezone(ZoneInfo("America/Asuncion")).replace(tzinfo=None)
        except Exception:
            d = d.replace(tzinfo=None)
    return d


# ----------------------------------------------------------------
# Vista (Ventas)
# ----------------------------------------------------------------
def _fines_de_planilla(pub, ahora):
    fines = {}
    for h in L.HOJAS:
        hoja = (pub or {}).get(h) or {"columnas": [], "filas": []}
        for f in hoja["filas"]:
            r = L.resumen_fila(f, hoja["columnas"], ahora)
            if r.get("clave") and r.get("fin") is not None:
                fines[r["clave"]] = r["fin"]
    return fines


def _bases(demoras, ahora):
    """{id de demora: {clave de pedido: fin}} según la planilla publicada cuando se cargó cada demora."""
    versiones = [(v["id"], _local(v.get("creado_en"))) for v in db.versiones() if v.get("creado_en")]
    salida, cache = {}, {}
    for d in demoras:
        creada = _local(d.get("creado_en"))
        previas = [vid for vid, cuando in versiones if cuando and creada and cuando <= creada]
        if d.get("id") is None or not previas:
            continue
        vid = max(previas)
        if vid not in cache:
            cache[vid] = _fines_de_planilla(db.version(vid), ahora)
        salida[d["id"]] = cache[vid]
    return salida


def _enriquecer(filas, ahora, demoras, saldos, parametros, bases=None):
    """Agrega a cada resumen la fecha estimada, entrega parcial, saldo y alertas."""
    resumenes = [r for _, r in filas]
    for _, r in filas:
        a = DM.ajuste(r, demoras, ahora, bases)
        r["ajuste"] = a
        r["demorado"] = False
        if a and r["estado"] == L.ATRASADO and ahora <= a["fin_estimado"]:
            r["estado"], r["demorado"] = L.EN_PRODUCCION, True       # va tarde por una demora conocida, no «olvidado»
        r["fin_vista"] = a["fin_estimado"] if a else r["fin"]
        r["parcial"] = DM.entrega_parcial(r)
        r["saldo"] = DM.saldo_pendiente(r, resumenes, parametros)
        r["decision"] = saldos.get(r["clave"])
        r["alerta_saldo"] = DM.alerta_saldo(r, ahora, parametros)
    return filas


def _ver(usuario=None, puede_cargar=False):
    with st.container(key="prod_vista"):
        try:
            pub = db.ultima()
        except Exception as e:
            ui.error_amigable("No se pudo leer la planilla de producción.", e)
            return
        st.title("Producción")
        if not pub:
            ui.estado_vacio("Todavía no hay planilla publicada. Cuando el coordinador de producción la cargue, aparece acá.")
            return
        ahora = ui.ahora()
        publicado_en = _local(pub.get("creado_en"))
        st.caption(f"Datos de planta publicados {L.fecha_amigable(publicado_en, ahora)}"
                   + (f" por {pub['cargado_por']}" if pub.get("cargado_por") else "") + ".")
        if st.session_state.get("prod_dem_flash"):
            st.success(st.session_state.pop("prod_dem_flash"))
        demoras, saldos, parametros = db.demoras(), db.saldos(), db.parametros()
        _aviso_demoras(demoras, ahora)
        hojas = {h: pub.get(h) or {"columnas": [], "filas": []} for h in L.HOJAS}
        hoja = st.segmented_control("Hoja", [f"{t} ({len(hojas[h]['filas'])})" for h, t in L.HOJAS.items()],
                                    default=f"Pedidos ({len(hojas['pedidos']['filas'])})", key="prod_hoja",
                                    label_visibility="collapsed") or f"Pedidos ({len(hojas['pedidos']['filas'])})"
        clave = "pedidos" if hoja.startswith("Pedidos") else "desarrollos"
        datos = hojas[clave]
        filas = [(f, L.resumen_fila(f, datos["columnas"], ahora)) for f in datos["filas"]]
        if not filas:
            ui.estado_vacio("Esta hoja no tiene filas en la planilla publicada.")
            return
        _enriquecer(filas, ahora, demoras, saldos, parametros, _bases(demoras, ahora) if demoras else {})

        en_curso = [r for _, r in filas if r["estado"] != L.TERMINADO]
        m = st.columns(2)
        m[0].metric("Listo para retirar", L.kg(sum(r["disponible"] for _, r in filas)))
        m[1].metric("En producción ahora", sum(1 for r in en_curso if r["estado"] == L.EN_PRODUCCION))
        m = st.columns(2)
        m[0].metric("Programados", sum(1 for r in en_curso if r["estado"] == L.PROGRAMADO))
        m[1].metric("Atrasados", sum(1 for r in en_curso if r["estado"] == L.ATRASADO))
        sin_retirar = sum(1 for _, r in filas if r["alerta_saldo"])
        if sin_retirar:
            st.warning(f"{sin_retirar} pedido(s) con saldo listo sin retirar hace más de "
                       f"{parametros['alerta_saldo_dias']:.0f} días.", icon=":material/inventory:")

        clientes = sorted({str(r["cliente"]) for _, r in filas})
        cliente = st.selectbox("Cliente", ["Todos los clientes"] + clientes, key=f"prod_cliente_{clave}")
        cual = st.segmented_control("Mostrar", ["En curso", "Terminados", "Con alertas", "Todos"], default="En curso",
                                    key=f"prod_estado_{clave}", label_visibility="collapsed") or "En curso"
        vista = st.segmented_control("Cómo verlo", ["Tarjetas", "Tabla completa"], default="Tarjetas",
                                     key="prod_como", label_visibility="collapsed") or "Tarjetas"

        elegidas = [(f, r) for f, r in filas if cliente == "Todos los clientes" or str(r["cliente"]) == cliente]
        if cual == "En curso":
            elegidas = [(f, r) for f, r in elegidas if r["estado"] != L.TERMINADO]
        elif cual == "Terminados":
            elegidas = [(f, r) for f, r in elegidas if r["estado"] == L.TERMINADO]
        elif cual == "Con alertas":
            elegidas = [(f, r) for f, r in elegidas if _alertas(r)]
        elegidas.sort(key=lambda x: (ORDEN_ESTADO[x[1]["estado"]], x[1]["fin_vista"] or x[1]["inicio"] or ahora)
                      if x[1]["estado"] != L.TERMINADO else (9, -(x[1]["fin"] or ahora).timestamp()))
        if not elegidas:
            ui.estado_vacio("No hay filas para ese cliente con este filtro. Probá con «Todos».")
            return
        if vista == "Tabla completa":
            st.dataframe(_tabla({"columnas": datos["columnas"], "filas": [f for f, _ in elegidas]}, ahora),
                         hide_index=True, width="stretch")
            return
        for i, (fila, r) in enumerate(elegidas):
            _tarjeta(fila, r, datos["columnas"], ahora, f"{clave}_{i}", usuario, puede_cargar)


def _aviso_demoras(demoras, ahora):
    abiertas = [d for d in demoras if not d.get("fin")]
    for d in abiertas:
        desde = DM._dt(d.get("inicio"))
        st.error(f"**{ui.texto_md(d.get('maquina'))}** · {DM.CAUSAS.get(d.get('causa'), d.get('causa'))} desde "
                 f"{L.fecha_amigable(desde, ahora)} · se estima {DM.texto_horas(DM.horas_demora(d, ahora))}. "
                 "Los pedidos de esa máquina muestran la fecha corrida.", icon=":material/warning:")


def _alertas(r):
    """Etiquetas cortas para la tarjeta."""
    salida = []
    if r.get("ajuste"):
        salida.append(("orange", f"Demora {DM.texto_ajuste(r['ajuste'])}"))
        if r["ajuste"]["riesgo"]:
            salida.append(("red", "No llega a la fecha comprometida"))
    if r.get("parcial"):
        salida.append(("violet", f"Entrega por partes: retiró {L.kg(r['entregado'])}"))
    if r.get("alerta_saldo"):
        salida.append(("red", f"Saldo sin retirar hace {r['alerta_saldo']} días"))
    if r.get("saldo") and not r.get("decision"):
        salida.append(("gray", f"Saldo de {L.kg(r['saldo']['kg'])}: falta decidir"))
    return salida


def _linea_fecha(r, ahora):
    a = r.get("ajuste")
    f = lambda d: L.fecha_amigable(d, ahora)
    if a:
        motivo = DM.causas_texto(a)
        if r["estado"] == L.ATRASADO:                     # ni con la demora llegó
            return (f":red[**Tenía que terminar {f(a['fin_original'])}; por {motivo} pasó para {f(a['fin_estimado'])} "
                    "y todavía no terminó: consultá a planta**]")
        if r.get("demorado") or a["fin_original"] < ahora:
            return f":orange[**Tenía que terminar {f(a['fin_original'])}, pero por {motivo} pasó para {f(a['fin_estimado'])}**]"
        if r["estado"] == L.PROGRAMADO:
            return (f":blue[**Empieza {f(r['inicio'])} · listo {f(a['fin_estimado'])}**] "
                    f":gray[(era {f(a['fin_original'])}; se corrió por {motivo})]")
        return f":orange[**Termina {f(a['fin_estimado'])}**] :gray[(era {f(a['fin_original'])}; se corrió por {motivo})]"
    if r["estado"] == L.EN_PRODUCCION:
        return f":orange[**Termina {f(r['fin'])}**]"
    if r["estado"] == L.PROGRAMADO:
        return f":blue[**Empieza {f(r['inicio'])} · listo {f(r['fin'])}**]"
    if r["estado"] == L.ATRASADO:
        return f":red[**Tenía que terminar {f(r['fin'])}: consultá a planta**]"
    if r["estado"] == L.TERMINADO and r.get("disponible"):
        return f":green[**Listo para retirar {L.kg(r['disponible'])}**]"
    return None


def _tarjeta(fila, r, columnas, ahora, key, usuario=None, puede_cargar=False):
    """Solo lo que necesita Ventas de un vistazo; «Ver todo» abre el pedido completo."""
    with st.container(border=True):
        oc = L.texto_celda(next((c for c in columnas if L.es_columna(c, "oc", columnas)), ""), r["oc"], columnas, ahora) if r["oc"] else ""
        st.markdown(f"### {ui.texto_md(r['cliente'])}")
        st.markdown(f":{L.COLOR[r['estado']]}-badge[{r['estado']}]" + (f"  ·  OC {ui.texto_md(oc)}" if oc else "")
                    + f"  ·  {ui.texto_md(r['codigo'] or '')} {ui.texto_md(r['referencia'] or '')}")
        st.progress(float(r["avance"]), text=f"Hecho {L.kg(r['producido'])} de {L.kg(r['solicitado'])} ({r['avance'] * 100:.0f} %)")
        if linea := _linea_fecha(r, ahora):
            st.markdown(linea)
        if etiquetas := _alertas(r):
            st.markdown(" ".join(f":{c}-badge[{ui.texto_md(t)}]" for c, t in etiquetas))
        if puede_cargar and r["estado"] != L.TERMINADO:
            c1, c2 = st.columns(2)
            ver = c1.button("Ver todo el pedido", key=f"prod_ver_{key}", type="tertiary", icon=":material/open_in_full:",
                            use_container_width=True)
            if c2.button("Cargar demora", key=f"prod_dem_btn_{key}", type="tertiary", icon=":material/timer:",
                         use_container_width=True):
                dialogo_demora(r, usuario)
        else:
            ver = st.button("Ver todo el pedido", key=f"prod_ver_{key}", type="tertiary", icon=":material/open_in_full:",
                            use_container_width=True)
        if ver:
            dialogo_pedido(fila, r, columnas, usuario, puede_cargar)


def _dato(celda, titulo, valor):
    celda.markdown(f":gray[{titulo}]  \n**{valor}**")


@st.dialog("Pedido", width="large")
def dialogo_pedido(fila, r, columnas, usuario=None, puede_cargar=False):
    detalle_pedido(fila, r, columnas, ui.ahora(), usuario, puede_cargar)


def detalle_pedido(fila, r, columnas, ahora, usuario=None, puede_cargar=False):
    st.markdown(f"### {ui.texto_md(r['cliente'])}")
    st.markdown(f":{L.COLOR[r['estado']]}-badge[{r['estado']}]  ·  {ui.texto_md(r['codigo'] or '')} {ui.texto_md(r['referencia'] or '')}")
    a = r.get("ajuste")
    st.markdown("**Fechas**")
    c = st.columns(3)
    _dato(c[0], "Inicio planificado", L.fecha_amigable(r["inicio"], ahora))
    _dato(c[1], "Fin planificado", L.fecha_amigable(a["fin_original"] if a else r["fin"], ahora))
    dias = DM.dias_planificados(r)
    _dato(c[2], "Días planificados", f"{dias:g}".replace(".", ",") if dias is not None else "—")
    c = st.columns(3)
    _dato(c[0], "Fin estimado", L.fecha_amigable(a["fin_estimado"], ahora) if a else "igual al planificado")
    _dato(c[1], "Fecha comprometida", L.fecha_amigable(r.get("comprometida"), ahora, con_hora=False))
    _dato(c[2], "Terminó", L.fecha_amigable(r.get("fin_real"), ahora, con_hora=False) if r.get("fin_real") else "—")
    if a:
        porc = {causa: DM.texto_horas(h) for causa, h in a["por_causa"].items()}
        st.markdown("Días de demora: " + " · ".join(f"**{DM.CAUSAS.get(k, k)}: {v}**" for k, v in porc.items()))
        for d in a["demoras"]:
            st.caption(f"{d.get('maquina')} · {DM.CAUSAS.get(d.get('causa'))} desde {L.fecha_amigable(DM._dt(d.get('inicio')), ahora)}"
                       + (" (sigue)" if d["abierta"] else "") + (f" · {d.get('nota')}" if d.get("nota") else ""))
            if puede_cargar and d["abierta"] and d.get("id") is not None and \
                    st.button("Terminó: volvió a producir", key=f"prod_det_fin_{d['id']}_{r['clave']}", type="secondary"):
                db.cerrar_demora(d["id"], (usuario or {}).get("nombre") or "")
                st.rerun()
        if a["riesgo"]:
            st.error("Con esta demora no llega a la fecha comprometida con el cliente.")
    st.markdown("**Kilos**")
    c = st.columns(3)
    _dato(c[0], "Solicitado", L.kg(r["solicitado"]))
    _dato(c[1], "Producido", L.kg(r["producido"]))
    _dato(c[2], "Falta producir", L.kg(r["pendiente"]) if r["producido"] and r["estado"] != L.TERMINADO else
          (L.kg(r["pendiente"]) if r["pendiente"] else "—"))
    c = st.columns(3)
    _dato(c[0], "Retirado", L.kg(r["entregado"]) + (" (por partes)" if r.get("parcial") else ""))
    _dato(c[1], "Listo para retirar", L.kg(r["disponible"]))
    _dato(c[2], "Estado de entrega", ui.texto_md(r.get("estado_entrega") or "—"))
    if r.get("alerta_saldo"):
        st.warning(f"El saldo listo lleva {r['alerta_saldo']} días sin retirarse.")
    _bloque_saldo(r, usuario, puede_cargar)
    st.markdown("**Toda la planilla**")
    for i in range(0, len(columnas), 2):
        for celda, col in zip(st.columns(2), columnas[i:i + 2]):
            celda.markdown(f":gray[{ui.texto_md(col)}]  \n**{ui.texto_md(L.texto_celda(col, fila.get(col), columnas, ahora))}**")


def _bloque_saldo(r, usuario, puede_cargar):
    s, decision = r.get("saldo"), r.get("decision")
    if not s and not decision:
        return
    with st.container(border=True):
        if decision:
            texto = DM.DECISIONES.get(decision["decision"], decision["decision"])
            st.markdown(f"**Saldo de {L.kg(decision.get('kg'))}: {texto}**"
                        + (f" ({ui.texto_md(decision['destino'])})" if decision.get("destino") else ""))
            st.caption(f"Decidió {decision.get('usuario') or '—'}" + (f" · {decision['nota']}" if decision.get("nota") else ""))
            if puede_cargar and st.button("Deshacer la decisión", key=f"prod_saldo_undo_{r['clave']}", type="tertiary"):
                db.deshacer_saldo(r["clave"])
                st.rerun()
            return
        sugerido = "Pasarlo al siguiente pedido" if s["grande"] else "Darlo de baja"
        st.markdown(f"**Quedó un saldo de {L.kg(s['kg'])} sin producir** · saldo {'grande' if s['grande'] else 'chico'}: "
                    f"se sugiere **{sugerido.lower()}**.")
        sig = s.get("siguiente")
        destino = None
        if sig:
            destino = f"OC {sig.get('oc') or '—'} · {L.fecha_amigable(sig.get('inicio') or sig.get('fin'), ui.ahora())}"
            st.caption(f"Siguiente pedido del mismo producto: {destino}")
        elif s["grande"]:
            st.caption("No hay otro pedido abierto del mismo cliente y producto: se suma al próximo que entre.")
        if not puede_cargar:
            return
        c1, c2 = st.columns(2)
        if c1.button("Pasar al siguiente pedido", key=f"prod_saldo_sig_{r['clave']}", use_container_width=True,
                     type="primary" if s["grande"] else "secondary"):
            _decidir(r, "siguiente_pedido", s["kg"], usuario, destino)
        if c2.button("Dar de baja", key=f"prod_saldo_baja_{r['clave']}", use_container_width=True,
                     type="secondary" if s["grande"] else "primary"):
            _decidir(r, "baja", s["kg"], usuario, None)


def _decidir(r, decision, kg, usuario, destino):
    try:
        db.decidir_saldo(r["clave"], decision, kg, (usuario or {}).get("nombre") or "", destino)
    except db.ErrorProduccion as e:
        st.error(str(e))
        return
    st.rerun()


def _tabla(datos, ahora):
    columnas = datos["columnas"]
    df = pd.DataFrame([{c: L.texto_celda(c, f.get(c), columnas, ahora) for c in columnas} for f in datos["filas"]], columns=columnas)
    df.insert(1, "Estado", [L.resumen_fila(f, columnas, ahora)["estado"] for f in datos["filas"]])
    return df


# ----------------------------------------------------------------
# Demoras (coordinador de producción y de mantenimiento)
# ----------------------------------------------------------------
def _maquinas_y_pedidos(ahora):
    """Máquinas que aparecen en la planilla publicada y sus pedidos pendientes."""
    try:
        pub = db.ultima() or {}
    except Exception:
        pub = {}
    pedidos = []
    for h in L.HOJAS:
        hoja = pub.get(h) or {"columnas": [], "filas": []}
        pedidos += [L.resumen_fila(f, hoja["columnas"], ahora) for f in hoja["filas"]]
    pendientes = [r for r in pedidos if r["estado"] != L.TERMINADO]
    maquinas = sorted({r["maquina"] for r in pedidos if r.get("maquina")})
    return maquinas, pendientes, _local(pub.get("creado_en")) if pub else None


def _demoras(usuario):
    ui.encabezado("Demoras de planta", "Mantenimiento o falta de materia prima: corre la fecha estimada de los pedidos de la máquina.")
    ahora = ui.ahora()
    tipos = db.tipos_demora()
    if not tipos:
        st.error("Falta aplicar sql/15_produccion_demoras.sql en Supabase.")
        return
    maquinas, pendientes, publicado_en = _maquinas_y_pedidos(ahora)
    if st.session_state.get("prod_dem_flash"):
        st.success(st.session_state.pop("prod_dem_flash"))

    with st.container(border=True):
        st.subheader("Registrar una demora")
        n = st.session_state.get("prod_dem_n", 0)
        _formulario_demora(usuario, f"prod_dem_{n}", tipos, maquinas, pendientes, publicado_en, ahora)

    todas = db.demoras()
    abiertas = [d for d in todas if not d.get("fin")]
    st.subheader(f"En curso ({len(abiertas)})")
    if not abiertas:
        ui.estado_vacio("No hay demoras abiertas.")
    for d in abiertas:
        _fila_demora(d, ahora, usuario, abierta=True)
    cerradas = [d for d in todas if d.get("fin")]
    if cerradas:
        with st.expander(f"Terminadas (últimos 90 días: {len(cerradas)})"):
            for d in cerradas[:40]:
                _fila_demora(d, ahora, usuario, abierta=False)
    _configuracion()


def _formulario_demora(usuario, k, tipos, maquinas, pendientes, publicado_en, ahora, pedido_fijo=None):
    """Formulario de demora. pedido_fijo: el resumen del pedido cuando se carga desde su tarjeta."""
    from datetime import datetime as _dt
    c1, c2 = st.columns(2)
    if pedido_fijo is not None:
        maquina = pedido_fijo.get("maquina")
        if maquina:
            c1.markdown(f":gray[Máquina]  \n**{ui.texto_md(maquina)}**")
        else:
            maquina = c1.text_input("Máquina (la planilla no la trae)", key=f"{k}_maq_txt", placeholder="RFH9")
    else:
        maquina = c1.selectbox("Máquina", maquinas + ["Otra…"], key=f"{k}_maq") if maquinas else "Otra…"
        if maquina == "Otra…":
            maquina = c1.text_input("Nombre de la máquina (como en la planilla)", key=f"{k}_maq_txt", placeholder="RFH9")
    tipo = c2.selectbox("Motivo", tipos, format_func=lambda t: f"{t['nombre']} ({DM.texto_horas(t['horas'])})", key=f"{k}_tipo")
    c1, c2, c3 = st.columns(3)
    dias = c1.number_input("Demora estimada (días)", min_value=0.0, step=0.5, value=round(float(tipo["horas"]) / 24, 2),
                           key=f"{k}_dias_{tipo['id']}", help="8 horas = 0,33 días. Se puede corregir.")
    desde_f = c2.date_input("Desde el día", value=ahora.date(), key=f"{k}_fecha", format="DD/MM/YYYY")
    desde_h = c3.time_input("Hora", value=ahora.time().replace(second=0, microsecond=0), key=f"{k}_hora", step=900)
    if pedido_fijo is not None:
        alcance = st.radio("¿A qué afecta?", ["Solo este pedido", "Toda la máquina (todos sus pedidos pendientes)"],
                           key=f"{k}_alcance", horizontal=True) if pedido_fijo.get("maquina") else "Solo este pedido"
        pedido = pedido_fijo["clave"] if alcance == "Solo este pedido" else None
    else:
        de_maquina = [r for r in pendientes if maquina and r.get("maquina")
                      and DM.norm_maquina(r["maquina"]) == DM.norm_maquina(maquina)]
        opciones = [None] + [r["clave"] for r in de_maquina]
        textos = {r["clave"]: f"{r['cliente']} · OC {r['oc'] or '—'} · {r['codigo'] or ''}" for r in de_maquina}
        pedido = st.selectbox("¿Afecta a toda la máquina o a un pedido?", opciones, key=f"{k}_ped",
                              format_func=lambda c: "Toda la máquina (todos sus pedidos pendientes)" if c is None else textos[c])
    ot_id = None
    ots = [o for o in st.session_state.get("ots") or [] if o.get("maquina_parada") and o.get("estado") != "Completada"]
    if tipo["causa"] == "mantenimiento" and ots:
        ot_id = st.selectbox("OT de mantenimiento (opcional)", [None] + [o["id"] for o in ots], key=f"{k}_ot",
                             format_func=lambda i: "Sin vincular" if i is None else
                             next(f"{o['codigo']} · {str(o.get('descripcion') or '')[:60]}" for o in ots if o["id"] == i))
    nota = st.text_input("Nota (opcional)", key=f"{k}_nota", placeholder="Ej.: rodamiento del arrastre, viene de Alemania")
    horas = float(dias) * 24
    inicio = _dt.combine(desde_f, desde_h)
    if (maquina or pedido) and horas > 0:
        simulada = {"maquina": maquina or "", "causa": tipo["causa"], "horas_estimadas": horas, "inicio": inicio.isoformat(),
                    "pedido": pedido}
        afectados = [(r, DM.ajuste(r, [simulada], ahora)) for r in pendientes]
        afectados = [(r, a) for r, a in afectados if a]
        if afectados:
            st.caption(f"Corre {len(afectados)} pedido(s) {DM.texto_horas(horas)}:")
            for r, a in afectados[:8]:
                st.caption(f"· {r['cliente']} OC {r['oc'] or '—'}: {L.fecha_amigable(r['fin'], ahora)} → "
                           f"{L.fecha_amigable(a['fin_estimado'], ahora)}" + (" ⚠ pasa la fecha comprometida" if a["riesgo"] else ""))
        else:
            st.caption("No corre ningún pedido pendiente de la planilla publicada.")
    if st.button("Registrar demora", type="primary", key=f"{k}_ok", disabled=not (maquina and horas > 0)):
        try:
            db.crear_demora(maquina, tipo, horas, (usuario or {}).get("nombre") or "", inicio=inicio, pedido=pedido,
                            ot_id=ot_id, nota=nota)
        except db.ErrorProduccion as e:
            st.error(str(e))
            return
        st.session_state["prod_dem_n"] = st.session_state.get("prod_dem_n", 0) + 1
        st.session_state["prod_dem_flash"] = f"Demora registrada en {maquina}. Ventas ya ve la fecha corrida."
        st.rerun()


@st.dialog("Cargar demora", width="large")
def dialogo_demora(r, usuario):
    formulario_demora_pedido(r, usuario)


def formulario_demora_pedido(r, usuario):
    ahora = ui.ahora()
    tipos = db.tipos_demora()
    if not tipos:
        st.error("Falta aplicar sql/15_produccion_demoras.sql en Supabase.")
        return
    st.markdown(f"**{ui.texto_md(r['cliente'])}** · OC {ui.texto_md(r['oc'] or '—')} · {ui.texto_md(r['codigo'] or '')}")
    maquinas, pendientes, publicado_en = _maquinas_y_pedidos(ahora)
    _formulario_demora(usuario, f"prod_dem_ped_{st.session_state.get('prod_dem_n', 0)}", tipos, maquinas, pendientes,
                       publicado_en, ahora, pedido_fijo=r)


def _fila_demora(d, ahora, usuario, abierta):
    with st.container(border=True):
        inicio = DM._dt(d.get("inicio"))
        st.markdown(f"**{ui.texto_md(d.get('maquina'))}** · {DM.CAUSAS.get(d.get('causa'), d.get('causa'))} · "
                    + (f"estimado {DM.texto_horas(d.get('horas_estimadas'))}, lleva {DM.texto_horas(max((ahora - inicio).total_seconds() / 3600, 0))}"
                       if abierta else f"duró {DM.texto_horas(DM.horas_demora(d, ahora))}"))
        st.caption(f"Desde {L.fecha_amigable(inicio, ahora)}" + (f" hasta {L.fecha_amigable(DM._dt(d.get('fin')), ahora)}" if not abierta else "")
                   + (" · un pedido" if d.get("pedido") else " · toda la máquina")
                   + (f" · {d['nota']}" if d.get("nota") else "") + (f" · cargó {d['creado_por']}" if d.get("creado_por") else ""))
        if not abierta:
            return
        c1, c2 = st.columns([2, 1])
        if c1.button("Terminó: volvió a producir", key=f"prod_dem_fin_{d['id']}", type="primary", use_container_width=True):
            db.cerrar_demora(d["id"], (usuario or {}).get("nombre") or "")
            st.rerun()
        if c2.button("Borrar", key=f"prod_dem_del_{d['id']}", use_container_width=True, help="Si se cargó por error."):
            db.borrar_demora(d["id"])
            st.rerun()


def _configuracion():
    with st.expander("Días por motivo y avisos de saldo"):
        tipos = db.tipos_demora(solo_activos=False)
        st.caption("Cuánto suma cada motivo por defecto (se puede corregir en cada demora).")
        for t in tipos:
            c1, c2, c3 = st.columns([3, 1.2, 1])
            c1.markdown(f"{ui.texto_md(t['nombre'])}  \n:gray[{DM.CAUSAS.get(t['causa'])}]")
            dias = c2.number_input("Días", min_value=0.0, step=0.5, value=round(float(t["horas"]) / 24, 2), key=f"prod_tipo_{t['id']}",
                                   label_visibility="collapsed")
            if c3.button("Guardar", key=f"prod_tipo_ok_{t['id']}", disabled=abs(dias * 24 - float(t["horas"])) < 0.01):
                db.guardar_tipo_demora({"id": t["id"], "horas": dias * 24})
                st.rerun()
        p = db.parametros()
        st.caption("Saldo grande (se sugiere pasarlo al siguiente pedido) si llega a cualquiera de estos valores:")
        c1, c2, c3 = st.columns(3)
        pct = c1.number_input("% de lo solicitado", min_value=0.0, value=float(p["saldo_grande_pct"]), step=1.0, key="prod_par_pct")
        kg = c2.number_input("kg", min_value=0.0, value=float(p["saldo_grande_kg"]), step=50.0, key="prod_par_kg")
        dias = c3.number_input("Avisar saldo sin retirar después de (días)", min_value=0.0, value=float(p["alerta_saldo_dias"]),
                               step=1.0, key="prod_par_dias")
        if st.button("Guardar avisos", key="prod_par_ok"):
            for clave, valor in (("saldo_grande_pct", pct), ("saldo_grande_kg", kg), ("alerta_saldo_dias", dias)):
                db.guardar_parametro(clave, valor)
            st.rerun()
