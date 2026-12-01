"""
Gráficos de la app, con el mismo estilo en todas las pantallas (Altair, viene con Streamlit).

Pensados para leerse bien en el celular:
- Barras horizontales ordenadas, con el valor escrito al final de cada barra
  (no hace falta adivinar contra un eje) y sin ejes ni rejillas de más.
- Nombres largos se recortan; el nombre completo aparece al tocar la barra.
- Pareto: las causas que suman el 80 % se destacan; el resto queda en gris.
- Indicadores en tarjetas que se acomodan solas: 2 por fila en el celular,
  5 o más en la computadora.

Colores (validados para daltonismo con la guía de visualización):
- Una sola serie: el azul petróleo de la app.
- Horas del turno: producción azul, setup amarillo, paradas rojo (cada tramo
  lleva su % escrito y la tabla queda disponible, porque el amarillo tiene poco
  contraste sobre blanco).
"""
import html

import altair as alt
import pandas as pd
import streamlit as st

PRINCIPAL = "#0E5A75"        # color de la app (una sola serie)
APAGADO = "#C3CDD5"          # lo que no se destaca
TEXTO = "#17212B"
TEXTO_2 = "#5B6773"
REJILLA = "#E6EAEE"
FUENTE = "Inter, sans-serif"
HORAS = {"Producción": "#257de0", "Setup": "#f2a600", "Paradas": "#ec4647"}
ALTO_BARRA = 30


def numero(valor, dec=0):
    """1234.5 -> '1.234,5' (formato de Paraguay)."""
    if valor is None or (isinstance(valor, float) and valor != valor):
        return "—"
    texto = f"{float(valor):,.{dec}f}"
    return texto.replace(",", "X").replace(".", ",").replace("X", ".")


def _config(grafico):
    return (grafico
            .configure(font=FUENTE)
            .configure_view(strokeWidth=0)
            .configure_axis(labelColor=TEXTO_2, titleColor=TEXTO_2, labelFontSize=12, titleFontSize=12,
                            gridColor=REJILLA, domain=False, tickColor=REJILLA)
            .configure_legend(labelColor=TEXTO, titleColor=TEXTO_2, labelFontSize=12, orient="top",
                              symbolType="square", title=None)
            .configure_title(color=TEXTO, fontSize=14, anchor="start"))


def _mostrar(grafico):
    st.altair_chart(_config(grafico), width="stretch", theme=None)


def _recorte(texto, largo=26):
    texto = str(texto)
    return texto if len(texto) <= largo else texto[: largo - 1] + "…"


# ------------------------------------------------------------------
# Tarjetas de indicadores
# ------------------------------------------------------------------
_CSS_TARJETAS = """
<style>
.kpi-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin:4px 0 14px}
.kpi{background:#FFFFFF;border:1px solid #DCE2E7;border-radius:8px;padding:10px 12px}
.kpi .l{color:#5B6773;font-size:.8rem;line-height:1.2}
.kpi .v{color:#17212B;font-size:1.45rem;font-weight:600;line-height:1.3;margin-top:2px}
.kpi .s{color:#5B6773;font-size:.75rem}
@media (max-width:640px){.kpi-grid{grid-template-columns:repeat(2,minmax(0,1fr));gap:8px}.kpi{padding:8px 10px}.kpi .v{font-size:1.2rem}.kpi .s{display:none}}
</style>
"""


def tarjetas(items):
    """items: lista de (etiqueta, valor_texto, ayuda_opcional)."""
    celdas = []
    for item in items:
        etiqueta, valor = item[0], item[1]
        ayuda = item[2] if len(item) > 2 and item[2] else ""
        celdas.append(f"<div class='kpi' title='{html.escape(ayuda)}'><div class='l'>{html.escape(str(etiqueta))}</div>"
                      f"<div class='v'>{html.escape(str(valor))}</div>"
                      + (f"<div class='s'>{html.escape(ayuda)}</div>" if ayuda and len(ayuda) < 40 else "") + "</div>")
    st.markdown(_CSS_TARJETAS + "<div class='kpi-grid'>" + "".join(celdas) + "</div>", unsafe_allow_html=True)


