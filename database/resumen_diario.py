"""
Resumen diario por correo para el coordinador de mantenimiento.

Responde, en este orden: ¿qué está parado?, ¿qué promesas vencieron?, ¿a quién
estoy esperando?, ¿qué tiene que aprobar gerencia?, ¿qué llegó por QR?,
¿qué preventivos vencen?, ¿qué falta en el almacén?, ¿qué pasó ayer?

No usa Streamlit: lo puede correr GitHub Actions todos los días a las 7:00
(tareas/enviar_resumen.py) o la app con el botón «Enviarme el resumen ahora».

- armar_resumen(datos, ahora): arma asunto, HTML y texto (puro, se puede probar solo).
- leer_datos(cliente): trae de Supabase lo que hace falta.
- enviar(asunto, html, texto, destinatarios, smtp): manda el correo por SMTP (Gmail).
"""
import html
import smtplib
from datetime import datetime, timedelta
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

from database import ot_etapas as E

# El resumen diario va SOLO a estas direcciones (los correos de compras y comparativos tienen su propia lista).
DESTINATARIOS = ["mantenimiento@vitopelparaguay.com", "jagogali@gmail.com"]

DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
COLOR = {"rojo": "#B71C1C", "naranja": "#8A5300", "gris": "#5B6773", "verde": "#1E6B22", "azul": "#0E5A75"}


def ahora_paraguay():
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("America/Asuncion")).replace(tzinfo=None)
    except Exception:
        return datetime.now()


def _gs(monto):
    try:
        return "Gs. " + f"{float(monto or 0):,.0f}".replace(",", ".")
    except (TypeError, ValueError):
        return "Gs. 0"


def _monto(monto, moneda):
    if (moneda or "PYG") == "PYG":
        return _gs(monto)
    return f"{moneda} {float(monto or 0):,.2f}"


def _fecha(valor):
    d = E._dt(valor)
    return d.strftime("%d/%m") if d else "—"


def _e(valor):
    return html.escape(str(valor if valor is not None else ""))


