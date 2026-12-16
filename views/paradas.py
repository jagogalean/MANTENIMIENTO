"""
Paradas programadas (TPM, fin de año, cambio de filtros…) y Acuerdo de parada.

- Backlog de la parada agrupado por máquina, con filtros e indicadores.
- Acuerdo en tres bloques (PLANIFICADO, AUTÓNOMO, SEGURIDAD) donde se marca el OK.
- Insumos: repuestos reservados y faltantes, con alerta de demora de compra y solicitud de compra precargada.
- Gantt, Excel y PDF del acuerdo (A3 apaisado) para imprimir y firmar.
- Iniciar (genera las OTs en bloque), cerrar con reporte y pasar lo no realizado a la próxima parada.
- dialogo_diferir(): el botón «Diferir a parada» de OTs, avisos QR y pasos del preventivo.
"""
from datetime import datetime, timedelta

import streamlit as st

from database import arbol as A
from database import paradas as P
from database import paradas_db as D
from database import stock as K
from views import ui

MOTIVOS = ["Hay que parar la máquina", "No hay tiempo en producción", "Falta el repuesto", "Lo hace un tercero",
           "Requiere varias personas", "Otro"]


# ------------------------------------------------------------------
# Utilidades
# ------------------------------------------------------------------
def _nombre(usuario):
    return (usuario or {}).get("nombre") or (usuario or {}).get("email") or None


def _arbol():
    return A.Arbol(st.session_state.get("maquinas", []))


def _planes():
    planes = st.session_state.get("planes")
    if planes is None:
        try:
            from database.conection import get_planes
            planes = st.session_state["planes"] = get_planes() or []
        except Exception:
            planes = []
    return planes


def _codigos_ot():
    return {o.get("id"): o.get("codigo") for o in st.session_state.get("ots", [])}


def _flash(mensaje):
    st.session_state["paradas_mensaje"] = mensaje
    st.rerun()


def _ejecutar(funcion, ok_msg, *args, **kwargs):
    """Corre una operación de la base y muestra el error en lenguaje llano si falla."""
    try:
        resultado = funcion(*args, **kwargs)
    except D.ErrorParada as e:
        st.error(str(e))
        return None
    except Exception as e:
        ui.error_amigable("No se pudo guardar el cambio.", e)
        return None
    _flash(ok_msg(resultado) if callable(ok_msg) else ok_msg)
    return resultado


def _etiqueta_parada(p):
    return f"{P.titulo_parada(p)} · {p.get('estado')}"


def _opciones_repuestos(repuestos):
    """{etiqueta: id} para elegir repuestos del stock (con lo disponible a la vista)."""
    salida = {}
    for r in sorted(repuestos, key=lambda r: str(r.get("nombre") or "").casefold()):
        etiqueta = f"{r.get('nombre')} · {r.get('codigo_interno') or '—'} · disp. {K.disponible(r)}"
        if etiqueta in salida:
            etiqueta += f" #{r.get('id')}"
        salida[etiqueta] = r.get("id")
    return salida


def _repuestos_de_tabla(filas, mapa):
    """Filas del editor (Repuesto / Texto libre / Cantidad) → lista para la base."""
    salida = []
    for f in filas or []:
        cantidad = int(f.get("Cantidad") or 0)
        if cantidad <= 0:
            continue
        rid = mapa.get(f.get("Repuesto"))
        texto = str(f.get("No codificado") or "").strip()
        if rid:
            salida.append({"repuesto_id": rid, "cantidad": cantidad})
        elif texto:
            salida.append({"texto": texto, "cantidad": cantidad})
    return salida


def _editor_repuestos(key, repuestos):
    mapa = _opciones_repuestos(repuestos)
    filas = st.data_editor(
        [{"Repuesto": None, "No codificado": "", "Cantidad": 1}], key=key, num_rows="dynamic", use_container_width=True,
        column_config={
            "Repuesto": st.column_config.SelectboxColumn("Repuesto del stock", options=list(mapa), width="large"),
            "No codificado": st.column_config.TextColumn("O escribilo si no está codificado"),
            "Cantidad": st.column_config.NumberColumn("Cantidad", min_value=1, step=1),
        })
    return _repuestos_de_tabla(filas, mapa)


# ------------------------------------------------------------------
# «Diferir a parada» (OT, aviso QR, paso del preventivo)
# ------------------------------------------------------------------
@st.dialog("Diferir a parada", width="large")
def dialogo_diferir(origen_tipo, origen_id, descripcion, activo_id, usuario):
    hoy = ui.hoy()
    try:
        paradas = D.paradas()
    except Exception as e:
        ui.error_amigable("No se pudieron leer las paradas (¿falta aplicar sql/10_paradas.sql?).", e)
        return
    opciones = P.opciones_destino(paradas, hoy)
    if not opciones:
        st.warning("No hay ninguna parada abierta. Creala en **Trabajo → Paradas** y volvé a intentar.")
        return
    proxima = P.proxima_abierta(paradas, hoy) or opciones[0]
    ids = [p["id"] for p in opciones]
    por_id = {p["id"]: p for p in opciones}
    st.caption(f"Se difiere: **{P.ORIGENES.get(origen_tipo, origen_tipo)}**. Queda en el backlog de la parada; "
               "los repuestos que hay en stock se reservan para ella.")
    parada_id = st.selectbox("Parada *", ids, index=ids.index(proxima["id"]), format_func=lambda i: _etiqueta_parada(por_id[i]),
                             key="dif_parada")
    texto = st.text_area("Trabajo a hacer *", value=descripcion or "", key="dif_texto", height=80)
    c1, c2 = st.columns(2)
    motivo = c1.selectbox("¿Por qué se difiere?", MOTIVOS, key="dif_motivo")
    detalle = c2.text_input("Detalle del motivo", key="dif_detalle")
    from views.selector_activo import selector_activo
    activo = selector_activo(key="dif_activo", valor=activo_id)
    c1, c2, c3, c4 = st.columns(4)
    prioridad = c1.selectbox("Prioridad", P.PRIORIDADES, index=1, format_func=P.NOMBRE_PRIORIDAD.get, key="dif_prio")
    bloque = c2.selectbox("Bloque", P.BLOQUES, key="dif_bloque")
    duracion = c3.number_input("Duración estimada (h)", min_value=0.0, step=0.5, value=2.0, key="dif_dur")
    especialidad = c4.selectbox("Especialidad", [None] + P.ESPECIALIDADES, key="dif_esp",
                                format_func=lambda e: e or "—")
    st.markdown("**Repuestos necesarios**")
    reps = _editor_repuestos("dif_reps", st.session_state.get("repuestos", []))
    if st.button("Diferir a la parada", type="primary", icon=":material/event_busy:", use_container_width=True):
        if not texto.strip():
            st.error("Escribí qué hay que hacer.")
            return
        motivo_txt = motivo + (f": {detalle.strip()}" if detalle.strip() else "")
        try:
            r = D.diferir(parada_id, origen_tipo, origen_id, texto.strip(), motivo=motivo_txt, activo_id=activo,
                          prioridad=prioridad, bloque=bloque, duracion_h=duracion or None, especialidad=especialidad,
                          repuestos=reps, usuario=_nombre(usuario))
        except D.ErrorParada as e:
            st.error(str(e))
            return
        except Exception as e:
            ui.error_amigable("No se pudo diferir a la parada.", e)
            return
        partes = [f"Diferido a «{(r or {}).get('parada', por_id[parada_id]['nombre'])}»."]
        if (r or {}).get("reservados"):
            partes.append(f"{r['reservados']} repuesto(s) reservados.")
        if (r or {}).get("faltan"):
            partes.append(f"Faltan {r['faltan']}: pedilos desde la pestaña Insumos de la parada.")
        st.session_state["ots_mensaje"] = " ".join(partes)
        st.session_state["paradas_mensaje"] = " ".join(partes)
        st.rerun()


