"""Planilla de producción publicada para Ventas (tabla produccion_planillas; ver sql/produccion.sql)."""
import streamlit as st

from database.conection import supabase

TABLA = "produccion_planillas"


def publicar(datos, archivo, usuario):
    """Guarda una nueva versión de la planilla. Ventas siempre ve la última."""
    from database.planillas_auto import fila_planificacion
    supabase.table(TABLA).insert(fila_planificacion(datos, archivo, usuario)).execute()
    ultima.clear()
    historial.clear()
    versiones.clear()


@st.cache_data(ttl=60, show_spinner=False)
def ultima():
    r = supabase.table(TABLA).select("*").order("id", desc=True).limit(1).execute()
    return (r.data or [None])[0]


@st.cache_data(ttl=60, show_spinner=False)
def versiones():
    """id y fecha de cada planilla publicada (para saber qué fecha tenía un pedido cuando se cargó una demora)."""
    try:
        return supabase.table(TABLA).select("id, creado_en").order("id").execute().data or []
    except Exception:
        return []


@st.cache_data(ttl=3600, show_spinner=False)
def version(planilla_id):
    try:
        r = supabase.table(TABLA).select("*").eq("id", planilla_id).limit(1).execute()
    except Exception:
        return None
    return (r.data or [None])[0]


@st.cache_data(ttl=60, show_spinner=False)
def historial(cantidad=15):
    r = (supabase.table(TABLA).select("id, creado_en, archivo, cargado_por, resumen")
         .order("id", desc=True).limit(cantidad).execute())
    return sorted(r.data or [], key=lambda x: x.get("id") or 0, reverse=True)


# ----------------------------------------------------------------
# Demoras, saldos y parámetros (sql/15_produccion_demoras.sql)
# ----------------------------------------------------------------
class ErrorProduccion(Exception):
    pass


def _mensaje(e):
    texto = str(getattr(e, "message", None) or (e.args[0].get("message") if e.args and isinstance(e.args[0], dict) else e))
    if any(t in texto for t in ("tipos_demora", "demoras_produccion", "saldos_produccion", "parametros_produccion")) \
            and ("does not exist" in texto or "Could not find" in texto or "schema cache" in texto):
        return "Falta aplicar sql/15_produccion_demoras.sql en Supabase."
    return texto


def _ahora():
    from database.ots_servicio import _ahora as ahora_local
    return ahora_local()


def _limpiar():
    tipos_demora.clear()
    demoras.clear()
    saldos.clear()
    parametros.clear()


@st.cache_data(ttl=60, show_spinner=False)
def tipos_demora(solo_activos=True):
    try:
        q = supabase.table("tipos_demora").select("*").order("orden")
        filas = q.execute().data or []
    except Exception:
        return []
    return [t for t in filas if t.get("activo") is not False] if solo_activos else filas


@st.cache_data(ttl=60, show_spinner=False)
def demoras(dias=90):
    """Abiertas y las cerradas de los últimos «dias»."""
    from datetime import timedelta
    try:
        filas = supabase.table("demoras_produccion").select("*").order("inicio", desc=True).execute().data or []
    except Exception:
        return []
    limite = (_ahora() - timedelta(days=dias)).isoformat()
    return [d for d in filas if not d.get("fin") or str(d.get("fin")) >= limite]


@st.cache_data(ttl=60, show_spinner=False)
def saldos():
    try:
        return {s["clave"]: s for s in supabase.table("saldos_produccion").select("*").execute().data or []}
    except Exception:
        return {}


@st.cache_data(ttl=300, show_spinner=False)
def parametros():
    from database.produccion_demoras import PARAMETROS
    try:
        filas = supabase.table("parametros_produccion").select("*").execute().data or []
    except Exception:
        filas = []
    return {**PARAMETROS, **{f["clave"]: float(f["valor"]) for f in filas}}


def crear_demora(maquina, tipo, horas, usuario, inicio=None, pedido=None, ot_id=None, nota=None):
    """tipo: fila de tipos_demora. inicio: hora local (por defecto, ahora)."""
    fila = {"maquina": str(maquina).strip(), "tipo_id": tipo.get("id"), "causa": tipo.get("causa") or "otro",
            "horas_estimadas": float(horas), "inicio": (inicio or _ahora()).isoformat(), "pedido": pedido or None,
            "ot_id": ot_id, "nota": (nota or "").strip() or None, "creado_por": usuario}
    try:
        supabase.table("demoras_produccion").insert(fila).execute()
    except Exception as e:
        raise ErrorProduccion(_mensaje(e)) from e
    _limpiar()


def cerrar_demora(demora_id, usuario, fin=None):
    try:
        supabase.table("demoras_produccion").update({"fin": (fin or _ahora()).isoformat(), "cerrado_por": usuario}) \
            .eq("id", demora_id).execute()
    except Exception as e:
        raise ErrorProduccion(_mensaje(e)) from e
    _limpiar()


def borrar_demora(demora_id):
    try:
        supabase.table("demoras_produccion").delete().eq("id", demora_id).execute()
    except Exception as e:
        raise ErrorProduccion(_mensaje(e)) from e
    _limpiar()


def decidir_saldo(clave, decision, kg, usuario, destino=None, nota=None):
    fila = {"clave": clave, "decision": decision, "kg": float(kg or 0), "destino": destino, "nota": (nota or "").strip() or None,
            "usuario": usuario, "creado_en": _ahora().isoformat()}
    try:
        supabase.table("saldos_produccion").upsert(fila, on_conflict="clave").execute()
    except Exception as e:
        raise ErrorProduccion(_mensaje(e)) from e
    _limpiar()


def deshacer_saldo(clave):
    try:
        supabase.table("saldos_produccion").delete().eq("clave", clave).execute()
    except Exception as e:
        raise ErrorProduccion(_mensaje(e)) from e
    _limpiar()


def guardar_tipo_demora(fila):
    datos = {k: fila.get(k) for k in ("nombre", "causa", "horas", "orden", "activo") if k in fila}
    try:
        if fila.get("id"):
            supabase.table("tipos_demora").update(datos).eq("id", fila["id"]).execute()
        else:
            supabase.table("tipos_demora").insert(datos).execute()
    except Exception as e:
        raise ErrorProduccion(_mensaje(e)) from e
    _limpiar()


def guardar_parametro(clave, valor):
    try:
        supabase.table("parametros_produccion").upsert({"clave": clave, "valor": float(valor)}, on_conflict="clave").execute()
    except Exception as e:
        raise ErrorProduccion(_mensaje(e)) from e
    _limpiar()
