"""
Vista de campo (celular): reglas puras, sin Streamlit ni base.

- Qué ve cada rol y qué botones tiene la pantalla de inicio (BOTONES: agregar un botón es sumar una línea).
- Interpretar lo que se escribe o escanea en «Código / QR» (activo, OT, repuesto o búsqueda libre).
- «Mis OTs», atraso y orden; ficha rápida de un activo; resumen antes de cerrar una OT.
- Comprimir las fotos de la cámara antes de subirlas.
"""
import io
import re
import unicodedata
from datetime import date, datetime
from urllib.parse import parse_qs, urlparse

from database import ot_etapas as E

# ------------------------------------------------------------------
# Roles
# ------------------------------------------------------------------
ROLES_CAMPO = ("tecnico", "consulta")          # entran directo a la vista de campo
PUEDEN_TRABAJAR = ("tecnico", "admin")         # crear y trabajar OTs, descontar repuestos, OK de parada
NOMBRE_ROL = {"admin": "Coordinador", "tecnico": "Técnico", "consulta": "Consulta", "gerente": "Gerencia",
              "logistica": "Logística", "operador": "Operador"}


def roles_de(texto):
    return [r.strip() for r in str(texto or "").split(",") if r.strip()]


def entra_a_campo(roles):
    """Técnico o Consulta (y no Coordinador) entran a la vista de campo; el Coordinador elige."""
    return "admin" not in roles and any(r in ROLES_CAMPO for r in roles)


def puede_usar_campo(roles):
    return "admin" in roles or any(r in ROLES_CAMPO for r in roles)


def tiene_mas(roles):
    """Botón «Más»: el Coordinador o quien tiene otros roles además de los de campo."""
    return "admin" in roles or any(r not in ROLES_CAMPO for r in roles)


def puede_trabajar(roles):
    return any(r in PUEDEN_TRABAJAR for r in roles)


def rol_principal(roles):
    for r in ("admin", "tecnico", "consulta"):
        if r in roles:
            return r
    return roles[0] if roles else "consulta"


# ------------------------------------------------------------------
# Pantalla de inicio: botones (texto, ícono, roles que lo ven, pantalla destino, condición)
# ------------------------------------------------------------------
BOTONES = [
    {"clave": "ots", "texto": "OTs", "icono": "🛠️", "roles": ("tecnico", "admin", "consulta"), "destino": "ots"},
    {"clave": "stock", "texto": "Stock", "icono": "📦", "roles": ("tecnico", "admin", "consulta"), "destino": "stock"},
    {"clave": "nueva", "texto": "Nueva correctiva", "icono": "➕", "roles": ("tecnico", "admin"), "destino": "nueva"},
    {"clave": "parada", "texto": "Parada en curso", "icono": "🏭", "roles": ("tecnico", "admin"), "destino": "parada",
     "condicion": "parada_en_curso"},
    {"clave": "mas", "texto": "Más", "icono": "⋯", "roles": None, "destino": "mas", "condicion": "tiene_mas"},
]


def botones_para(roles, contexto=None):
    """Botones visibles para estos roles. contexto: {condición: bool} (parada_en_curso, tiene_mas)."""
    contexto = contexto or {}
    salida = []
    for b in BOTONES:
        if b["roles"] is not None and not any(r in b["roles"] for r in roles):
            continue
        if b.get("condicion") and not contexto.get(b["condicion"]):
            continue
        salida.append(b)
    return salida


