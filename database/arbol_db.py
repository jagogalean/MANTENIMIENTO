"""
Árbol de activos contra la base: altas, movimientos y bajas por las RPC de sql/08_arbol_activos.sql
(que generan los códigos con bloqueo), carga masiva por Excel y pasos de la OT preventiva.
"""
import logging

import streamlit as st

from database.conection import supabase, get_maquinas, get_maquinas_cached, update_maquina, insert_plan, insert_actividad
from database import arbol as A

log = logging.getLogger(__name__)


def refrescar_maquinas():
    get_maquinas_cached.clear()
    st.session_state.maquinas = get_maquinas()


def arbol_disponible(maquinas=None):
    """True si el SQL del árbol ya está aplicado (las máquinas traen codigo_jerarquico)."""
    lista = maquinas if maquinas is not None else st.session_state.get("maquinas", [])
    return any("codigo_jerarquico" in m for m in lista)


def _mensaje(e):
    """El texto del raise exception de la base, sin el envoltorio de PostgREST."""
    texto = getattr(e, "message", None) or (e.args[0].get("message") if e.args and isinstance(e.args[0], dict) else None) or str(e)
    return str(texto)


class ErrorArbol(Exception):
    pass


def _rpc(nombre, params):
    try:
        return supabase.rpc(nombre, params).execute().data
    except Exception as e:
        raise ErrorArbol(_mensaje(e)) from e


def crear_nodo(parent_id, nombre, tipo_nodo=None, descripcion=None, codigo=None):
    return _rpc("rpc_crear_nodo", {"p_parent_id": parent_id, "p_nombre": nombre, "p_tipo_nodo": tipo_nodo,
                                   "p_descripcion": descripcion, "p_codigo": codigo})


def mover_nodo(nodo_id, nuevo_parent_id):
    return _rpc("rpc_mover_nodo", {"p_nodo_id": nodo_id, "p_nuevo_parent_id": nuevo_parent_id})


def baja_nodo(nodo_id, activo=False):
    return _rpc("rpc_baja_nodo", {"p_nodo_id": nodo_id, "p_activo": activo})


def editar_nodo(nodo_id, patch):
    update_maquina(nodo_id, patch)


def historial_codigos(nodo_id):
    try:
        return (supabase.table("historial_codigos_activos").select("*").eq("activo_id", nodo_id)
                .order("cambiado_en", desc=True).execute().data or [])
    except Exception:
        return []


# ------------------------------------------------------------------
# Carga masiva
# ------------------------------------------------------------------
def importar_arbol(filas):
    """Crea los nodos válidos de la vista previa, en orden (cada uno con el código que mostró la vista previa,
    así los hijos que lo usan como padre quedan bien). Devuelve (creados, [(fila, motivo)])."""
    por_codigo = {}
    for m in st.session_state.get("maquinas", []):
        if m.get("codigo_jerarquico"):
            por_codigo[m["codigo_jerarquico"]] = m["id"]
    creados, fallidos = 0, []
    for f in filas:
        if f["errores"]:
            continue
        padre_id = por_codigo.get(f["codigo_padre"]) if f["codigo_padre"] else None
        if f["codigo_padre"] and padre_id is None:
            fallidos.append((f["fila"], f"No se creó el padre {f['codigo_padre']}."))
            continue
        try:
            r = crear_nodo(padre_id, f["nombre"], f["tipo_nodo"], f["descripcion"], f["codigo"])
        except ErrorArbol as e:
            fallidos.append((f["fila"], str(e)))
            continue
        por_codigo[(r or {}).get("codigo_jerarquico") or f["codigo"]] = (r or {}).get("id")
        creados += 1
    refrescar_maquinas()
    return creados, fallidos


def importar_tareas(grupos):
    """Crea los planes que faltan y les suma las tareas. Devuelve (planes_nuevos, tareas)."""
    from datetime import timedelta
    from views import ui
    planes_nuevos = tareas = 0
    for g in grupos:
        plan_id = g.get("plan_id")
        if not plan_id:
            creado = insert_plan({"maquina_id": g["maquina_id"], "nombre_plan": g["nombre_plan"], "frecuencia_dias": g["frecuencia_dias"],
                                  "ultima_ejecucion": None,
                                  "proxima_ejecucion": (ui.hoy() + timedelta(days=g["frecuencia_dias"])).strftime("%Y-%m-%d")})
            plan_id = creado[0]["id"] if creado else None
            planes_nuevos += 1
        for t in g["tareas"]:
            insert_actividad(A.fila_actividad(t, plan_id))
            tareas += 1
    return planes_nuevos, tareas


# ------------------------------------------------------------------
# Códigos de respuesta y pasos de la OT preventiva
# ------------------------------------------------------------------
@st.cache_data(ttl=600, show_spinner=False)
def codigos_respuesta():
    """[(codigo, descripcion)] activos, de la tabla (o la carga inicial si todavía no existe)."""
    try:
        filas = supabase.table("codigos_respuesta").select("*").execute().data or []
    except Exception:
        filas = []
    if not filas:
        return list(A.CODIGOS_RESPUESTA)
    return sorted([(f["codigo"], f["descripcion"]) for f in filas if f.get("activo", True)], key=lambda c: (c[0] < 0, abs(c[0])))


def todos_los_codigos():
    try:
        return supabase.table("codigos_respuesta").select("*").execute().data or []
    except Exception:
        return []


def guardar_codigos(filas):
    for f in filas:
        supabase.table("codigos_respuesta").upsert(
            {"codigo": int(f["codigo"]), "descripcion": str(f["descripcion"]).strip(), "activo": bool(f.get("activo", True))},
            on_conflict="codigo").execute()
    codigos_respuesta.clear()


def pasos_de_ot(ot_id):
    try:
        return supabase.table("ot_pasos").select("*").eq("ot_id", ot_id).execute().data or []
    except Exception:
        return []


def guardar_paso(ot_id, actividad, codigo, observacion, usuario, activo_id):
    fila = {"ot_id": ot_id, "actividad_id": actividad.get("id"), "activo_id": activo_id,
            "descripcion": actividad.get("actividad") or "", "codigo_respuesta": codigo,
            "observacion": (observacion or "").strip() or None, "usuario": usuario}
    return supabase.table("ot_pasos").upsert(fila, on_conflict="ot_id,actividad_id").execute().data


def vincular_correctiva(paso_id, ot_correctiva_id):
    supabase.table("ot_pasos").update({"ot_correctiva_id": ot_correctiva_id}).eq("id", paso_id).execute()
