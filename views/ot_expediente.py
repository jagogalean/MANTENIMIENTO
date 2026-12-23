"""
Expediente de una OT: todo lo de una reparación en una sola pantalla.

- Encabezado: máquina, etapa, a quién se espera, desde cuándo, fecha prometida y
  si la máquina está parada (con las horas corriendo).
- Una acción principal según la etapa (siempre hay un solo paso obvio).
- Pestañas: Pasos del preventivo (si viene de un plan) · Bitácora (notas y fotos) · Cotizaciones ·
  Repuestos · Datos y costos.
- La aprobación de cotizaciones de gerencia también vive acá (render_aprobaciones).

Las reglas están en database/ots_servicio.py y database/ot_etapas.py.
"""
from datetime import datetime, timedelta

import streamlit as st

from database.conection import update_ot, delete_ot, get_repuestos_cached
from database import ot_etapas as E
from database import ots_servicio as S
from database.permisos import solo_lectura
from views import ui

ICONO_EVENTO = {"nota": ":material/chat:", "etapa": ":material/swap_horiz:", "foto": ":material/photo_camera:",
                "cotizacion": ":material/request_quote:", "aprobacion": ":material/verified:",
                "sistema": ":material/info:"}
TIPOS_ARCHIVO = ["png", "jpg", "jpeg", "webp", "heic", "pdf"]
MONEDAS = ["PYG", "USD"]            # las mismas que el comparativo formal


# ------------------------------------------------------------------
# Costos (cálculo usado por la pestaña Datos y costos)
# ------------------------------------------------------------------
def calcular_costo_ot(tipo_ejecucion, horas_trabajadas=0, costo_hora_hombre=0, costo_repuestos=0,
                      costo_factura_tercero=0, costo_flete_logistica=0,
                      fecha_inicio_parada=None, fecha_fin_parada=None, costo_hora_parada=0):
    """Desglose de costos de una OT, interna o tercerizada.

    - Interno: Costo Directo = mano de obra (horas × costo hora-hombre) + repuestos.
    - Tercerizado: Costo Directo = factura del proveedor + flete/logística.
    - Siempre: Lucro Cesante = horas de parada × costo hora de parada de la máquina.
    """
    horas_parada = 0.0
    if fecha_inicio_parada and fecha_fin_parada and fecha_fin_parada > fecha_inicio_parada:
        horas_parada = (fecha_fin_parada - fecha_inicio_parada).total_seconds() / 3600
    costo_lucro_cesante = horas_parada * (costo_hora_parada or 0)
    if tipo_ejecucion == "interno":
        costo_mano_obra = (horas_trabajadas or 0) * (costo_hora_hombre or 0)
        costo_directo = costo_mano_obra + (costo_repuestos or 0)
    else:
        costo_mano_obra = 0
        costo_directo = (costo_factura_tercero or 0) + (costo_flete_logistica or 0)
    return {
        "horas_parada": round(horas_parada, 2),
        "costo_mano_obra": round(costo_mano_obra, 2),
        "costo_directo": round(costo_directo, 2),
        "costo_lucro_cesante": round(costo_lucro_cesante, 2),
        "costo_total": round(costo_directo + costo_lucro_cesante, 2),
    }


# ------------------------------------------------------------------
# Ayudas
# ------------------------------------------------------------------
def _flash(mensaje):
    st.session_state["ots_mensaje"] = mensaje
    st.rerun()


def _resultado(ok_msg):
    ok, msg = ok_msg
    if ok:
        _flash(msg)
    else:
        st.error(msg)


def _terceros():
    return [t for t in st.session_state.get("terceros", []) if t.get("activo") is not False]


def nombre_tercero(t):
    return (t or {}).get("contacto") or (t or {}).get("nombre") or "Proveedor"


def _tercero_de(ot):
    return next((t for t in st.session_state.get("terceros", []) if t.get("id") == ot.get("proveedor_id")), None)


def _archivos(subidos):
    return [(f.name, f.getvalue(), f.type) for f in (subidos or [])]


@st.cache_data(ttl=3000, show_spinner=False)
def _url(ruta):
    return S.url_archivo(ruta)


def _mostrar_archivo(ruta, ancho=240):
    url = _url(ruta)
    if not url:
        st.caption("(no se pudo abrir el archivo)")
    elif ruta.lower().endswith(".pdf"):
        st.link_button("Ver PDF", url, icon=":material/picture_as_pdf:")
    else:
        st.image(url, width=ancho)


def _hora_local(valor):
    """La base guarda la hora en UTC: se muestra en hora de Paraguay."""
    try:
        from zoneinfo import ZoneInfo
        return datetime.fromisoformat(str(valor).replace("Z", "+00:00")).astimezone(ZoneInfo("America/Asuncion")) \
            .replace(tzinfo=None)
    except Exception:
        return ui.a_datetime(valor)


def _ir_al_comparativo(ot, maquina):
    """Abre el Comparativo de cotizaciones precargado con las cotizaciones de esta OT."""
    with st.spinner("Preparando el comparativo..."):
        st.session_state["cmp_desde_ot"] = S.datos_para_comparativo(ot, maquina.get("nombre"))
    st.session_state["ir_a_comparativo"] = True
    st.rerun()


def _boton_comparativo(ot, maquina, pendientes, key):
    if st.button("Armar comparativo formal", key=key, use_container_width=True, icon=":material/balance:",
                 disabled=len(pendientes) < 2,
                 help="Informe PDF con análisis y recomendación, enviado por correo a Compras. "
                      "Se abre con estas cotizaciones ya cargadas. Necesita al menos 2."):
        _ir_al_comparativo(ot, maquina)


@st.cache_data(ttl=600, show_spinner=False)
def _comparativo(comparativo_id):
    return S.comparativo_de(comparativo_id)


def _mensaje_whatsapp(ot, maquina, tercero, etapa):
    empresa = (st.session_state.get("config_empresa") or {}).get("nombre_empresa") or "Mantenimiento"
    saludo = f"Hola {tercero.get('contacto') or ''}".strip() + f", te escribo de {empresa}."
    ref = f"{ot.get('codigo')} · {maquina.get('nombre', 'máquina')}"
    desc = S.descripcion_sin_marca(ot)[:200]
    if etapa == "cotizando":
        return f"{saludo} Necesitamos una cotización para {ref}: {desc}. ¿Nos la podés enviar? Gracias."
    if etapa == "programada":
        return f"{saludo} Para coordinar el trabajo de {ref}: ¿confirmamos la fecha? Gracias."
    if etapa == "por_facturar":
        return f"{saludo} ¿Nos podés enviar la factura del trabajo {ref}? Gracias."
    return f"{saludo} Te consulto por {ref}: {desc}"


def _boton_whatsapp(ot, maquina, etapa, key):
    tercero = _tercero_de(ot)
    if not tercero:
        return
    link = E.link_whatsapp(tercero.get("telefono"), _mensaje_whatsapp(ot, maquina, tercero, etapa))
    if link:
        st.link_button(f"WhatsApp a {nombre_tercero(tercero)}", link, icon=":material/chat:", use_container_width=True)
    else:
        st.caption(f"{nombre_tercero(tercero)} no tiene teléfono cargado (Terceros → Proveedores).")


def _elegir_proveedor(key, defecto_id=None, etiqueta="Proveedor"):
    """Devuelve (proveedor_id, nombre). Permite escribir uno que no está cargado."""
    terceros = _terceros()
    ids = [t["id"] for t in terceros] + ["otro"]
    mapa = {t["id"]: t for t in terceros}
    indice = ids.index(defecto_id) if defecto_id in ids else None
    elegido = st.selectbox(etiqueta, ids, index=indice, key=key, placeholder="Elegí o escribí para buscar",
                           format_func=lambda i: "Otro (escribir el nombre)" if i == "otro" else
                           f"{nombre_tercero(mapa[i])}" + (f" — {mapa[i].get('nombre')}" if mapa[i].get("nombre") and
                                                          mapa[i].get("contacto") else ""))
    if elegido == "otro":
        nombre = st.text_input("Nombre del proveedor", key=f"{key}_txt")
        return None, (nombre or "").strip()
    if elegido is None:
        return None, ""
    return elegido, nombre_tercero(mapa[elegido])


