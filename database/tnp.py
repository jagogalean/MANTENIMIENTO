"""
Tiempo No Productivo (TNP) y Four Panel (Fase 4) — lógica pura (sin Streamlit ni base).

- leer_export(): lee el Excel del registro de paradas del sistema de producción. Tiene dos columnas
  «Código»: la primera es el id del evento y la segunda la causa (el código que se analiza).
- Mapeo de causas al árbol (máquina + código + subcódigo -> nodo), igual que _tnp_resolver_activo en la base.
- Four Panel por línea y año: (1) TNP mensual vs. objetivo y años anteriores, (2) Top 10 razones del mes
  por código y subcódigo, (3) comparativa anual de causas, (4) plan de acción.
- MTBF y MTTR por máquina y componente con las paradas del grupo Mantenimiento.
- Excel (con gráficos nativos y hoja de datos para Power BI) y PDF con el formato de la empresa.
"""
import io
import re
import unicodedata
from collections import defaultdict
from datetime import date, datetime, time, timedelta

MESES = ["Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio", "Julio", "Agosto", "Septiembre", "Octubre",
         "Noviembre", "Diciembre"]
MESES_ABR = ["Ene", "Feb", "Mar", "Abr", "May", "Jun", "Jul", "Ago", "Sep", "Oct", "Nov", "Dic"]
ESTADOS_ACCION = ["Pendiente", "En proceso", "OK finalizado"]
COLOR_ESTADO = {"Pendiente": "C00000", "En proceso": "F2B800", "OK finalizado": "70AD47"}
GRUPO_MANTENIMIENTO = "Mantenimiento"
AZUL, NARANJA, CLARO = "1F3A5F", "F28C28", "EAF0F7"
PALETA = ["1F3A5F", "F28C28", "2E75B6", "70AD47", "C00000", "7F7F7F", "9DC3E6", "F4B183", "A9D18E", "FFD966",
          "8064A2", "4BACC6"]
SIN_SUBCODIGO = "(sin subcódigo)"


# ------------------------------------------------------------------
# Lectura del export
# ------------------------------------------------------------------
def _clave(texto):
    plano = unicodedata.normalize("NFKD", str(texto or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "", plano)


def _txt(v):
    if v is None:
        return None
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    s = str(v).strip()
    return s or None


def a_datetime(v):
    if v in (None, ""):
        return None
    if isinstance(v, datetime):
        return v.replace(second=0, microsecond=0, tzinfo=None)
    if isinstance(v, date):
        return datetime(v.year, v.month, v.day)
    if isinstance(v, (int, float)) and 20000 < v < 80000:       # número de serie de Excel
        return (datetime(1899, 12, 30) + timedelta(days=float(v))).replace(second=0, microsecond=0)
    s = str(v).strip()
    for fmt in ("%d/%m/%Y %H:%M", "%d/%m/%Y %H:%M:%S", "%d/%m/%y %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M",
                "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M", "%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y %H:%M"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            pass
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).replace(tzinfo=None, second=0, microsecond=0)
    except ValueError:
        return None


def _num(v):
    if v in (None, ""):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, time):
        return v.hour * 60 + v.minute
    s = str(v).strip().replace(".", "").replace(",", ".") if re.match(r"^\d{1,3}(\.\d{3})+(,\d+)?$", str(v).strip()) \
        else str(v).strip().replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


# nombre normalizado de la columna -> campo (el primer «Código» es el evento, el segundo la causa)
ENCABEZADOS = {
    "maquina": "maquina", "linea": "maquina",
    "horainicio": "inicio", "inicio": "inicio", "fechainicio": "inicio",
    "horafin": "fin", "fin": "fin", "fechafin": "fin",
    "minutos": "minutos", "min": "minutos", "duracionmin": "minutos",
    "usuario": "usuario", "turno": "turno", "grupo": "grupo",
    "subcodigo": "subcodigo", "motivo": "motivo", "observaciones": "observaciones", "observacion": "observaciones",
    "codigoevento": "codigo_evento", "idevento": "codigo_evento", "evento": "codigo_evento",
    "codigocausa": "codigo", "causa": "codigo",
}


def _mapear_encabezados(fila):
    campos = {}
    codigos = []
    for i, v in enumerate(fila):
        k = _clave(v)
        if not k:
            continue
        if k == "codigo":
            codigos.append(i)
            continue
        campo = ENCABEZADOS.get(k)
        if campo and campo not in campos:
            campos[campo] = i
    for i in codigos:                               # «Código» repetido: 1º evento, 2º causa
        if "codigo_evento" not in campos:
            campos["codigo_evento"] = i
        elif "codigo" not in campos:
            campos["codigo"] = i
    return campos


def leer_export(contenido: bytes):
    """Excel (o CSV) del registro de paradas -> (filas, avisos). Cada fila es un dict con los campos de registro_paradas."""
    avisos = []
    if contenido[:4] == b"\xd0\xcf\x11\xe0":
        raise ValueError("Es un .xls antiguo: abrilo en Excel y guardalo como .xlsx (Libro de Excel), después subilo.")
    if contenido[:2] != b"PK":
        hojas = [_leer_csv(contenido)]
    else:
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(contenido), read_only=True, data_only=True)
        hojas = [list(ws.iter_rows(values_only=True)) for ws in wb.worksheets]
    for filas_hoja in hojas:
        for n, fila in enumerate(filas_hoja[:15]):
            campos = _mapear_encabezados(fila or [])
            if {"codigo_evento", "maquina", "inicio"} <= set(campos):
                return _convertir(filas_hoja[n + 1:], campos, n + 2, avisos), avisos
    raise ValueError("No encontré las columnas del registro de paradas (Código, Máquina, Hora Inicio, Minutos, ...). "
                     "Revisá que sea el export del sistema de producción.")


def _leer_csv(contenido):
    import csv
    for cod in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            texto = contenido.decode(cod)
            break
        except UnicodeDecodeError:
            continue
    try:
        dialecto = csv.Sniffer().sniff(texto[:4000], delimiters=";,\t")
    except csv.Error:
        dialecto = csv.excel
    return [tuple(f) for f in csv.reader(io.StringIO(texto), dialecto)]


