import logging
import time
from datetime import datetime

import streamlit as st

from database.conection import (
    get_maquinas, get_fallas, get_checklists, get_terceros, get_ots, get_repuestos,
    get_tecnicos, get_planes, get_documentos, get_ot_repuestos,
    login_usuario, logout_usuario, get_usuario_by_id, get_configuracion_empresa,
    get_actividades, get_plan_ejecuciones,
    get_ots_cached, get_repuestos_cached, get_maquinas_cached, get_tecnicos_cached, get_terceros_cached,
)
from views import ui
from views import sesion_movil as SM
from database import campo as C
from views.inicio import render_inicio
from views.maquinas import render_maquinas
from views.fallas import render_fallas
from views.checklists import render_checklists
from views.terceros import render_terceros
from views.ots import render_ots, dialogo_nueva_ot
from database import ot_etapas as E
from views.repuestos import render_repuestos
from views.tecnicos import render_tecnicos
from views.planes import render_planes
from views.reportes import render_reportes
from views.asistente import render_asistente
from views.usuarios import render_usuarios
from views.mis_ots import render_mis_ots
from views.calendario import render_calendario
from views.reportar_falla import render_reportar_falla
from views.presupuesto import render_presupuesto
from views.vista_publica import render_vista_publica
from views.solicitudes_falla import render_solicitudes_falla, get_solicitudes_falla
from views.solicitudes_compra import render_solicitudes_compra
from views.comparativo_cotizaciones import render_comparativo_cotizaciones
from views.programacion import render_programacion
from views.asistencia import render_asistencia
from views.productividad import render_productividad
from views.produccion import render_produccion

# Módulos opcionales: si falta algún archivo, la app sigue funcionando y solo
# esa pantalla avisa qué falta.
try:
    from views.asistencia_consulta import render_asistencia_consulta
except ImportError as _error_consulta:
    _motivo_consulta = str(_error_consulta)

    def render_asistencia_consulta(usuario):
        st.title("Asistencia (consulta)")
        st.error("Falta el archivo views/asistencia_consulta.py en el repositorio.")
        st.code(_motivo_consulta)

try:
    from views.rutinas import render_rutinas
except ImportError as _error_rutinas:
    _motivo_rutinas = str(_error_rutinas)

    def render_rutinas(usuario):
        st.title("Rutinas del operador")
        st.error("Faltan archivos de las rutinas (views/rutinas.py y database/rutinas_*.py).")
        st.code(_motivo_rutinas)

try:
    from views.ronda_publica import render_ronda_publica
except ImportError as _error_ronda:
    _motivo_ronda = str(_error_ronda)

    def render_ronda_publica(zona_id):
        st.title("Ronda")
        st.error("Esta página todavía no está instalada. Avisale al administrador.")
        st.code(_motivo_ronda)


logging.basicConfig(level=logging.INFO)

st.set_page_config(
    page_title="Mantenimiento · Vitopel",
    page_icon="⚙️",
    layout="wide",
    initial_sidebar_state="expanded",
)
ui.aplicar_estilos()

# ============================================================
# PÁGINAS PÚBLICAS (QR, sin iniciar sesión) — van antes del login a propósito.
# ?equipo=X  -> ficha pública de la máquina + formulario de aviso
# ?ronda=X   -> ronda del operador (se identifica con su PIN)
# El botón "Acceso del personal" activa forzar_login_admin para ver el login.
# ============================================================
equipo_qr_id = st.query_params.get("equipo")
if equipo_qr_id and not st.session_state.get("forzar_login_admin"):
    try:
        equipo_id_normalizado = int(equipo_qr_id)
    except (TypeError, ValueError):
        equipo_id_normalizado = equipo_qr_id
    render_vista_publica(equipo_id_normalizado)
    st.stop()

ronda_qr_id = st.query_params.get("ronda")
if ronda_qr_id and not st.session_state.get("forzar_login_admin"):
    render_ronda_publica(ronda_qr_id)
    st.stop()

# ============================================================
# INICIO DE SESIÓN (Supabase Auth)
# ============================================================
if "usuario_actual" not in st.session_state:
    st.session_state.usuario_actual = None