def item_activo_de(origen_tipo, origen_id):
    """El trabajo de parada (pendiente) de una OT / aviso / paso, o None."""
    try:
        return next((i for i in D.items() if i.get("origen_tipo") == origen_tipo and i.get("origen_id") == origen_id
                     and i.get("estado") in P.ACTIVOS), None)
    except Exception:
        return None


# ------------------------------------------------------------------
# Crear / cerrar parada
# ------------------------------------------------------------------
@st.dialog("Nueva parada", width="large")
def _dialogo_nueva(usuario):
    arbol = _arbol()
    tipos = [t for t in D.tipos() if t.get("activo") is not False]
    if not tipos:
        st.warning("No hay tipos de parada cargados.")
        return
    nombres = [t["nombre"] for t in tipos]
    aclara = {t["nombre"]: t.get("requiere_aclaracion") for t in tipos}
    c1, c2 = st.columns(2)
    tipo = c1.selectbox("Tipo de parada *", nombres, key="np_tipo")
    raices = arbol.raices(solo_activos=True)
    linea = c2.selectbox("Línea / máquina *", raices, format_func=arbol.etiqueta, key="np_linea",
                         index=0 if raices else None)
    aclaracion = st.text_input("Aclaración del motivo *" if aclara.get(tipo) else "Aclaración (opcional)", key="np_acl")
    c1, c2, c3 = st.columns(3)
    fecha = c1.date_input("Fecha *", value=ui.hoy(), format="DD/MM/YYYY", key="np_fecha")
    hora = c2.time_input("Hora de inicio", value=datetime.strptime("06:00", "%H:%M").time(), key="np_hora", step=1800)
    opciones_dur = [f"{h} h" for h in P.DURACIONES] + ["Más de 12 h"]
    dur_txt = c3.selectbox("Duración estimada", opciones_dur, index=2, key="np_dur")
    duracion = float(dur_txt.split()[0]) if dur_txt != "Más de 12 h" else st.number_input(
        "¿Cuántas horas?", min_value=12.5, value=24.0, step=1.0, key="np_dur_libre")
    sugerido = f"{tipo.split(' ')[0]} {arbol.nombre(linea) if linea else ''} {fecha:%m/%Y}".strip()
    nombre = st.text_input("Nombre *", value=sugerido, key=f"np_nombre_{tipo}_{linea}_{fecha}")
    notas = st.text_area("Notas", key="np_notas", height=68)
    a_mano, tocan, no_tocan = P.tareas_fijas_previstas(D.plantillas(), _planes(), tipo, linea, fecha)
    if a_mano or tocan or no_tocan:
        partes = [f"{a_mano} tarea(s) fija(s)"] if a_mano else []
        if tocan:
            partes.append(f"{tocan} preventivo(s) que vencen para esa fecha")
        st.caption(f"Se cargan solas {' y '.join(partes) or 'ninguna tarea'} de «{tipo}». "
                   + (f"Otros {no_tocan} preventivo(s) de este tipo todavía no vencen y no entran. " if no_tocan else "")
                   + "Después las podés editar.")
    if st.button("Crear parada", type="primary", use_container_width=True):
        if aclara.get(tipo) and not aclaracion.strip():
            st.error("Para este tipo de parada hay que aclarar el motivo.")
            return
        try:
            r = D.crear_parada(nombre.strip(), tipo, fecha, hora.strftime("%H:%M"), duracion, linea, aclaracion, notas,
                               _nombre(usuario))
        except D.ErrorParada as e:
            st.error(str(e))
            return
        st.session_state["parada_sel_id"] = (r or {}).get("parada_id")
        _flash(f"Parada creada{' con ' + str(r['tareas_fijas']) + ' tarea(s) fija(s)' if (r or {}).get('tareas_fijas') else ''}"
               + (f" ({r['preventivos']} del plan preventivo)" if (r or {}).get("preventivos") else "") + ".")


@st.dialog("Cerrar parada", width="large")
def _dialogo_cerrar(parada, items, paradas, usuario):
    r = P.reporte_cierre(items)
    pendientes = [i for i in items if i.get("estado") in P.ACTIVOS]
    st.markdown(f"**{len(r['realizados'])}** realizados · **{len(pendientes)}** quedan como **no realizados**.")
    if pendientes:
        st.caption("Pendientes: " + "; ".join(ui.texto_md(i.get("descripcion"))[:60] for i in pendientes[:8])
                   + ("…" if len(pendientes) > 8 else ""))
    ahora = ui.ahora()
    c1, c2 = st.columns(2)
    f = c1.date_input("Fin real", value=ahora.date(), format="DD/MM/YYYY", key="cp_fecha")
    h = c2.time_input("Hora de fin", value=ahora.time().replace(second=0, microsecond=0), key="cp_hora")
    destinos = [p for p in P.opciones_destino(paradas, ui.hoy()) if p["id"] != parada["id"]]
    mover = None
    if pendientes and destinos:
        por_id = {p["id"]: p for p in destinos}
        mover = st.selectbox("Pasar los no realizados a", [None] + list(por_id), key="cp_mover",
                             format_func=lambda i: "No pasarlos ahora (se liberan sus reservas)" if i is None
                             else _etiqueta_parada(por_id[i]))
    if st.button("Cerrar la parada", type="primary", use_container_width=True):
        _ejecutar(D.cerrar, lambda x: f"Parada cerrada: {x.get('realizados', 0)} realizados, {x.get('no_realizados', 0)} "
                  f"no realizados" + (f", {x['movidos']} pasados a la próxima" if x.get("movidos") else "")
                  + (f". {x['planes_avanzados']} preventivo(s) avanzaron su próxima fecha" if x.get("planes_avanzados") else "")
                  + (f". ⚠️ {x['planes_con_error']} preventivo(s) no se pudieron completar: revisá sus OTs"
                     if x.get("planes_con_error") else "") + ".",
                  parada["id"], _nombre(usuario), datetime.combine(f, h), mover)