def _convertir(filas, campos, primera, avisos):
    salida, vistos = [], {}
    for n, fila in enumerate(filas, start=primera):
        if not fila or all(v in (None, "") for v in fila):
            continue
        def val(c, fila=fila):
            return fila[campos[c]] if c in campos and campos[c] < len(fila) else None
        evento = _num(val("codigo_evento"))
        maquina = _txt(val("maquina"))
        inicio = a_datetime(val("inicio"))
        if evento is None or not maquina or inicio is None:
            avisos.append(f"Fila {n}: falta el código del evento, la máquina o la hora de inicio; no se carga.")
            continue
        fin = a_datetime(val("fin"))
        minutos = _num(val("minutos"))
        if minutos is None and fin:
            minutos = max((fin - inicio).total_seconds() / 60, 0)
        if minutos is None:
            avisos.append(f"Fila {n}: sin minutos ni hora de fin; se carga con 0 minutos.")
            minutos = 0
        f = {"codigo_evento": int(evento), "maquina": maquina, "inicio": inicio, "fin": fin,
             "minutos": round(float(minutos), 2), "usuario": _txt(val("usuario")), "turno": _txt(val("turno")),
             "grupo": _txt(val("grupo")), "codigo": _txt(val("codigo")), "subcodigo": _txt(val("subcodigo")),
             "motivo": _txt(val("motivo")), "observaciones": _txt(val("observaciones"))}
        if f["codigo_evento"] in vistos:
            avisos.append(f"Fila {n}: el evento {f['codigo_evento']} está repetido en el archivo; queda el último.")
            salida[vistos[f["codigo_evento"]]] = f
            continue
        vistos[f["codigo_evento"]] = len(salida)
        salida.append(f)
    return salida


def para_rpc(filas):
    """Filas -> JSON para rpc_tnp_importar."""
    iso = lambda d: d.strftime("%Y-%m-%d %H:%M:%S") if isinstance(d, datetime) else d
    return [{**f, "inicio": iso(f["inicio"]), "fin": iso(f.get("fin"))} for f in filas]


def resumen_carga(filas, existentes_ids=()):
    existentes = set(existentes_ids)
    nuevos = [f for f in filas if f["codigo_evento"] not in existentes]
    return {"filas": len(filas), "nuevos": len(nuevos), "ya_cargados": len(filas) - len(nuevos),
            "lineas": sorted({f["maquina"] for f in filas}),
            "desde": min((f["inicio"] for f in filas), default=None), "hasta": max((f["inicio"] for f in filas), default=None),
            "horas": round(sum(f["minutos"] for f in filas) / 60, 1)}


# ------------------------------------------------------------------
# Mapeo de causas al árbol
# ------------------------------------------------------------------
def _k(v):
    return (str(v or "").strip()).lower()


def resolver_activo(mapeos, maquina, codigo, subcodigo):
    """Igual que _tnp_resolver_activo: máquina+código+subcódigo, si no máquina+código, si no la máquina sola."""
    mejor, nivel = None, -1
    for m in mapeos or []:
        if _k(m.get("maquina")) != _k(maquina):
            continue
        mc, ms = m.get("codigo"), m.get("subcodigo")
        if mc is None and ms is not None:
            continue
        if mc is not None and _k(mc) != _k(codigo):
            continue
        if ms is not None and _k(ms) != _k(subcodigo):
            continue
        n = (ms is not None) * 2 + (mc is not None)
        if n > nivel:
            mejor, nivel = m.get("activo_id"), n
    return mejor


def pares_sin_mapear(registros, mapeos):
    """Pares máquina + código + subcódigo sin mapeo propio (quedan en la máquina raíz o sin nodo).
    Devuelve [{maquina, codigo, subcodigo, eventos, horas, activo_actual}] con lo de más horas primero."""
    propios = {(_k(m.get("maquina")), _k(m.get("codigo")), _k(m.get("subcodigo"))) for m in mapeos or [] if m.get("codigo")}
    por_codigo = {(_k(m.get("maquina")), _k(m.get("codigo"))) for m in mapeos or []
                  if m.get("codigo") and not m.get("subcodigo")}
    pares = {}
    for r in registros:
        if not r.get("codigo"):
            continue
        clave = (_k(r["maquina"]), _k(r["codigo"]), _k(r.get("subcodigo")))
        if clave in propios or clave[:2] in por_codigo:
            continue
        p = pares.setdefault(clave, {"maquina": r["maquina"], "codigo": r["codigo"], "subcodigo": r.get("subcodigo"),
                                     "eventos": 0, "horas": 0.0, "activo_actual": r.get("activo_id")})
        p["eventos"] += 1
        p["horas"] += horas(r)
    return sorted(pares.values(), key=lambda p: (-p["horas"], p["maquina"], p["codigo"]))


def maquinas_sin_raiz(registros, mapeos):
    con = {_k(m.get("maquina")) for m in mapeos or [] if not m.get("codigo")}
    return sorted({r["maquina"] for r in registros if _k(r["maquina"]) not in con})


# ------------------------------------------------------------------
# Four Panel
# ------------------------------------------------------------------
def horas(r):
    return float(r.get("minutos") or 0) / 60


def _inicio(r):
    return r["inicio"] if isinstance(r.get("inicio"), datetime) else a_datetime(r.get("inicio"))


def es_mantenimiento(r):
    return _k(r.get("grupo")).startswith("manten")


def filtrar(registros, linea=None, anio=None, mes=None, solo_mantenimiento=False, grupos=None):
    salida = []
    for r in registros:
        d = _inicio(r)
        if d is None:
            continue
        if linea and _k(r.get("maquina")) != _k(linea):
            continue
        if anio and d.year != anio:
            continue
        if mes and d.month != mes:
            continue
        if solo_mantenimiento and not es_mantenimiento(r):
            continue
        if grupos and r.get("grupo") not in grupos:
            continue
        salida.append(r)
    return salida


def lineas(registros):
    return sorted({r["maquina"] for r in registros if r.get("maquina")}, key=str.casefold)


