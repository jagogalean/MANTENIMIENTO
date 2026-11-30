"""
Indicadores de mantenimiento y costos, en UN solo lugar.

Sin Streamlit ni base de datos: recibe listas de dicts (OTs, máquinas, consumos,
repuestos) y devuelve números, así se puede probar sola (tests/test_indicadores.py).

Definiciones (todas sobre un período [desde, hasta)):
- Horas del período = horas calendario del período × cantidad de máquinas
  (la planta trabaja 24 h; si algún día hace falta, se puede pasar otro valor).
- Falla = OT correctiva abierta dentro del período.
- Horas de paro = suma de `horas_paro` de las OTs abiertas dentro del período.
- Disponibilidad = 1 − horas de paro / horas del período.
- MTBF = (horas del período − horas de paro) / cantidad de fallas.
- MTTR = promedio de horas de paro de las correctivas cerradas en el período
  que tienen la parada cargada (tiempo con la máquina detenida).
- Tiempo de resolución = promedio desde que se abrió hasta que se cerró la OT
  correctiva (incluye esperas de cotización, aprobación, repuestos...).

Costo de una OT = mano de obra + repuestos consumidos + terceros (factura + flete).
El lucro cesante (costo de la parada para producción) se informa APARTE: no es
gasto de mantenimiento.
"""
from datetime import date, datetime