# ------------------------------------------------------------------
# Cierre
# ------------------------------------------------------------------
@st.dialog("Terminar el trabajo")
def _dialogo_cierre(ot, usuario):
    st.caption(f"{ot.get('codigo')} · {S.descripcion_sin_marca(ot)[:80]}")
    from views.cierre_falla import campos_cierre, faltan
    from database import fallas_similares as F
    datos = campos_cierre(ot, f"cierre_{ot.get('id')}")
    tercero = ot.get("responsable") == "tercero"
    horas = None
    if not tercero:
        sugeridas = round(E.horas_entre(ot.get("etapa_desde"), ui.ahora()), 1) if E.etapa_de(ot) == "en_reparacion" else 0.0
        horas = st.number_input("Horas trabajadas", min_value=0.0, step=0.5, value=float(ot.get("horas_trabajadas") or 0)
                                or min(sugeridas, 24.0), help="Tiempo real de trabajo (no la espera).")
    falta_factura = st.toggle("Falta la factura del proveedor", value=tercero,
                              help="La OT queda en «Por facturar» hasta que cargues la factura.")
    if st.button("Guardar y terminar", type="primary", use_container_width=True):
        if not (datos.get("trabajo_realizado") or "").strip():
            st.error("Contá brevemente qué se hizo: es lo que vas a buscar dentro de un año.")
            return
        pendientes = faltan(ot, datos)
        if pendientes:
            st.error(F.mensaje_faltan(pendientes))
            return
        try:
            ok, msg = S.cerrar_trabajo(ot, usuario, datos.get("trabajo_realizado"), datos.get("causa"), horas,
                                       falta_factura, sintoma=datos.get("sintoma"),
                                       modo_falla_id=datos.get("modo_falla_id"),
                                       especialidad=datos.get("especialidad"), maquina_id=datos.get("maquina_id"))
        except Exception as e:
            ui.error_amigable("No se pudo cerrar la OT.", e)
            return
        if ok:
            _flash(msg)
        st.error(msg)


# ------------------------------------------------------------------
# Acción principal según la etapa
# ------------------------------------------------------------------
def _form_cotizacion(ot, usuario, key):
    n = st.session_state.setdefault(f"cot_n_{key}", 0)
    k = f"{key}_{n}"
    proveedor_id, proveedor = _elegir_proveedor(f"cot_prov_{k}", ot.get("proveedor_id"))
    c1, c2 = st.columns([2, 1])
    monto = c1.number_input("Monto total *", min_value=0.0, step=100000.0, format="%.0f", key=f"cot_monto_{k}")
    moneda = c2.selectbox("Moneda", MONEDAS, key=f"cot_mon_{k}")
    plazo = st.text_input("Plazo de entrega / ejecución", placeholder="Ej.: 5 días hábiles", key=f"cot_plazo_{k}")
    detalle = st.text_input("Detalle", placeholder="Ej.: rebobinado del motor + rodamientos", key=f"cot_det_{k}")
    archivo = st.file_uploader("Foto o PDF de la cotización", type=TIPOS_ARCHIVO, key=f"cot_arch_{k}")
    if st.button("Guardar cotización", type="primary", use_container_width=True, key=f"cot_btn_{k}"):
        if not proveedor or not monto:
            st.error("Indicá el proveedor y el monto.")
            return
        try:
            S.agregar_cotizacion(ot, usuario, proveedor_id, proveedor, monto, moneda, detalle, plazo,
                                 _archivos([archivo])[0] if archivo else None)
        except Exception as e:
            ui.error_amigable("No se pudo guardar la cotización.", e)
            return
        st.session_state[f"cot_n_{key}"] = n + 1
        _flash(f"Cotización de {proveedor} guardada. Cuando tengas todas, enviala a gerencia.")


def _pasar_a_tercero(ot, usuario, key, etapa="cotizando", boton="Pedir cotización"):
    proveedor_id, proveedor = _elegir_proveedor(f"ter_prov_{key}", ot.get("proveedor_id"), "¿A qué proveedor?")
    fecha = st.date_input("¿Para cuándo prometió responder?", value=ui.hoy() + timedelta(days=2), format="DD/MM/YYYY",
                          key=f"ter_fecha_{key}")
    if st.button(boton, type="primary", key=f"ter_btn_{key}", use_container_width=True):
        extra = {"responsable": "tercero", "tipo_ejecucion": "tercerizado"}
        if proveedor_id:
            extra["proveedor_id"] = proveedor_id
        _resultado(S.mover_etapa(ot, etapa, usuario, esperando_a=proveedor or "proveedor", fecha_prometida=fecha,
                                 extra=extra))


