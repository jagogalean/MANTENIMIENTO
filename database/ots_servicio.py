"""
Reglas de negocio de las Órdenes de Trabajo, en UN solo lugar.

Antes estas reglas estaban repetidas dentro de cada pantalla y cada una
hacía las cosas un poco distinto. Ahora Órdenes de trabajo, Mis OTs,
Reportar falla, Avisos QR y Planes usan estas mismas funciones:

- generar_codigo_ot(): el código se calcula leyendo la base en el momento,
  no una copia de hace 15 segundos (reduce mucho los duplicados, H-06).
- validar_cambio_estado(): el permiso de trabajo es OBLIGATORIO para iniciar
  o completar una OT que lo requiere (H-11). Solo el admin puede forzar,
  y queda anotado.
- cambiar_estado(): al completar una OT preventiva, el plan registra la
  ejecución y calcula la próxima fecha, venga de la pantalla que venga (H-07),
  y siempre con la misma regla de cadencia (H-13).
- registrar_ejecucion_plan(): la regla única de "próxima fecha".
- Máquina parada: columna `maquina_parada` con las fechas reales de inicio y fin
  (las OTs viejas con el prefijo de texto se siguen reconociendo).
- Etapas, bitácora, fotos, cotizaciones con aprobación de gerencia y cierre con
  datos: la OT es el expediente de la reparación (reglas puras en ot_etapas.py).
"""
import logging
import mimetypes
import re
import unicodedata
from datetime import datetime, timedelta

import streamlit as st

from database.conection import (
    supabase, insert_ot, update_ot, consumir_repuesto_seguro,
    get_ots_cached, get_repuestos_cached, get_planes, update_plan,
    insert_plan_ejecucion, get_plan_ejecuciones,
)
from database import ot_etapas as E

log = logging.getLogger("cmms")
BUCKET = "ots"

ESTADOS_OT = ["Pendiente", "En Ejecucion", "Bloqueada", "Completada", "Diferida a parada"]
NOMBRE_ESTADO = {"Pendiente": "Pendiente", "En Ejecucion": "En ejecución", "Bloqueada": "Bloqueada",
                 "Completada": "Completada", "Diferida a parada": "Diferida a parada"}
TIPOS_OT = ["Correctivo", "Preventivo", "Predictivo"]
MARCA_PARADA = "[MÁQUINA PARADA]"


def _ahora():
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("America/Asuncion")).replace(tzinfo=None)
    except Exception:
        return datetime.now()


# ------------------------------------------------------------------
# Máquina parada
# ------------------------------------------------------------------
def es_parada(ot):
    return E.es_parada(ot) or str(ot.get("descripcion") or "").startswith(MARCA_PARADA)


def con_marca_parada(texto, parada):
    texto = (texto or "").strip()
    if texto.startswith(MARCA_PARADA):
        texto = texto[len(MARCA_PARADA):].strip()
    return f"{MARCA_PARADA} {texto}" if parada else texto


def descripcion_sin_marca(ot):
    texto = str(ot.get("descripcion") or "")
    return texto[len(MARCA_PARADA):].strip() if texto.startswith(MARCA_PARADA) else texto


# ------------------------------------------------------------------
# Refrescos
# ------------------------------------------------------------------
def refrescar_ots():
    get_ots_cached.clear()
    st.session_state.ots = get_ots_cached()


def refrescar_repuestos():
    get_repuestos_cached.clear()
    st.session_state.repuestos = get_repuestos_cached()


def refrescar_planes():
    st.session_state.planes = get_planes()
    st.session_state.plan_ejecuciones = get_plan_ejecuciones()