# ------------------------------------------------------------------
# Encabezado y acciones de la parada
# ------------------------------------------------------------------
def _encabezado(parada, items, reps, arbol, paradas, admin, usuario):
    ini = P.inicio_parada(parada)
    color = {"Planificación": "gray", "Confirmada": "blue", "En curso": "orange", "Cerrada": "green"}[parada.get("estado")]
    linea = arbol.nombre(parada.get("linea_id")) if parada.get("linea_id") in arbol.nodos else "—"
    st.markdown(f":{color}-badge[{parada.get('estado')}] **{ui.texto_md(P.tipo_texto(parada))}** · "
                f"{ini:%d/%m/%Y} desde las {ini:%H:%M} · {P.texto_duracion(parada.get('duracion_h'))} · "
                f"Línea: **{ui.texto_md(linea)}**")
    if parada.get("notas"):
        st.caption(ui.texto_md(parada["notas"]))
    ind = P.indicadores(items, reps)
    k = st.columns(5)
    k[0].metric("Trabajos", ind["trabajos"], help=f"{ind['realizados']} realizados")
    k[1].metric("Horas estimadas", f"{ind['horas']:g} h")
    k[2].metric("Costo estimado", ui.formato_gs(ind["costo_gs"]))
    k[3].metric("Costo en USD", f"USD {ind['costo_usd']:,.0f}".replace(",", "."))
    k[4].metric("Con repuestos listos", f"{ind['pct_listos']} %")

    if not admin:
        return
    estado = parada.get("estado")
    pid = parada["id"]
    c = st.columns(4)
    if estado == "Planificación":
        if c[0].button("Confirmar la parada", type="primary", use_container_width=True, icon=":material/event_available:"):
            _ejecutar(D.actualizar_parada, "Parada confirmada.", pid, {"estado": "Confirmada"})
    if estado in ("Planificación", "Confirmada"):
        with c[1]:
            empezar = ui.boton_confirmar("Empezó la parada", f"par_ini_{pid}",
                                         "La parada pasa a «En curso» y se generan las OTs de todos los trabajos del bloque "
                                         "PLANIFICADO (los repuestos reservados pasan a cada OT). ¿Confirmás?",
                                         texto_confirmar="Sí, empezar", use_container_width=True, icono=":material/play_arrow:")
        if empezar:
            _ejecutar(D.iniciar, lambda r: f"Parada en curso: {r.get('ots_generadas', 0)} OT(s) generadas.", pid, _nombre(usuario))
        with c[2].popover("Editar datos", use_container_width=True, icon=":material/edit:"):
            _form_datos_parada(parada)
        with c[3]:
            borrar = not items and ui.boton_confirmar("Borrar", f"par_del_{pid}", "¿Borrar esta parada vacía?",
                                                      texto_confirmar="Sí, borrar", use_container_width=True)
        if borrar:
            _ejecutar(D.borrar_parada, "Parada borrada.", pid)
    elif estado == "En curso":
        if c[0].button("Generar OTs de lo nuevo", use_container_width=True, icon=":material/playlist_add:"):
            _ejecutar(D.generar_ots, lambda n: f"{n or 0} OT(s) generadas.", pid, _nombre(usuario))
        if c[1].button("Cerrar la parada", type="primary", use_container_width=True, icon=":material/flag:"):
            _dialogo_cerrar(parada, items, paradas, usuario)
    else:
        sin_mover = [i for i in items if i.get("estado") == "No realizado" and not i.get("movido_a_item_id")]
        destinos = [p for p in P.opciones_destino(paradas, ui.hoy()) if p["id"] != pid]
        if sin_mover and destinos:
            with c[0].popover(f"Pasar {len(sin_mover)} no realizado(s) a…", use_container_width=True,
                              icon=":material/redo:"):
                por_id = {p["id"]: p for p in destinos}
                destino = st.selectbox("Parada", list(por_id), format_func=lambda i: _etiqueta_parada(por_id[i]),
                                       key=f"par_mov_{pid}")
                if st.button("Pasarlos", type="primary", key=f"par_mov_btn_{pid}"):
                    _ejecutar(D.mover_pendientes, lambda n: f"{n} trabajo(s) pasados a la otra parada.", pid, destino,
                              _nombre(usuario))


def _form_datos_parada(parada):
    pid = parada["id"]
    with st.form(f"datos_par_{pid}", border=False):
        nombre = st.text_input("Nombre", value=parada.get("nombre") or "")
        fecha = st.date_input("Fecha", value=P.a_fecha(parada.get("fecha")), format="DD/MM/YYYY")
        hora = st.time_input("Hora de inicio", value=P.a_hora(parada.get("hora_inicio")), step=1800)
        duracion = st.number_input("Duración estimada (h)", min_value=0.5, step=0.5,
                                   value=float(parada.get("duracion_h") or 8))
        aclaracion = st.text_input("Aclaración", value=parada.get("aclaracion") or "")
        notas = st.text_area("Notas", value=parada.get("notas") or "", height=68)
        if st.form_submit_button("Guardar", type="primary"):
            _ejecutar(D.actualizar_parada, "Datos guardados.", pid, {
                "nombre": nombre.strip(), "fecha": str(fecha), "hora_inicio": hora.strftime("%H:%M"), "duracion_h": duracion,
                "aclaracion": aclaracion.strip() or None, "notas": notas.strip() or None})


