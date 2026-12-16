"""
Paradas programadas contra la base (sql/10_paradas.sql). Todo lo que toca stock u OTs va por las
funciones atómicas de la base: diferir, reservar, generar OTs, cerrar y pasar a la próxima parada.
"""
import logging

import streamlit as st

from database.conection import supabase

log = logging.getLogger(__name__)


class ErrorParada(Exception):
    pass


def _mensaje(e):
    texto = getattr(e, "message", None) or (e.args[0].get("message") if e.args and isinstance(e.args[0], dict) else None) or str(e)
    texto = str(texto).replace("STOCK_INSUFICIENTE: ", "No alcanza el stock disponible: ")
    if "parada_items_origen_activo_uq" in texto:
        return "Eso ya está diferido a una parada."
    return texto


def _rpc(nombre, params):
    try:
        return supabase.rpc(nombre, params).execute().data
    except Exception as e:
        raise ErrorParada(_mensaje(e)) from e


# ------------------------------------------------------------------
# Lectura (con caché corta; refrescar() la limpia después de cada cambio)
# ------------------------------------------------------------------
@st.cache_data(ttl=30, show_spinner=False)
def paradas():
    return supabase.table("paradas").select("*").order("fecha", desc=True).execute().data or []


@st.cache_data(ttl=30, show_spinner=False)
def items(parada_id=None):
    q = supabase.table("parada_items").select("*")
    if parada_id is not None:
        q = q.eq("parada_id", parada_id)
    return q.order("id").execute().data or []


@st.cache_data(ttl=30, show_spinner=False)
def item_repuestos():
    return supabase.table("parada_item_repuestos").select("*").order("id").execute().data or []


@st.cache_data(ttl=300, show_spinner=False)
def tipos():
    return supabase.table("tipos_parada").select("*").order("orden").execute().data or []


@st.cache_data(ttl=300, show_spinner=False)
def plantillas():
    return supabase.table("plantillas_parada").select("*").order("orden").execute().data or []


def disponible_en_base():
    """True si sql/10_paradas.sql ya está aplicado."""
    try:
        tipos()
        return True
    except Exception:
        return False


def refrescar(ots=True, stock=True):
    for f in (paradas, items, item_repuestos, tipos, plantillas):
        f.clear()
    if ots:
        try:
            from database import ots_servicio as S
            S.refrescar_ots()
        except Exception as e:
            log.warning("No se pudieron refrescar las OTs: %s", e)
    if stock:
        try:
            from database import stock_db as SD
            SD.refrescar()
        except Exception as e:
            log.warning("No se pudo refrescar el stock: %s", e)


# ------------------------------------------------------------------
# Paradas
# ------------------------------------------------------------------
def crear_parada(nombre, tipo, fecha, hora_inicio="06:00", duracion_h=None, linea_id=None, aclaracion=None, notas=None,
                 usuario=None):
    datos = _rpc("rpc_crear_parada", {
        "p_nombre": nombre, "p_tipo": tipo, "p_fecha": str(fecha), "p_hora_inicio": str(hora_inicio)[:5],
        "p_duracion_h": duracion_h, "p_linea_id": linea_id, "p_aclaracion": aclaracion, "p_notas": notas,
        "p_usuario": usuario})
    refrescar(ots=False, stock=False)
    return datos


def actualizar_parada(parada_id, patch):
    try:
        supabase.table("paradas").update(patch).eq("id", parada_id).execute()
    except Exception as e:
        raise ErrorParada(_mensaje(e)) from e
    refrescar(ots=False, stock=False)


def borrar_parada(parada_id):
    """Solo si no tiene trabajos (los trabajos con reservas u OTs se cancelan o se mueven primero)."""
    if items(parada_id):
        raise ErrorParada("La parada tiene trabajos: cancelalos o pasalos a otra parada antes de borrarla.")
    try:
        supabase.table("paradas").delete().eq("id", parada_id).execute()
    except Exception as e:
        raise ErrorParada(_mensaje(e)) from e
    refrescar(ots=False, stock=False)


def iniciar(parada_id, usuario=None):
    datos = _rpc("rpc_parada_iniciar", {"p_parada_id": parada_id, "p_usuario": usuario, "p_inicio": None})
    refrescar()
    return datos


def generar_ots(parada_id, usuario=None):
    n = _rpc("rpc_parada_generar_ots", {"p_parada_id": parada_id, "p_usuario": usuario})
    refrescar()
    return n


def cerrar(parada_id, usuario=None, fin=None, mover_a=None):
    datos = _rpc("rpc_parada_cerrar", {"p_parada_id": parada_id, "p_usuario": usuario,
                                       "p_fin": fin.isoformat() if fin else None, "p_mover_a": mover_a})
    refrescar()
    datos = dict(datos or {})
    datos["planes_avanzados"], datos["planes_con_error"] = avanzar_planes(parada_id, fin, usuario)
    return datos


