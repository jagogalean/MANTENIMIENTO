"""
TNP · Four Panel (Fase 4).

- Four Panel por línea y año: TNP mensual vs. objetivo, Top 10 razones del mes, comparativa de causas del año y plan de
  acción (con OT o parada vinculada). Exporta a PDF y Excel con el formato de la empresa.
- Cargar registro: se arrastra el export del sistema de producción, vista previa y carga (no duplica: upsert por código).
- Mapeo de causas: máquina + código + subcódigo -> nodo del árbol. Lo no mapeado queda en la máquina raíz.
- Objetivos: horas objetivo por línea y mes, y totales de años anteriores si no están en el registro.
- MTBF / MTTR por máquina y componente con las paradas del grupo Mantenimiento.
"""
from datetime import date, timedelta

import altair as alt
import pandas as pd
import streamlit as st

from database import arbol as A
from database import tnp as T
from views import ui

COLOR_ESTADO_HEX = {"Pendiente": "#C00000", "En proceso": "#F2B800", "OK finalizado": "#70AD47"}
EMOJI_ESTADO = {"Pendiente": "🔴", "En proceso": "🟡", "OK finalizado": "🟢"}
AZUL, NARANJA = "#1F3A5F", "#F28C28"
PALETA = ["#" + c for c in T.PALETA]


def _nombre(usuario):
    return (usuario or {}).get("nombre") or (usuario or {}).get("usuario") or "app"


def _roles(usuario):
    return [r.strip() for r in str((usuario or {}).get("rol") or "").split(",") if r.strip()]


def _flash(msg):
    st.session_state["tnp_mensaje"] = msg


def _datos():
    from database import tnp_db
    return tnp_db.registro(), tnp_db.mapeos(), tnp_db.objetivos(), tnp_db.anios_anteriores(), tnp_db.acciones()


def render_tnp(usuario=None):
    usuario = usuario or st.session_state.get("usuario_actual") or {}
    roles = _roles(usuario)
    admin = "admin" in roles
    puede_cargar = admin or "logistica" in roles
    ui.encabezado("TNP · Four Panel", "Tiempo no productivo por línea: contra el objetivo, las causas que más pesan y "
                                      "el plan de acción. Las paradas de Mantenimiento suman al historial de cada equipo.")
    if msg := st.session_state.pop("tnp_mensaje", None):
        st.success(msg, icon=":material/check_circle:")
    try:
        registros, mapeos, objetivos, anteriores, acciones = _datos()
    except Exception as e:
        ui.error_amigable("No se pudo leer el registro de paradas (¿falta aplicar sql/13_tnp.sql?).", e)
        return
    nombres = ["Four Panel"]
    if puede_cargar:
        nombres.append("Cargar registro")
    if admin:
        nombres += ["Mapeo de causas", "Objetivos"]
    nombres.append("MTBF / MTTR")
    tabs = dict(zip(nombres, st.tabs(nombres)))
    with tabs["Four Panel"]:
        _four_panel(registros, objetivos, anteriores, acciones, usuario, admin)
    if "Cargar registro" in tabs:
        with tabs["Cargar registro"]:
            _cargar(usuario)
    if "Mapeo de causas" in tabs:
        with tabs["Mapeo de causas"]:
            _mapeo(registros, mapeos, usuario)
        with tabs["Objetivos"]:
            _objetivos(registros, objetivos, anteriores)
    with tabs["MTBF / MTTR"]:
        _indicadores(registros)


# ------------------------------------------------------------------
# Four Panel
# ------------------------------------------------------------------
def _filtros(registros, objetivos, key="fp"):
    lineas = sorted(set(T.lineas(registros)) | {o["linea"] for o in objetivos or []}, key=str.casefold)
    if not lineas:
        return None
    hoy = ui.hoy()
    anios = sorted({T._inicio(r).year for r in registros if T._inicio(r)} | {hoy.year}, reverse=True)
    ultimo = max((T._inicio(r) for r in registros if T._inicio(r)), default=None)
    c1, c2, c3, c4 = st.columns([2, 1, 1.4, 1.6])
    linea = c1.selectbox("Línea", lineas, key=f"{key}_linea")
    anio = c2.selectbox("Año", anios, key=f"{key}_anio")
    mes_def = ultimo.month if ultimo and ultimo.year == anio else (hoy.month if anio == hoy.year else 12)
    mes = c3.selectbox("Mes", list(range(1, 13)), index=mes_def - 1, format_func=lambda m: T.MESES[m - 1], key=f"{key}_mes")
    grupo = c4.segmented_control("Grupo", ["Todos", "Mantenimiento"], default="Todos", key=f"{key}_grupo")
    return linea, anio, mes, grupo == "Mantenimiento"


