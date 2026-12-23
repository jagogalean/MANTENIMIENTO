"""
Vista de campo para técnicos (celular): pantalla simple con botones grandes, sin menú lateral.

Reutiliza lo que ya existe: OTs y cierre (database/ots_servicio.py, views/cierre_falla.py), salidas de stock
(rpc_movimiento_stock vía database/stock_db.py), pasos con código de respuesta (database/arbol_db.py),
paradas (database/paradas_db.py y «Diferir a parada») y la búsqueda de fallas similares.
No importa pandas, plotly, reportlab ni openpyxl: abre rápido en el celular.

Pantallas: inicio · ots · ot (trabajar) · cerrar · activo (ficha) · repuesto · stock · nueva · parada.
"""
import base64
from datetime import datetime, timedelta

import streamlit as st

from database import campo as C
from database import ot_etapas as E
from database import ots_servicio as S
from views import ui

CSS = """
<style>
[data-testid="stSidebar"], [data-testid="stSidebarCollapsedControl"], [data-testid="stSidebarCollapseButton"],
[data-testid="stSidebarNav"] {display: none !important;}
.block-container {max-width: 680px; padding-top: 1.2rem; padding-bottom: 4rem;}
.st-key-campo button {min-height: 54px;}
.st-key-campo button p {font-size: 1.05rem;}
.st-key-campo_menu button {min-height: 74px; justify-content: flex-start; padding-left: 1.1rem;}
.st-key-campo_menu button p {font-size: 1.3rem; font-weight: 600;}
.st-key-campo_volver button {min-height: 44px;}
.campo-hola {text-align: center; color: #5B6773; margin: 0 0 .6rem 0;}
.campo-logo {text-align: center; font: 800 2rem sans-serif; color: #1F3A5F; letter-spacing: .15em;}
</style>
"""


# ------------------------------------------------------------------
# Estado y navegación
# ------------------------------------------------------------------
def _ir(pantalla, **ids):
    st.session_state["campo_pantalla"] = pantalla
    for k, v in ids.items():
        st.session_state[f"campo_{k}"] = v
    st.rerun()


def _flash(msg, tipo="success"):
    st.session_state["campo_mensaje"] = (tipo, msg)


def _nombre(usuario):
    return (usuario or {}).get("nombre") or (usuario or {}).get("email") or "Técnico"


def _ses(clave):
    return st.session_state.get(clave) or []


def _planes_por_id():
    return {p["id"]: p for p in _ses("planes")}


def _ot(oid):
    return next((o for o in _ses("ots") if o.get("id") == oid), None)


def _maquina_nombre(mid):
    from database import arbol as A
    arbol = A.Arbol(_ses("maquinas"))
    return arbol.ruta(mid) if mid in arbol.nodos else "Sin equipo"


def _desde_qr():
    """?activo=001A01 · ?ot=OT-2026-0005 · ?repuesto=12 (etiquetas QR, con sesión)."""
    for clave in ("activo", "ot", "repuesto"):
        valor = st.query_params.get(clave)
        if not valor:
            continue
        try:
            del st.query_params[clave]
        except Exception:
            pass
        if clave == "activo":
            r = C._activo_por(valor, _ses("maquinas")) or {"tipo": "nada"}
        elif clave == "repuesto":
            r = next(({"tipo": "repuesto", "id": x["id"]} for x in _ses("repuestos") if str(x["id"]) == str(valor)), None) \
                or C.interpretar_codigo(valor, [], [], _ses("repuestos"))
        else:
            r = C.interpretar_codigo(valor, _ses("ots"), [], [])
        _abrir(r)


def _abrir(r):
    if r.get("tipo") == "ot":
        _ir("ot", ot_id=r["id"])
    elif r.get("tipo") == "activo":
        _ir("activo", activo_id=r["id"])
    elif r.get("tipo") == "repuesto":
        _ir("repuesto", rep_id=r["id"])
    elif r.get("tipo") == "lista":
        st.session_state["campo_busqueda"] = r
        _ir("buscar")
    else:
        _flash("No encontré nada con ese código.", "warning")
        _ir("inicio")


# ------------------------------------------------------------------
# Entrada
# ------------------------------------------------------------------
def render_campo(usuario, roles, salir=None, logo_base64=None):
    """usuario: el de la sesión; roles: todos sus roles; salir: función para cerrar sesión."""
    st.markdown(CSS, unsafe_allow_html=True)
    st.session_state.setdefault("campo_pantalla", "inicio")
    _desde_qr()
    with st.container(key="campo"):
        pantalla = st.session_state["campo_pantalla"]
        if pantalla != "inicio":
            with st.container(key="campo_volver"):
                if st.button("← Inicio", key="campo_inicio", use_container_width=True):
                    _ir("inicio")
        if msg := st.session_state.pop("campo_mensaje", None):
            getattr(st, msg[0])(msg[1])
        trabaja = C.puede_trabajar(roles)
        if pantalla == "ots":
            _pantalla_ots(usuario, roles)
        elif pantalla == "ot":
            _pantalla_ot(usuario, roles)
        elif pantalla == "cerrar" and trabaja:
            _pantalla_cerrar(usuario)
        elif pantalla == "activo":
            _pantalla_activo(usuario, roles)
        elif pantalla == "repuesto":
            _pantalla_repuesto(usuario, roles)
        elif pantalla == "stock":
            _pantalla_stock()
        elif pantalla == "nueva" and trabaja:
            _pantalla_nueva(usuario)
        elif pantalla == "parada" and trabaja:
            _pantalla_parada(usuario)
        elif pantalla == "buscar":
            _pantalla_buscar()
        else:
            _pantalla_inicio(usuario, roles, salir, logo_base64)


# ------------------------------------------------------------------
# Inicio
# ------------------------------------------------------------------
def _parada_en_curso():
    try:
        from database import paradas_db as D
        return next((p for p in D.paradas() if p.get("estado") == "En curso"), None)
    except Exception:
        return None