def _salir():
    """Cierra la sesión: borra el token del dispositivo (sesión persistente) y vuelve al login."""
    token = st.session_state.get("sesion_token")
    if token:
        try:
            from database import campo_db as CD
            CD.cerrar_sesion(token)
        except Exception as e:
            logging.getLogger("cmms").warning("No se pudo cerrar la sesión guardada: %s", e)
    try:
        logout_usuario()
    except Exception:
        pass
    st.session_state.clear()
    st.session_state["borrar_cookie"] = True
    st.session_state["sesion_cerrada"] = True
    st.rerun()


# Sesión guardada en este dispositivo (cookie con token; ver views/sesion_movil.py): no pide login cada vez.
if not st.session_state.usuario_actual and not st.session_state.get("sesion_cerrada"):
    _token = SM.token_guardado()
    if _token:
        try:
            from database import campo_db as CD
            _uid = CD.validar_sesion(_token)
            _perfil = get_usuario_by_id(_uid) if _uid else None
        except Exception as _e:
            logging.getLogger("cmms").warning("No se pudo validar la sesión guardada: %s", _e)
            _perfil = None
        if _perfil:
            st.session_state.usuario_actual = _perfil
            st.session_state["sesion_token"] = _token
        else:
            st.session_state["borrar_cookie"] = True

if not st.session_state.usuario_actual:
    if st.session_state.pop("borrar_cookie", False):
        SM.borrar_cookie()
    _, centro, _ = st.columns([1, 1.1, 1])
    with centro:
        st.write("")
        st.write("")
        st.title("Mantenimiento")
        st.caption("Vitopel · Planta Paraguay")
        with st.form("form_login"):
            email = st.text_input("Email", placeholder="nombre@vitopelparaguay.com")
            password = st.text_input("Contraseña", type="password")
            recordar = st.checkbox("Mantener la sesión iniciada en este dispositivo", value=True,
                                   help="No vas a tener que volver a ingresar en este celular o PC. Desmarcalo en equipos compartidos.")
            ingresar = st.form_submit_button("Ingresar", type="primary", use_container_width=True)

        if ingresar:
            if not email or not password:
                st.error("Completá el email y la contraseña.")
            else:
                try:
                    with st.spinner("Verificando..."):
                        resultado = login_usuario(email.strip(), password)
                        perfil = get_usuario_by_id(resultado.user.id)
                except Exception as e:
                    ui.error_amigable("No se pudo iniciar sesión. Revisá el email y la contraseña.", e)
                else:
                    if not perfil:
                        st.warning("Tu cuenta existe pero todavía no tiene un rol asignado. "
                                   "Pedile al coordinador que te cargue en Configuración → Usuarios.")
                    else:
                        st.session_state.usuario_actual = perfil
                        st.session_state.pop("sesion_cerrada", None)
                        if recordar:
                            try:
                                from database import campo_db as CD
                                _agente = (st.context.headers or {}).get("User-Agent")
                                token = CD.crear_sesion(perfil["id"], agente=_agente)
                            except Exception as e:
                                logging.getLogger("cmms").warning("No se pudo guardar la sesión: %s", e)
                                token = None
                            if token:
                                st.session_state["sesion_token"] = token
                                st.session_state["cookie_pendiente"] = token
                        st.rerun()
    st.stop()

# Un usuario puede tener varios roles, guardados como "tecnico,logistica". El primero es el principal.
roles = [r.strip() for r in str(st.session_state.usuario_actual.get("rol") or "tecnico").split(",") if r.strip()] or ["tecnico"]
if "admin" in roles:
    roles = ["admin"]                                     # el coordinador ya ve todo
rol = roles[0]
usuario = {**st.session_state.usuario_actual, "rol": rol}  # cada pantalla recibe el rol que le corresponde (ver _como)
if _pendiente := st.session_state.pop("cookie_pendiente", None):
    SM.guardar_cookie(_pendiente)

# Vista de campo (celular): Técnico y Consulta entran directo; el Coordinador la abre con un botón.
# Un QR de activo u OT (?activo=001A01 · ?ot=OT-2026-0005) siempre la abre para quien puede usarla.
_USA_CAMPO = C.puede_usar_campo(roles)
st.session_state.setdefault("vista_campo", C.entra_a_campo(roles))
if _USA_CAMPO and ("activo" in st.query_params or "ot" in st.query_params):
    st.session_state["vista_campo"] = True
