"""
Etapas de una OT y sus reglas (sin Streamlit ni base de datos: se puede probar sola).

Una OT es el expediente de una reparación. Además del `estado` clásico
(Pendiente / En Ejecucion / Bloqueada / Completada, que siguen usando Mis OTs,
los indicadores y los filtros) tiene una `etapa` que dice en qué paso real está
y a quién se está esperando. Al cambiar la etapa, el estado se ajusta solo.

Camino típico si repara el coordinador:   Nueva → En reparación → En prueba → Cerrada
Camino típico con un tercero:             Nueva → Cotizando → Por aprobar → (Esperando repuesto)
                                          → Programada → En reparación → En prueba → Por facturar → Cerrada
Ninguna etapa es obligatoria: se puede saltar o volver a cualquiera.
"""
import re
from datetime import date, datetime
from urllib.parse import quote

# clave, nombre, estado clásico, color de la etiqueta, a quién se espera por defecto
ETAPAS = [
    ("nueva", "Nueva", "Pendiente", "gray", None),
    ("diagnostico", "Diagnóstico", "En Ejecucion", "blue", None),
    ("cotizando", "Cotizando", "Bloqueada", "orange", "proveedor"),
    ("por_aprobar", "Por aprobar", "Bloqueada", "orange", "Gerencia"),
    ("esperando_repuesto", "Esperando repuesto", "Bloqueada", "orange", "Compras"),
    ("programada", "Programada", "Pendiente", "violet", "proveedor"),
    ("en_reparacion", "En reparación", "En Ejecucion", "blue", None),
    ("en_prueba", "En prueba", "En Ejecucion", "blue", None),
    ("por_facturar", "Por facturar", "Completada", "violet", "proveedor"),
    ("cerrada", "Cerrada", "Completada", "green", None),
    # no se puede hacer con la máquina andando: espera una parada programada (Fase 2). No cuenta como atrasada.
    ("diferida", "Diferida a parada", "Diferida a parada", "violet", None),
]
CLAVES = [e[0] for e in ETAPAS]
NOMBRE = {e[0]: e[1] for e in ETAPAS}
ESTADO_DE = {e[0]: e[2] for e in ETAPAS}
COLOR = {e[0]: e[3] for e in ETAPAS}
ESPERA_DEFECTO = {e[0]: e[4] for e in ETAPAS}
ABIERTAS = [c for c in CLAVES if c != "cerrada"]
MANUALES = [c for c in CLAVES if c != "diferida"]      # «Diferida» solo se pone desde «Diferir a parada»
DE_ESPERA = ("cotizando", "por_aprobar", "esperando_repuesto", "programada", "por_facturar")

RESPONSABLES = {"yo": "Yo", "tercero": "Tercero", "tecnico": "Técnico"}
CAUSAS = ["Desgaste normal", "Falta de lubricación", "Mala operación", "Falla eléctrica", "Falla de control / PLC",
          "Desajuste / alineación", "Material o repuesto defectuoso", "Causa externa", "Otra"]
PRIORIDADES = ["Alta", "Media", "Baja"]


def etapa_de(ot):
    """Etapa actual. Para OTs viejas sin etapa, se deduce del estado."""
    etapa = ot.get("etapa")
    if etapa in NOMBRE:
        return etapa
    return {"Completada": "cerrada", "En Ejecucion": "en_reparacion", "Bloqueada": "esperando_repuesto",
            "Diferida a parada": "diferida"}.get(ot.get("estado"), "nueva")


def esta_abierta(ot):
    return etapa_de(ot) != "cerrada"


def esta_diferida(ot):
    return etapa_de(ot) == "diferida"


def en_curso(ot):
    """Abierta y no diferida a una parada: lo que cuenta para atrasos, backlog e indicadores."""
    return esta_abierta(ot) and not esta_diferida(ot)