def _pantalla_inicio(usuario, roles, salir, logo_base64):
    if logo_base64:
        try:
            _, c, _ = st.columns([1, 2, 1])
            c.image(base64.b64decode(logo_base64), use_container_width=True)
        except Exception:
            st.markdown("<div class='campo-logo'>VITOPEL</div>", unsafe_allow_html=True)
    else:
        st.markdown("<div class='campo-logo'>VITOPEL</div>", unsafe_allow_html=True)
    rol = C.NOMBRE_ROL.get(C.rol_principal(roles), "")
    st.markdown(f"<p class='campo-hola'>Hola, {ui.esc(_nombre(usuario).split(' ')[0])} · {rol}</p>", unsafe_allow_html=True)

    with st.form("campo_codigo", clear_on_submit=True, border=False):
        c1, c2 = st.columns([3, 1], vertical_alignment="bottom")
        texto = c1.text_input("🔍 Código / QR", placeholder="001A01 · OT-2026-0012 · código de repuesto",
                              key="campo_codigo_txt")
        abrir = c2.form_submit_button("Abrir", use_container_width=True, type="primary")
    if abrir and texto.strip():
        _abrir(C.interpretar_codigo(texto, _ses("ots"), _ses("maquinas"), _ses("repuestos")))

    hoy = ui.hoy()
    n, atrasadas = C.contador_ots(_ses("ots"), _planes_por_id(), hoy, usuario.get("tecnico_id"), _nombre(usuario),
                                  admin="admin" in roles)
    contexto = {"parada_en_curso": C.puede_trabajar(roles) and _parada_en_curso() is not None,
                "tiene_mas": C.tiene_mas(roles)}
    with st.container(key="campo_menu"):
        for b in C.botones_para(roles, contexto):
            texto_b = f"{b['icono']}  {b['texto']}"
            if b["clave"] == "mas" and "admin" in roles:
                texto_b = "🖥️  Vista completa"
            if b["clave"] == "ots" and C.puede_trabajar(roles):
                texto_b += f"   ({n})" + (f"  ⚠ {atrasadas}" if atrasadas else "")
            if st.button(texto_b, key=f"campo_btn_{b['clave']}", use_container_width=True):
                if b["destino"] == "mas":
                    st.session_state["vista_campo"] = False
                    st.rerun()
                _ir(b["destino"])
    st.write("")
    if salir and st.button("Cerrar sesión", key="campo_salir", type="tertiary", icon=":material/logout:"):
        salir()


def _pantalla_buscar():
    r = st.session_state.get("campo_busqueda") or {}
    st.subheader("¿Cuál de estos?")
    for i, op in enumerate(r.get("opciones", [])):
        icono = "🏭" if op["tipo"] == "activo" else "📦"
        if st.button(f"{icono}  {op.get('texto')}", key=f"campo_bus_{i}", use_container_width=True):
            _abrir(op)
    if r.get("total", 0) > len(r.get("opciones", [])):
        st.caption(f"Hay {r['total']} resultados: escribí algo más preciso.")


# ------------------------------------------------------------------
# OTs
# ------------------------------------------------------------------
def _badges(ot, atraso, mia):
    partes = []
    if ot.get("maquina_parada"):
        partes.append(":red-badge[Máquina parada]")
    if atraso:
        partes.append(f":orange-badge[{atraso} día(s) de atraso]")
    if ot.get("prioridad") == "Alta":
        partes.append(":red-badge[Alta]")
    if mia:
        partes.append(":blue-badge[Mía]")
    return " ".join(partes)


def _tarjeta_ot(ot, atraso, mia, key):
    with st.container(border=True):
        st.markdown(f"**{ui.texto_md(ot.get('codigo'))}** · {ot.get('tipo_mantenimiento') or ''} · "
                    f"{S.NOMBRE_ESTADO.get(ot.get('estado'), ot.get('estado'))}  \n{_badges(ot, atraso, mia)}")
        st.markdown(f"**{ui.texto_md(_maquina_nombre(ot.get('maquina_id')))}**  \n"
                    f"{ui.texto_md(S.descripcion_sin_marca(ot)[:140])}")
        if st.button("Abrir", key=key, use_container_width=True):
            _ir("ot", ot_id=ot["id"])


def _pantalla_ots(usuario, roles):
    hoy = ui.hoy()
    planes = _planes_por_id()
    admin = "admin" in roles
    solo_consulta = not C.puede_trabajar(roles)
    st.subheader("OTs")
    todas = solo_consulta or st.toggle("Todas las de la planta (solo para ver)", key="campo_ots_todas")
    filtro = st.segmented_control("Filtro", C.FILTROS, default="Todas", key="campo_ots_filtro",
                                  label_visibility="collapsed") or "Todas"
    tec, nombre = usuario.get("tecnico_id"), _nombre(usuario)
    base = [o for o in _ses("ots") if E.esta_abierta(o)] if todas else C.mis_ots(_ses("ots"), tec, nombre, admin)
    lista = C.ordenar_ots(C.filtrar_ots(base, filtro, planes, hoy), planes, hoy, tec, nombre)
    if not lista:
        st.info("No hay OTs abiertas con ese filtro." if base else
                ("No tenés OTs abiertas." if not todas else "No hay OTs abiertas en la planta."))
        return
    st.caption(f"{len(lista)} OT(s)")
    for o in lista[:60]:
        _tarjeta_ot(o, C.atraso_dias(o, planes, hoy), C.es_mia(o, tec, nombre), f"campo_ot_{o['id']}")
    if len(lista) > 60:
        st.caption("Se muestran 60. Usá los filtros.")


# ------------------------------------------------------------------
# Trabajar una OT
# ------------------------------------------------------------------
def _puede_trabajar_ot(ot, usuario, roles):
    if not C.puede_trabajar(roles) or not E.esta_abierta(ot):
        return False
    if "admin" in roles:
        return True
    return C.es_mia(ot, usuario.get("tecnico_id"), _nombre(usuario))