def grupos(registros):
    return sorted({r["grupo"] for r in registros if r.get("grupo")}, key=str.casefold)


def objetivo_por_mes(objetivos, linea, anio):
    salida = [None] * 12
    for o in objetivos or []:
        if _k(o.get("linea")) == _k(linea) and int(o.get("anio") or 0) == anio and 1 <= int(o.get("mes") or 0) <= 12:
            salida[int(o["mes"]) - 1] = float(o.get("horas") or 0)
    return salida


def mensual(registros, linea, anio, solo_mantenimiento=False, objetivos=None):
    """Panel 1: [{mes, horas, objetivo, diferencia}] de los 12 meses."""
    por_mes = [0.0] * 12
    for r in filtrar(registros, linea, anio, solo_mantenimiento=solo_mantenimiento):
        por_mes[_inicio(r).month - 1] += horas(r)
    obj = objetivo_por_mes(objetivos, linea, anio)
    return [{"mes": m + 1, "nombre": MESES_ABR[m], "horas": round(por_mes[m], 1), "objetivo": obj[m],
             "diferencia": round(por_mes[m] - obj[m], 1) if obj[m] is not None else None} for m in range(12)]


def anios_anteriores(registros, anteriores_manual, linea, anio, cuantos=3, solo_mantenimiento=False):
    """Totales de los años anteriores: del registro si hay datos de ese año, si no los cargados a mano."""
    manual = {int(a["anio"]): float(a.get("horas") or 0) for a in anteriores_manual or []
              if _k(a.get("linea")) == _k(linea)}
    salida = []
    for a in range(anio - cuantos, anio):
        datos = filtrar(registros, linea, a, solo_mantenimiento=solo_mantenimiento)
        if datos:
            salida.append({"anio": a, "horas": round(sum(horas(r) for r in datos), 1), "origen": "registro"})
        elif a in manual:
            salida.append({"anio": a, "horas": round(manual[a], 1), "origen": "cargado a mano"})
    return salida


def top_razones(registros, linea, anio, mes, n=10, solo_mantenimiento=False):
    """Panel 2: las n causas (código) con más horas del mes, con el detalle por subcódigo."""
    por = defaultdict(lambda: defaultdict(float))
    eventos = defaultdict(int)
    for r in filtrar(registros, linea, anio, mes, solo_mantenimiento):
        codigo = r.get("codigo") or "(sin código)"
        por[codigo][r.get("subcodigo") or SIN_SUBCODIGO] += horas(r)
        eventos[codigo] += 1
    filas = [{"codigo": c, "horas": round(sum(s.values()), 2), "eventos": eventos[c],
              "subcodigos": {k: round(v, 2) for k, v in sorted(s.items(), key=lambda x: -x[1])}} for c, s in por.items()]
    filas.sort(key=lambda f: (-f["horas"], f["codigo"]))
    return filas[:n]


def causas_del_anio(registros, linea, anio, hasta_mes=12, solo_mantenimiento=False):
    """Panel 3: acumulado del año por causa (código), con el total por mes."""
    por = defaultdict(lambda: [0.0] * 12)
    for r in filtrar(registros, linea, anio, solo_mantenimiento=solo_mantenimiento):
        m = _inicio(r).month
        if m <= hasta_mes:
            por[r.get("codigo") or "(sin código)"][m - 1] += horas(r)
    filas = [{"codigo": c, "horas": round(sum(v), 2), "por_mes": [round(x, 2) for x in v]} for c, v in por.items()]
    filas.sort(key=lambda f: (-f["horas"], f["codigo"]))
    return filas


def con_accion(acciones, linea, anio, mes):
    """Códigos que ya tienen acción en el plan de ese mes (para el ✓ del Top 10)."""
    return {_k(a.get("codigo")) for a in acciones or []
            if _k(a.get("linea")) == _k(linea) and int(a.get("anio") or 0) == anio and int(a.get("mes") or 0) == mes
            and a.get("codigo")}


def acciones_de(acciones, linea, anio, mes=None):
    salida = [a for a in acciones or [] if _k(a.get("linea")) == _k(linea) and int(a.get("anio") or 0) == anio
              and (mes is None or int(a.get("mes") or 0) == mes)]
    return sorted(salida, key=lambda a: (int(a.get("mes") or 0), ESTADOS_ACCION.index(a["estado"])
                                         if a.get("estado") in ESTADOS_ACCION else 9, a.get("id") or 0))


def four_panel(registros, linea, anio, mes, objetivos=None, anteriores=None, acciones=None, solo_mantenimiento=False):
    """Todo lo que muestran la pantalla, el Excel y el PDF."""
    mens = mensual(registros, linea, anio, solo_mantenimiento, objetivos)
    hechas = con_accion(acciones, linea, anio, mes)
    top = top_razones(registros, linea, anio, mes, 10, solo_mantenimiento)
    for t in top:
        t["con_accion"] = _k(t["codigo"]) in hechas
    total_anio = round(sum(m["horas"] for m in mens[:mes]), 1)
    obj_anio = [m["objetivo"] for m in mens[:mes] if m["objetivo"] is not None]
    return {
        "linea": linea, "anio": anio, "mes": mes, "solo_mantenimiento": solo_mantenimiento,
        "mensual": mens, "anteriores": anios_anteriores(registros, anteriores, linea, anio, 3, solo_mantenimiento),
        "top": top, "causas": causas_del_anio(registros, linea, anio, mes, solo_mantenimiento),
        "acciones": acciones_de(acciones, linea, anio),
        "horas_mes": mens[mes - 1]["horas"], "objetivo_mes": mens[mes - 1]["objetivo"],
        "horas_acumuladas": total_anio, "objetivo_acumulado": round(sum(obj_anio), 1) if obj_anio else None,
        "eventos_mes": len(filtrar(registros, linea, anio, mes, solo_mantenimiento)),
    }


