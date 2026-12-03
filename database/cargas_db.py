"""Cargas de planillas (automáticas desde CargaPlanillas.exe o manuales desde la app). Ver sql/06."""
from datetime import timedelta

import streamlit as st

from database.conection import supabase

DIAS_ACTIVA = 7          # si hubo carga automática en estos días, la carga a mano de turnos se apaga (el Excel manda)


@st.cache_data(ttl=60, show_spinner=False)
def ultima(planilla, solo_automaticas=True):
    q = supabase.table("cargas_automaticas").select("*").eq("planilla", planilla)
    if solo_automaticas:
        q = q.eq("automatica", True)
    try:
        filas = q.order("creado_en", desc=True).limit(1).execute().data
    except Exception:
        return None                    # la tabla todavía no existe: la app sigue funcionando
    return filas[0] if filas else None


def automatica_activa(planilla, ahora):
    """True si CargaPlanillas.exe subió esta planilla en los últimos días."""
    from views import ui
    c = ultima(planilla)
    cuando = ui.a_datetime(c.get("creado_en")) if c else None
    if cuando and cuando.tzinfo is None:
        cuando = cuando - timedelta(hours=3)          # la base guarda UTC; ahora es hora de Paraguay
    return bool(cuando) and (ahora - cuando) <= timedelta(days=DIAS_ACTIVA)


def registrar(planilla, archivo, hash_, resultado, automatica=False):
    supabase.rpc("planillas_registrar_carga", {"p_planilla": planilla, "p_archivo": archivo, "p_hash": hash_,
                                               "p_resultado": resultado, "p_equipo": "App", "p_automatica": automatica}).execute()
    ultima.clear()


def texto_ultima(planilla):
    """«Última carga automática: 03/12/2026 14:32 · Luis Caballero (PC-LUIS) · 2 actualizados» o None."""
    from views import ui
    c = ultima(planilla)
    if not c:
        return None
    try:
        from datetime import datetime
        from zoneinfo import ZoneInfo
        cuando = datetime.fromisoformat(str(c["creado_en"]).replace("Z", "+00:00")).astimezone(ZoneInfo("America/Asuncion"))
        cuando = cuando.strftime("%d/%m/%Y %H:%M")
    except Exception:
        cuando = ui.fecha_corta(c.get("creado_en"))
    r = c.get("resultado") or {}
    if planilla == "productividad":
        detalle = f"{r.get('creados', 0)} nuevos · {r.get('actualizados', 0)} actualizados"
        if r.get("errores"):
            detalle += f" · {r['errores']} con error"
    else:
        detalle = f"{r.get('pedidos', 0)} pedidos · {r.get('desarrollos', 0)} desarrollos"
    quien = c.get("cargado_por") or ""
    if c.get("equipo"):
        quien += f" ({c['equipo']})"
    return f"Última carga automática: {cuando} · {quien} · {detalle}"


# ------------------------------------------------------------------
# Planillas que sube el script de PowerShell (ver database/planillas_entrantes.py)
# ------------------------------------------------------------------
@st.cache_data(ttl=60, show_spinner=False)
def hay_recibidas():
    from database import planillas_entrantes
    try:
        return len(planillas_entrantes.pendientes(supabase))
    except Exception:
        return 0                       # sin la función todavía (sql/07 sin correr): la app sigue igual


def procesar_recibidas():
    """Procesa lo que llegó. Devuelve True si se guardó algo nuevo."""
    from database import planillas_entrantes
    resultado = planillas_entrantes.procesar(supabase)
    hay_recibidas.clear()
    ultima.clear()
    return any(r.get("estado") == "subida" for r in resultado.values())