def _pantalla_ot(usuario, roles):
    ot = _ot(st.session_state.get("campo_ot_id"))
    if not ot:
        st.warning("No encontré la OT. Puede que se haya actualizado: volvé al inicio.")
        return
    oid = ot["id"]
    ahora = ui.ahora()
    st.markdown(f"### {ui.texto_md(ot.get('codigo'))}")
    st.markdown(f"{ot.get('tipo_mantenimiento') or ''} · {ui.etiqueta_estado(S.NOMBRE_ESTADO.get(ot.get('estado'), ot.get('estado')))}"
                f" · Prioridad {ot.get('prioridad') or 'Media'}  \n{_badges(ot, C.atraso_dias(ot, _planes_por_id(), ui.hoy()), False)}")
    st.markdown(f"**{ui.texto_md(_maquina_nombre(ot.get('maquina_id')))}**")
    st.markdown(ui.texto_md(S.descripcion_sin_marca(ot)) or "_(sin descripción)_")
    if ot.get("tecnico_id"):
        tec = next((t for t in _ses("tecnicos") if t.get("id") == ot.get("tecnico_id")), {})
        st.caption(f"Asignada a {tec.get('nombre') or 'otro técnico'}")
    if not E.esta_abierta(ot):
        st.success(f"Cerrada el {ui.fecha_corta(ot.get('fecha_fin'))}.")
        if ot.get("trabajo_realizado"):
            st.markdown(f"**Solución:** {ui.texto_md(ot['trabajo_realizado'])}")
        return
    puede = _puede_trabajar_ot(ot, usuario, roles)
    if not puede:
        if C.puede_trabajar(roles) and not ot.get("tecnico_id") and usuario.get("tecnico_id"):
            if st.button("Tomar esta OT", type="primary", use_container_width=True, key=f"campo_tomar_{oid}"):
                from database.conection import tomar_ot_backlog_seguro
                try:
                    tomar_ot_backlog_seguro(oid, usuario["tecnico_id"])
                except ValueError:
                    st.error("Otro técnico la tomó recién.")
                    return
                S.refrescar_ots()
                _flash("La OT es tuya.")
                st.rerun()
        else:
            st.caption("Solo lectura.")
        return
    if S.falta_permiso(ot):
        st.error("Falta el permiso de trabajo. No iniciar hasta que el coordinador lo emita.", icon=":material/block:")

    _bloque_parada(ot, usuario, ahora)
    _bloque_trabajo(ot, usuario, ahora)
    if ot.get("tipo_mantenimiento") == "Preventivo" and ot.get("plan_id"):
        _bloque_pasos(ot, usuario)
    _bloque_repuestos(ot, usuario)
    _bloque_fotos(ot, usuario)
    st.write("")
    if st.button("✅ Terminar y cerrar la OT", type="primary", use_container_width=True, key=f"campo_cerrar_{oid}",
                 disabled=S.falta_permiso(ot)):
        _ir("cerrar", ot_id=oid)
    if ot.get("tipo_mantenimiento") != "Preventivo" and E.etapa_de(ot) != "diferida":
        if st.button("Diferir a parada", key=f"campo_diferir_{oid}", use_container_width=True, icon=":material/event_busy:"):
            from views.paradas import dialogo_diferir
            dialogo_diferir("ot", oid, S.descripcion_sin_marca(ot), ot.get("maquina_id"), usuario)


def _momento(key, valor, etiqueta="Día"):
    """Día y hora (para paradas que empezaron otro día). Devuelve datetime."""
    c1, c2 = st.columns(2)
    dia = c1.date_input(etiqueta, value=valor.date(), max_value=ui.hoy(), format="DD/MM/YYYY", key=f"{key}_d")
    hora = c2.time_input("Hora", value=valor.time().replace(second=0, microsecond=0), key=f"{key}_h", step=300)
    return datetime.combine(dia, hora)


def _guardar_horario(ot, inicio, fin, usuario):
    ok, msg = S.cargar_horario_parada(ot, inicio, fin, usuario)
    if not ok:
        st.error(msg)
        return
    _flash(msg)
    st.rerun()


def _form_desde_hasta(ot, usuario, ahora, key, inicio=None):
    """Parada que no se pudo cargar en el momento: desde (día y hora) – hasta (día y hora)."""
    inicio = inicio or (ahora - timedelta(hours=1))
    st.markdown("**Desde**")
    desde = _momento(f"{key}_ini", inicio, "Día de inicio")
    sigue = st.checkbox("Sigue parada", key=f"{key}_sigue")
    hasta = None
    if not sigue:
        st.markdown("**Hasta**")
        hasta = _momento(f"{key}_fin", ahora, "Día de fin")
        if hasta > desde:
            st.caption(f"{(hasta - desde).total_seconds() / 3600:.1f} h de parada")
    if st.button("Guardar", key=f"{key}_ok", type="primary", use_container_width=True):
        _guardar_horario(ot, desde, hasta, usuario)


def _bloque_parada(ot, usuario, ahora):
    oid = ot["id"]
    with st.container(border=True):
        if E.es_parada(ot):
            inicio = E._dt(ot.get("fecha_inicio_parada") or ot.get("fecha_inicio"))
            horas = E.horas_parada_corriendo(ot, ahora)
            st.markdown(f"🔴 **Máquina parada** desde las {inicio:%H:%M} del {inicio:%d/%m} · {horas:.1f} h")
            c1, c2 = st.columns(2)
            if c1.button("Volvió a andar: ahora", key=f"campo_pfin_{oid}", use_container_width=True, type="primary"):
                S.cambiar_parada(ot, False, usuario)
                _flash("Parada cerrada.")
                st.rerun()
            with c2.popover("Otro horario", use_container_width=True):
                _form_desde_hasta(ot, usuario, ahora, f"campo_pfin_{oid}", inicio=inicio)
        else:
            previas = float(ot.get("horas_paro") or 0)
            st.markdown("**¿La máquina está parada?**" + (f"  \n:gray[Estuvo parada {previas:.1f} h]" if previas else ""))
            c1, c2 = st.columns(2)
            if c1.button("Sí, desde ahora", key=f"campo_pini_{oid}", use_container_width=True):
                S.cambiar_parada(ot, True, usuario)
                st.rerun()
            with c2.popover("Ya paró: cargar horario" if not previas else "Corregir horario",
                            use_container_width=True):
                ini = E._dt(ot.get("fecha_inicio_parada")) if previas else None
                _form_desde_hasta(ot, usuario, ahora, f"campo_pini_{oid}", inicio=ini)


