"""
Historial de fallas: búsqueda libre (por similitud, sin tildes ni orden de palabras) y filtros por máquina,
subárbol, fechas, modo de falla y especialidad. Exporta a Excel con el formato de la empresa.
También se edita el catálogo de modos de falla (solo coordinador).
"""
import pandas as pd
import streamlit as st

from database import arbol as A
from database import fallas_similares as F
from database.permisos import solo_lectura
from views import ui


def _datos():
    from database.conection import get_fallas
    fallas = st.session_state.get("fallas")
    if fallas is None:
        try:
            fallas = get_fallas()
        except Exception:
            fallas = []
    return F.historial(st.session_state.get("ots", []), fallas, st.session_state.get("maquinas", []),
                       F.modos(), st.session_state.get("tecnicos", []))


def render_historial_fallas(usuario=None):
    usuario = usuario or st.session_state.get("usuario_actual") or {}
    ui.encabezado("Historial de fallas", "Qué falló, por qué y cómo se resolvió. Buscá antes de reparar: puede que ya haya pasado.")
    lectura = solo_lectura(usuario)
    es_admin = "admin" in str(usuario.get("rol") or "")
    if es_admin:
        tab_hist, tab_modos = st.tabs(["Historial", "Modos de falla"])
        with tab_modos:
            _modos_de_falla()
        with tab_hist:
            _historial(usuario)
    else:
        _historial(usuario, lectura)


