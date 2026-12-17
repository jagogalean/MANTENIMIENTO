"""
Vista de campo contra la base (sql/14_vista_campo.sql): sesión persistente del celular, tiempos de trabajo
de la OT y resultado de los trabajos de la parada. Lo demás (OTs, stock, paradas, fallas) usa los módulos
de siempre.
"""
import hashlib
import logging
import secrets
from datetime import datetime, timedelta, timezone

import streamlit as st

from database.conection import supabase

log = logging.getLogger(__name__)
DIAS_SESION = 60


class ErrorCampo(Exception):
    pass


def _mensaje(e):
    texto = getattr(e, "message", None) or (e.args[0].get("message") if e.args and isinstance(e.args[0], dict) else None) or str(e)
    if "rpc_ot_tiempo" in str(texto) and ("does not exist" in str(texto) or "Could not find" in str(texto)):
        return "Falta aplicar sql/14_vista_campo.sql para registrar las horas."
    return str(texto)


def _ahora():
    return datetime.now(timezone.utc)


# ------------------------------------------------------------------
# Sesión persistente (el token queda en una cookie del celular; acá solo su hash)
# ------------------------------------------------------------------
def hash_token(token):
    return hashlib.sha256(str(token).encode()).hexdigest()


def crear_sesion(usuario_id, agente=None, dias=DIAS_SESION):
    """Devuelve el token para la cookie, o None si la tabla todavía no existe."""
    token = secrets.token_urlsafe(32)
    try:
        supabase.table("sesiones_app").insert({
            "token_hash": hash_token(token), "usuario_id": str(usuario_id),
            "expira_en": (_ahora() + timedelta(days=dias)).isoformat(), "agente": (agente or "")[:200] or None,
        }).execute()
    except Exception as e:
        log.warning("No se pudo guardar la sesión persistente: %s", e)
        return None
    return token


def validar_sesion(token, dias=DIAS_SESION):
    """usuario_id de un token vigente (y estira el vencimiento), o None."""
    if not token or len(str(token)) < 20:
        return None
    try:
        filas = supabase.table("sesiones_app").select("*").eq("token_hash", hash_token(token)).execute().data or []
    except Exception as e:
        log.warning("No se pudo validar la sesión persistente: %s", e)
        return None
    if not filas:
        return None
    fila = filas[0]
    try:
        expira = datetime.fromisoformat(str(fila["expira_en"]).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if expira.tzinfo is None:
        expira = expira.replace(tzinfo=timezone.utc)
    if expira <= _ahora():
        cerrar_sesion(token)
        return None
    try:
        supabase.table("sesiones_app").update({"ultimo_uso": _ahora().isoformat(),
                                               "expira_en": (_ahora() + timedelta(days=dias)).isoformat()}) \
            .eq("token_hash", hash_token(token)).execute()
    except Exception:
        pass
    return fila["usuario_id"]


def cerrar_sesion(token):
    if not token:
        return
    try:
        supabase.table("sesiones_app").delete().eq("token_hash", hash_token(token)).execute()
    except Exception as e:
        log.warning("No se pudo borrar la sesión persistente: %s", e)


# ------------------------------------------------------------------
# Tiempos de trabajo
# ------------------------------------------------------------------
def tiempo(ot_id, accion, usuario, tecnico_id=None, momento=None):
    """accion: iniciar | pausar | terminar. Devuelve {abierto, horas, tramos}.
    La hora va como la guarda el resto de la app (hora de Asunción sin zona)."""
    if momento is None:
        from database import ots_servicio as S
        momento = S._ahora()
    try:
        r = supabase.rpc("rpc_ot_tiempo", {"p_ot_id": ot_id, "p_accion": accion, "p_usuario": usuario,
                                            "p_tecnico_id": tecnico_id,
                                            "p_momento": momento.isoformat()}).execute().data
    except Exception as e:
        raise ErrorCampo(_mensaje(e)) from e
    tramos.clear()
    return r or {}


@st.cache_data(ttl=20, show_spinner=False)
def tramos(ot_id):
    try:
        return supabase.table("ot_tiempos").select("*").eq("ot_id", ot_id).order("inicio").execute().data or []
    except Exception:
        return []


# ------------------------------------------------------------------
# Parada en curso: OK / No realizado con usuario, hora, comentario y foto
# ------------------------------------------------------------------
def marcar_trabajo(item_id, realizado, usuario, comentario=None, foto_path=None):
    from database import paradas_db as D
    patch = {"estado": "Realizado" if realizado else "No realizado"}
    if comentario is not None:
        patch["comentarios"] = comentario.strip() or None
    extra = {"ok_usuario": usuario, "ok_en": _ahora().isoformat()}
    if foto_path:
        extra["foto_path"] = foto_path
    try:
        supabase.table("parada_items").update({**patch, **extra}).eq("id", item_id).execute()
    except Exception as e:
        if any(c in str(e) for c in extra):              # todavía sin sql/14: se guarda sin quién / foto
            try:
                supabase.table("parada_items").update(patch).eq("id", item_id).execute()
            except Exception as e2:
                raise ErrorCampo(_mensaje(e2)) from e2
        else:
            raise ErrorCampo(_mensaje(e)) from e
    D.items.clear()


def subir_foto_parada(parada_id, item_id, contenido, content_type):
    from database import ots_servicio as S
    ruta = f"paradas/{parada_id}/{item_id}_{_ahora():%Y%m%d_%H%M%S}.jpg"
    supabase.storage.from_(S.BUCKET).upload(ruta, contenido, {"content-type": content_type or "image/jpeg"})
    return ruta