def _bloque_trabajo(ot, usuario, ahora):
    from database import campo_db as CD
    oid = ot["id"]
    nombre = _nombre(usuario)
    tramos = CD.tramos(oid)
    abierto = C.tramo_abierto(tramos, nombre)
    horas = C.horas_tramos(tramos, ahora) if tramos else float(ot.get("horas_trabajadas") or 0)
    with st.container(border=True):
        st.markdown(f"**Trabajo** · {horas:.2f} h registradas" + (" · ⏱️ corriendo" if abierto else ""))
        if abierto:
            c1, c2 = st.columns(2)
            if c1.button("⏸ Pausar", key=f"campo_pausa_{oid}", use_container_width=True):
                _tiempo(ot, "pausar", usuario)
            if c2.button("✅ Terminar", key=f"campo_fin_{oid}", use_container_width=True, type="primary"):
                _tiempo(ot, "terminar", usuario, siguiente="cerrar")
        elif st.button("▶ Iniciar el trabajo", key=f"campo_ini_{oid}", use_container_width=True, type="primary",
                       disabled=S.falta_permiso(ot)):
            _tiempo(ot, "iniciar", usuario)


def _tiempo(ot, accion, usuario, siguiente=None):
    from database import campo_db as CD
    try:
        CD.tiempo(ot["id"], accion, _nombre(usuario), usuario.get("tecnico_id"))
    except CD.ErrorCampo as e:
        st.error(str(e))
        return
    if accion == "iniciar" and E.etapa_de(ot) != "en_reparacion":
        ok, msg = S.mover_etapa(ot, "en_reparacion", usuario)
        if not ok:
            st.error(msg)
            return
    S.refrescar_ots()
    if siguiente:
        _ir(siguiente, ot_id=ot["id"])
    st.rerun()


def _bloque_pasos(ot, usuario):
    from database import arbol as A
    from database import arbol_db as D
    oid = ot["id"]
    acts = sorted([a for a in _ses("plan_actividades") if a.get("plan_id") == ot.get("plan_id")], key=lambda a: str(a.get("id")))
    if not acts:
        return
    try:
        pasos = {p.get("actividad_id"): p for p in D.pasos_de_ot(oid)}
        codigos = D.codigos_respuesta()
    except Exception:
        st.caption("Los pasos con código de respuesta necesitan sql/08_arbol_activos.sql.")
        return
    textos = dict(codigos)
    hechos = sum(1 for a in acts if (pasos.get(a.get("id")) or {}).get("codigo_respuesta") is not None)
    with st.container(border=True):
        st.markdown(f"**Pasos** · {hechos} de {len(acts)}")
        for i, a in enumerate(acts, start=1):
            paso = pasos.get(a.get("id")) or {}
            activo_id = a.get("activo_id") or ot.get("maquina_id")
            st.markdown(f"**{i}. {ui.texto_md(a.get('actividad'))}**")
            key = f"campo_paso_{oid}_{a.get('id')}"
            st.segmented_control("Código", [c for c, _ in codigos], default=paso.get("codigo_respuesta"), key=key,
                                 label_visibility="collapsed", format_func=lambda c: f"{'+' if c > 0 else ''}{c}",
                                 on_change=_guardar_paso, args=(ot, a, key, activo_id, usuario))
            actual = paso.get("codigo_respuesta")
            if actual is not None:
                st.caption(A.texto_codigo(actual, textos.get(actual, "")))
            if A.es_negativo(actual):
                _paso_negativo(ot, paso, actual, textos, usuario)


def _guardar_paso(ot, actividad, key, activo_id, usuario):
    from database import arbol_db as D
    try:
        D.guardar_paso(ot["id"], actividad, st.session_state.get(key), None, _nombre(usuario), activo_id)
    except Exception as e:
        st.session_state["campo_mensaje"] = ("error", f"No se pudo guardar el paso: {e}")


def _paso_negativo(ot, paso, codigo, textos, usuario):
    from database import arbol as A
    from database import arbol_db as D
    if paso.get("ot_correctiva_id"):
        corr = _ot(paso["ot_correctiva_id"])
        st.caption(f"Correctiva {corr.get('codigo') if corr else 'creada'}.")
        return
    c1, c2 = st.columns(2)
    if c1.button("Crear correctiva", key=f"campo_pcorr_{paso['id']}", use_container_width=True):
        descripcion = (f"Detectado en el preventivo {ot.get('codigo')}: {paso.get('descripcion')} "
                       f"({A.texto_codigo(codigo, textos.get(codigo, ''))})")
        codigo_ot, _ = S.crear_ot({"maquina_id": paso.get("activo_id") or ot.get("maquina_id"), "tipo_mantenimiento": "Correctivo",
                                   "descripcion": descripcion, "prioridad": "Media", "usuario": usuario, "origen": "tecnico",
                                   "tecnico_id": usuario.get("tecnico_id")})
        nueva = next((o for o in _ses("ots") if o.get("codigo") == codigo_ot), None)
        if nueva:
            D.vincular_correctiva(paso["id"], nueva["id"])
        _flash(f"Correctiva {codigo_ot} creada.")
        st.rerun()
    if c2.button("Diferir a parada", key=f"campo_pdif_{paso['id']}", use_container_width=True):
        from views.paradas import dialogo_diferir
        dialogo_diferir("preventivo", paso["id"], str(paso.get("descripcion") or ""), paso.get("activo_id") or ot.get("maquina_id"),
                        usuario)


