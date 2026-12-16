"""
Stock vinculado al árbol (Fase 1B): reglas sin base de datos, para probarlas solas.

- Físico (stock_actual) · Reservado (stock_reservado) · Disponible = físico − reservado.
- Las alertas usan el disponible.
- Mínimo sugerido = consumo diario promedio × demora de compra × (1 + margen).
- Crítico sugerido = repuesto instalado en un equipo de criticidad A sin nada disponible.
"""
import difflib
import math
import unicodedata
from datetime import date, datetime, timedelta

TIPOS_MOVIMIENTO = ["Entrada", "Salida", "Devolución", "Reserva", "Liberación de reserva", "Ajuste"]
# lo que se elige en la pantalla («Ajuste» se hace contando el stock, no con una cantidad)
TIPOS_MANUALES = ["Entrada", "Salida", "Devolución", "Reserva", "Liberación de reserva"]
DESTINOS_SIN_OT = ["Uso general de planta", "Proyecto", "Taller / herramientas", "Otro"]
SIGNO = {"Entrada": 1, "Devolución": 1, "Salida": -1, "Ajuste": 1, "Reserva": 0, "Liberación de reserva": 0}
COLUMNAS_ACTIVO_REPUESTOS = ["codigo_nodo", "codigo_repuesto", "cantidad", "notas"]
MARGEN_SEGURIDAD = 0.5          # 50 % por encima del consumo durante la demora de compra
DIAS_CONSUMO = 365


def _n(valor):
    try:
        return int(round(float(valor or 0)))
    except (TypeError, ValueError):
        return 0


def fisico(r):
    return _n(r.get("stock_actual"))


def reservado(r):
    return _n(r.get("stock_reservado"))


def disponible(r):
    return fisico(r) - reservado(r)


def bajo_minimo(r):
    """Con mínimo definido (> 0): el disponible llegó al mínimo. Un repuesto crítico avisa además cuando no queda nada."""
    minimo = _n(r.get("stock_minimo"))
    if minimo > 0 and disponible(r) <= minimo:
        return True
    return bool(r.get("critico")) and disponible(r) <= 0


def estado(r):
    if disponible(r) <= 0:
        return "Sin stock" if fisico(r) <= 0 else "Todo reservado"
    if bajo_minimo(r):
        return "Bajo mínimo"
    return "Disponible"


def cantidad_a_pedir(r, minimo_sug=None):
    """Lo que falta para volver al mínimo (o al sugerido si es mayor), al menos 1."""
    objetivo = max(_n(r.get("stock_minimo")), _n(minimo_sug))
    return max(objetivo - disponible(r) + (1 if objetivo else 0), 1)


# ------------------------------------------------------------------
# Consumo y mínimo sugerido
# ------------------------------------------------------------------
def _fecha(valor):
    if isinstance(valor, datetime):
        return valor.date()
    if isinstance(valor, date):
        return valor
    try:
        return datetime.fromisoformat(str(valor).replace("Z", "+00:00")).date()
    except (TypeError, ValueError):
        return None


def consumo_por_repuesto(movimientos, hoy, dias=DIAS_CONSUMO):
    """{repuesto_id: unidades consumidas netas (salidas − devoluciones) en los últimos «dias»}."""
    desde = hoy - timedelta(days=dias)
    consumo = {}
    for m in movimientos:
        f = _fecha(m.get("fecha"))
        if f is None or f < desde or f > hoy:
            continue
        if m.get("tipo") == "Salida":
            consumo[m["repuesto_id"]] = consumo.get(m["repuesto_id"], 0) + _n(m.get("cantidad"))
        elif m.get("tipo") == "Devolución":
            consumo[m["repuesto_id"]] = consumo.get(m["repuesto_id"], 0) - _n(m.get("cantidad"))
    return consumo


def minimo_sugerido(consumo, dias, lead_time_dias, margen=MARGEN_SEGURIDAD):
    """Informativo: consumo diario × demora × (1 + margen), redondeado para arriba. None si falta un dato."""
    if not consumo or consumo <= 0 or not lead_time_dias or not dias:
        return None
    return max(math.ceil(consumo / dias * float(lead_time_dias) * (1 + margen)), 1)


# ------------------------------------------------------------------
# Repuestos por nodo del árbol
# ------------------------------------------------------------------
def instalados_en(activo_repuestos, ids):
    """Filas de activo_repuestos de esos nodos."""
    ids = set(ids)
    return [a for a in activo_repuestos if a.get("activo_id") in ids]