if "vista" in st.query_params and st.query_params.get("vista") == "checklist":
    st.session_state["vista_campo"] = False                # QR de recepción/entrega: pantalla de escritorio
EN_CAMPO = _USA_CAMPO and st.session_state.get("vista_campo")

# ============================================================
# DATOS EN MEMORIA DE LA SESIÓN
# Se cargan al entrar y las tablas que cambian seguido (OTs, planes, fallas, stock...)
# se vuelven a leer solas cada REFRESCO_SEGUNDOS, para no trabajar con datos viejos.
# El botón «Actualizar datos» de la barra lateral fuerza una recarga completa.
# ============================================================
_CARGAS = {
    "maquinas": get_maquinas,
    "fallas": get_fallas,
    "checklists": get_checklists,
    "terceros": get_terceros,
    "ots": get_ots,
    "repuestos": get_repuestos,
    "tecnicos": get_tecnicos,
    "planes": get_planes,
    "documentos": get_documentos,
    "ot_repuestos": get_ot_repuestos,
    "plan_actividades": get_actividades,
    "plan_ejecuciones": get_plan_ejecuciones,
}
_TRANSACCIONALES = ("ots", "fallas", "repuestos", "planes", "ot_repuestos", "plan_ejecuciones", "plan_actividades",
                    "checklists")
REFRESCO_SEGUNDOS = 60
_SOLO_PRODUCCION = all(r in ("ventas", "planificacion") for r in roles)      # no usan datos de mantenimiento: entran más rápido


def _cargar(claves):
    for clave in claves:
        st.session_state[clave] = [] if _SOLO_PRODUCCION else _CARGAS[clave]()
    st.session_state["datos_cargados_en"] = time.time()


def _limpiar_caches():
    for cacheada in (get_ots_cached, get_repuestos_cached, get_maquinas_cached, get_tecnicos_cached, get_terceros_cached):
        cacheada.clear()


# En la vista de campo solo se lee lo que usa el celular (abre más rápido); el resto se lee al pasar a «Más».
_CARGAS_CAMPO = ("maquinas", "fallas", "ots", "repuestos", "tecnicos", "planes", "ot_repuestos", "plan_actividades")
if EN_CAMPO:
    _TRANSACCIONALES = tuple(c for c in _TRANSACCIONALES if c in _CARGAS_CAMPO)
_faltantes = [c for c in (_CARGAS_CAMPO if EN_CAMPO else _CARGAS) if c not in st.session_state]
if _faltantes:
    _cargar(_faltantes)
elif not _SOLO_PRODUCCION and time.time() - st.session_state.get("datos_cargados_en", 0) > REFRESCO_SEGUNDOS:
    try:
        _cargar(_TRANSACCIONALES)
    except Exception as _e:                       # sin conexión: se sigue con lo que ya estaba cargado
        logging.getLogger("cmms").warning("No se pudieron refrescar los datos: %s", _e)
# Planillas que subió el script de la PC de logística: se procesan apenas alguien abre la app
# (además, GitHub las procesa cada 10 minutos). Ver database/planillas_entrantes.py.
try:
    from database import cargas_db
    if not EN_CAMPO and cargas_db.hay_recibidas():
        with st.spinner("Actualizando las planillas de producción recibidas…"):
            if cargas_db.procesar_recibidas() and not _SOLO_PRODUCCION:
                _cargar(_TRANSACCIONALES)
except Exception as _e:
    logging.getLogger("cmms").warning("No se pudieron procesar las planillas recibidas: %s", _e)

if "config_empresa" not in st.session_state:
    st.session_state.config_empresa = get_configuracion_empresa() or {}

if EN_CAMPO:
    from views.campo import render_campo
    _logo = (st.session_state.config_empresa or {}).get("logo_base64")
    SM.cabecera_movil(_logo)
    render_campo(usuario, roles, salir=_salir, logo_base64=_logo)
    st.stop()


# ============================================================
# CONTADORES DEL MENÚ
# ============================================================
def _dias_hasta(fecha_str):
    try:
        return (datetime.strptime(fecha_str, "%Y-%m-%d").date() - ui.hoy()).days
    except (TypeError, ValueError):
        return None