# ------------------------------------------------------------------
# Código de OT
# ------------------------------------------------------------------
def generar_codigo_ot():
    """Siguiente código del año, leído de la base en este momento. Ej: OT-2026-0007.

    Nota: todavía no es 100 % a prueba de dos altas en el mismo segundo; para
    eso hace falta una secuencia en PostgreSQL (Etapa 2 del plan técnico).
    """
    try:
        codigo = supabase.rpc("siguiente_codigo_ot", {}).execute().data
        if codigo:
            return codigo
    except Exception as e:                       # si la función no existe todavía, se usa el método anterior
        log.warning("siguiente_codigo_ot no disponible: %s", e)
    prefijo = f"OT-{_ahora().year}-"
    try:
        filas = (supabase.table("ots").select("codigo").like("codigo", f"{prefijo}%")
                 .order("codigo", desc=True).limit(50).execute().data) or []
    except Exception:
        filas = get_ots_cached()
    numeros = []
    for f in filas:
        cod = str(f.get("codigo") or "")
        if cod.startswith(prefijo):
            try:
                numeros.append(int(cod[len(prefijo):]))
            except ValueError:
                pass
    return f"{prefijo}{(max(numeros) + 1 if numeros else 1):04d}"


# ------------------------------------------------------------------
# Alta de OT
# ------------------------------------------------------------------
def crear_ot(datos, carrito=None):
    """Crea la OT y descuenta los repuestos del carrito (cada uno por la RPC atómica).

    datos: dict con maquina_id, tipo_mantenimiento, descripcion, estado, tecnico_id, ...
    carrito: lista de {repuesto_id, nombre, cantidad}
    Devuelve (codigo, lista_de_repuestos_que_no_se_pudieron_descontar).
    """
    codigo = generar_codigo_ot()
    ahora = _ahora()
    datos = dict(datos)
    usuario = datos.pop("usuario", None)
    parada = str(datos.get("descripcion") or "").startswith(MARCA_PARADA) or bool(datos.pop("maquina_parada", False))
    datos["descripcion"] = con_marca_parada(datos.get("descripcion"), False)
    fila = {
        "codigo": codigo,
        "estado": "Pendiente",
        "fecha_inicio": ahora.isoformat(),
        "horas_paro": 0,
        "costo_mano_obra": 0,
        "requiere_permiso_trabajo": False,
        "permiso_trabajo_emitido": False,
    }
    fila.update(datos)
    if fila.get("estado") == "Completada" and not fila.get("fecha_fin"):
        fila["fecha_fin"] = ahora.isoformat()
    fila.setdefault("etapa", {"En Ejecucion": "en_reparacion", "Completada": "cerrada"}.get(fila.get("estado"), "nueva"))
    fila.setdefault("etapa_desde", fila.get("fecha_inicio"))
    if parada:
        fila["maquina_parada"] = True
        fila["fecha_inicio_parada"] = fila.get("fecha_inicio")
    if usuario and not fila.get("creado_por"):
        fila["creado_por"] = _nombre_usuario(usuario)
    try:
        creada = insert_ot(fila)
    except Exception as e:
        if "creado_por" not in str(e):
            raise
        fila.pop("creado_por", None)                 # base sin sql/14_vista_campo.sql
        creada = insert_ot(fila)
    ot_id = creada[0]["id"] if creada else None
    origen = {"operador": "Aviso del operador", "qr_publico": "Aviso por QR", "tecnico": "Aviso del técnico"}.get(
        fila.get("origen"), "OT creada")
    registrar_evento(ot_id, "sistema", f"{origen}." + (" Máquina parada." if parada else ""), usuario,
                     etapa=fila.get("etapa"))
    fallidos = []
    for item in carrito or []:
        try:
            consumir_repuesto_seguro(ot_id, item["repuesto_id"], item["cantidad"])
        except ValueError:
            fallidos.append(item.get("nombre") or str(item["repuesto_id"]))
    refrescar_ots()
    if carrito:
        refrescar_repuestos()
    return codigo, fallidos


# ------------------------------------------------------------------
# Cambios de estado
# ------------------------------------------------------------------
def falta_permiso(ot):
    return bool(ot.get("requiere_permiso_trabajo")) and not bool(ot.get("permiso_trabajo_emitido"))


