import base64
import re
from datetime import date, datetime

import pandas as pd
import streamlit as st
from database.conection import insert_falla, update_falla, get_fallas
from database import fallas_rca as R
from views import ui

def render_fallas():
    ui.encabezado("Fallas y RCA", "Registro de fallas y análisis de causa raíz (5 porqués, Ishikawa).")

    if not st.session_state.maquinas:
        ui.estado_vacio("Todavía no hay máquinas cargadas.")
        return

    # Detalle de una falla (análisis RCA)
    if st.session_state.get("falla_abierta_id"):
        render_falla_detalle(st.session_state.falla_abierta_id)
        return

    dict_m = {m["id"]: m["nombre"] for m in st.session_state.maquinas}
    with st.expander("Registrar nueva falla"):
        with st.form("form_nueva_falla", clear_on_submit=True):
            maquina_id = st.selectbox("Máquina *", list(dict_m.keys()), index=None, placeholder="Escribí para buscar",
                                      format_func=lambda x: dict_m[x])
            c1, c2 = st.columns(2)
            fecha = c1.date_input("Fecha", value=ui.hoy(), format="DD/MM/YYYY")
            tecnico = c2.text_input("Técnico asignado")
            sintomas = st.text_input("Síntomas previos", placeholder="¿Hubo algún aviso antes?")
            descripcion = st.text_area("Descripción de la falla *", placeholder="¿Qué ocurrió y qué daños se observan?")
            if st.form_submit_button("Registrar falla", type="primary"):
                if maquina_id is None or not descripcion.strip():
                    st.error("Elegí la máquina y describí la falla.")
                else:
                    try:
                        insert_falla({
                            "maquina_id": maquina_id, "fecha_deteccion": fecha.strftime("%Y-%m-%d"), "tecnico": tecnico,
                            "sintomas": sintomas, "descripcion": descripcion, "estado": "Abierta",
                            "metodo_rca": None, "rca": {}, "causa_raiz": "", "accion": ""
                        })
                    except Exception as e:
                        detalle = getattr(e, "message", None) or str(e)
                        codigo = getattr(e, "code", None)
                        st.error(f"No se pudo registrar la falla: {detalle}" + (f" (código {codigo})" if codigo else ""))
                    else:
                        st.session_state.fallas = get_fallas()
                        st.success("Falla registrada.")
                        st.rerun()

    fallas = st.session_state.fallas
    if not fallas:
        ui.estado_vacio("No hay fallas registradas.")
        return
    filtro = st.pills("Estado", ["Abiertas", "Cerradas", "Todas"], default="Abiertas", key="fallas_filtro",
                      label_visibility="collapsed") or "Abiertas"
    lista = [f for f in fallas if filtro == "Todas" or (f.get("estado") == "Cerrada") == (filtro == "Cerradas")]
    lista = sorted(lista, key=lambda f: str(f.get("fecha_deteccion") or ""), reverse=True)
    if not lista:
        st.caption("No hay fallas con este filtro.")
    for f in lista:
        with st.container(border=True):
            c1, c2 = st.columns([5, 1.4], vertical_alignment="center")
            c1.markdown(f"**{ui.texto_md(dict_m.get(f.get('maquina_id'), 'Máquina'))}** · {ui.fecha_corta(f.get('fecha_deteccion'))} "
                        f"{ui.etiqueta_estado(f.get('estado'))}  \n{ui.texto_md((f.get('descripcion') or '')[:120])}")
            if c2.button("Analizar" if f.get("estado") != "Cerrada" else "Ver análisis", key=f"view_{f.get('id')}",
                         use_container_width=True):
                st.session_state.falla_abierta_id = f.get("id")
                st.rerun()


def _guardar_falla(falla_id, patch) -> bool:
    """Actualiza la falla y refresca la lista. Si Supabase rechaza el cambio,
    muestra el mensaje real en pantalla en vez de cortar la app."""
    try:
        update_falla(falla_id, patch)
    except Exception as e:
        detalle = getattr(e, "message", None) or str(e)
        codigo = getattr(e, "code", None)
        st.error(f"No se pudo guardar la falla: {detalle}" + (f" (código {codigo})" if codigo else ""))
        return False
    st.session_state.fallas = get_fallas()
    return True


