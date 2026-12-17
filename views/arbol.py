"""
Árbol de activos (sección Activos).

- Árbol: elegís la máquina y ves todo lo que cuelga de ella, o buscás por código, nombre o ruta.
- Ficha del nodo: ruta (migas de pan), componentes, historial de OTs y fallas incluyendo lo que cuelga,
  tareas preventivas, repuestos instalados (con su stock), QR propio y códigos anteriores. Agregar componente, editar, mover y dar de baja.
- Carga masiva: plantillas de árbol y de tareas, con vista previa y errores marcados.
- Códigos de respuesta de los pasos preventivos (solo el administrador).

Los códigos los genera la base (sql/08_arbol_activos.sql); la regla está en database/arbol.py.
"""
import pandas as pd
import streamlit as st

from database import arbol as A
from database import arbol_db as D
from database import ots_servicio as S
from database.permisos import es_admin
from views import ui

SANGRIA = " "          # espacio ancho: la tabla no recorta los espacios del principio


def _arbol():
    return A.Arbol(st.session_state.get("maquinas", []))


def _abrir(nodo_id):
    st.session_state["arbol_sel_id"] = nodo_id
    st.session_state.pop("arbol_tabla", None)
    st.session_state.pop("arbol_busqueda_tabla", None)
    st.rerun()


def _flash(mensaje):
    st.session_state["arbol_mensaje"] = mensaje
    st.rerun()


def _tabla_nodos(arbol, filas, key, ayuda):
    """Tabla con selección de fila: al tocar una, abre la ficha del nodo."""
    if not filas:
        return
    df = pd.DataFrame([{
        "id": i,
        "Código": arbol.codigo(i),
        "Nombre": SANGRIA * (2 * prof) + ("└ " if prof else "") + arbol.nombre(i),
        "Tipo": A.NOMBRE_TIPO.get(arbol.tipo(i), arbol.tipo(i)),
        "Estado": "Activo" if arbol.activo(i) else "Dado de baja",
    } for i, prof in filas])
    evento = st.dataframe(df, hide_index=True, use_container_width=True, on_select="rerun", selection_mode="single-row",
                          key=key, column_order=["Código", "Nombre", "Tipo", "Estado"],
                          column_config={"Código": st.column_config.TextColumn(width="small"),
                                         "Nombre": st.column_config.TextColumn(width="large")},
                          height=min(38 + 35 * len(df), 640))
    st.caption(ayuda)
    filas_sel = evento.selection.rows if evento and evento.selection else []
    if filas_sel and filas_sel[0] < len(df):
        valor = df.iloc[filas_sel[0]]["id"]
        _abrir(valor.item() if hasattr(valor, "item") else valor)


# ------------------------------------------------------------------
# Diálogos
# ------------------------------------------------------------------
@st.dialog("Agregar al árbol")
def _dialogo_agregar(padre_id):
    arbol = _arbol()
    nivel = arbol.nivel(padre_id) + 1 if padre_id is not None else 1
    if padre_id is not None:
        st.caption(f"Va a colgar de **{ui.texto_md(arbol.etiqueta(padre_id))}**")
    nombre = st.text_input("Nombre *", placeholder="Ej.: Reductor")
    tipo = st.selectbox("Tipo", A.TIPOS_NODO, index=A.TIPOS_NODO.index(A.tipo_por_nivel(nivel)),
                        format_func=lambda t: A.NOMBRE_TIPO[t], disabled=nivel == 1)
    descripcion = st.text_area("Descripción", height=80)
    st.caption("El código lo pone el sistema: " + (f"nivel {nivel}." if nivel > 1 else "3 dígitos (máquina nueva)."))
    if st.button("Agregar", type="primary", use_container_width=True):
        if not nombre.strip():
            st.error("Poné un nombre.")
            return
        try:
            r = D.crear_nodo(padre_id, nombre.strip(), tipo, descripcion.strip() or None)
        except D.ErrorArbol as e:
            st.error(str(e))
            return
        D.refrescar_maquinas()
        _flash(f"«{nombre.strip()}» agregado con el código {(r or {}).get('codigo_jerarquico', '')}.")