fallas_abiertas = len([f for f in st.session_state.fallas if f.get("estado") != "Cerrada"])
venc_terceros = len([t for t in st.session_state.terceros
                     if _dias_hasta(t.get("proximoVencimiento")) is not None
                     and _dias_hasta(t.get("proximoVencimiento")) <= 30])
stock_critico = len([r for r in st.session_state.repuestos if ui.bajo_minimo(r)])
preventivos_proximos = len([p for p in st.session_state.planes
                            if _dias_hasta(p.get("proxima_ejecucion")) is not None
                            and _dias_hasta(p.get("proxima_ejecucion")) <= 7])
# Sin técnicos cargados (el coordinador trabaja solo) no existe el «backlog sin asignar».
_hay_tecnicos = bool(st.session_state.tecnicos)
backlog_sin_asignar = len([o for o in st.session_state.ots
                           if o.get("tecnico_id") is None and E.en_curso(o)]) if _hay_tecnicos else 0
_hoy = ui.hoy()
ots_urgentes = len([o for o in st.session_state.ots
                    if E.esta_abierta(o) and (o.get("maquina_parada") or E.promesa_vencida(o, _hoy))])

avisos_pendientes_lista = None
if rol == "admin":
    try:
        avisos_pendientes_lista = [s for s in get_solicitudes_falla() if s.get("estado") == "Pendiente"]
    except Exception as e:
        logging.getLogger("cmms").warning("No se pudo leer los avisos QR: %s", e)
        avisos_pendientes_lista = []
avisos_qr_pendientes = len(avisos_pendientes_lista or [])
st.session_state.solicitudes_qr_pendientes = avisos_qr_pendientes

mis_ots_pendientes = 0
if "tecnico" in roles and usuario.get("tecnico_id"):
    mis_ots_pendientes = len([o for o in st.session_state.ots
                              if o.get("tecnico_id") == usuario.get("tecnico_id")
                              and E.en_curso(o)]) + backlog_sin_asignar


# ============================================================
# PANTALLAS
# Cada pantalla es una función sin argumentos para st.navigation.
# ============================================================
def pagina_inicio():
    render_inicio(usuario, MAPA_PAGINAS, avisos_pendientes_lista)


def pagina_agenda_tecnico():
    ui.encabezado("Agenda del día", "Pendientes de toda la planta, ordenados por urgencia.")
    render_asistente(mostrar_titulo=False)


def pagina_ots():
    if usuario.get("rol") != "admin":            # gerencia: solo lectura, sin la bandeja de avisos QR
        ui.encabezado("Órdenes de trabajo", "Estado de cada reparación: etapa, a quién se espera, bitácora y costos.")
        render_ots(usuario, mostrar_titulo=False)
        return
    ui.encabezado("Órdenes de trabajo", "Creá, actualizá y cerrá OTs. Los avisos que llegan por QR están en su propia vista.")
    opciones = ["Órdenes", ui.con_contador("Avisos QR", avisos_qr_pendientes)]
    if st.session_state.pop("ots_vista_pedida", None) == "avisos":
        st.session_state["ots_vista"] = opciones[1]
    elif st.session_state.get("ots_vista") not in opciones:
        st.session_state["ots_vista"] = opciones[0]
    vista = st.segmented_control("Vista", opciones, key="ots_vista",
                                 label_visibility="collapsed")
    if vista == opciones[1]:
        render_solicitudes_falla(mostrar_titulo=False)
    else:
        render_ots(usuario, mostrar_titulo=False)


def pagina_preventivo():
    ui.encabezado("Preventivo", "Qué toca hacer, cuándo, y cómo queda repartida la carga.")
    opciones = ["Planes", "Programación del año", "Calendario"]
    vista = st.segmented_control("Vista", opciones, default=opciones[0], key="prev_vista",
                                 label_visibility="collapsed")
    if vista == "Programación del año":
        render_programacion(usuario, mostrar_titulo=False)
    elif vista == "Calendario":
        render_calendario(mostrar_titulo=False)
    else:
        render_planes(mostrar_titulo=False)


def pagina_maquinas():
    render_maquinas(solo_lectura=usuario.get("rol") != "admin")


def pagina_arbol():
    from views.arbol import render_arbol
    render_arbol(usuario)


def pagina_paradas():
    from views.paradas import render_paradas
    render_paradas(usuario)


def pagina_historial_fallas():
    from views.historial_fallas import render_historial_fallas
    render_historial_fallas(usuario)