def avanzar_planes(parada_id, fin=None, usuario=None):
    """Los preventivos que se hicieron en la parada avanzan su próxima fecha, igual que al completar su OT:
    si la OT del plan sigue abierta se completa (con la fecha de fin de la parada); si no hubo OT,
    se registra la ejecución del plan directamente. Devuelve (avanzados, con_error)."""
    from database import ots_servicio as S
    from database import paradas as P
    realizados = P.planes_realizados(items(parada_id))
    if not realizados:
        return 0, 0
    fin_iso = fin.isoformat() if fin else None
    avanzados = errores = 0
    for item in realizados:
        try:
            ot_id = item.get("ot_generada_id")
            ot = None
            if ot_id:
                filas = supabase.table("ots").select("*").eq("id", ot_id).execute().data or []
                ot = filas[0] if filas else None
            if ot and ot.get("estado") == "Completada":
                continue                                   # ya avanzó al completarse la OT
            if ot and ot.get("plan_id"):
                ok, _ = S.cambiar_estado(ot, "Completada", extra={"fecha_fin": fin_iso} if fin_iso else None)
                if not ok:
                    errores += 1
                    continue
            else:
                filas = supabase.table("planes_preventivos").select("*").eq("id", item["origen_id"]).execute().data or []
                if not filas:
                    continue
                S.registrar_ejecucion_plan(filas[0], es_plan=True, fecha_realizada=fin.date() if fin else None)
            avanzados += 1
        except Exception as e:
            log.warning("No se pudo avanzar el plan del trabajo %s: %s", item.get("id"), e)
            errores += 1
    refrescar(stock=False)
    return avanzados, errores


def traer_planes(parada_id, plan_ids, usuario=None):
    """Suma a la parada los planes preventivos elegidos (los que ya están en otra parada se saltean)."""
    n = _rpc("rpc_parada_traer_planes", {"p_parada_id": parada_id, "p_plan_ids": [int(i) for i in plan_ids],
                                         "p_usuario": usuario})
    refrescar(ots=False, stock=False)
    return n


def mover_pendientes(origen_id, destino_id, usuario=None, item_ids=None):
    n = _rpc("rpc_parada_mover_pendientes", {"p_origen_id": origen_id, "p_destino_id": destino_id, "p_usuario": usuario,
                                             "p_items": list(item_ids) if item_ids else None})
    refrescar()
    return n


def reservar(parada_id, usuario=None):
    n = _rpc("rpc_parada_reservar", {"p_parada_id": parada_id, "p_usuario": usuario})
    refrescar(ots=False)
    return n


# ------------------------------------------------------------------
# Trabajos
# ------------------------------------------------------------------
def diferir(parada_id, origen_tipo, origen_id, descripcion, motivo=None, activo_id=None, prioridad="B",
            bloque="Planificado", duracion_h=None, especialidad=None, repuestos=None, usuario=None, responsable=None,
            requiere_terceros=False, tercero_id=None, costo_gs=0, costo_usd=0, tarjeta_numero=None, tarjeta_color=None):
    """Difiere un aviso / OT / paso del preventivo, o carga un trabajo a mano (origen 'manual' o 'tarjeta').
    repuestos: [{"repuesto_id": 1, "cantidad": 2}] o [{"texto": "Sello 35 mm", "cantidad": 1}]."""
    datos = _rpc("rpc_diferir_a_parada", {
        "p_parada_id": parada_id, "p_origen_tipo": origen_tipo, "p_origen_id": origen_id, "p_descripcion": descripcion,
        "p_motivo": motivo, "p_activo_id": activo_id, "p_prioridad": prioridad, "p_bloque": bloque,
        "p_duracion_h": duracion_h, "p_especialidad": especialidad, "p_repuestos": repuestos or [],
        "p_usuario": usuario, "p_responsable": responsable, "p_requiere_terceros": bool(requiere_terceros),
        "p_tercero_id": tercero_id, "p_costo_gs": costo_gs or 0, "p_costo_usd": costo_usd or 0,
        "p_tarjeta_numero": tarjeta_numero, "p_tarjeta_color": tarjeta_color})
    refrescar()
    return datos


CAMPOS_EDITABLES = ("descripcion", "motivo", "prioridad", "bloque", "activo_id", "tarjeta_numero", "tarjeta_color",
                    "responsable", "ok", "comentarios", "duracion_h", "personal", "especialidad", "requiere_terceros",
                    "tercero_id", "costo_gs", "costo_usd", "estado", "inicio_plan", "fin_plan", "orden")