# ------------------------------------------------------------------
# Backlog
# ------------------------------------------------------------------
def _form_trabajo(parada, usuario, item=None, key="nuevo"):
    """Alta (item=None) o edición de un trabajo de la parada."""
    from views.selector_activo import selector_activo
    item = item or {}
    terceros = st.session_state.get("terceros", [])
    nuevo = not item.get("id")
    with st.form(f"form_trab_{key}", border=False, clear_on_submit=nuevo):
        c1, c2, c3 = st.columns(3)
        bloque = c1.selectbox("Bloque", P.BLOQUES, index=P.BLOQUES.index(item.get("bloque") or "Planificado"))
        prioridad = c2.selectbox("Prioridad", P.PRIORIDADES, index=P.PRIORIDADES.index(item.get("prioridad") or "B"),
                                 format_func=P.NOMBRE_PRIORIDAD.get)
        especialidades = [None] + P.ESPECIALIDADES
        especialidad = c3.selectbox("Especialidad", especialidades, format_func=lambda e: e or "—",
                                    index=especialidades.index(item.get("especialidad")) if item.get("especialidad") in especialidades else 0)
        descripcion = st.text_area("Actividad *", value=item.get("descripcion") or "", height=68)
        activo = selector_activo(key=f"trab_act_{key}", valor=item.get("activo_id") or parada.get("linea_id"))
        c1, c2, c3 = st.columns(3)
        duracion = c1.number_input("Duración (h)", min_value=0.0, step=0.5, value=float(item.get("duracion_h") or 1))
        personal = c2.number_input("Personas", min_value=0, step=1, value=int(item.get("personal") or 1))
        responsable = c3.text_input("Responsable / ejecutante", value=item.get("responsable") or "")
        c1, c2 = st.columns(2)
        tarjeta = c1.text_input("N° de tarjeta TPM (ej. E22)", value=item.get("tarjeta_numero") or "")
        colores = [None] + P.COLORES_TARJETA
        color = c2.selectbox("Color de tarjeta", colores, format_func=lambda c: c or "—",
                             index=colores.index(item.get("tarjeta_color")) if item.get("tarjeta_color") in colores else 0)
        c1, c2 = st.columns(2)
        req_terceros = c1.checkbox("Lo hace un tercero", value=bool(item.get("requiere_terceros")))
        ids_terc = [None] + [t["id"] for t in terceros]
        nombres_terc = {t["id"]: t.get("nombre") for t in terceros}
        tercero = c2.selectbox("Proveedor", ids_terc, format_func=lambda i: nombres_terc.get(i, "—"),
                               index=ids_terc.index(item.get("tercero_id")) if item.get("tercero_id") in ids_terc else 0)
        c1, c2 = st.columns(2)
        costo_gs = c1.number_input("Costo estimado (Gs.)", min_value=0.0, step=100000.0, format="%.0f",
                                   value=float(item.get("costo_gs") or 0))
        costo_usd = c2.number_input("Costo estimado (USD)", min_value=0.0, step=10.0, value=float(item.get("costo_usd") or 0))
        c1, c2 = st.columns(2)
        ini = P.a_fechahora(item.get("inicio_plan")) or P.inicio_parada(parada)
        hora_ini = c1.time_input("Empieza a las (dentro de la parada)", value=ini.time() if ini else None, step=1800)
        motivo = c2.text_input("Motivo del diferimiento", value=item.get("motivo") or "")
        comentarios = st.text_input("Comentarios / observaciones", value=item.get("comentarios") or "")
        reps = []
        if nuevo:
            st.markdown("**Repuestos necesarios**")
            reps = _editor_repuestos(f"trab_reps_{key}", st.session_state.get("repuestos", []))
        enviar = st.form_submit_button("Agregar a la parada" if nuevo else "Guardar cambios", type="primary")
    if not enviar:
        return
    if not descripcion.strip():
        st.error("Escribí la actividad.")
        return
    inicio_plan = fin_plan = None
    if hora_ini and P.a_fecha(parada.get("fecha")):
        base = datetime.combine(P.a_fecha(parada.get("fecha")), hora_ini)
        if P.inicio_parada(parada) and base < P.inicio_parada(parada):     # pasó la medianoche
            base += timedelta(days=1)
        inicio_plan = base
        fin_plan = base + timedelta(hours=duracion or 1)
    datos = dict(descripcion=descripcion.strip(), prioridad=prioridad, bloque=bloque, activo_id=activo,
                 duracion_h=duracion or None, especialidad=especialidad, responsable=responsable.strip() or None,
                 requiere_terceros=req_terceros, tercero_id=tercero, costo_gs=costo_gs, costo_usd=costo_usd,
                 tarjeta_numero=tarjeta.strip() or None, tarjeta_color=color, motivo=motivo.strip() or None)
    if nuevo:
        try:
            r = D.diferir(parada["id"], "tarjeta" if tarjeta.strip() else "manual", None, repuestos=reps,
                          usuario=_nombre(usuario), **{k: v for k, v in datos.items() if k != "descripcion"},
                          descripcion=datos["descripcion"])
            if inicio_plan:
                D.actualizar_item(r["item_id"], {"inicio_plan": inicio_plan.isoformat(), "fin_plan": fin_plan.isoformat(),
                                                 "personal": personal, "comentarios": comentarios.strip() or None})
        except D.ErrorParada as e:
            st.error(str(e))
            return
        _flash("Trabajo agregado." + (f" Faltan {r['faltan']} repuesto(s)." if (r or {}).get("faltan") else ""))
    else:
        datos.update(personal=personal, comentarios=comentarios.strip() or None,
                     inicio_plan=inicio_plan.isoformat() if inicio_plan else None,
                     fin_plan=fin_plan.isoformat() if fin_plan else None)
        _ejecutar(D.actualizar_item, "Trabajo actualizado.", item["id"], datos)


def _repuestos_del_item(item, reps, por_rep, parada, editable, usuario):
    hoy = ui.hoy()
    for ir in reps:
        rep = por_rep.get(ir.get("repuesto_id"))
        nombre = (rep or {}).get("nombre") or ir.get("texto") or "—"
        falta = P.falta_de(ir)
        alerta = P.alerta_lead_time(parada, ir, rep, hoy)
        estado = ir.get("estado_compra")
        texto = f"{ir.get('cantidad')}× {ui.texto_md(nombre)} · reservados {ir.get('cantidad_reservada') or 0}"
        if falta:
            texto += f" · :red[faltan {falta}]"
        texto += f" · {estado}"
        if alerta:
            texto += f" · :red-badge[No llega: demora {rep.get('lead_time_dias')} días]"
        c1, c2, c3 = st.columns([4, 1.3, 1])
        c1.markdown(texto)
        if editable and falta and not ir.get("solicitud_compra_id") and c2.button(
                "Pedir compra", key=f"ir_sc_{ir['id']}", use_container_width=True):
            _ejecutar(D.pedir_compra, "Solicitud de compra creada (Almacén y compras → Solicitudes de compra).",
                      ir, item, parada, rep, _nombre(usuario))
        if ir.get("solicitud_compra_id"):
            c2.caption(f"SC #{ir['solicitud_compra_id']}")
        if editable and c3.button("Quitar", key=f"ir_del_{ir['id']}", use_container_width=True, type="tertiary"):
            _ejecutar(D.quitar_repuesto, "Repuesto quitado (se liberó su reserva).", ir["id"], _nombre(usuario))