def sugeridos_para(arbol, activo_id, activo_repuestos):
    """Ids de repuestos del nodo y de todo lo que cuelga de él (para sugerir en la OT), sin repetir."""
    if activo_id is None or activo_id not in arbol.nodos:
        return []
    vistos = []
    for a in instalados_en(activo_repuestos, arbol.descendientes(activo_id)):
        if a.get("repuesto_id") not in vistos:
            vistos.append(a.get("repuesto_id"))
    return vistos


def ordenar_con_sugeridos(repuestos, sugeridos):
    """Los sugeridos primero (en su orden), después el resto por nombre."""
    pos = {rid: i for i, rid in enumerate(sugeridos)}
    return sorted(repuestos, key=lambda r: (r["id"] not in pos, pos.get(r["id"], 0), str(r.get("nombre") or "").casefold()))


def criticos_sugeridos(repuestos, activo_repuestos, arbol):
    """Repuestos instalados en un equipo importante (criticidad A en el nodo o en su máquina) sin nada disponible
    y que todavía no están marcados como críticos. Devuelve [(repuesto, [nodos])]."""
    por_rep = {}
    for a in activo_repuestos:
        nodo = a.get("activo_id")
        if nodo not in arbol.nodos:
            continue
        crit = (arbol.nodos[nodo].get("criticidad") or arbol.nodos.get(arbol.raiz(nodo), {}).get("criticidad"))
        if crit == "A":
            por_rep.setdefault(a.get("repuesto_id"), []).append(nodo)
    salida = []
    for r in repuestos:
        if r["id"] in por_rep and not r.get("critico") and disponible(r) <= 0:
            salida.append((r, por_rep[r["id"]]))
    return salida


def costo_repuestos_de(ot_repuestos, ots, ids, repuestos=()):
    """Gasto en repuestos de un nodo y todo su subárbol: consumos con ese equipo, o de OTs sobre esos equipos."""
    ids = set(ids)
    maquina_de_ot = {o.get("id"): o.get("maquina_id") for o in ots}
    costo_actual = {r.get("id"): float(r.get("costo_unitario") or 0) for r in repuestos}
    total = 0.0
    for c in ot_repuestos:
        equipo = c.get("activo_id") or maquina_de_ot.get(c.get("ot_id"))
        if equipo in ids:
            unit = float(c.get("costo_unitario") or 0) or costo_actual.get(c.get("repuesto_id"), 0.0)
            total += float(c.get("cantidad_usada") or 0) * unit
    return total


# ------------------------------------------------------------------
# Duplicados (respaldo local; en la base se usa pg_trgm)
# ------------------------------------------------------------------
def _norm(texto):
    base = unicodedata.normalize("NFKD", str(texto or "")).encode("ascii", "ignore").decode("ascii")
    return " ".join(base.casefold().split())


def parecidos(texto, repuestos, limite=5, umbral=0.5):
    """[(repuesto, similitud)] de nombre parecido: «rodamiento 6205» encuentra «Rodamiento 6205 2RS»."""
    t = _norm(texto)
    if len(t) < 3:
        return []
    salida = []
    palabras = t.split()
    for r in repuestos:
        n = _norm(r.get("nombre"))
        sim = difflib.SequenceMatcher(None, t, n).ratio()
        if palabras and all(p in n.split() or p in n for p in palabras):
            sim = max(sim, 0.8)
        if sim >= umbral:
            salida.append((r, round(sim, 2)))
    return sorted(salida, key=lambda x: -x[1])[:limite]


# ------------------------------------------------------------------
# Carga masiva: repuestos instalados en cada nodo
# ------------------------------------------------------------------
def _texto(v):
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip()