def _acciones(ot, usuario, maquina):
    etapa = E.etapa_de(ot)
    oid = ot["id"]
    es_admin = usuario.get("rol") == "admin"
    if etapa == "diferida":
        _acciones_diferida(ot, usuario)
        return
    col = st.columns(3)

    if etapa in ("nueva", "diagnostico"):
        if col[0].button("Lo reparo yo", type="primary", key=f"acc_yo_{oid}", use_container_width=True,
                         icon=":material/build:"):
            _resultado(S.mover_etapa(ot, "en_reparacion", usuario, extra={"responsable": "yo"}))
        with col[1].popover("Lo hace un tercero", use_container_width=True, icon=":material/local_shipping:"):
            _pasar_a_tercero(ot, usuario, f"n{oid}")
        if etapa == "nueva" and col[2].button("Diagnosticar primero", key=f"acc_diag_{oid}", use_container_width=True):
            _resultado(S.mover_etapa(ot, "diagnostico", usuario))

    elif etapa == "cotizando":
        pendientes = S.listar_cotizaciones(oid, "Por aprobar")
        with col[0].popover(f"Cargar cotización ({len(pendientes)})", use_container_width=True,
                            icon=":material/request_quote:"):
            _form_cotizacion(ot, usuario, f"a{oid}")
        if col[1].button("Enviar a gerencia", type="primary", key=f"acc_env_{oid}", use_container_width=True,
                         disabled=not pendientes, icon=":material/send:"):
            _resultado(S.enviar_a_aprobacion(ot, usuario))
        with col[2]:
            _boton_comparativo(ot, maquina, pendientes, f"acc_cmp_{oid}")
        _boton_whatsapp(ot, maquina, etapa, f"wa_{oid}")
        st.caption("Con 2 o más cotizaciones podés armar el comparativo formal (PDF + correo a Compras): "
                   "al enviarlo, la OT pasa sola a «Por aprobar». Para algo chico, «Enviar a gerencia» directo.")

    elif etapa == "por_aprobar":
        st.info(f"Esperando la aprobación de gerencia hace {E.dias_en_etapa(ot, ui.ahora())} día(s).",
                icon=":material/hourglass_top:")
        render_aprobaciones(usuario, ot_id=oid, compacto=True)

    elif etapa == "esperando_repuesto":
        siguiente = "programada" if ot.get("responsable") == "tercero" else "en_reparacion"
        if col[0].button("Ya llegó lo que faltaba", type="primary", key=f"acc_lleg_{oid}", use_container_width=True,
                         icon=":material/inventory:"):
            _resultado(S.mover_etapa(ot, siguiente, usuario, esperando_a=ot.get("esperando_a")
                                     if siguiente == "programada" else None))

    elif etapa == "programada":
        if col[0].button("Empezó el trabajo", type="primary", key=f"acc_emp_{oid}", use_container_width=True,
                         icon=":material/play_arrow:"):
            _resultado(S.mover_etapa(ot, "en_reparacion", usuario))
        with col[1]:
            _boton_whatsapp(ot, maquina, etapa, f"wa_{oid}")

    elif etapa == "en_reparacion":
        if col[0].button("Terminado: a prueba", type="primary", key=f"acc_prueba_{oid}", use_container_width=True,
                         icon=":material/science:"):
            _resultado(S.mover_etapa(ot, "en_prueba", usuario))
        if col[1].button("Terminar y cerrar", key=f"acc_cerrar_{oid}", use_container_width=True,
                         icon=":material/task_alt:"):
            _dialogo_cierre(ot, usuario)
        with col[2].popover("Hay un problema", use_container_width=True, icon=":material/report:"):
            falta = st.text_input("¿Qué falta?", key=f"falta_{oid}", placeholder="Ej.: rodamiento 6204, sello mecánico")
            if st.button("Falta un repuesto", key=f"acc_falta_{oid}", use_container_width=True):
                _resultado(S.mover_etapa(ot, "esperando_repuesto", usuario, esperando_a="Compras",
                                         nota=f"Falta: {falta}" if falta else None))
            st.divider()
            st.caption("¿Lo tiene que hacer un tercero?")
            _pasar_a_tercero(ot, usuario, f"r{oid}", boton="Pasar a un tercero")

    elif etapa == "en_prueba":
        if col[0].button("Funciona bien: cerrar", type="primary", key=f"acc_ok_{oid}", use_container_width=True,
                         icon=":material/task_alt:"):
            _dialogo_cierre(ot, usuario)
        with col[1].popover("No funciona", use_container_width=True, icon=":material/undo:"):
            nota = st.text_input("¿Qué pasó en la prueba?", key=f"prueba_nota_{oid}")
            if st.button("Volver a reparación", key=f"acc_vuelve_{oid}", type="primary"):
                _resultado(S.mover_etapa(ot, "en_reparacion", usuario, nota=f"Falló la prueba: {nota}" if nota else
                                         "Falló la prueba."))

    elif etapa == "por_facturar":
        aprobada = next((c for c in S.listar_cotizaciones(oid, "Aprobada")), None)
        with col[0].popover("Cargar factura", use_container_width=True, icon=":material/receipt_long:"):
            with st.form(f"form_fac_{oid}", clear_on_submit=True):
                defecto = float(aprobada["monto"]) if aprobada and (aprobada.get("moneda") or "PYG") == "PYG" else 0.0
                monto = st.number_input("Monto de la factura (Gs.) *", min_value=0.0, step=100000.0, value=defecto,
                                        format="%.0f")
                numero = st.text_input("N° de factura")
                archivo = st.file_uploader("Foto o PDF de la factura", type=TIPOS_ARCHIVO)
                if st.form_submit_button("Guardar y cerrar la OT", type="primary", use_container_width=True):
                    if not monto:
                        st.error("Cargá el monto.")
                    else:
                        _resultado(S.cargar_factura(ot, usuario, monto, numero,
                                                    _archivos([archivo])[0] if archivo else None))
        with col[1]:
            _boton_whatsapp(ot, maquina, etapa, f"wa_{oid}")
        if col[2].button("Cerrar sin factura", key=f"acc_sinfac_{oid}", use_container_width=True, type="tertiary"):
            _resultado(S.mover_etapa(ot, "cerrada", usuario, nota="Cerrada sin factura."))

    else:  # cerrada
        st.success(f"Cerrada el {ui.fecha_corta(ot.get('fecha_fin'))}.", icon=":material/task_alt:")
        if es_admin and ui.boton_confirmar("Reabrir", f"acc_reabrir_{oid}", "La OT vuelve a «En reparación». ¿Confirmás?",
                                           texto_confirmar="Sí, reabrir"):
            _resultado(S.mover_etapa(ot, "en_reparacion", usuario, nota="Reabierta."))

    if etapa in DIFERIBLES and st.button("Diferir a parada", key=f"acc_diferir_{oid}", type="tertiary",
                                         icon=":material/event_busy:",
                                         help="No se puede hacer con la máquina andando: pasa al backlog de una parada "
                                              "programada y reserva los repuestos."):
        from views.paradas import dialogo_diferir
        dialogo_diferir("ot", oid, S.descripcion_sin_marca(ot), ot.get("maquina_id"), usuario)


DIFERIBLES = ("nueva", "diagnostico", "cotizando", "esperando_repuesto", "programada", "en_reparacion")


def _acciones_diferida(ot, usuario):
    """La OT espera una parada programada: se hace en la parada (o se saca de ella)."""
    oid = ot["id"]
    st.info(f"Diferida a la parada **{ui.texto_md(ot.get('esperando_a') or '—')}** desde el "
            f"{ui.fecha_corta(ot.get('etapa_desde'))}. Se trabaja desde **Trabajo → Paradas programadas**; "
            "al empezar la parada vuelve sola a «Programada».", icon=":material/event_busy:")
    c1, c2 = st.columns(2)
    with c1:
        sacar = ui.boton_confirmar("Sacar de la parada", f"acc_sacar_{oid}",
                                   "La OT vuelve a «Nueva» y se libera lo que estaba reservado para la parada. ¿Confirmás?",
                                   texto_confirmar="Sí, sacar", use_container_width=True)
    if sacar:
        from database import paradas_db as PD
        from views.paradas import item_activo_de
        item = item_activo_de("ot", oid)
        try:
            if item:
                PD.cancelar_item(item["id"], S._nombre_usuario(usuario), "Se sacó desde la OT")
            else:                                   # sin trabajo de parada vivo: solo se devuelve la OT
                S.update_ot(oid, {"etapa": "nueva", "estado": "Pendiente", "esperando_a": None,
                                  "etapa_desde": ui.ahora().isoformat()})
                S.refrescar_ots()
        except Exception as e:
            ui.error_amigable("No se pudo sacar la OT de la parada.", e)
            return
        _flash("La OT volvió a «Nueva».")


def _cambio_manual(ot, usuario):
    """Para los casos que no siguen el camino típico: mover a cualquier etapa o corregir la espera."""
    oid = ot["id"]
    actual = E.etapa_de(ot)
    if actual not in E.MANUALES:                # diferida: se maneja desde la parada
        return
    with st.expander("Mover a otra etapa o corregir a quién se espera"):
        c1, c2, c3 = st.columns([1.4, 1.4, 1])
        etapa = c1.selectbox("Etapa", E.MANUALES, index=E.MANUALES.index(actual), format_func=E.NOMBRE.get,
                             key=f"man_etapa_{oid}")
        espera = c2.text_input("Esperando a", value=ot.get("esperando_a") or "", key=f"man_espera_{oid}")
        fecha = c3.date_input("Fecha prometida", value=ui.a_fecha(ot.get("fecha_prometida")), format="DD/MM/YYYY",
                              key=f"man_fecha_{oid}")
        if st.button("Guardar", key=f"man_guardar_{oid}"):
            if etapa != actual:
                _resultado(S.mover_etapa(ot, etapa, usuario, esperando_a=espera or None, fecha_prometida=fecha))
            else:
                S.actualizar_espera(ot, usuario, espera, fecha)
                _flash("Datos de la espera actualizados.")


# ------------------------------------------------------------------
# Pestañas
# ------------------------------------------------------------------
def _tab_bitacora(ot, usuario):
    if not solo_lectura(usuario):            # gerencia solo lee la bitácora
        with st.container(border=True):
            _form_nota(ot, usuario)
    _lista_eventos(ot["id"])