def validar_cambio_estado(ot, nuevo_estado, motivo_bloqueo=None, forzar=False):
    """Devuelve un mensaje de error en lenguaje llano, o None si el cambio es válido."""
    if nuevo_estado not in ESTADOS_OT:
        return "Estado no válido."
    if nuevo_estado == "Diferida a parada" and ot.get("estado") != nuevo_estado:
        return "Para mandar una OT a una parada usá «Diferir a parada» (elige la parada y reserva los repuestos)."
    if nuevo_estado == "Bloqueada" and not (motivo_bloqueo or "").strip():
        return "Escribí el motivo del bloqueo (por ejemplo: falta un repuesto)."
    if nuevo_estado in ("En Ejecucion", "Completada") and falta_permiso(ot) and not forzar:
        return ("Esta OT requiere permiso de trabajo y todavía no está emitido. "
                "No se puede iniciar ni completar hasta que se emita.")
    return None


def _falta_cierre(ot, nuevo_estado, cambios=None):
    """Una correctiva no se cierra sin equipo, síntoma, causa, solución y modo de falla (Fase 3)."""
    if nuevo_estado != "Completada" or ot.get("estado") == "Completada":
        return None
    from database import fallas_similares as F
    faltan = F.faltan_datos_cierre(ot, cambios)
    return F.mensaje_faltan(faltan) if faltan else None


def cambiar_estado(ot, nuevo_estado, motivo_bloqueo=None, extra=None, forzar=False, usuario=None):
    """Aplica el cambio de estado con todas las reglas. Devuelve (ok, mensaje)."""
    error = validar_cambio_estado(ot, nuevo_estado, motivo_bloqueo, forzar)
    if error:
        return False, error
    error = _falta_cierre(ot, nuevo_estado, extra)
    if error:
        return False, error
    ahora = _ahora()
    patch = dict(extra or {})
    patch["estado"] = nuevo_estado
    patch["motivo_bloqueo"] = (motivo_bloqueo or "").strip() if nuevo_estado == "Bloqueada" else None
    recien_completada = nuevo_estado == "Completada" and ot.get("estado") != "Completada"
    if recien_completada and not ot.get("fecha_fin") and not patch.get("fecha_fin"):
        patch["fecha_fin"] = ahora.isoformat()
    if forzar and usuario:
        nota = f"[Cierre forzado por {usuario.get('nombre') or 'administrador'} el {ahora:%d/%m/%Y %H:%M}]"
        patch["descripcion"] = f"{ot.get('descripcion') or ''}\n{nota}".strip()
    if nuevo_estado != ot.get("estado"):         # la etapa acompaña al estado (pantallas clásicas: Mis OTs)
        patch.setdefault("etapa", {"Pendiente": "nueva", "En Ejecucion": "en_reparacion",
                                   "Bloqueada": "esperando_repuesto", "Completada": "cerrada",
                                   "Diferida a parada": "diferida"}[nuevo_estado])
        patch.setdefault("etapa_desde", ahora.isoformat())
        if recien_completada:
            patch.update({k: v for k, v in E.patch_parada(ot, False, ahora).items() if k not in patch})
    update_ot(ot.get("id"), patch)
    if nuevo_estado != ot.get("estado"):
        registrar_evento(ot.get("id"), "etapa", f"Pasó a «{NOMBRE_ESTADO.get(nuevo_estado)}»"
                         + (f": {patch['motivo_bloqueo']}" if patch.get("motivo_bloqueo") else ""), usuario,
                         etapa=patch.get("etapa"))
    if recien_completada:
        fin = patch.get("fecha_fin") or ot.get("fecha_fin")
        registrar_ejecucion_plan(ot, fecha_realizada=_a_fecha(fin))
    refrescar_ots()
    return True, f"{ot.get('codigo')} quedó en «{NOMBRE_ESTADO.get(nuevo_estado, nuevo_estado)}»."


# ------------------------------------------------------------------
# Plan preventivo: regla única de próxima fecha
# ------------------------------------------------------------------
def proxima_fecha_plan(plan, fecha_realizada):
    """Sigue la cadencia programada (fecha programada + frecuencia), no "hoy + frecuencia",
    para que un atraso o un adelanto no desordene el calendario repartido.
    Si se atrasó varios ciclos, salta los vencidos."""
    frecuencia = int(plan.get("frecuencia_dias") or 30)
    try:
        base = datetime.strptime(str(plan.get("proxima_ejecucion"))[:10], "%Y-%m-%d").date()
    except (TypeError, ValueError):
        base = fecha_realizada
    nueva = base + timedelta(days=frecuencia)
    while nueva <= fecha_realizada:
        nueva += timedelta(days=frecuencia)
    return nueva