@st.dialog("Editar")
def _dialogo_editar(nodo_id):
    m = _arbol().nodos[nodo_id]
    nombre = st.text_input("Nombre *", value=m.get("nombre") or "")
    tipos = A.TIPOS_NODO if not m.get("parent_id") else A.TIPOS_NODO[1:]
    actual = m.get("tipo_nodo") if m.get("tipo_nodo") in tipos else tipos[0]
    tipo = st.selectbox("Tipo", tipos, index=tipos.index(actual), format_func=lambda t: A.NOMBRE_TIPO[t],
                        disabled=not m.get("parent_id"))
    descripcion = st.text_area("Descripción", value=m.get("descripcion") or "", height=80)
    tag = st.text_input("Tag", value=m.get("tag") or "", help="El número pegado físicamente en el equipo, si tiene.")
    if st.button("Guardar", type="primary", use_container_width=True):
        if not nombre.strip():
            st.error("El nombre es obligatorio.")
            return
        try:
            D.editar_nodo(nodo_id, {"nombre": nombre.strip(), "tipo_nodo": tipo, "descripcion": descripcion.strip() or None,
                                    "tag": tag.strip() or None})
        except Exception as e:
            ui.error_amigable("No se pudieron guardar los cambios.", e)
            return
        D.refrescar_maquinas()
        _flash("Cambios guardados.")


@st.dialog("Mover")
def _dialogo_mover(nodo_id):
    arbol = _arbol()
    st.markdown(f"Mover **{ui.texto_md(arbol.etiqueta(nodo_id))}** con todo lo que cuelga.")
    opciones = ["raiz"] + arbol.destinos_posibles(nodo_id)
    elegido = st.selectbox("Destino", opciones, index=None, placeholder="Escribí código o nombre",
                           format_func=lambda i: "— Raíz: pasa a ser una máquina —" if i == "raiz" else arbol.etiqueta(i))
    n = len(arbol.descendientes(nodo_id))
    st.caption(f"Cambian los códigos de {n} nodo(s); los anteriores quedan guardados. Las OTs, planes y fallas no se tocan.")
    if st.button("Mover", type="primary", use_container_width=True, disabled=elegido is None):
        destino = None if elegido == "raiz" else elegido
        if destino == arbol.padre(nodo_id):
            st.info("Ya está ahí.")
            return
        try:
            r = D.mover_nodo(nodo_id, destino)
        except D.ErrorArbol as e:
            st.error(str(e))
            return
        D.refrescar_maquinas()
        _flash(f"Movido: ahora es {(r or {}).get('codigo_jerarquico', '')}.")


