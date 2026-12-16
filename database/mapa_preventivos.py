"""
Plan anual de mantenimiento preventivo: el mapa del año por sector y por máquina.

Sin Streamlit ni base de datos: recibe planes, máquinas (el árbol) y ejecuciones, y arma
- el modelo del mapa (sector › máquina › plan, con las fechas de cada mes),
- el Excel (A3 apaisado: meses divididos en semanas, colores por frecuencia, totales por mes,
  resumen por sector y una tabla de datos para Power BI),
- el PDF con el mismo diseño.

Sector = la sección del árbol: en una línea con pisos (COEX R9) cada piso es un sector («COEX R9 › Planta baja»);
en los grupos de periféricos (Aire comprimido, Energía eléctrica, Climatización) el grupo es el sector.
"""
import io
from datetime import date, datetime, timedelta

MESES = ["Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio", "Julio", "Agosto", "Septiembre", "Octubre",
         "Noviembre", "Diciembre"]
MESES_ABR = ["ENE", "FEB", "MAR", "ABR", "MAY", "JUN", "JUL", "AGO", "SEP", "OCT", "NOV", "DIC"]
SEMANAS = 5                                         # columnas por mes: semana 1 (días 1-7) … semana 5 (29-31)

# Frecuencias: (etiqueta, sigla, color de fondo, color de letra)
FRECUENCIAS = [
    (7, "Semanal", "S", "BDD7EE", "1F3A5F"),
    (15, "Quincenal", "Q", "9DC3E6", "1F3A5F"),
    (30, "Mensual", "M", "2E75B6", "FFFFFF"),
    (90, "Trimestral", "T", "F4B183", "000000"),
    (180, "Semestral", "Se", "ED7D31", "FFFFFF"),
    (365, "Anual", "A", "C00000", "FFFFFF"),
]
COLOR_COMPRA = ("D9D9D9", "000000")
COLOR_REALIZADO = ("70AD47", "FFFFFF")
AZUL, NARANJA, CLARO = "1F3A5F", "F28C28", "EAF0F7"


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
        return datetime.strptime(str(v)[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def _num(v):
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def frecuencia(dias, tipo=None):
    """(etiqueta, sigla, fondo, letra) de una frecuencia en días."""
    dias = int(dias or 0)
    if tipo == "Compra":
        etiqueta = next((e for d, e, *_ in FRECUENCIAS if d == dias), f"Cada {dias} días")
        return (f"Compra {etiqueta.lower()}", "C", *COLOR_COMPRA)
    for d, etiqueta, sigla, fondo, letra in FRECUENCIAS:
        if dias == d:
            return etiqueta, sigla, fondo, letra
    # frecuencias raras: la más cercana para el color
    d, _, sigla, fondo, letra = min(FRECUENCIAS, key=lambda f: abs(f[0] - dias))
    return f"Cada {dias} días", sigla, fondo, letra


def semana_del_mes(dia):
    return min((dia - 1) // 7 + 1, SEMANAS)


def ejecucion(plan):
    if plan.get("tipo") == "Compra":
        return "Compra"
    if plan.get("tipo") == "Tercerizado" or plan.get("tercero_id"):
        return "Tercero"
    return "Interno"


def fechas_del_anio(plan, anio):
    """Fechas programadas del plan dentro del año (desde su próxima fecha, cada N días)."""
    inicio = a_fecha(plan.get("proxima_ejecucion"))
    f = int(plan.get("frecuencia_dias") or 0)
    if inicio is None or f <= 0:
        return []
    desde, hasta = date(anio, 1, 1), date(anio, 12, 31)
    actual = inicio
    if actual < desde:
        actual += timedelta(days=-(-(desde - actual).days // f) * f)
    salida = []
    while actual <= hasta:
        salida.append(actual)
        actual += timedelta(days=f)
    return salida


# ------------------------------------------------------------------
# Sector y máquina desde el árbol
# ------------------------------------------------------------------
def sector_y_maquina(arbol, maquina_id):
    """(id_sector, nombre del sector, id_máquina) de un equipo del árbol."""
    if maquina_id not in arbol.nodos:
        return None, "Sin sector", maquina_id
    cadena = arbol.ancestros(maquina_id) + [maquina_id]
    raiz = cadena[0]
    if len(cadena) >= 3:                                    # línea › sección › máquina (› componente…)
        return cadena[1], f"{arbol.nombre(raiz)} › {arbol.nombre(cadena[1])}", cadena[2]
    con_secciones = any(arbol.hijos_de(h) for h in arbol.hijos_de(raiz))
    nombre = f"{arbol.nombre(raiz)} › General" if con_secciones else arbol.nombre(raiz)
    if len(cadena) == 2:                                    # grupo › máquina (o equipo general de la línea)
        return raiz, nombre, cadena[1]
    return raiz, nombre, raiz                               # la máquina es la raíz


def _orden_arbol(arbol):
    return {i: n for n, (i, _) in enumerate(arbol.en_orden())}


# ------------------------------------------------------------------
# Modelo del mapa
# ------------------------------------------------------------------
def armar_mapa(planes, arbol, ejecuciones, anio, maquina_ids=None, incluir_compras=True):
    """[{sector, maquinas: [{id, codigo, nombre, planes: [fila]}]}] en el orden del árbol.

    Cada fila de plan: {plan_id, plan, frecuencia, sigla, fondo, letra, ejecucion, hh, hp, costo,
    programadas: [date], realizadas: [date], veces, costo_anual}.
    """
    orden = _orden_arbol(arbol)
    por_plan = {}
    for e in ejecuciones or []:
        f = a_fecha(e.get("fecha_realizada"))
        if f and f.year == anio:
            por_plan.setdefault(e.get("plan_id"), []).append(f)
    sectores = {}
    for p in planes:
        if not incluir_compras and p.get("tipo") == "Compra":
            continue
        if maquina_ids is not None and p.get("maquina_id") not in maquina_ids:
            continue
        sid, snombre, mid = sector_y_maquina(arbol, p.get("maquina_id"))
        programadas = fechas_del_anio(p, anio)
        realizadas = sorted(por_plan.get(p.get("id"), []))
        etiqueta, sigla, fondo, letra = frecuencia(p.get("frecuencia_dias"), p.get("tipo"))
        veces = len(programadas) + len([r for r in realizadas if r < (programadas[0] if programadas else date(anio + 1, 1, 1))])
        fila = {"plan_id": p.get("id"), "plan": p.get("nombre_plan") or "", "frecuencia": etiqueta, "sigla": sigla,
                "fondo": fondo, "letra": letra, "ejecucion": ejecucion(p), "hh": _num(p.get("horas_hombre")),
                "hp": _num(p.get("horas_parada")), "costo": _num(p.get("costo_estimado")),
                "frecuencia_dias": int(p.get("frecuencia_dias") or 0), "programadas": programadas,
                "realizadas": realizadas, "veces": veces, "costo_anual": veces * _num(p.get("costo_estimado"))}
        s = sectores.setdefault(snombre, {"sector": snombre, "orden": orden.get(sid, 10 ** 6), "maquinas": {}})
        m = s["maquinas"].setdefault(mid, {"id": mid, "codigo": arbol.codigo(mid) if mid in arbol.nodos else "",
                                           "nombre": arbol.nombre(mid) if mid in arbol.nodos else "Sin equipo",
                                           "orden": orden.get(mid, 10 ** 6), "planes": []})
        m["planes"].append(fila)
    salida = []
    for s in sorted(sectores.values(), key=lambda s: (s["orden"], s["sector"])):
        maquinas = sorted(s["maquinas"].values(), key=lambda m: (m["orden"], m["nombre"]))
        for m in maquinas:
            m["planes"].sort(key=lambda f: (f["ejecucion"] == "Compra", f["frecuencia_dias"], f["plan"]))
        salida.append({"sector": s["sector"], "maquinas": maquinas})
    return salida


def celdas_mes(fila, mes):
    """{semana: (texto, realizado)} de un plan en un mes: el día programado (o ✓ si se hizo)."""
    salida = {}
    for f in fila["programadas"]:
        if f.month == mes:
            salida.setdefault(semana_del_mes(f.day), [f"{f.day:02d}", False])
    for f in fila["realizadas"]:
        if f.month == mes:
            salida[semana_del_mes(f.day)] = ["✓", True]
    return {k: tuple(v) for k, v in salida.items()}


def totales_por_mes(mapa):
    """Por mes: preventivos, horas-hombre, horas de parada y costo programados."""
    tot = {m: {"eventos": 0, "hh": 0.0, "hp": 0.0, "costo": 0.0} for m in range(1, 13)}
    for s in mapa:
        for m in s["maquinas"]:
            for f in m["planes"]:
                for d in f["programadas"]:
                    t = tot[d.month]
                    t["eventos"] += 1
                    t["hh"] += f["hh"]
                    t["hp"] += f["hp"]
                    t["costo"] += f["costo"]
    return tot


def resumen_por_sector(mapa):
    """[{sector, meses: {1..12: eventos}, eventos, hh, costo}]"""
    salida = []
    for s in mapa:
        meses = {m: 0 for m in range(1, 13)}
        hh = costo = 0.0
        for m in s["maquinas"]:
            for f in m["planes"]:
                for d in f["programadas"]:
                    meses[d.month] += 1
                    hh += f["hh"]
                    costo += f["costo"]
        salida.append({"sector": s["sector"], "meses": meses, "eventos": sum(meses.values()), "hh": hh, "costo": costo})
    return salida


def filas_datos(mapa, anio):
    """Una fila por ejecución (programada o realizada): la tabla para Power BI."""
    salida = []
    for s in mapa:
        for m in s["maquinas"]:
            for f in m["planes"]:
                base = {"anio": anio, "sector": s["sector"], "maquina_codigo": m["codigo"], "maquina": m["nombre"],
                        "plan_id": f["plan_id"], "plan": f["plan"], "frecuencia": f["frecuencia"], "ejecucion": f["ejecucion"],
                        "horas_hombre": f["hh"], "horas_parada": f["hp"], "costo_gs": f["costo"]}
                for d in f["programadas"]:
                    salida.append({**base, "fecha": d, "mes": d.month, "estado": "Programado"})
                for d in f["realizadas"]:
                    salida.append({**base, "fecha": d, "mes": d.month, "estado": "Realizado"})
    return sorted(salida, key=lambda r: (r["fecha"], r["sector"], r["maquina"], r["plan"]))


def _gs(v):
    return f"{v:,.0f}".replace(",", ".")


def _logo():
    try:
        from database.excel_marca import _logo as logo_marca
        return logo_marca()
    except Exception:
        return None


# ------------------------------------------------------------------
# Excel
# ------------------------------------------------------------------
COLS_FIJAS = [("Código", 9), ("Equipo / plan preventivo", 38), ("Frecuencia", 12), ("Ejecuta", 9), ("HH", 6),
              ("Hs parada", 7), ("Costo por vez (Gs.)", 13)]
COLS_FINALES = [("Veces", 7), ("Costo anual (Gs.)", 14)]


def excel_mapa(mapa, anio, empresa="Vitopel Paraguay", titulo_extra="", generado_por=""):
    from openpyxl import Workbook
    from openpyxl.drawing.image import Image as XLImage
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    fino = Side(style="thin", color="BFBFBF")
    medio = Side(style="medium", color=AZUL)
    borde = Border(left=fino, right=fino, top=fino, bottom=fino)
    centro = Alignment(horizontal="center", vertical="center")
    relleno = lambda c: PatternFill("solid", fgColor=c)

    wb = Workbook()
    ws = wb.active
    ws.title = f"Plan anual {anio}"
    n_fijas = len(COLS_FIJAS)
    col_mes = n_fijas + 1
    col_fin = col_mes + 12 * SEMANAS
    ultima = col_fin + len(COLS_FINALES) - 1

    # Encabezado
    ws.row_dimensions[1].height = 34
    ws.row_dimensions[2].height = 18
    ws.row_dimensions[3].height = 16
    ws.merge_cells(start_row=1, start_column=3, end_row=1, end_column=ultima)
    t = ws.cell(1, 3, f"PLAN ANUAL DE MANTENIMIENTO PREVENTIVO {anio}")
    t.font, t.alignment = Font(size=18, bold=True, color=AZUL), Alignment(horizontal="center", vertical="center")
    ws.merge_cells(start_row=2, start_column=3, end_row=2, end_column=ultima)
    sub = ws.cell(2, 3, " · ".join(x for x in [empresa, "Mantenimiento", titulo_extra] if x))
    sub.font, sub.alignment = Font(size=11, color="595959"), Alignment(horizontal="center")
    ws.merge_cells(start_row=3, start_column=3, end_row=3, end_column=ultima)
    pie = ws.cell(3, 3, f"Emitido el {date.today():%d/%m/%Y}" + (f" por {generado_por}" if generado_por else "")
                  + " · Los números de cada semana son el día programado; ✓ = realizado.")
    pie.font, pie.alignment = Font(size=9, italic=True, color="7F7F7F"), Alignment(horizontal="center")
    logo = _logo()
    if logo:
        try:
            img = XLImage(logo)
            img.height, img.width = 50, 100
            ws.add_image(img, "A1")
        except Exception:
            pass
    for c in range(1, ultima + 1):
        ws.cell(4, c).border = Border(bottom=Side(style="thick", color=NARANJA))
    ws.row_dimensions[4].height = 4

    # Títulos de columnas (filas 5 y 6)
    f1, f2 = 5, 6
    for k, (nombre, ancho) in enumerate(COLS_FIJAS, start=1):
        ws.merge_cells(start_row=f1, start_column=k, end_row=f2, end_column=k)
        c = ws.cell(f1, k, nombre)
        c.font, c.fill, c.alignment = Font(bold=True, color="FFFFFF", size=9), relleno(AZUL), Alignment(
            horizontal="center", vertical="center", wrap_text=True)
        ws.column_dimensions[get_column_letter(k)].width = ancho
    for m in range(12):
        c0 = col_mes + m * SEMANAS
        ws.merge_cells(start_row=f1, start_column=c0, end_row=f1, end_column=c0 + SEMANAS - 1)
        c = ws.cell(f1, c0, MESES[m].upper())
        c.font, c.fill, c.alignment = Font(bold=True, color="FFFFFF", size=9), relleno(AZUL if m % 2 == 0 else "2F5597"), centro
        for s in range(SEMANAS):
            cs = ws.cell(f2, c0 + s, f"S{s + 1}")
            cs.font, cs.fill, cs.alignment = Font(size=7, color="404040"), relleno(CLARO), centro
            cs.border = Border(left=medio if s == 0 else fino, bottom=fino)
            ws.column_dimensions[get_column_letter(c0 + s)].width = 3.4
    for k, (nombre, ancho) in enumerate(COLS_FINALES):
        col = col_fin + k
        ws.merge_cells(start_row=f1, start_column=col, end_row=f2, end_column=col)
        c = ws.cell(f1, col, nombre)
        c.font, c.fill, c.alignment = Font(bold=True, color="FFFFFF", size=9), relleno(AZUL), Alignment(
            horizontal="center", vertical="center", wrap_text=True)
        ws.column_dimensions[get_column_letter(col)].width = ancho
    ws.row_dimensions[f1].height = 20

    # Cuerpo
    fila = f2 + 1
    for s in mapa:
        ws.merge_cells(start_row=fila, start_column=1, end_row=fila, end_column=ultima)
        c = ws.cell(fila, 1, f"SECTOR: {s['sector'].upper()}")
        c.font, c.fill, c.alignment = Font(bold=True, color="FFFFFF", size=10), relleno(NARANJA), Alignment(vertical="center", indent=1)
        ws.row_dimensions[fila].height = 18
        fila += 1
        for m in s["maquinas"]:
            ws.cell(fila, 1, m["codigo"]).font = Font(bold=True, size=9, color=AZUL)
            ws.cell(fila, 2, m["nombre"]).font = Font(bold=True, size=10, color=AZUL)
            for col in range(1, ultima + 1):
                ws.cell(fila, col).fill = relleno(CLARO)
                ws.cell(fila, col).border = Border(top=fino, bottom=fino)
            fila += 1
            for f in m["planes"]:
                valores = ["", f["plan"], f["frecuencia"], f["ejecucion"], f["hh"] or None, f["hp"] or None, f["costo"] or None]
                for k, v in enumerate(valores, start=1):
                    c = ws.cell(fila, k, v)
                    c.font = Font(size=9, italic=f["ejecucion"] == "Compra")
                    c.border = borde
                    if k == 2:
                        c.alignment = Alignment(indent=2, vertical="center")
                    elif k >= 5:
                        c.number_format = "#,##0" if k == 7 else "0.0#"
                        c.alignment = Alignment(horizontal="right", vertical="center")
                    else:
                        c.alignment = centro
                # sigla con su color, en la columna de frecuencia
                ws.cell(fila, 3).fill = relleno(f["fondo"])
                ws.cell(fila, 3).font = Font(size=8, bold=True, color=f["letra"])
                for mes in range(1, 13):
                    marcas = celdas_mes(f, mes)
                    c0 = col_mes + (mes - 1) * SEMANAS
                    for sem in range(1, SEMANAS + 1):
                        c = ws.cell(fila, c0 + sem - 1)
                        c.border = Border(left=medio if sem == 1 else fino, top=fino, bottom=fino, right=fino)
                        if sem in marcas:
                            texto, hecho = marcas[sem]
                            fondo, letra = COLOR_REALIZADO if hecho else (f["fondo"], f["letra"])
                            c.value = texto
                            c.fill = relleno(fondo)
                            c.font = Font(size=7, bold=True, color=letra)
                            c.alignment = centro
                ws.cell(fila, col_fin, f["veces"]).alignment = centro
                ws.cell(fila, col_fin + 1, f["costo_anual"] or None).number_format = "#,##0"
                for k in range(len(COLS_FINALES)):
                    ws.cell(fila, col_fin + k).border = borde
                    ws.cell(fila, col_fin + k).font = Font(size=9)
                fila += 1

    # Totales por mes
    fila += 1
    tot = totales_por_mes(mapa)
    etiquetas = [("Preventivos programados", "eventos", "0"), ("Horas-hombre", "hh", "0.0"),
                 ("Horas con máquina parada", "hp", "0.0"), ("Costo estimado (Gs.)", "costo", "#,##0")]
    for nombre, clave, fmt in etiquetas:
        ws.merge_cells(start_row=fila, start_column=1, end_row=fila, end_column=n_fijas)
        c = ws.cell(fila, 1, nombre.upper())
        c.font, c.fill, c.alignment = Font(bold=True, color="FFFFFF", size=9), relleno(AZUL), Alignment(horizontal="right", indent=1)
        for mes in range(1, 13):
            c0 = col_mes + (mes - 1) * SEMANAS
            ws.merge_cells(start_row=fila, start_column=c0, end_row=fila, end_column=c0 + SEMANAS - 1)
            c = ws.cell(fila, c0, tot[mes][clave] or None)
            c.number_format, c.alignment, c.font = fmt, centro, Font(bold=True, size=8)
            c.fill = relleno(CLARO)
            c.border = Border(left=medio, top=fino, bottom=fino)
        total = sum(t[clave] for t in tot.values())
        ws.merge_cells(start_row=fila, start_column=col_fin, end_row=fila, end_column=ultima)
        c = ws.cell(fila, col_fin, total or None)
        c.number_format, c.alignment, c.font, c.fill = fmt, centro, Font(bold=True, size=9, color="FFFFFF"), relleno(NARANJA)
        fila += 1

    # Leyenda
    fila += 1
    ws.cell(fila, 2, "REFERENCIAS").font = Font(bold=True, size=9, color=AZUL)
    fila += 1
    leyenda = [(e, fo, le) for _, e, _, fo, le in FRECUENCIAS] + [("Compra programada", *COLOR_COMPRA),
                                                                ("Realizado (✓)", *COLOR_REALIZADO)]
    for n, (texto, fondo, letra) in enumerate(leyenda):          # 4 referencias por fila, en celdas combinadas
        fila_l = fila + n // 4
        col = col_mes + (n % 4) * 10
        ws.merge_cells(start_row=fila_l, start_column=col, end_row=fila_l, end_column=col + 8)
        c = ws.cell(fila_l, col, texto)
        c.fill, c.font, c.alignment = relleno(fondo), Font(size=8, bold=True, color=letra), centro
    fila += (len(leyenda) + 3) // 4 + 2
    ws.cell(fila, 2, "Elaboró: ______________________").font = Font(size=9)
    ws.cell(fila, col_mes + 20, "Aprobó: ______________________").font = Font(size=9)

    # Impresión
    ws.freeze_panes = f"{get_column_letter(col_mes)}{f2 + 1}"
    ws.print_title_rows = f"{f1}:{f2}"
    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = ws.PAPERSIZE_A3
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_margins.left = ws.page_margins.right = 0.3
    ws.page_margins.top = ws.page_margins.bottom = 0.5
    ws.oddHeader.left.text = f"{empresa} · Mantenimiento"
    ws.oddHeader.right.text = f"Plan anual de preventivos {anio}"
    ws.oddFooter.center.text = "Página &P de &N"
    ws.sheet_view.showGridLines = False
    ws.sheet_properties.tabColor = AZUL

    # Resumen por sector
    rs = wb.create_sheet("Resumen por sector")
    rs.sheet_view.showGridLines = False
    rs.sheet_properties.tabColor = NARANJA
    rs.merge_cells("A1:Q1")
    rs["A1"] = f"Resumen por sector — preventivos programados {anio}"
    rs["A1"].font = Font(size=14, bold=True, color=AZUL)
    cab = ["Sector"] + MESES_ABR + ["Total", "Horas-hombre", "Costo (Gs.)"]
    for k, v in enumerate(cab, start=1):
        c = rs.cell(3, k, v)
        c.font, c.fill, c.alignment, c.border = Font(bold=True, color="FFFFFF", size=9), relleno(AZUL), centro, borde
    filas = resumen_por_sector(mapa)
    for n, r in enumerate(filas, start=4):
        vals = [r["sector"]] + [r["meses"][m] or None for m in range(1, 13)] + [r["eventos"], r["hh"], r["costo"]]
        for k, v in enumerate(vals, start=1):
            c = rs.cell(n, k, v)
            c.border = borde
            c.font = Font(size=9, bold=k >= 14)
            if k > 1:
                c.alignment = centro
            if k == 15:
                c.number_format = "0.0"
            if k == 16:
                c.number_format = "#,##0"
            if n % 2:
                c.fill = relleno(CLARO)
    n = 4 + len(filas)
    tot_vals = ["TOTAL"] + [tot[m]["eventos"] or None for m in range(1, 13)] + [
        sum(t["eventos"] for t in tot.values()), sum(t["hh"] for t in tot.values()), sum(t["costo"] for t in tot.values())]
    for k, v in enumerate(tot_vals, start=1):
        c = rs.cell(n, k, v)
        c.font, c.fill, c.border = Font(bold=True, color="FFFFFF", size=9), relleno(NARANJA), borde
        c.alignment = centro if k > 1 else Alignment()
        c.number_format = "#,##0" if k == 16 else ("0.0" if k == 15 else "General")
    rs.column_dimensions["A"].width = 40
    for k in range(2, 14):
        rs.column_dimensions[get_column_letter(k)].width = 6
    for k, w in ((14, 8), (15, 13), (16, 16)):
        rs.column_dimensions[get_column_letter(k)].width = w
    rs.page_setup.orientation = "landscape"
    rs.page_setup.fitToWidth, rs.page_setup.fitToHeight = 1, 0
    rs.sheet_properties.pageSetUpPr.fitToPage = True

    # Datos para Power BI
    from database.excel_marca import hoja_tabla
    spec = [("anio", "", "entero"), ("fecha", "", "fecha"), ("mes", "", "entero"), ("estado", "", "texto"),
            ("sector", "", "texto"), ("maquina_codigo", "", "texto"), ("maquina", "", "texto"), ("plan_id", "", "entero"),
            ("plan", "", "texto"), ("frecuencia", "", "texto"), ("ejecucion", "", "texto"), ("horas_hombre", "", "decimal"),
            ("horas_parada", "", "decimal"), ("costo_gs", "", "entero")]
    hoja_tabla(wb, "Datos", "PlanAnualPreventivos", spec, filas_datos(mapa, anio), rol="apoyo")

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf.getvalue()


# ------------------------------------------------------------------
# PDF
# ------------------------------------------------------------------
def pdf_mapa(mapa, anio, empresa="Vitopel Paraguay", titulo_extra="", generado_por=""):
    from xml.sax.saxutils import escape

    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A3, landscape
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import cm
    from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    hx = lambda c: colors.HexColor("#" + c)
    buf = io.BytesIO()
    pagina = landscape(A3)
    doc = SimpleDocTemplate(buf, pagesize=pagina, leftMargin=0.8 * cm, rightMargin=0.8 * cm, topMargin=0.8 * cm,
                            bottomMargin=1 * cm, title=f"Plan anual de mantenimiento preventivo {anio}")
    chico = ParagraphStyle("chico", fontSize=6.5, leading=7.5)
    chico_b = ParagraphStyle("chico_b", parent=chico, fontName="Helvetica-Bold", textColor=hx(AZUL), fontSize=7.5, leading=9)
    titulo = ParagraphStyle("titulo", fontSize=20, leading=24, fontName="Helvetica-Bold", textColor=hx(AZUL))
    sub = ParagraphStyle("sub", fontSize=10, leading=13, textColor=hx("595959"))

    cab = [Paragraph(f"PLAN ANUAL DE MANTENIMIENTO PREVENTIVO {anio}", titulo),
           Paragraph(escape(" · ".join(x for x in [empresa, "Mantenimiento", titulo_extra] if x))
                     + f" &nbsp;·&nbsp; Emitido el {date.today():%d/%m/%Y}" + (f" por {escape(generado_por)}" if generado_por else ""), sub)]
    logo = _logo()
    historia = []
    if logo:
        try:
            enc = Table([[Image(logo, width=3.6 * cm, height=1.8 * cm, kind="proportional"), cab]], colWidths=[4.2 * cm, None])
            enc.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LINEBELOW", (0, 0), (-1, 0), 2, hx(NARANJA))]))
            historia.append(enc)
        except Exception:
            historia += cab
    else:
        historia += cab
    historia.append(Spacer(1, 0.25 * cm))

    ancho = pagina[0] - 1.6 * cm
    fijas = [1.2, 6.2, 1.8, 1.3, 0.9, 1.0, 1.8]
    finales = [1.0, 2.0]
    semana = (ancho / cm - sum(fijas) - sum(finales)) / (12 * SEMANAS)
    anchos = [w * cm for w in fijas] + [semana * cm] * (12 * SEMANAS) + [w * cm for w in finales]
    n_fijas = len(fijas)
    col_mes = n_fijas
    col_fin = col_mes + 12 * SEMANAS
    ncols = col_fin + len(finales)

    f1 = [Paragraph(f"<b>{escape(n)}</b>", ParagraphStyle("h", fontSize=6.5, leading=7.5, textColor=colors.white))
          for n, _ in COLS_FIJAS]
    f2 = [""] * n_fijas
    for m in range(12):
        f1 += [MESES[m].upper()] + [""] * (SEMANAS - 1)
        f2 += [f"S{s + 1}" for s in range(SEMANAS)]
    f1 += [Paragraph(f"<b>{escape(n)}</b>", ParagraphStyle("h2", fontSize=6.5, leading=7.5, textColor=colors.white))
           for n, _ in COLS_FINALES]
    f2 += [""] * len(finales)
    filas = [f1, f2]
    estilo = [("BACKGROUND", (0, 0), (-1, 0), hx(AZUL)), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
              ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"), ("FONTSIZE", (0, 0), (-1, -1), 6.5),
              ("BACKGROUND", (0, 1), (-1, 1), hx(CLARO)), ("FONTSIZE", (0, 1), (-1, 1), 5.5),
              ("ALIGN", (2, 0), (-1, -1), "CENTER"), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
              ("GRID", (0, 0), (-1, -1), 0.25, hx("BFBFBF")), ("TOPPADDING", (0, 0), (-1, -1), 1.2),
              ("BOTTOMPADDING", (0, 0), (-1, -1), 1.2), ("LEFTPADDING", (0, 0), (-1, -1), 1.5),
              ("RIGHTPADDING", (0, 0), (-1, -1), 1.5)]
    for k in range(n_fijas):
        estilo.append(("SPAN", (k, 0), (k, 1)))
    for k in range(len(finales)):
        estilo.append(("SPAN", (col_fin + k, 0), (col_fin + k, 1)))
    estilo += [("BACKGROUND", (0, 1), (n_fijas - 1, 1), hx(AZUL)), ("BACKGROUND", (col_fin, 1), (-1, 1), hx(AZUL)),
               ("FONTSIZE", (2, 2), (3, -1), 5.8)]
    for m in range(12):
        c0 = col_mes + m * SEMANAS
        estilo += [("SPAN", (c0, 0), (c0 + SEMANAS - 1, 0)), ("LINEBEFORE", (c0, 0), (c0, -1), 0.9, hx(AZUL))]
        if m % 2:
            estilo.append(("BACKGROUND", (c0, 0), (c0 + SEMANAS - 1, 0), hx("2F5597")))

    for s in mapa:
        filas.append([Paragraph(f"<b>SECTOR: {escape(s['sector'].upper())}</b>",
                                ParagraphStyle("s", fontSize=7.5, leading=9, textColor=colors.white))] + [""] * (ncols - 1))
        n = len(filas) - 1
        estilo += [("SPAN", (0, n), (-1, n)), ("BACKGROUND", (0, n), (-1, n), hx(NARANJA))]
        for m in s["maquinas"]:
            filas.append([Paragraph(escape(m["codigo"]), chico_b), Paragraph(escape(m["nombre"]), chico_b)] + [""] * (ncols - 2))
            n = len(filas) - 1
            estilo += [("SPAN", (1, n), (n_fijas - 1, n)), ("BACKGROUND", (0, n), (-1, n), hx(CLARO))]
            for f in m["planes"]:
                fila = ["", Paragraph(("<i>%s</i>" if f["ejecucion"] == "Compra" else "%s") % escape(f["plan"]), chico),
                        f["frecuencia"], f["ejecucion"], f"{f['hh']:g}" if f["hh"] else "", f"{f['hp']:g}" if f["hp"] else "",
                        _gs(f["costo"]) if f["costo"] else ""]
                n = len(filas)
                estilo += [("BACKGROUND", (2, n), (2, n), hx(f["fondo"])), ("TEXTCOLOR", (2, n), (2, n), hx(f["letra"])),
                           ("ALIGN", (4, n), (6, n), "RIGHT")]
                for mes in range(1, 13):
                    marcas = celdas_mes(f, mes)
                    for sem in range(1, SEMANAS + 1):
                        if sem in marcas:
                            texto, hecho = marcas[sem]
                            fondo, letra = COLOR_REALIZADO if hecho else (f["fondo"], f["letra"])
                            col = col_mes + (mes - 1) * SEMANAS + sem - 1
                            estilo += [("BACKGROUND", (col, n), (col, n), hx(fondo)), ("TEXTCOLOR", (col, n), (col, n), hx(letra)),
                                       ("FONTNAME", (col, n), (col, n), "Helvetica-Bold"), ("FONTSIZE", (col, n), (col, n), 5.5)]
                            fila.append("v" if hecho else texto)
                        else:
                            fila.append("")
                fila += [str(f["veces"]), _gs(f["costo_anual"]) if f["costo_anual"] else ""]
                filas.append(fila)

    tot = totales_por_mes(mapa)
    for nombre, clave, fmt in [("PREVENTIVOS PROGRAMADOS", "eventos", lambda v: f"{v:.0f}"),
                               ("HORAS-HOMBRE", "hh", lambda v: f"{v:.1f}"),
                               ("HORAS CON MÁQUINA PARADA", "hp", lambda v: f"{v:.1f}"),
                               ("COSTO ESTIMADO (GS.)", "costo", _gs)]:
        fila = [Paragraph(f"<b>{nombre}</b>", ParagraphStyle("t", fontSize=6.5, leading=7.5, textColor=colors.white,
                                                            alignment=2))] + [""] * (n_fijas - 1)
        for mes in range(1, 13):
            v = tot[mes][clave]
            fila += [fmt(v) if v else ""] + [""] * (SEMANAS - 1)
        total = sum(t[clave] for t in tot.values())
        fila += [fmt(total) if total else ""] + [""] * (len(finales) - 1)
        n = len(filas)
        filas.append(fila)
        estilo += [("SPAN", (0, n), (n_fijas - 1, n)), ("BACKGROUND", (0, n), (n_fijas - 1, n), hx(AZUL)),
                   ("BACKGROUND", (col_mes, n), (col_fin - 1, n), hx(CLARO)), ("FONTNAME", (0, n), (-1, n), "Helvetica-Bold"),
                   ("FONTSIZE", (col_mes, n), (-1, n), 6), ("SPAN", (col_fin, n), (-1, n)),
                   ("BACKGROUND", (col_fin, n), (-1, n), hx(NARANJA)), ("TEXTCOLOR", (col_fin, n), (-1, n), colors.white)]
        for mes in range(12):
            c0 = col_mes + mes * SEMANAS
            estilo.append(("SPAN", (c0, n), (c0 + SEMANAS - 1, n)))

    tabla = Table(filas, colWidths=anchos, repeatRows=2)
    tabla.setStyle(TableStyle(estilo))
    historia.append(tabla)
    historia.append(Spacer(1, 0.3 * cm))

    leyenda = [(e, fo, le) for _, e, _, fo, le in FRECUENCIAS] + [("Compra", *COLOR_COMPRA), ("Realizado (v)", *COLOR_REALIZADO)]
    ley = Table([[Paragraph(f"<b>{escape(t)}</b>", ParagraphStyle("l", fontSize=7, textColor=hx(le), alignment=1))
                  for t, _, le in leyenda]], colWidths=[2.6 * cm] * len(leyenda), hAlign="LEFT")
    ley.setStyle(TableStyle([("BACKGROUND", (k, 0), (k, 0), hx(fo)) for k, (_, fo, _) in enumerate(leyenda)]
                            + [("VALIGN", (0, 0), (-1, -1), "MIDDLE")]))
    historia.append(ley)
    historia.append(Spacer(1, 0.2 * cm))
    historia.append(Paragraph("Los números de cada semana (S1 = días 1 a 7, S2 = 8 a 14…) son el día programado.", sub))
    historia.append(Spacer(1, 0.9 * cm))
    firmas = Table([["_" * 32, "_" * 32], ["Elaboró: Mantenimiento", "Aprobó: Gerencia"]], colWidths=[ancho / 2] * 2)
    firmas.setStyle(TableStyle([("ALIGN", (0, 0), (-1, -1), "CENTER"), ("FONTSIZE", (0, 0), (-1, -1), 9)]))
    historia.append(firmas)

    def pie(canvas, doc_):
        canvas.saveState()
        canvas.setFont("Helvetica", 7)
        canvas.setFillColor(hx("7F7F7F"))
        canvas.drawString(0.8 * cm, 0.5 * cm, f"{empresa} · Plan anual de mantenimiento preventivo {anio}")
        canvas.drawRightString(pagina[0] - 0.8 * cm, 0.5 * cm, f"Página {doc_.page}")
        canvas.restoreState()

    doc.build(historia, onFirstPage=pie, onLaterPages=pie)
    return buf.getvalue()


# ------------------------------------------------------------------
# Vista en pantalla
# ------------------------------------------------------------------
def tabla_vista(mapa):
    """Filas para la vista previa: sector, máquina, plan, frecuencia y, por mes, los días programados."""
    filas = []
    for s in mapa:
        for m in s["maquinas"]:
            for f in m["planes"]:
                fila = {"Sector": s["sector"], "Máquina": m["nombre"], "Plan": f["plan"], "Frecuencia": f["frecuencia"],
                        "_fondo": f["fondo"], "_letra": f["letra"]}
                for mes in range(1, 13):
                    hechos = {d.day for d in f["realizadas"] if d.month == mes}
                    prog = {d.day for d in f["programadas"] if d.month == mes}
                    dias = sorted(prog | hechos)
                    if len(dias) > 2:                            # semanales y quincenales: cuántas veces, para que entre
                        fila[MESES_ABR[mes - 1]] = f"{len(prog)}×" + (f" (✓{len(hechos)})" if hechos else "")
                    else:
                        fila[MESES_ABR[mes - 1]] = " ".join(f"✓{d:02d}" if d in hechos else f"{d:02d}" for d in dias)
                fila["Veces"] = f["veces"]
                filas.append(fila)
    return filas