def _a_fecha(valor):
    try:
        return datetime.fromisoformat(str(valor).replace("Z", "+00:00")).date()
    except (TypeError, ValueError):
        return None


def registrar_ejecucion_plan(ot_o_plan, es_plan=False, fecha_realizada=None):
    """Registra la ejecución del plan y mueve su próxima fecha.

    Recibe una OT (usa su plan_id) o, con es_plan=True, el plan directamente.
    fecha_realizada: el día en que de verdad se hizo (por ejemplo, la fecha de cierre
    cargada en «Cerrar con fecha»). Si no se indica, se toma hoy.
    """
    if es_plan:
        plan = ot_o_plan
    else:
        plan_id = ot_o_plan.get("plan_id")
        if not plan_id:
            return False
        planes = get_planes()            # siempre de la base: la copia de la sesión puede estar vieja
        plan = next((p for p in planes if p.get("id") == plan_id), None)
    if not plan:
        return False
    hoy = fecha_realizada or _ahora().date()
    nueva = proxima_fecha_plan(plan, hoy)
    insert_plan_ejecucion({
        "plan_id": plan.get("id"),
        "maquina_id": plan.get("maquina_id"),
        "fecha_programada": plan.get("proxima_ejecucion"),
        "fecha_realizada": hoy.strftime("%Y-%m-%d"),
    })
    update_plan(plan.get("id"), {
        "ultima_ejecucion": hoy.strftime("%Y-%m-%d"),
        "proxima_ejecucion": nueva.strftime("%Y-%m-%d"),
    })
    refrescar_planes()
    return True


# ------------------------------------------------------------------
# Bitácora y archivos de la OT
# ------------------------------------------------------------------
def _nombre_usuario(usuario):
    if isinstance(usuario, dict):
        return usuario.get("nombre") or usuario.get("email")
    return usuario


def registrar_evento(ot_id, tipo, texto, usuario=None, etapa=None, archivo_path=None):
    """Anota algo en la bitácora de la OT. Si falla, no frena la operación principal."""
    if not ot_id:
        return None
    try:
        return supabase.table("ot_eventos").insert({
            "ot_id": ot_id, "tipo": tipo, "texto": texto, "usuario": _nombre_usuario(usuario),
            "etapa": etapa, "archivo_path": archivo_path,
        }).execute().data
    except Exception as e:
        log.warning("No se pudo registrar el evento de la OT %s: %s", ot_id, e)
        return None


def listar_eventos(ot_id):
    return (supabase.table("ot_eventos").select("*").eq("ot_id", ot_id)
            .order("creado_en", desc=True).execute().data) or []


def _nombre_archivo_seguro(nombre):
    base = unicodedata.normalize("NFKD", nombre or "").encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^A-Za-z0-9._-]+", "_", base).strip("._") or "archivo"


def subir_archivo(ot_id, nombre, contenido, content_type):
    """Sube una foto o PDF a la carpeta privada de la OT y devuelve su ruta."""
    ruta = f"{ot_id}/{_ahora():%Y%m%d_%H%M%S}_{_nombre_archivo_seguro(nombre)}"
    supabase.storage.from_(BUCKET).upload(ruta, contenido, {"content-type": content_type or "application/octet-stream"})
    return ruta


def url_archivo(ruta, segundos=3600, bucket=BUCKET):
    """Enlace temporal para ver un archivo privado (de la OT o, con bucket='cotizaciones', del comparativo)."""
    try:
        r = supabase.storage.from_(bucket).create_signed_url(ruta, segundos)
        return r.get("signedURL") or r.get("signedUrl") or r.get("signed_url")
    except Exception as e:
        log.warning("No se pudo firmar %s: %s", ruta, e)
        return None