# ------------------------------------------------------------------
# MTBF y MTTR por máquina y componente (grupo Mantenimiento)
# ------------------------------------------------------------------
def mtbf_mttr(registros, maquinas, desde, hasta, incluir_subarbol=True):
    """[{activo_id, eventos, horas_paro, mttr_h, mtbf_h}] para cada nodo con paradas de mantenimiento en el período.
    MTTR = horas de parada / eventos; MTBF = (horas del período - horas de parada) / eventos."""
    from database.arbol import Arbol
    arbol = Arbol(maquinas)
    horas_periodo = max((datetime.combine(hasta, time.max) - datetime.combine(desde, time.min)).total_seconds() / 3600, 0)
    directo = defaultdict(lambda: [0, 0.0])
    for r in registros:
        d = _inicio(r)
        if not es_mantenimiento(r) or r.get("activo_id") is None or d is None or not (desde <= d.date() <= hasta):
            continue
        directo[r["activo_id"]][0] += 1
        directo[r["activo_id"]][1] += horas(r)
    total = defaultdict(lambda: [0, 0.0])
    for nodo, (n, h) in directo.items():
        destinos = [nodo] + (arbol.ancestros(nodo) if incluir_subarbol and nodo in arbol.nodos else [])
        for x in destinos:
            total[x][0] += n
            total[x][1] += h
    salida = []
    for nodo, (n, h) in total.items():
        salida.append({"activo_id": nodo, "ruta": arbol.ruta(nodo) if nodo in arbol.nodos else str(nodo),
                       "nivel": len(arbol.ancestros(nodo)) if nodo in arbol.nodos else 0,
                       "eventos": n, "horas_paro": round(h, 2), "mttr_h": round(h / n, 2) if n else None,
                       "mtbf_h": round((horas_periodo - h) / n, 1) if n else None})
    salida.sort(key=lambda f: (f["ruta"]))
    return salida


def eventos_del_nodo(registros, ids):
    """Paradas registradas en un nodo y lo que cuelga (para la ficha del árbol)."""
    return sorted([r for r in registros if r.get("activo_id") in ids], key=lambda r: _inicio(r) or datetime.min,
                  reverse=True)


# ------------------------------------------------------------------
# Excel y PDF
# ------------------------------------------------------------------
SPEC_DATOS = [
    ("codigo_evento", "Código del evento en el sistema de producción", "entero"),
    ("maquina", "Máquina / línea del export", "texto"),
    ("inicio", "Hora de inicio", "fechahora"), ("fin", "Hora de fin", "fechahora"),
    ("anio", "Año del inicio", "entero"), ("mes", "Mes del inicio (1 a 12)", "entero"),
    ("minutos", "Minutos de parada", "decimal"), ("horas", "Horas de parada", "decimal"),
    ("turno", "Turno", "texto"), ("grupo", "Grupo (Mantenimiento, Comercialización, ...)", "texto"),
    ("codigo", "Código de la causa", "texto"), ("subcodigo", "Subcódigo", "texto"),
    ("motivo", "Motivo", "texto"), ("observaciones", "Observaciones", "texto"),
    ("activo_id", "Nodo del árbol de activos (mapeo de causas)", "entero"), ("ruta", "Ruta del nodo", "texto"),
]


def filas_datos(registros, maquinas=None):
    from database.arbol import Arbol
    arbol = Arbol(maquinas or [])
    salida = []
    for r in registros:
        d = _inicio(r)
        fin = r["fin"] if isinstance(r.get("fin"), datetime) else a_datetime(r.get("fin"))
        salida.append({**{c: r.get(c) for c, _, _ in SPEC_DATOS}, "inicio": d, "fin": fin,
                       "anio": d.year if d else None, "mes": d.month if d else None,
                       "minutos": float(r.get("minutos") or 0), "horas": round(horas(r), 2),
                       "ruta": arbol.ruta(r["activo_id"]) if r.get("activo_id") in arbol.nodos else None})
    return salida


def _titulo_panel(fp):
    return (f"FOUR PANEL · TIEMPO NO PRODUCTIVO · {fp['linea']} · {MESES[fp['mes'] - 1].upper()} {fp['anio']}"
            + (" · GRUPO MANTENIMIENTO" if fp["solo_mantenimiento"] else ""))