def pagina_tnp():
    from views.tnp import render_tnp
    render_tnp(usuario)


def pagina_parada_campo():
    from views.paradas import render_parada_campo
    render_parada_campo(usuario)


def pagina_repuestos_consulta():
    render_repuestos(modo_consulta=True)


def pagina_rutinas():
    render_rutinas(usuario)


def pagina_mis_ots():
    render_mis_ots(usuario)


def pagina_reportar_falla():
    render_reportar_falla(usuario)


def pagina_compras():
    render_solicitudes_compra(usuario)


def pagina_comparativo():
    render_comparativo_cotizaciones(usuario)


def pagina_presupuesto():
    render_presupuesto(usuario)


def pagina_productividad():
    render_productividad(usuario)


def pagina_asistencia():
    render_asistencia(usuario)


def pagina_produccion():
    render_produccion(usuario)


def pagina_asistencia_consulta():
    render_asistencia_consulta(usuario)


def pagina_acceso_movil():
    from views.acceso_movil import render_acceso_movil
    render_acceso_movil()


# Si alguien escaneó el QR de Recepción/Entrega (?maquina_id=X&vista=checklist),
# esa pantalla se abre directamente.
desde_qr_checklist = False
if "maquina_id" in st.query_params:
    st.session_state["qr_maquina_id"] = st.query_params["maquina_id"]
    desde_qr_checklist = st.query_params.get("vista") == "checklist"
# QR de la etiqueta de un repuesto (?repuesto=X): abre su ficha (con sesión iniciada)
desde_qr_repuesto = False
if "repuesto" in st.query_params:
    try:
        st.session_state["qr_repuesto_id"] = int(st.query_params["repuesto"])
        st.session_state["rep_sel_id"] = st.session_state["qr_repuesto_id"]
        desde_qr_repuesto = True
    except (TypeError, ValueError):
        pass


def P(funcion, titulo, icono, ruta, default=False):
    return st.Page(funcion, title=titulo, icon=icono, url_path=ruta, default=default)


p_inicio = P(pagina_inicio, "Inicio", ":material/home:", "inicio", default=not (desde_qr_checklist or desde_qr_repuesto and rol == "admin"))
p_ots = P(pagina_ots, ui.con_contador("Órdenes de trabajo", ots_urgentes + backlog_sin_asignar + avisos_qr_pendientes),
          ":material/build:", "ordenes")
p_preventivo = P(pagina_preventivo, ui.con_contador("Preventivo", preventivos_proximos), ":material/event_repeat:", "preventivo")
p_rutinas = P(pagina_rutinas, "Rutinas del operador", ":material/fact_check:", "rutinas")
p_paradas = P(pagina_paradas, "Paradas programadas", ":material/event_busy:", "paradas")
p_maquinas = P(pagina_maquinas, "Máquinas", ":material/precision_manufacturing:", "maquinas")
p_arbol = P(pagina_arbol, "Árbol de activos", ":material/account_tree:", "arbol")
p_historial = P(pagina_historial_fallas, "Historial de fallas", ":material/history:", "historial-fallas")
p_tnp = P(pagina_tnp, "TNP · Four Panel", ":material/timer_off:", "tnp")
p_fallas = P(render_fallas, ui.con_contador("Fallas y RCA", fallas_abiertas), ":material/troubleshoot:", "fallas")
p_recepcion = P(render_checklists, "Recepción y entrega", ":material/swap_horiz:", "recepcion",
                default=desde_qr_checklist and any(r in ("admin", "tecnico") for r in roles))
p_repuestos = P(render_repuestos, ui.con_contador("Repuestos", stock_critico), ":material/inventory_2:", "repuestos",
                default=desde_qr_repuesto and rol == "admin")
