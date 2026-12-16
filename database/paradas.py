"""
Paradas programadas y Acuerdo de parada (lógica pura: sin Streamlit ni base de datos).

Una parada (TPM, fin de año, cambio de filtros…) junta los trabajos que no se pueden hacer con la
máquina andando. Cada trabajo va en uno de tres bloques, como el Excel «Acuerdo de parada»:
PLANIFICADO (mantenimiento), AUTÓNOMO (operadores) y SEGURIDAD. La sección del acuerdo sale del
árbol de activos (nodo de nivel 2), no se escribe a mano.
"""
import io
from datetime import date, datetime, time, timedelta

ESTADOS_PARADA = ["Planificación", "Confirmada", "En curso", "Cerrada"]
ABIERTAS = ("Planificación", "Confirmada")
BLOQUES = ["Planificado", "Autónomo", "Seguridad"]
# color fuerte (encabezado) y suave (filas), en hex sin #
COLOR_BLOQUE = {"Planificado": ("00B050", "E2F0D9"), "Autónomo": ("0070C0", "DDEBF7"), "Seguridad": ("FFC000", "FFF2CC")}
COLOR_ST = {"Planificado": "green", "Autónomo": "blue", "Seguridad": "orange"}
PRIORIDADES = ["A", "B", "C"]
NOMBRE_PRIORIDAD = {"A": "A · urgente", "B": "B · importante", "C": "C · si da el tiempo"}
ESTADOS_ITEM = ["Pendiente", "Planificado", "Repuestos OK", "Realizado", "No realizado", "Cancelado"]
ACTIVOS = ("Pendiente", "Planificado", "Repuestos OK")
ORIGENES = {"aviso": "Aviso QR", "ot": "OT", "preventivo": "Paso del preventivo", "plan": "Plan preventivo",
            "tarjeta": "Tarjeta TPM",
            "plan_accion": "Plan de acción", "manual": "Cargado a mano"}
DURACIONES = [2, 4, 8, 12]
ESPECIALIDADES = ["Mecánica", "Eléctrica", "Instrumentación", "Operación", "Terceros"]
COLORES_TARJETA = ["Roja", "Azul", "Verde", "Amarilla", "Blanca"]
ESTADOS_COMPRA = ["Pendiente", "Reservado", "Solicitado", "Comprado", "Recibido"]


# ------------------------------------------------------------------
# Utilidades
# ------------------------------------------------------------------
def a_fecha(v):
    if v in (None, ""):
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


def a_hora(v):
    if isinstance(v, time):
        return v
    try:
        partes = [int(x) for x in str(v or "06:00").split(":")[:2]]
        return time(partes[0], partes[1] if len(partes) > 1 else 0)
    except (ValueError, IndexError):
        return time(6, 0)


def a_fechahora(v):
    if v in (None, ""):
        return None
    if isinstance(v, datetime):
        return v.replace(tzinfo=None)
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


def _num(v):
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def inicio_parada(parada):
    f = a_fecha(parada.get("fecha"))
    return datetime.combine(f, a_hora(parada.get("hora_inicio"))) if f else None


def fin_estimado(parada):
    ini = inicio_parada(parada)
    return ini + timedelta(hours=_num(parada.get("duracion_h")) or 8) if ini else None


def texto_duracion(h):
    h = _num(h)
    if not h:
        return "—"
    return f"{h:g} h" if h <= 12 else f"{h:g} h (más de 12 h)"


def titulo_parada(parada):
    f = a_fecha(parada.get("fecha"))
    return f"{parada.get('nombre')} · {f:%d/%m/%Y}" if f else str(parada.get("nombre") or "")


def tipo_texto(parada):
    t = parada.get("tipo_parada") or ""
    return f"{t}: {parada['aclaracion']}" if parada.get("aclaracion") else t


def esta_abierta(parada):
    return parada.get("estado") != "Cerrada"


def proxima_abierta(paradas, hoy):
    """La próxima parada a la que se puede diferir (por defecto en el botón «Diferir a parada»)."""
    candidatas = sorted([p for p in paradas if p.get("estado") in ABIERTAS and (a_fecha(p.get("fecha")) or hoy) >= hoy],
                        key=lambda p: (str(p.get("fecha")), str(p.get("hora_inicio") or ""), p.get("id") or 0))
    return candidatas[0] if candidatas else None


def opciones_destino(paradas, hoy):
    """Paradas abiertas para elegir, la próxima primero."""
    abiertas = [p for p in paradas if p.get("estado") in ABIERTAS]
    return sorted(abiertas, key=lambda p: ((a_fecha(p.get("fecha")) or hoy) < hoy, str(p.get("fecha")), p.get("id") or 0))


