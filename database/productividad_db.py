"""
Acceso a datos de Productividad (catálogos, registros por turno, setups, paradas y rechazos).
Usa el mismo cliente de Supabase que el resto de la app (database.conection).
"""
from database.conection import supabase

LOTE = 150          # cuántos registros se consultan por vez (para no armar direcciones web demasiado largas)


# ----------------------------------------------------------------
# Catálogos
# ----------------------------------------------------------------
def listar_catalogo():
    return supabase.table("prod_catalogos").select("*").order("tipo").order("orden").order("id").execute().data


def insertar_catalogo(data: dict):
    return supabase.table("prod_catalogos").insert(data).execute().data[0]


def actualizar_catalogo(item_id, patch: dict):
    return supabase.table("prod_catalogos").update(patch).eq("id", item_id).execute().data


def listar_familias():
    return supabase.table("prod_familias").select("*").order("id").execute().data


def insertar_familia(data: dict):
    return supabase.table("prod_familias").insert(data).execute().data[0]


def actualizar_familia(familia_id, patch: dict):
    return supabase.table("prod_familias").update(patch).eq("id", familia_id).execute().data


# ----------------------------------------------------------------
# Registros
# ----------------------------------------------------------------
def listar_turnos(desde=None, hasta=None):
    q = supabase.table("prod_turnos").select("*")
    if desde:
        q = q.gte("fecha", desde.isoformat())
    if hasta:
        q = q.lte("fecha", hasta.isoformat())
    return q.order("fecha", desc=True).order("hora_inicio", desc=True).execute().data


def _hijos(tabla, turno_ids):
    filas = []
    for i in range(0, len(turno_ids), LOTE):
        lote = turno_ids[i:i + LOTE]
        filas += supabase.table(tabla).select("*").in_("turno_id", lote).order("inicio" if tabla != "prod_rechazos" else "id").execute().data
    return filas


def listar_todo(desde=None, hasta=None):
    """Registros del período con sus setups, paradas y rechazos: (turnos, setups, paradas, rechazos)."""
    turnos = listar_turnos(desde, hasta)
    ids = [t["id"] for t in turnos]
    if not ids:
        return turnos, [], [], []
    return turnos, _hijos("prod_setups", ids), _hijos("prod_paradas", ids), _hijos("prod_rechazos", ids)


def construir_payload(turno, evaluacion, rechazos, usuario, turno_id=None):
    """Arma lo que recibe prod_guardar_turno (la lógica vive en database/planillas_auto.py, compartida con la carga automática)."""
    from database.planillas_auto import payload_turno
    return payload_turno(turno, evaluacion, rechazos, (usuario or {}).get("nombre"), turno_id)


def guardar_turno(payload):
    """Crea o actualiza un registro completo (con sus setups, paradas y rechazos) de una sola vez. Devuelve su id."""
    return supabase.rpc("prod_guardar_turno", {"p": payload}).execute().data


def guardar_horas_planificadas(turno_id, horas):
    """La función prod_guardar_turno no conoce esta columna (es nueva): se guarda aparte. Ver sql/productividad_planilla.sql."""
    if isinstance(turno_id, list):
        turno_id = turno_id[0] if turno_id else None
    if isinstance(turno_id, dict):
        turno_id = turno_id.get("id") or next(iter(turno_id.values()), None)
    if turno_id is None:
        return None
    return supabase.table("prod_turnos").update({"horas_planificadas": horas}).eq("id", turno_id).execute().data


def borrar_turno(turno_id):
    return supabase.table("prod_turnos").delete().eq("id", turno_id).execute().data
