"""
Informe PDF del análisis de causa raíz (RCA) de una falla.

Incluye: datos de la falla, impacto y costo de la parada, diagrama de
Ishikawa dibujado (espina de pescado), causa más probable, 5 porqués,
causa raíz, revisiones en planta, plan de acción y participantes con
espacio para firmar.
"""
from datetime import datetime
from io import BytesIO
from xml.sax.saxutils import escape

from database.fallas_rca import AREAS_IMPACTO, CATEGORIAS, NOMBRE_CATEGORIA, costo_parada


def _fecha(valor):
    if not valor:
        return "—"
    try:
        return datetime.fromisoformat(str(valor)[:10]).strftime("%d/%m/%Y")
    except ValueError:
        return str(valor)


def _gs(valor):
    return "Gs. " + f"{float(valor):,.0f}".replace(",", ".")


def _horas(valor):
    v = float(valor or 0)
    return (f"{v:.0f}" if v == int(v) else f"{v:.1f}".replace(".", ",")) + " h"


def _diagrama_ishikawa(rca, problema, ancho_cm=17.0, alto_cm=10.0):
    """Espina de pescado: 3 categorías arriba, 3 abajo, la falla en la cabeza."""
    from reportlab.graphics.shapes import Drawing, Line, Polygon, Rect, String
    from reportlab.lib import colors
    from reportlab.lib.units import cm
    from reportlab.lib.utils import simpleSplit

    AZUL = colors.HexColor("#1F3A5F")
    ROJO = colors.HexColor("#B3261E")
    W, H = ancho_cm * cm, alto_cm * cm
    eje_y = H / 2
    d = Drawing(W, H)

    # Cabeza (la falla)
    cab_x, cab_w = 13.6 * cm, W - 13.6 * cm
    cab_h = 3.0 * cm
    d.add(Polygon([cab_x, eje_y - cab_h / 2, cab_x + cab_w - 0.1 * cm, eje_y - cab_h / 2,
                   cab_x + cab_w - 0.1 * cm, eje_y + cab_h / 2, cab_x, eje_y + cab_h / 2],
                  fillColor=colors.HexColor("#E8EEF5"), strokeColor=AZUL, strokeWidth=1.2))
    lineas = simpleSplit(problema or "Falla", "Helvetica-Bold", 7.5, cab_w - 0.4 * cm)[:7]
    if len(simpleSplit(problema or "Falla", "Helvetica-Bold", 7.5, cab_w - 0.4 * cm)) > 7:
        lineas[-1] = lineas[-1][:-1] + "…"
    y = eje_y + (len(lineas) - 1) * 4.5
    for ln in lineas:
        d.add(String(cab_x + 0.2 * cm, y - 2.5, ln, fontName="Helvetica-Bold", fontSize=7.5, fillColor=AZUL))
        y -= 9

    # Espina central
    d.add(Line(0.2 * cm, eje_y, cab_x, eje_y, strokeColor=AZUL, strokeWidth=2))

    ancho_col = 4.4 * cm
    ancho_txt = ancho_col - 1.6 * cm
    elegida = rca.get("causa_probable_cat")
    for i, (clave, nombre) in enumerate(CATEGORIAS):
        arriba = i < 3
        x0 = 0.2 * cm + (i % 3) * ancho_col
        es_elegida = clave == elegida
        color = ROJO if es_elegida else AZUL
        # Etiqueta de la categoría
        etq_y = H - 0.75 * cm if arriba else 0.15 * cm
        d.add(Rect(x0, etq_y, 2.6 * cm, 0.6 * cm, fillColor=color, strokeColor=color, rx=3, ry=3))
        d.add(String(x0 + 0.15 * cm, etq_y + 0.18 * cm, nombre.upper(), fontName="Helvetica-Bold",
                     fontSize=7.5, fillColor=colors.white))
        # Hueso diagonal hacia la espina
        y_ini = etq_y if arriba else etq_y + 0.6 * cm
        d.add(Line(x0 + 0.3 * cm, y_ini, x0 + 1.2 * cm, eje_y, strokeColor=color,
                   strokeWidth=1.6 if es_elegida else 1))
        # Texto de las causas
        texto = (rca.get("ishikawa") or {}).get(clave) or "—"
        partes = simpleSplit(texto, "Helvetica", 7, ancho_txt)
        max_lineas = 10
        if len(partes) > max_lineas:
            partes = partes[:max_lineas]
            partes[-1] = partes[-1][:-1] + "…"
        fuente = "Helvetica-Bold" if es_elegida else "Helvetica"
        if arriba:
            ty = H - 1.15 * cm
            for ln in partes:
                d.add(String(x0 + 1.4 * cm, ty, ln, fontName=fuente, fontSize=7, fillColor=colors.black))
                ty -= 8.5
        else:
            ty = eje_y - 0.45 * cm
            for ln in partes:
                d.add(String(x0 + 1.4 * cm, ty, ln, fontName=fuente, fontSize=7, fillColor=colors.black))
                ty -= 8.5
    return d