p_compras = P(pagina_compras, "Solicitudes de compra", ":material/shopping_cart:", "compras")
p_comparativo = P(pagina_comparativo, "Comparativo de cotizaciones", ":material/balance:", "cotizaciones")
p_terceros = P(render_terceros, ui.con_contador("Terceros", venc_terceros), ":material/local_shipping:", "terceros")
p_presupuesto = P(pagina_presupuesto, "Presupuesto", ":material/account_balance_wallet:", "presupuesto")
p_reportes = P(render_reportes, "Reportes", ":material/description:", "reportes")
p_productividad = P(pagina_productividad, "Productividad", ":material/factory:", "productividad")
p_produccion = P(pagina_produccion, "Producción (ventas)", ":material/conveyor_belt:", "produccion")
p_asistencia = P(pagina_asistencia, "Asistencia y horas extras", ":material/schedule:", "asistencia")
p_tecnicos = P(render_tecnicos, "Técnicos", ":material/engineering:", "tecnicos")
p_usuarios = P(render_usuarios, "Usuarios", ":material/manage_accounts:", "usuarios")
p_acceso_movil = P(pagina_acceso_movil, "Acceso móvil", ":material/smartphone:", "acceso-movil")

if rol == "admin":
    paginas = {
        "": [p_inicio],
        "Trabajo": [p_ots, p_preventivo, p_paradas, p_rutinas],
        "Activos": [p_maquinas, p_arbol, p_fallas, p_historial, p_recepcion],
        "Almacén y compras": [p_repuestos, p_compras, p_comparativo, p_terceros],
        "Gestión": [p_presupuesto, p_reportes, p_tnp, p_productividad, p_produccion, p_asistencia],
        "Configuración": [p_tecnicos, p_usuarios, p_acceso_movil],
    }
elif rol == "gerente" and len(roles) == 1:
    paginas = {
        "": [p_inicio],
        "Mantenimiento": [p_ots, p_paradas, p_maquinas, p_arbol, p_historial],
        "Gestión": [p_presupuesto, p_reportes, p_tnp, p_productividad, p_produccion],
        "Trabajo": [p_rutinas],
    }
else:
    paginas = None


def _como(r, funcion):
    """La pantalla corre con el usuario en el rol «r» (para quien tiene varios roles, cada pantalla ve el suyo)."""
    def pagina():
        global usuario
        previo = usuario
        usuario = {**previo, "rol": r}
        try:
            funcion()
        finally:
            usuario = previo
    pagina.__name__ = f"{funcion.__name__}_{r}"
    return pagina


def paginas_de(r, principal):
    """Pantallas de un rol (que no sea coordinador ni gerencia). «principal»: la primera es la de inicio."""
    if r == "tecnico":
        lista = [(pagina_mis_ots, ui.con_contador("Mis OTs", mis_ots_pendientes), ":material/assignment_ind:", "mis-ots"),
                 (render_checklists, "Recepción y entrega", ":material/swap_horiz:", "recepcion"),
                 (pagina_repuestos_consulta, "Repuestos", ":material/inventory_2:", "repuestos-consulta"),
                 (pagina_parada_campo, "Parada", ":material/event_busy:", "parada"),
                 (pagina_historial_fallas, "Historial de fallas", ":material/history:", "historial-fallas"),
                 (pagina_agenda_tecnico, "Agenda del día", ":material/today:", "agenda")]
    elif r == "operador":
        lista = [(pagina_reportar_falla, "Reportar falla", ":material/campaign:", "reportar")]
    elif r == "logistica":
        lista = [(pagina_productividad, "Productividad", ":material/factory:", "productividad"),
                 (pagina_tnp, "TNP · Four Panel", ":material/timer_off:", "tnp")]
    elif r == "asistencia":
        lista = [(pagina_asistencia, "Asistencia y horas extras", ":material/schedule:", "asistencia")]
    elif r in ("ventas", "planificacion"):
        lista = [(pagina_produccion, "Producción", ":material/conveyor_belt:", "produccion")]
    elif r == "consulta":
        lista = [(pagina_repuestos_consulta, "Stock (consulta)", ":material/inventory_2:", "repuestos-consulta")]
    elif r == "consulta_asistencia":
        lista = [(pagina_asistencia_consulta, "Asistencia (consulta)", ":material/schedule:", "asistencia-consulta")]
    else:
        lista = [(pagina_mis_ots, "Mis OTs", ":material/assignment_ind:", "mis-ots")]
    def es_inicio(i, ruta):
        if not principal:
            return False
        if r == "tecnico" and desde_qr_checklist:          # vino del QR de checklist: abre Recepción
            return ruta == "recepcion"
        if r == "tecnico" and desde_qr_repuesto:           # escaneó la etiqueta de un repuesto
            return ruta == "repuestos-consulta"
        return i == 0
    return [P(_como(r, f), titulo, icono, ruta, default=es_inicio(i, ruta)) for i, (f, titulo, icono, ruta) in enumerate(lista)]