def _four_panel(registros, objetivos, anteriores, acciones, usuario, admin):
    if not registros and not objetivos:
        ui.estado_vacio("Todavía no hay paradas cargadas.",
                        "Subí el export del registro de paradas en la pestaña «Cargar registro».")
        return
    filtros = _filtros(registros, objetivos)
    if filtros is None:
        return
    linea, anio, mes, solo_mto = filtros
    ots = {o["id"]: o for o in st.session_state.get("ots", [])}
    for a in acciones:
        a["ot_codigo"] = (ots.get(a.get("ot_id")) or {}).get("codigo")
    fp = T.four_panel(registros, linea, anio, mes, objetivos, anteriores, acciones, solo_mto)

    c1, c2, c3, c4 = st.columns(4)
    delta_mes = (fp["horas_mes"] - fp["objetivo_mes"]) if fp["objetivo_mes"] is not None else None
    c1.metric(f"TNP {T.MESES[mes - 1].lower()}", f"{fp['horas_mes']:.1f} h",
              delta=f"{delta_mes:+.1f} h vs objetivo" if delta_mes is not None else None, delta_color="inverse")
    c2.metric("Objetivo del mes", f"{fp['objetivo_mes']:.1f} h" if fp["objetivo_mes"] is not None else "—")
    delta_acum = (fp["horas_acumuladas"] - fp["objetivo_acumulado"]) if fp["objetivo_acumulado"] is not None else None
    c3.metric(f"Acumulado {anio}", f"{fp['horas_acumuladas']:.1f} h",
              delta=f"{delta_acum:+.1f} h vs objetivo" if delta_acum is not None else None, delta_color="inverse")
    c4.metric("Paradas del mes", fp["eventos_mes"])

    izq, der = st.columns(2, gap="large")
    with izq:
        _panel_mensual(fp)
    with der:
        _panel_top(fp)
    izq, der = st.columns(2, gap="large")
    with izq:
        _panel_causas(fp)
    with der:
        _panel_acciones(fp, acciones, usuario, admin)
    _exportar(fp, registros, usuario)


def _grafico(graf):
    st.altair_chart(graf.configure_view(strokeWidth=0).configure_axis(labelFontSize=11, labelOverlap=False),
                    width="stretch", theme=None)


def _titulo_panel(texto):
    st.markdown(f"<div style='background:{NARANJA};color:white;padding:4px 10px;border-radius:4px;"
                f"font-weight:600;margin:8px 0 6px'>{ui.esc(texto)}</div>", unsafe_allow_html=True)


def _panel_mensual(fp):
    _titulo_panel("1 · TNP mensual vs. objetivo (horas)")
    df = pd.DataFrame(fp["mensual"])
    df["orden"] = df["mes"]
    barras = alt.Chart(df).mark_bar(color=AZUL, cornerRadiusTopLeft=2, cornerRadiusTopRight=2).encode(
        x=alt.X("nombre:N", sort=list(T.MESES_ABR), title=None, axis=alt.Axis(labelAngle=0)),
        y=alt.Y("horas:Q", title="Horas"),
        tooltip=[alt.Tooltip("nombre:N", title="Mes"), alt.Tooltip("horas:Q", title="TNP (h)", format=".1f"),
                 alt.Tooltip("objetivo:Q", title="Objetivo (h)", format=".1f")])
    texto = barras.mark_text(dy=-6, fontSize=10, color="#404040").encode(text=alt.Text("horas:Q", format=".1f"))
    capas = [barras, texto]
    if df["objetivo"].notna().any():
        capas.append(alt.Chart(df.dropna(subset=["objetivo"])).mark_line(color=NARANJA, strokeWidth=3, point=True).encode(
            x=alt.X("nombre:N", sort=list(T.MESES_ABR)), y="objetivo:Q"))
    _grafico(alt.layer(*capas).properties(height=260))
    if fp["anteriores"]:
        cols = st.columns(len(fp["anteriores"]))
        for c, a in zip(cols, fp["anteriores"]):
            c.metric(f"Total {a['anio']}", f"{a['horas']:.1f} h", help=f"Promedio {a['horas'] / 12:.1f} h/mes · {a['origen']}")
    tabla = pd.DataFrame([[m["horas"] for m in fp["mensual"]], [m["objetivo"] for m in fp["mensual"]],
                          [m["diferencia"] for m in fp["mensual"]]], index=["TNP real", "Objetivo", "Diferencia"],
                         columns=T.MESES_ABR)
    st.dataframe(tabla.style.format("{:.1f}", na_rep="—"), use_container_width=True)