def _pedir_analisis_ia(falla, maquina):
    """Pide a la IA un borrador del análisis. Devuelve el borrador o None (y muestra el error)."""
    from database import fallas_ia
    try:
        return fallas_ia.analizar_falla(falla, maquina, st.session_state.get("fallas", []))
    except Exception as e:
        st.error(f"No se pudo obtener el análisis de la IA: {e}")
        return None


def _logo_y_empresa():
    config = st.session_state.get("config_empresa", {}) or {}
    logo = None
    if config.get("logo_base64"):
        try:
            logo = base64.b64decode(config["logo_base64"])
        except Exception:
            logo = None
    return config.get("nombre_empresa") or "", logo


def _valor(v):
    """Celda de st.data_editor -> texto limpio ('' si está vacía)."""
    if v is None:
        return ""
    try:
        if pd.isna(v):
            return ""
    except (TypeError, ValueError):
        pass
    if isinstance(v, (date, datetime)):
        return R.fecha_iso(v)
    return str(v).strip()


def _filas_editor(df, columnas, obligatorio):
    filas = []
    for registro in df.to_dict("records"):
        fila = {c: _valor(registro.get(c)) for c in columnas}
        if fila[obligatorio]:
            filas.append(fila)
    return filas


def _tabla(filas, columnas, fechas=()):
    datos = [{c: (R.a_date(f.get(c)) if c in fechas else f.get(c, "")) for c in columnas} for f in filas]
    return pd.DataFrame(datos, columns=list(columnas))


def _texto_costo(rca, maquina):
    monto, aviso = R.costo_parada(rca, maquina)
    return ui.formato_gs(monto) if monto is not None else aviso