SECCION_ROL = {"tecnico": "Mi trabajo", "consulta": "Consulta", "operador": "Fallas", "logistica": "Logística", "asistencia": "Asistencia",
               "consulta_asistencia": "Asistencia", "planificacion": "Producción", "ventas": "Producción"}

if paginas is None:
    otros = [r for r in roles if r not in ("admin", "gerente")]
    if len(roles) == 1:
        paginas = paginas_de(rol, True)
    else:
        # varios roles: una sección del menú por rol, sin pantallas repetidas
        paginas = {}
        if "gerente" in roles:
            paginas.update({"": [p_inicio], "Mantenimiento": [p_ots, p_paradas, p_maquinas, p_arbol, p_historial],
                            "Gestión": [p_presupuesto, p_reportes, p_tnp, p_productividad, p_produccion], "Trabajo": [p_rutinas]})
        vistas = {p.url_path for grupo in paginas.values() for p in grupo}
        for i, r in enumerate(otros):
            nuevas = [p for p in paginas_de(r, i == 0 and "gerente" not in roles) if p.url_path not in vistas]
            vistas |= {p.url_path for p in nuevas}
            if nuevas:
                paginas.setdefault(SECCION_ROL.get(r, r.capitalize()), []).extend(nuevas)

_lista_paginas = [p for grupo in paginas.values() for p in grupo] if isinstance(paginas, dict) else paginas
MAPA_PAGINAS = {p.url_path: p for p in _lista_paginas}
navegacion = st.navigation(paginas)

# Desde una OT se pidió armar el comparativo formal: se abre precargado.
if st.session_state.pop("ir_a_comparativo", False) and "cotizaciones" in MAPA_PAGINAS:
    st.switch_page(MAPA_PAGINAS["cotizaciones"])

# Desde el historial se pidió abrir el análisis RCA de una falla.
if st.session_state.pop("ir_a_fallas", False) and "fallas" in MAPA_PAGINAS:
    st.switch_page(MAPA_PAGINAS["fallas"])

# Después de crear una OT desde cualquier pantalla, se abre su expediente.
if st.session_state.pop("ir_a_ots", False) and "ordenes" in MAPA_PAGINAS:
    st.session_state["ots_vista"] = "Órdenes"
    st.switch_page(MAPA_PAGINAS["ordenes"])

# ============================================================
# BARRA LATERAL: usuario y cierre de sesión (debajo del menú)
# ============================================================
NOMBRE_ROL = {
    "admin": "Coordinador", "gerente": "Gerencia", "tecnico": "Técnico", "operador": "Operador",
    "logistica": "Logística", "asistencia": "Asistencia", "consulta_asistencia": "Consulta de asistencia",
    "consulta": "Consulta", "planificacion": "Coordinador de producción", "ventas": "Ventas",
}
with st.sidebar:
    if rol == "admin" and st.session_state.maquinas:
        if st.button("Nueva OT", icon=":material/add:", type="primary", use_container_width=True, key="sb_nueva_ot",
                     help="Registrá una falla o un trabajo en segundos, desde cualquier pantalla."):
            dialogo_nueva_ot(usuario)
    if _USA_CAMPO and st.button("Vista de campo", icon=":material/smartphone:", use_container_width=True, key="sb_campo",
                                help="Pantalla simple con botones grandes para el celular."):
        st.session_state["vista_campo"] = True
        st.session_state["campo_pantalla"] = "inicio"
        st.rerun()
    st.divider()
    st.markdown(f"**{usuario.get('nombre') or 'Usuario'}**")
    st.caption(" + ".join(NOMBRE_ROL.get(r, r) for r in roles) + " · Mantenimiento Vitopel")
    if not _SOLO_PRODUCCION:
        if st.button("Actualizar datos", icon=":material/refresh:", use_container_width=True,
                     help="Vuelve a leer todo de la base. Igual se actualiza solo cada minuto."):
            _limpiar_caches()
            _cargar(list(_CARGAS))
            st.rerun()
    if st.button("Cerrar sesión", icon=":material/logout:", use_container_width=True):
        _salir()

navegacion.run()