def _panel_top(fp):
    _titulo_panel(f"2 · Top 10 razones TNP de {T.MESES[fp['mes'] - 1].lower()}")
    if not fp["top"]:
        st.caption("Sin paradas en el mes elegido.")
        return
    orden = [("✓ " if t["con_accion"] else "") + t["codigo"] for t in fp["top"]]
    filas = [{"causa": ("✓ " if t["con_accion"] else "") + t["codigo"], "subcodigo": s, "horas": h}
             for t in fp["top"] for s, h in t["subcodigos"].items()]
    graf = alt.Chart(pd.DataFrame(filas)).mark_bar().encode(
        y=alt.Y("causa:N", sort=orden, title=None, axis=alt.Axis(labelLimit=200)),
        x=alt.X("sum(horas):Q", title="Horas"),
        color=alt.Color("subcodigo:N", title="Subcódigo", scale=alt.Scale(range=PALETA),
                        legend=alt.Legend(orient="bottom", columns=3, labelLimit=160)),
        tooltip=[alt.Tooltip("causa:N", title="Causa"), alt.Tooltip("subcodigo:N", title="Subcódigo"),
                 alt.Tooltip("horas:Q", title="Horas", format=".2f")])
    _grafico(graf.properties(height=max(200, 32 * len(fp["top"]))))
    st.dataframe(pd.DataFrame([{"Acción": "✓" if t["con_accion"] else "", "Causa": t["codigo"], "Paradas": t["eventos"],
                                "Horas": t["horas"],
                                "Detalle": " · ".join(f"{s} {h:.1f} h" for s, h in t["subcodigos"].items())}
                               for t in fp["top"]]),
                 hide_index=True, use_container_width=True,
                 column_config={"Horas": st.column_config.NumberColumn(format="%.1f"),
                                "Acción": st.column_config.TextColumn(width="small", help="La causa ya tiene acción en el plan del mes.")})


def _panel_causas(fp):
    _titulo_panel(f"3 · Comparativa de causas {fp['anio']} (acumulado a {T.MESES[fp['mes'] - 1].lower()})")
    if not fp["causas"]:
        st.caption("Sin paradas en el año.")
        return
    causas = fp["causas"][:15]
    df = pd.DataFrame([{"causa": c["codigo"], "horas": c["horas"]} for c in causas])
    base = alt.Chart(df).encode(y=alt.Y("causa:N", sort="-x", title=None, axis=alt.Axis(labelLimit=200)),
                                x=alt.X("horas:Q", title="Horas"))
    graf = base.mark_bar(color=AZUL) + base.mark_text(align="left", dx=3, fontSize=10).encode(text=alt.Text("horas:Q", format=".1f"))
    _grafico(graf.properties(height=max(200, 28 * len(causas))))
    with st.expander("Ver por mes"):
        st.dataframe(pd.DataFrame([{"Causa": c["codigo"], **{T.MESES_ABR[m]: c["por_mes"][m] or None for m in range(fp["mes"])},
                                    "Total": c["horas"]} for c in fp["causas"]]).style.format(precision=1, na_rep=""),
                     hide_index=True, use_container_width=True)