# ------------------------------------------------------------------
# Armado (puro)
# ------------------------------------------------------------------
def armar_resumen(datos, ahora, url_app=None):
    """datos: dict con listas 'ots', 'maquinas', 'planes', 'repuestos', 'avisos', 'cotizaciones'.
    Devuelve (asunto, html, texto)."""
    hoy = ahora.date()
    maquinas = {m["id"]: m for m in datos.get("maquinas", [])}
    ots = datos.get("ots", [])
    abiertas = [o for o in ots if E.en_curso(o)]          # las diferidas a una parada esperan la parada

    def maq(o):
        return maquinas.get(o.get("maquina_id"), {}).get("nombre") or "Máquina"

    secciones = []          # (titulo, color, [lineas texto plano])

    # 1. Máquinas paradas
    paradas = sorted([o for o in abiertas if E.es_parada(o)], key=lambda o: -E.horas_parada_corriendo(o, ahora))
    if paradas:
        lineas = []
        for o in paradas:
            horas = E.horas_parada_corriendo(o, ahora)
            costo = horas * float(maquinas.get(o.get("maquina_id"), {}).get("costo_hora_parada") or 0)
            hace = f"hace {horas:.0f} h" if horas >= 1 else "hace menos de 1 h"
            lineas.append(f"{maq(o)} — parada {hace} · {o.get('codigo')} · {E.NOMBRE[E.etapa_de(o)]}"
                          + (f" · ≈ {_gs(costo)} de lucro cesante" if horas >= 1 and costo else ""))
        secciones.append((f"Máquinas paradas ({len(paradas)})", "rojo", lineas))

    # 2. Promesas vencidas
    vencidas = sorted([o for o in abiertas if E.promesa_vencida(o, hoy)], key=lambda o: str(o.get("fecha_prometida")))
    if vencidas:
        secciones.append((f"Promesas vencidas ({len(vencidas)})", "rojo", [
            f"{o.get('esperando_a') or '—'} prometió para el {_fecha(o.get('fecha_prometida'))} · "
            f"{o.get('codigo')} · {maq(o)} ({E.NOMBRE[E.etapa_de(o)]})" for o in vencidas]))

    # 3. Esperando a otros (sin las vencidas, que ya salieron arriba)
    con_cotizacion = {c.get("ot_id") for c in datos.get("cotizaciones", [])}   # esas salen en «gerencia»
    esperando = [o for o in abiertas if E.etapa_de(o) in E.DE_ESPERA and not E.promesa_vencida(o, hoy)
                 and not (E.etapa_de(o) == "por_aprobar" and o.get("id") in con_cotizacion)]
    if esperando:
        por_quien = {}
        for o in esperando:
            por_quien.setdefault(o.get("esperando_a") or "—", []).append(o)
        lineas = []
        for quien, lista in sorted(por_quien.items(), key=lambda x: -max(E.dias_en_etapa(o, ahora) for o in x[1])):
            for o in sorted(lista, key=lambda o: -E.dias_en_etapa(o, ahora)):
                prom = f" · prometido {_fecha(o.get('fecha_prometida'))}" if o.get("fecha_prometida") else ""
                lineas.append(f"{quien}: {E.NOMBRE[E.etapa_de(o)]} hace {E.dias_en_etapa(o, ahora)} d · "
                              f"{o.get('codigo')} · {maq(o)}{prom}")
        secciones.append((f"Esperando a otros ({len(esperando)})", "naranja", lineas))

    # 4. Cotizaciones en gerencia
    cotis = datos.get("cotizaciones", [])
    if cotis:
        ots_id = {o["id"]: o for o in ots}
        lineas = []
        for c in sorted(cotis, key=lambda c: str(c.get("creado_en"))):
            o = ots_id.get(c.get("ot_id"), {})
            dias = (ahora - (E._dt(c.get("creado_en")) or ahora)).days
            lineas.append(f"{_monto(c.get('monto'), c.get('moneda'))} · {c.get('proveedor')}"
                          + (" (recomendada)" if c.get("recomendada") else "")
                          + f" · {o.get('codigo', '')} {maq(o) if o else ''} · hace {dias} d")
        secciones.append((f"Cotizaciones esperando a gerencia ({len(cotis)})", "naranja", lineas))

    # 5. Avisos QR sin revisar
    avisos = datos.get("avisos", [])
    if avisos:
        secciones.append((f"Avisos por QR sin revisar ({len(avisos)})", "naranja", [
            f"{maquinas.get(a.get('equipo_id'), {}).get('nombre', 'Equipo')}: {str(a.get('descripcion') or '')[:90]}"
            f" · prioridad {a.get('prioridad') or '—'} · {_fecha(a.get('fecha_reporte'))}" for a in avisos]))

    # 6. Preventivo
    vencidos, proximos = [], []
    con_ot = {o.get("plan_id") for o in abiertas if o.get("plan_id")}
    for p in datos.get("planes", []):
        f = E._dt(p.get("proxima_ejecucion"))
        if not f:
            continue
        nombre = f"{maquinas.get(p.get('maquina_id'), {}).get('nombre', 'Máquina')} — {p.get('nombre_plan')}" \
                 + (" (ya tiene OT)" if p.get("id") in con_ot else "")
        if f.date() < hoy:
            vencidos.append((f.date(), f"{nombre} · vencido hace {(hoy - f.date()).days} d"))
        elif (f.date() - hoy).days <= 7:
            proximos.append((f.date(), f"{nombre} · {DIAS[f.weekday()]} {f:%d/%m}"))
    if vencidos:
        secciones.append((f"Preventivos vencidos ({len(vencidos)})", "naranja", [t for _, t in sorted(vencidos)][:15]))
    if proximos:
        secciones.append((f"Preventivos de los próximos 7 días ({len(proximos)})", "azul",
                          [t for _, t in sorted(proximos)][:15]))

    # 7. Stock
    bajos = []
    for r in datos.get("repuestos", []):
        try:
            minimo, stock = float(r.get("stock_minimo") or 0), float(r.get("stock_actual") or 0)
        except (TypeError, ValueError):
            continue
        if minimo > 0 and stock <= minimo:
            bajos.append((stock, f"{r.get('nombre')}: {stock:g} de mínimo {minimo:g}" + (" (SIN STOCK)" if stock <= 0 else "")))
    if bajos:
        bajos.sort()
        secciones.append((f"Stock bajo mínimo ({len(bajos)})", "gris",
                          [t for _, t in bajos[:8]] + ([f"y {len(bajos) - 8} más"] if len(bajos) > 8 else [])))

    # 8. Ayer
    ayer = hoy - timedelta(days=1)
    creadas = [o for o in ots if (E._dt(o.get("fecha_inicio")) or datetime.min).date() == ayer]
    cerradas = [o for o in ots if (E._dt(o.get("fecha_fin")) or datetime.min).date() == ayer]
    if creadas or cerradas:
        secciones.append(("Ayer", "verde", [f"{len(creadas)} OT(s) nuevas · {len(cerradas)} terminadas"]
                          + [f"Terminada: {o.get('codigo')} · {maq(o)} — {str(o.get('trabajo_realizado') or '')[:80]}"
                             for o in cerradas[:5]]))

    # Asunto
    partes = []
    if paradas:
        partes.append(f"{len(paradas)} parada(s)")
    if vencidas:
        partes.append(f"{len(vencidas)} promesa(s) vencida(s)")
    if cotis:
        partes.append(f"{len(cotis)} por aprobar")
    if avisos:
        partes.append(f"{len(avisos)} aviso(s) QR")
    titulo_dia = f"{DIAS[hoy.weekday()]} {hoy:%d/%m}"
    asunto = f"Mantenimiento · {titulo_dia} · " + (", ".join(partes) if partes else "todo en orden")

    # Texto plano
    texto = [f"Resumen de mantenimiento — {titulo_dia}", f"OTs abiertas: {len(abiertas)}", ""]
    if not secciones:
        texto.append("No hay máquinas paradas ni pendientes urgentes.")
    for titulo, _, lineas in secciones:
        texto.append(titulo.upper())
        texto += [f"  - {linea}" for linea in lineas]
        texto.append("")
    if url_app:
        texto.append(f"Abrir la app: {url_app}")

    # HTML (simple, se ve bien en el celular)
    cuerpo = ["<div style='font-family:Arial,sans-serif;max-width:640px;color:#17212B'>",
              f"<h2 style='margin:0 0 4px'>Mantenimiento · {_e(titulo_dia)}</h2>",
              f"<p style='margin:0 0 16px;color:#5B6773'>{len(abiertas)} OT(s) abiertas</p>"]
    if not secciones:
        cuerpo.append(f"<p style='color:{COLOR['verde']}'><b>Todo en orden:</b> no hay máquinas paradas ni pendientes urgentes.</p>")
    for titulo, color, lineas in secciones:
        cuerpo.append(f"<h3 style='margin:18px 0 6px;color:{COLOR[color]};font-size:16px'>{_e(titulo)}</h3><ul style='margin:0;padding-left:18px'>")
        cuerpo += [f"<li style='margin:3px 0'>{_e(linea)}</li>" for linea in lineas]
        cuerpo.append("</ul>")
    if url_app:
        cuerpo.append(f"<p style='margin-top:22px'><a href='{_e(url_app)}' style='background:#0E5A75;color:#fff;"
                      "padding:10px 16px;border-radius:6px;text-decoration:none'>Abrir la app</a></p>")
    cuerpo.append("<p style='color:#8A96A3;font-size:12px;margin-top:22px'>Resumen automático del sistema de mantenimiento.</p></div>")
    return asunto, "".join(cuerpo), "\n".join(texto)