def _bloque_repuestos(ot, usuario):
    from database import stock as K
    oid = ot["id"]
    repuestos = _ses("repuestos")
    por_id = {r["id"]: r for r in repuestos}
    with st.container(border=True):
        st.markdown("**Repuestos**")
        for rid, cant in C.neto_por_repuesto(oid, _ses("ot_repuestos")).items():
            c1, c2 = st.columns([3, 1.2], vertical_alignment="center")
            c1.markdown(f"{cant} × {ui.texto_md((por_id.get(rid) or {}).get('nombre') or f'#{rid}')}")
            if c2.button("Anular", key=f"campo_anular_{oid}_{rid}", use_container_width=True,
                         help="Vuelve al stock (genera una devolución)."):
                _movimiento(ot, rid, "Devolución", cant, usuario)
        busca = st.text_input("Buscar repuesto", key=f"campo_rep_q_{oid}", placeholder="Código o nombre")
        opciones = _opciones_repuestos(ot, repuestos, busca)
        if not opciones:
            st.caption("Sin resultados." if busca else "Escribí para buscar (los ★ están instalados en este equipo).")
            return
        rid = st.selectbox("Repuesto", [o[0] for o in opciones], key=f"campo_rep_sel_{oid}",
                           format_func=dict(opciones).get, label_visibility="collapsed")
        r = por_id.get(rid)
        if not r:
            return
        reservado_ot = 0
        try:
            from database import stock_db as SD
            reservado_ot = SD.reservado_de_ot(oid, rid) or 0
        except Exception:
            pass
        disponible = K.disponible(r) + reservado_ot
        st.caption(f"Disponible {disponible}" + (f" (incluye {reservado_ot} reservado(s) para esta OT)" if reservado_ot else "")
                   + f" · Ubicación: {r.get('ubicacion') or '—'}")
        c1, c2 = st.columns([1, 2], vertical_alignment="bottom")
        cant = c1.number_input("Cantidad", min_value=1, max_value=max(disponible, 1), step=1, key=f"campo_rep_cant_{oid}")
        if c2.button("Descontar del stock", key=f"campo_rep_ok_{oid}", use_container_width=True, type="primary",
                     disabled=disponible <= 0):
            _movimiento(ot, rid, "Salida", cant, usuario)


def _opciones_repuestos(ot, repuestos, busca):
    from database import arbol as A
    from database import stock as K
    sugeridos = set()
    try:
        from database import stock_db as SD
        sugeridos = set(K.sugeridos_para(A.Arbol(_ses("maquinas")), ot.get("maquina_id"), SD.activo_repuestos()))
    except Exception:
        pass
    palabras = C.normalizar(busca).split()
    salida = []
    for r in K.ordenar_con_sugeridos(repuestos, list(sugeridos)):
        pajar = C.normalizar(f"{r.get('codigo_interno') or ''} {r.get('nombre') or ''} {r.get('codigo_openorange') or ''}")
        if palabras and not all(p in pajar for p in palabras):
            continue
        if not palabras and r["id"] not in sugeridos:
            continue
        salida.append((r["id"], ("★ " if r["id"] in sugeridos else "") +
                       f"{r.get('codigo_interno') or ''} {r.get('nombre')} · disp. {K.disponible(r)}".strip()))
        if len(salida) >= 30:
            break
    return salida


def _parada_de_ot(oid):
    """Si la OT es un trabajo de la parada en curso, la salida consume la reserva de la parada."""
    try:
        from database import paradas as P
        from database import paradas_db as D
        parada = _parada_en_curso()
        if parada and any(P.ot_de(i) == oid for i in D.items(parada["id"])):
            return parada["id"]
    except Exception:
        pass
    return None


def _movimiento(ot, rid, tipo, cant, usuario):
    from database import stock_db as SD
    nombre = next((r.get("nombre") for r in _ses("repuestos") if r["id"] == rid), f"#{rid}")
    try:
        SD.movimiento(rid, tipo, int(cant), _nombre(usuario), ot_id=ot["id"],
                      parada_id=_parada_de_ot(ot["id"]) if tipo == "Salida" else None)
    except SD.ErrorStock as e:
        st.error(str(e))
        return
    SD.refrescar()
    texto = f"Se usaron {cant} × {nombre}." if tipo == "Salida" else f"Se anuló: {cant} × {nombre} vuelve al stock."
    S.registrar_evento(ot["id"], "sistema", texto, usuario, etapa=E.etapa_de(ot))
    _flash(texto)
    st.rerun()


def _fotos_comprimidas(archivos):
    salida = []
    for a in list(archivos or [])[:C.MAX_FOTOS]:
        contenido, tipo = C.comprimir_foto(a.getvalue())
        nombre = a.name.rsplit(".", 1)[0] + ".jpg" if tipo else a.name
        salida.append((nombre, contenido, tipo or a.type))
    return salida


def _bloque_fotos(ot, usuario):
    oid = ot["id"]
    with st.container(border=True):
        st.markdown("**Fotos y notas**")
        n = st.session_state.get(f"campo_fotos_n_{oid}", 0)
        fotos = st.file_uploader("Fotos (hasta 3)", type=["jpg", "jpeg", "png", "webp", "heic"], accept_multiple_files=True,
                                 key=f"campo_fotos_{oid}_{n}", label_visibility="collapsed")
        nota = st.text_input("Nota", key=f"campo_nota_{oid}_{n}", placeholder="Qué encontraste, qué falta…")
        if st.button("Guardar", key=f"campo_fotos_ok_{oid}", use_container_width=True, disabled=not (fotos or nota.strip())):
            if fotos and len(fotos) > C.MAX_FOTOS:
                st.warning(f"Se guardan las primeras {C.MAX_FOTOS} fotos.")
            try:
                S.agregar_nota(ot, nota, usuario, _fotos_comprimidas(fotos))
            except Exception as e:
                ui.error_amigable("No se pudo guardar. Revisá la conexión.", e)
                return
            st.session_state[f"campo_fotos_n_{oid}"] = n + 1
            _flash("Guardado en la bitácora de la OT.")
            st.rerun()