def agregar_nota(ot, texto, usuario, archivos=()):
    """Nota de bitácora con fotos o PDFs opcionales. archivos: [(nombre, bytes, content_type)]."""
    texto = (texto or "").strip()
    subidos = 0
    for nombre, contenido, tipo in archivos:
        ruta = subir_archivo(ot["id"], nombre, contenido, tipo)
        registrar_evento(ot["id"], "foto", texto or None, usuario, etapa=E.etapa_de(ot), archivo_path=ruta)
        subidos += 1
        texto = ""                                  # el texto va solo con la primera foto
    if texto:
        registrar_evento(ot["id"], "nota", texto, usuario, etapa=E.etapa_de(ot))
    return subidos


# ------------------------------------------------------------------
# Etapas, parada y cierre
# ------------------------------------------------------------------
def mover_etapa(ot, etapa, usuario, esperando_a=None, fecha_prometida=None, nota=None, extra=None):
    """Pasa la OT a otra etapa con todas las reglas. Devuelve (ok, mensaje)."""
    estado = E.ESTADO_DE[etapa]
    if estado != ot.get("estado"):
        error = validar_cambio_estado(ot, estado, motivo_bloqueo="-") or _falta_cierre(ot, estado, extra)
        if error:
            return False, error
    ahora = _ahora()
    patch = E.patch_etapa(ot, etapa, ahora, esperando_a=esperando_a, fecha_prometida=fecha_prometida)
    patch.update(extra or {})
    update_ot(ot["id"], patch)
    texto = f"Pasó a «{E.NOMBRE[etapa]}»"
    if patch.get("esperando_a"):
        texto += f" · esperando a {patch['esperando_a']}"
    if patch.get("fecha_prometida"):
        texto += f" · prometido para el {datetime.fromisoformat(str(patch['fecha_prometida'])):%d/%m/%Y}"
    if nota:
        texto += f". {nota.strip()}"
    registrar_evento(ot["id"], "etapa", texto, usuario, etapa=etapa)
    if estado == "Completada" and ot.get("estado") != "Completada":
        fin = patch.get("fecha_fin") or ot.get("fecha_fin")
        registrar_ejecucion_plan(ot, fecha_realizada=_a_fecha(fin))
    refrescar_ots()
    return True, f"{ot.get('codigo')} pasó a «{E.NOMBRE[etapa]}»."


def cambiar_parada(ot, parada, usuario, momento=None):
    """Marca o desmarca la máquina parada. momento: hora real (por defecto, ahora)."""
    patch = E.patch_parada(ot, parada, momento or _ahora())
    if not patch:
        return
    update_ot(ot["id"], patch)
    registrar_evento(ot["id"], "sistema", "Máquina parada." if parada else
                     f"La máquina volvió a funcionar ({patch.get('horas_paro', 0):.1f} h de parada).", usuario,
                     etapa=E.etapa_de(ot))
    refrescar_ots()


def validar_horario_parada(inicio, fin, ahora=None):
    """Error en texto si el horario de parada no sirve; None si está bien. fin=None: sigue parada."""
    ahora = ahora or _ahora()
    if inicio is None:
        return "Falta el inicio de la parada."
    if inicio > ahora + timedelta(minutes=5):
        return "El inicio de la parada no puede ser en el futuro."
    if fin is not None:
        if fin <= inicio:
            return "El fin de la parada tiene que ser después del inicio."
        if fin > ahora + timedelta(minutes=5):
            return "El fin de la parada no puede ser en el futuro."
    return None


def cargar_horario_parada(ot, inicio, fin, usuario):
    """Carga o corrige la parada de máquina con su horario real (desde – hasta).

    Sirve cuando no se pudo marcar en el momento: p. ej. empezó ayer y terminó hoy a las 10.
    fin=None deja la máquina parada desde «inicio». Reemplaza las horas de parada anteriores de la OT.
    Devuelve (ok, mensaje)."""
    error = validar_horario_parada(inicio, fin)
    if error:
        return False, error
    if fin is None:
        patch = {"maquina_parada": True, "fecha_inicio_parada": inicio.isoformat(), "fecha_fin_parada": None,
                 "horas_paro": 0}
        texto = f"Máquina parada desde el {inicio:%d/%m %H:%M} (cargado a mano)."
    else:
        horas = round((fin - inicio).total_seconds() / 3600, 2)
        patch = {"maquina_parada": False, "fecha_inicio_parada": inicio.isoformat(),
                 "fecha_fin_parada": fin.isoformat(), "horas_paro": horas}
        texto = (f"Parada cargada a mano: del {inicio:%d/%m %H:%M} al {fin:%d/%m %H:%M} "
                 f"({horas:.1f} h de parada).")
    update_ot(ot["id"], patch)
    registrar_evento(ot["id"], "sistema", texto, usuario, etapa=E.etapa_de(ot))
    refrescar_ots()
    return True, texto