def validar_activo_repuestos(filas, maquinas, repuestos):
    """Vista previa. Devuelve [{fila, activo_id, ruta, repuesto_id, repuesto, cantidad, notas, errores}]."""
    from database import arbol as A
    arbol = A.Arbol(maquinas)
    por_codigo = {arbol.codigo(i): i for i in arbol.nodos if arbol.codigo(i)}
    por_rep = {}
    for r in repuestos:
        for c in (r.get("codigo_interno"), r.get("codigo_openorange")):
            if c:
                por_rep[_texto(c).casefold()] = r
    salida, vistos = [], set()
    for i, f in enumerate(filas, start=2):
        cod_nodo, cod_rep = _texto(f.get("codigo_nodo")), _texto(f.get("codigo_repuesto"))
        errores = []
        nodo = por_codigo.get(cod_nodo)
        rep = por_rep.get(cod_rep.casefold())
        if nodo is None:
            errores.append(f"No existe el nodo «{cod_nodo}»." if cod_nodo else "Falta el código del nodo.")
        if rep is None:
            errores.append(f"No existe el repuesto «{cod_rep}»." if cod_rep else "Falta el código del repuesto.")
        try:
            cantidad = float(_texto(f.get("cantidad")).replace(",", ".") or 1)
            if cantidad <= 0:
                raise ValueError
        except ValueError:
            cantidad = None
            errores.append("La cantidad tiene que ser un número mayor que cero.")
        clave = (nodo, rep["id"] if rep else None)
        if nodo is not None and rep is not None:
            if clave in vistos:
                errores.append("Fila repetida (mismo nodo y repuesto).")
            vistos.add(clave)
        salida.append({"fila": f.get("_fila", i), "activo_id": nodo, "ruta": arbol.etiqueta(nodo) if nodo else cod_nodo,
                       "repuesto_id": rep["id"] if rep else None, "repuesto": rep.get("nombre") if rep else cod_rep,
                       "cantidad": cantidad, "notas": _texto(f.get("notas")) or None, "errores": errores})
    return salida


def plantilla_activo_repuestos():
    from openpyxl import Workbook
    import io
    wb = Workbook()
    ws = wb.active
    ws.title = "Repuestos por nodo"
    ws.append(COLUMNAS_ACTIVO_REPUESTOS)
    ws.append(["001A01", "REP-0123", 2, "Rodamientos lado motor"])
    ayuda = wb.create_sheet("Ayuda")
    for linea in ["codigo_nodo: código del árbol (ej. 001A01). Se ve en Activos → Árbol de activos.",
                  "codigo_repuesto: código interno (o de OpenOrange) del repuesto, como figura en Repuestos.",
                  "cantidad: cuántos lleva instalados ese nodo (por defecto 1).",
                  "notas: opcional (posición, medida, etc.).",
                  "Si el nodo ya tenía ese repuesto, se actualiza la cantidad."]:
        ayuda.append([linea])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ------------------------------------------------------------------
# Excel de movimientos (formato empresa)
# ------------------------------------------------------------------
SPEC_MOVIMIENTOS = [
    ("Fecha", "Fecha y hora del movimiento", "fechahora"),
    ("Código", "Código interno del repuesto", "texto"),
    ("Repuesto", "Nombre del repuesto", "texto"),
    ("Tipo", "Entrada, Salida, Devolución, Ajuste, Reserva o Liberación de reserva", "texto"),
    ("Cantidad", "Unidades (en un ajuste, la diferencia contada: puede ser negativa)", "entero"),
    ("Stock después", "Stock físico después del movimiento", "entero"),
    ("Reservado después", "Unidades reservadas después del movimiento", "entero"),
    ("OT", "OT a la que fue o de la que volvió", "texto"),
    ("Equipo", "Nodo del árbol donde se usó", "texto"),
    ("Destino", "Destino de una salida sin OT", "texto"),
    ("Costo unitario", "Costo unitario del momento", "decimal"),
    ("Moneda", "PYG o USD", "texto"),
    ("Usuario", "Quién lo registró", "texto"),
    ("Observación", "Comentario", "texto"),
]


def filas_movimientos(movimientos, repuestos, ots, arbol):
    rep = {r["id"]: r for r in repuestos}
    cod_ot = {o.get("id"): o.get("codigo") for o in ots}
    from database.excel_marca import hora_local
    salida = []
    for m in movimientos:
        r = rep.get(m.get("repuesto_id"), {})
        salida.append({
            "Fecha": hora_local(m.get("fecha")), "Código": r.get("codigo_interno"), "Repuesto": r.get("nombre"),
            "Tipo": m.get("tipo"), "Cantidad": m.get("cantidad"), "Stock después": m.get("stock_resultante"),
            "Reservado después": m.get("reservado_resultante"), "OT": cod_ot.get(m.get("ot_id")),
            "Equipo": arbol.etiqueta(m["activo_id"]) if m.get("activo_id") in arbol.nodos else None,
            "Destino": m.get("destino"), "Costo unitario": m.get("costo_unitario"), "Moneda": m.get("moneda"),
            "Usuario": m.get("usuario"), "Observación": m.get("observacion")})
    return salida


def excel_movimientos(filas, usuario_nombre, titulo="Movimientos de stock"):
    from database import excel_marca as X
    return X.libro(titulo, usuario_nombre, None, [("Movimientos", "Movimientos", "Un renglón por movimiento de stock.")],
                   {"Movimientos": SPEC_MOVIMIENTOS}, {"Movimientos": filas})