# ------------------------------------------------------------------
# Utilidades
# ------------------------------------------------------------------
def a_datetime(valor):
    """'2026-11-20', '2026-11-20T08:00:00', date o datetime -> datetime sin zona. None si no se puede leer."""
    if valor in (None, ""):
        return None
    if isinstance(valor, datetime):
        return valor.replace(tzinfo=None)
    if isinstance(valor, date):
        return datetime(valor.year, valor.month, valor.day)
    try:
        return datetime.fromisoformat(str(valor).replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        try:
            return datetime.strptime(str(valor)[:10], "%Y-%m-%d")
        except ValueError:
            return None


def _num(valor):
    try:
        n = float(valor or 0)
    except (TypeError, ValueError):
        return 0.0
    return n if n == n else 0.0  # descarta NaN


def _en_periodo(valor, desde, hasta):
    d = a_datetime(valor)
    return d is not None and a_datetime(desde) <= d < a_datetime(hasta)


def _promedio(valores):
    valores = [v for v in valores if v is not None]
    return sum(valores) / len(valores) if valores else None


def es_correctiva(ot):
    return ot.get("tipo_mantenimiento") == "Correctivo"


def es_cerrada(ot):
    return ot.get("estado") == "Completada"


def periodo_mes(dia):
    """(primer día del mes, primer día del mes siguiente) para la fecha dada."""
    inicio = date(dia.year, dia.month, 1)
    fin = date(dia.year + (dia.month == 12), dia.month % 12 + 1, 1)
    return inicio, fin


def periodo_anio(dia):
    return date(dia.year, 1, 1), date(dia.year + 1, 1, 1)


# ------------------------------------------------------------------
# Confiabilidad
# ------------------------------------------------------------------
def kpis_periodo(maquinas, ots, desde, hasta, maquina_id=None):
    """KPIs de confiabilidad del período. Con maquina_id, solo de esa máquina.

    Devuelve un dict con: horas_periodo, horas_paro, fallas, disponibilidad (%),
    mtbf (h), mttr (h), tiempo_resolucion (h). Los que no se pueden calcular valen None.
    """
    if maquina_id is not None:
        ots = [o for o in ots if o.get("maquina_id") == maquina_id]
        cantidad = 1
    else:
        cantidad = len(maquinas)
    horas_calendario = max((a_datetime(hasta) - a_datetime(desde)).total_seconds() / 3600, 0)
    horas_periodo = horas_calendario * cantidad

    del_periodo = [o for o in ots if _en_periodo(o.get("fecha_inicio"), desde, hasta)]
    horas_paro = sum(_num(o.get("horas_paro")) for o in del_periodo)
    fallas = len([o for o in del_periodo if es_correctiva(o)])

    cerradas = [o for o in ots if es_correctiva(o) and es_cerrada(o) and _en_periodo(o.get("fecha_fin"), desde, hasta)]
    mttr = _promedio([_num(o.get("horas_paro")) for o in cerradas if _num(o.get("horas_paro")) > 0])
    resolucion = []
    for o in cerradas:
        ini, fin = a_datetime(o.get("fecha_inicio")), a_datetime(o.get("fecha_fin"))
        if ini and fin and fin >= ini:
            resolucion.append((fin - ini).total_seconds() / 3600)

    if horas_periodo > 0:
        operado = max(horas_periodo - horas_paro, 0)
        disponibilidad = round(100 * operado / horas_periodo, 1)
        mtbf = round(operado / fallas, 1) if fallas else None
    else:
        disponibilidad, mtbf = None, None

    return {
        "horas_periodo": round(horas_periodo, 1),
        "horas_paro": round(horas_paro, 1),
        "fallas": fallas,
        "disponibilidad": disponibilidad,
        "mtbf": mtbf,
        "mttr": round(mttr, 1) if mttr is not None else None,
        "tiempo_resolucion": round(_promedio(resolucion), 1) if resolucion else None,
    }


# ------------------------------------------------------------------
# Costos
# ------------------------------------------------------------------
def costo_repuestos_por_ot(ot_repuestos, repuestos):
    """{ot_id: costo de los repuestos consumidos}. Usa el costo guardado en el consumo
    (`costo_unitario`) si existe; si no, el costo actual del repuesto."""
    costo_actual = {r.get("id"): _num(r.get("costo_unitario")) for r in repuestos}
    resultado = {}
    for c in ot_repuestos:
        unitario = _num(c.get("costo_unitario")) or costo_actual.get(c.get("repuesto_id"), 0.0)
        resultado[c.get("ot_id")] = resultado.get(c.get("ot_id"), 0.0) + _num(c.get("cantidad_usada")) * unitario
    return resultado


def costo_ot(ot, repuestos_por_ot):
    """Desglose del costo de mantenimiento de una OT (sin lucro cesante)."""
    mano_obra = _num(ot.get("costo_mano_obra"))
    rep = _num(repuestos_por_ot.get(ot.get("id")))
    terceros = _num(ot.get("costo_factura_tercero")) + _num(ot.get("costo_flete_logistica"))
    return {
        "mano_obra": mano_obra,
        "repuestos": rep,
        "terceros": terceros,
        "total": mano_obra + rep + terceros,
        "lucro_cesante": _num(ot.get("costo_lucro_cesante")),
    }


def costos_por_maquina(maquinas, ots, ot_repuestos, repuestos):
    """Una fila por máquina con OTs, costos (mano de obra, repuestos, terceros, total),
    lucro cesante y horas de paro. Ordenado de mayor a menor costo total."""
    nombres = {m.get("id"): m.get("nombre") for m in maquinas}
    por_ot = costo_repuestos_por_ot(ot_repuestos, repuestos)
    filas = {}
    for o in ots:
        mid = o.get("maquina_id")
        fila = filas.setdefault(mid, {"maquina_id": mid, "nombre": nombres.get(mid, "Desconocida"), "ots": 0,
                                      "mano_obra": 0.0, "repuestos": 0.0, "terceros": 0.0, "total": 0.0,
                                      "lucro_cesante": 0.0, "horas_paro": 0.0})
        c = costo_ot(o, por_ot)
        fila["ots"] += 1
        for clave in ("mano_obra", "repuestos", "terceros", "total", "lucro_cesante"):
            fila[clave] += c[clave]
        fila["horas_paro"] += _num(o.get("horas_paro"))
    return sorted(filas.values(), key=lambda f: f["total"], reverse=True)


def gasto_por_mes(ots, ot_repuestos, repuestos):
    """{'AAAA-MM-01': {'mano_obra', 'repuestos', 'terceros', 'lucro_cesante'}} según el mes de apertura de la OT."""
    por_ot = costo_repuestos_por_ot(ot_repuestos, repuestos)
    gasto = {}
    for o in ots:
        d = a_datetime(o.get("fecha_inicio"))
        if not d:
            continue
        mes = gasto.setdefault(d.strftime("%Y-%m-01"), {"mano_obra": 0.0, "repuestos": 0.0, "terceros": 0.0,
                                                         "lucro_cesante": 0.0})
        c = costo_ot(o, por_ot)
        for clave in mes:
            mes[clave] += c[clave]
    return gasto