def _agregar_repuesto(item, usuario):
    mapa = _opciones_repuestos(st.session_state.get("repuestos", []))
    with st.form(f"add_rep_{item['id']}", border=False, clear_on_submit=True):
        c1, c2, c3 = st.columns([3, 2, 1])
        elegido = c1.selectbox("Repuesto del stock", [None] + list(mapa), format_func=lambda x: x or "—")
        texto = c2.text_input("O no codificado")
        cantidad = c3.number_input("Cant.", min_value=1, step=1, value=1)
        if st.form_submit_button("Agregar y reservar"):
            if not elegido and not texto.strip():
                st.error("Elegí un repuesto o escribilo.")
                return
            _ejecutar(D.agregar_repuesto, lambda r: f"Agregado: {r.get('reservados', 0)} reservado(s)"
                      + (f", faltan {r['faltan']}." if r.get("faltan") else "."),
                      item["id"], mapa.get(elegido), texto.strip() or None, cantidad, _nombre(usuario))


def _tarjeta_item(item, parada, reps, por_rep, arbol, codigos, editable, usuario):
    estado = item.get("estado")
    color_estado = {"Realizado": "green", "No realizado": "red", "Cancelado": "gray", "Repuestos OK": "blue"}.get(estado, "orange")
    with st.container(border=True):
        badges = (f":{P.COLOR_ST[item.get('bloque')]}-badge[{item.get('bloque')}] "
                  f":{'red' if item.get('prioridad') == 'A' else 'gray'}-badge[Prioridad {item.get('prioridad')}] "
                  f":{color_estado}-badge[{estado}]")
        if item.get("requiere_terceros"):
            badges += " :violet-badge[Tercero]"
        st.markdown(f"{badges}  \n**{ui.texto_md(item.get('descripcion'))}**")
        ot = P.ot_de(item)
        datos = [P.ruta(arbol, item.get("activo_id")) or "Sin equipo", P.ORIGENES.get(item.get("origen_tipo")),
                 f"OT {codigos.get(ot)}" if ot and codigos.get(ot) else None, item.get("especialidad"),
                 f"{float(item['duracion_h']):g} h" if item.get("duracion_h") else None,
                 f"Resp.: {item['responsable']}" if item.get("responsable") else None,
                 f"Tarjeta {item.get('tarjeta_numero')} {item.get('tarjeta_color') or ''}".strip() if item.get("tarjeta_numero") else None,
                 ui.formato_gs(item["costo_gs"]) if float(item.get("costo_gs") or 0) else None,
                 f"USD {float(item['costo_usd']):,.0f}" if float(item.get("costo_usd") or 0) else None]
        st.caption(" · ".join(ui.texto_md(x) for x in datos if x))
        if item.get("motivo"):
            st.caption(f"Motivo: {ui.texto_md(item['motivo'])}")
        _repuestos_del_item(item, reps, por_rep, parada, editable and estado in P.ACTIVOS, usuario)
        if not editable or estado not in P.ACTIVOS:
            return
        c1, c2, c3 = st.columns(3)
        with c1.popover("Editar", use_container_width=True, icon=":material/edit:"):
            _form_trabajo(parada, usuario, item, key=f"ed{item['id']}")
        with c2.popover("Agregar repuesto", use_container_width=True, icon=":material/inventory_2:"):
            _agregar_repuesto(item, usuario)
        with c3:
            if ui.boton_confirmar("Sacar de la parada", f"it_can_{item['id']}",
                                  "Se libera lo reservado y, si vino de una OT o un aviso, vuelve a su lugar. ¿Confirmás?",
                                  texto_confirmar="Sí, sacar", use_container_width=True):
                _ejecutar(D.cancelar_item, "Trabajo sacado de la parada.", item["id"], _nombre(usuario))


def _traer_preventivos(parada, arbol, usuario):
    pid = parada["id"]
    todos = st.checkbox("Mostrar también los que no paran la máquina", key=f"tp_todos_{pid}")
    filas = P.preventivos_para(parada, _planes(), arbol, D.items(), solo_con_parada=not todos)
    if not filas:
        st.info("No hay preventivos de esta línea para traer." if parada.get("linea_id") else "No hay preventivos para traer.")
        return
    st.caption("Ya vienen marcados los que vencen antes de la parada (o hasta 30 días después, según su frecuencia). "
               "Al empezar la parada se genera la OT de cada uno, y al completarla el plan avanza a su próxima fecha.")
    tabla = []
    for f in filas:
        p = f["plan"]
        if f["en_parada"] == pid:
            situacion = "Ya está en esta parada"
        elif f["en_parada"]:
            situacion = "Ya está en otra parada"
        else:
            situacion = "Le toca" if f["toca"] else "Todavía no vence"
        tabla.append({"id": p["id"], "Traer": f["toca"] and not f["en_parada"],
                      "Equipo": P.ruta(arbol, p.get("maquina_id")) or arbol.nombre(p.get("maquina_id")),
                      "Plan": p.get("nombre_plan"), "Cada (días)": p.get("frecuencia_dias"),
                      "Próxima": P.a_fecha(p.get("proxima_ejecucion")), "Horas de parada": float(p.get("horas_parada") or 0),
                      "Situación": situacion})
    editado = st.data_editor(
        tabla, key=f"tp_tabla_{pid}_{todos}", hide_index=True, use_container_width=True,
        disabled=["id", "Equipo", "Plan", "Cada (días)", "Próxima", "Horas de parada", "Situación"],
        column_order=["Traer", "Equipo", "Plan", "Cada (días)", "Próxima", "Horas de parada", "Situación"],
        column_config={"Traer": st.column_config.CheckboxColumn(width="small"),
                       "Próxima": st.column_config.DateColumn(format="DD/MM/YYYY")})
    elegidos = [f["id"] for f in editado if f.get("Traer") and f.get("Situación") in ("Le toca", "Todavía no vence")]
    if st.button(f"Traer {len(elegidos)} preventivo(s)", type="primary", disabled=not elegidos, key=f"tp_btn_{pid}"):
        _ejecutar(D.traer_planes, lambda n: f"{n or 0} preventivo(s) agregados a la parada.", pid, elegidos, _nombre(usuario))