# ------------------------------------------------------------------
# Cerrar
# ------------------------------------------------------------------
def _pantalla_cerrar(usuario):
    from database import campo_db as CD
    from database import fallas_similares as F
    from views.cierre_falla import campos_cierre, faltan
    ot = _ot(st.session_state.get("campo_ot_id"))
    if not ot or not E.esta_abierta(ot):
        st.info("La OT ya está cerrada.")
        return
    ahora = ui.ahora()
    st.markdown(f"### Cerrar {ui.texto_md(ot.get('codigo'))}")
    st.caption(_maquina_nombre(ot.get("maquina_id")))
    res = C.resumen_cierre(ot, _ses("ot_repuestos"), _ses("repuestos"), CD.tramos(ot["id"]), ahora)
    with st.container(border=True):
        st.markdown("**Resumen**")
        if res["repuestos"]:
            for u in res["repuestos"]:
                st.markdown(f"- {u['cantidad']} × {ui.texto_md(u['nombre'])} · {ui.formato_gs(u['costo'])}")
        else:
            st.caption("Sin repuestos del almacén.")
        st.markdown(f"Horas de trabajo: **{res['horas']:.2f} h** · Máquina parada: **{res['horas_parada']:.2f} h**"
                    + (" (sigue parada)" if res["parada_corriendo"] else ""))
    fin_parada, fin_momento = False, None
    if res["parada_corriendo"]:
        cuando = st.radio("¿Cuándo volvió a andar la máquina?", ["Ahora", "Otro día u hora", "Sigue parada"],
                          horizontal=True, key=f"campo_cierre_parada_{ot['id']}")
        fin_parada = cuando != "Sigue parada"
        if cuando == "Otro día u hora":
            fin_momento = _momento(f"campo_cierre_pfin_{ot['id']}", ahora, "Volvió a andar el día")
    datos = campos_cierre(ot, f"campo_cierre_{ot['id']}")
    if st.button("Cerrar la OT", type="primary", use_container_width=True, key=f"campo_cierre_ok_{ot['id']}"):
        pendientes = faltan(ot, datos)
        if pendientes:
            st.error(F.mensaje_faltan(pendientes))
            return
        if fin_momento is not None:
            error = S.validar_horario_parada(E._dt(ot.get("fecha_inicio_parada") or ot.get("fecha_inicio")), fin_momento)
            if error:
                st.error(error)
                return
        try:
            CD.tiempo(ot["id"], "terminar", _nombre(usuario), usuario.get("tecnico_id"))
            horas = C.horas_tramos(CD.tramos(ot["id"]), ui.ahora()) or None
        except CD.ErrorCampo:
            horas = None
        if fin_parada:
            if fin_momento is not None:
                S.cambiar_parada(ot, False, usuario, momento=fin_momento)
            else:
                S.cambiar_parada(ot, False, usuario)
            ot = _ot(ot["id"]) or ot
        ok, msg = S.cerrar_trabajo(ot, usuario, datos.get("trabajo_realizado"), causa=datos.get("causa"), horas=horas,
                                   sintoma=datos.get("sintoma"), modo_falla_id=datos.get("modo_falla_id"),
                                   especialidad=datos.get("especialidad"), maquina_id=datos.get("maquina_id"))
        if not ok:
            st.error(msg)
            return
        _flash(f"{ot.get('codigo')} cerrada.")
        _ir("inicio")


# ------------------------------------------------------------------
# Ficha del activo y del repuesto
# ------------------------------------------------------------------
def _pantalla_activo(usuario, roles):
    from database import stock_db as SD
    aid = st.session_state.get("campo_activo_id")
    maquinas = _ses("maquinas")
    if aid not in {m["id"] for m in maquinas}:
        st.warning("No encontré ese activo.")
        return
    try:
        instalados = SD.activo_repuestos()
    except Exception:
        instalados = []
    f = C.ficha_activo(aid, maquinas, _ses("ots"), _ses("fallas"), _ses("repuestos"), instalados, _planes_por_id(),
                       ui.hoy(), usuario.get("tecnico_id"), _nombre(usuario))
    st.markdown(f"### {ui.texto_md(f['ruta'])}")
    if f["codigo"]:
        st.caption(f"Código {f['codigo']}")
    if C.puede_trabajar(roles):
        c1, c2 = st.columns(2)
        if c1.button("➕ Nueva correctiva", key="campo_act_nueva", use_container_width=True, type="primary"):
            st.session_state["campo_nueva_activo"] = aid
            _ir("nueva")
        if f["mi_ot"] is not None and c2.button(f"Continuar {f['mi_ot'].get('codigo')}", key="campo_act_cont",
                                                use_container_width=True):
            _ir("ot", ot_id=f["mi_ot"]["id"])
    for titulo, filas in (("Correctivas abiertas", f["correctivas"]), ("Preventivas abiertas", f["preventivas"])):
        st.markdown(f"**{titulo}** ({len(filas)})")
        for fila in filas[:15]:
            _tarjeta_ot(fila["ot"], fila["atraso"], fila["mia"], f"campo_act_ot_{fila['ot']['id']}")
    st.markdown("**Últimas fallas**")
    if not f["fallas"]:
        st.caption("Sin fallas registradas.")
    for a in f["fallas"]:
        with st.container(border=True):
            st.markdown(f"**{a['fecha']:%d/%m/%Y}** · {ui.texto_md(a['que'])}  \n{ui.texto_md(a['sintoma'] or '')}"
                        if a["fecha"] else f"{ui.texto_md(a['que'])}  \n{ui.texto_md(a['sintoma'] or '')}")
            st.caption(f"Causa: {a['causa'] or '—'} · Solución: {a['solucion'] or '—'}")
    st.markdown("**Repuestos de este equipo**")
    if not f["repuestos"]:
        st.caption("No hay repuestos cargados para este equipo.")
    for r in f["repuestos"]:
        if st.button(f"📦 {r['repuesto'].get('nombre')} · disp. {r['disponible']} · {r['ubicacion'] or 'sin ubicación'}",
                     key=f"campo_act_rep_{r['repuesto']['id']}", use_container_width=True):
            _ir("repuesto", rep_id=r["repuesto"]["id"])