def actualizar_espera(ot, usuario, esperando_a, fecha_prometida):
    patch = {"esperando_a": (esperando_a or "").strip() or None,
             "fecha_prometida": fecha_prometida.isoformat() if fecha_prometida else None}
    update_ot(ot["id"], patch)
    registrar_evento(ot["id"], "nota", f"Esperando a {patch['esperando_a'] or '—'}"
                     + (f", prometido para el {fecha_prometida:%d/%m/%Y}" if fecha_prometida else ""), usuario,
                     etapa=E.etapa_de(ot))
    refrescar_ots()


def cerrar_trabajo(ot, usuario, trabajo_realizado, causa=None, horas=None, falta_factura=False,
                   sintoma=None, modo_falla_id=None, especialidad=None, maquina_id=None):
    """Termina el trabajo: guarda qué se vio, por qué pasó y qué se hizo y, si no falta la factura, cierra la OT.
    En una correctiva, síntoma, causa, solución y modo de falla son obligatorios."""
    extra = {"trabajo_realizado": (trabajo_realizado or "").strip() or None, "causa": (causa or "").strip() or None}
    if sintoma is not None:
        extra["sintoma"] = sintoma.strip() or None
    if modo_falla_id is not None:
        extra["modo_falla_id"] = modo_falla_id
    if especialidad is not None:
        extra["especialidad"] = especialidad or None
    if maquina_id is not None and maquina_id != ot.get("maquina_id"):
        extra["maquina_id"] = maquina_id
    if horas:
        extra["horas_trabajadas"] = float(horas)
    nota = "Trabajo realizado: " + extra["trabajo_realizado"] if extra["trabajo_realizado"] else None
    return mover_etapa(ot, "por_facturar" if falta_factura else "cerrada", usuario, nota=nota, extra=extra)


def cargar_factura(ot, usuario, monto, numero, archivo=None):
    """Registra la factura del tercero y cierra la OT."""
    extra = {"tipo_ejecucion": "tercerizado", "costo_factura_tercero": float(monto or 0),
             "numero_factura": (numero or "").strip() or None}
    if archivo:
        ruta = subir_archivo(ot["id"], *archivo)
        registrar_evento(ot["id"], "foto", f"Factura {extra['numero_factura'] or ''}".strip(), usuario,
                         etapa=E.etapa_de(ot), archivo_path=ruta)
    return mover_etapa(ot, "cerrada", usuario, nota=f"Factura cargada por Gs. {float(monto or 0):,.0f}".replace(",", "."),
                       extra=extra)


# ------------------------------------------------------------------
# Cotizaciones y aprobación de gerencia
# ------------------------------------------------------------------
def listar_cotizaciones(ot_id=None, estado=None):
    q = supabase.table("ot_cotizaciones").select("*").order("creado_en", desc=True)
    if ot_id is not None:
        q = q.eq("ot_id", ot_id)
    if estado:
        q = q.eq("estado", estado)
    return q.execute().data or []


def agregar_cotizacion(ot, usuario, proveedor_id, proveedor, monto, moneda="PYG", detalle=None, plazo=None, archivo=None):
    ruta = subir_archivo(ot["id"], *archivo) if archivo else None
    fila = supabase.table("ot_cotizaciones").insert({
        "ot_id": ot["id"], "proveedor_id": proveedor_id, "proveedor": proveedor, "monto": float(monto or 0),
        "moneda": moneda, "detalle": (detalle or "").strip() or None, "plazo": (plazo or "").strip() or None,
        "archivo_path": ruta, "creado_por": _nombre_usuario(usuario),
    }).execute().data
    registrar_evento(ot["id"], "cotizacion", f"Cotización de {proveedor}: {moneda} {float(monto or 0):,.0f}"
                     .replace(",", "."), usuario, etapa=E.etapa_de(ot), archivo_path=ruta)
    return fila


