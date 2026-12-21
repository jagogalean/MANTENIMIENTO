"""
Producción para Ventas: fecha estimada con las demoras de planta, entregas por partes y saldos.

- Una demora (mantenimiento o falta de materia prima) en una máquina de la planilla corre la fecha
  planificada de fin de los pedidos pendientes de esa máquina. Solo cuenta lo que pasa DESPUÉS de la
  publicación de la planilla: si planificación ya movió las fechas al republicar, no se suma dos veces.
- Saldo pendiente de un pedido terminado: grande → pasa al siguiente pedido; chico → se da de baja.
- Saldo listo sin retirar hace más de N días → alerta.

No depende de Streamlit ni de la base: se puede probar solo.
"""
from datetime import datetime, timedelta

from database import produccion_logica as L

CAUSAS = {"mantenimiento": "Mantenimiento", "materia_prima": "Falta de materia prima", "otro": "Otro"}
DECISIONES = {"siguiente_pedido": "Pasa al siguiente pedido", "baja": "Se da de baja"}
PARAMETROS = {"saldo_grande_pct": 10, "saldo_grande_kg": 200, "alerta_saldo_dias": 2}


def _dt(v):
    if isinstance(v, datetime):
        return v.replace(tzinfo=None)
    if not v:
        return None
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


def norm_maquina(texto):
    """«CARNEVALLI 1 (EXT4)» y «Carnevalli 1» -> «carnevalli1»; «RFH9» -> «rfh9»."""
    t = L.normalizar(str(texto or "").split("(")[0])
    return t.replace(" ", "")


def texto_horas(horas):
    """8 -> «8 h»; 72 -> «3 días»; 36 -> «1,5 días»."""
    horas = float(horas or 0)
    if horas < 24:
        return f"{horas:.0f} h" if horas == int(horas) else f"{horas:.1f} h".replace(".", ",")
    dias = horas / 24
    texto = f"{dias:.0f}" if abs(dias - round(dias)) < 0.05 else f"{dias:.1f}".replace(".", ",")
    return f"{texto} día" + ("" if texto == "1" else "s")


# ----------------------------------------------------------------
# Demoras
# ----------------------------------------------------------------
def horas_demora(d, ahora):
    """Cerrada: lo que duró. Abierta: lo estimado, o lo que ya lleva si se pasó."""
    inicio, fin = _dt(d.get("inicio")), _dt(d.get("fin"))
    if inicio is None:
        return 0.0
    if fin is not None:
        return max((fin - inicio).total_seconds() / 3600, 0.0)
    return max(float(d.get("horas_estimadas") or 0), (ahora - inicio).total_seconds() / 3600)


def horas_desde(d, desde, ahora):
    """Parte de la demora posterior a «desde» (la publicación de la planilla)."""
    inicio = _dt(d.get("inicio"))
    if inicio is None:
        return 0.0
    fin = inicio + timedelta(hours=horas_demora(d, ahora))
    corte = max(inicio, desde) if desde else inicio
    return max((fin - corte).total_seconds() / 3600, 0.0)


def afecta(d, r):
    if d.get("pedido"):
        return d["pedido"] == r.get("clave")
    return bool(r.get("maquina")) and norm_maquina(d.get("maquina")) == norm_maquina(r.get("maquina"))


def ajuste(r, demoras, publicado_en, ahora):
    """Fecha estimada de fin del pedido con las demoras de su máquina (o del pedido).
    Devuelve {horas, por_causa {causa: horas}, fin_estimado, demoras, riesgo} o None si no corresponde."""
    if r.get("estado") == L.TERMINADO or r.get("fin") is None:
        return None
    desde = _dt(publicado_en)
    total, por_causa, aplicadas = 0.0, {}, []
    for d in demoras:
        inicio = _dt(d.get("inicio"))
        if inicio is None or not afecta(d, r) or inicio >= r["fin"]:
            continue                                   # empezó después del fin planificado: no lo corre
        h = horas_desde(d, desde, ahora)
        if h <= 0:
            continue
        total += h
        por_causa[d.get("causa") or "otro"] = por_causa.get(d.get("causa") or "otro", 0.0) + h
        aplicadas.append({**d, "horas_aplicadas": round(h, 1), "abierta": not d.get("fin")})
    if not aplicadas:
        return None
    fin_estimado = r["fin"] + timedelta(hours=total)
    comprometida = r.get("comprometida")
    return {"horas": round(total, 1), "por_causa": por_causa, "fin_estimado": fin_estimado, "demoras": aplicadas,
            "riesgo": bool(comprometida and fin_estimado.date() > comprometida.date())}


def dias_planificados(r):
    if r.get("inicio") and r.get("fin"):
        return round(max((r["fin"] - r["inicio"]).total_seconds(), 0) / 86400, 1)
    return None


def texto_ajuste(a):
    """«+3 días por mantenimiento · +5 días por falta de materia prima»."""
    return " · ".join(f"+{texto_horas(h)} por {CAUSAS.get(c, c).lower()}" for c, h in a["por_causa"].items())


# ----------------------------------------------------------------
# Entregas y saldos
# ----------------------------------------------------------------
def entrega_parcial(r):
    """Se va llevando por partes: ya retiró algo pero no todo lo pedido."""
    entregado, solicitado = r.get("entregado") or 0, r.get("solicitado") or 0
    return entregado > 0 and solicitado > 0 and entregado < solicitado * 0.98


def saldo_pendiente(r, filas, parametros=None):
    """Pedido terminado que quedó con kg sin producir: sugerencia de qué hacer con el saldo."""
    p = {**PARAMETROS, **(parametros or {})}
    if r.get("estado") != L.TERMINADO or (r.get("pendiente") or 0) <= 0:
        return None
    kg = r["pendiente"]
    grande = kg >= float(p["saldo_grande_kg"]) or (r.get("solicitado") and kg >= r["solicitado"] * float(p["saldo_grande_pct"]) / 100)
    siguiente = None
    if grande:
        candidatos = [x for x in filas if x.get("estado") != L.TERMINADO and x.get("clave") != r.get("clave")
                      and L.normalizar(x.get("cliente")) == L.normalizar(r.get("cliente"))
                      and L.normalizar(x.get("codigo")) == L.normalizar(r.get("codigo"))]
        candidatos.sort(key=lambda x: x.get("inicio") or x.get("fin") or datetime.max)
        siguiente = candidatos[0] if candidatos else None
    return {"kg": kg, "grande": bool(grande), "sugerencia": "siguiente_pedido" if grande else "baja", "siguiente": siguiente}


def alerta_saldo(r, ahora, parametros=None):
    """Días que el saldo listo lleva sin retirarse (si pasa el límite), o None."""
    p = {**PARAMETROS, **(parametros or {})}
    if (r.get("disponible") or 0) <= 0:
        return None
    referencias = [d for d in (r.get("fin_real"), r.get("fecha_envio")) if d]
    if not referencias and r.get("estado") == L.TERMINADO:
        referencias = [r.get("fin")] if r.get("fin") else []
    if not referencias:
        return None
    dias = (ahora.date() - max(referencias).date()).days
    return dias if dias > float(p["alerta_saldo_dias"]) else None