def _form_nota(ot, usuario):
    oid = ot["id"]
    n = st.session_state.setdefault(f"bit_n_{oid}", 0)
    nota = st.text_area("Nueva nota", key=f"bit_nota_{oid}_{n}", height=80, label_visibility="collapsed",
                        placeholder="Ej.: llamé a Pérez, viene el jueves a las 8 · se desarmó y el eje está rayado")
    c1, c2 = st.columns([3, 1], vertical_alignment="bottom")
    fotos = c1.file_uploader("Fotos o PDF (podés sacarlas con el celular)", type=TIPOS_ARCHIVO,
                             accept_multiple_files=True, key=f"bit_fotos_{oid}_{n}")
    if c2.button("Agregar", type="primary", key=f"bit_btn_{oid}", use_container_width=True,
                 icon=":material/add_comment:"):
        if not (nota or "").strip() and not fotos:
            st.warning("Escribí una nota o agregá una foto.")
        else:
            try:
                S.agregar_nota(ot, nota, usuario, _archivos(fotos))
            except Exception as e:
                ui.error_amigable("No se pudo guardar en la bitácora.", e)
            else:
                st.session_state[f"bit_n_{oid}"] = n + 1
                st.rerun()


def _lista_eventos(oid):
    try:
        eventos = S.listar_eventos(oid)
    except Exception as e:
        ui.error_amigable("No se pudo leer la bitácora.", e)
        return
    if not eventos:
        st.caption("Todavía no hay movimientos.")
    for ev in eventos:
        cuando = _hora_local(ev.get("creado_en"))
        c_ic, c_tx = st.columns([0.06, 0.94])
        c_ic.markdown(ICONO_EVENTO.get(ev.get("tipo"), ":material/info:"))
        with c_tx:
            linea = f"{cuando:%d/%m %H:%M}" if cuando else ""
            if ev.get("usuario"):
                linea += f" · {ui.texto_md(ev['usuario'])}"
            st.caption(linea)
            if ev.get("texto"):
                st.markdown(ui.texto_md(ev["texto"]))
            if ev.get("archivo_path"):
                _mostrar_archivo(ev["archivo_path"])


def _tab_cotizaciones(ot, usuario):
    cotizaciones = S.listar_cotizaciones(ot["id"])
    color = {"Por aprobar": "orange", "Aprobada": "green", "Rechazada": "gray"}
    if not cotizaciones:
        st.caption("Todavía no hay cotizaciones.")
    for c in cotizaciones:
        with st.container(border=True):
            c1, c2 = st.columns([3, 1], vertical_alignment="center")
            c1.markdown(f"**{ui.texto_md(c.get('proveedor'))}** · {c.get('moneda')} "
                        f"{float(c.get('monto') or 0):,.0f}".replace(",", ".")
                        + (f"  \n:gray[{ui.texto_md(c.get('detalle'))}]" if c.get("detalle") else "")
                        + (f"  \n:gray[Plazo: {ui.texto_md(c.get('plazo'))}]" if c.get("plazo") else ""))
            c2.markdown(f":{color.get(c.get('estado'), 'gray')}-badge[{c.get('estado')}]"
                        + ("  \n:green-badge[Recomendada]" if c.get("recomendada") else ""))
            cmp_ = _comparativo(c.get("comparativo_id")) if c.get("comparativo_id") else None
            if cmp_:
                st.caption(f"Parte del comparativo {cmp_.get('codigo')}")
            if c.get("decidido_por"):
                st.caption(f"{c.get('estado')} por {c.get('decidido_por')} el {ui.fecha_corta(c.get('decidido_en'))}"
                           + (f" · {c.get('motivo')}" if c.get("motivo") else ""))
            if c.get("archivo_path"):
                _mostrar_archivo(c["archivo_path"], ancho=200)
    if E.etapa_de(ot) not in ("cerrada",) and not solo_lectura(usuario):
        pendientes = [c for c in cotizaciones if c.get("estado") == "Por aprobar"]
        if len(pendientes) >= 2 and not any(c.get("comparativo_id") for c in pendientes):
            maquina = next((m for m in st.session_state.get("maquinas", []) if m.get("id") == ot.get("maquina_id")), {})
            _boton_comparativo(ot, maquina, pendientes, f"tab_cmp_{ot['id']}")
        with st.expander("Cargar otra cotización"):
            _form_cotizacion(ot, usuario, f"t{ot['id']}")


def opciones_repuestos(ot, repuestos):
    """Repuestos para elegir en una OT: primero los instalados en su equipo y sus componentes (★), después el resto."""
    from database import arbol as A
    from database import stock as K
    from database import stock_db as SD
    arbol = A.Arbol(st.session_state.get("maquinas", []))
    sugeridos = K.sugeridos_para(arbol, ot.get("maquina_id"), SD.activo_repuestos())
    ordenados = K.ordenar_con_sugeridos(repuestos, sugeridos)
    marcados = set(sugeridos)

    def etiqueta(r):
        return (("★ " if r["id"] in marcados else "") + f"{r.get('codigo_interno') or ''} {r.get('nombre')} "
                f"(disponible {K.disponible(r)})").strip()
    return [r["id"] for r in ordenados], {r["id"]: etiqueta(r) for r in ordenados}, len(marcados)


def _tab_repuestos(ot, lectura=False, usuario=None):
    from database import stock_db as SD
    oid = ot["id"]
    repuestos = get_repuestos_cached()
    mapa_rep = {r["id"]: r for r in repuestos}
    consumos = [c for c in st.session_state.get("ot_repuestos", []) if c.get("ot_id") == oid]
    if consumos:
        st.dataframe([{"Repuesto": mapa_rep.get(c.get("repuesto_id"), {}).get("nombre", f"#{c.get('repuesto_id')}"),
                       "Cantidad": c.get("cantidad_usada"),
                       "Movimiento": "Devolución" if (c.get("cantidad_usada") or 0) < 0 else "Salida",
                       "Costo": ui.formato_gs((c.get("cantidad_usada") or 0)
                                              * (c.get("costo_unitario") or mapa_rep.get(c.get("repuesto_id"), {}).get("costo_unitario") or 0))}
                      for c in consumos], hide_index=True, use_container_width=True)
    else:
        st.caption("No se usaron repuestos del almacén en esta OT.")
    if lectura or not repuestos or not E.esta_abierta(ot):
        return
    ids, etiquetas, n_sug = opciones_repuestos(ot, repuestos)
    accion = st.segmented_control("Qué hacer", ["Usar", "Reservar", "Devolver"], default="Usar", key=f"exp_rep_acc_{oid}",
                                  help="Reservar: lo separa para esta OT sin sacarlo del pañol. Devolver: vuelve al stock lo que sobró.")
    if accion == "Devolver":
        usados = {}
        for c in consumos:
            usados[c["repuesto_id"]] = usados.get(c["repuesto_id"], 0) + int(c.get("cantidad_usada") or 0)
        ids = [i for i in ids if usados.get(i, 0) > 0]
        if not ids:
            st.caption("No hay nada para devolver en esta OT.")
            return
    c1, c2 = st.columns([3, 1])
    rep_id = c1.selectbox("Repuesto del almacén", ids, index=None, placeholder="Buscar por código o nombre",
                          format_func=lambda i: etiquetas[i], key=f"exp_rep_{oid}",
                          help=f"★ = instalado en este equipo o sus componentes ({n_sug})." if n_sug else None)
    cantidad = c2.number_input("Cantidad", min_value=1, step=1, key=f"exp_cant_{oid}")
    tipo = {"Usar": "Salida", "Reservar": "Reserva", "Devolver": "Devolución"}.get(accion or "Usar")
    boton = {"Salida": "Descontar del stock", "Reserva": "Reservar para esta OT", "Devolución": "Devolver al stock"}[tipo]
    if st.button(boton, key=f"exp_rep_btn_{oid}", disabled=rep_id is None):
        nombre = mapa_rep[rep_id]["nombre"]
        try:
            SD.movimiento(rep_id, tipo, cantidad, S._nombre_usuario(usuario), ot_id=oid)
        except SD.ErrorStock as e:
            st.error(str(e))
            return
        SD.refrescar()
        S.refrescar_repuestos()
        texto = {"Salida": f"Se usaron {cantidad} × {nombre} del almacén.",
                 "Reserva": f"Se reservaron {cantidad} × {nombre} para esta OT.",
                 "Devolución": f"Se devolvieron {cantidad} × {nombre} al almacén."}[tipo]
        S.registrar_evento(oid, "sistema", texto, usuario, etapa=E.etapa_de(ot))
        _flash(texto)