# ------------------------------------------------------------------
# Barras horizontales (ranking)
# ------------------------------------------------------------------
def barras(df, categoria, valor, etiqueta=None, destacar=None, referencia=None, tooltip=None, titulo=None):
    """Barras horizontales ordenadas de mayor a menor, con el valor escrito al final.

    etiqueta: columna con el texto a escribir al final de cada barra (por defecto, el valor).
    destacar: columna booleana; True = color principal, False = gris (si no se da, todas en color).
    referencia: (valor, texto) para una línea vertical punteada (por ejemplo, el promedio).
    tooltip: columnas extra para mostrar al tocar la barra.
    """
    d = df.dropna(subset=[valor]).copy()
    if d.empty:
        st.caption("Sin datos para graficar.")
        return
    d["_nombre"] = d[categoria].astype(str)
    d["_corto"] = d["_nombre"].map(_recorte)
    d["_texto"] = d[etiqueta] if etiqueta else d[valor].map(lambda v: numero(v, 1 if abs(v) < 100 else 0))
    d["_color"] = d[destacar].map({True: PRINCIPAL, False: APAGADO}) if destacar else PRINCIPAL
    maximo = float(max(d[valor].max(), referencia[0] if referencia else 0) or 1)
    orden = list(d.sort_values(valor, ascending=False)["_corto"])
    y = alt.Y("_corto:N", sort=orden, title=None, axis=alt.Axis(labelLimit=170, labelPadding=6))
    # espacio a la derecha para que el texto del final de la barra no se corte en el celular
    holgura = 1.15 + 0.045 * int(d["_texto"].astype(str).str.len().max())
    escala = alt.Scale(domain=[0, maximo * holgura], nice=False)
    x = alt.X(f"{valor}:Q", title=None, axis=None, scale=escala)
    tips = [alt.Tooltip("_nombre:N", title=categoria)] + [alt.Tooltip(f"{c}:N" if d[c].dtype == object else f"{c}:Q", title=c)
                                                           for c in ([valor] + list(tooltip or [])) if c in d.columns]
    base = alt.Chart(d)
    capas = [base.mark_bar(cornerRadiusEnd=4, height={"band": 0.72}).encode(
                 y=y, x=x, color=alt.Color("_color:N", scale=None), tooltip=tips),
             base.mark_text(align="left", dx=6, color=TEXTO, fontSize=12).encode(y=y, x=x, text="_texto:N", tooltip=tips)]
    if referencia:
        regla = pd.DataFrame({"v": [referencia[0]], "t": [referencia[1]]})
        capas.append(alt.Chart(regla).mark_rule(color=TEXTO_2, strokeDash=[4, 4], strokeWidth=1.5).encode(x=alt.X("v:Q", scale=escala)))
        capas.append(alt.Chart(regla).mark_text(align="left", dx=4, dy=-6, baseline="bottom", color=TEXTO_2, fontSize=11)
                     .encode(x=alt.X("v:Q", scale=escala), y=alt.value(0), text="t:N"))
    grafico = alt.layer(*capas).properties(height=max(90, ALTO_BARRA * len(d)) + (16 if referencia else 0))
    if titulo:
        grafico = grafico.properties(title=titulo)
    _mostrar(grafico)


def pareto(df, categoria, horas="Horas", pct="% del total", acumulado="% acumulado", cantidad="Paradas"):
    """Pareto en barras horizontales: las causas que suman el 80 % van en color, el resto en gris.
    Cada barra dice horas y % (sin segundo eje)."""
    d = df.copy()
    previo = d[acumulado].shift(1).fillna(0)
    d["_vital"] = previo < 80
    d["_etiqueta"] = [f"{numero(h, 1)} h · {numero(p, 0)} %" for h, p in zip(d[horas], d[pct])]
    barras(d, categoria, horas, etiqueta="_etiqueta", destacar="_vital", tooltip=[c for c in (cantidad, pct, acumulado) if c])
    vitales = int(d["_vital"].sum())
    if 0 < vitales < len(d):
        st.caption(f"En color: las {vitales} causa(s) que explican el 80 % de las horas paradas. Atacando esas, se resuelve la mayor parte.")


# ------------------------------------------------------------------
# Evolución
# ------------------------------------------------------------------
_MESES = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]
_EJE_NUM = "replace(format(datum.value, ',.0f'), regexp(',', 'g'), '.')"


def _mes_corto(aaaa_mm):
    try:
        a, m = str(aaaa_mm).split("-")[:2]
        return f"{_MESES[int(m) - 1]} {a[2:]}"
    except (ValueError, IndexError):
        return str(aaaa_mm)


def linea_mensual(df, mes, valor, unidad="", titulo=None):
    """Línea por mes con puntos; el último valor va escrito."""
    d = df.dropna(subset=[valor]).copy()
    if len(d) < 2:
        return
    d["_mes"] = d[mes].map(_mes_corto)
    d["_texto"] = d[valor].map(lambda v: f"{numero(v, 0)} {unidad}".strip())
    orden = list(d["_mes"])
    x = alt.X("_mes:N", sort=orden, title=None, axis=alt.Axis(labelAngle=0, labelOverlap=True))
    y = alt.Y(f"{valor}:Q", title=None, scale=alt.Scale(zero=False, nice=True),
              axis=alt.Axis(labelExpr=_EJE_NUM, tickCount=4))
    tips = [alt.Tooltip("_mes:N", title="Mes"), alt.Tooltip("_texto:N", title=titulo or valor)]
    base = alt.Chart(d)
    capas = [base.mark_line(color=PRINCIPAL, strokeWidth=2).encode(x=x, y=y),
             base.mark_point(color=PRINCIPAL, filled=True, size=70, stroke="#FFFFFF", strokeWidth=2).encode(x=x, y=y, tooltip=tips),
             alt.Chart(d.tail(1)).mark_text(dy=-12, color=TEXTO, fontSize=12, fontWeight=600).encode(x=x, y=y, text="_texto:N")]
    grafico = alt.layer(*capas).properties(height=230)
    if titulo:
        grafico = grafico.properties(title=titulo)
    _mostrar(grafico)


