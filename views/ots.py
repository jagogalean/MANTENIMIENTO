"""
Órdenes de trabajo: lista → expediente.

- La lista muestra en qué etapa está cada reparación, a quién se espera,
  desde hace cuántos días y si la fecha prometida ya venció.
- Al tocar una fila se abre el expediente completo (views/ot_expediente.py).
- «+ Nueva OT» abre el alta rápida: máquina, qué pasa, si está parada,
  quién la resuelve y fotos. Lo demás es opcional.
- Las reglas viven en database/ots_servicio.py y database/ot_etapas.py.
"""
import pandas as pd
import streamlit as st

from database.conection import get_ots_cached, get_repuestos_cached, get_ot_repuestos
from database import ot_etapas as E
from database import ots_servicio as S
from database.permisos import solo_lectura
from views import ui
from database import stock as K
from views.ot_expediente import render_expediente, calcular_costo_ot, nombre_tercero  # noqa: F401 (compatibilidad)

ESTADOS_OT = S.ESTADOS_OT  # se mantiene el nombre por compatibilidad
FILTROS = ["Abiertas", "Esperando a otros", "Máquina parada", "Diferidas a parada", "Cerradas"]
POR_PAGINA = 25


# ------------------------------------------------------------------
# Alta rápida
# ------------------------------------------------------------------
@st.dialog("Nueva orden de trabajo", width="large")
def dialogo_nueva_ot(usuario):
    maquinas = sorted(st.session_state.get("maquinas", []), key=lambda m: str(m.get("nombre")).casefold())
    if not maquinas:
        st.warning("Primero cargá al menos una máquina (Activos → Máquinas).")
        return
    tecnicos = {t["id"]: t for t in st.session_state.get("tecnicos", [])}
    terceros = [t for t in st.session_state.get("terceros", []) if t.get("activo") is not False]
    mapa_ter = {t["id"]: t for t in terceros}

    from views.selector_activo import selector_activo
    maquina_id = selector_activo("Máquina o componente *", maquinas=maquinas)
    descripcion = st.text_area("¿Qué pasa o qué hay que hacer? *",
                               placeholder="Ej.: ruido en el rodamiento lado operador del enrollador")
    if maquina_id is not None:
        from views.cierre_falla import tarjetas_antecedentes
        tarjetas_antecedentes(descripcion, maquina_id, "nueva_ant")
    c1, c2 = st.columns(2)
    parada = c1.toggle("La máquina está parada")
    prioridad = c2.segmented_control("Prioridad", E.PRIORIDADES, default="Alta" if parada else "Media",
                                     key=f"nueva_prio_{parada}")
    quien = st.segmented_control("¿Quién lo resuelve?", ["yo", "tercero", "despues"], default="yo",
                                 format_func={"yo": "Yo", "tercero": "Un tercero", "despues": "Lo decido después"}.get,
                                 key="nueva_quien")
    proveedor_id, fecha_prom = None, None
    if quien == "tercero":
        p1, p2 = st.columns([2, 1])
        proveedor_id = p1.selectbox("Proveedor", [None] + list(mapa_ter), key="nueva_prov",
                                    format_func=lambda i: "Lo elijo después" if i is None else nombre_tercero(mapa_ter[i]))
        fecha_prom = p2.date_input("Cotización prometida para", value=None, format="DD/MM/YYYY", key="nueva_fprom")
    fotos = st.file_uploader("Fotos (opcional)", type=["png", "jpg", "jpeg", "webp", "heic", "pdf"],
                             accept_multiple_files=True, key="nueva_fotos")

    with st.expander("Más datos (opcional)"):
        d1, d2 = st.columns(2)
        tipo = d1.selectbox("Tipo", S.TIPOS_OT, key="nueva_tipo")
        tecnico_id = None
        if tecnicos:
            tecnico_id = d2.selectbox("Técnico", [None] + list(tecnicos), key="nueva_tec",
                                      format_func=lambda i: "Sin asignar" if i is None else tecnicos[i]["nombre"])
        d3, d4 = st.columns(2)
        requiere = d3.toggle("Requiere permiso de trabajo", help="LOTO, trabajo en altura, eléctrico, espacio confinado")
        emitido = d4.toggle("El permiso ya está emitido", disabled=not requiere)
        d5, d6 = st.columns(2)
        nro_ot = d5.text_input("N° OT OpenOrange")
        nro_oc = d6.text_input("N° OC OpenOrange")
        repuestos = get_repuestos_cached()
        etiquetas = {f"{r.get('codigo_interno') or '#' + str(r.get('id'))} — {r.get('nombre')} (disponible {K.disponible(r)})": r
                     for r in repuestos}
        tabla = None
        if repuestos:
            st.markdown("**Repuestos del almacén** (se descuentan del stock al guardar)")
            tabla = st.data_editor(
                pd.DataFrame({"Repuesto": pd.Series([], dtype="object"), "Cantidad": pd.Series([], dtype="int")}),
                num_rows="dynamic", use_container_width=True, hide_index=True, key="nueva_ot_repuestos",
                column_config={
                    "Repuesto": st.column_config.SelectboxColumn("Repuesto", options=list(etiquetas), required=True,
                                                                 width="large"),
                    "Cantidad": st.column_config.NumberColumn("Cantidad", min_value=1, step=1, default=1, required=True),
                })

    if st.button("Crear OT", type="primary", use_container_width=True, icon=":material/add_task:"):
        errores = []
        if maquina_id is None:
            errores.append("Elegí la máquina.")
        if not (descripcion or "").strip():
            errores.append("Contá qué pasa.")
        carrito = []
        if tabla is not None:
            for _, fila in tabla.dropna().iterrows():
                r = etiquetas.get(fila["Repuesto"])
                if r:
                    carrito.append({"repuesto_id": r["id"], "nombre": r["nombre"], "cantidad": int(fila["Cantidad"])})
        for item in carrito:
            disponible = next((K.disponible(r) for r in repuestos if r["id"] == item["repuesto_id"]), 0)
            pedido = sum(i["cantidad"] for i in carrito if i["repuesto_id"] == item["repuesto_id"])
            if pedido > disponible:
                errores.append(f"No hay stock suficiente de {item['nombre']}: hay {disponible}, pediste {pedido}.")
        if errores:
            for e in dict.fromkeys(errores):
                st.error(e)
            return
        datos = {
            "maquina_id": maquina_id, "tipo_mantenimiento": tipo or "Correctivo",
            "descripcion": descripcion.strip(), "maquina_parada": parada, "prioridad": prioridad or "Media",
            "estado": "Pendiente", "tecnico_id": tecnico_id, "responsable": "tercero" if quien == "tercero" else "yo",
            "requiere_permiso_trabajo": requiere, "permiso_trabajo_emitido": bool(requiere and emitido),
            "nro_ot_openorange": (nro_ot or "").strip() or None, "nro_oc_openorange": (nro_oc or "").strip() or None,
            "origen": "coordinador", "usuario": usuario,
        }
        try:
            codigo, fallidos = S.crear_ot(datos, carrito)
            ot = next((o for o in st.session_state.get("ots", []) if o.get("codigo") == codigo), None)
            if ot and fotos:
                S.agregar_nota(ot, "Fotos del aviso", usuario, [(f.name, f.getvalue(), f.type) for f in fotos])
            if ot and quien == "tercero":
                extra = {"tipo_ejecucion": "tercerizado"}
                if proveedor_id:
                    extra["proveedor_id"] = proveedor_id
                S.mover_etapa(ot, "cotizando", usuario,
                              esperando_a=nombre_tercero(mapa_ter[proveedor_id]) if proveedor_id else "proveedor",
                              fecha_prometida=fecha_prom, extra=extra)
        except Exception as e:
            ui.error_amigable("No se pudo crear la OT. Probá de nuevo; si sigue fallando, avisá al administrador.", e)
            return
        if carrito:
            st.session_state.ot_repuestos = get_ot_repuestos()
        mensaje = f"OT {codigo} creada."
        if fallidos:
            mensaje += f" Sin stock al guardar: {', '.join(fallidos)}."
        st.session_state["ots_mensaje"] = mensaje
        st.session_state["ot_sel_codigo"] = codigo
        st.session_state["ir_a_ots"] = True
        st.rerun()