def _texto_cierre(ot):
    """Síntoma, causa, solución y modo de falla en markdown (texto escapado)."""
    from database import fallas_similares as F
    modo = next((m.get("nombre") for m in F.modos() if m.get("id") == ot.get("modo_falla_id")), None)
    lineas = []
    if ot.get("sintoma"):
        lineas.append(f"**Síntoma:** {ui.texto_md(ot['sintoma'])}")
    lineas.append(f"**Causa:** {ui.texto_md(ot.get('causa') or '—')}")
    lineas.append(f"**Qué se hizo:** {ui.texto_md(ot.get('trabajo_realizado') or '—')}")
    extra = " · ".join(x for x in (f"Modo de falla: {modo}" if modo else "",
                                   f"Especialidad: {ot['especialidad']}" if ot.get("especialidad") else "") if x)
    if extra:
        lineas.append(f":gray[{ui.texto_md(extra)}]")
    return "  \n".join(lineas)


def _datos_lectura(ot, maquina):
    """Datos y costos para gerencia: solo para leer."""
    repuestos = {r["id"]: r for r in get_repuestos_cached()}
    costo_rep = sum((c.get("cantidad_usada") or 0) * (repuestos.get(c.get("repuesto_id"), {}).get("costo_unitario") or 0)
                    for c in st.session_state.get("ot_repuestos", []) if c.get("ot_id") == ot["id"])
    mano_obra = float(ot.get("costo_mano_obra") or 0)
    terceros = float(ot.get("costo_factura_tercero") or 0) + float(ot.get("costo_flete_logistica") or 0)
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Costo de la OT", ui.formato_gs(mano_obra + costo_rep + terceros))
    m2.metric("Terceros", ui.formato_gs(terceros))
    m3.metric("Repuestos", ui.formato_gs(costo_rep))
    m4.metric("Parada", f"{float(ot.get('horas_paro') or 0):.1f} h")
    if ot.get("costo_lucro_cesante"):
        st.caption(f"Lucro cesante estimado por la parada: {ui.formato_gs(ot.get('costo_lucro_cesante'))}")
    filas = [("Tipo", ot.get("tipo_mantenimiento") or "—"), ("Prioridad", ot.get("prioridad") or "—"),
             ("Lo resuelve", E.RESPONSABLES.get(ot.get("responsable"), "—")),
             ("Abierta", ui.fecha_corta(ot.get("fecha_inicio"))), ("Terminada", ui.fecha_corta(ot.get("fecha_fin"))),
             ("Factura", ot.get("numero_factura") or "—"), ("OT OpenOrange", ot.get("nro_ot_openorange") or "—"),
             ("OC OpenOrange", ot.get("nro_oc_openorange") or "—")]
    st.markdown("  \n".join(f"**{k}:** {ui.texto_md(v)}" for k, v in filas))
    if ot.get("trabajo_realizado") or ot.get("causa") or ot.get("sintoma"):
        st.markdown(_texto_cierre(ot)
                    + (f" · {float(ot.get('horas_trabajadas') or 0):.1f} h de trabajo" if ot.get("horas_trabajadas") else ""))


def _tab_datos(ot, usuario, maquina):
    oid = ot["id"]
    tecnicos = {t["id"]: t for t in st.session_state.get("tecnicos", [])}
    c1, c2, c3 = st.columns(3)
    tipo = c1.selectbox("Tipo", S.TIPOS_OT, index=S.TIPOS_OT.index(ot.get("tipo_mantenimiento"))
                        if ot.get("tipo_mantenimiento") in S.TIPOS_OT else 0, key=f"dat_tipo_{oid}")
    prioridad = c2.selectbox("Prioridad", E.PRIORIDADES, index=E.PRIORIDADES.index(ot.get("prioridad"))
                             if ot.get("prioridad") in E.PRIORIDADES else 1, key=f"dat_prio_{oid}")
    resp_ops = list(E.RESPONSABLES) if tecnicos else ["yo", "tercero"]
    responsable = c3.selectbox("Lo resuelve", resp_ops, index=resp_ops.index(ot.get("responsable"))
                               if ot.get("responsable") in resp_ops else 0, format_func=E.RESPONSABLES.get,
                               key=f"dat_resp_{oid}")
    descripcion = st.text_area("Descripción", value=S.descripcion_sin_marca(ot), key=f"dat_desc_{oid}")
    tecnico_id = ot.get("tecnico_id")
    if tecnicos:
        ids = [None] + list(tecnicos)
        tecnico_id = st.selectbox("Técnico", ids, index=ids.index(tecnico_id) if tecnico_id in ids else 0,
                                  format_func=lambda i: "Sin asignar" if i is None else tecnicos[i]["nombre"],
                                  key=f"dat_tec_{oid}")
    c4, c5 = st.columns(2)
    requiere = c4.toggle("Requiere permiso de trabajo", value=bool(ot.get("requiere_permiso_trabajo")), key=f"dat_req_{oid}",
                         help="LOTO, trabajo en altura, eléctrico, espacio confinado")
    emitido = c5.toggle("Permiso emitido y firmado", value=bool(ot.get("permiso_trabajo_emitido")), disabled=not requiere,
                        key=f"dat_emi_{oid}")
    c6, c7 = st.columns(2)
    nro_ot = c6.text_input("N° OT OpenOrange", value=ot.get("nro_ot_openorange") or "", key=f"dat_oo_{oid}")
    nro_oc = c7.text_input("N° OC OpenOrange", value=ot.get("nro_oc_openorange") or "", key=f"dat_oc_{oid}")
    if st.button("Guardar datos", type="primary", key=f"dat_guardar_{oid}"):
        patch = {"tipo_mantenimiento": tipo, "prioridad": prioridad, "responsable": responsable,
                 "descripcion": (descripcion or "").strip(), "tecnico_id": tecnico_id,
                 "requiere_permiso_trabajo": requiere, "permiso_trabajo_emitido": bool(requiere and emitido),
                 "nro_ot_openorange": (nro_ot or "").strip() or None, "nro_oc_openorange": (nro_oc or "").strip() or None}
        cambios = {k: v for k, v in patch.items() if v != ot.get(k)}
        if not cambios:
            st.info("No había cambios.")
        else:
            try:
                update_ot(oid, cambios)
            except Exception as e:
                ui.error_amigable("No se pudieron guardar los datos.", e)
            else:
                S.refrescar_ots()
                _flash(f"{ot.get('codigo')} actualizada.")

    if ot.get("trabajo_realizado") or ot.get("causa") or ot.get("sintoma") or ot.get("horas_trabajadas"):
        st.markdown("**Cierre**")
        st.markdown(_texto_cierre(ot) + f"  \n:gray[Horas trabajadas: {float(ot.get('horas_trabajadas') or 0):.1f}]")

    with st.expander("Costos"):
        _costos(ot, maquina, tecnicos)

    if usuario.get("rol") == "admin":
        with st.expander("Más acciones"):
            if E.esta_abierta(ot) and ui.boton_confirmar(
                    "Forzar cierre", f"ot_forzar_{oid}", "Cierra la OT aunque falte el permiso. Queda anotado. ¿Confirmás?",
                    texto_confirmar="Sí, forzar cierre"):
                ok, msg = S.cambiar_estado(ot, "Completada", forzar=True, usuario=usuario)
                if ok:
                    update_ot(oid, {"etapa": "cerrada"})
                    S.refrescar_ots()
                    _flash(f"{ot.get('codigo')} cerrada.")
                st.error(msg)
            if ui.boton_confirmar("Eliminar OT", f"ot_borrar_{oid}",
                                  f"Se elimina **{ot.get('codigo')}** con su bitácora. No se puede deshacer.",
                                  texto_confirmar="Sí, eliminar"):
                try:
                    delete_ot(oid)
                except Exception as e:
                    ui.error_amigable("No se pudo eliminar la OT (puede tener repuestos o compras asociadas).", e)
                else:
                    S.refrescar_ots()
                    st.session_state.pop("ot_sel_codigo", None)
                    _flash(f"{ot.get('codigo')} eliminada.")