def _dt(valor):
    if valor in (None, ""):
        return None
    if isinstance(valor, datetime):
        return valor.replace(tzinfo=None)
    if isinstance(valor, date):
        return datetime(valor.year, valor.month, valor.day)
    try:
        return datetime.fromisoformat(str(valor).replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


def horas_entre(desde, hasta):
    a, b = _dt(desde), _dt(hasta)
    if not a or not b or b < a:
        return 0.0
    return (b - a).total_seconds() / 3600


def dias_en_etapa(ot, ahora):
    desde = _dt(ot.get("etapa_desde")) or _dt(ot.get("fecha_inicio"))
    return max((ahora - desde).days, 0) if desde else 0


def promesa_vencida(ot, hoy):
    f = _dt(ot.get("fecha_prometida"))
    return bool(f) and f.date() < hoy and en_curso(ot)


def es_parada(ot):
    return bool(ot.get("maquina_parada"))


def horas_parada_corriendo(ot, ahora):
    """Horas que la máquina lleva parada (si sigue parada) o que estuvo parada."""
    if es_parada(ot):
        return horas_entre(ot.get("fecha_inicio_parada") or ot.get("fecha_inicio"), ahora)
    return float(ot.get("horas_paro") or 0)


# ------------------------------------------------------------------
# Cambios
# ------------------------------------------------------------------
def patch_parada(ot, parada, ahora):
    """Cambios para marcar o desmarcar la máquina parada, con las fechas reales."""
    if parada and not es_parada(ot):
        return {"maquina_parada": True, "fecha_inicio_parada": ahora.isoformat(), "fecha_fin_parada": None}
    if not parada and es_parada(ot):
        inicio = ot.get("fecha_inicio_parada") or ot.get("fecha_inicio")
        horas = round(float(ot.get("horas_paro") or 0) + horas_entre(inicio, ahora), 2)
        return {"maquina_parada": False, "fecha_fin_parada": ahora.isoformat(), "horas_paro": horas}
    return {}


def patch_etapa(ot, etapa, ahora, esperando_a=None, fecha_prometida=None, motivo=None):
    """Cambios para pasar la OT a otra etapa. Ajusta estado, motivo de bloqueo,
    fechas de fin y la parada (al terminar el trabajo, la máquina vuelve a andar)."""
    if etapa not in NOMBRE:
        raise ValueError(f"Etapa desconocida: {etapa}")
    estado = ESTADO_DE[etapa]
    patch = {"etapa": etapa, "etapa_desde": ahora.isoformat(), "estado": estado}
    espera = esperando_a if esperando_a is not None else ESPERA_DEFECTO[etapa]
    patch["esperando_a"] = espera if etapa in DE_ESPERA else None
    patch["fecha_prometida"] = (fecha_prometida.isoformat() if isinstance(fecha_prometida, date) else fecha_prometida) \
        if etapa in DE_ESPERA else None
    patch["motivo_bloqueo"] = (motivo or f"{NOMBRE[etapa]}" + (f": esperando a {espera}" if espera else "")) \
        if estado == "Bloqueada" else None
    if estado == "Completada":
        if ot.get("estado") != "Completada" or not ot.get("fecha_fin"):
            patch["fecha_fin"] = ahora.isoformat()
        patch.update(patch_parada(ot, False, ahora))
    elif ot.get("estado") == "Completada":
        patch["fecha_fin"] = None                      # se reabrió
    return patch


# ------------------------------------------------------------------
# WhatsApp
# ------------------------------------------------------------------
def telefono_whatsapp(telefono, codigo_pais="595"):
    """'0981 123-456' -> '595981123456'. None si no parece un número."""
    digitos = re.sub(r"\D", "", str(telefono or ""))
    if len(digitos) < 7:
        return None
    if digitos.startswith("00"):
        digitos = digitos[2:]
    elif digitos.startswith("0"):
        digitos = codigo_pais + digitos[1:]
    elif not digitos.startswith(codigo_pais) and len(digitos) <= 9:
        digitos = codigo_pais + digitos
    return digitos


def link_whatsapp(telefono, mensaje):
    numero = telefono_whatsapp(telefono)
    return f"https://wa.me/{numero}?text={quote(mensaje)}" if numero else None