def _ficha_repuesto(r):
    from database import stock as K
    st.markdown(f"### {ui.texto_md(r.get('nombre'))}")
    st.caption(r.get("codigo_interno") or "")
    c1, c2, c3 = st.columns(3)
    c1.metric("Disponible", K.disponible(r))
    c2.metric("Reservado", K.reservado(r))
    c3.metric("Mínimo", r.get("stock_minimo") or 0)
    st.markdown(f"**Ubicación:** {ui.texto_md(r.get('ubicacion') or 'Sin ubicación')}")
    try:
        from database import stock_db as SD
        usos = C.donde_se_usa(r["id"], SD.activo_repuestos(), _ses("maquinas"))
    except Exception:
        usos = []
    if usos:
        st.markdown("**Dónde se usa:**  \n" + "  \n".join(f"- {ui.texto_md(u)}" for u in usos[:10]))


def _pantalla_repuesto(usuario, roles):
    rid = st.session_state.get("campo_rep_id")
    r = next((x for x in _ses("repuestos") if x["id"] == rid), None)
    if not r:
        st.warning("No encontré ese repuesto.")
        return
    _ficha_repuesto(r)
    if not C.puede_trabajar(roles):
        return
    # escaneó la etiqueta del repuesto: usarlo en una de mis OTs abiertas
    mias = C.mis_ots(_ses("ots"), usuario.get("tecnico_id"), _nombre(usuario), "admin" in roles)
    if not mias:
        st.caption("Para descontarlo, abrí la OT donde lo usás.")
        return
    with st.container(border=True):
        st.markdown("**Usar en una OT**")
        ids = [o["id"] for o in mias]
        oid = st.selectbox("OT", ids, format_func=lambda i: f"{_ot(i).get('codigo')} · {_maquina_nombre(_ot(i).get('maquina_id'))}",
                           key="campo_rep_ot")
        from database import stock as K
        cant = st.number_input("Cantidad", min_value=1, max_value=max(K.disponible(r), 1), step=1, key="campo_rep_ot_cant")
        if st.button("Descontar del stock", type="primary", use_container_width=True, key="campo_rep_ot_ok",
                     disabled=K.disponible(r) <= 0):
            _movimiento(_ot(oid), rid, "Salida", cant, usuario)


def _pantalla_stock():
    from database import stock as K
    st.subheader("Stock")
    busca = st.text_input("Buscar", placeholder="Código, nombre o ubicación", key="campo_stock_q")
    palabras = C.normalizar(busca).split()
    if not palabras:
        st.caption("Escribí para buscar. Las salidas se hacen dentro de una OT.")
        return
    lista = [r for r in _ses("repuestos") if all(p in C.normalizar(
        f"{r.get('codigo_interno') or ''} {r.get('nombre') or ''} {r.get('ubicacion') or ''} {r.get('codigo_openorange') or ''}")
        for p in palabras)]
    if not lista:
        st.info("Sin resultados.")
        return
    for r in lista[:30]:
        with st.container(border=True):
            st.markdown(f"**{ui.texto_md(r.get('nombre'))}**  \n:gray[{ui.texto_md(r.get('codigo_interno') or '—')}]")
            st.markdown(f"Disponible **{K.disponible(r)}**" + (f" · reservado {K.reservado(r)}" if K.reservado(r) else "")
                        + f" · {ui.texto_md(r.get('ubicacion') or 'sin ubicación')}")
            if st.button("Ver", key=f"campo_stock_{r['id']}", use_container_width=True):
                _ir("repuesto", rep_id=r["id"])
    if len(lista) > 30:
        st.caption(f"Se muestran 30 de {len(lista)}.")


# ------------------------------------------------------------------
# Nueva correctiva
# ------------------------------------------------------------------
def _pantalla_nueva(usuario):
    from views.cierre_falla import tarjetas_antecedentes
    from views.selector_activo import selector_activo
    st.subheader("Nueva correctiva")
    n = st.session_state.get("campo_nueva_n", 0)
    k = f"campo_nueva_{n}"
    codigo = st.text_input("Código del equipo", key=f"{k}_cod", placeholder="Ej.: 001A01 (o elegilo abajo)")
    if codigo.strip():
        r = C._activo_por(codigo, _ses("maquinas"))
        if r:
            st.session_state["campo_nueva_activo"] = r["id"]
        else:
            st.caption("No encontré ese código: elegilo de la lista.")
    activo = selector_activo("Equipo *", key=f"{k}_act_{st.session_state.get('campo_nueva_activo')}",
                             valor=st.session_state.get("campo_nueva_activo"))
    descripcion = st.text_area("¿Qué pasa? *", key=f"{k}_desc", height=90, placeholder="Ej.: pierde aceite el reductor del arrastre")
    if len(descripcion.strip()) >= 6:
        tarjetas_antecedentes(descripcion, activo, f"{k}_ant", limite=3, compacto=True)
    prioridad = st.segmented_control("Prioridad", E.PRIORIDADES, default="Media", key=f"{k}_prio") or "Media"
    parada = st.radio("¿La máquina está parada?", ["No", "Sí"], horizontal=True, key=f"{k}_parada") == "Sí"
    desde = None
    if parada:
        ahora = ui.ahora()
        desde = _momento(f"{k}_desde", ahora, "Parada desde (día)")
    fotos = st.file_uploader("Fotos (hasta 3)", type=["jpg", "jpeg", "png", "webp", "heic"], accept_multiple_files=True,
                             key=f"{k}_fotos")
    if st.button("Crear y empezar", type="primary", use_container_width=True, key=f"{k}_ok"):
        if activo is None or not descripcion.strip():
            st.error("Elegí el equipo y contá qué pasa.")
            return
        try:
            codigo_ot, _ = S.crear_ot({"maquina_id": activo, "tipo_mantenimiento": "Correctivo",
                                       "descripcion": descripcion.strip(), "prioridad": prioridad,
                                       "tecnico_id": usuario.get("tecnico_id"), "origen": "tecnico",
                                       "maquina_parada": parada, "usuario": usuario})
        except Exception as e:
            ui.error_amigable("No se pudo crear la OT. Revisá la conexión.", e)
            return
        ot = next((o for o in _ses("ots") if o.get("codigo") == codigo_ot), None)
        if ot and parada and desde:
            momento = desde
            if momento < ui.ahora():
                from database.conection import update_ot
                update_ot(ot["id"], {"fecha_inicio_parada": momento.isoformat()})
        if ot and fotos:
            try:
                S.agregar_nota(ot, None, usuario, _fotos_comprimidas(fotos))
            except Exception as e:
                ui.error_amigable("La OT se creó, pero no se pudieron subir las fotos.", e)
        S.refrescar_ots()
        st.session_state["campo_nueva_n"] = n + 1
        st.session_state.pop("campo_nueva_activo", None)
        _flash(f"{codigo_ot} creada.")
        if ot:
            _ir("ot", ot_id=ot["id"])
        _ir("inicio")