def _tab_backlog(parada, items, item_reps, arbol, editable, usuario):
    if editable:
        with st.expander("+ Agregar un trabajo a mano (o una tarjeta TPM)"):
            _form_trabajo(parada, usuario)
        with st.expander("+ Traer preventivos del plan"):
            _traer_preventivos(parada, arbol, usuario)
    c1, c2, c3 = st.columns(3)
    prios = c1.multiselect("Prioridad", P.PRIORIDADES, key=f"f_prio_{parada['id']}")
    esps = c2.multiselect("Especialidad", P.ESPECIALIDADES + ["Sin especialidad"], key=f"f_esp_{parada['id']}")
    estados = c3.multiselect("Estado", P.ESTADOS_ITEM, key=f"f_est_{parada['id']}")
    visibles = P.filtrar(items, prios, esps, estados)
    if not visibles:
        st.info("No hay trabajos en esta parada todavía." if not items else "Ningún trabajo con esos filtros.")
        return
    por_rep = {r.get("id"): r for r in st.session_state.get("repuestos", [])}
    codigos = _codigos_ot()
    for raiz, lista in P.backlog_por_raiz(visibles, arbol):
        horas = sum(float(i.get("duracion_h") or 0) for i in lista)
        st.markdown(f"#### {ui.texto_md(raiz)} · {len(lista)} trabajo(s) · {horas:g} h")
        for item in lista:
            _tarjeta_item(item, parada, P.reps_de(item_reps, item.get("id")), por_rep, arbol, codigos, editable, usuario)


# ------------------------------------------------------------------
# Acuerdo (3 bloques) — también la vista de campo de los técnicos
# ------------------------------------------------------------------
def _cambiar_ok(item_id, key, usuario):
    try:
        D.marcar_ok(item_id, st.session_state.get(key), _nombre(usuario))
    except Exception as e:
        st.session_state["paradas_error"] = f"No se pudo marcar el OK: {e}"


def _bloque(b, secciones, puede_marcar, codigos, usuario):
    st.markdown(f"#### :{P.COLOR_ST[b]}-background[{b.upper()}]")
    if not secciones:
        st.caption("Sin trabajos.")
    for sec, lista in secciones:
        st.markdown(f"**{ui.texto_md(sec)}**")
        for i in lista:
            ot = P.ot_de(i)
            extra = [f"OT {codigos[ot]}" if ot and codigos.get(ot) else None,
                     f"Tarjeta {i.get('tarjeta_numero')} {i.get('tarjeta_color') or ''}".strip() if i.get("tarjeta_numero") else None,
                     i.get("responsable"), i.get("comentarios")]
            etiqueta = f"**{i.get('prioridad')}** · {ui.texto_md(i.get('descripcion'))}"
            key = f"ok_{i['id']}_{i.get('estado')}"
            st.checkbox(etiqueta, value=i.get("estado") == "Realizado", key=key,
                        disabled=not puede_marcar or i.get("estado") in ("No realizado", "Cancelado"),
                        on_change=_cambiar_ok, args=(i["id"], key, usuario),
                        help=" · ".join(str(x) for x in extra if x) or None)
            if any(extra):
                st.caption(" · ".join(ui.texto_md(x) for x in extra if x))


def _tab_acuerdo(parada, items, arbol, puede_marcar, usuario, en_columnas=True):
    error = st.session_state.pop("paradas_error", None)
    if error:
        st.error(error)
    bloques = P.acuerdo(items, arbol)
    codigos = _codigos_ot()
    if puede_marcar:
        st.caption("Tildá **OK** cuando el trabajo quedó hecho: se guarda al instante.")
    if en_columnas:
        for col, b in zip(st.columns(3, gap="medium"), P.BLOQUES):
            with col:
                _bloque(b, bloques[b], puede_marcar, codigos, usuario)
    else:
        for b in P.BLOQUES:
            _bloque(b, bloques[b], puede_marcar, codigos, usuario)


# ------------------------------------------------------------------
# Insumos
# ------------------------------------------------------------------
def _tab_insumos(parada, items, item_reps, editable, usuario):
    repuestos = st.session_state.get("repuestos", [])
    filas = P.insumos(items, item_reps, repuestos, parada, ui.hoy())
    if not filas:
        st.info("Ningún trabajo de esta parada tiene repuestos cargados.")
        return
    alertas = [f for f in filas if f["alerta"]]
    if alertas:
        st.error("No llegan a tiempo (la demora de compra es mayor que los días que faltan): "
                 + ", ".join(ui.texto_md(f["nombre"]) for f in alertas), icon=":material/schedule:")
    st.dataframe([{
        "Código": f["codigo"], "Repuesto / consumible": f["nombre"], "Necesario": f["necesario"],
        "Reservado": f["reservado"], "Falta": f["falta"], "Disponible en stock": f["disponible"],
        "Trabajos": f["trabajos"], "Estado de compra": f["estados"],
        "Demora (días)": f["lead_time_dias"], "Alerta": "⛔ No llega a tiempo" if f["alerta"] else "",
    } for f in filas], hide_index=True, use_container_width=True)
    if not editable:
        return
    c1, c2 = st.columns([1, 2])
    if c1.button("Reservar lo que ya hay en stock", icon=":material/lock:", use_container_width=True,
                 help="Por ejemplo, cuando llegó una compra: reserva para la parada lo que falte y ya esté disponible."):
        _ejecutar(D.reservar, lambda n: f"{n or 0} unidad(es) reservadas.", parada["id"], _nombre(usuario))
    faltantes = [(ir, i) for i in items if i.get("estado") in P.ACTIVOS for ir in P.reps_de(item_reps, i["id"])
                 if P.falta_de(ir) and not ir.get("solicitud_compra_id")]
    if faltantes:
        st.markdown("**Faltantes sin solicitud de compra**")
        por_rep = {r.get("id"): r for r in repuestos}
        for ir, item in faltantes:
            rep = por_rep.get(ir.get("repuesto_id"))
            c1, c2 = st.columns([4, 1.3], vertical_alignment="center")
            c1.markdown(f"{P.falta_de(ir)}× **{ui.texto_md((rep or {}).get('nombre') or ir.get('texto'))}** · "
                        f"para: {ui.texto_md(item.get('descripcion'))[:70]}")
            if c2.button("Pedir compra", key=f"ins_sc_{ir['id']}", type="primary", use_container_width=True):
                _ejecutar(D.pedir_compra, "Solicitud de compra creada.", ir, item, parada, rep, _nombre(usuario))