def actualizar_item(item_id, patch):
    limpio = {k: v for k, v in patch.items() if k in CAMPOS_EDITABLES}
    if not limpio:
        return
    try:
        supabase.table("parada_items").update(limpio).eq("id", item_id).execute()
    except Exception as e:
        raise ErrorParada(_mensaje(e)) from e
    items.clear()


def marcar_ok(item_id, ok, usuario=None, comentario=None):
    patch = {"ok": bool(ok)}
    if comentario is not None:
        patch["comentarios"] = comentario
    actualizar_item(item_id, patch)


def cancelar_item(item_id, usuario=None, motivo=None):
    _rpc("rpc_parada_cancelar_item", {"p_item_id": item_id, "p_usuario": usuario, "p_motivo": motivo})
    refrescar()


def agregar_repuesto(item_id, repuesto_id=None, texto=None, cantidad=1, usuario=None):
    datos = _rpc("rpc_parada_item_repuesto", {"p_item_id": item_id, "p_repuesto_id": repuesto_id, "p_texto": texto,
                                              "p_cantidad": int(cantidad), "p_usuario": usuario})
    refrescar(ots=False)
    return datos


def quitar_repuesto(item_rep_id, usuario=None):
    n = _rpc("rpc_parada_quitar_repuesto", {"p_item_rep_id": item_rep_id, "p_usuario": usuario})
    refrescar(ots=False)
    return n


def actualizar_item_repuesto(item_rep_id, patch):
    try:
        supabase.table("parada_item_repuestos").update(patch).eq("id", item_rep_id).execute()
    except Exception as e:
        raise ErrorParada(_mensaje(e)) from e
    item_repuestos.clear()


def pedir_compra(item_rep, item, parada, repuesto=None, usuario=None):
    """Crea la solicitud de compra precargada para lo que falta y la vincula al repuesto del trabajo."""
    from database import paradas as P
    falta = P.falta_de(item_rep)
    if falta <= 0:
        raise ErrorParada("No falta nada de ese repuesto.")
    motivo = (f"Para la parada {P.titulo_parada(parada)}: {item.get('descripcion')}. "
              f"Faltan {falta} (reservados {item_rep.get('cantidad_reservada') or 0} de {item_rep.get('cantidad')}).")
    fila = {"item": (repuesto or {}).get("nombre") or item_rep.get("texto") or "Repuesto", "cantidad": falta,
            "unidad": "unidad", "justificacion": motivo,
            "prioridad": "Urgente" if item.get("prioridad") == "A" else "Alta" if item.get("prioridad") == "B" else "Media",
            "fecha_necesaria": str(P.a_fecha(parada.get("fecha")) or "") or None, "estado": "Pendiente",
            "solicitante": usuario, "repuesto_id": (repuesto or {}).get("id"), "maquina_id": item.get("activo_id"),
            "ot_id": P.ot_de(item), "codigo_articulo_oo": (repuesto or {}).get("codigo_openorange"),
            "precio_estimado": (repuesto or {}).get("costo_unitario") or None, "moneda": "PYG"}
    try:
        creada = supabase.table("solicitudes_compra").insert(fila).execute().data or []
    except Exception as e:
        raise ErrorParada(_mensaje(e)) from e
    if creada:
        actualizar_item_repuesto(item_rep["id"], {"solicitud_compra_id": creada[0]["id"], "estado_compra": "Solicitado"})
    return creada[0] if creada else None


# ------------------------------------------------------------------
# Catálogos
# ------------------------------------------------------------------
def guardar_tipo(nombre, requiere_aclaracion=False, activo=True, orden=0):
    try:
        supabase.table("tipos_parada").upsert({"nombre": nombre.strip(), "requiere_aclaracion": requiere_aclaracion,
                                              "activo": activo, "orden": orden}, on_conflict="nombre").execute()
    except Exception as e:
        raise ErrorParada(_mensaje(e)) from e
    tipos.clear()


def guardar_plantilla(fila):
    datos = {k: fila.get(k) for k in ("tipo_parada", "linea_id", "bloque", "activo_id", "descripcion", "prioridad",
                                      "duracion_h", "especialidad", "responsable", "orden", "activo") if k in fila}
    try:
        if fila.get("id"):
            supabase.table("plantillas_parada").update(datos).eq("id", fila["id"]).execute()
        else:
            supabase.table("plantillas_parada").insert(datos).execute()
    except Exception as e:
        raise ErrorParada(_mensaje(e)) from e
    plantillas.clear()


def borrar_plantilla(plantilla_id):
    try:
        supabase.table("plantillas_parada").delete().eq("id", plantilla_id).execute()
    except Exception as e:
        raise ErrorParada(_mensaje(e)) from e
    plantillas.clear()