def render_falla_detalle(falla_id):
    falla = next((f for f in st.session_state.fallas if f["id"] == falla_id), None)
    if not falla:
        st.session_state.falla_abierta_id = None
        st.rerun()

    if st.button("← Volver al listado", type="tertiary"):
        st.session_state.falla_abierta_id = None
        st.rerun()

    dict_m = {m["id"]: m for m in st.session_state.maquinas}
    m = dict_m.get(falla.get("maquina_id"), {})

    st.subheader(f"Análisis de falla: {m.get('nombre', '—')}")
    st.info(f"**Descripción:** {ui.texto_md(falla.get('descripcion'))}\n\n"
            + (f"**Síntomas previos:** {ui.texto_md(falla.get('sintomas'))}\n\n" if falla.get("sintomas") else "")
            + f"**Fecha:** {ui.fecha_corta(falla.get('fecha_deteccion'))} · **Técnico:** {ui.texto_md(falla.get('tecnico') or '—')}")

    cerrada = falla.get("estado") == "Cerrada"
    ver = st.session_state.get(f"rca_ver_{falla_id}", 0)

    def k(nombre):
        return f"rca_{nombre}_{falla_id}_{ver}"

    # Lo que se muestra: un borrador de la IA si lo hay, si no lo guardado
    base = st.session_state.get(f"rca_base_{falla_id}") or R.normalizar_rca(falla)
    causa_base = st.session_state.get(f"rca_causa_{falla_id}", falla.get("causa_raiz") or "")

    pedir_ia = False
    zona_ia = st.empty()
    if not cerrada:
        vacio = not any(base["ishikawa"].values()) and not any(base["porques"]) and not causa_base
        c1, c2 = st.columns([1.3, 3], vertical_alignment="center")
        pedir_ia = c1.button("🤖 Completar con IA" if vacio else "🤖 Volver a sugerir con IA",
                             type="primary" if vacio else "secondary", use_container_width=True,
                             help="Completa el Ishikawa, los 5 porqués, la causa raíz, el plan de acción y las "
                                  "revisiones. No toca el impacto ni los participantes. Tarda hasta 1 minuto.")
        c2.caption("La IA arma una propuesta con los datos de la falla y el historial de la máquina. "
                   "Revisala y ajustala con lo que vean en planta: nada se guarda hasta que toques Guardar o Cerrar.")
        zona_ia = st.empty()

    # ---------- 1. Impacto ----------
    st.markdown("#### 1. Impacto de la falla")
    c1, c2 = st.columns(2)
    horas = c1.number_input("Horas de parada", min_value=0.0, step=0.5, format="%.1f",
                            value=float(base["impacto"]["horas_parada"] or 0), key=k("horas"), disabled=cerrada)
    costo_hora = base["impacto"].get("costo_hora") or float(m.get("costo_hora_parada") or 0)
    impacto = {"horas_parada": horas, "costo_hora": costo_hora}
    with c2:
        st.markdown("**Costo estimado de la parada**")
        st.markdown(_texto_costo({"impacto": impacto}, m))
        if costo_hora:
            st.caption(f"{ui.formato_gs(costo_hora)} por hora de parada")
        else:
            st.caption("El costo por hora de parada se carga en Máquinas.")
    columnas = st.columns(len(R.AREAS_IMPACTO))
    for col, (clave, nombre) in zip(columnas, R.AREAS_IMPACTO):
        impacto[clave] = col.checkbox(f"Afectó {nombre.lower()}", value=base["impacto"].get(clave, False),
                                      key=k(f"area_{clave}"), disabled=cerrada)
    impacto["detalle"] = st.text_input("Detalle del impacto", value=base["impacto"].get("detalle", ""),
                                       placeholder="Ej.: se perdió un lote, se paró la línea 2...",
                                       key=k("impacto_detalle"), disabled=cerrada)

    # ---------- 2. Ishikawa ----------
    st.markdown("#### 2. Diagrama de Ishikawa (6M)")
    st.caption("Anotá las causas posibles de la falla en cada categoría.")
    ishikawa = {}
    columnas = st.columns(2)
    for i, (clave, nombre) in enumerate(R.CATEGORIAS):
        ishikawa[clave] = columnas[i % 2].text_area(nombre, value=base["ishikawa"].get(clave, ""), height=90,
                                                    key=k(f"ish_{clave}"), disabled=cerrada)

    # ---------- 3. Causa más probable ----------
    st.markdown("#### 3. Causa más probable")
    opciones = [""] + [c for c, _ in R.CATEGORIAS]
    c1, c2 = st.columns([1, 2.5])
    cat = c1.selectbox("Categoría", opciones, index=opciones.index(base["causa_probable_cat"]),
                       format_func=lambda c: R.NOMBRE_CATEGORIA.get(c, "Elegí una"), key=k("cat"), disabled=cerrada)
    causa_probable = c2.text_input("Causa elegida del Ishikawa", value=base["causa_probable"], key=k("causa_prob"),
                                   disabled=cerrada)

    # ---------- 4. 5 porqués ----------
    st.markdown("#### 4. Los 5 porqués")
    st.caption("Partiendo de la causa más probable, preguntá «¿por qué?» hasta llegar a la raíz.")
    porques = [st.text_input(f"¿Por qué? {i + 1}", value=base["porques"][i], key=k(f"pq_{i}"), disabled=cerrada)
               for i in range(5)]

    # ---------- 5. Causa raíz ----------
    st.markdown("#### 5. Causa raíz")
    causa_raiz = st.text_area("Causa raíz identificada *", value=causa_base, key=k("causa_raiz"), disabled=cerrada)

    # ---------- 6. Revisiones ----------
    st.markdown("#### 6. Revisiones en planta")
    st.caption("Qué se revisó para confirmar o descartar la causa. Podés agregar o borrar filas.")
    col_rev = ("revision", "resultado", "observacion")
    df_rev = st.data_editor(
        _tabla(base["revisiones"], col_rev), key=k("revisiones"), disabled=cerrada, num_rows="dynamic",
        use_container_width=True, hide_index=True,
        column_config={
            "revision": st.column_config.TextColumn("Revisión", width="large"),
            "resultado": st.column_config.SelectboxColumn("Resultado", options=list(R.RESULTADOS_REVISION),
                                                          default="Pendiente"),
            "observacion": st.column_config.TextColumn("Observación", width="medium"),
        })

    # ---------- 7. Plan de acción ----------
    st.markdown("#### 7. Plan de acción *")
    col_acc = ("accion", "responsable", "fecha", "estado")
    df_acc = st.data_editor(
        _tabla(base["acciones"], col_acc, fechas=("fecha",)), key=k("acciones"), disabled=cerrada,
        num_rows="dynamic", use_container_width=True, hide_index=True,
        column_config={
            "accion": st.column_config.TextColumn("Acción", width="large"),
            "responsable": st.column_config.TextColumn("Responsable"),
            "fecha": st.column_config.DateColumn("Fecha compromiso", format="DD/MM/YYYY"),
            "estado": st.column_config.SelectboxColumn("Estado", options=list(R.ESTADOS_ACCION), default="Pendiente"),
        })

    # ---------- 8. Participantes ----------
    st.markdown("#### 8. Participantes del análisis")
    col_par = ("nombre", "cargo")
    df_par = st.data_editor(
        _tabla(base["participantes"], col_par), key=k("participantes"), disabled=cerrada, num_rows="dynamic",
        use_container_width=True, hide_index=True,
        column_config={"nombre": st.column_config.TextColumn("Nombre", width="medium"),
                       "cargo": st.column_config.TextColumn("Cargo", width="medium")})

    rca = {
        "version": 2,
        "ishikawa": ishikawa,
        "causa_probable_cat": cat,
        "causa_probable": causa_probable.strip(),
        "porques": [p.strip() for p in porques],
        "impacto": impacto,
        "revisiones": _filas_editor(df_rev, col_rev, "revision"),
        "acciones": _filas_editor(df_acc, col_acc, "accion"),
        "participantes": _filas_editor(df_par, col_par, "nombre"),
    }
    rca = R.normalizar_rca({"rca": rca})
    rca["impacto"]["costo_hora"] = costo_hora

    # ---------- IA ----------
    if pedir_ia:
        with zona_ia.container(), st.spinner("La IA está analizando la falla..."):
            borrador = _pedir_analisis_ia(falla, m)
        if borrador:
            nuevo = dict(rca)
            nuevo.update({c: borrador[c] for c in ("ishikawa", "causa_probable_cat", "causa_probable", "porques")})
            nuevo["acciones"] = [{"accion": a["accion"], "responsable": a["responsable"], "fecha": "", "estado": "Pendiente"}
                                 for a in borrador["acciones"]]
            nuevo["revisiones"] = [{"revision": r, "resultado": "Pendiente", "observacion": ""}
                                   for r in borrador["revisiones"]]
            st.session_state[f"rca_base_{falla_id}"] = nuevo
            st.session_state[f"rca_causa_{falla_id}"] = borrador["causa_raiz"] or causa_raiz
            st.session_state[f"rca_ver_{falla_id}"] = ver + 1
            st.rerun()

    # ---------- Guardar / cerrar / PDF ----------
    st.divider()
    c1, c2, c3 = st.columns(3)
    if not cerrada:
        def _patch(estado):
            return {"metodo_rca": "combinado", "rca": rca, "causa_raiz": causa_raiz.strip(),
                    "accion": R.acciones_como_texto(rca["acciones"]), "estado": estado}

        def _limpiar_borrador():
            st.session_state.pop(f"rca_base_{falla_id}", None)
            st.session_state.pop(f"rca_causa_{falla_id}", None)

        if c1.button("Guardar avance", use_container_width=True):
            if _guardar_falla(falla_id, _patch("En análisis")):
                _limpiar_borrador()
                st.toast("Análisis guardado.")
                st.rerun()
        if c2.button("Cerrar falla", type="primary", use_container_width=True):
            if not causa_raiz.strip() or not rca["acciones"]:
                st.error("Para cerrar la falla definí la causa raíz y al menos una acción del plan.")
            elif _guardar_falla(falla_id, _patch("Cerrada")):
                _limpiar_borrador()
                st.session_state.falla_abierta_id = None
                st.toast("Falla analizada y cerrada.")
                st.rerun()
    else:
        c1.success("Esta falla está cerrada.")

    try:
        from database.fallas_informe import generar_informe_rca_pdf
        empresa, logo = _logo_y_empresa()
        pdf = generar_informe_rca_pdf(falla, m, rca, causa_raiz, empresa, logo)
        nombre = re.sub(r"[^A-Za-z0-9_-]+", "_", f"RCA_falla_{falla_id}_{m.get('nombre') or ''}").strip("_")
        c3.download_button("📄 Descargar PDF", data=pdf, file_name=f"{nombre}.pdf", mime="application/pdf",
                           use_container_width=True,
                           help="El PDF sale con lo que ves en pantalla. Guardá antes para no perder los cambios.")
    except Exception as e:
        c3.error(f"No se pudo generar el PDF: {e}")