# ------------------------------------------------------------------
# «Código / QR»
# ------------------------------------------------------------------
def normalizar(texto):
    plano = unicodedata.normalize("NFKD", str(texto or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", plano).strip()


def _codigo_activo(m):
    return str(m.get("codigo_jerarquico") or "").strip().lower(), str(m.get("codigo") or "").strip().lower()


def interpretar_codigo(texto, ots, maquinas, repuestos, limite=12):
    """Lo que se tipeó o escaneó -> {"tipo": "ot"|"activo"|"repuesto"|"lista"|"nada", "id", "opciones"}.
    Acepta el link de una etiqueta QR (…?activo=001A01, ?repuesto=12, ?ot=OT-2026-0005, ?equipo=5)."""
    crudo = str(texto or "").strip()
    if not crudo:
        return {"tipo": "nada"}
    if "?" in crudo or crudo.lower().startswith("http"):
        params = parse_qs(urlparse(crudo).query)
        for clave, tipo in (("activo", "activo"), ("equipo", "activo"), ("repuesto", "repuesto"), ("ot", "ot")):
            if params.get(clave):
                valor = params[clave][0]
                if tipo == "repuesto":                                   # la etiqueta lleva el id del repuesto
                    por_id = next((r for r in repuestos if str(r.get("id")) == valor.strip()), None)
                    if por_id:
                        return {"tipo": "repuesto", "id": por_id["id"]}
                return interpretar_codigo(params[clave][0], ots, maquinas, repuestos, limite) if tipo != "activo" \
                    else _activo_por(params[clave][0], maquinas) or {"tipo": "nada"}
    q = crudo.lower()
    # OT por código completo
    for o in ots:
        if str(o.get("codigo") or "").lower() == q or str(o.get("codigo") or "").lower() == f"ot-{q}":
            return {"tipo": "ot", "id": o["id"]}
    # activo por código
    encontrado = _activo_por(crudo, maquinas)
    if encontrado:
        return encontrado
    # repuesto por código interno, código OpenOrange o id
    for r in repuestos:
        if q in (str(r.get("codigo_interno") or "").lower(), str(r.get("codigo_openorange") or "").lower()):
            return {"tipo": "repuesto", "id": r["id"]}
    # número suelto: OT del año más reciente con ese número
    if re.fullmatch(r"\d{1,6}", q):
        n = int(q)
        candidatas = [o for o in ots if re.search(r"-(\d+)$", str(o.get("codigo") or ""))
                      and int(re.search(r"-(\d+)$", str(o["codigo"])).group(1)) == n]
        if candidatas:
            candidatas.sort(key=lambda o: str(o.get("codigo")), reverse=True)
            return {"tipo": "ot", "id": candidatas[0]["id"]}
    # búsqueda libre
    palabras = normalizar(crudo).split()
    opciones = []
    for m in maquinas:
        if m.get("activo") is False:
            continue
        pajar = normalizar(" ".join(str(m.get(c) or "") for c in ("nombre", "codigo", "codigo_jerarquico", "tag")))
        if all(p in pajar for p in palabras):
            opciones.append({"tipo": "activo", "id": m["id"], "texto": m.get("nombre")})
    for r in repuestos:
        pajar = normalizar(" ".join(str(r.get(c) or "") for c in ("nombre", "codigo_interno", "codigo_openorange", "ubicacion")))
        if all(p in pajar for p in palabras):
            opciones.append({"tipo": "repuesto", "id": r["id"], "texto": r.get("nombre")})
    if not opciones:
        return {"tipo": "nada"}
    if len(opciones) == 1:
        return {"tipo": opciones[0]["tipo"], "id": opciones[0]["id"]}
    return {"tipo": "lista", "opciones": opciones[:limite], "total": len(opciones)}


def _activo_por(valor, maquinas):
    v = str(valor or "").strip().lower()
    if not v:
        return None
    for m in maquinas:
        if v in _codigo_activo(m):
            return {"tipo": "activo", "id": m["id"]}
    if re.fullmatch(r"\d+", v):                               # ?equipo=<id> de las etiquetas viejas
        for m in maquinas:
            if str(m.get("id")) == v:
                return {"tipo": "activo", "id": m["id"]}
    return None


# ------------------------------------------------------------------
# OTs
# ------------------------------------------------------------------
ORDEN_PRIORIDAD = {"Alta": 0, "Media": 1, "Baja": 2}


def _fecha(valor):
    if valor in (None, ""):
        return None
    if isinstance(valor, datetime):
        return valor.date()
    if isinstance(valor, date):
        return valor
    try:
        return datetime.fromisoformat(str(valor).replace("Z", "+00:00")[:19]).date() if "T" in str(valor) or " " in str(valor) \
            else date.fromisoformat(str(valor)[:10])
    except ValueError:
        return None


def atraso_dias(ot, planes_por_id, hoy):
    """Días de atraso: contra la fecha prometida o, en una preventiva, contra la fecha que tocaba el plan."""
    limite = _fecha(ot.get("fecha_prometida"))
    if limite is None and ot.get("tipo_mantenimiento") == "Preventivo" and ot.get("plan_id") in planes_por_id:
        limite = _fecha(planes_por_id[ot["plan_id"]].get("proxima_ejecucion"))
    if limite is None or not E.esta_abierta(ot):
        return 0
    return max((hoy - limite).days, 0)


def es_mia(ot, tecnico_id=None, nombre=None):
    if tecnico_id and ot.get("tecnico_id") == tecnico_id:
        return True
    return bool(nombre) and normalizar(ot.get("creado_por")) == normalizar(nombre)


def mis_ots(ots, tecnico_id=None, nombre=None, admin=False):
    """Abiertas, creadas por mí o asignadas a mí (el Coordinador ve todas las abiertas)."""
    return [o for o in ots if E.esta_abierta(o) and (admin or es_mia(o, tecnico_id, nombre))]


FILTROS = ["Todas", "Preventivas", "Correctivas", "Atrasadas"]


def filtrar_ots(ots, filtro, planes_por_id, hoy):
    if filtro == "Preventivas":
        return [o for o in ots if o.get("tipo_mantenimiento") == "Preventivo"]
    if filtro == "Correctivas":
        return [o for o in ots if o.get("tipo_mantenimiento") != "Preventivo"]
    if filtro == "Atrasadas":
        return [o for o in ots if atraso_dias(o, planes_por_id, hoy) > 0]
    return list(ots)


def ordenar_ots(ots, planes_por_id, hoy, tecnico_id=None, nombre=None):
    """Máquina parada primero, después prioridad, atraso (más atrasada primero) y las mías antes."""
    return sorted(ots, key=lambda o: (not o.get("maquina_parada"), ORDEN_PRIORIDAD.get(o.get("prioridad"), 1),
                                      -atraso_dias(o, planes_por_id, hoy), not es_mia(o, tecnico_id, nombre),
                                      str(o.get("codigo") or "")))


def contador_ots(ots, planes_por_id, hoy, tecnico_id=None, nombre=None, admin=False):
    mias = mis_ots(ots, tecnico_id, nombre, admin)
    return len(mias), sum(1 for o in mias if atraso_dias(o, planes_por_id, hoy) > 0)


# ------------------------------------------------------------------
# Ficha rápida del activo
# ------------------------------------------------------------------
def ficha_activo(activo_id, maquinas, ots, fallas, repuestos, activo_repuestos, planes_por_id, hoy,
                 tecnico_id=None, nombre=None):
    from database import arbol as A
    from database import stock as K
    arbol = A.Arbol(maquinas)
    ids = A.subarbol_ids(maquinas, activo_id)
    abiertas = [o for o in ots if o.get("maquina_id") in ids and E.esta_abierta(o)]
    abiertas = ordenar_ots(abiertas, planes_por_id, hoy, tecnico_id, nombre)
    abiertas.sort(key=lambda o: not es_mia(o, tecnico_id, nombre))           # las mías primero (orden estable)
    filas = [{"ot": o, "mia": es_mia(o, tecnico_id, nombre), "atraso": atraso_dias(o, planes_por_id, hoy),
              "donde": arbol.ruta(o["maquina_id"]) if o.get("maquina_id") in arbol.nodos else ""} for o in abiertas]
    antecedentes = []
    for o in ots:
        if o.get("maquina_id") in ids and o.get("estado") == "Completada" and o.get("tipo_mantenimiento") != "Preventivo":
            antecedentes.append({"fecha": _fecha(o.get("fecha_fin") or o.get("fecha_inicio")), "que": o.get("codigo"),
                                 "sintoma": o.get("sintoma") or o.get("descripcion"), "causa": o.get("causa"),
                                 "solucion": o.get("trabajo_realizado"), "ot_id": o["id"]})
    for f in fallas:
        if f.get("maquina_id") in ids:
            antecedentes.append({"fecha": _fecha(f.get("fecha_deteccion") or f.get("created_at")), "que": f"Falla #{f['id']}",
                                 "sintoma": f.get("sintomas") or f.get("descripcion"), "causa": f.get("causa_raiz"),
                                 "solucion": f.get("accion"), "ot_id": None})
    antecedentes.sort(key=lambda a: a["fecha"] or date.min, reverse=True)
    por_rep = {r["id"]: r for r in repuestos}
    reps = []
    for fila in K.instalados_en(activo_repuestos, ids):
        r = por_rep.get(fila.get("repuesto_id"))
        if r:
            reps.append({"repuesto": r, "cantidad": fila.get("cantidad"), "disponible": K.disponible(r),
                         "reservado": K.reservado(r), "ubicacion": r.get("ubicacion")})
    return {"ruta": arbol.ruta(activo_id) if activo_id in arbol.nodos else "", "codigo": arbol.codigo(activo_id),
            "preventivas": [f for f in filas if f["ot"].get("tipo_mantenimiento") == "Preventivo"],
            "correctivas": [f for f in filas if f["ot"].get("tipo_mantenimiento") != "Preventivo"],
            "fallas": antecedentes[:3], "repuestos": reps,
            "mi_ot": next((f["ot"] for f in filas if f["mia"]), None)}


def donde_se_usa(repuesto_id, activo_repuestos, maquinas):
    from database import arbol as A
    arbol = A.Arbol(maquinas)
    return [arbol.etiqueta(f["activo_id"]) for f in activo_repuestos
            if f.get("repuesto_id") == repuesto_id and f.get("activo_id") in arbol.nodos]


# ------------------------------------------------------------------
# Trabajo y cierre
# ------------------------------------------------------------------
def horas_tramos(tramos, ahora=None):
    """Horas de los tramos cerrados + el que está corriendo (si hay)."""
    total = 0.0
    for t in tramos:
        ini = E._dt(t.get("inicio"))
        fin = E._dt(t.get("fin")) if t.get("fin") else ahora
        if ini and fin:
            total += max((fin - ini).total_seconds() / 3600, 0)
    return round(total, 2)


def tramo_abierto(tramos, usuario):
    return next((t for t in tramos if not t.get("fin") and normalizar(t.get("usuario")) == normalizar(usuario)), None)


def resumen_cierre(ot, ot_repuestos, repuestos, tramos, ahora):
    por_rep = {r["id"]: r for r in repuestos}
    usados = {}
    for c in ot_repuestos:
        if c.get("ot_id") != ot.get("id"):
            continue
        rid = c.get("repuesto_id")
        u = usados.setdefault(rid, {"nombre": (por_rep.get(rid) or {}).get("nombre") or f"#{rid}", "cantidad": 0, "costo": 0.0})
        cant = int(c.get("cantidad_usada") or 0)
        u["cantidad"] += cant
        u["costo"] += cant * float(c.get("costo_unitario") or (por_rep.get(rid) or {}).get("costo_unitario") or 0)
    lista = [u for u in usados.values() if u["cantidad"]]
    horas = horas_tramos(tramos, ahora) if tramos else float(ot.get("horas_trabajadas") or 0)
    return {"repuestos": lista, "costo_repuestos": round(sum(u["costo"] for u in lista), 0), "horas": horas,
            "horas_parada": round(E.horas_parada_corriendo(ot, ahora), 2), "parada_corriendo": E.es_parada(ot)}


def neto_por_repuesto(ot_id, ot_repuestos):
    """Lo que la OT tiene usado de cada repuesto (salidas − devoluciones), para anular."""
    neto = {}
    for c in ot_repuestos:
        if c.get("ot_id") == ot_id:
            neto[c["repuesto_id"]] = neto.get(c["repuesto_id"], 0) + int(c.get("cantidad_usada") or 0)
    return {k: v for k, v in neto.items() if v > 0}


# ------------------------------------------------------------------
# Fotos
# ------------------------------------------------------------------
MAX_FOTOS = 3


def comprimir_foto(contenido, max_lado=1600, calidad=72):
    """Achica la foto del celular (JPEG, lado mayor 1600 px). Si no se puede leer, la deja como está."""
    try:
        from PIL import Image, ImageOps
        try:
            import pillow_heif
            pillow_heif.register_heif_opener()
        except Exception:
            pass
        img = ImageOps.exif_transpose(Image.open(io.BytesIO(contenido)))
        if img.mode not in ("RGB", "L"):
            img = img.convert("RGB")
        img.thumbnail((max_lado, max_lado))
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=calidad, optimize=True)
        return buf.getvalue(), "image/jpeg"
    except Exception:
        return contenido, None