def items_de(items, parada_id, incluir_cancelados=False):
    return [i for i in items if i.get("parada_id") == parada_id and (incluir_cancelados or i.get("estado") != "Cancelado")]


def ot_de(item):
    """La OT del trabajo: la generada en la parada o la OT diferida de origen."""
    return item.get("ot_generada_id") or (item.get("origen_id") if item.get("origen_tipo") == "ot" else None)


def reps_de(item_reps, item_id):
    return [r for r in item_reps if r.get("item_id") == item_id]


# ------------------------------------------------------------------
# Plan preventivo ↔ parada (misma regla que sql/11_paradas_preventivos.sql)
# ------------------------------------------------------------------
def margen_plan(frecuencia_dias):
    """Días antes del vencimiento en que un preventivo ya entra en una parada: la mitad de su frecuencia,
    como mucho 30 (un mensual entra si vence dentro de 15 días; un semestral, dentro de 30)."""
    return min(max(int(frecuencia_dias or 30) // 2, 1), 30)


def plan_toca(plan, fecha):
    """¿Le toca a este plan entrar en una parada de esta fecha? (vencido o vence pronto; sin fecha, sí)."""
    proxima = a_fecha(plan.get("proxima_ejecucion"))
    fecha = a_fecha(fecha)
    if proxima is None or fecha is None:
        return True
    return proxima <= fecha + timedelta(days=margen_plan(plan.get("frecuencia_dias")))


def planes_en_paradas(items):
    """{plan_id: parada_id} de los planes que ya están pendientes en alguna parada."""
    return {i.get("origen_id"): i.get("parada_id") for i in items
            if i.get("origen_tipo") == "plan" and i.get("estado") in ACTIVOS}


def preventivos_para(parada, planes, arbol, items, solo_con_parada=True):
    """Planes preventivos que se pueden traer a la parada, de su línea, ordenados por vencimiento.
    Cada fila: {plan, toca, en_parada (id de la parada donde ya está, o None)}."""
    linea = parada.get("linea_id")
    ocupados = planes_en_paradas(items)
    filas = []
    for p in planes:
        if p.get("tipo") == "Compra":
            continue
        if solo_con_parada and not _num(p.get("horas_parada")):
            continue
        m = p.get("maquina_id")
        if linea and (m not in arbol.nodos or arbol.raiz(m) != linea):
            continue
        filas.append({"plan": p, "toca": plan_toca(p, parada.get("fecha")), "en_parada": ocupados.get(p.get("id"))})
    return sorted(filas, key=lambda f: (not f["toca"], str(f["plan"].get("proxima_ejecucion") or "0000"),
                                        f["plan"].get("id") or 0))


def tareas_fijas_previstas(plantillas, planes, tipo, linea_id, fecha):
    """Cuántas tareas fijas entrarían al crear la parada: (a mano, preventivos que vencen, preventivos que no)."""
    por_id = {p.get("id"): p for p in planes}
    lista = [t for t in plantillas if t.get("activo") is not False and t.get("tipo_parada") == tipo
             and t.get("linea_id") in (None, linea_id)]
    a_mano = sum(1 for t in lista if not t.get("plan_id"))
    con_plan = [por_id[t["plan_id"]] for t in lista if t.get("plan_id") in por_id]
    tocan = sum(1 for p in con_plan if plan_toca(p, fecha))
    return a_mano, tocan, len(con_plan) - tocan


def planes_realizados(items):
    """Trabajos de plan preventivo marcados como realizados: al cerrar la parada el plan tiene que avanzar."""
    return [i for i in items if i.get("origen_tipo") == "plan" and i.get("estado") == "Realizado" and i.get("origen_id")]


# ------------------------------------------------------------------
# Árbol: sección y máquina raíz
# ------------------------------------------------------------------
def seccion_id(arbol, activo_id):
    """Nodo de nivel 2 del árbol (la «sección» del acuerdo). Si el equipo es una raíz, la raíz."""
    if activo_id not in arbol.nodos:
        return None
    cadena = arbol.ancestros(activo_id) + [activo_id]
    return cadena[1] if len(cadena) >= 2 else cadena[0]


def seccion(arbol, activo_id):
    s = seccion_id(arbol, activo_id)
    return arbol.nombre(s) if s is not None else "Sin equipo"


def raiz(arbol, activo_id):
    return arbol.nombre(arbol.raiz(activo_id)) if activo_id in arbol.nodos else "Sin equipo"


def ruta(arbol, activo_id):
    return arbol.ruta(activo_id) if activo_id in arbol.nodos else ""


# ------------------------------------------------------------------
# Repuestos e indicadores
# ------------------------------------------------------------------
def falta_de(rep):
    """Unidades que todavía no están aseguradas (ni reservadas ni recibidas)."""
    if rep.get("estado_compra") == "Recibido":
        return 0
    return max(int(rep.get("cantidad") or 0) - int(rep.get("cantidad_reservada") or 0), 0)


def repuestos_listos(reps):
    """True si el trabajo no necesita repuestos o ya los tiene todos asegurados."""
    return all(falta_de(r) == 0 for r in reps)


def alerta_lead_time(parada, rep, repuesto, hoy):
    """Rojo si no llega a tiempo: (fecha de la parada − hoy) < demora de compra y todavía falta y no se compró."""
    if falta_de(rep) <= 0 or rep.get("estado_compra") in ("Comprado", "Recibido"):
        return False
    lead = int((repuesto or {}).get("lead_time_dias") or 0)
    f = a_fecha(parada.get("fecha"))
    return bool(lead and f and (f - hoy).days < lead)


def indicadores(items, item_reps):
    """Horas totales, costo total, % de trabajos con repuestos listos y conteo por estado (sin cancelados)."""
    vivos = [i for i in items if i.get("estado") != "Cancelado"]
    con_rep = [i for i in vivos if reps_de(item_reps, i.get("id"))]
    listos = [i for i in vivos if repuestos_listos(reps_de(item_reps, i.get("id")))]
    por_estado = {e: 0 for e in ESTADOS_ITEM}
    for i in vivos:
        por_estado[i.get("estado") or "Pendiente"] = por_estado.get(i.get("estado") or "Pendiente", 0) + 1
    return {
        "trabajos": len(vivos),
        "horas": round(sum(_num(i.get("duracion_h")) for i in vivos), 1),
        "costo_gs": sum(_num(i.get("costo_gs")) for i in vivos),
        "costo_usd": sum(_num(i.get("costo_usd")) for i in vivos),
        "con_repuestos": len(con_rep),
        "pct_listos": round(100 * len(listos) / len(vivos)) if vivos else 100,
        "realizados": por_estado.get("Realizado", 0),
        "por_estado": por_estado,
    }


def filtrar(items, prioridades=None, especialidades=None, estados=None, bloques=None):
    salida = []
    for i in items:
        if prioridades and i.get("prioridad") not in prioridades:
            continue
        if especialidades and (i.get("especialidad") or "Sin especialidad") not in especialidades:
            continue
        if estados and i.get("estado") not in estados:
            continue
        if bloques and i.get("bloque") not in bloques:
            continue
        salida.append(i)
    return salida


def _orden_item(i):
    return (PRIORIDADES.index(i.get("prioridad")) if i.get("prioridad") in PRIORIDADES else 9, i.get("orden") or 0, i.get("id") or 0)


def backlog_por_raiz(items, arbol):
    """[(máquina raíz, [trabajos ordenados A→C])], máquinas en orden alfabético."""
    grupos = {}
    for i in items:
        grupos.setdefault(raiz(arbol, i.get("activo_id")), []).append(i)
    return [(k, sorted(v, key=_orden_item)) for k, v in sorted(grupos.items(), key=lambda kv: kv[0].casefold())]


def acuerdo(items, arbol):
    """{bloque: [(sección, [trabajos A→C])]} con las secciones en el orden del árbol."""
    orden_arbol = {i: n for n, (i, _) in enumerate(arbol.en_orden())}
    salida = {}
    for b in BLOQUES:
        del_bloque = [i for i in items if i.get("bloque") == b and i.get("estado") != "Cancelado"]
        grupos = {}
        for i in del_bloque:
            grupos.setdefault(seccion_id(arbol, i.get("activo_id")), []).append(i)
        claves = sorted(grupos, key=lambda s: (s is None, orden_arbol.get(s, 10 ** 6)))
        salida[b] = [(arbol.nombre(s) if s is not None else "Sin equipo", sorted(grupos[s], key=_orden_item)) for s in claves]
    return salida


def insumos(items, item_reps, repuestos, parada=None, hoy=None):
    """Consolidado de repuestos y consumibles de todos los trabajos (sin cancelados).
    [{clave, repuesto_id, nombre, codigo, necesario, reservado, falta, disponible, trabajos, estados, alerta, ids}]"""
    por_rep = {r.get("id"): r for r in repuestos}
    vivos = {i.get("id"): i for i in items if i.get("estado") not in ("Cancelado",)}
    filas = {}
    for ir in item_reps:
        if ir.get("item_id") not in vivos:
            continue
        rid = ir.get("repuesto_id")
        rep = por_rep.get(rid) if rid else None
        clave = f"r{rid}" if rid else "t" + str(ir.get("texto") or "").strip().casefold()
        f = filas.setdefault(clave, {
            "clave": clave, "repuesto_id": rid, "nombre": (rep or {}).get("nombre") or ir.get("texto") or "—",
            "codigo": (rep or {}).get("codigo_interno") or "", "necesario": 0, "reservado": 0, "falta": 0,
            "disponible": None if rep is None else int(rep.get("stock_actual") or 0) - int(rep.get("stock_reservado") or 0),
            "lead_time_dias": (rep or {}).get("lead_time_dias"), "trabajos": 0, "estados": set(), "alerta": False, "ids": []})
        f["necesario"] += int(ir.get("cantidad") or 0)
        f["reservado"] += int(ir.get("cantidad_reservada") or 0)
        f["falta"] += falta_de(ir)
        f["trabajos"] += 1
        f["estados"].add(ir.get("estado_compra") or "Pendiente")
        f["ids"].append(ir.get("id"))
        if parada and hoy and alerta_lead_time(parada, ir, rep, hoy):
            f["alerta"] = True
    salida = sorted(filas.values(), key=lambda f: (-f["falta"], str(f["nombre"]).casefold()))
    for f in salida:
        f["estados"] = ", ".join(sorted(f["estados"]))
    return salida


# ------------------------------------------------------------------
# Gantt
# ------------------------------------------------------------------
def gantt(parada, items):
    """[{item, inicio, fin}] para el Gantt. Si el trabajo no tiene horario planificado, arranca con la parada
    y dura lo estimado (1 h si no se estimó)."""
    ini_parada = inicio_parada(parada)
    salida = []
    for i in sorted([x for x in items if x.get("estado") != "Cancelado"], key=lambda x: (BLOQUES.index(x.get("bloque"))
                                                                                       if x.get("bloque") in BLOQUES else 9,) + _orden_item(x)):
        ini = a_fechahora(i.get("inicio_plan")) or ini_parada
        fin = a_fechahora(i.get("fin_plan")) or (ini + timedelta(hours=_num(i.get("duracion_h")) or 1) if ini else None)
        if ini and fin:
            salida.append({"item": i, "inicio": ini, "fin": fin})
    return salida


# ------------------------------------------------------------------
# Cierre e historial
# ------------------------------------------------------------------
def reporte_cierre(items):
    vivos = [i for i in items if i.get("estado") != "Cancelado"]
    realizados = [i for i in vivos if i.get("estado") == "Realizado"]
    no = [i for i in vivos if i.get("estado") != "Realizado"]
    return {"realizados": sorted(realizados, key=_orden_item), "no_realizados": sorted(no, key=_orden_item),
            "pct": round(100 * len(realizados) / len(vivos)) if vivos else 0}


def horas_reales(parada):
    a, b = a_fechahora(parada.get("inicio_real")), a_fechahora(parada.get("fin_real"))
    return round((b - a).total_seconds() / 3600, 1) if a and b and b >= a else None


def historial(paradas, items, arbol=None):
    """Una fila por parada: trabajos planificados vs. realizados y horas estimadas vs. reales."""
    filas = []
    for p in sorted(paradas, key=lambda p: str(p.get("fecha")), reverse=True):
        de = items_de(items, p.get("id"))
        hechos = [i for i in de if i.get("estado") == "Realizado"]
        filas.append({
            "Parada": p.get("nombre"), "Tipo": p.get("tipo_parada"), "Fecha": a_fecha(p.get("fecha")),
            "Línea": (arbol.nombre(p.get("linea_id")) if arbol and p.get("linea_id") in arbol.nodos else "—"),
            "Estado": p.get("estado"), "Trabajos": len(de), "Realizados": len(hechos),
            "% cumplido": round(100 * len(hechos) / len(de)) if de else None,
            "Horas estimadas": _num(p.get("duracion_h")) or None, "Horas reales": horas_reales(p),
        })
    return filas


# ------------------------------------------------------------------
# Excel: acuerdo (3 bloques), Gantt e insumos
# ------------------------------------------------------------------
COLUMNAS_BLOQUE = {
    "Planificado": [("Pr.", 6), ("Actividad", 42), ("OT", 13), ("Responsable / ejecutante", 20), ("OK", 5)],
    "Autónomo": [("Pr.", 6), ("Tarj.", 8), ("Color", 9), ("Actividad", 36), ("Responsable", 16), ("Comentarios", 20), ("OK", 5)],
    "Seguridad": [("Pr.", 6), ("Actividad", 38), ("Responsable", 16), ("OK", 5)],
}


def _valores_fila(bloque, i, codigos_ot):
    ok = "✔" if i.get("estado") == "Realizado" else ""
    if bloque == "Planificado":
        return [i.get("prioridad"), i.get("descripcion"), codigos_ot.get(ot_de(i), ""), i.get("responsable") or "", ok]
    if bloque == "Autónomo":
        return [i.get("prioridad"), i.get("tarjeta_numero") or "", i.get("tarjeta_color") or "", i.get("descripcion"),
                i.get("responsable") or "", i.get("comentarios") or "", ok]
    return [i.get("prioridad"), i.get("descripcion"), i.get("responsable") or "", ok]


def _logo():
    try:
        from database.excel_marca import _logo as logo_marca
        return logo_marca()
    except Exception:
        return None


def excel_parada(parada, items, item_reps, repuestos, arbol, codigos_ot=None, linea="", hoy=None):
    """Libro con 3 hojas: Acuerdo (A3 apaisado, tres bloques de color), Gantt e Insumos."""
    from openpyxl import Workbook
    from openpyxl.drawing.image import Image as XLImage
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    codigos_ot = codigos_ot or {}
    fino = Side(style="thin", color="999999")
    borde = Border(left=fino, right=fino, top=fino, bottom=fino)
    wb = Workbook()
    ws = wb.active
    ws.title = "Acuerdo"
    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = ws.PAPERSIZE_A3
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True

    total_cols = sum(len(c) for c in COLUMNAS_BLOQUE.values()) + 2
    ws.merge_cells(start_row=1, start_column=3, end_row=1, end_column=total_cols)
    ws.cell(1, 3, "ACUERDO DE PARADA DE MÁQUINA").font = Font(size=16, bold=True)
    ws.cell(1, 3).alignment = Alignment(horizontal="center")
    ini = inicio_parada(parada)
    datos = [("Tipo de parada", tipo_texto(parada)), ("Fecha", f"{ini:%d/%m/%Y}" if ini else ""),
             ("Hora de inicio", f"{ini:%H:%M}" if ini else ""), ("Duración estimada", texto_duracion(parada.get("duracion_h"))),
             ("Línea", linea or "—"), ("Parada", parada.get("nombre") or "")]
    for n, (k, v) in enumerate(datos):
        c = 3 + (n % 3) * 7
        fila = 2 + n // 3
        ws.cell(fila, c, k).font = Font(bold=True, size=10)
        ws.cell(fila, c + 2, v).font = Font(size=10)
    logo = _logo()
    if logo:
        try:
            img = XLImage(logo)
            img.height, img.width = 55, 110
            ws.add_image(img, "A1")
        except Exception:
            pass
    ws.row_dimensions[1].height = 30

    bloques = acuerdo(items, arbol)
    col = 1
    fila_titulo = 5
    max_fila = fila_titulo
    for b in BLOQUES:
        cols = COLUMNAS_BLOQUE[b]
        fuerte, suave = COLOR_BLOQUE[b]
        ws.merge_cells(start_row=fila_titulo, start_column=col, end_row=fila_titulo, end_column=col + len(cols) - 1)
        t = ws.cell(fila_titulo, col, b.upper())
        t.font = Font(bold=True, size=13, color="FFFFFF" if b != "Seguridad" else "000000")
        t.fill = PatternFill("solid", fgColor=fuerte)
        t.alignment = Alignment(horizontal="center")
        for k, (nombre, ancho) in enumerate(cols):
            c = ws.cell(fila_titulo + 1, col + k, nombre)
            c.font = Font(bold=True, size=9)
            c.fill = PatternFill("solid", fgColor=suave)
            c.border = borde
            c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            ws.column_dimensions[get_column_letter(col + k)].width = ancho
        fila = fila_titulo + 2
        for sec, lista in bloques[b]:
            ws.merge_cells(start_row=fila, start_column=col, end_row=fila, end_column=col + len(cols) - 1)
            s = ws.cell(fila, col, sec)
            s.font = Font(bold=True, size=10)
            s.fill = PatternFill("solid", fgColor="D9D9D9")
            fila += 1
            for i in lista:
                for k, v in enumerate(_valores_fila(b, i, codigos_ot)):
                    c = ws.cell(fila, col + k, v)
                    c.border = borde
                    c.font = Font(size=9, bold=(k == 0 and v == "A"), color="C00000" if (k == 0 and v == "A") else "000000")
                    c.alignment = Alignment(vertical="top", wrap_text=True, horizontal="center" if cols[k][1] <= 9 else "left")
                fila += 1
        max_fila = max(max_fila, fila)
        col += len(cols) + 1
    fila = max_fila + 2
    ws.cell(fila, 1, "Firmas:").font = Font(bold=True)
    for k, quien in enumerate(["Mantenimiento", "Producción", "Seguridad"]):
        ws.cell(fila + 2, 3 + k * 9, "_" * 28)
        ws.cell(fila + 3, 3 + k * 9, quien).font = Font(size=9)
    ws.freeze_panes = ws.cell(fila_titulo + 2, 1)

    # --- Gantt (mismo estilo que el calendario de preventivos: encabezado oscuro, celdas de color) ---
    g = wb.create_sheet("Gantt")
    barras = gantt(parada, items)
    desde = min([x["inicio"] for x in barras] + ([ini] if ini else [])) if (barras or ini) else datetime.now()
    hasta = max([x["fin"] for x in barras] + ([fin_estimado(parada)] if ini else [])) if (barras or ini) else desde
    desde = desde.replace(minute=0, second=0, microsecond=0)
    horas = max(int((hasta - desde).total_seconds() // 3600) + (1 if (hasta - desde).total_seconds() % 3600 else 0), 1)
    paso = 1 if horas <= 96 else 24                    # paradas largas: una columna por día
    n_cols = horas if paso == 1 else (horas + 23) // 24
    oscuro = PatternFill("solid", fgColor="12171B")
    g.merge_cells(start_row=1, start_column=1, end_row=1, end_column=6 + n_cols)
    g.cell(1, 1, f"Gantt de la parada — {titulo_parada(parada)}").font = Font(size=15, bold=True)
    enc = ["Bloque", "Sección", "Prior.", "Trabajo", "Responsable", "Horas"]
    for k, e in enumerate(enc, start=1):
        c = g.cell(3, k, e)
        c.font, c.fill = Font(bold=True, color="FFFFFF"), oscuro
    for k in range(n_cols):
        momento = desde + timedelta(hours=k * paso)
        c = g.cell(3, 7 + k, f"{momento:%H}" if paso == 1 else f"{momento:%d/%m}")
        c.font, c.fill = Font(bold=True, size=8, color="FFFFFF"), oscuro
        c.alignment = Alignment(horizontal="center")
        if paso == 1 and (k == 0 or momento.hour == 0):
            g.cell(2, 7 + k, f"{momento:%d/%m}").font = Font(size=8, italic=True)
        g.column_dimensions[get_column_letter(7 + k)].width = 3.5 if paso == 1 else 6
    for n, x in enumerate(barras):
        i = x["item"]
        f = 4 + n
        valores = [i.get("bloque"), seccion(arbol, i.get("activo_id")), i.get("prioridad"), i.get("descripcion"),
                   i.get("responsable") or "", _num(i.get("duracion_h")) or None]
        for k, v in enumerate(valores, start=1):
            g.cell(f, k, v).font = Font(size=9)
        fuerte = COLOR_BLOQUE.get(i.get("bloque"), ("38BDF8", ""))[0]
        a = int((x["inicio"] - desde).total_seconds() // 3600) // paso
        b = max(int(-(-(x["fin"] - desde).total_seconds() // 3600)) // paso, a + 1)
        for k in range(a, min(b, n_cols)):
            c = g.cell(f, 7 + k, "✓" if i.get("estado") == "Realizado" else "")
            c.fill = PatternFill("solid", fgColor="22C55E" if i.get("estado") == "Realizado" else fuerte)
            c.font = Font(bold=True, color="FFFFFF", size=8)
    for k, ancho in enumerate([12, 20, 6, 44, 16, 7], start=1):
        g.column_dimensions[get_column_letter(k)].width = ancho
    g.freeze_panes = g.cell(4, 7)
    g.cell(5 + len(barras), 1, "Verde = Planificado · Azul = Autónomo · Amarillo = Seguridad · ✓ = realizado").font = Font(size=9, italic=True)

    # --- Insumos ---
    s = wb.create_sheet("Insumos")
    enc = ["Código", "Repuesto / consumible", "Necesario", "Reservado", "Falta", "Disponible en stock", "Trabajos",
           "Estado de compra", "Demora de compra (días)", "Alerta"]
    for k, e in enumerate(enc, start=1):
        c = s.cell(1, k, e)
        c.font, c.fill = Font(bold=True, color="FFFFFF"), oscuro
    for n, f in enumerate(insumos(items, item_reps, repuestos, parada, hoy), start=2):
        valores = [f["codigo"], f["nombre"], f["necesario"], f["reservado"], f["falta"], f["disponible"], f["trabajos"],
                   f["estados"], f["lead_time_dias"], "NO LLEGA A TIEMPO" if f["alerta"] else ""]
        for k, v in enumerate(valores, start=1):
            c = s.cell(n, k, v)
            if f["alerta"] or (k == 5 and f["falta"]):
                c.font = Font(bold=True, color="C00000")
    for k, ancho in enumerate([12, 40, 10, 10, 8, 12, 9, 22, 12, 18], start=1):
        s.column_dimensions[get_column_letter(k)].width = ancho

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ------------------------------------------------------------------
# PDF: acuerdo A3 apaisado (y resultado si está cerrada)
# ------------------------------------------------------------------
def _esc(t):
    from xml.sax.saxutils import escape
    return escape(str(t if t is not None else ""))


def pdf_parada(parada, items, item_reps, repuestos, arbol, codigos_ot=None, linea="", hoy=None):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A3, landscape
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import cm
    from reportlab.platypus import Image, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    codigos_ot = codigos_ot or {}
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A3), leftMargin=1 * cm, rightMargin=1 * cm, topMargin=1 * cm,
                            bottomMargin=1 * cm, title=f"Acuerdo de parada {parada.get('nombre')}")
    chico = ParagraphStyle("chico", fontSize=7.5, leading=9)
    titulo = ParagraphStyle("titulo", fontSize=18, leading=22, fontName="Helvetica-Bold")
    normal = ParagraphStyle("normal", fontSize=10, leading=13)
    ini = inicio_parada(parada)

    cab = [Paragraph("ACUERDO DE PARADA DE MÁQUINA", titulo),
           Paragraph(f"<b>Tipo:</b> {_esc(tipo_texto(parada))} &nbsp;&nbsp; <b>Fecha:</b> {ini:%d/%m/%Y} &nbsp;&nbsp; "
                     f"<b>Hora de inicio:</b> {ini:%H:%M} &nbsp;&nbsp; <b>Duración:</b> {_esc(texto_duracion(parada.get('duracion_h')))}"
                     f" &nbsp;&nbsp; <b>Línea:</b> {_esc(linea or '—')} &nbsp;&nbsp; <b>Parada:</b> {_esc(parada.get('nombre'))}"
                     if ini else _esc(parada.get("nombre")), normal)]
    logo = _logo()
    if logo:
        try:
            enc = Table([[Image(logo, width=3.5 * cm, height=1.75 * cm, kind="proportional"), cab]], colWidths=[4 * cm, None])
            enc.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE")]))
            historia = [enc]
        except Exception:
            historia = cab
    else:
        historia = cab
    historia.append(Spacer(1, 0.3 * cm))

    ancho_total = landscape(A3)[0] - 2 * cm
    anchos_bloque = {"Planificado": 0.36, "Autónomo": 0.38, "Seguridad": 0.26}
    bloques = acuerdo(items, arbol)
    celdas = []
    for b in BLOQUES:
        cols = COLUMNAS_BLOQUE[b]
        total = sum(a for _, a in cols)
        ancho_b = ancho_total * anchos_bloque[b] - 0.2 * cm
        anchos = [ancho_b * a / total for _, a in cols]
        fuerte, suave = COLOR_BLOQUE[b]
        filas = [[Paragraph(f"<b>{b.upper()}</b>", ParagraphStyle("b", fontSize=11, textColor=colors.white
                                                                  if b != "Seguridad" else colors.black))] + [""] * (len(cols) - 1),
                 [Paragraph(f"<b>{_esc(n)}</b>", chico) for n, _ in cols]]
        estilo = [("SPAN", (0, 0), (-1, 0)), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#" + fuerte)),
                  ("BACKGROUND", (0, 1), (-1, 1), colors.HexColor("#" + suave)),
                  ("GRID", (0, 1), (-1, -1), 0.4, colors.grey), ("VALIGN", (0, 0), (-1, -1), "TOP")]
        for sec, lista in bloques[b]:
            filas.append([Paragraph(f"<b>{_esc(sec)}</b>", chico)] + [""] * (len(cols) - 1))
            n = len(filas) - 1
            estilo += [("SPAN", (0, n), (-1, n)), ("BACKGROUND", (0, n), (-1, n), colors.HexColor("#D9D9D9"))]
            for i in lista:
                valores = _valores_fila(b, i, codigos_ot)
                filas.append([Paragraph(("<font color='#C00000'><b>%s</b></font>" if k == 0 and v == "A" else "%s") % _esc(v), chico)
                              for k, v in enumerate(valores)])
        if len(filas) == 2:
            filas.append([Paragraph("<i>Sin trabajos</i>", chico)] + [""] * (len(cols) - 1))
            estilo.append(("SPAN", (0, 2), (-1, 2)))
        t = Table(filas, colWidths=anchos, repeatRows=2)
        t.setStyle(TableStyle(estilo))
        celdas.append(t)
    marco = Table([celdas], colWidths=[ancho_total * anchos_bloque[b] for b in BLOQUES])
    marco.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 2),
                               ("RIGHTPADDING", (0, 0), (-1, -1), 2)]))
    historia.append(marco)
    historia.append(Spacer(1, 1.2 * cm))
    firmas = Table([["_" * 35, "_" * 35, "_" * 35], ["Mantenimiento", "Producción", "Seguridad"]],
                   colWidths=[ancho_total / 3] * 3)
    firmas.setStyle(TableStyle([("ALIGN", (0, 0), (-1, -1), "CENTER"), ("FONTSIZE", (0, 0), (-1, -1), 9)]))
    historia.append(firmas)

    # Insumos
    filas_ins = insumos(items, item_reps, repuestos, parada, hoy)
    if filas_ins:
        historia += [PageBreak(), Paragraph("Insumos de la parada", titulo), Spacer(1, 0.3 * cm)]
        datos = [["Código", "Repuesto / consumible", "Necesario", "Reservado", "Falta", "Disponible", "Estado de compra", "Alerta"]]
        for f in filas_ins:
            datos.append([f["codigo"], Paragraph(_esc(f["nombre"]), chico), f["necesario"], f["reservado"], f["falta"],
                          "—" if f["disponible"] is None else f["disponible"], f["estados"],
                          "No llega a tiempo" if f["alerta"] else ""])
        t = Table(datos, repeatRows=1, colWidths=[3 * cm, 14 * cm, 2.5 * cm, 2.5 * cm, 2 * cm, 2.5 * cm, 5 * cm, 4 * cm])
        estilo = [("GRID", (0, 0), (-1, -1), 0.4, colors.grey), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#12171B")),
                  ("TEXTCOLOR", (0, 0), (-1, 0), colors.white), ("FONTSIZE", (0, 0), (-1, -1), 8)]
        for n, f in enumerate(filas_ins, start=1):
            if f["alerta"] or f["falta"]:
                estilo.append(("TEXTCOLOR", (4, n), (4, n), colors.HexColor("#C00000")))
            if f["alerta"]:
                estilo.append(("TEXTCOLOR", (7, n), (7, n), colors.HexColor("#C00000")))
        t.setStyle(TableStyle(estilo))
        historia.append(t)

    # Resultado (parada cerrada)
    if parada.get("estado") == "Cerrada":
        r = reporte_cierre(items)
        historia += [PageBreak(), Paragraph("Resultado de la parada", titulo),
                     Paragraph(f"Realizados: <b>{len(r['realizados'])}</b> · No realizados: <b>{len(r['no_realizados'])}</b>"
                               f" · Cumplimiento: <b>{r['pct']} %</b> · Horas estimadas: {texto_duracion(parada.get('duracion_h'))}"
                               f" · Horas reales: {horas_reales(parada) or '—'}", normal), Spacer(1, 0.3 * cm)]
        datos = [["Resultado", "Bloque", "Prior.", "Sección", "Trabajo", "Responsable", "Comentarios"]]
        for etiqueta, lista in (("Realizado", r["realizados"]), ("No realizado", r["no_realizados"])):
            for i in lista:
                datos.append([etiqueta, i.get("bloque"), i.get("prioridad"), Paragraph(_esc(seccion(arbol, i.get("activo_id"))), chico),
                              Paragraph(_esc(i.get("descripcion")), chico), Paragraph(_esc(i.get("responsable") or ""), chico),
                              Paragraph(_esc(i.get("comentarios") or ""), chico)])
        t = Table(datos, repeatRows=1, colWidths=[3 * cm, 3 * cm, 1.5 * cm, 6 * cm, 14 * cm, 5 * cm, 7 * cm])
        t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.4, colors.grey), ("FONTSIZE", (0, 0), (-1, -1), 8),
                               ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#12171B")),
                               ("TEXTCOLOR", (0, 0), (-1, 0), colors.white), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
        historia.append(t)

    doc.build(historia)
    return buf.getvalue()