def _historial(usuario, lectura=False):
    maquinas = st.session_state.get("maquinas", [])
    arbol = A.Arbol(maquinas)
    filas = _datos()

    texto = st.text_input("Buscar", placeholder="Ej.: pierde aceite el reductor · ruido rodamiento · corte de film",
                          key="hist_texto", help="No importan las tildes ni el orden de las palabras.")
    with st.expander("Filtros", expanded=False):
        c1, c2 = st.columns(2)
        raices = [r for r in arbol.raices() if any(f.get("raiz_id") == r for f in filas)] or arbol.raices()
        maq_sel = c1.multiselect("Máquina", raices, format_func=arbol.etiqueta, key="hist_maq")
        from views.selector_activo import selector_activo
        with c2:
            sub = selector_activo("Equipo o parte (incluye lo que cuelga)", key="hist_sub",
                                  help="Muestra las fallas de ese nodo y de todo lo que tiene debajo.")
        c3, c4 = st.columns(2)
        desde = c3.date_input("Desde", value=None, format="DD/MM/YYYY", key="hist_desde")
        hasta = c4.date_input("Hasta", value=None, format="DD/MM/YYYY", key="hist_hasta")
        c5, c6 = st.columns(2)
        modos = F.modos()
        nombre_modo = {m["id"]: m["nombre"] for m in modos}
        modos_sel = c5.multiselect("Modo de falla", list(nombre_modo), format_func=nombre_modo.get, key="hist_modos")
        especialidades = sorted({f["especialidad"] for f in filas if f.get("especialidad")} | set(F.ESPECIALIDADES))
        esp_sel = c6.multiselect("Especialidad", especialidades, key="hist_esp")
        origen = st.segmented_control("Origen", ["ot", "falla"], selection_mode="multi", default=["ot", "falla"],
                                      format_func={"ot": "OTs correctivas", "falla": "Fallas y RCA"}.get, key="hist_origen")

    activos = set()
    for r in maq_sel:
        activos |= A.subarbol_ids(maquinas, r)
    if sub is not None:
        sub_ids = A.subarbol_ids(maquinas, sub)
        activos = (activos & sub_ids) if maq_sel else sub_ids
    lista = F.filtrar(filas, activos=activos or None, desde=desde, hasta=hasta, modos_ids=set(modos_sel) or None,
                      especialidades=set(esp_sel) or None, origenes=set(origen or []) or {"__ninguno__"})

    parecido = {}
    if len(F.normalizar(texto)) >= F.MINIMO_TEXTO:
        for r in F.buscar(texto, None, limite=300):
            parecido[(r.get("origen"), r.get("ot_id") or r.get("falla_id"))] = float(r.get("similitud") or 0)
        lista = [f for f in lista if (f["origen"], f["ot_id"] or f["falla_id"]) in parecido]
        lista.sort(key=lambda f: -parecido[(f["origen"], f["ot_id"] or f["falla_id"])])
    elif texto.strip():
        st.caption("Escribí un poco más para buscar.")

    m1, m2, m3 = st.columns(3)
    m1.metric("Fallas", len(lista))
    m2.metric("Equipos distintos", len({f["activo_id"] for f in lista if f.get("activo_id")}))
    horas = sum(float(f.get("horas_paro") or 0) for f in lista)
    m3.metric("Horas de parada", f"{horas:.1f} h")

    if not lista:
        ui.estado_vacio("No hay fallas con estos filtros." if filas else "Todavía no hay fallas cerradas.",
                        "Cada OT correctiva que se cierra con síntoma, causa y solución queda acá.")
        return

    tabla = pd.DataFrame([{
        "Fecha": f.get("fecha"), "Código": f.get("codigo"), "Máquina": f.get("maquina"), "Equipo": f.get("ruta"),
        "Síntoma": f.get("sintoma"), "Causa": f.get("causa"), "Solución": f.get("solucion"),
        "Modo de falla": f.get("modo_falla"), "Especialidad": f.get("especialidad"),
        **({"Parecido": round(parecido[(f["origen"], f["ot_id"] or f["falla_id"])] * 100)} if parecido else {}),
    } for f in lista])
    config = {"Fecha": st.column_config.DateColumn("Fecha", format="DD/MM/YYYY"),
              "Síntoma": st.column_config.TextColumn("Síntoma", width="medium"),
              "Causa": st.column_config.TextColumn("Causa", width="medium"),
              "Solución": st.column_config.TextColumn("Solución", width="medium"),
              "Parecido": st.column_config.ProgressColumn("Parecido", format="%d %%", min_value=0, max_value=100)}
    evento = st.dataframe(tabla, hide_index=True, use_container_width=True, column_config=config,
                          on_select="rerun", selection_mode="single-row", key="hist_tabla")
    elegidas = evento.selection.rows if evento and evento.selection else []
    if elegidas:
        _detalle(lista[elegidas[0]], usuario)

    filtros = []
    if texto.strip():
        filtros.append(f"búsqueda «{texto.strip()}»")
    if maq_sel:
        filtros.append("máquina: " + ", ".join(arbol.nombre(r) for r in maq_sel))
    if sub is not None:
        filtros.append(f"equipo: {arbol.ruta(sub)}")
    if modos_sel:
        filtros.append("modo: " + ", ".join(nombre_modo[m] for m in modos_sel))
    if esp_sel:
        filtros.append("especialidad: " + ", ".join(esp_sel))
    st.download_button("Descargar Excel", F.excel_historial(lista, usuario.get("nombre"), desde, hasta, "; ".join(filtros)),
                       file_name=_nombre_archivo(desde, hasta), icon=":material/download:",
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


def _nombre_archivo(desde, hasta):
    from database import excel_marca as X
    return X.nombre_archivo("Historial_fallas", desde, hasta) if desde and hasta else X.nombre_archivo("Historial_fallas")


def _detalle(f, usuario):
    with st.container(border=True):
        st.markdown(f"**{ui.texto_md(f.get('codigo') or '')}** · {ui.fecha_corta(f.get('fecha'))}"
                    + (f" · {ui.texto_md(f['tecnico'])}" if f.get("tecnico") else ""))
        if f.get("ruta"):
            st.caption(ui.texto_md(f["ruta"]))
        st.markdown(f"**Síntoma:** {ui.texto_md(f.get('sintoma') or '—')}  \n"
                    f"**Causa:** {ui.texto_md(f.get('causa') or '—')}  \n"
                    f"**Solución:** {ui.texto_md(f.get('solucion') or '—')}")
        rol = str(usuario.get("rol") or "")
        if f.get("ot_id") and ("admin" in rol or "gerente" in rol):
            if st.button("Abrir la OT", key="hist_abrir", icon=":material/open_in_new:"):
                st.session_state["ot_sel_codigo"] = f.get("codigo")
                st.session_state["ir_a_ots"] = True
                st.rerun()
        elif f.get("falla_id") and "admin" in rol:
            if st.button("Abrir el análisis (RCA)", key="hist_abrir_rca", icon=":material/open_in_new:"):
                st.session_state["falla_abierta_id"] = f.get("falla_id")
                st.session_state["ir_a_fallas"] = True
                st.rerun()


def _modos_de_falla():
    st.caption("Catálogo que se elige al cerrar una OT correctiva. Desactivá los que no se usen en vez de borrarlos "
               "(así el historial no pierde el dato).")
    modos = F.modos()
    if not modos:
        st.warning("Todavía no existe el catálogo: falta aplicar la migración 12 en la base.")
        return
    df = pd.DataFrame([{"id": m["id"], "Modo de falla": m["nombre"], "Orden": m.get("orden") or 0,
                        "Activo": m.get("activo") is not False} for m in modos])
    editado = st.data_editor(df, hide_index=True, use_container_width=True, num_rows="dynamic", key="modos_editor",
                             column_config={"id": None,
                                            "Modo de falla": st.column_config.TextColumn(required=True),
                                            "Orden": st.column_config.NumberColumn(step=10, default=500),
                                            "Activo": st.column_config.CheckboxColumn(default=True)})
    if st.button("Guardar modos de falla", type="primary"):
        previos = {m["id"]: m for m in modos}
        cambios = 0
        try:
            for _, fila in editado.iterrows():
                nombre = str(fila.get("Modo de falla") or "").strip()
                if not nombre:
                    continue
                mid = fila.get("id")
                mid = int(mid) if pd.notna(mid) else None
                orden = int(fila.get("Orden")) if pd.notna(fila.get("Orden")) else 500
                activo = bool(fila.get("Activo")) if pd.notna(fila.get("Activo")) else True
                previo = previos.get(mid)
                if previo and (previo["nombre"], previo.get("orden") or 0, previo.get("activo") is not False) == (nombre, orden, activo):
                    continue
                F.guardar_modo(nombre, orden, mid, activo)
                cambios += 1
        except ValueError as e:
            st.error(str(e))
            return
        except Exception as e:
            ui.error_amigable("No se pudieron guardar los modos de falla.", e)
            return
        F.refrescar_modos()
        st.success(f"Listo: {cambios} cambio(s)." if cambios else "No había cambios.")