# ------------------------------------------------------------------
# Ficha del nodo
# ------------------------------------------------------------------
def _historial(arbol, ids):
    ots = [o for o in st.session_state.get("ots", []) if o.get("maquina_id") in ids]
    fallas = [f for f in st.session_state.get("fallas", []) if f.get("maquina_id") in ids]
    filas = [{"Fecha": ui.a_fecha(o.get("fecha_inicio")), "Qué": "OT " + str(o.get("codigo") or ""),
              "Dónde": arbol.etiqueta(o.get("maquina_id")), "Tipo": o.get("tipo_mantenimiento") or "",
              "Estado": S.NOMBRE_ESTADO.get(o.get("estado"), o.get("estado")), "Detalle": S.descripcion_sin_marca(o)[:90]}
             for o in ots]
    filas += [{"Fecha": ui.a_fecha(f.get("fecha_deteccion") or f.get("created_at")), "Qué": "Falla",
               "Dónde": arbol.etiqueta(f.get("maquina_id")), "Tipo": f.get("criticidad") or "",
               "Estado": f.get("estado") or "", "Detalle": str(f.get("descripcion") or "")[:90]} for f in fallas]
    paradas = _paradas_tnp(ids)
    filas += [{"Fecha": ui.a_fecha(p.get("inicio")), "Qué": f"Parada {p.get('maquina')} #{p.get('codigo_evento')}",
               "Dónde": arbol.etiqueta(p.get("activo_id")), "Tipo": f"TNP · {float(p.get('minutos') or 0):.0f} min",
               "Estado": p.get("grupo") or "",
               "Detalle": " › ".join(x for x in (p.get("codigo"), p.get("subcodigo")) if x)
               + (f" — {p.get('observaciones')}" if p.get("observaciones") else "")} for p in paradas]
    if not filas:
        st.caption("Sin OTs, fallas ni paradas de mantenimiento en este nodo ni en lo que cuelga de él.")
        return
    filas.sort(key=lambda f: str(f["Fecha"] or ""), reverse=True)
    st.dataframe(filas, hide_index=True, use_container_width=True,
                 column_config={"Fecha": st.column_config.DateColumn(format="DD/MM/YYYY")})
    st.caption(f"{len(ots)} OT(s), {len(fallas)} falla(s) y {len(paradas)} parada(s) de mantenimiento del registro TNP, "
               "incluyendo los componentes.")
    if paradas:
        from datetime import timedelta

        from database import tnp as T
        hasta = ui.hoy()
        desde = hasta - timedelta(days=365)
        ind = [f for f in T.mtbf_mttr(paradas, st.session_state.get("maquinas", []), desde, hasta, incluir_subarbol=False)]
        n = sum(f["eventos"] for f in ind)
        h = sum(f["horas_paro"] for f in ind)
        if n:
            horas_anio = 365 * 24
            c1, c2, c3 = st.columns(3)
            c1.metric("Paradas de mantenimiento (12 meses)", n)
            c2.metric("MTTR", f"{h / n:.1f} h", help="Horas de parada / cantidad de paradas (registro TNP, grupo Mantenimiento).")
            c3.metric("MTBF", f"{(horas_anio - h) / n:.0f} h", help="Horas del período sin parada / cantidad de paradas.")


def _paradas_tnp(ids):
    """Paradas del grupo Mantenimiento del registro TNP en estos nodos (si ya se aplicó sql/13_tnp.sql)."""
    try:
        from database import tnp as T
        from database import tnp_db
        return [p for p in T.eventos_del_nodo(tnp_db.registro(), set(ids)) if T.es_mantenimiento(p)]
    except Exception:
        return []


def _tareas(arbol, nodo_id, ids):
    planes = {p["id"]: p for p in st.session_state.get("planes", [])}
    acts = [a for a in st.session_state.get("plan_actividades", [])
            if a.get("activo_id") in ids or (a.get("activo_id") is None and planes.get(a.get("plan_id"), {}).get("maquina_id") == nodo_id)]
    if not acts:
        st.caption("Sin tareas preventivas cargadas en este nodo. Cargalas en Preventivo → Planes o con la carga masiva de tareas.")
        return
    st.dataframe([{
        "Nodo": arbol.codigo(a.get("activo_id")) if a.get("activo_id") else arbol.codigo(nodo_id),
        "Tarea": a.get("actividad"), "Tipo": a.get("tipo_tarea") or "—",
        "Cada (días)": a.get("frecuencia_dias") or planes.get(a.get("plan_id"), {}).get("frecuencia_dias"),
        "Min": a.get("duracion_min"), "Especialidad": a.get("especialidad") or "—",
        "Con parada": "Sí" if a.get("requiere_parada") else "No",
        "Lubricación": " · ".join(x for x in (a.get("punto_lubricacion"), a.get("lubricante"), a.get("cantidad_lubricante")) if x) or "",
        "Plan": planes.get(a.get("plan_id"), {}).get("nombre_plan", ""),
    } for a in acts], hide_index=True, use_container_width=True)