def form_horario_parada(ot, usuario, ahora, key):
    """Parada que no se cargó en el momento: desde (día y hora) – hasta (día y hora), o «sigue parada»."""
    ini = ui.a_datetime(ot.get("fecha_inicio_parada")) or (ahora - timedelta(hours=1))
    fin = ui.a_datetime(ot.get("fecha_fin_parada")) or ahora
    st.caption("Para cuando no se pudo marcar en el momento. Reemplaza el horario de parada de esta OT.")
    c1, c2 = st.columns(2)
    d_ini = c1.date_input("Desde (día)", value=ini.date(), max_value=ahora.date(), format="DD/MM/YYYY", key=f"{key}_di")
    h_ini = c2.time_input("Hora", value=ini.time().replace(second=0, microsecond=0), step=300, key=f"{key}_hi")
    sigue = st.checkbox("Sigue parada", value=False, key=f"{key}_sigue", disabled=not E.esta_abierta(ot))
    desde, hasta = datetime.combine(d_ini, h_ini), None
    if not sigue:
        c3, c4 = st.columns(2)
        d_fin = c3.date_input("Hasta (día)", value=fin.date(), max_value=ahora.date(), format="DD/MM/YYYY", key=f"{key}_df")
        h_fin = c4.time_input("Hora ", value=fin.time().replace(second=0, microsecond=0), step=300, key=f"{key}_hf")
        hasta = datetime.combine(d_fin, h_fin)
        if hasta > desde:
            st.markdown(f"**{(hasta - desde).total_seconds() / 3600:.1f} h de parada**")
    if st.button("Guardar horario", type="primary", key=f"{key}_ok"):
        ok, msg = S.cargar_horario_parada(ot, desde, hasta, usuario)
        if ok:
            _flash(msg)
        else:
            st.error(msg)


def _costos(ot, maquina, tecnicos):
    """Costos de la OT. La parada se toma de las fechas reales; se pueden corregir a mano."""
    oid = ot["id"]
    repuestos = {r["id"]: r for r in get_repuestos_cached()}
    costo_repuestos = sum((c.get("cantidad_usada") or 0) * (repuestos.get(c.get("repuesto_id"), {}).get("costo_unitario") or 0)
                          for c in st.session_state.get("ot_repuestos", []) if c.get("ot_id") == oid)
    tipo = st.segmented_control("Ejecución", ["interno", "tercerizado"],
                                default=ot.get("tipo_ejecucion") if ot.get("tipo_ejecucion") in ("interno", "tercerizado")
                                else ("tercerizado" if ot.get("responsable") == "tercero" else "interno"),
                                format_func=lambda x: "Interna" if x == "interno" else "Tercerizada",
                                key=f"costo_tipo_{oid}") or "interno"
    ini = ui.a_datetime(ot.get("fecha_inicio_parada"))
    fin = ui.a_datetime(ot.get("fecha_fin_parada")) or (ui.ahora() if E.es_parada(ot) else None)
    ini_dt, fin_dt = ini, fin
    if ini:
        c1, c2, c3, c4 = st.columns(4)
        f_ini = c1.date_input("Inicio de parada", value=ini.date(), format="DD/MM/YYYY", key=f"costo_fi_{oid}")
        h_ini = c2.time_input("Hora", value=ini.time().replace(second=0, microsecond=0), key=f"costo_hi_{oid}")
        fin = fin or ui.ahora()
        f_fin = c3.date_input("Fin de parada", value=fin.date(), format="DD/MM/YYYY", key=f"costo_ff_{oid}")
        h_fin = c4.time_input("Hora ", value=fin.time().replace(second=0, microsecond=0), key=f"costo_hf_{oid}")
        ini_dt, fin_dt = datetime.combine(f_ini, h_ini), datetime.combine(f_fin, h_fin)
    else:
        st.caption("Esta OT no registró parada de máquina.")

    horas = float(ot.get("horas_trabajadas") or 0)
    tecnico_id = ot.get("tecnico_id")
    monto_factura = float(ot.get("costo_factura_tercero") or 0)
    flete = float(ot.get("costo_flete_logistica") or 0)
    numero_factura = ot.get("numero_factura") or ""
    if tipo == "interno":
        c1, c2 = st.columns(2)
        horas = c1.number_input("Horas trabajadas", min_value=0.0, step=0.5, value=horas, key=f"costo_horas_{oid}")
        if tecnicos:
            ids = list(tecnicos)
            tecnico_id = c2.selectbox("Técnico (costo hora-hombre)", ids, index=ids.index(tecnico_id) if tecnico_id in ids else 0,
                                      format_func=lambda i: f"{tecnicos[i]['nombre']} ({ui.formato_gs(tecnicos[i].get('costo_hora_hombre'))}/h)",
                                      key=f"costo_tec_{oid}")
    else:
        c1, c2, c3 = st.columns(3)
        numero_factura = c1.text_input("N° de factura", value=numero_factura, key=f"costo_nf_{oid}")
        monto_factura = c2.number_input("Monto factura (Gs.)", min_value=0.0, step=100000.0, value=monto_factura,
                                        format="%.0f", key=f"costo_mf_{oid}")
        flete = c3.number_input("Flete / logística (Gs.)", min_value=0.0, step=10000.0, value=flete, format="%.0f",
                                key=f"costo_fl_{oid}")
    hh = float(tecnicos.get(tecnico_id, {}).get("costo_hora_hombre") or 0)
    r = calcular_costo_ot(tipo, horas, hh, costo_repuestos, monto_factura, flete, ini_dt, fin_dt,
                          maquina.get("costo_hora_parada") or 0)
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Parada", f"{r['horas_parada']:.1f} h")
    m2.metric("Costo directo", ui.formato_gs(r["costo_directo"]))
    m3.metric("Lucro cesante", ui.formato_gs(r["costo_lucro_cesante"]))
    m4.metric("Total", ui.formato_gs(r["costo_total"]))
    if st.button("Guardar costos", key=f"costo_guardar_{oid}",
                 disabled=bool(ini_dt and fin_dt and fin_dt <= ini_dt)):
        patch = {"tipo_ejecucion": tipo, "costo_lucro_cesante": r["costo_lucro_cesante"], "costo_total_ot": r["costo_total"],
                 "horas_trabajadas": horas or None}
        if ini_dt and not E.es_parada(ot):
            patch.update({"horas_paro": r["horas_parada"], "fecha_inicio_parada": ini_dt.isoformat(),
                          "fecha_fin_parada": fin_dt.isoformat() if fin_dt else None})
        if tipo == "interno":
            patch.update({"costo_mano_obra": r["costo_mano_obra"], "costo_factura_tercero": 0, "costo_flete_logistica": 0})
        else:
            patch.update({"numero_factura": numero_factura or None, "costo_factura_tercero": monto_factura,
                          "costo_flete_logistica": flete, "costo_mano_obra": 0})
        try:
            update_ot(oid, patch)
        except Exception as e:
            ui.error_amigable("No se pudieron guardar los costos.", e)
        else:
            S.refrescar_ots()
            _flash(f"Costos de {ot.get('codigo')} guardados: {ui.formato_gs(r['costo_total'])}.")