def enviar_a_aprobacion(ot, usuario):
    pendientes = listar_cotizaciones(ot["id"], "Por aprobar")
    if not pendientes:
        return False, "Cargá al menos una cotización antes de enviarla a gerencia."
    return mover_etapa(ot, "por_aprobar", usuario, esperando_a="Gerencia",
                       nota=f"{len(pendientes)} cotización(es) enviada(s) a gerencia.")


def decidir_cotizacion(cotizacion, ot, aprobar, usuario, motivo=None, en_nombre_de=None):
    """Aprueba o rechaza una cotización y mueve la OT.

    en_nombre_de: cuando el coordinador registra una aprobación que gerencia dio por otro medio.
    """
    ahora = _ahora()
    quien = _nombre_usuario(usuario)
    if en_nombre_de:
        quien = f"{en_nombre_de} (registrado por {quien})"
    supabase.table("ot_cotizaciones").update({
        "estado": "Aprobada" if aprobar else "Rechazada", "decidido_por": quien,
        "decidido_en": ahora.isoformat(), "motivo": (motivo or "").strip() or None,
    }).eq("id", cotizacion["id"]).execute()
    monto = f"{cotizacion.get('moneda') or 'PYG'} {float(cotizacion.get('monto') or 0):,.0f}".replace(",", ".")
    if aprobar:
        otras = [c for c in listar_cotizaciones(ot["id"], "Por aprobar") if c["id"] != cotizacion["id"]]
        for c in otras:
            supabase.table("ot_cotizaciones").update({
                "estado": "Rechazada", "decidido_por": quien, "decidido_en": ahora.isoformat(),
                "motivo": "Se aprobó otra cotización"}).eq("id", c["id"]).execute()
        registrar_evento(ot["id"], "aprobacion", f"Aprobada por {quien}: {cotizacion.get('proveedor')} · {monto}"
                         + (f". {motivo}" if motivo else ""), usuario, etapa=E.etapa_de(ot))
        extra = {"responsable": "tercero", "tipo_ejecucion": "tercerizado"}
        if cotizacion.get("proveedor_id"):
            extra["proveedor_id"] = cotizacion["proveedor_id"]
        return mover_etapa(ot, "programada", usuario, esperando_a=cotizacion.get("proveedor"), extra=extra)
    registrar_evento(ot["id"], "aprobacion", f"Rechazada por {quien}: {cotizacion.get('proveedor')} · {monto}"
                     + (f". Motivo: {motivo}" if motivo else ""), usuario, etapa=E.etapa_de(ot))
    if E.etapa_de(ot) == "por_aprobar" and not listar_cotizaciones(ot["id"], "Por aprobar"):
        return mover_etapa(ot, "cotizando", usuario, nota="Gerencia rechazó la cotización: hay que volver a cotizar.")
    refrescar_ots()
    return True, "Cotización rechazada."



# ------------------------------------------------------------------
# Conexión con el Comparativo de cotizaciones (informe PDF + correo a Compras)
# ------------------------------------------------------------------
MONEDAS_COMPARATIVO = ("PYG", "USD")