def _qr(arbol, nodo_id):
    from views.maquinas import _url_base, generar_qr_png
    base = _url_base()
    if not base:
        st.warning("Falta la dirección de la app (APP_BASE_URL en los secrets) para armar el QR.")
        return
    url = f"{base}/?equipo={nodo_id}"
    c1, c2 = st.columns([1, 2])
    png = generar_qr_png(url)
    c1.image(png, width=180)
    with c2:
        st.markdown("**Avisar una falla en este nodo** (sin iniciar sesión)")
        st.code(url, language=None)
        st.download_button("Descargar PNG", data=png, file_name=f"QR_{arbol.codigo(nodo_id)}.png", mime="image/png",
                           key=f"arbol_qr_{nodo_id}")
        st.caption("El aviso llega a la bandeja de Avisos QR con este nodo ya elegido.")
    campo = f"{base}/?activo={arbol.codigo(nodo_id) or nodo_id}"
    c3, c4 = st.columns([1, 2])
    png2 = generar_qr_png(campo)
    c3.image(png2, width=180)
    with c4:
        st.markdown("**Ficha de campo del técnico** (con sesión iniciada)")
        st.code(campo, language=None)
        st.download_button("Descargar PNG", data=png2, file_name=f"QR_campo_{arbol.codigo(nodo_id)}.png", mime="image/png",
                           key=f"arbol_qr_campo_{nodo_id}")
        st.caption("Abre la ficha con las OTs abiertas, las últimas fallas y los repuestos. Etiquetas en lote: Configuración → Acceso móvil.")


def _repuestos(arbol, nodo_id, ids, admin):
    """Repuestos instalados en el nodo (y en lo que cuelga) con su disponible; gasto en repuestos del subárbol."""
    from database import stock as K
    from database import stock_db as SD
    repuestos = {r["id"]: r for r in st.session_state.get("repuestos", [])}
    instalados = SD.activo_repuestos()
    incluir = st.toggle("Incluir los de sus componentes", value=True, key=f"arbol_rep_todos_{nodo_id}") \
        if len(ids) > 1 else False
    filas = K.instalados_en(instalados, ids if incluir else [nodo_id])
    gasto = K.costo_repuestos_de(st.session_state.get("ot_repuestos", []), st.session_state.get("ots", []), ids,
                                 st.session_state.get("repuestos", []))
    st.metric("Gasto en repuestos (este nodo y sus componentes)", ui.formato_gs(gasto))
    if filas:
        st.dataframe(pd.DataFrame([{
            "Nodo": arbol.codigo(a["activo_id"]), "Código": repuestos.get(a["repuesto_id"], {}).get("codigo_interno"),
            "Repuesto": repuestos.get(a["repuesto_id"], {}).get("nombre", f"#{a['repuesto_id']}"),
            "Instalados": a.get("cantidad_instalada"),
            "Disponible": K.disponible(repuestos.get(a["repuesto_id"], {})),
            "Ubicación": repuestos.get(a["repuesto_id"], {}).get("ubicacion") or "—",
            "Estado": K.estado(repuestos[a["repuesto_id"]]) if a["repuesto_id"] in repuestos else "—",
        } for a in filas]), hide_index=True, use_container_width=True)
    else:
        st.caption("No tiene repuestos asignados." + (" Agregalos abajo o con la carga masiva." if admin else ""))
    if not admin or not repuestos:
        return
    with st.expander("Asignar o quitar repuestos de este nodo"):
        c1, c2 = st.columns([3, 1])
        rid = c1.selectbox("Repuesto", list(repuestos), index=None, placeholder="Buscar por código o nombre",
                           format_func=lambda i: f"{repuestos[i].get('codigo_interno') or ''} {repuestos[i].get('nombre')}".strip(),
                           key=f"arbol_rep_sel_{nodo_id}")
        cant = c2.number_input("Instalados", min_value=1, step=1, key=f"arbol_rep_cant_{nodo_id}")
        notas = st.text_input("Notas (opcional)", key=f"arbol_rep_notas_{nodo_id}", placeholder="Ej.: lado motor")
        if st.button("Asignar", type="primary", disabled=rid is None, key=f"arbol_rep_add_{nodo_id}"):
            try:
                SD.guardar_activo_repuesto(nodo_id, rid, cant, notas)
            except Exception as e:
                ui.error_amigable("No se pudo asignar (¿está aplicado sql/09_stock.sql?).", e)
            else:
                _flash(f"{repuestos[rid].get('nombre')} asignado a {arbol.codigo(nodo_id)}.")
        propios = K.instalados_en(instalados, [nodo_id])
        if propios:
            quitar = st.selectbox("Quitar", [a["id"] for a in propios], index=None, key=f"arbol_rep_quitar_{nodo_id}",
                                  format_func=lambda i: next(repuestos.get(a["repuesto_id"], {}).get("nombre", "")
                                                             for a in propios if a["id"] == i))
            if quitar is not None and st.button("Quitar del nodo", key=f"arbol_rep_quitar_btn_{nodo_id}"):
                SD.quitar_activo_repuesto(quitar)
                _flash("Repuesto quitado del nodo (el stock no cambia).")