# ------------------------------------------------------------------
# Aprobación de cotizaciones (gerencia)
# ------------------------------------------------------------------
def render_aprobaciones(usuario, ot_id=None, compacto=False):
    """Cotizaciones que esperan la decisión de gerencia.

    - Gerencia aprueba o rechaza con un clic (queda registrado quién y cuándo).
    - El coordinador puede registrar una aprobación que gerencia dio por otro medio.
    Devuelve la cantidad de cotizaciones pendientes mostradas.
    """
    try:
        pendientes = S.listar_cotizaciones(ot_id, "Por aprobar")
    except Exception as e:
        ui.error_amigable("No se pudieron leer las cotizaciones.", e)
        return 0
    if not pendientes:
        if not compacto:
            st.caption("No hay cotizaciones esperando aprobación.")
        return 0
    pendientes = sorted(pendientes, key=lambda c: (c.get("ot_id"), not c.get("recomendada")))
    rol = usuario.get("rol")
    ots = {o["id"]: o for o in st.session_state.get("ots", [])}
    maquinas = {m["id"]: m for m in st.session_state.get("maquinas", [])}
    for c in pendientes:
        ot = ots.get(c["ot_id"]) or {"id": c["ot_id"], "codigo": f"OT #{c['ot_id']}"}
        maquina = maquinas.get(ot.get("maquina_id"), {})
        with st.container(border=True):
            monto = f"{c.get('moneda') or 'PYG'} {float(c.get('monto') or 0):,.0f}".replace(",", ".")
            st.markdown(f"**{monto}** · {ui.texto_md(c.get('proveedor'))}"
                        + ("  :green-badge[Recomendada en el comparativo]" if c.get("recomendada") else ""))
            if not compacto:
                st.markdown(f"{ot.get('codigo')} · **{ui.texto_md(maquina.get('nombre', 'Máquina'))}**  \n"
                            f"{ui.texto_md(S.descripcion_sin_marca(ot)[:140])}")
            detalle = " · ".join(x for x in (c.get("detalle"), f"Plazo: {c['plazo']}" if c.get("plazo") else None) if x)
            if detalle:
                st.caption(ui.texto_md(detalle))
            if c.get("archivo_path"):
                with st.expander("Ver cotización"):
                    _mostrar_archivo(c["archivo_path"], ancho=420)
            cmp_ = _comparativo(c.get("comparativo_id")) if c.get("comparativo_id") else None
            if cmp_ and cmp_.get("informe_pdf_path"):
                url = S.url_archivo(cmp_["informe_pdf_path"], bucket="cotizaciones")
                if url:
                    st.link_button(f"Ver informe {cmp_.get('codigo')}", url, icon=":material/picture_as_pdf:")
            key = f"apr_{c['id']}_{'c' if compacto else 'l'}"
            if rol == "gerente":
                b1, b2 = st.columns(2)
                if b1.button("Aprobar", type="primary", key=f"{key}_si", use_container_width=True, icon=":material/check:"):
                    _resultado(S.decidir_cotizacion(c, ot, True, usuario))
                with b2.popover("Rechazar", use_container_width=True, icon=":material/close:"):
                    motivo = st.text_input("Motivo", key=f"{key}_mot", placeholder="Ej.: pedir otra cotización, muy caro")
                    if st.button("Confirmar rechazo", key=f"{key}_no"):
                        _resultado(S.decidir_cotizacion(c, ot, False, usuario, motivo))
            elif rol == "admin":
                with st.popover("Registrar decisión de gerencia", use_container_width=True, icon=":material/verified:"):
                    st.caption("Si gerencia te respondió por otro medio (correo, WhatsApp, en persona).")
                    quien = st.text_input("¿Quién decidió?", value="Gerencia", key=f"{key}_quien")
                    decision = st.radio("Decisión", ["Aprobó", "Rechazó"], horizontal=True, key=f"{key}_dec")
                    motivo = st.text_input("Comentario", key=f"{key}_mot")
                    if st.button("Registrar", type="primary", key=f"{key}_reg"):
                        _resultado(S.decidir_cotizacion(c, ot, decision == "Aprobó", usuario, motivo,
                                                        en_nombre_de=quien or "Gerencia"))
    return len(pendientes)


# ------------------------------------------------------------------
# Pasos del preventivo: código de respuesta por tarea (negativo → correctiva)
# ------------------------------------------------------------------
def _actividades_de_plan(plan_id):
    acts = [a for a in st.session_state.get("plan_actividades", []) if a.get("plan_id") == plan_id]
    return sorted(acts, key=lambda a: (str(a.get("id"))))


def _tab_pasos(ot, usuario, lectura=False):
    from database import arbol as A
    from database import arbol_db as D

    oid = ot["id"]
    acts = _actividades_de_plan(ot.get("plan_id"))
    if not acts:
        st.caption("El plan de esta OT no tiene tareas cargadas.")
        return
    arbol = A.Arbol(st.session_state.get("maquinas", []))
    pasos = {p.get("actividad_id"): p for p in D.pasos_de_ot(oid)}
    codigos = D.codigos_respuesta()
    textos = dict(codigos)
    opciones = [None] + [c for c, _ in codigos]
    hechos = sum(1 for a in acts if (pasos.get(a.get("id")) or {}).get("codigo_respuesta") is not None)
    st.caption(f"{hechos} de {len(acts)} tareas con código de respuesta. Los códigos negativos (−) indican "
               "un problema: desde acá se abre la OT correctiva para esa parte.")

    with st.form(f"pasos_{oid}", border=False):
        elegidos = {}
        for i, a in enumerate(acts, start=1):
            paso = pasos.get(a.get("id")) or {}
            activo_id = a.get("activo_id") or ot.get("maquina_id")
            with st.container(border=True):
                st.markdown(f"**{i}. {ui.texto_md(a.get('actividad'))}**")
                datos = [arbol.etiqueta(activo_id) if activo_id in arbol.nodos else None, a.get("tipo_tarea"),
                         a.get("especialidad"), f"{a['duracion_min']} min" if a.get("duracion_min") else None,
                         "con máquina parada" if a.get("requiere_parada") else None,
                         f"Lubricante: {a.get('lubricante')} {a.get('cantidad_lubricante') or ''}".strip()
                         if a.get("lubricante") else None]
                st.caption(" · ".join(str(x) for x in datos if x))
                actual = paso.get("codigo_respuesta")
                c1, c2 = st.columns([1.2, 2])
                codigo = c1.selectbox("Código de respuesta", opciones, key=f"paso_cod_{oid}_{a.get('id')}",
                                      index=opciones.index(actual) if actual in opciones else 0, disabled=lectura,
                                      format_func=lambda c: "Sin responder" if c is None else A.texto_codigo(c, textos.get(c, "")))
                obs = c2.text_input("Observación", value=paso.get("observacion") or "", disabled=lectura,
                                    key=f"paso_obs_{oid}_{a.get('id')}")
                elegidos[a.get("id")] = (a, codigo, obs, activo_id)
        guardar = st.form_submit_button("Guardar pasos", type="primary", disabled=lectura)
    if guardar:
        cambios = 0
        try:
            for aid, (a, codigo, obs, activo_id) in elegidos.items():
                previo = pasos.get(aid) or {}
                if codigo == previo.get("codigo_respuesta") and (obs or "").strip() == (previo.get("observacion") or ""):
                    continue
                D.guardar_paso(oid, a, codigo, obs, S._nombre_usuario(usuario), activo_id)
                cambios += 1
        except Exception as e:
            ui.error_amigable("No se pudieron guardar los pasos (¿falta aplicar sql/08_arbol_activos.sql?).", e)
            return
        _flash(f"{cambios} paso(s) guardados." if cambios else "No había cambios.")

    negativos = [p for p in pasos.values() if A.es_negativo(p.get("codigo_respuesta"))]
    if not negativos:
        return
    st.markdown("**Tareas con problema**")
    por_id = {o.get("id"): o for o in st.session_state.get("ots", [])}
    for p in negativos:
        nombre = arbol.etiqueta(p.get("activo_id")) if p.get("activo_id") in arbol.nodos else ""
        texto = f"{A.texto_codigo(p['codigo_respuesta'], textos.get(p['codigo_respuesta'], ''))} · {p.get('descripcion')}"
        c1, c2, c3 = st.columns([3, 1.3, 1.3], vertical_alignment="center")
        c1.markdown(f":red[{ui.texto_md(texto)}]" + (f"  \n:gray[{ui.texto_md(nombre)}]" if nombre else ""))
        correctiva = por_id.get(p.get("ot_correctiva_id"))
        diferido = None if p.get("ot_correctiva_id") else _paso_diferido(p.get("id"))
        if diferido:
            c2.caption("Diferido a parada")
            continue
        if not lectura and not p.get("ot_correctiva_id") and c3.button(
                "Diferir a parada", key=f"paso_dif_{p.get('id')}", use_container_width=True):
            from views.paradas import dialogo_diferir
            dialogo_diferir("preventivo", p.get("id"), f"{p.get('descripcion')}"
                            + (f". {p['observacion']}" if p.get("observacion") else ""),
                            p.get("activo_id") or ot.get("maquina_id"), usuario)
        if p.get("ot_correctiva_id"):
            c2.caption(f"Correctiva: {correctiva.get('codigo') if correctiva else 'creada'}")
        elif not lectura and c2.button("Crear OT correctiva", key=f"paso_corr_{p.get('id')}", use_container_width=True):
            descripcion = (f"Detectado en el preventivo {ot.get('codigo')}: {p.get('descripcion')} "
                           f"({A.texto_codigo(p['codigo_respuesta'], textos.get(p['codigo_respuesta'], ''))})"
                           + (f". {p['observacion']}" if p.get("observacion") else ""))
            try:
                codigo, _ = S.crear_ot({"maquina_id": p.get("activo_id") or ot.get("maquina_id"),
                                        "tipo_mantenimiento": "Correctivo", "descripcion": descripcion,
                                        "prioridad": "Media", "usuario": usuario, "origen": "coordinador"})
                nueva = next((o for o in st.session_state.get("ots", []) if o.get("codigo") == codigo), None)
                if nueva:
                    D.vincular_correctiva(p.get("id"), nueva["id"])
                S.registrar_evento(oid, "sistema", f"Se abrió la OT correctiva {codigo} por: {p.get('descripcion')}.", usuario)
            except Exception as e:
                ui.error_amigable("No se pudo crear la OT correctiva.", e)
                return
            _flash(f"OT correctiva {codigo} creada.")


