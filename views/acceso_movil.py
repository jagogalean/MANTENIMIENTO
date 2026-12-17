"""
Acceso móvil (escritorio, Coordinador): QR con el link de la app para los celulares de los técnicos,
cómo agregarla a la pantalla de inicio y etiquetas QR de los activos (abren la ficha de campo, con sesión).

El link del servidor se configura en un solo lugar: el secreto APP_BASE_URL (ver views/maquinas._url_base).
Las etiquetas de repuestos se imprimen desde Repuestos; el QR público de aviso de falla (?equipo=) sigue aparte.
"""
import io

import streamlit as st

from views import ui


def url_base():
    from views.maquinas import _url_base
    return _url_base()


def link_activo(base, arbol, activo_id):
    return f"{base}/?activo={arbol.codigo(activo_id) or activo_id}"


def pdf_etiquetas_activos(ids, arbol, base_url):
    """A4 con 3 × 8 etiquetas: QR (?activo=código), código y ruta."""
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas
    from views.maquinas import generar_qr_png

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    ancho, alto = A4
    cols, filas, margen = 3, 8, 8 * mm
    w, h = (ancho - 2 * margen) / cols, (alto - 2 * margen) / filas
    for i, aid in enumerate(ids):
        if i and i % (cols * filas) == 0:
            c.showPage()
        pos = i % (cols * filas)
        x, y = margen + (pos % cols) * w, alto - margen - (pos // cols + 1) * h
        c.rect(x + 1, y + 1, w - 2, h - 2, stroke=1, fill=0)
        qr = ImageReader(io.BytesIO(generar_qr_png(link_activo(base_url, arbol, aid))))
        lado = h - 6 * mm
        c.drawImage(qr, x + 3 * mm, y + 3 * mm, lado, lado)
        tx = x + lado + 5 * mm
        c.setFont("Helvetica-Bold", 11)
        c.drawString(tx, y + h - 9 * mm, arbol.codigo(aid)[:16])
        c.setFont("Helvetica", 7)
        nombre = arbol.nombre(aid)
        for j in range(3):
            c.drawString(tx, y + h - (13.5 + 3.5 * j) * mm, nombre[j * 24:(j + 1) * 24])
        c.setFont("Helvetica-Oblique", 6)
        raiz = arbol.nombre(arbol.raiz(aid)) if arbol.raiz(aid) != aid else ""
        c.drawString(tx, y + 4 * mm, raiz[:30])
    c.save()
    return buf.getvalue()


def render_acceso_movil():
    from database import arbol as A
    from views.maquinas import generar_qr_png
    ui.encabezado("Acceso móvil", "Link de la app para los celulares y etiquetas QR de los activos.")
    base = url_base()
    if not base:
        st.warning("Falta configurar el link de la app: agregá APP_BASE_URL en los secretos de Streamlit "
                   "(por ejemplo https://mantenimiento-vitopel.streamlit.app).")
        return
    c1, c2 = st.columns([1, 2])
    c1.image(generar_qr_png(base), caption=base, use_container_width=True)
    with c2:
        st.markdown("**Para el técnico (una sola vez):**")
        st.markdown(
            "1. Escaneá este QR con la cámara del celular (con el WiFi de la planta).\n"
            "2. Ingresá con tu email y contraseña, con **«Mantener la sesión iniciada»** marcado.\n"
            "3. Agregá la app a la pantalla de inicio:\n"
            "   - **Android (Chrome):** menú ⋮ → *Agregar a la pantalla principal*.\n"
            "   - **iPhone (Safari):** botón Compartir → *Agregar a inicio*.\n"
            "4. Queda el ícono **Mantenimiento**: se abre directo en la vista de campo, sin volver a ingresar.")
        st.caption("Los técnicos y los usuarios «Consulta» entran directo a la vista de campo. "
                   "Sin WiFi la app avisa; no hay modo sin conexión.")
        st.download_button("Descargar QR (PNG)", generar_qr_png(base), "qr_app_mantenimiento.png", "image/png",
                           icon=":material/download:")

    st.divider()
    st.subheader("Etiquetas QR de activos")
    st.caption("Al escanearla con la sesión iniciada se abre la ficha del activo (OTs abiertas, últimas fallas y repuestos). "
               "Sin sesión, pide ingresar y después la abre. Es distinta del QR público de aviso de falla.")
    maquinas = st.session_state.get("maquinas", [])
    arbol = A.Arbol(maquinas)
    if not arbol.nodos:
        st.info("Todavía no hay activos cargados.")
        return
    raices = arbol.raices(solo_activos=True)
    desde = st.selectbox("Máquina o línea", raices, format_func=arbol.etiqueta, key="am_raiz")
    max_nivel = st.slider("Hasta el nivel", 1, 6, 3, key="am_nivel",
                          help="1 = solo la máquina, 2 = sus secciones, 3 = conjuntos… (cuantos más niveles, más etiquetas).")
    ids = [i for i in sorted(A.subarbol_ids(maquinas, desde), key=lambda i: (arbol.codigo(i), arbol.ruta(i)))
           if arbol.activo(i) and arbol.nivel(i) - arbol.nivel(desde) + 1 <= max_nivel]
    st.caption(f"{len(ids)} etiqueta(s) · {(len(ids) + 23) // 24} hoja(s) A4")
    if ids and st.button("Generar PDF de etiquetas", icon=":material/qr_code_2:", key="am_pdf"):
        st.session_state["am_pdf_bytes"] = pdf_etiquetas_activos(ids, arbol, base)
    if st.session_state.get("am_pdf_bytes"):
        st.download_button("Descargar etiquetas (PDF)", st.session_state["am_pdf_bytes"], "etiquetas_activos.pdf",
                           "application/pdf", icon=":material/download:", type="primary")