# ------------------------------------------------------------------
# Datos y envío
# ------------------------------------------------------------------
def leer_datos(cliente):
    """Trae de Supabase lo necesario para el resumen (con la clave secreta)."""
    def tabla(nombre, columnas="*", **filtros):
        q = cliente.table(nombre).select(columnas)
        for col, val in filtros.items():
            q = q.eq(col, val)
        return q.execute().data or []

    def opcional(nombre, **filtros):
        try:
            return tabla(nombre, **filtros)
        except Exception:
            return []           # una tabla que no existe no frena el resumen

    return {
        "ots": tabla("ots"),
        "maquinas": tabla("maquinas", "id,nombre,costo_hora_parada"),
        "planes": opcional("planes_preventivos"),
        "repuestos": opcional("repuestos"),
        "avisos": opcional("solicitudes_falla", estado="Pendiente"),
        "cotizaciones": opcional("ot_cotizaciones", estado="Por aprobar"),
    }


def enviar(asunto, html_cuerpo, texto, destinatarios, smtp):
    """smtp: dict con user, password y opcionalmente host y port."""
    if not smtp.get("user") or not smtp.get("password"):
        raise ValueError("Faltan el usuario y la contraseña de aplicación del correo (SMTP_USER / SMTP_PASSWORD).")
    msg = MIMEMultipart("alternative")
    msg["Subject"] = asunto
    msg["From"] = smtp["user"]
    msg["To"] = ", ".join(destinatarios)
    msg.attach(MIMEText(texto, "plain", "utf-8"))
    msg.attach(MIMEText(html_cuerpo, "html", "utf-8"))
    with smtplib.SMTP(smtp.get("host") or "smtp.gmail.com", int(smtp.get("port") or 587), timeout=60) as servidor:
        servidor.starttls()
        servidor.login(smtp["user"], smtp["password"])
        servidor.sendmail(smtp["user"], destinatarios, msg.as_string())