def excel_four_panel(fp, registros_datos=None, maquinas=None, empresa="Vitopel Paraguay", generado_por=""):
    """Libro: «Four Panel» (los 4 paneles con gráficos), «Top 10», «Causas del año», «Plan de acción» y «Datos»."""
    from openpyxl import Workbook
    from openpyxl.chart import BarChart, LineChart, Reference
    from openpyxl.drawing.image import Image as XLImage
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.table import Table, TableStyleInfo

    fino = Side(style="thin", color="BFBFBF")
    borde = Border(left=fino, right=fino, top=fino, bottom=fino)
    relleno = lambda c: PatternFill("solid", fgColor=c)
    cab_font = Font(bold=True, color="FFFFFF", size=10)

    def encabezado_tabla(ws, fila, col, titulos):
        for i, t in enumerate(titulos):
            c = ws.cell(fila, col + i, t)
            c.font, c.fill, c.border = cab_font, relleno(AZUL), borde
            c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

    def titulo_seccion(ws, fila, col, texto, hasta_col):
        ws.merge_cells(start_row=fila, start_column=col, end_row=fila, end_column=hasta_col)
        c = ws.cell(fila, col, texto)
        c.font, c.fill = Font(bold=True, size=12, color="FFFFFF"), relleno(NARANJA)
        c.alignment = Alignment(horizontal="left", vertical="center", indent=1)
        ws.row_dimensions[fila].height = 20

    wb = Workbook()
    ws = wb.active
    ws.title = "Four Panel"
    ws.sheet_view.showGridLines = False
    ws.sheet_properties.tabColor = AZUL
    for col, ancho in zip("ABCDEFGHIJKLMNOPQRSTUVWXYZ", [14] + [9.5] * 25):
        ws.column_dimensions[col].width = ancho
    ws.row_dimensions[1].height = 34
    ws.merge_cells("C1:Z1")
    t = ws.cell(1, 3, _titulo_panel(fp))
    t.font, t.alignment = Font(size=16, bold=True, color=AZUL), Alignment(vertical="center")
    ws.merge_cells("C2:Z2")
    s = ws.cell(2, 3, f"{empresa} · Mantenimiento · Emitido el {date.today():%d/%m/%Y}"
                + (f" por {generado_por}" if generado_por else ""))
    s.font = Font(size=10, color="595959")
    try:
        from database.excel_marca import _logo
        logo = _logo()
        if logo:
            img = XLImage(logo)
            img.height, img.width = 46, 92
            ws.add_image(img, "A1")
    except Exception:
        pass
    for c in range(1, 27):
        ws.cell(3, c).border = Border(bottom=Side(style="thick", color=NARANJA))

    # Panel 1: TNP mensual vs objetivo (tabla + gráfico)
    titulo_seccion(ws, 5, 1, "1 · TNP mensual vs. objetivo (horas)", 14)
    encabezado_tabla(ws, 6, 1, ["", *MESES_ABR, "Total"])
    filas_p1 = [("TNP real", [m["horas"] for m in fp["mensual"]]),
                ("Objetivo", [m["objetivo"] for m in fp["mensual"]]),
                ("Diferencia", [m["diferencia"] for m in fp["mensual"]])]
    for i, (nombre, valores) in enumerate(filas_p1):
        f = 7 + i
        c = ws.cell(f, 1, nombre)
        c.font, c.border, c.fill = Font(bold=True), borde, relleno(CLARO)
        for m, v in enumerate(valores):
            celda = ws.cell(f, 2 + m, v)
            celda.number_format, celda.border = "0.0", borde
            if nombre == "Diferencia" and v is not None:
                celda.font = Font(color="C00000" if v > 0 else "548235", bold=True)
        tot = [v for v in valores if v is not None]
        ct = ws.cell(f, 14, round(sum(tot), 1) if tot else None)
        ct.number_format, ct.border, ct.font = "0.0", borde, Font(bold=True)
    fila = 11
    if fp["anteriores"]:
        ws.cell(fila, 1, "Años anteriores").font = Font(bold=True, color=AZUL)
        for i, a in enumerate(fp["anteriores"]):
            ws.cell(fila + 1 + i, 1, a["anio"]).border = borde
            c = ws.cell(fila + 1 + i, 2, a["horas"])
            c.number_format, c.border = "0.0", borde
            ws.cell(fila + 1 + i, 3, f"total · {a['origen']}").font = Font(size=8, italic=True, color="7F7F7F")
        fila += len(fp["anteriores"]) + 2
    barras = BarChart()
    barras.type, barras.style = "col", 10
    barras.title, barras.y_axis.title = "TNP mensual vs. objetivo", "Horas"
    barras.add_data(Reference(ws, min_col=1, max_col=13, min_row=7, max_row=7), titles_from_data=True, from_rows=True)
    barras.set_categories(Reference(ws, min_col=2, max_col=13, min_row=6, max_row=6))
    barras.series[0].graphicalProperties.solidFill = AZUL
    linea = LineChart()
    linea.add_data(Reference(ws, min_col=1, max_col=13, min_row=8, max_row=8), titles_from_data=True, from_rows=True)
    linea.series[0].graphicalProperties.line.solidFill = NARANJA
    linea.series[0].graphicalProperties.line.width = 28000
    barras += linea
    barras.height, barras.width = 7.5, 18
    ws.add_chart(barras, "P5")

    # Panel 2: Top 10 del mes por código y subcódigo
    fila = max(fila, 22)
    titulo_seccion(ws, fila, 1, f"2 · Top 10 razones TNP de {MESES[fp['mes'] - 1].lower()} (horas)", 14)
    subcodigos = []
    for tfila in fp["top"]:
        for s in tfila["subcodigos"]:
            if s not in subcodigos:
                subcodigos.append(s)
    subcodigos = subcodigos[:10]
    encabezado_tabla(ws, fila + 1, 1, ["Causa", "Acción", "Eventos", "Horas", *subcodigos])
    for i, tfila in enumerate(fp["top"]):
        f = fila + 2 + i
        ws.cell(f, 1, tfila["codigo"]).border = borde
        ws.cell(f, 2, "✓" if tfila.get("con_accion") else "").alignment = Alignment(horizontal="center")
        ws.cell(f, 3, tfila["eventos"]).border = borde
        ch = ws.cell(f, 4, tfila["horas"])
        ch.number_format, ch.border, ch.font = "0.0", borde, Font(bold=True)
        for j, s in enumerate(subcodigos):
            c = ws.cell(f, 5 + j, tfila["subcodigos"].get(s))
            c.number_format, c.border = "0.0", borde
    if fp["top"] and subcodigos:
        apiladas = BarChart()
        apiladas.type, apiladas.grouping, apiladas.overlap, apiladas.style = "bar", "stacked", 100, 10
        apiladas.title = "Top 10 por causa y subcódigo"
        ult = fila + 1 + len(fp["top"])
        apiladas.add_data(Reference(ws, min_col=5, max_col=4 + len(subcodigos), min_row=fila + 1, max_row=ult),
                          titles_from_data=True)
        apiladas.set_categories(Reference(ws, min_col=1, min_row=fila + 2, max_row=ult))
        for k, serie in enumerate(apiladas.series):
            serie.graphicalProperties.solidFill = PALETA[k % len(PALETA)]
        apiladas.y_axis.title = "Horas"
        apiladas.x_axis.scaling.orientation = "maxMin"
        apiladas.height, apiladas.width = 9, 18
        ws.add_chart(apiladas, f"P{fila}")
    fila += max(len(fp["top"]), 1) + 4
    fila = max(fila, 42)

    # Panel 3: comparativa de causas del año
    titulo_seccion(ws, fila, 1, f"3 · Comparativa de causas {fp['anio']} (acumulado a {MESES[fp['mes'] - 1].lower()}, horas)", 14)
    encabezado_tabla(ws, fila + 1, 1, ["Causa", *MESES_ABR[:fp["mes"]], "Total"])
    causas = fp["causas"][:15]
    for i, cfila in enumerate(causas):
        f = fila + 2 + i
        ws.cell(f, 1, cfila["codigo"]).border = borde
        for m in range(fp["mes"]):
            c = ws.cell(f, 2 + m, cfila["por_mes"][m] or None)
            c.number_format, c.border = "0.0", borde
        ct = ws.cell(f, 2 + fp["mes"], cfila["horas"])
        ct.number_format, ct.border, ct.font = "0.0", borde, Font(bold=True)
    if causas:
        anual = BarChart()
        anual.type, anual.style = "bar", 10
        anual.title = "Acumulado anual por causa"
        anual.add_data(Reference(ws, min_col=2 + fp["mes"], min_row=fila + 1, max_row=fila + 1 + len(causas)),
                       titles_from_data=True)
        anual.set_categories(Reference(ws, min_col=1, min_row=fila + 2, max_row=fila + 1 + len(causas)))
        anual.series[0].graphicalProperties.solidFill = AZUL
        anual.x_axis.scaling.orientation = "maxMin"
        anual.legend = None
        anual.height, anual.width = 9, 18
        ws.add_chart(anual, f"P{fila}")
    fila += max(len(causas), 1) + 4
    fila = max(fila, fila)

    # Panel 4: plan de acción
    titulo_seccion(ws, fila, 1, "4 · Plan de acción", 14)
    encabezado_tabla(ws, fila + 1, 1, ["Mes", "Causa", "Issue", "", "", "Acción", "", "", "Responsable", "", "Fecha", "Estado", "OT"])
    for i, a in enumerate(fp["acciones"]):
        f = fila + 2 + i
        ws.cell(f, 1, MESES_ABR[int(a["mes"]) - 1])
        ws.cell(f, 2, a.get("codigo"))
        ws.merge_cells(start_row=f, start_column=3, end_row=f, end_column=5)
        ws.cell(f, 3, a.get("issue")).alignment = Alignment(wrap_text=True, vertical="top")
        ws.merge_cells(start_row=f, start_column=6, end_row=f, end_column=8)
        ws.cell(f, 6, a.get("accion")).alignment = Alignment(wrap_text=True, vertical="top")
        ws.merge_cells(start_row=f, start_column=9, end_row=f, end_column=10)
        ws.cell(f, 9, a.get("responsable"))
        fc = ws.cell(f, 11, a.get("fecha_compromiso") if isinstance(a.get("fecha_compromiso"), date)
                     else _fecha_o_none(a.get("fecha_compromiso")))
        fc.number_format = "dd/mm/yyyy"
        e = ws.cell(f, 12, a.get("estado"))
        e.fill, e.font = relleno(COLOR_ESTADO.get(a.get("estado"), "FFFFFF")), Font(bold=True, color="FFFFFF")
        ws.cell(f, 13, a.get("ot_codigo"))
        for c in range(1, 14):
            ws.cell(f, c).border = borde
        ws.row_dimensions[f].height = 30
    ws.page_setup.orientation, ws.page_setup.paperSize = "landscape", ws.PAPERSIZE_A3
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.oddFooter.center.text = "Página &P de &N"

    # Hojas de datos limpias (Power BI)
    def hoja(nombre, tabla, columnas, filas, formatos=None):
        h = wb.create_sheet(nombre)
        h.sheet_properties.tabColor = "7F8C9B"
        h.append(columnas)
        for f in filas:
            h.append(f)
        for i, c in enumerate(columnas, start=1):
            celda = h.cell(1, i)
            celda.font, celda.fill = cab_font, relleno(AZUL)
            h.column_dimensions[get_column_letter(i)].width = max(12, min(45, len(str(c)) + 4))
            for fila_n in range(2, len(filas) + 2):
                fmt = (formatos or {}).get(c)
                if fmt:
                    h.cell(fila_n, i).number_format = fmt
        h.freeze_panes = "A2"
        if filas:
            tab = Table(displayName=tabla, ref=f"A1:{get_column_letter(len(columnas))}{len(filas) + 1}")
            tab.tableStyleInfo = TableStyleInfo(name="TableStyleLight9", showRowStripes=True)
            h.add_table(tab)

    hoja("TNP mensual", "TNPMensual", ["linea", "anio", "mes", "horas_tnp", "objetivo_h", "diferencia_h"],
         [[fp["linea"], fp["anio"], m["mes"], m["horas"], m["objetivo"], m["diferencia"]] for m in fp["mensual"]])
    hoja("Top 10", "TNPTop10", ["linea", "anio", "mes", "codigo", "subcodigo", "horas", "con_accion"],
         [[fp["linea"], fp["anio"], fp["mes"], t_["codigo"], s, h, bool(t_.get("con_accion"))]
          for t_ in fp["top"] for s, h in t_["subcodigos"].items()])
    hoja("Causas del año", "TNPCausasAnio", ["linea", "anio", "mes", "codigo", "horas"],
         [[fp["linea"], fp["anio"], m + 1, c["codigo"], c["por_mes"][m]] for c in fp["causas"]
          for m in range(fp["mes"]) if c["por_mes"][m]])
    hoja("Plan de acción", "TNPAcciones",
         ["id", "linea", "anio", "mes", "codigo", "subcodigo", "issue", "accion", "responsable", "fecha_compromiso",
          "estado", "ot"],
         [[a.get("id"), a.get("linea"), a.get("anio"), a.get("mes"), a.get("codigo"), a.get("subcodigo"), a.get("issue"),
           a.get("accion"), a.get("responsable"), _fecha_o_none(a.get("fecha_compromiso")), a.get("estado"),
           a.get("ot_codigo")] for a in fp["acciones"]], {"fecha_compromiso": "dd/mm/yyyy"})
    if registros_datos is not None:
        datos = filas_datos(registros_datos, maquinas)
        hoja("Datos", "RegistroParadas", [c for c, _, _ in SPEC_DATOS], [[d[c] for c, _, _ in SPEC_DATOS] for d in datos],
             {"inicio": "dd/mm/yyyy hh:mm", "fin": "dd/mm/yyyy hh:mm", "horas": "0.00"})
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _fecha_o_none(v):
    if v in (None, ""):
        return None
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