def _ficha(arbol, nodo_id, admin):
    m = arbol.nodos[nodo_id]
    if st.button("← Volver al árbol", type="tertiary"):
        st.session_state.pop("arbol_sel_id", None)
        st.rerun()
    # migas de pan: cada ancestro lleva a su ficha
    ancestros = arbol.ancestros(nodo_id)
    if ancestros:
        cols = st.columns(len(ancestros) + 1)
        for col, a in zip(cols, ancestros):
            if col.button(f"{arbol.codigo(a)} · {arbol.nombre(a)} ›", key=f"miga_{a}", type="tertiary"):
                _abrir(a)
    st.subheader(f"{arbol.codigo(nodo_id)} · {arbol.nombre(nodo_id)}")
    marcas = [f":blue-badge[{A.NOMBRE_TIPO.get(arbol.tipo(nodo_id), '')}]", f":gray-badge[Nivel {arbol.nivel(nodo_id)}]"]
    if m.get("codigo") and m.get("codigo") != arbol.codigo(nodo_id):
        marcas.append(f":gray-badge[{ui.texto_md(m['codigo'])}]")
    if not arbol.activo(nodo_id):
        marcas.append(":red-badge[Dado de baja]")
    st.markdown(" ".join(marcas))
    if m.get("descripcion"):
        st.caption(m["descripcion"])

    if admin:
        b1, b2, b3, b4 = st.columns(4)
        if b1.button("+ Agregar componente", type="primary", use_container_width=True, disabled=not arbol.activo(nodo_id)):
            _dialogo_agregar(nodo_id)
        if b2.button("Editar", use_container_width=True):
            _dialogo_editar(nodo_id)
        if b3.button("Mover", use_container_width=True):
            _dialogo_mover(nodo_id)
        with b4:
            if arbol.activo(nodo_id):
                n = len(arbol.descendientes(nodo_id))
                if ui.boton_confirmar("Dar de baja", f"baja_{nodo_id}",
                                      f"Se da de baja **{ui.texto_md(arbol.nombre(nodo_id))}**"
                                      + (f" y los {n - 1} nodos que cuelgan de él" if n > 1 else "")
                                      + ". No se borra nada: el historial queda y se puede reactivar.",
                                      texto_confirmar="Sí, dar de baja", use_container_width=True):
                    try:
                        D.baja_nodo(nodo_id, False)
                    except D.ErrorArbol as e:
                        st.error(str(e))
                    else:
                        D.refrescar_maquinas()
                        _flash("Dado de baja.")
            elif st.button("Reactivar", use_container_width=True):
                try:
                    D.baja_nodo(nodo_id, True)
                except D.ErrorArbol as e:
                    st.error(str(e))
                else:
                    D.refrescar_maquinas()
                    _flash("Reactivado.")

    ids = set(arbol.descendientes(nodo_id))
    hijos = arbol.hijos_de(nodo_id)
    t_comp, t_hist, t_tareas, t_rep, t_qr, t_cod = st.tabs([f"Componentes ({len(hijos)})", "Historial", "Tareas preventivas",
                                                            "Repuestos", "QR", "Códigos anteriores"])
    with t_comp:
        if hijos:
            _tabla_nodos(arbol, [(i, p) for i, p in arbol.en_orden(desde=nodo_id)][1:], f"arbol_hijos_{nodo_id}",
                         "Tocá un componente para abrir su ficha.")
        else:
            st.caption("No tiene componentes." + (" Usá «+ Agregar componente»." if admin else ""))
    with t_hist:
        _historial(arbol, ids)
    with t_tareas:
        _tareas(arbol, nodo_id, ids)
    with t_rep:
        _repuestos(arbol, nodo_id, ids, admin)
    with t_qr:
        _qr(arbol, nodo_id)
    with t_cod:
        cambios = D.historial_codigos(nodo_id)
        if not cambios:
            st.caption("El código nunca cambió.")
        for c in cambios:
            st.markdown(f"{ui.fecha_corta(c.get('cambiado_en'))}: {ui.texto_md(c.get('codigo_anterior'))} → "
                        f"**{ui.texto_md(c.get('codigo_nuevo'))}** · {ui.texto_md(c.get('motivo') or '')}")