# ------------------------------------------------------------------
# Gantt y descargas
# ------------------------------------------------------------------
def _tab_gantt(parada, items, item_reps, arbol):
    barras = P.gantt(parada, items)
    if barras:
        try:
            import altair as alt
            datos = [{"Trabajo": f"{x['item'].get('prioridad')} · {str(x['item'].get('descripcion'))[:50]}",
                      "Bloque": x["item"].get("bloque"), "Inicio": x["inicio"], "Fin": x["fin"],
                      "Sección": P.seccion(arbol, x["item"].get("activo_id")), "Estado": x["item"].get("estado")}
                     for x in barras]
            colores = alt.Scale(domain=P.BLOQUES, range=["#" + P.COLOR_BLOQUE[b][0] for b in P.BLOQUES])
            grafico = alt.Chart(alt.Data(values=[{**d, "Inicio": d["Inicio"].isoformat(), "Fin": d["Fin"].isoformat()}
                                                 for d in datos])).mark_bar(cornerRadius=3).encode(
                x=alt.X("Inicio:T", title=None), x2="Fin:T",
                y=alt.Y("Trabajo:N", sort=None, title=None),
                color=alt.Color("Bloque:N", scale=colores),
                tooltip=["Trabajo:N", "Sección:N", "Estado:N", alt.Tooltip("Inicio:T", format="%d/%m %H:%M"),
                         alt.Tooltip("Fin:T", format="%d/%m %H:%M")])
            st.altair_chart(grafico.properties(height=max(160, 28 * len(datos))), use_container_width=True)
        except Exception as e:
            ui.log.warning("No se pudo dibujar el Gantt: %s", e)
        st.caption("Cada trabajo arranca con la parada salvo que tenga otra hora cargada (Editar → «Empieza a las»).")
    else:
        st.info("Todavía no hay trabajos para el Gantt.")
    linea = arbol.nombre(parada.get("linea_id")) if parada.get("linea_id") in arbol.nodos else ""
    clave = f"descargas_parada_{parada['id']}"
    if st.button("Preparar Excel y PDF del acuerdo", icon=":material/description:"):
        repuestos = st.session_state.get("repuestos", [])
        try:
            st.session_state[clave] = (
                P.excel_parada(parada, items, item_reps, repuestos, arbol, _codigos_ot(), linea, ui.hoy()),
                P.pdf_parada(parada, items, item_reps, repuestos, arbol, _codigos_ot(), linea, ui.hoy()))
        except Exception as e:
            ui.error_amigable("No se pudieron generar los archivos.", e)
    if clave in st.session_state:
        excel, pdf = st.session_state[clave]
        base = "".join(c if c.isalnum() else "_" for c in str(parada.get("nombre")))
        c1, c2 = st.columns(2)
        c1.download_button("⬇️ Excel (acuerdo, Gantt e insumos)", excel, file_name=f"Acuerdo_parada_{base}.xlsx",
                           mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", use_container_width=True)
        c2.download_button("⬇️ PDF A3 para imprimir y firmar", pdf, file_name=f"Acuerdo_parada_{base}.pdf",
                           mime="application/pdf", use_container_width=True)


# ------------------------------------------------------------------
# Resultado e historial
# ------------------------------------------------------------------
def _tab_resultado(parada, items, paradas, todos_items, arbol):
    if parada.get("estado") == "Cerrada":
        r = P.reporte_cierre(items)
        c = st.columns(4)
        c[0].metric("Realizados", len(r["realizados"]))
        c[1].metric("No realizados", len(r["no_realizados"]))
        c[2].metric("Cumplimiento", f"{r['pct']} %")
        c[3].metric("Horas reales", f"{P.horas_reales(parada) or '—'}", help=f"Estimadas: {P.texto_duracion(parada.get('duracion_h'))}")
        if r["no_realizados"]:
            st.markdown("**No realizados**")
            st.dataframe([{"Bloque": i.get("bloque"), "Prior.": i.get("prioridad"), "Trabajo": i.get("descripcion"),
                           "Sección": P.seccion(arbol, i.get("activo_id")),
                           "Pasado a otra parada": "Sí" if i.get("movido_a_item_id") else "No"} for i in r["no_realizados"]],
                         hide_index=True, use_container_width=True)
    else:
        st.caption("El reporte de realizados vs. no realizados aparece al cerrar la parada.")
    st.markdown("**Historial de paradas de esta línea**")
    misma_linea = [p for p in paradas if p.get("linea_id") == parada.get("linea_id")]
    st.dataframe(P.historial(misma_linea, todos_items, arbol), hide_index=True, use_container_width=True,
                 column_config={"Fecha": st.column_config.DateColumn(format="DD/MM/YYYY"),
                                "% cumplido": st.column_config.ProgressColumn(min_value=0, max_value=100, format="%d %%")})


# ------------------------------------------------------------------
# Tareas fijas y tipos de parada
# ------------------------------------------------------------------
def _tab_configuracion(arbol):
    tipos = D.tipos()
    st.markdown("**Tareas fijas por tipo de parada**")
    st.caption("Se cargan solas al crear una parada de ese tipo (y de esa línea, si se indica). Después se pueden editar. "
               "Las que son un **plan preventivo** entran solo si el plan vence para la fecha de la parada.")
    nombres = [t["nombre"] for t in tipos]
    tipo = st.selectbox("Tipo de parada", nombres, key="cfg_tipo")
    lista = [t for t in D.plantillas() if t.get("tipo_parada") == tipo]
    for t in lista:
        c1, c2 = st.columns([5, 1], vertical_alignment="center")
        linea = arbol.nombre(t["linea_id"]) if t.get("linea_id") in arbol.nodos else "todas las líneas"
        plan = next((p for p in _planes() if p.get("id") == t.get("plan_id")), None) if t.get("plan_id") else None
        extra = (f" :violet-badge[Plan preventivo] :gray[· próxima {ui.fecha_corta(plan.get('proxima_ejecucion'))}]"
                 if plan else "")
        c1.markdown(f":{P.COLOR_ST.get(t.get('bloque'), 'gray')}-badge[{t.get('bloque')}] **{t.get('prioridad')}** · "
                    f"{ui.texto_md(t.get('descripcion'))} :gray[· {ui.texto_md(linea)}]{extra}")
        if c2.button("Quitar", key=f"pl_del_{t['id']}", type="tertiary"):
            _ejecutar(D.borrar_plantilla, "Tarea fija quitada.", t["id"])
    with st.form("form_plantilla", clear_on_submit=True, border=True):
        c1, c2, c3 = st.columns(3)
        bloque = c1.selectbox("Bloque", P.BLOQUES, index=1)
        prioridad = c2.selectbox("Prioridad", P.PRIORIDADES, index=1)
        raices = [None] + arbol.raices(solo_activos=True)
        linea = c3.selectbox("Línea", raices, format_func=lambda i: "Todas" if i is None else arbol.nombre(i))
        descripcion = st.text_input("Tarea *")
        c1, c2 = st.columns(2)
        duracion = c1.number_input("Duración (h)", min_value=0.0, step=0.5, value=1.0)
        responsable = c2.text_input("Responsable")
        if st.form_submit_button("Agregar tarea fija"):
            if not descripcion.strip():
                st.error("Escribí la tarea.")
            else:
                _ejecutar(D.guardar_plantilla, "Tarea fija agregada.", {
                    "tipo_parada": tipo, "linea_id": linea, "bloque": bloque, "descripcion": descripcion.strip(),
                    "prioridad": prioridad, "duracion_h": duracion or None, "responsable": responsable.strip() or None,
                    "orden": len(lista) + 1, "activo": True})
    with st.expander("Tipos de parada"):
        for t in tipos:
            st.markdown(f"- {ui.texto_md(t['nombre'])}" + (" (pide aclaración)" if t.get("requiere_aclaracion") else "")
                        + ("" if t.get("activo") is not False else " — inactivo"))
        with st.form("form_tipo", clear_on_submit=True, border=False):
            nombre = st.text_input("Nuevo tipo")
            aclara = st.checkbox("Pide aclaración obligatoria")
            if st.form_submit_button("Agregar tipo") and nombre.strip():
                _ejecutar(D.guardar_tipo, "Tipo agregado.", nombre, aclara, True, len(tipos) + 1)


# ------------------------------------------------------------------
# Pantallas
# ------------------------------------------------------------------
def _elegir_parada(paradas, key="parada_sel_id"):
    hoy = ui.hoy()
    en_curso = [p for p in paradas if p.get("estado") == "En curso"]
    defecto = (en_curso[0] if en_curso else P.proxima_abierta(paradas, hoy)) or paradas[0]
    ids = [p["id"] for p in sorted(paradas, key=lambda p: (p.get("estado") == "Cerrada", str(p.get("fecha"))))]
    if st.session_state.get(key) not in ids:
        st.session_state[key] = defecto["id"]
    por_id = {p["id"]: p for p in paradas}
    return st.selectbox("Parada", ids, key=key, format_func=lambda i: _etiqueta_parada(por_id[i]),
                        label_visibility="collapsed")


def _datos():
    paradas = D.paradas()
    todos = D.items()
    reps = D.item_repuestos()
    return paradas, todos, reps


def render_paradas(usuario, mostrar_titulo=True):
    admin = usuario.get("rol") == "admin"
    if mostrar_titulo:
        ui.encabezado("Paradas programadas", "Lo que no se puede hacer con la máquina andando, planificado para la "
                                             "próxima parada: backlog, acuerdo, insumos y Gantt.")
    mensaje = st.session_state.pop("paradas_mensaje", None)
    if mensaje:
        st.toast(mensaje, icon=":material/check_circle:")
    try:
        paradas, todos, reps = _datos()
    except Exception as e:
        ui.error_amigable("No se pudieron leer las paradas. Falta aplicar sql/10_paradas.sql en Supabase.", e)
        return
    arbol = _arbol()
    c_sel, c_nueva = st.columns([4, 1], vertical_alignment="center")
    if admin and c_nueva.button("+ Nueva parada", type="primary", use_container_width=True):
        _dialogo_nueva(usuario)
    if not paradas:
        st.info("Todavía no hay paradas. Creá la primera con **+ Nueva parada**." if admin else "Todavía no hay paradas.")
        return
    with c_sel:
        pid = _elegir_parada(paradas)
    parada = next(p for p in paradas if p["id"] == pid)
    items = P.items_de(todos, pid)
    ids_items = {i["id"] for i in P.items_de(todos, pid, incluir_cancelados=True)}
    reps_parada = [r for r in reps if r.get("item_id") in ids_items]
    _encabezado(parada, items, reps_parada, arbol, paradas, admin, usuario)
    editable = admin and parada.get("estado") != "Cerrada"
    nombres = ["Backlog", "Acuerdo", "Insumos", "Gantt y descargas", "Resultado e historial"]
    if admin:
        nombres.append("Tareas fijas")
    tabs = st.tabs(nombres)
    with tabs[0]:
        _tab_backlog(parada, items, reps_parada, arbol, editable, usuario)
    with tabs[1]:
        _tab_acuerdo(parada, items, arbol, admin and parada.get("estado") != "Cerrada", usuario)
    with tabs[2]:
        _tab_insumos(parada, items, reps_parada, editable, usuario)
    with tabs[3]:
        _tab_gantt(parada, items, reps_parada, arbol)
    with tabs[4]:
        _tab_resultado(parada, items, paradas, todos, arbol)
    if admin:
        with tabs[5]:
            _tab_configuracion(arbol)


def render_parada_campo(usuario):
    """Vista de celular para los técnicos: la parada en curso (o la próxima) y el OK de cada trabajo."""
    ui.encabezado("Parada", "Marcá OK en cada trabajo apenas quede hecho.")
    try:
        paradas, todos, _ = _datos()
    except Exception as e:
        ui.error_amigable("No se pudieron leer las paradas.", e)
        return
    abiertas = [p for p in paradas if p.get("estado") != "Cerrada"]
    if not abiertas:
        st.info("No hay ninguna parada programada.")
        return
    pid = _elegir_parada(abiertas, key="parada_campo_id")
    parada = next(p for p in abiertas if p["id"] == pid)
    ini = P.inicio_parada(parada)
    st.markdown(f"**{ui.texto_md(P.tipo_texto(parada))}** · {ini:%d/%m %H:%M} · {P.texto_duracion(parada.get('duracion_h'))}")
    items = P.items_de(todos, pid)
    ind = P.indicadores(items, [])
    st.progress(ind["realizados"] / ind["trabajos"] if ind["trabajos"] else 0.0,
                text=f"{ind['realizados']} de {ind['trabajos']} trabajos con OK")
    if parada.get("estado") not in ("Confirmada", "En curso"):
        st.caption("La parada todavía está en planificación: el OK se habilita cuando se confirma.")
    _tab_acuerdo(parada, items, _arbol(), parada.get("estado") in ("Confirmada", "En curso"), usuario, en_columnas=False)
