import hashlib

import pandas as pd
import streamlit as st

from database import inventario_excel as inv
from database import stock as K
from database import stock_db as SD
from database.conection import insert_repuesto, get_repuestos, update_repuesto
from views import ui

try:  # la caché corta de repuestos existe en las versiones nuevas de conection.py
    from database.conection import get_repuestos_cached
except ImportError:  # pragma: no cover
    get_repuestos_cached = None

NINGUNA = "— no usar —"


def _refrescar_repuestos():
    if get_repuestos_cached is not None:
        get_repuestos_cached.clear()
    st.session_state.repuestos = get_repuestos()
    SD.movimientos.clear()


def _vista_texto(df):
    """Para mostrar una planilla cruda sin que Streamlit se queje de tipos mezclados."""
    return df.map(lambda v: "" if v is None else str(v))


# ----------------------------------------------------------------
# Importador de inventario desde Excel
# ----------------------------------------------------------------
def _render_resultado_anterior():
    """Muestra el resultado de la última carga (queda visible después de recargar la pantalla)."""
    res = st.session_state.pop("inv_resultado", None)
    if not res:
        return
    if res["fallidas"]:
        st.warning(f"✅ Se cargaron {res['cargados']} repuesto(s). ⚠️ {len(res['fallidas'])} no se pudieron guardar.")
        st.dataframe(pd.DataFrame(res["fallidas"]).rename(columns={"fila": "Fila en tu Excel", "nombre": "Nombre", "motivo": "Motivo"}),
                     hide_index=True, width="stretch")
        st.download_button("⬇️ Descargar las que fallaron", data=inv.reporte_filas_con_problemas(res["fallidas"]),
                           file_name="repuestos_no_cargados.xlsx", key="dl_fallidas",
                           mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    else:
        st.success(f"✅ Se cargaron {res['cargados']} repuesto(s) correctamente"
                   + (f" ({res['automaticos']} con código generado automáticamente)." if res["automaticos"] else "."))
    if res.get("omitidas"):
        st.info(f"Además, {res['omitidas']} fila(s) de tu Excel no se cargaron por problemas en los datos "
                "(las viste en la vista previa).")


def _render_importador(repuestos):
    st.session_state.setdefault("inv_n", 0)
    with st.expander("Importar inventario desde Excel", expanded=False):
        st.caption(
            "Subí tu planilla tal como la tenés: no hace falta renombrar columnas ni tener códigos. "
            "Vas a elegir qué columna es cada dato, ver una vista previa y recién ahí confirmar."
        )
        st.download_button(
            "⬇️ Descargar plantilla de ejemplo (opcional)", data=inv.generar_plantilla_excel(),
            file_name="plantilla_repuestos.xlsx", key="dl_plantilla_inv",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        archivo = st.file_uploader("Tu planilla de inventario (.xlsx)", type=["xlsx"],
                                   key=f"inv_archivo_{st.session_state['inv_n']}",
                                   help="Si tu archivo es un .xls antiguo, abrilo en Excel y guardalo como .xlsx.")
        if not archivo:
            return

        contenido = archivo.getvalue()
        try:
            hojas = inv.listar_hojas(contenido)
        except Exception as e:
            st.error(f"❌ No se pudo abrir el archivo. ¿Es un .xlsx válido? Detalle: {e}")
            return

        c1, c2 = st.columns([0.65, 0.35])
        hoja = c1.selectbox("Hoja del Excel", hojas, key="inv_hoja")
        fila_titulos = int(c2.number_input("Fila donde están los títulos", min_value=1, value=1, step=1, key="inv_fila",
                                           help="1 = la primera fila. Subila si tu planilla tiene un título o filas vacías arriba."))
        try:
            df = inv.leer_excel(contenido, hoja, fila_titulos)
        except Exception as e:
            st.error(f"❌ No se pudo leer esa hoja con esos datos. Probá con otra fila de títulos. Detalle: {e}")
            return
        if df.empty:
            st.warning("No hay datos debajo de esa fila de títulos. Revisá la hoja y la fila elegidas.")
            return

        st.markdown(f"**Vista de tu hoja** — {len(df)} fila(s) con datos. Los títulos que leí están en la primera línea:")
        st.dataframe(_vista_texto(df.head(6)), hide_index=True, width="stretch")

        # ---- Qué columna es cada dato (con sugerencia automática) ----
        firma = hashlib.md5(f"{archivo.name}|{len(contenido)}|{hoja}|{fila_titulos}".encode()).hexdigest()[:8]
        columnas = list(df.columns)
        opciones = [NINGUNA] + columnas
        sugerido = inv.sugerir_mapeo(columnas)
        st.markdown("**¿Qué columna es cada dato?** Ya intenté adivinarlo por los títulos; corregilo si hace falta.")
        mapeo = {}
        celdas = st.columns(3)
        for i, (campo, etiqueta) in enumerate(inv.CAMPOS):
            sug = sugerido.get(campo)
            elegido = celdas[i % 3].selectbox(
                etiqueta, opciones, index=opciones.index(sug) if sug in opciones else 0, key=f"inv_map_{campo}_{firma}")
            mapeo[campo] = None if elegido == NINGUNA else elegido
        st.caption("Para guardar la **ubicación** hace falta haber corrido el SQL de esta actualización en Supabase.")

        usadas = [c for c in mapeo.values() if c]
        if len(usadas) != len(set(usadas)):
            st.warning("⚠️ Elegiste la misma columna para dos datos distintos. Revisá la selección.")
        if not mapeo["nombre"]:
            st.error("Elegí la columna del **nombre** del repuesto para poder continuar.")
            return

        prefijo = st.text_input("Prefijo para los códigos automáticos", value="REP-", key="inv_prefijo",
                                help="Se usa solo para los repuestos que no traen código: REP-0001, REP-0002...")

        # ---- Control de calidad y vista previa ----
        resultado = inv.procesar_inventario(df, mapeo, [r.get("codigo_interno") for r in repuestos],
                                            prefijo=prefijo or "REP-", fila_encabezado=fila_titulos,
                                            nombres_existentes=[r.get("nombre") for r in repuestos])
        filas, omitidas, avisos = resultado["filas"], resultado["omitidas"], resultado["avisos"]
        automaticos = sum(1 for f in filas if f["codigo_auto"])

        st.markdown("---")
        m1, m2, m3 = st.columns(3)
        m1.metric("Se van a cargar", len(filas))
        m2.metric("No se cargan", len(omitidas))
        m3.metric("Códigos automáticos", automaticos)
        for aviso in avisos:
            st.warning(f"⚠️ {aviso}")

        if omitidas:
            with st.expander(f"Ver las {len(omitidas)} fila(s) que NO se van a cargar y por qué"):
                st.dataframe(pd.DataFrame(omitidas).rename(columns={"fila": "Fila en tu Excel", "nombre": "Nombre", "motivo": "Motivo"}),
                             hide_index=True, width="stretch")
                st.download_button("⬇️ Descargar esta lista (para corregirla en tu Excel)",
                                   data=inv.reporte_filas_con_problemas(omitidas), file_name="filas_con_problemas.xlsx",
                                   key="dl_omitidas", mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

        if not filas:
            st.info("No hay repuestos válidos para cargar con esta selección.")
            return

        dudosos = []
        for f in filas:
            for r, sim in K.parecidos(f["nombre"], repuestos, limite=1, umbral=0.75):
                dudosos.append({"Fila Excel": f["fila_excel"], "Nombre en tu Excel": f["nombre"],
                                "Ya existe": f"{r.get('codigo_interno') or ''} – {r.get('nombre')}", "Parecido": f"{sim:.0%}"})
        if dudosos:
            with st.expander(f"⚠️ {len(dudosos)} fila(s) se parecen a repuestos que ya existen: revisá que no sean duplicados"):
                st.dataframe(pd.DataFrame(dudosos), hide_index=True, width="stretch")

        st.markdown(f"**Vista previa — así se van a guardar los {len(filas)} repuesto(s):**")
        st.dataframe(pd.DataFrame([{
            "Fila Excel": f["fila_excel"], "Nombre": f["nombre"],
            "Código": f["codigo_interno"] + (" (auto)" if f["codigo_auto"] else ""),
            "Ubicación": f["ubicacion"] or "", "Stock": f["stock_actual"], "Mínimo": f["stock_minimo"],
            "Costo (Gs.)": f["costo_unitario"],
        } for f in filas]), hide_index=True, width="stretch")

        if st.button(f"✅ Confirmar: cargar {len(filas)} repuesto(s)", type="primary", key="inv_confirmar"):
            with st.spinner("Cargando el inventario..."):
                try:
                    cargados, fallidas = inv.insertar_repuestos_lote(filas, incluir_ubicacion=bool(mapeo["ubicacion"]))
                except RuntimeError as e:
                    st.error(f"❌ {e}")
                    return
                except Exception as e:
                    st.error(f"❌ No se pudo cargar el inventario: {e}")
                    return
            _refrescar_repuestos()
            st.session_state["inv_resultado"] = {"cargados": cargados, "fallidas": fallidas,
                                                 "automaticos": automaticos, "omitidas": len(omitidas)}
            st.session_state["inv_n"] += 1       # vacía el cargador de archivos
            st.rerun()


# ----------------------------------------------------------------
# Pantalla
# ----------------------------------------------------------------
FILTROS = ["Todos", "Bajo mínimo", "Sin stock", "Críticos", "Reservados", "Sin ubicación"]
COLOR_ESTADO = {"Sin stock": "red", "Todo reservado": "red", "Bajo mínimo": "orange", "Disponible": "green"}


def _usuario():
    u = st.session_state.get("usuario_actual") or {}
    return u.get("nombre") or u.get("email")


def _estado(r):
    return K.estado(r)


def _filtrar(repuestos, texto, filtro):
    lista = repuestos
    if texto:
        palabras = K._norm(texto).split()
        lista = [r for r in lista if all(p in K._norm(" ".join(str(r.get(c) or "") for c in
                                                                  ("nombre", "codigo_interno", "codigo_openorange", "ubicacion", "deposito")))
                                         for p in palabras)]
    if filtro == "Bajo mínimo":
        lista = [r for r in lista if _estado(r) != "Disponible"]
    elif filtro == "Sin stock":
        lista = [r for r in lista if K.disponible(r) <= 0]
    elif filtro == "Críticos":
        lista = [r for r in lista if r.get("critico")]
    elif filtro == "Reservados":
        lista = [r for r in lista if K.reservado(r) > 0]
    elif filtro == "Sin ubicación":
        lista = [r for r in lista if not (r.get("ubicacion") or "").strip()]
    orden = {"Sin stock": 0, "Todo reservado": 0, "Bajo mínimo": 1, "Disponible": 2}
    return sorted(lista, key=lambda r: (orden[_estado(r)], str(r.get("nombre") or "").casefold()))


def _aviso_duplicados(nombre, repuestos, key):
    """Muestra repuestos parecidos. Devuelve True si se puede seguir (no hay parecidos o el usuario confirmó)."""
    similares = [(r, s) for r, s in SD.parecidos(nombre, repuestos) if s >= 0.45]
    if not similares:
        return True
    texto = "\n".join(f"- **{ui.texto_md(r.get('codigo_interno') or '—')}** – {ui.texto_md(r.get('nombre'))} "
                      f"(disponible {K.disponible(r)})" for r, _ in similares)
    st.warning(f"¿Es el mismo que alguno de estos?\n\n{texto}")
    return st.checkbox("No, es otro repuesto distinto: crearlo igual", key=key)


@st.dialog("Nuevo repuesto")
def _dialogo_nuevo(repuestos):
    nombre = st.text_input("Nombre *", placeholder="Ej.: Rodamiento SKF 6204")
    seguir = _aviso_duplicados(nombre, repuestos, "rep_nuevo_distinto") if len(nombre.strip()) >= 3 else True
    c1, c2 = st.columns(2)
    codigo = c1.text_input("Código interno *", placeholder="Ej.: REP-0142")
    ubicacion = c2.text_input("Ubicación", placeholder="Ej.: Estante 1 – Casillero 27")
    c3, c4, c5 = st.columns(3)
    stock = c3.number_input("Stock inicial", min_value=0, step=1)
    minimo = c4.number_input("Stock mínimo", min_value=0, step=1)
    costo = c5.number_input("Costo unitario (Gs.)", min_value=0, step=1000)
    c6, c7, c8 = st.columns(3)
    deposito = c6.text_input("Depósito", placeholder="Ej.: Pañol principal")
    lead = c7.number_input("Demora de compra (días)", min_value=0, step=1, help="Cuánto tarda en llegar si se pide hoy.")
    critico = c8.toggle("Crítico", help="Si falta, para una máquina importante: avisa apenas no quede disponible.")
    if st.button("Guardar repuesto", type="primary", use_container_width=True, disabled=not seguir):
        if not nombre.strip() or not codigo.strip():
            st.error("El nombre y el código son obligatorios.")
            return
        if any(str(r.get("codigo_interno") or "").strip().casefold() == codigo.strip().casefold() for r in repuestos):
            st.error("Ese código ya existe en el inventario.")
            return
        fila = {"nombre": nombre.strip(), "codigo_interno": codigo.strip(), "stock_actual": int(stock),
                "stock_minimo": int(minimo), "costo_unitario": int(costo)}
        if ubicacion.strip():
            fila["ubicacion"] = ubicacion.strip()
        if SD.stock_disponible_en_base(repuestos):
            fila.update({"deposito": deposito.strip() or None, "lead_time_dias": int(lead) or None, "critico": bool(critico)})
        try:
            insert_repuesto(fila)
        except Exception as e:
            ui.error_amigable("No se pudo guardar el repuesto.", e)
            return
        _refrescar_repuestos()
        st.session_state["rep_mensaje"] = f"Repuesto «{nombre.strip()}» agregado."
        st.rerun()


def _datos(r, repuestos):
    rid = r["id"]
    nombre = st.text_input("Nombre", value=r.get("nombre") or "", key=f"rep_nom_{rid}")
    c1, c2 = st.columns(2)
    codigo = c1.text_input("Código interno", value=r.get("codigo_interno") or "", key=f"rep_cod_{rid}")
    ubicacion = c2.text_input("Ubicación", value=r.get("ubicacion") or "", key=f"rep_ubi_{rid}")
    c3, c4 = st.columns(2)
    minimo = c3.number_input("Stock mínimo", min_value=0, step=1, value=int(r.get("stock_minimo") or 0), key=f"rep_min_{rid}")
    costo = c4.number_input("Costo unitario (Gs.)", min_value=0, step=1000, value=int(r.get("costo_unitario") or 0), key=f"rep_cos_{rid}")
    nuevos = SD.stock_disponible_en_base(repuestos)
    if nuevos:
        c5, c6, c7 = st.columns(3)
        deposito = c5.text_input("Depósito", value=r.get("deposito") or "", key=f"rep_dep_{rid}")
        lead = c6.number_input("Demora de compra (días)", min_value=0, step=1, value=int(r.get("lead_time_dias") or 0),
                               key=f"rep_lead_{rid}")
        critico = c7.toggle("Crítico", value=bool(r.get("critico")), key=f"rep_crit_{rid}")
        consumo = K.consumo_por_repuesto(SD.movimientos(rid), ui.hoy()).get(rid, 0)
        sugerido = K.minimo_sugerido(consumo, K.DIAS_CONSUMO, r.get("lead_time_dias"))
        st.caption(f"Consumo del último año: **{consumo}** · mínimo sugerido: **{sugerido if sugerido else '—'}**"
                   + ("" if sugerido else " (hace falta la demora de compra y algún consumo)")
                   + ". Es solo una guía: el mínimo lo decidís vos.")
    if st.button("Guardar cambios", type="primary", key=f"rep_guardar_{rid}", use_container_width=True):
        if not nombre.strip() or not codigo.strip():
            st.error("El nombre y el código son obligatorios.")
            return
        if any(x["id"] != rid and str(x.get("codigo_interno") or "").strip().casefold() == codigo.strip().casefold() for x in repuestos):
            st.error("Ese código ya lo usa otro repuesto.")
            return
        cambios = [("nombre", nombre.strip()), ("codigo_interno", codigo.strip()), ("stock_minimo", int(minimo)),
                   ("costo_unitario", int(costo)), ("ubicacion", ubicacion.strip() or None)]
        if nuevos:
            cambios += [("deposito", deposito.strip() or None), ("lead_time_dias", int(lead) or None), ("critico", bool(critico))]
        patch = {c: v for c, v in cambios if v != (r.get(c) if not isinstance(v, str) or r.get(c) is None else str(r.get(c)).strip())}
        if not patch:
            st.info("No había cambios.")
            return
        try:
            update_repuesto(rid, patch)
        except Exception as e:
            ui.error_amigable("No se pudieron guardar los cambios.", e)
            return
        _refrescar_repuestos()
        st.session_state["rep_mensaje"] = "Repuesto actualizado."
        st.rerun()


def _etiqueta_ot(o):
    texto = str(o.get("descripcion") or "")
    return f"{o.get('codigo')} · {texto[:60]}" + ("…" if len(texto) > 60 else "")


def _movimiento(r):
    """Entrada, salida, devolución, reserva o liberación; y ajuste por conteo físico."""
    rid = r["id"]
    ots = st.session_state.get("ots", [])
    abiertas = [o for o in ots if o.get("estado") != "Completada"]
    tipo = st.segmented_control("Movimiento", K.TIPOS_MANUALES + ["Ajuste por conteo"], default="Entrada", key=f"mov_tipo_{rid}")
    if tipo == "Ajuste por conteo":
        contado = st.number_input("¿Cuántos contaste en el pañol?", min_value=0, step=1, value=K.fisico(r), key=f"mov_cont_{rid}")
        obs = st.text_input("Observación", placeholder="Ej.: inventario de fin de mes", key=f"mov_obs_aj_{rid}")
        st.caption(f"Hoy figuran {K.fisico(r)}: se registra la diferencia ({contado - K.fisico(r):+d}).")
        if st.button("Registrar ajuste", type="primary", key=f"mov_aj_btn_{rid}", disabled=contado == K.fisico(r)):
            try:
                SD.ajuste(rid, contado, _usuario(), obs)
            except SD.ErrorStock as e:
                st.error(str(e))
                return
            _refrescar_repuestos()
            st.session_state["rep_mensaje"] = f"Ajuste registrado: ahora hay {contado}."
            st.rerun()
        return
    if not tipo:
        return
    cantidad = st.number_input("Cantidad", min_value=1, step=1, key=f"mov_cant_{rid}")
    ot_id, destino, costo, moneda = None, None, None, "PYG"
    if tipo == "Entrada":
        c1, c2 = st.columns([2, 1])
        costo = c1.number_input("Costo unitario (opcional)", min_value=0.0, step=1000.0, key=f"mov_costo_{rid}",
                                help="En guaraníes actualiza el costo del repuesto.")
        moneda = c2.selectbox("Moneda", ["PYG", "USD"], key=f"mov_mon_{rid}")
    elif tipo == "Salida":
        lista = {o["id"]: o for o in abiertas}
        ot_id = st.selectbox("OT", list(lista), index=None, placeholder="Elegí la OT (así el costo va al equipo)",
                             format_func=lambda i: _etiqueta_ot(lista[i]), key=f"mov_ot_{rid}")
        if ot_id is None:
            destino = st.selectbox("…o un destino sin OT", K.DESTINOS_SIN_OT, index=None, key=f"mov_dest_{rid}")
    else:   # devolución, reserva, liberación
        lista = {o["id"]: o for o in (ots if tipo == "Devolución" else abiertas)}
        if tipo == "Devolución":
            usadas = {c.get("ot_id") for c in st.session_state.get("ot_repuestos", []) if c.get("repuesto_id") == rid}
            lista = {i: o for i, o in lista.items() if i in usadas}
        ot_id = st.selectbox("OT", list(lista), index=None, format_func=lambda i: _etiqueta_ot(lista[i]), key=f"mov_ot_{rid}",
                             placeholder="Elegí la OT")
    obs = st.text_input("Observación", key=f"mov_obs_{rid}")
    if st.button(f"Registrar {tipo.lower()}", type="primary", key=f"mov_btn_{rid}"):
        if tipo != "Entrada" and ot_id is None and not destino:
            st.error("Elegí la OT" + (" o un destino." if tipo == "Salida" else "."))
            return
        try:
            SD.movimiento(rid, tipo, cantidad, _usuario(), ot_id=ot_id, destino=destino, costo_unitario=costo or None,
                          moneda=moneda, observacion=obs)
        except SD.ErrorStock as e:
            st.error(str(e))
            return
        _refrescar_repuestos()
        st.session_state.ot_repuestos = SD.get_ot_repuestos()
        st.session_state["rep_mensaje"] = f"{tipo} de {cantidad} × {r.get('nombre')} registrada."
        st.rerun()


def _historial(r, repuestos):
    from database import arbol as A
    movs = SD.movimientos(r["id"])
    if not movs:
        st.caption("Sin movimientos todavía.")
        return
    arbol = A.Arbol(st.session_state.get("maquinas", []))
    filas = K.filas_movimientos(movs, repuestos, st.session_state.get("ots", []), arbol)
    st.dataframe(pd.DataFrame([{k: f[k] for k in ("Fecha", "Tipo", "Cantidad", "Stock después", "OT", "Equipo", "Destino", "Usuario",
                                                   "Observación")} for f in filas]),
                 hide_index=True, use_container_width=True, height=min(38 + 35 * len(filas), 400))
    st.download_button("Descargar Excel", data=K.excel_movimientos(filas, _usuario() or ""), key=f"rep_xls_{r['id']}",
                       file_name=f"Vitopel_Mantenimiento_Movimientos_{r.get('codigo_interno') or r['id']}.xlsx",
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


def _donde_se_usa(r):
    from database import arbol as A
    arbol = A.Arbol(st.session_state.get("maquinas", []))
    filas = [a for a in SD.activo_repuestos() if a.get("repuesto_id") == r["id"] and a.get("activo_id") in arbol.nodos]
    if not filas:
        st.caption("Todavía no está asignado a ningún equipo del árbol (se asigna desde la ficha del equipo en «Árbol de activos» "
                   "o con la carga masiva).")
        return
    st.dataframe(pd.DataFrame([{"Equipo": arbol.etiqueta(a["activo_id"]), "Instalados": a.get("cantidad_instalada"),
                                "Notas": a.get("notas") or ""} for a in filas]), hide_index=True, use_container_width=True)


def _qr(r):
    from views.maquinas import generar_qr_png, _url_base
    base = _url_base()
    if not base:
        st.caption("Falta la dirección de la app (APP_BASE_URL) para armar el QR.")
        return
    png = generar_qr_png(f"{base}/?repuesto={r['id']}")
    st.image(png, width=160)
    st.download_button("Descargar QR", data=png, file_name=f"QR_{r.get('codigo_interno') or r['id']}.png", mime="image/png",
                       key=f"rep_qr_{r['id']}")
    st.caption("Al escanearlo (con sesión iniciada) abre este repuesto. Para imprimir varias etiquetas usá «Etiquetas QR» abajo.")


def _ficha(r, repuestos, admin):
    st.markdown(f"**{ui.texto_md(r.get('nombre'))}**")
    st.markdown(f":{COLOR_ESTADO[_estado(r)]}-badge[{_estado(r)}]" + (" :red-badge[Crítico]" if r.get("critico") else "")
                + f" :gray-badge[{ui.texto_md(r.get('codigo_interno') or '—')}]")
    k1, k2, k3 = st.columns(3)
    k1.metric("Físico", K.fisico(r))
    k2.metric("Reservado", K.reservado(r))
    k3.metric("Disponible", K.disponible(r))
    st.caption(f"Ubicación: **{ui.texto_md(r.get('ubicacion') or 'sin ubicación')}**"
               + (f" · {ui.texto_md(r['deposito'])}" if r.get("deposito") else ""))
    if admin and K.bajo_minimo(r):
        if st.button("Pedir compra", key=f"rep_sc_{r['id']}", icon=":material/shopping_cart:"):
            _dialogo_compra(r)
    if admin:
        pestanas = st.tabs(["Movimiento", "Historial", "Dónde se usa", "Datos", "QR"])
        with pestanas[0]:
            if SD.stock_disponible_en_base(repuestos):
                _movimiento(r)
            else:
                st.warning("Falta aplicar sql/09_stock.sql en Supabase para registrar movimientos.")
        with pestanas[1]:
            _historial(r, repuestos)
        with pestanas[2]:
            _donde_se_usa(r)
        with pestanas[3]:
            _datos(r, repuestos)
        with pestanas[4]:
            _qr(r)
    else:
        _donde_se_usa(r)


@st.dialog("Pedir compra")
def _dialogo_compra(r):
    consumo = K.consumo_por_repuesto(SD.movimientos(r["id"]), ui.hoy()).get(r["id"], 0)
    sugerido = K.minimo_sugerido(consumo, K.DIAS_CONSUMO, r.get("lead_time_dias"))
    st.markdown(f"**{ui.texto_md(r.get('nombre'))}** · disponible {K.disponible(r)} · mínimo {r.get('stock_minimo') or 0}")
    cantidad = st.number_input("Cantidad a pedir", min_value=1, step=1, value=K.cantidad_a_pedir(r, sugerido))
    motivo = st.text_input("Justificación", value=f"Reposición de stock (disponible {K.disponible(r)}, mínimo {r.get('stock_minimo') or 0}).")
    if st.button("Crear solicitud de compra", type="primary", use_container_width=True):
        try:
            SD.crear_solicitud_compra(r, cantidad, _usuario(), motivo)
        except Exception as e:
            ui.error_amigable("No se pudo crear la solicitud.", e)
            return
        st.session_state["rep_mensaje"] = "Solicitud de compra creada (Almacén y compras → Solicitudes de compra)."
        st.rerun()


def _alertas(repuestos):
    from database import arbol as A
    bajos = [r for r in repuestos if K.bajo_minimo(r)]
    criticos = K.criticos_sugeridos(repuestos, SD.activo_repuestos(), A.Arbol(st.session_state.get("maquinas", [])))
    if not bajos and not criticos:
        return
    with st.expander(f"Alertas: {len(bajos)} bajo mínimo · {len(criticos)} críticos sugeridos", icon=":material/warning:"):
        if bajos:
            st.markdown("**Bajo mínimo (según lo disponible)** — elegí uno en la lista para pedir compra.")
            st.dataframe(pd.DataFrame([{"Código": r.get("codigo_interno"), "Repuesto": r.get("nombre"), "Disponible": K.disponible(r),
                                        "Mínimo": r.get("stock_minimo") or 0, "A pedir": K.cantidad_a_pedir(r)}
                                       for r in sorted(bajos, key=K.disponible)]), hide_index=True, use_container_width=True)
        if criticos:
            arbol = A.Arbol(st.session_state.get("maquinas", []))
            st.markdown("**Críticos sugeridos**: están instalados en equipos de criticidad A y no hay ninguno disponible.")
            st.dataframe(pd.DataFrame([{"Código": r.get("codigo_interno"), "Repuesto": r.get("nombre"),
                                        "Instalado en": ", ".join(arbol.etiqueta(n) for n in nodos[:3])}
                                       for r, nodos in criticos]), hide_index=True, use_container_width=True)


def _etiquetas(repuestos):
    with st.expander("Etiquetas QR para imprimir", icon=":material/qr_code_2:"):
        from views.maquinas import _url_base
        if not _url_base():
            st.caption("Falta la dirección de la app (APP_BASE_URL) para armar los QR.")
            return
        mapa = {r["id"]: r for r in repuestos}
        elegidos = st.multiselect("Repuestos", list(mapa), key="rep_etq_sel", placeholder="Elegí los repuestos (o filtrá por ubicación abajo)",
                                  format_func=lambda i: f"{mapa[i].get('codigo_interno') or ''} {mapa[i].get('nombre')}".strip())
        ubic = st.text_input("…o todos los de una ubicación", key="rep_etq_ubi", placeholder="Ej.: Estante 1")
        if ubic.strip():
            elegidos = list(dict.fromkeys(elegidos + [r["id"] for r in repuestos
                                                      if K._norm(ubic) in K._norm(r.get("ubicacion"))]))
        st.caption(f"{len(elegidos)} etiqueta(s), 24 por hoja A4.")
        if elegidos and st.button("Armar PDF de etiquetas", key="rep_etq_btn"):
            st.session_state["rep_etq_pdf"] = pdf_etiquetas([mapa[i] for i in elegidos], _url_base())
        if st.session_state.get("rep_etq_pdf"):
            st.download_button("Descargar PDF", data=st.session_state["rep_etq_pdf"], file_name="Etiquetas_repuestos.pdf",
                               mime="application/pdf", key="rep_etq_dl")


def pdf_etiquetas(repuestos, base_url):
    """A4 con 3 × 8 etiquetas: QR, código, nombre y ubicación."""
    import io
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas
    from views.maquinas import generar_qr_png

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    ancho, alto = A4
    cols, filas, margen = 3, 8, 8 * mm
    w, h = (ancho - 2 * margen) / cols, (alto - 2 * margen) / filas
    for i, r in enumerate(repuestos):
        if i and i % (cols * filas) == 0:
            c.showPage()
        pos = i % (cols * filas)
        x, y = margen + (pos % cols) * w, alto - margen - (pos // cols + 1) * h
        c.rect(x + 1, y + 1, w - 2, h - 2, stroke=1, fill=0)
        qr = ImageReader(io.BytesIO(generar_qr_png(f"{base_url}/?repuesto={r['id']}")))
        lado = h - 6 * mm
        c.drawImage(qr, x + 3 * mm, y + 3 * mm, lado, lado)
        tx = x + lado + 5 * mm
        c.setFont("Helvetica-Bold", 9)
        c.drawString(tx, y + h - 8 * mm, str(r.get("codigo_interno") or "")[:22])
        c.setFont("Helvetica", 7)
        nombre = str(r.get("nombre") or "")
        for j in range(3):
            c.drawString(tx, y + h - (12 + 3.5 * j) * mm, nombre[j * 26:(j + 1) * 26])
        c.setFont("Helvetica-Oblique", 7)
        c.drawString(tx, y + 4 * mm, str(r.get("ubicacion") or "")[:28])
    c.save()
    return buf.getvalue()


def _tarjetas(lista):
    """Vista de consulta (celular): disponible y ubicación."""
    for r in lista[:40]:
        with st.container(border=True):
            c1, c2 = st.columns([3, 2], vertical_alignment="center")
            c1.markdown(f"**{ui.texto_md(r.get('nombre'))}**  \n:gray[{ui.texto_md(r.get('codigo_interno') or '—')}]")
            c2.markdown(f":{COLOR_ESTADO[_estado(r)]}-badge[{_estado(r)}]")
            c3, c4 = st.columns(2)
            c3.markdown(f":gray[Disponible]  \n**{K.disponible(r)}**"
                        + (f" · {K.reservado(r)} reservado(s)" if K.reservado(r) else "") + f" · mín. {r.get('stock_minimo') or 0}")
            c4.markdown(f":gray[Ubicación]  \n**{ui.texto_md(r.get('ubicacion') or 'Sin ubicación')}**")
    if len(lista) > 40:
        st.caption(f"Se muestran 40 de {len(lista)}. Afiná la búsqueda.")


def render_repuestos(modo_consulta=False):
    repuestos = st.session_state.get("repuestos", [])
    admin = not modo_consulta          # la pantalla completa es solo del coordinador (el técnico usa la consulta)
    if modo_consulta:
        ui.encabezado("Repuestos", "Consultá disponible y ubicación por código o nombre.")
    else:
        cab, acc = st.columns([4, 1.2], vertical_alignment="bottom")
        with cab:
            ui.encabezado("Repuestos", "Stock físico, reservado y disponible. Todo cambio de stock queda como movimiento.")
        if acc.button("+ Nuevo repuesto", type="primary", use_container_width=True):
            _dialogo_nuevo(repuestos)

    mensaje = st.session_state.pop("rep_mensaje", None)
    if mensaje:
        st.toast(mensaje, icon=":material/check_circle:")
    if not modo_consulta:
        _render_resultado_anterior()
        if repuestos and not SD.stock_disponible_en_base(repuestos):
            st.warning("Falta aplicar **sql/09_stock.sql** en Supabase: hasta entonces no hay movimientos ni reservas.")

    # QR de un repuesto: abre su ficha
    desde_qr = st.session_state.pop("qr_repuesto_id", None)
    if desde_qr is not None:
        st.session_state["rep_sel_id"] = desde_qr

    if not repuestos:
        ui.estado_vacio("Todavía no hay repuestos cargados.",
                        None if modo_consulta else "Agregá uno con «+ Nuevo repuesto» o importá tu planilla desde Excel (abajo).")
    else:
        sel_qr = next((r for r in repuestos if r["id"] == st.session_state.get("rep_sel_id")), None)
        if modo_consulta and sel_qr:
            if st.button("← Buscar otro", type="tertiary"):
                st.session_state.pop("rep_sel_id", None)
                st.rerun()
            with st.container(border=True):
                _ficha(sel_qr, repuestos, False)
            return
        if not modo_consulta:
            _alertas(repuestos)
        texto = st.text_input("Buscar", placeholder="Código, nombre o ubicación", key="rep_buscar", label_visibility="collapsed")
        bajos = len([r for r in repuestos if _estado(r) != "Disponible"])
        filtro = st.pills("Filtro", FILTROS, default="Todos", key="rep_filtro", label_visibility="collapsed",
                          format_func=lambda f: f"Bajo mínimo ({bajos})" if f == "Bajo mínimo" else f) or "Todos"
        lista = _filtrar(repuestos, texto, filtro)
        if not lista:
            ui.estado_vacio("Ningún repuesto coincide con la búsqueda.")
        elif modo_consulta:
            st.caption(f"{len(lista)} resultado(s)")
            _tarjetas(lista)
        else:
            izq, der = st.columns([3, 2], gap="medium")
            with izq:
                df = pd.DataFrame([{
                    "id": r["id"], "Código": r.get("codigo_interno") or "—", "Repuesto": r.get("nombre"),
                    "Físico": K.fisico(r), "Reservado": K.reservado(r), "Disponible": K.disponible(r),
                    "Mínimo": r.get("stock_minimo") or 0, "Ubicación": r.get("ubicacion") or "—",
                    "Costo unit.": ui.formato_gs(r.get("costo_unitario")), "Estado": _estado(r),
                } for r in lista])
                evento = st.dataframe(df, hide_index=True, use_container_width=True, on_select="rerun", selection_mode="single-row",
                                      key="rep_tabla", column_order=[c for c in df.columns if c != "id"],
                                      height=min(38 + 35 * len(df), 600))
                st.caption(f"{len(lista)} de {len(repuestos)} repuestos.")
                filas = evento.selection.rows if evento and evento.selection else []
                if filas and filas[0] < len(df):
                    valor = df.iloc[filas[0]]["id"]
                    st.session_state["rep_sel_id"] = valor.item() if hasattr(valor, "item") else valor
            with der:
                elegido = next((r for r in repuestos if r["id"] == st.session_state.get("rep_sel_id")), None)
                with st.container(border=True):
                    if elegido:
                        _ficha(elegido, repuestos, admin)
                    else:
                        st.caption("Elegí un repuesto de la lista: movimientos, historial, dónde se usa, datos y QR.")

    if not modo_consulta:
        st.divider()
        _etiquetas(repuestos)
        _render_importador(repuestos)