# ------------------------------------------------------------------
# Vista del árbol
# ------------------------------------------------------------------
def _vista_arbol(arbol, admin):
    c_busq, c_baja, c_nueva = st.columns([4, 1.4, 1.4], vertical_alignment="bottom")
    texto = c_busq.text_input("Buscar", placeholder="Código, nombre o ruta (ej.: 001A01, reductor, extrusoras motor)",
                              key="arbol_buscar", label_visibility="collapsed")
    ver_bajas = c_baja.toggle("Ver dados de baja", key="arbol_ver_bajas")
    if admin and c_nueva.button("+ Máquina", type="primary", use_container_width=True):
        _dialogo_agregar(None)

    if texto.strip():
        encontrados = arbol.buscar(texto, solo_activos=not ver_bajas)
        if not encontrados:
            ui.estado_vacio("Nada coincide con la búsqueda.")
            return
        df = pd.DataFrame([{"id": i, "Código": arbol.codigo(i), "Ruta": arbol.ruta(i),
                            "Tipo": A.NOMBRE_TIPO.get(arbol.tipo(i), "")} for i in encontrados[:200]])
        evento = st.dataframe(df, hide_index=True, use_container_width=True, on_select="rerun", selection_mode="single-row",
                              key="arbol_busqueda_tabla", column_order=["Código", "Ruta", "Tipo"])
        st.caption(f"{len(encontrados)} resultado(s). Tocá uno para abrir su ficha.")
        sel = evento.selection.rows if evento and evento.selection else []
        if sel and sel[0] < len(df):
            valor = df.iloc[sel[0]]["id"]
            _abrir(valor.item() if hasattr(valor, "item") else valor)
        return

    raices = arbol.raices(solo_activos=not ver_bajas)
    if not raices:
        ui.estado_vacio("Todavía no hay máquinas.", "Usá «+ Máquina» para cargar la primera.")
        return
    previa = st.session_state.get("arbol_raiz")
    raiz = st.selectbox("Máquina", raices, index=raices.index(previa) if previa in raices else 0, key="arbol_raiz_sel",
                        format_func=lambda i: f"{arbol.codigo(i)} · {arbol.nombre(i)}  ({len(arbol.descendientes(i)) - 1} componentes)")
    st.session_state["arbol_raiz"] = raiz
    filas = arbol.en_orden(desde=raiz, solo_activos=not ver_bajas)
    _tabla_nodos(arbol, filas, "arbol_tabla", "Tocá una fila para abrir la ficha: componentes, historial, tareas y QR.")


# ------------------------------------------------------------------
# Carga masiva
# ------------------------------------------------------------------
def _vista_previa(filas, columnas):
    df = pd.DataFrame([{**{k: v for k, v in f.items() if k in columnas}, "Fila Excel": f["fila"],
                        "Problema": " · ".join(f["errores"]) or "OK"} for f in filas])
    st.dataframe(df.style.apply(lambda r: ["background-color: #fde2e1" if r["Problema"] != "OK" else "" for _ in r], axis=1),
                 hide_index=True, use_container_width=True, column_order=["Fila Excel"] + columnas + ["Problema"])