def horas_del_turno(df, mes, produccion, setup, parada, titulo="En qué se fueron las horas del turno"):
    """Barra 100 % por mes: producción, setup y paradas, con el % escrito en cada tramo."""
    filas = [{"mes": r[mes], "p": r[produccion], "s": r[setup], "x": r[parada]} for _, r in df.iterrows()]
    apiladas_por_mes(filas, [("p", "Producción", HORAS["Producción"]), ("s", "Setup", HORAS["Setup"]),
                             ("x", "Paradas", HORAS["Paradas"])], titulo, normalizar=True)


# ------------------------------------------------------------------
# Barras apiladas por mes (como el tablero de Power BI)
# ------------------------------------------------------------------
CATEGORICOS = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
_TINTA_OSCURA = {"#f2a600", "#00b894", "#ee7fac", "#f47230"}      # colores claros: texto oscuro encima


def apiladas_por_mes(filas, series, titulo, normalizar=False, unidad="", decimales=0):
    """Una barra horizontal por mes, partida en series, con el valor escrito adentro de cada tramo.

    filas: [{'mes': 'AAAA-MM', <clave>: valor, ...}]
    series: [(clave, nombre, color)] en el orden en que se apilan.
    normalizar: True = cada barra suma 100 % (se escribe el %).
    """
    datos = []
    for f in filas:
        total = sum(float(f.get(k) or 0) for k, _, _ in series)
        if total <= 0:
            continue
        inicio = 0.0
        for orden, (clave, nombre, color) in enumerate(series):
            v = float(f.get(clave) or 0)
            ancho = v / total if normalizar else v
            if normalizar:
                texto = f"{numero(v / total * 100, 0)} %"
            else:
                texto = f"{numero(v, decimales)}{(' ' + unidad) if unidad else ''}"
            datos.append({"Mes": _mes_largo(f["mes"]), "Serie": nombre, "ini": inicio, "fin": inicio + ancho,
                          "medio": inicio + ancho / 2, "ancho": ancho, "texto": texto, "orden": orden, "largo": len(texto),
                          "tinta": TEXTO if color in _TINTA_OSCURA else "#FFFFFF",
                          "total": total, "total_txt": f"{numero(total, decimales)}{(' ' + unidad) if unidad else ''}"})
            inicio += ancho
    if not datos:
        st.caption(f"{titulo}: sin datos en este período.")
        return
    d = pd.DataFrame(datos)
    meses = list(dict.fromkeys(d["Mes"]))
    maximo = 1.0 if normalizar else float(d["fin"].max() or 1)
    escala = alt.Scale(domain=[0, maximo if normalizar else maximo * 1.2], nice=False)
    y = alt.Y("Mes:N", sort=meses, title=None, axis=alt.Axis(labelPadding=6))
    color = alt.Color("Serie:N", scale=alt.Scale(domain=[n for _, n, _ in series], range=[c for _, _, c in series]),
                      legend=alt.Legend(orient="top", labelLimit=220))
    tips = [alt.Tooltip("Mes:N"), alt.Tooltip("Serie:N"), alt.Tooltip("texto:N", title="Valor")]
    base = alt.Chart(d)
    capas = [
        base.mark_bar(stroke="#FFFFFF", strokeWidth=2, height={"band": 0.72}).encode(
            y=y, x=alt.X("ini:Q", scale=escala, axis=None, title=None), x2="fin:Q", color=color, tooltip=tips),
        # el número va adentro solo si el tramo es suficientemente ancho para leerse
        # (se calcula para la pantalla más angosta: ~3,5 % del ancho por letra)
        base.transform_filter(f"datum.ancho >= datum.largo * 0.035 * {maximo}").mark_text(fontSize=11, fontWeight=600).encode(
            y=y, x=alt.X("medio:Q", scale=escala), text="texto:N", color=alt.Color("tinta:N", scale=None), tooltip=tips),
    ]
    if not normalizar:
        totales = d.drop_duplicates("Mes")
        capas.append(alt.Chart(totales).mark_text(align="left", dx=6, color=TEXTO, fontSize=12).encode(
            y=y, x=alt.X("total:Q", scale=escala), text="total_txt:N"))
    _mostrar(alt.layer(*capas).properties(height=max(110, 38 * len(meses)) + 30, title=titulo))


_MESES_LARGOS = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
                 "noviembre", "diciembre"]


def _mes_largo(aaaa_mm):
    try:
        a, m = str(aaaa_mm).split("-")[:2]
        return f"{_MESES_LARGOS[int(m) - 1]} {a[2:]}"
    except (ValueError, IndexError):
        return str(aaaa_mm)


def colores_por_nombre(nombres):
    """Color fijo por nombre (según el orden dado): el mismo tipo siempre lleva el mismo color."""
    return {n: CATEGORICOS[i % len(CATEGORICOS)] for i, n in enumerate(nombres)}