def pdf_four_panel(fp, empresa="Vitopel Paraguay", generado_por=""):
    """A3 apaisado, 2 x 2 paneles como el Excel que se usa en las reuniones."""
    from xml.sax.saxutils import escape

    from reportlab.graphics.charts.barcharts import HorizontalBarChart, VerticalBarChart
    from reportlab.graphics.charts.legends import Legend
    from reportlab.graphics.shapes import Drawing, PolyLine, String
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A3, landscape
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import cm
    from reportlab.platypus import (
        Image,
        Paragraph,
        SimpleDocTemplate,
        Spacer,
        Table,
        TableStyle,
    )

    hx = lambda c: colors.HexColor("#" + c)
    buf = io.BytesIO()
    pagina = landscape(A3)
    doc = SimpleDocTemplate(buf, pagesize=pagina, leftMargin=0.8 * cm, rightMargin=0.8 * cm, topMargin=0.7 * cm,
                            bottomMargin=0.9 * cm, title=_titulo_panel(fp))
    ancho = pagina[0] - 1.6 * cm
    mitad = ancho / 2 - 0.2 * cm
    titulo = ParagraphStyle("t", fontSize=18, leading=22, fontName="Helvetica-Bold", textColor=hx(AZUL))
    sub = ParagraphStyle("s", fontSize=9.5, leading=12, textColor=hx("595959"))
    panel_t = ParagraphStyle("p", fontSize=11, leading=14, fontName="Helvetica-Bold", textColor=colors.white)
    chico = ParagraphStyle("c", fontSize=7, leading=8.5)

    cab = [Paragraph(escape(_titulo_panel(fp)), titulo),
           Paragraph(escape(f"{empresa} · Mantenimiento · Emitido el {date.today():%d/%m/%Y}"
                            + (f" por {generado_por}" if generado_por else "")), sub)]
    historia = []
    try:
        from database.excel_marca import _logo
        logo = _logo()
    except Exception:
        logo = None
    if logo:
        enc = Table([[Image(logo, width=3.4 * cm, height=1.6 * cm, kind="proportional"), cab]], colWidths=[3.9 * cm, None])
    else:
        enc = Table([[cab]])
    enc.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LINEBELOW", (0, 0), (-1, -1), 2, hx(NARANJA))]))
    historia += [enc, Spacer(1, 0.2 * cm)]

    alto_graf = 7.2 * cm

    # Panel 1
    d1 = Drawing(mitad, alto_graf)
    vb = VerticalBarChart()
    vb.x, vb.y, vb.width, vb.height = 32, 22, mitad - 50, alto_graf - 40
    reales = [m["horas"] for m in fp["mensual"]]
    vb.data = [reales]
    vb.categoryAxis.categoryNames = MESES_ABR
    vb.categoryAxis.labels.fontSize = 7
    vb.valueAxis.labels.fontSize = 7
    objetivos_ = [m["objetivo"] for m in fp["mensual"]]
    tope = max([v for v in reales + objetivos_ if v is not None] + [1]) * 1.15
    vb.valueAxis.valueMin, vb.valueAxis.valueMax = 0, tope
    vb.bars[0].fillColor = hx(AZUL)
    vb.barLabels.fontSize = 6
    vb.barLabelFormat = "%.1f"
    vb.barLabels.nudge = 6
    d1.add(vb)
    puntos = []
    paso = vb.width / 12
    for m, v in enumerate(objetivos_):
        if v is not None:
            puntos += [vb.x + paso * (m + 0.5), vb.y + vb.height * v / tope]
    if len(puntos) >= 4:
        d1.add(PolyLine(puntos, strokeColor=hx(NARANJA), strokeWidth=2))
    d1.add(String(vb.x, alto_graf - 10, "■ TNP real   ", fontSize=7, fillColor=hx(AZUL)))
    d1.add(String(vb.x + 50, alto_graf - 10, "— Objetivo", fontSize=7, fillColor=hx(NARANJA)))
    if fp["anteriores"]:
        texto = "   ".join(f"{a['anio']}: {a['horas']:.1f} h" for a in fp["anteriores"])
        d1.add(String(vb.x + 110, alto_graf - 10, "Años anteriores (total): " + texto, fontSize=7, fillColor=hx("595959")))
    tabla1 = [[""] + MESES_ABR + ["Total"],
              ["Real"] + [f"{v:.1f}" for v in reales] + [f"{sum(reales):.1f}"],
              ["Objetivo"] + [f"{v:.1f}" if v is not None else "—" for v in objetivos_]
              + [f"{sum(v for v in objetivos_ if v is not None):.1f}" if any(v is not None for v in objetivos_) else "—"]]
    t1 = Table(tabla1, colWidths=[1.5 * cm] + [(mitad - 3.0 * cm) / 12] * 12 + [1.5 * cm])
    t1.setStyle(TableStyle([("FONTSIZE", (0, 0), (-1, -1), 6.5), ("BACKGROUND", (0, 0), (-1, 0), hx(AZUL)),
                            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white), ("GRID", (0, 0), (-1, -1), 0.3, hx("BFBFBF")),
                            ("ALIGN", (1, 0), (-1, -1), "CENTER"), ("FONTNAME", (0, 1), (0, -1), "Helvetica-Bold")]))
    for m, mm in enumerate(fp["mensual"]):
        if mm["diferencia"] is not None:
            t1.setStyle(TableStyle([("TEXTCOLOR", (m + 1, 1), (m + 1, 1), hx("C00000" if mm["diferencia"] > 0 else "548235"))]))

    # Panel 2
    d2 = Drawing(mitad, alto_graf + 1.4 * cm)
    top = fp["top"]
    subcodigos = []
    for tfila in top:
        for s in tfila["subcodigos"]:
            if s not in subcodigos:
                subcodigos.append(s)
    subcodigos = subcodigos[:10]
    if top:
        hb = HorizontalBarChart()
        hb.x, hb.y, hb.width, hb.height = 150, 30, mitad - 175, alto_graf + 1.4 * cm - 45
        hb.data = [[t_["subcodigos"].get(s, 0) for t_ in reversed(top)] for s in subcodigos] or [[0]]
        hb.categoryAxis.categoryNames = [("• " if t_.get("con_accion") else "") + t_["codigo"][:32] for t_ in reversed(top)]
        hb.categoryAxis.labels.fontSize = 7
        hb.valueAxis.labels.fontSize = 7
        hb.categoryAxis.style = "stacked"
        hb.valueAxis.valueMin = 0
        for k in range(len(subcodigos)):
            hb.bars[k].fillColor = hx(PALETA[k % len(PALETA)])
        d2.add(hb)
        ley = Legend()
        ley.x, ley.y = 150, 12
        ley.fontSize, ley.columnMaximum, ley.alignment = 6.5, 1, "right"
        ley.dx, ley.dy, ley.deltax = 6, 6, 60
        ley.colorNamePairs = [(hx(PALETA[k % len(PALETA)]), s[:18]) for k, s in enumerate(subcodigos)]
        d2.add(ley)
    else:
        d2.add(String(20, alto_graf / 2, "Sin paradas registradas en el mes.", fontSize=9))

    # Panel 3
    causas = fp["causas"][:12]
    d3 = Drawing(mitad, alto_graf)
    if causas:
        hb3 = HorizontalBarChart()
        hb3.x, hb3.y, hb3.width, hb3.height = 150, 15, mitad - 175, alto_graf - 25
        hb3.data = [[c["horas"] for c in reversed(causas)]]
        hb3.categoryAxis.categoryNames = [c["codigo"][:32] for c in reversed(causas)]
        hb3.categoryAxis.labels.fontSize = 7
        hb3.valueAxis.labels.fontSize = 7
        hb3.valueAxis.valueMin = 0
        hb3.bars[0].fillColor = hx(AZUL)
        hb3.barLabels.fontSize = 6
        hb3.barLabelFormat = "%.1f"
        hb3.barLabels.nudge = 10
        d3.add(hb3)
    else:
        d3.add(String(20, alto_graf / 2, "Sin paradas registradas en el año.", fontSize=9))

    # Panel 4
    filas4 = [["Mes", "Causa", "Issue", "Acción", "Responsable", "Fecha", "Estado"]]
    for a in fp["acciones"][:18]:
        fecha = _fecha_o_none(a.get("fecha_compromiso"))
        filas4.append([MESES_ABR[int(a["mes"]) - 1], Paragraph(escape(a.get("codigo") or ""), chico),
                       Paragraph(escape(a.get("issue") or ""), chico), Paragraph(escape(a.get("accion") or ""), chico),
                       Paragraph(escape(a.get("responsable") or ""), chico), fecha.strftime("%d/%m/%Y") if fecha else "",
                       a.get("estado") or ""])
    t4 = Table(filas4, colWidths=[1.0 * cm, 3.2 * cm, None, None, 2.6 * cm, 1.8 * cm, 2.2 * cm], repeatRows=1)
    est4 = [("FONTSIZE", (0, 0), (-1, -1), 7), ("BACKGROUND", (0, 0), (-1, 0), hx(AZUL)),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white), ("GRID", (0, 0), (-1, -1), 0.3, hx("BFBFBF")),
            ("VALIGN", (0, 0), (-1, -1), "TOP")]
    for i, a in enumerate(fp["acciones"][:18], start=1):
        est4 += [("BACKGROUND", (6, i), (6, i), hx(COLOR_ESTADO.get(a.get("estado"), "FFFFFF"))),
                 ("TEXTCOLOR", (6, i), (6, i), colors.white), ("FONTNAME", (6, i), (6, i), "Helvetica-Bold")]
    w4 = mitad - 10.8 * cm
    t4._argW = [1.0 * cm, 3.2 * cm, w4 / 2, w4 / 2, 2.6 * cm, 1.8 * cm, 2.2 * cm]
    t4.setStyle(TableStyle(est4))
    if len(filas4) == 1:
        filas4.append(["", "", "Sin acciones cargadas", "", "", "", ""])

    def caja(titulo_txt, contenido):
        cab_ = Table([[Paragraph(escape(titulo_txt), panel_t)]], colWidths=[mitad])
        cab_.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), hx(NARANJA)), ("LEFTPADDING", (0, 0), (-1, -1), 6)]))
        cuerpo = Table([[c] for c in contenido], colWidths=[mitad])
        cuerpo.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.6, hx("BFBFBF")), ("LEFTPADDING", (0, 0), (-1, -1), 2)]))
        return [cab_, cuerpo]

    mes_txt = MESES[fp["mes"] - 1].lower()
    p1 = caja("1 · TNP mensual vs. objetivo (horas)", [d1, t1])
    p2 = caja(f"2 · Top 10 razones TNP de {mes_txt} (• = con acción)", [d2])
    p3 = caja(f"3 · Comparativa de causas {fp['anio']} (acumulado a {mes_txt})", [d3])
    p4 = caja("4 · Plan de acción", [t4])
    grilla = Table([[p1, p2], [p3, p4]], colWidths=[mitad + 0.2 * cm, mitad + 0.2 * cm])
    grilla.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                                ("RIGHTPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
    historia.append(grilla)
    resumen = (f"{fp['linea']} · {MESES[fp['mes'] - 1]} {fp['anio']}: {fp['horas_mes']:.1f} h de TNP"
               + (f" (objetivo {fp['objetivo_mes']:.1f} h)" if fp["objetivo_mes"] is not None else "")
               + f" · acumulado del año {fp['horas_acumuladas']:.1f} h"
               + (f" (objetivo {fp['objetivo_acumulado']:.1f} h)" if fp["objetivo_acumulado"] is not None else ""))
    historia.append(Paragraph(escape(resumen), sub))

    def pie(canvas, doc_):
        canvas.saveState()
        canvas.setFont("Helvetica", 7)
        canvas.setFillColor(hx("7F7F7F"))
        canvas.drawString(0.8 * cm, 0.45 * cm, f"{empresa} · Four Panel TNP {fp['linea']} {fp['anio']}")
        canvas.drawRightString(pagina[0] - 0.8 * cm, 0.45 * cm, f"Página {doc_.page}")
        canvas.restoreState()

    doc.build(historia, onFirstPage=pie, onLaterPages=pie)
    return buf.getvalue()