def _panel_acciones(fp, acciones, usuario, admin):
    _titulo_panel("4 · Plan de acción")
    solo_mes = st.toggle("Solo el mes elegido", value=False, key="fp_acc_mes")
    lista = T.acciones_de(acciones, fp["linea"], fp["anio"], fp["mes"] if solo_mes else None)
    if lista:
        df = pd.DataFrame([{"id": a["id"], "Mes": T.MESES_ABR[int(a["mes"]) - 1], "Causa": a.get("codigo") or "",
                            "Issue": a.get("issue") or "", "Acción": a.get("accion") or "",
                            "Responsable": a.get("responsable") or "", "Fecha": ui.a_fecha(a.get("fecha_compromiso")),
                            "Estado": f"{EMOJI_ESTADO.get(a.get('estado'), '')} {a.get('estado') or ''}",
                            "OT": a.get("ot_codigo") or ""} for a in lista])
        evento = st.dataframe(df, hide_index=True, use_container_width=True, on_select="rerun", selection_mode="single-row",
                              key="fp_acciones", column_order=["Estado", "Mes", "Causa", "Issue", "Responsable", "Fecha", "Acción", "OT"],
                              column_config={"Fecha": st.column_config.DateColumn(format="DD/MM/YYYY")})
        sel = evento.selection.rows if evento and evento.selection else []
        if sel and sel[0] < len(lista):
            _detalle_accion(lista[sel[0]], fp, usuario, admin)
    else:
        st.caption("Sin acciones cargadas para esta línea y año.")
    if admin and st.button("Nueva acción", icon=":material/add:", key="fp_nueva_accion"):
        _dialogo_accion(None, fp, usuario)


def _detalle_accion(a, fp, usuario, admin):
    with st.container(border=True):
        st.markdown(f"**{ui.esc(a.get('issue') or '')}**  \n{ui.esc(a.get('accion') or '')}")
        partes = [f"Responsable: {a.get('responsable') or '—'}",
                  f"Fecha: {ui.fecha_corta(a.get('fecha_compromiso')) if a.get('fecha_compromiso') else '—'}",
                  f"Estado: {a.get('estado')}"]
        if a.get("ot_codigo"):
            partes.append(f"OT {a['ot_codigo']}")
        from views.paradas import item_activo_de
        item = item_activo_de("plan_accion", a["id"])
        if item:
            partes.append("Diferida a parada")
            if a.get("parada_item_id") != item["id"]:
                try:
                    from database import tnp_db
                    tnp_db.vincular_parada(a["id"], item["id"])
                except Exception:
                    pass
        st.caption(" · ".join(partes))
        if not admin:
            return
        c1, c2, c3, c4 = st.columns(4)
        if c1.button("Editar", key=f"fp_edit_{a['id']}", icon=":material/edit:", use_container_width=True):
            _dialogo_accion(a, fp, usuario)
        if a.get("ot_id"):
            if c2.button(f"Ver OT {a.get('ot_codigo') or ''}", key=f"fp_verot_{a['id']}", use_container_width=True,
                         icon=":material/open_in_new:"):
                st.session_state["ot_sel_codigo"] = a.get("ot_codigo")
                st.session_state["ir_a_ots"] = True
                st.rerun()
        elif c2.button("Crear OT", key=f"fp_ot_{a['id']}", icon=":material/build:", use_container_width=True, type="primary"):
            _dialogo_crear_ot(a, usuario)
        if not item and c3.button("Diferir a parada", key=f"fp_dif_{a['id']}", icon=":material/event_busy:",
                                  use_container_width=True):
            from views.paradas import dialogo_diferir
            texto = " · ".join(x for x in (a.get("issue"), a.get("accion")) if x)
            dialogo_diferir("plan_accion", a["id"], f"[TNP {a['linea']}] {texto}", a.get("activo_id"), usuario)
        with c4:
            if ui.boton_confirmar("Borrar", f"fp_borrar_{a['id']}", "¿Borrar esta acción del plan?", texto_confirmar="Sí, borrar",
                                  use_container_width=True):
                from database import tnp_db
                tnp_db.borrar_accion(a["id"])
                _flash("Acción borrada.")
                st.rerun()