# ------------------------------------------------------------------
# Lista
# ------------------------------------------------------------------
def _alertas(o, hoy):
    partes = []
    if S.es_parada(o) and E.esta_abierta(o):
        partes.append("Máquina parada")
    if E.promesa_vencida(o, hoy):
        partes.append("Promesa vencida")
    if S.falta_permiso(o) and E.esta_abierta(o):
        partes.append("Falta permiso")
    return " · ".join(partes)


def _orden(o, hoy):
    return (not (S.es_parada(o) and E.esta_abierta(o)), not E.promesa_vencida(o, hoy),
            {"Alta": 0, "Media": 1, "Baja": 2}.get(o.get("prioridad"), 1), -(o.get("id") or 0))


def _volver():
    st.session_state.pop("ot_sel_codigo", None)
    st.session_state.pop("ots_tabla", None)


def render_ots(usuario, mostrar_titulo=True):
    if mostrar_titulo:
        ui.encabezado("Órdenes de trabajo", "Cada OT es el expediente de una reparación.")

    maquinas = st.session_state.get("maquinas", [])
    mapa_maq = {m["id"]: m for m in maquinas}
    if not maquinas:
        ui.estado_vacio("Todavía no hay máquinas cargadas.", "Cargá al menos una en Activos → Máquinas para poder crear OTs.")
        return

    mensaje = st.session_state.pop("ots_mensaje", None)
    if mensaje:
        st.toast(mensaje, icon=":material/check_circle:")

    lectura = solo_lectura(usuario)
    if st.session_state.pop("ots_abrir_nueva", False) and not lectura:
        dialogo_nueva_ot(usuario)

    todas = get_ots_cached()
    ahora = ui.ahora()
    hoy = ahora.date()

    # --- Expediente a pantalla completa -------------------------------
    codigo_sel = st.session_state.get("ot_sel_codigo")
    seleccionada = next((o for o in todas if o.get("codigo") == codigo_sel), None) if codigo_sel else None
    if seleccionada:
        st.button("← Volver a la lista", type="tertiary", on_click=_volver)
        render_expediente(seleccionada, usuario)
        return

    # --- Lista ------------------------------------------------------
    c_busq, c_maq, c_nueva = st.columns([3, 2, 1.2], vertical_alignment="bottom")
    texto = c_busq.text_input("Buscar", placeholder="Código, máquina, descripción, proveedor u OpenOrange",
                              key="ots_buscar", label_visibility="collapsed")
    ids_maq = [None] + [m["id"] for m in sorted(maquinas, key=lambda m: str(m.get("nombre")).casefold())]
    maq_filtro = c_maq.selectbox("Máquina", ids_maq, key="ots_maquina", label_visibility="collapsed",
                                 format_func=lambda i: "Todas las máquinas" if i is None else mapa_maq[i]["nombre"])
    if not lectura and c_nueva.button("+ Nueva OT", type="primary", use_container_width=True):
        dialogo_nueva_ot(usuario)

    abiertas = [o for o in todas if E.en_curso(o)]
    diferidas = [o for o in todas if E.esta_diferida(o)]
    conteo = {
        "Abiertas": len(abiertas),
        "Diferidas a parada": len(diferidas),
        "Esperando a otros": len([o for o in abiertas if E.etapa_de(o) in E.DE_ESPERA]),
        "Máquina parada": len([o for o in abiertas if S.es_parada(o)]),
        "Cerradas": len([o for o in todas if not E.esta_abierta(o)]),
    }
    filtro = st.pills("Mostrar", FILTROS, default="Abiertas", key="ots_filtro", label_visibility="collapsed",
                      format_func=lambda f: f"{f} ({conteo[f]})") or "Abiertas"
    if filtro == "Cerradas":
        lista = sorted([o for o in todas if not E.esta_abierta(o)], key=lambda o: str(o.get("fecha_fin") or ""), reverse=True)
    elif filtro == "Diferidas a parada":
        lista = sorted(diferidas, key=lambda o: str(o.get("esperando_a") or ""))
    else:
        lista = abiertas
        if filtro == "Esperando a otros":
            lista = [o for o in lista if E.etapa_de(o) in E.DE_ESPERA]
        elif filtro == "Máquina parada":
            lista = [o for o in lista if S.es_parada(o)]
        lista = sorted(lista, key=lambda o: _orden(o, hoy))
    if maq_filtro is not None:
        lista = [o for o in lista if o.get("maquina_id") == maq_filtro]
    if texto:
        t = texto.casefold().strip()
        lista = [o for o in lista if t in " ".join(str(x) for x in (
            o.get("codigo"), mapa_maq.get(o.get("maquina_id"), {}).get("nombre"), o.get("descripcion"),
            o.get("esperando_a"), o.get("nro_ot_openorange"), o.get("nro_oc_openorange"))).casefold()]

    if not lista:
        if not todas:
            ui.estado_vacio("Todavía no hay órdenes de trabajo.", None if lectura else "Creá la primera con «+ Nueva OT».")
        else:
            ui.estado_vacio("No hay OTs con este filtro.", "Probá con «Abiertas» o borrá la búsqueda.")
        return

    pagina = 1
    if filtro == "Cerradas" and len(lista) > POR_PAGINA:
        paginas = -(-len(lista) // POR_PAGINA)
        pagina = st.number_input(f"Página (de {paginas})", min_value=1, max_value=paginas, step=1, key="ots_pagina_n")
        lista = lista[(pagina - 1) * POR_PAGINA: pagina * POR_PAGINA]

    df = pd.DataFrame([{
        "Código": o.get("codigo"),
        "Máquina": mapa_maq.get(o.get("maquina_id"), {}).get("nombre", "—"),
        "Qué pasa": S.descripcion_sin_marca(o)[:70],
        "Etapa": E.NOMBRE[E.etapa_de(o)],
        "Esperando a": (o.get("esperando_a") or "—") if E.esta_abierta(o) else "—",
        "Días": E.dias_en_etapa(o, ahora) if E.esta_abierta(o) else None,
        "Prometido": ui.fecha_corta(o.get("fecha_prometida")) if o.get("fecha_prometida") and E.esta_abierta(o) else "—",
        "Alertas": _alertas(o, hoy),
    } for o in lista])
    evento = st.dataframe(df, hide_index=True, use_container_width=True, on_select="rerun", selection_mode="single-row",
                          key="ots_tabla", height=min(38 + 35 * len(df), 600),
                          column_config={"Días": st.column_config.NumberColumn("Días en la etapa", format="%d")})
    st.caption(f"{len(df)} OT(s). Tocá una fila para abrir su expediente.")
    filas = evento.selection.rows if evento and evento.selection else []
    if filas and filas[0] < len(df):
        st.session_state["ot_sel_codigo"] = df.iloc[filas[0]]["Código"]
        st.rerun()