def generar_informe_rca_pdf(falla: dict, maquina: dict, rca: dict, causa_raiz: str,
                            nombre_empresa: str = "", logo_bytes: bytes | None = None) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_RIGHT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import cm
    from reportlab.lib.utils import ImageReader
    from reportlab.platypus import Image, KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    AZUL = colors.HexColor("#1F3A5F")
    GRIS = colors.HexColor("#D5DBE1")
    ZEBRA = colors.HexColor("#F4F6F8")
    DESTACADO = colors.HexColor("#FDECEA")

    base = getSampleStyleSheet()
    normal = ParagraphStyle("normal", parent=base["Normal"], fontName="Helvetica", fontSize=9.5, leading=13)
    chico = ParagraphStyle("chico", parent=normal, fontSize=8.5, leading=11)
    chico_b = ParagraphStyle("chico_b", parent=chico, fontName="Helvetica-Bold")
    th = ParagraphStyle("th", parent=chico, fontName="Helvetica-Bold", textColor=colors.white)
    titulo = ParagraphStyle("titulo", parent=base["Title"], fontName="Helvetica-Bold", fontSize=14, leading=17,
                            textColor=AZUL, alignment=TA_RIGHT, spaceAfter=2)
    derecha = ParagraphStyle("derecha", parent=normal, alignment=TA_RIGHT)
    h2 = ParagraphStyle("h2", parent=normal, fontName="Helvetica-Bold", fontSize=11, leading=14,
                        textColor=AZUL, spaceBefore=10, spaceAfter=4)

    def P(texto, estilo=normal):
        t = escape(str(texto)) if texto not in (None, "") else "—"
        return Paragraph(t.replace("\n", "<br/>"), estilo)

    def tabla(filas, anchos, cabecera=True, zebra=True):
        t = Table(filas, colWidths=[a * cm for a in anchos], repeatRows=1 if cabecera else 0)
        estilo = [("GRID", (0, 0), (-1, -1), 0.4, GRIS), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                  ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]
        if cabecera:
            estilo.append(("BACKGROUND", (0, 0), (-1, 0), AZUL))
        if zebra:
            for i in range(2 if cabecera else 1, len(filas), 2):
                estilo.append(("BACKGROUND", (0, i), (-1, i), ZEBRA))
        t.setStyle(TableStyle(estilo))
        return t

    maquina = maquina or {}
    historia = []

    # --- Encabezado ---
    izquierda = [P(nombre_empresa or "", ParagraphStyle("emp", parent=normal, fontName="Helvetica-Bold", fontSize=12))]
    if logo_bytes:
        try:
            iw, ih = ImageReader(BytesIO(logo_bytes)).getSize()
            escala = min(4.0 * cm / iw, 1.6 * cm / ih)
            izquierda.insert(0, Image(BytesIO(logo_bytes), width=iw * escala, height=ih * escala, hAlign="LEFT"))
        except Exception:
            pass
    der = [Paragraph("INFORME DE ANÁLISIS<br/>DE CAUSA RAÍZ", titulo),
           P(f"Falla N° {falla.get('id', '—')}", derecha),
           P(f"Emitido: {datetime.now().strftime('%d/%m/%Y')}", derecha)]
    cab = Table([[izquierda, der]], colWidths=[7.5 * cm, 9.5 * cm])
    cab.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEBELOW", (0, 0), (-1, 0), 1.2, AZUL),
                             ("BOTTOMPADDING", (0, 0), (-1, -1), 8)]))
    historia += [cab, Spacer(1, 8)]

    # --- Datos generales ---
    datos = [
        [P("Máquina", chico_b), P(maquina.get("nombre"), chico), P("Código", chico_b), P(maquina.get("codigo"), chico)],
        [P("Sección", chico_b), P(maquina.get("seccion"), chico), P("Criticidad", chico_b), P(maquina.get("criticidad"), chico)],
        [P("Fecha de detección", chico_b), P(_fecha(falla.get("fecha_deteccion")), chico),
         P("Técnico", chico_b), P(falla.get("tecnico"), chico)],
        [P("Estado", chico_b), P(falla.get("estado"), chico), Paragraph("", chico), Paragraph("", chico)],
    ]
    t = Table(datos, colWidths=[3.2 * cm, 5.3 * cm, 3.0 * cm, 5.5 * cm])
    t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.4, GRIS), ("BACKGROUND", (0, 0), (0, -1), ZEBRA),
                           ("BACKGROUND", (2, 0), (2, -1), ZEBRA), ("VALIGN", (0, 0), (-1, -1), "MIDDLE")]))
    historia.append(t)

    # --- 1. Descripción ---
    historia.append(Paragraph("1. Descripción de la falla", h2))
    historia.append(P(falla.get("descripcion")))
    if falla.get("sintomas"):
        historia += [Spacer(1, 3), P(f"Síntomas previos: {falla.get('sintomas')}", chico)]
    original = (rca.get("descripcion_original") or "").strip()
    if original and original != (falla.get("descripcion") or "").strip():
        historia += [Spacer(1, 3), P(f"Reporte original: {original}", chico)]

    # --- 2. Impacto ---
    impacto = rca.get("impacto") or {}
    monto, aviso = costo_parada(rca, maquina)
    areas = ", ".join(n for c, n in AREAS_IMPACTO if impacto.get(c)) or "Ninguna indicada"
    historia.append(Paragraph("2. Impacto", h2))
    filas = [
        [P("Horas de parada", chico_b), P(_horas(impacto.get("horas_parada")) if impacto.get("horas_parada") else "No se cargaron", chico)],
        [P("Costo estimado de la parada", chico_b), P(_gs(monto) if monto is not None else aviso, chico)],
        [P("Áreas afectadas", chico_b), P(areas, chico)],
    ]
    if impacto.get("detalle"):
        filas.append([P("Detalle", chico_b), P(impacto.get("detalle"), chico)])
    t = Table(filas, colWidths=[5 * cm, 12 * cm])
    t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.4, GRIS), ("BACKGROUND", (0, 0), (0, -1), ZEBRA),
                           ("VALIGN", (0, 0), (-1, -1), "MIDDLE")]))
    historia.append(t)

    # --- 3. Ishikawa ---
    problema = (falla.get("descripcion") or "Falla")[:220]
    historia.append(KeepTogether([Paragraph("3. Diagrama de Ishikawa (6M)", h2), _diagrama_ishikawa(rca, problema)]))
    filas = [[P("Categoría", th), P("Causas posibles", th)]]
    for clave, nombre in CATEGORIAS:
        filas.append([P(nombre, chico_b), P((rca.get("ishikawa") or {}).get(clave), chico)])
    historia += [Spacer(1, 4), tabla(filas, [3.2, 13.8])]

    # --- 4. Causa más probable y 5 porqués ---
    cat = NOMBRE_CATEGORIA.get(rca.get("causa_probable_cat") or "", "")
    bloque = [Paragraph("4. Causa más probable y 5 porqués", h2),
              P(f"Causa más probable{f' ({cat})' if cat else ''}: {rca.get('causa_probable') or '—'}", chico_b),
              Spacer(1, 4)]
    filas = [[P("#", th), P("¿Por qué?", th)]]
    for i, p in enumerate(rca.get("porques") or [], 1):
        filas.append([P(str(i), chico), P(p, chico)])
    bloque.append(tabla(filas, [1.0, 16.0]))
    historia.append(KeepTogether(bloque))

    # --- 5. Causa raíz ---
    caja = Table([[P("CAUSA RAÍZ", chico_b)], [P(causa_raiz)]], colWidths=[17 * cm])
    caja.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 1, colors.HexColor("#B3261E")),
                              ("BACKGROUND", (0, 0), (-1, -1), DESTACADO),
                              ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5)]))
    historia += [KeepTogether([Paragraph("5. Causa raíz", h2), caja])]

    # --- 6. Revisiones ---
    revisiones = rca.get("revisiones") or []
    historia.append(Paragraph("6. Revisiones realizadas en planta", h2))
    if revisiones:
        filas = [[P("Revisión", th), P("Resultado", th), P("Observación", th)]]
        for r in revisiones:
            filas.append([P(r.get("revision"), chico), P(r.get("resultado"), chico_b), P(r.get("observacion"), chico)])
        historia.append(tabla(filas, [8.0, 2.6, 6.4]))
    else:
        historia.append(P("No se registraron revisiones.", chico))

    # --- 7. Plan de acción ---
    acciones = rca.get("acciones") or []
    historia.append(Paragraph("7. Plan de acción", h2))
    if acciones:
        filas = [[P("Acción", th), P("Responsable", th), P("Fecha compromiso", th), P("Estado", th)]]
        for a in acciones:
            filas.append([P(a.get("accion"), chico), P(a.get("responsable"), chico),
                          P(_fecha(a.get("fecha")) if a.get("fecha") else "—", chico), P(a.get("estado"), chico_b)])
        historia.append(tabla(filas, [8.4, 3.6, 2.6, 2.4]))
    else:
        historia.append(P("No se cargaron acciones.", chico))

    # --- 8. Participantes y firmas ---
    participantes = rca.get("participantes") or []
    filas = [[P("Nombre", th), P("Cargo", th), P("Firma", th)]]
    for p in participantes or [{"nombre": "", "cargo": ""}] * 2:
        filas.append([P(p.get("nombre") or " ", chico), P(p.get("cargo") or " ", chico), P(" ", chico)])
    t = tabla(filas, [6.0, 5.0, 6.0], zebra=False)
    t.setStyle(TableStyle([("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white]),
                           ("TOPPADDING", (0, 1), (-1, -1), 14), ("BOTTOMPADDING", (0, 1), (-1, -1), 14)]))
    historia.append(KeepTogether([Paragraph("8. Participantes del análisis", h2), t]))

    def pie(canvas, doc):
        canvas.saveState()
        canvas.setFont("Helvetica", 7.5)
        canvas.setFillColor(colors.HexColor("#777777"))
        canvas.drawString(2 * cm, 1.2 * cm, f"Análisis de causa raíz · Falla N° {falla.get('id', '—')} · {maquina.get('nombre') or ''}")
        canvas.drawRightString(A4[0] - 2 * cm, 1.2 * cm, f"Página {doc.page}")
        canvas.restoreState()

    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=2 * cm, rightMargin=2 * cm, topMargin=1.6 * cm,
                            bottomMargin=1.8 * cm, title=f"RCA Falla {falla.get('id', '')}")
    doc.build(historia, onFirstPage=pie, onLaterPages=pie)
    return buf.getvalue()