def _paso_diferido(paso_id):
    try:
        from views.paradas import item_activo_de
        return item_activo_de("preventivo", paso_id)
    except Exception:
        return None


# ------------------------------------------------------------------
# Pantalla del expediente
# ------------------------------------------------------------------
def render_expediente(ot, usuario):
    ahora = ui.ahora()
    oid = ot["id"]
    maquina = next((m for m in st.session_state.get("maquinas", []) if m.get("id") == ot.get("maquina_id")), {})
    etapa = E.etapa_de(ot)

    st.caption(f"{ot.get('codigo')} · {ot.get('tipo_mantenimiento') or 'Correctivo'} · abierta el "
               f"{ui.fecha_corta(ot.get('fecha_inicio'))} · lo resuelve: {E.RESPONSABLES.get(ot.get('responsable'), 'Yo')}")
    desc = S.descripcion_sin_marca(ot)
    st.subheader(f"{maquina.get('nombre', 'Máquina')}")
    st.markdown(ui.texto_md(desc) if desc else "_Sin descripción_")

    etiquetas = [f":{E.COLOR[etapa]}-badge[{E.NOMBRE[etapa]}]"]
    if ot.get("prioridad"):
        etiquetas.append(f":{'red' if ot['prioridad'] == 'Alta' else 'gray'}-badge[Prioridad {ot['prioridad']}]")
    if maquina.get("criticidad"):
        etiquetas.append(f":gray-badge[Criticidad {maquina['criticidad']}]")
    if S.falta_permiso(ot) and E.esta_abierta(ot):
        etiquetas.append(":red-badge[Falta permiso de trabajo]")
    st.markdown(" ".join(etiquetas))

    if E.esta_abierta(ot) and (ot.get("tipo_mantenimiento") or "Correctivo") == "Correctivo" and desc:
        from views.cierre_falla import tarjetas_antecedentes
        with st.container():
            tarjetas_antecedentes(desc, ot.get("maquina_id"), f"exp_ant_{oid}", excluir_ot_id=oid, plegado=True)

    lectura = solo_lectura(usuario)
    c_parada, c_espera = st.columns([1, 2], vertical_alignment="center")
    with c_parada:
        parada = S.es_parada(ot) if lectura else st.toggle("Máquina parada", value=S.es_parada(ot), key=f"exp_parada_{oid}_{S.es_parada(ot)}",
                           disabled=not E.esta_abierta(ot))
        if parada != S.es_parada(ot):
            S.cambiar_parada(ot, parada, usuario)
            _flash("Máquina marcada como parada." if parada else "La máquina volvió a funcionar.")
        if S.es_parada(ot):
            horas = E.horas_parada_corriendo(ot, ahora)
            costo = horas * float(maquina.get("costo_hora_parada") or 0)
            st.markdown(f":red[**Parada hace {horas:.0f} h**]" + (f"  \n:gray[≈ {ui.formato_gs(costo)} de lucro cesante]"
                                                                  if costo else ""))
        elif float(ot.get("horas_paro") or 0):
            st.caption(f"Estuvo parada {float(ot['horas_paro']):.1f} h")
        if not lectura:
            with st.popover("Cargar / corregir horario de parada", icon=":material/schedule:"):
                form_horario_parada(ot, usuario, ahora, f"exp_hpar_{oid}")
    with c_espera:
        if ot.get("esperando_a") and E.esta_abierta(ot):
            dias = E.dias_en_etapa(ot, ahora)
            texto = f"Esperando a **{ui.texto_md(ot['esperando_a'])}** hace {dias} día(s)"
            if ot.get("fecha_prometida"):
                vencida = E.promesa_vencida(ot, ahora.date())
                texto += f" · {'❗ prometió para el' if vencida else 'prometido para el'} {ui.fecha_corta(ot['fecha_prometida'])}"
                (st.error if vencida else st.info)(texto)
            else:
                st.info(texto)

    if lectura:
        if etapa == "por_aprobar":            # gerencia decide la cotización desde acá
            with st.container(border=True):
                st.markdown("**Cotizaciones para aprobar**")
                render_aprobaciones(usuario, ot_id=oid, compacto=True)
        st.caption("Vista de solo lectura: el coordinador de mantenimiento es quien actualiza esta OT.")
    else:
        with st.container(border=True):
            if S.falta_permiso(ot) and etapa in ("nueva", "diagnostico", "programada", "esperando_repuesto"):
                st.warning("Esta OT requiere permiso de trabajo: emitilo antes de empezar (pestaña Datos).")
            _acciones(ot, usuario, maquina)
        if E.esta_abierta(ot):
            _cambio_manual(ot, usuario)

    try:
        n_cot = len(S.listar_cotizaciones(oid))
    except Exception:
        n_cot = 0
    n_rep = len([c for c in st.session_state.get("ot_repuestos", []) if c.get("ot_id") == oid])
    n_pasos = len(_actividades_de_plan(ot.get("plan_id"))) if ot.get("plan_id") else 0
    nombres = ["Bitácora", f"Cotizaciones ({n_cot})", f"Repuestos ({n_rep})", "Datos y costos"]
    if n_pasos:
        nombres.insert(0, f"Pasos del preventivo ({n_pasos})")
    pestanas = st.tabs(nombres)
    if n_pasos:
        with pestanas[0]:
            _tab_pasos(ot, usuario, lectura)
        pestanas = pestanas[1:]
    t_bit, t_cot, t_rep, t_dat = pestanas
    with t_bit:
        _tab_bitacora(ot, usuario)
    with t_cot:
        _tab_cotizaciones(ot, usuario)
    with t_rep:
        _tab_repuestos(ot, lectura, usuario)
    with t_dat:
        if lectura:
            _datos_lectura(ot, maquina)
        else:
            _tab_datos(ot, usuario, maquina)