@st.dialog("Acción del plan", width="large")
def _dialogo_accion(a, fp, usuario):
    a = a or {}
    from database import tnp_db
    causas = [t["codigo"] for t in fp["top"]] + [c["codigo"] for c in fp["causas"] if c["codigo"] not in [t["codigo"] for t in fp["top"]]]
    c1, c2 = st.columns(2)
    mes = c1.selectbox("Mes", list(range(1, 13)), index=int(a.get("mes") or fp["mes"]) - 1,
                       format_func=lambda m: T.MESES[m - 1], key="acc_mes")
    opciones = [None] + causas + ([a["codigo"]] if a.get("codigo") and a["codigo"] not in causas else [])
    codigo = c2.selectbox("Causa (código)", opciones, index=opciones.index(a.get("codigo")) if a.get("codigo") in opciones else 0,
                          format_func=lambda c: c or "—", key="acc_codigo")
    issue = st.text_input("Issue *", value=a.get("issue") or "", key="acc_issue", placeholder="Qué problema se ataca")
    accion = st.text_area("Acción", value=a.get("accion") or "", key="acc_accion", height=80)
    c1, c2, c3 = st.columns(3)
    responsable = c1.text_input("Responsable", value=a.get("responsable") or "", key="acc_resp")
    fecha = c2.date_input("Fecha compromiso", value=ui.a_fecha(a.get("fecha_compromiso")), format="DD/MM/YYYY", key="acc_fecha")
    estado = c3.selectbox("Estado", T.ESTADOS_ACCION, index=T.ESTADOS_ACCION.index(a.get("estado") or "Pendiente"), key="acc_estado")
    from views.selector_activo import selector_activo
    activo = selector_activo("Equipo (opcional, para la OT)", key="acc_activo", valor=a.get("activo_id"))
    if st.button("Guardar", type="primary", use_container_width=True, key="acc_guardar"):
        if not issue.strip():
            st.error("Escribí el issue.")
            return
        datos = {"linea": a.get("linea") or fp["linea"], "anio": a.get("anio") or fp["anio"], "mes": mes, "codigo": codigo,
                 "issue": issue.strip(), "accion": accion.strip() or None, "responsable": responsable.strip() or None,
                 "fecha_compromiso": fecha, "estado": estado, "activo_id": activo}
        try:
            tnp_db.guardar_accion(datos, a.get("id"), _nombre(usuario))
        except Exception as e:
            st.error(str(e))
            return
        _flash("Acción guardada.")
        st.rerun()


@st.dialog("Crear OT desde la acción")
def _dialogo_crear_ot(a, usuario):
    from database import tnp_db
    st.caption("Se crea una OT correctiva vinculada a esta acción; la acción pasa a «En proceso».")
    st.markdown(f"**{ui.esc(a.get('issue') or '')}**  \n{ui.esc(a.get('accion') or '')}")
    from views.selector_activo import selector_activo
    activo = selector_activo("Equipo de la OT", key="acc_ot_activo", valor=a.get("activo_id"),
                             help="Si lo dejás vacío se usa el nodo mapeado para la causa.")
    if st.button("Crear OT", type="primary", use_container_width=True, key="acc_ot_ok"):
        try:
            r = tnp_db.accion_crear_ot(a["id"], _nombre(usuario), activo)
        except Exception as e:
            st.error(str(e))
            return
        st.session_state.pop("ots", None)
        st.session_state["ot_sel_codigo"] = r.get("codigo")
        st.session_state["ir_a_ots"] = True
        st.rerun()


