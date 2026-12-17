"""
TNP contra la base (sql/13_tnp.sql). Importar, mapear causas y crear OTs desde el plan van por funciones atómicas.
"""
import logging

import streamlit as st

from database.conection import supabase

log = logging.getLogger(__name__)
PAGINA = 1000


class ErrorTNP(Exception):
    pass


def _mensaje(e):
    texto = getattr(e, "message", None) or (e.args[0].get("message") if e.args and isinstance(e.args[0], dict) else None) or str(e)
    return str(texto)


def _rpc(nombre, params):
    try:
        return supabase.rpc(nombre, params).execute().data
    except Exception as e:
        raise ErrorTNP(_mensaje(e)) from e


def _todo(tabla, orden="id", filtros=None):
    filas, desde = [], 0
    while True:
        q = supabase.table(tabla).select("*")
        for col, val in (filtros or {}).items():
            q = q.eq(col, val)
        lote = q.order(orden).range(desde, desde + PAGINA - 1).execute().data or []
        filas += lote
        if len(lote) < PAGINA:
            return filas
        desde += PAGINA


# ------------------------------------------------------------------
# Lectura
# ------------------------------------------------------------------
@st.cache_data(ttl=120, show_spinner=False)
def registro(desde=None, hasta=None):
    """Paradas del registro, opcionalmente entre dos fechas (date)."""
    filas, n = [], 0
    while True:
        q = supabase.table("registro_paradas").select("*")
        if desde:
            q = q.gte("inicio", f"{desde:%Y-%m-%d} 00:00:00")
        if hasta:
            q = q.lte("inicio", f"{hasta:%Y-%m-%d} 23:59:59")
        lote = q.order("inicio").range(n, n + PAGINA - 1).execute().data or []
        filas += lote
        if len(lote) < PAGINA:
            return filas
        n += PAGINA


@st.cache_data(ttl=120, show_spinner=False)
def ids_cargados(codigos):
    """De una lista de códigos de evento, cuáles ya están en la base (para la vista previa)."""
    salida = set()
    codigos = list(codigos)
    for i in range(0, len(codigos), 300):
        lote = supabase.table("registro_paradas").select("codigo_evento").in_("codigo_evento", codigos[i:i + 300]).execute().data
        salida |= {f["codigo_evento"] for f in lote or []}
    return salida


@st.cache_data(ttl=120, show_spinner=False)
def mapeos():
    return _todo("mapeo_causas_tnp")


@st.cache_data(ttl=120, show_spinner=False)
def objetivos():
    return _todo("objetivos_tnp")


@st.cache_data(ttl=120, show_spinner=False)
def anios_anteriores():
    return _todo("tnp_anios_anteriores")


@st.cache_data(ttl=60, show_spinner=False)
def acciones():
    return _todo("acciones_tnp")


def refrescar():
    for f in (registro, ids_cargados, mapeos, objetivos, anios_anteriores, acciones):
        f.clear()


# ------------------------------------------------------------------
# Operaciones
# ------------------------------------------------------------------
def importar(filas_rpc, archivo=None, usuario=None, lote=500):
    """Upsert por código de evento, en lotes. Devuelve {nuevos, actualizados, total}."""
    total = {"nuevos": 0, "actualizados": 0, "total": 0}
    for i in range(0, len(filas_rpc), lote):
        r = _rpc("rpc_tnp_importar", {"p_filas": filas_rpc[i:i + lote], "p_archivo": archivo, "p_usuario": usuario}) or {}
        for k in total:
            total[k] += int(r.get(k) or 0)
    refrescar()
    return total


def guardar_mapeo(maquina, codigo, subcodigo, activo_id, usuario=None):
    r = _rpc("rpc_tnp_guardar_mapeo", {"p_maquina": maquina, "p_codigo": codigo or None, "p_subcodigo": subcodigo or None,
                                        "p_activo_id": activo_id, "p_usuario": usuario}) or {}
    refrescar()
    return r


def guardar_objetivo(linea, anio, mes, horas):
    existente = [o for o in objetivos() if str(o["linea"]).lower() == str(linea).lower()
                 and int(o["anio"]) == int(anio) and int(o["mes"]) == int(mes)]
    try:
        if horas is None:
            for o in existente:
                supabase.table("objetivos_tnp").delete().eq("id", o["id"]).execute()
        elif existente:
            supabase.table("objetivos_tnp").update({"horas": float(horas)}).eq("id", existente[0]["id"]).execute()
        else:
            supabase.table("objetivos_tnp").insert({"linea": linea, "anio": int(anio), "mes": int(mes),
                                                    "horas": float(horas)}).execute()
    except Exception as e:
        raise ErrorTNP(_mensaje(e)) from e
    objetivos.clear()


def guardar_anio_anterior(linea, anio, horas):
    existente = [a for a in anios_anteriores() if str(a["linea"]).lower() == str(linea).lower() and int(a["anio"]) == int(anio)]
    try:
        if horas is None:
            for a in existente:
                supabase.table("tnp_anios_anteriores").delete().eq("id", a["id"]).execute()
        elif existente:
            supabase.table("tnp_anios_anteriores").update({"horas": float(horas)}).eq("id", existente[0]["id"]).execute()
        else:
            supabase.table("tnp_anios_anteriores").insert({"linea": linea, "anio": int(anio), "horas": float(horas)}).execute()
    except Exception as e:
        raise ErrorTNP(_mensaje(e)) from e
    anios_anteriores.clear()


CAMPOS_ACCION = ("linea", "anio", "mes", "codigo", "subcodigo", "activo_id", "issue", "accion", "responsable",
                 "fecha_compromiso", "estado")


def guardar_accion(datos, accion_id=None, usuario=None):
    fila = {k: datos.get(k) for k in CAMPOS_ACCION if k in datos}
    if fila.get("fecha_compromiso") is not None and hasattr(fila["fecha_compromiso"], "isoformat"):
        fila["fecha_compromiso"] = fila["fecha_compromiso"].isoformat()
    if not (fila.get("issue") or "").strip() and accion_id is None:
        raise ErrorTNP("Falta el issue (qué problema se ataca).")
    try:
        if accion_id is None:
            fila["creado_por"] = usuario
            r = supabase.table("acciones_tnp").insert(fila).execute().data
        else:
            r = supabase.table("acciones_tnp").update(fila).eq("id", accion_id).execute().data
    except Exception as e:
        raise ErrorTNP(_mensaje(e)) from e
    acciones.clear()
    return (r or [None])[0]


def borrar_accion(accion_id):
    try:
        supabase.table("acciones_tnp").delete().eq("id", accion_id).execute()
    except Exception as e:
        raise ErrorTNP(_mensaje(e)) from e
    acciones.clear()


def accion_crear_ot(accion_id, usuario=None, activo_id=None):
    r = _rpc("rpc_tnp_accion_crear_ot", {"p_accion_id": accion_id, "p_usuario": usuario, "p_activo_id": activo_id}) or {}
    acciones.clear()
    return r


def vincular_parada(accion_id, parada_item_id):
    try:
        supabase.table("acciones_tnp").update({"parada_item_id": parada_item_id}).eq("id", accion_id).execute()
    except Exception as e:
        raise ErrorTNP(_mensaje(e)) from e
    acciones.clear()