# ------------------------------------------------------------------
# Parada en curso
# ------------------------------------------------------------------
def _pantalla_parada(usuario):
    from database import arbol as A
    from database import paradas as P
    from database import paradas_db as D
    parada = _parada_en_curso()
    if not parada:
        st.info("No hay ninguna parada en curso.")
        return
    st.subheader(parada.get("nombre") or "Parada en curso")
    try:
        items = P.items_de(D.items(), parada["id"])
        item_reps = D.item_repuestos()
    except Exception as e:
        ui.error_amigable("No se pudieron leer los trabajos de la parada.", e)
        return
    ind = P.indicadores(items, [])
    st.progress(ind["realizados"] / ind["trabajos"] if ind["trabajos"] else 0.0,
                text=f"{ind['realizados']} de {ind['trabajos']} trabajos con OK")
    nombre = C.normalizar(_nombre(usuario))
    todos = st.toggle("Ver todos los trabajos", key="campo_par_todos")
    if not todos:
        items = [i for i in items if nombre and nombre in C.normalizar(i.get("responsable"))]
        if not items:
            st.caption("No tenés trabajos asignados como responsable. Activá «Ver todos».")
            return
    bloques = P.acuerdo(items, A.Arbol(_ses("maquinas")))
    for b in P.BLOQUES:
        if not bloques[b]:
            continue
        st.markdown(f"#### :{P.COLOR_ST[b]}-background[{b.upper()}]")
        for sec, lista in bloques[b]:
            st.markdown(f"**{ui.texto_md(sec)}**")
            for i in lista:
                _item_parada(i, parada, P.reps_de(item_reps, i["id"]), usuario)


def _item_parada(item, parada, reps, usuario):
    from database import campo_db as CD
    iid = item["id"]
    estado = item.get("estado")
    with st.container(border=True):
        marca = {"Realizado": "✅", "No realizado": "❌"}.get(estado, "⬜")
        st.markdown(f"{marca} **{item.get('prioridad')}** · {ui.texto_md(item.get('descripcion'))}")
        detalle = [item.get("responsable"), item.get("comentarios"),
                   f"por {item.get('ok_usuario')}" if item.get("ok_usuario") else None]
        if any(detalle):
            st.caption(" · ".join(str(x) for x in detalle if x))
        if estado in ("Realizado", "No realizado", "Cancelado"):
            if estado != "Cancelado" and st.button("Deshacer", key=f"campo_it_undo_{iid}", type="tertiary"):
                from database import paradas_db as D
                _ejecutar_item(lambda: D.actualizar_item(iid, {"estado": "Planificado"}))
            return
        c1, c2 = st.columns(2)
        if c1.button("✅ OK", key=f"campo_it_ok_{iid}", use_container_width=True, type="primary"):
            _ejecutar_item(lambda: CD.marcar_trabajo(iid, True, _nombre(usuario)))
        with c2.popover("No realizado", use_container_width=True):
            com = st.text_input("¿Por qué?", key=f"campo_it_com_{iid}")
            foto = st.file_uploader("Foto (opcional)", type=["jpg", "jpeg", "png", "webp", "heic"], key=f"campo_it_foto_{iid}")
            if st.button("Guardar", key=f"campo_it_no_{iid}", disabled=not com.strip()):
                ruta = None
                if foto:
                    contenido, tipo = C.comprimir_foto(foto.getvalue())
                    try:
                        ruta = CD.subir_foto_parada(parada["id"], iid, contenido, tipo)
                    except Exception:
                        ruta = None
                _ejecutar_item(lambda: CD.marcar_trabajo(iid, False, _nombre(usuario), com, ruta))
        for ir in reps:
            if not ir.get("repuesto_id"):
                continue
            rep = next((r for r in _ses("repuestos") if r["id"] == ir["repuesto_id"]), {})
            usar = int(ir.get("cantidad_reservada") or 0) or int(ir.get("cantidad") or 0)
            if st.button(f"📦 Usar {usar} × {rep.get('nombre') or ir.get('texto')} (reservado {ir.get('cantidad_reservada') or 0})",
                         key=f"campo_it_rep_{ir['id']}", use_container_width=True, disabled=usar <= 0):
                _salida_parada(item, parada, ir["repuesto_id"], usar, usuario)


def _ejecutar_item(funcion):
    try:
        funcion()
    except Exception as e:
        st.error(str(e))
        return
    st.rerun()


def _salida_parada(item, parada, rid, cant, usuario):
    from database import paradas as P
    from database import stock_db as SD
    ot_id = P.ot_de(item)
    try:
        SD.movimiento(rid, "Salida", int(cant), _nombre(usuario), ot_id=ot_id, activo_id=item.get("activo_id"),
                      destino=None if ot_id else f"Parada {parada.get('nombre') or parada['id']}", parada_id=parada["id"])
    except SD.ErrorStock as e:
        st.error(str(e))
        return
    SD.refrescar()
    _flash("Repuesto descontado (se usó la reserva de la parada).")
    st.rerun()