def datos_para_comparativo(ot, maquina_nombre=None):
    """Lo que el comparativo necesita para arrancar precargado desde la OT:
    objeto, máquina y las cotizaciones pendientes (con sus archivos)."""
    cotis = []
    for c in sorted(listar_cotizaciones(ot["id"], "Por aprobar"), key=lambda c: c.get("id") or 0):
        archivo_nombre = archivo_bytes = archivo_tipo = None
        if c.get("archivo_path"):
            try:
                archivo_bytes = supabase.storage.from_(BUCKET).download(c["archivo_path"])
                archivo_nombre = c["archivo_path"].split("/")[-1]
                archivo_tipo = mimetypes.guess_type(archivo_nombre)[0] or "application/octet-stream"
            except Exception as e:
                log.warning("No se pudo bajar %s: %s", c["archivo_path"], e)
        cotis.append({
            "proveedor": c.get("proveedor") or "Proveedor", "nro_cotizacion": None, "fecha_cotizacion": None,
            "validez_dias": None, "moneda": c.get("moneda") if c.get("moneda") in MONEDAS_COMPARATIVO else "PYG",
            "monto": float(c.get("monto") or 0), "incluye_iva": True, "iva_pct": 10,
            "plazo_entrega": c.get("plazo"), "garantia": None, "forma_pago": None, "alcance": c.get("detalle"),
            "observaciones": None, "archivo_nombre": archivo_nombre, "archivo_bytes": archivo_bytes,
            "archivo_tipo": archivo_tipo, "ot_cotizacion_id": c["id"],
        })
    desc = descripcion_sin_marca(ot)
    return {"ot_id": ot["id"], "codigo": ot.get("codigo"), "objeto": (desc.splitlines() or [""])[0][:120],
            "descripcion": desc, "maquina": maquina_nombre, "cotis": cotis}


def vincular_comparativo(ot, comparativo_id, codigo, cotis, recomendado, usuario, pdf=None, pdf_nombre=None):
    """Después de enviar el comparativo a Compras: las cotizaciones quedan en la OT (sin cargarlas de nuevo),
    se marca la recomendada, el PDF va a la bitácora y la OT pasa a «Por aprobar» de gerencia."""
    for c in cotis:
        es_recomendada = c.get("proveedor") == recomendado
        if c.get("ot_cotizacion_id"):
            supabase.table("ot_cotizaciones").update({"comparativo_id": comparativo_id, "recomendada": es_recomendada}) \
                .eq("id", c["ot_cotizacion_id"]).execute()
            continue
        ruta = None
        if c.get("archivo_bytes"):
            try:
                ruta = subir_archivo(ot["id"], c.get("archivo_nombre") or "cotizacion", c["archivo_bytes"], c.get("archivo_tipo"))
            except Exception as e:
                log.warning("No se pudo copiar el archivo de %s a la OT: %s", c.get("proveedor"), e)
        supabase.table("ot_cotizaciones").insert({
            "ot_id": ot["id"], "proveedor": c.get("proveedor"), "monto": float(c.get("monto") or 0),
            "moneda": c.get("moneda") or "PYG", "detalle": c.get("alcance"), "plazo": c.get("plazo_entrega"),
            "archivo_path": ruta, "creado_por": _nombre_usuario(usuario), "comparativo_id": comparativo_id,
            "recomendada": es_recomendada,
        }).execute()
    ruta_pdf = None
    if pdf:
        try:
            ruta_pdf = subir_archivo(ot["id"], pdf_nombre or f"Informe_{codigo}.pdf", pdf, "application/pdf")
        except Exception as e:
            log.warning("No se pudo copiar el informe a la OT: %s", e)
    registrar_evento(ot["id"], "cotizacion", f"Comparativo {codigo} enviado a Compras con {len(cotis)} cotizaciones. "
                     f"Recomendado: {recomendado}.", usuario, etapa=E.etapa_de(ot), archivo_path=ruta_pdf)
    if E.etapa_de(ot) in ("nueva", "diagnostico", "cotizando"):
        return mover_etapa(ot, "por_aprobar", usuario, esperando_a="Gerencia",
                           extra={"responsable": "tercero", "tipo_ejecucion": "tercerizado"})
    refrescar_ots()
    return True, f"El comparativo {codigo} quedó vinculado a {ot.get('codigo')}."


def comparativo_de(comparativo_id):
    """Código y ruta del informe PDF de un comparativo (o None)."""
    if not comparativo_id:
        return None
    filas = supabase.table("comparativos_cotizacion").select("id,codigo,informe_pdf_path,proveedor_recomendado") \
        .eq("id", comparativo_id).execute().data
    return filas[0] if filas else None