def _exportar(fp, registros, usuario):
    st.divider()
    c1, c2, _ = st.columns([1, 1, 2])
    base = f"FourPanel_TNP_{fp['linea']}_{fp['anio']}_{fp['mes']:02d}"
    datos_anio = T.filtrar(registros, fp["linea"], fp["anio"], solo_mantenimiento=fp["solo_mantenimiento"])
    try:
        xlsx = T.excel_four_panel(fp, datos_anio, st.session_state.get("maquinas", []), generado_por=_nombre(usuario))
        c1.download_button("Excel (con datos para Power BI)", xlsx, f"{base}.xlsx", icon=":material/table_view:",
                           mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", use_container_width=True)
    except Exception as e:
        ui.error_amigable("No se pudo armar el Excel.", e)
    try:
        pdf = T.pdf_four_panel(fp, generado_por=_nombre(usuario))
        c2.download_button("PDF", pdf, f"{base}.pdf", icon=":material/picture_as_pdf:", mime="application/pdf",
                           use_container_width=True)
    except Exception as e:
        ui.error_amigable("No se pudo armar el PDF.", e)


# ------------------------------------------------------------------
# Cargar el export
# ------------------------------------------------------------------
def _cargar(usuario):
    from database import tnp_db
    st.markdown("Arrastrá el **export del registro de paradas** del sistema de producción (Excel .xlsx o CSV). "
                "Podés subir el mismo archivo varias veces: los eventos ya cargados se actualizan, no se duplican.")
    n = st.session_state.get("tnp_carga_n", 0)
    archivo = st.file_uploader("Registro de paradas", type=["xlsx", "xlsm", "csv"], key=f"tnp_archivo_{n}")
    if archivo is None:
        return
    try:
        filas, avisos = T.leer_export(archivo.getvalue())
    except Exception as e:
        st.error(str(e) if isinstance(e, ValueError) else "No se pudo leer el archivo.")
        return
    if not filas:
        st.warning("El archivo no tiene paradas.")
        return
    try:
        cargados = tnp_db.ids_cargados(tuple(f["codigo_evento"] for f in filas))
    except Exception:
        cargados = set()
    res = T.resumen_carga(filas, cargados)
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Paradas en el archivo", res["filas"])
    c2.metric("Nuevas", res["nuevos"])
    c3.metric("Ya cargadas (se actualizan)", res["ya_cargados"])
    c4.metric("Horas", f"{res['horas']:.1f}")
    st.caption(f"Líneas: {', '.join(res['lineas'])} · del {res['desde']:%d/%m/%Y %H:%M} al {res['hasta']:%d/%m/%Y %H:%M}")
    for a in avisos[:15]:
        st.warning(a)
    if len(avisos) > 15:
        st.caption(f"… y {len(avisos) - 15} aviso(s) más.")
    vista = pd.DataFrame(filas)
    vista["Estado"] = ["Ya cargada" if f["codigo_evento"] in cargados else "Nueva" for f in filas]
    st.dataframe(vista.rename(columns={"codigo_evento": "Evento", "maquina": "Máquina", "inicio": "Inicio", "fin": "Fin",
                                       "minutos": "Min", "usuario": "Usuario", "turno": "Turno", "grupo": "Grupo",
                                       "codigo": "Código", "subcodigo": "Subcódigo", "motivo": "Motivo",
                                       "observaciones": "Observaciones"}),
                 hide_index=True, use_container_width=True, height=320,
                 column_config={"Inicio": st.column_config.DatetimeColumn(format="DD/MM/YYYY HH:mm"),
                                "Fin": st.column_config.DatetimeColumn(format="DD/MM/YYYY HH:mm"),
                                "Evento": st.column_config.NumberColumn(format="%d")})
    if st.button(f"Cargar {res['filas']} parada(s)", type="primary", icon=":material/upload:", key="tnp_cargar"):
        try:
            r = tnp_db.importar(T.para_rpc(filas), archivo.name, _nombre(usuario))
        except Exception as e:
            ui.error_amigable(f"No se pudo cargar el registro: {e}", e)
            return
        st.session_state["tnp_carga_n"] = n + 1
        _flash(f"Registro cargado: {r['nuevos']} parada(s) nuevas y {r['actualizados']} actualizadas.")
        st.rerun()


# ------------------------------------------------------------------
# Mapeo de causas al árbol
# ------------------------------------------------------------------
def _mapeo(registros, mapeos, usuario):
    from database import tnp_db
    maquinas = st.session_state.get("maquinas", [])
    arbol = A.Arbol(maquinas)
    st.markdown("Cada **máquina + código + subcódigo** del registro se asigna a un nodo del árbol. Lo que no tiene "
                "mapeo propio queda en la máquina raíz (o sin equipo si la línea tampoco está mapeada).")
    sin_raiz = T.maquinas_sin_raiz(registros, mapeos)
    if sin_raiz:
        st.warning("Líneas del registro sin máquina raíz asignada: " + ", ".join(sin_raiz))
        with st.form("tnp_raiz"):
            c1, c2 = st.columns([1, 2])
            linea = c1.selectbox("Línea del registro", sin_raiz)
            from views.selector_activo import selector_activo
            nodo = selector_activo("Máquina del árbol *", key="tnp_raiz_nodo", maquinas=maquinas)
            if st.form_submit_button("Asignar", type="primary"):
                _guardar_mapeo(tnp_db, linea, None, None, nodo, usuario)

    pares = T.pares_sin_mapear(registros, mapeos)
    st.subheader(f"Pares sin mapear ({len(pares)})")
    if pares:
        st.caption("Los que suman más horas primero. Elegí el par y el componente.")
        etiquetas = [f"{p['maquina']} · {p['codigo']} › {p['subcodigo'] or '—'}  ({p['eventos']} paradas, {p['horas']:.1f} h)"
                     for p in pares]
        i = st.selectbox("Par", range(len(pares)), format_func=lambda k: etiquetas[k], key="tnp_par")
        p = pares[i]
        raiz = next((m["activo_id"] for m in mapeos if m["maquina"].lower() == p["maquina"].lower() and not m.get("codigo")), None)
        opciones = sorted(A.subarbol_ids(maquinas, raiz), key=lambda x: arbol.etiqueta(x)) if raiz else arbol.opciones(True)
        c1, c2 = st.columns([3, 1])
        nodo = c1.selectbox("Componente del árbol", opciones, index=None, format_func=arbol.etiqueta, key=f"tnp_par_nodo_{i}",
                            placeholder="Escribí código o nombre")
        nivel = c2.radio("Aplica a", ["Código + subcódigo", "Todo el código"], key=f"tnp_par_nivel_{i}",
                         disabled=not p["subcodigo"])
        if st.button("Guardar mapeo", type="primary", key="tnp_par_ok", disabled=nodo is None):
            sub = p["subcodigo"] if nivel == "Código + subcódigo" else None
            _guardar_mapeo(tnp_db, p["maquina"], p["codigo"], sub, nodo, usuario)
    else:
        st.caption("Todo mapeado.")

    st.subheader(f"Mapeos guardados ({len(mapeos)})")
    if mapeos:
        df = pd.DataFrame([{"id": m["id"], "Máquina": m["maquina"], "Código": m.get("codigo") or "(toda la línea)",
                            "Subcódigo": m.get("subcodigo") or "", "Nodo": arbol.etiqueta(m["activo_id"])
                            if m["activo_id"] in arbol.nodos else m["activo_id"]}
                           for m in sorted(mapeos, key=lambda m: (m["maquina"].lower(), m.get("codigo") or "", m.get("subcodigo") or ""))])
        ev = st.dataframe(df, hide_index=True, use_container_width=True, on_select="rerun", selection_mode="single-row",
                          key="tnp_mapeos", column_order=["Máquina", "Código", "Subcódigo", "Nodo"])
        sel = ev.selection.rows if ev and ev.selection else []
        if sel and sel[0] < len(df):
            m = next(x for x in mapeos if x["id"] == int(df.iloc[sel[0]]["id"]))
            if ui.boton_confirmar("Quitar este mapeo", "tnp_quitar_mapeo",
                                  "Las paradas vuelven al nivel anterior (código o máquina raíz). ¿Confirmás?",
                                  texto_confirmar="Sí, quitar"):
                _guardar_mapeo(tnp_db, m["maquina"], m.get("codigo"), m.get("subcodigo"), None, usuario)


def _guardar_mapeo(tnp_db, maquina, codigo, subcodigo, nodo, usuario):
    try:
        r = tnp_db.guardar_mapeo(maquina, codigo, subcodigo, nodo, _nombre(usuario))
    except Exception as e:
        st.error(str(e))
        return
    _flash(f"Mapeo guardado. {r.get('reubicados', 0)} parada(s) reubicadas en el árbol.")
    st.rerun()


# ------------------------------------------------------------------
# Objetivos
# ------------------------------------------------------------------
def _objetivos(registros, objetivos, anteriores):
    from database import tnp_db
    lineas = sorted(set(T.lineas(registros)) | {o["linea"] for o in objetivos} | {a["linea"] for a in anteriores}, key=str.casefold)
    c1, c2, c3 = st.columns([2, 1, 2])
    nueva = c3.text_input("…u otra línea", key="obj_nueva", placeholder="Ej.: LB3")
    linea = nueva.strip() or c1.selectbox("Línea", lineas or ["—"], key="obj_linea")
    anio = c2.number_input("Año", min_value=2015, max_value=2100, value=ui.hoy().year, step=1, key="obj_anio")
    if not linea or linea == "—":
        st.caption("Cargá el registro o escribí la línea.")
        return
    actual = T.objetivo_por_mes(objetivos, linea, int(anio))
    st.markdown(f"**Horas objetivo de TNP por mes · {linea} {int(anio)}**")
    df = pd.DataFrame([actual], columns=T.MESES_ABR)
    editado = st.data_editor(df, hide_index=True, use_container_width=True, key=f"obj_ed_{linea}_{anio}",
                             column_config={m: st.column_config.NumberColumn(min_value=0, step=0.5, format="%.1f")
                                            for m in T.MESES_ABR})
    c1, c2 = st.columns([1, 3])
    pegar = c2.number_input("Mismo objetivo para todos los meses (h)", min_value=0.0, step=1.0, value=None, key="obj_todos")
    if c1.button("Guardar objetivos", type="primary", key="obj_guardar"):
        nuevos = [pegar] * 12 if pegar is not None else [None if pd.isna(v) else float(v) for v in editado.iloc[0].tolist()]
        try:
            for m, (antes, ahora) in enumerate(zip(actual, nuevos), start=1):
                if antes != ahora:
                    tnp_db.guardar_objetivo(linea, int(anio), m, ahora)
        except Exception as e:
            st.error(str(e))
            return
        _flash("Objetivos guardados.")
        st.rerun()

    st.markdown("**Totales de años anteriores** (solo si esos años no están en el registro cargado)")
    previos = {int(a["anio"]): a["horas"] for a in anteriores if a["linea"].lower() == linea.lower()}
    filas = [{"Año": a, "Horas": previos.get(a)} for a in range(int(anio) - 3, int(anio))]
    ed = st.data_editor(pd.DataFrame(filas), hide_index=True, key=f"ant_ed_{linea}_{anio}", disabled=["Año"],
                        column_config={"Año": st.column_config.NumberColumn(format="%d"),
                                       "Horas": st.column_config.NumberColumn(min_value=0, format="%.1f")})
    if st.button("Guardar años anteriores", key="ant_guardar"):
        try:
            for _, f in ed.iterrows():
                h = None if pd.isna(f["Horas"]) else float(f["Horas"])
                if previos.get(int(f["Año"])) != h:
                    tnp_db.guardar_anio_anterior(linea, int(f["Año"]), h)
        except Exception as e:
            st.error(str(e))
            return
        _flash("Años anteriores guardados.")
        st.rerun()


# ------------------------------------------------------------------
# MTBF / MTTR
# ------------------------------------------------------------------
def _indicadores(registros):
    st.caption("Con las paradas del grupo Mantenimiento del registro, ubicadas en el árbol por el mapeo de causas. "
               "Cada componente suma también a su conjunto y a su máquina.")
    hoy = ui.hoy()
    c1, c2 = st.columns(2)
    desde = c1.date_input("Desde", value=hoy - timedelta(days=365), format="DD/MM/YYYY", key="mtbf_desde")
    hasta = c2.date_input("Hasta", value=hoy, format="DD/MM/YYYY", key="mtbf_hasta")
    if not isinstance(desde, date) or not isinstance(hasta, date) or desde > hasta:
        return
    filas = T.mtbf_mttr(registros, st.session_state.get("maquinas", []), desde, hasta)
    if not filas:
        st.info("Sin paradas de mantenimiento ubicadas en el árbol en ese período. Revisá el mapeo de causas.")
        return
    st.dataframe(pd.DataFrame([{"Equipo": "  " * f["nivel"] + f["ruta"].split(A.SEPARADOR)[-1], "Ruta": f["ruta"],
                                "Paradas": f["eventos"], "Horas de parada": f["horas_paro"], "MTTR (h)": f["mttr_h"],
                                "MTBF (h)": f["mtbf_h"]} for f in filas]),
                 hide_index=True, use_container_width=True,
                 column_config={"Horas de parada": st.column_config.NumberColumn(format="%.1f"),
                                "MTTR (h)": st.column_config.NumberColumn(format="%.2f"),
                                "MTBF (h)": st.column_config.NumberColumn(format="%.0f")})
