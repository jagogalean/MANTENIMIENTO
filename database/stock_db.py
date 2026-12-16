"""
Stock contra la base (sql/09_stock.sql): movimientos por las funciones atómicas, repuestos por nodo,
búsqueda de duplicados y solicitud de compra precargada.
"""
import logging

import streamlit as st

from database.conection import supabase, get_repuestos, get_ot_repuestos
from database import stock as K

log = logging.getLogger(__name__)


class ErrorStock(Exception):
    pass


def _mensaje(e):
    texto = getattr(e, "message", None) or (e.args[0].get("message") if e.args and isinstance(e.args[0], dict) else None) or str(e)
    return str(texto).replace("STOCK_INSUFICIENTE: ", "No alcanza el stock disponible: ")


def stock_disponible_en_base(repuestos=None):
    """True si sql/09_stock.sql ya está aplicado (los repuestos traen stock_reservado)."""
    lista = repuestos if repuestos is not None else st.session_state.get("repuestos", [])
    return not lista or any("stock_reservado" in r for r in lista)


def refrescar():
    try:
        from database.conection import get_repuestos_cached
        get_repuestos_cached.clear()
    except Exception:
        pass
    st.session_state.repuestos = get_repuestos()
    st.session_state.ot_repuestos = get_ot_repuestos()
    movimientos.clear()
    activo_repuestos.clear()


def movimiento(repuesto_id, tipo, cantidad, usuario=None, ot_id=None, activo_id=None, destino=None,
               solicitud_compra_id=None, costo_unitario=None, moneda="PYG", observacion=None, parada_id=None):
    try:
        return supabase.rpc("rpc_movimiento_stock", {
            "p_repuesto_id": repuesto_id, "p_tipo": tipo, "p_cantidad": int(cantidad), "p_usuario": usuario,
            "p_ot_id": ot_id, "p_activo_id": activo_id, "p_destino": destino, "p_solicitud_compra_id": solicitud_compra_id,
            "p_costo_unitario": costo_unitario, "p_moneda": moneda, "p_observacion": observacion, "p_parada_id": parada_id,
        }).execute().data
    except Exception as e:
        raise ErrorStock(_mensaje(e)) from e


def ajuste(repuesto_id, stock_contado, usuario=None, observacion=None):
    try:
        return supabase.rpc("rpc_ajuste_stock", {"p_repuesto_id": repuesto_id, "p_stock_contado": int(stock_contado),
                                                 "p_usuario": usuario, "p_observacion": observacion}).execute().data
    except Exception as e:
        raise ErrorStock(_mensaje(e)) from e


@st.cache_data(ttl=60, show_spinner=False)
def movimientos(repuesto_id=None, limite=2000):
    try:
        q = supabase.table("movimientos_stock").select("*")
        if repuesto_id is not None:
            q = q.eq("repuesto_id", repuesto_id)
        return q.order("fecha", desc=True).limit(limite).execute().data or []
    except Exception:
        return []


@st.cache_data(ttl=60, show_spinner=False)
def activo_repuestos():
    try:
        return supabase.table("activo_repuestos").select("*").execute().data or []
    except Exception:
        return []


def reservado_de_ot(ot_id, repuesto_id):
    neto = 0
    for m in movimientos(repuesto_id):
        if m.get("ot_id") == ot_id and m.get("tipo") in ("Reserva", "Liberación de reserva"):
            neto += (1 if m["tipo"] == "Reserva" else -1) * int(m.get("cantidad") or 0)
    return max(neto, 0)


def guardar_activo_repuesto(activo_id, repuesto_id, cantidad=1, notas=None):
    supabase.table("activo_repuestos").upsert(
        {"activo_id": activo_id, "repuesto_id": repuesto_id, "cantidad_instalada": float(cantidad), "notas": notas or None},
        on_conflict="activo_id,repuesto_id").execute()
    activo_repuestos.clear()


def quitar_activo_repuesto(fila_id):
    supabase.table("activo_repuestos").delete().eq("id", fila_id).execute()
    activo_repuestos.clear()


def importar_activo_repuestos(filas):
    """Guarda las filas válidas de la vista previa. Devuelve (guardadas, [(fila, motivo)])."""
    ok, fallidas = 0, []
    for f in filas:
        if f["errores"]:
            continue
        try:
            guardar_activo_repuesto(f["activo_id"], f["repuesto_id"], f["cantidad"], f["notas"])
            ok += 1
        except Exception as e:
            fallidas.append((f["fila"], _mensaje(e)))
    return ok, fallidas


def parecidos(texto, repuestos=None, limite=5):
    """[(repuesto, similitud)] con pg_trgm en la base; si la función no está, comparación local."""
    repuestos = repuestos if repuestos is not None else st.session_state.get("repuestos", [])
    if len((texto or "").strip()) < 3:
        return []
    try:
        filas = supabase.rpc("rpc_repuestos_parecidos", {"p_texto": texto, "p_limite": limite}).execute().data or []
        por_id = {r["id"]: r for r in repuestos}
        return [(por_id.get(f["id"], f), round(float(f.get("similitud") or 0), 2)) for f in filas]
    except Exception:
        return K.parecidos(texto, repuestos, limite)


def crear_solicitud_compra(repuesto, cantidad, usuario=None, motivo=None, maquina_id=None):
    fila = {"item": repuesto.get("nombre"), "cantidad": int(cantidad), "unidad": "unidad",
            "justificacion": motivo or (f"Reposición de stock: disponible {K.disponible(repuesto)}, "
                                        f"mínimo {repuesto.get('stock_minimo') or 0}."),
            "prioridad": "Alta" if repuesto.get("critico") or K.disponible(repuesto) <= 0 else "Media",
            "estado": "Pendiente", "solicitante": usuario, "repuesto_id": repuesto.get("id"),
            "codigo_articulo_oo": repuesto.get("codigo_openorange"), "maquina_id": maquina_id,
            "precio_estimado": repuesto.get("costo_unitario") or None, "moneda": "PYG"}
    return supabase.table("solicitudes_compra").insert(fila).execute().data