def _carga_masiva():
    st.markdown("**1. Árbol** (nodos)")
    c1, c2 = st.columns([1, 3])
    c1.download_button("Plantilla del árbol", data=A.plantilla_arbol(), file_name="Plantilla_arbol_activos.xlsx",
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", key="dl_plantilla_arbol")
    c2.caption("codigo_padre, nombre, tipo_nodo, descripcion y, opcional, codigo (para importar un árbol completo). "
               "Los códigos que faltan los pone el sistema.")
    archivo = st.file_uploader("Excel del árbol", type=["xlsx"], key="arbol_xlsx")
    if archivo is not None:
        try:
            filas = A.validar_arbol(A.leer_plantilla(archivo.getvalue()), st.session_state.get("maquinas", []))
        except ValueError as e:
            st.error(str(e))
            filas = []
        if filas:
            malas = sum(1 for f in filas if f["errores"])
            _vista_previa(filas, ["codigo", "codigo_padre", "nombre", "tipo_nodo", "nivel"])
            (st.warning if malas else st.success)(f"{len(filas) - malas} fila(s) listas" + (f", {malas} con problemas (no se cargan)." if malas else "."))
            if st.button(f"Crear {len(filas) - malas} nodo(s)", type="primary", disabled=len(filas) == malas, key="arbol_importar"):
                creados, fallidos = D.importar_arbol(filas)
                for fila, motivo in fallidos:
                    st.error(f"Fila {fila}: {motivo}")
                st.success(f"{creados} nodo(s) creados.")

    st.divider()
    st.markdown("**2. Tareas preventivas** por nodo")
    c1, c2 = st.columns([1, 3])
    c1.download_button("Plantilla de tareas", data=A.plantilla_tareas(), file_name="Plantilla_tareas_preventivas.xlsx",
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", key="dl_plantilla_tareas")
    c2.caption("Cada tarea va al plan «Preventivo cada N días» de su máquina (se crea si no existe).")
    archivo_t = st.file_uploader("Excel de tareas", type=["xlsx"], key="tareas_xlsx")
    if archivo_t is not None:
        try:
            tareas = A.validar_tareas(A.leer_plantilla(archivo_t.getvalue()), st.session_state.get("maquinas", []))
        except ValueError as e:
            st.error(str(e))
            tareas = []
        if tareas:
            malas = sum(1 for t in tareas if t["errores"])
            _vista_previa(tareas, ["codigo_nodo", "actividad", "tipo_tarea", "frecuencia_dias", "especialidad"])
            grupos = A.agrupar_tareas(tareas, st.session_state.get("planes", []))
            (st.warning if malas else st.success)(
                f"{len(tareas) - malas} tarea(s) listas en {len(grupos)} plan(es)"
                + (f" ({sum(1 for g in grupos if not g.get('plan_id'))} nuevos)" if grupos else "")
                + (f". {malas} con problemas (no se cargan)." if malas else "."))
            if st.button(f"Cargar {len(tareas) - malas} tarea(s)", type="primary", disabled=len(tareas) == malas, key="tareas_importar"):
                try:
                    nuevos, n = D.importar_tareas(grupos)
                except Exception as e:
                    ui.error_amigable("No se pudieron cargar las tareas. ¿Está aplicado sql/08_arbol_activos.sql?", e)
                else:
                    S.refrescar_planes()
                    from database.conection import get_actividades
                    st.session_state.plan_actividades = get_actividades()
                    st.success(f"{n} tarea(s) cargadas ({nuevos} plan(es) nuevos).")

    st.divider()
    st.markdown("**3. Repuestos instalados** en cada nodo")
    from database import stock as K
    from database import stock_db as SD
    c1, c2 = st.columns([1, 3])
    c1.download_button("Plantilla de repuestos por nodo", data=K.plantilla_activo_repuestos(),
                       file_name="Plantilla_repuestos_por_nodo.xlsx", key="dl_plantilla_activo_rep",
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    c2.caption("codigo_nodo, codigo_repuesto, cantidad y notas. Si el nodo ya tenía ese repuesto, se actualiza la cantidad.")
    archivo_r = st.file_uploader("Excel de repuestos por nodo", type=["xlsx"], key="activo_rep_xlsx")
    if archivo_r is not None:
        try:
            filas_r = K.validar_activo_repuestos(A.leer_plantilla(archivo_r.getvalue()), st.session_state.get("maquinas", []),
                                                 st.session_state.get("repuestos", []))
        except ValueError as e:
            st.error(str(e))
            filas_r = []
        if filas_r:
            malas = sum(1 for f in filas_r if f["errores"])
            _vista_previa(filas_r, ["ruta", "repuesto", "cantidad", "notas"])
            (st.warning if malas else st.success)(f"{len(filas_r) - malas} fila(s) listas"
                                                  + (f", {malas} con problemas (no se cargan)." if malas else "."))
            if st.button(f"Asignar {len(filas_r) - malas} repuesto(s)", type="primary", disabled=len(filas_r) == malas,
                         key="activo_rep_importar"):
                ok, fallidas = SD.importar_activo_repuestos(filas_r)
                for fila, motivo in fallidas:
                    st.error(f"Fila {fila}: {motivo}")
                st.success(f"{ok} asignación(es) guardadas.")


def _codigos_respuesta():
    st.caption("Al cerrar cada paso de una OT preventiva se elige uno de estos códigos. "
               "Los negativos proponen crear una OT correctiva sobre ese nodo.")
    filas = D.todos_los_codigos() or [{"codigo": c, "descripcion": d, "activo": True} for c, d in A.CODIGOS_RESPUESTA]
    df = pd.DataFrame([{"codigo": f["codigo"], "descripcion": f["descripcion"], "activo": f.get("activo", True)}
                       for f in sorted(filas, key=lambda f: (f["codigo"] < 0, abs(f["codigo"])))])
    editado = st.data_editor(df, num_rows="dynamic", hide_index=True, use_container_width=True, key="codigos_editor",
                             column_config={"codigo": st.column_config.NumberColumn("Código", step=1, help="Positivo = OK; negativo = problema"),
                                            "descripcion": "Descripción", "activo": "Activo"})
    if st.button("Guardar códigos", type="primary"):
        validas = [f for f in editado.to_dict("records")
                   if pd.notna(f.get("codigo")) and int(f["codigo"]) != 0 and str(f.get("descripcion") or "").strip()]
        try:
            D.guardar_codigos(validas)
        except Exception as e:
            ui.error_amigable("No se pudieron guardar los códigos.", e)
        else:
            st.success(f"{len(validas)} código(s) guardados. Para sacar uno de la lista, desmarcá «Activo».")


def render_arbol(usuario):
    admin = es_admin(usuario)
    ui.encabezado("Árbol de activos", "Cada máquina desglosada hasta el componente: historial, tareas preventivas y QR de cada parte.")
    mensaje = st.session_state.pop("arbol_mensaje", None)
    if mensaje:
        st.toast(mensaje, icon=":material/check_circle:")
        st.success(mensaje)
    maquinas = st.session_state.get("maquinas", [])
    if maquinas and not D.arbol_disponible(maquinas):
        st.warning("Falta aplicar **sql/08_arbol_activos.sql** en Supabase: hasta entonces cada máquina se ve suelta y sin código de árbol.")
    arbol = _arbol()
    sel = st.session_state.get("arbol_sel_id")
    if sel in arbol.nodos:
        _ficha(arbol, sel, admin)
        return
    if not admin:
        _vista_arbol(arbol, False)
        return
    t_arbol, t_carga, t_cod = st.tabs(["Árbol", "Carga masiva", "Códigos de respuesta"])
    with t_arbol:
        _vista_arbol(arbol, True)
    with t_carga:
        _carga_masiva()
    with t_cod:
        _codigos_respuesta()
