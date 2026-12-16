"""
Historial y aviso de fallas similares (Fase 3).

- Datos obligatorios al cerrar una OT correctiva: equipo, síntoma, causa, solución
  (trabajo_realizado) y modo de falla. La base también lo controla (sql/12).
- Búsqueda de antecedentes: rpc_buscar_fallas_similares (pg_trgm + unaccent, sin IA).
  Si la base todavía no tiene la migración 12, se busca acá con la misma idea
  (trigramas sobre texto normalizado), para que la pantalla no se rompa.
- Historial: OTs correctivas cerradas + fallas del módulo de RCA, con filtros y Excel.

Futuro (no ahora): búsqueda semántica con embeddings. Se suma dentro de `buscar()`
(mezclando resultados) sin cambiar lo que reciben las pantallas.
"""
import re
import unicodedata
from datetime import date, datetime

import streamlit as st

UMBRAL_INICIAL = 0.25
UMBRAL_OTRA_MAQUINA = 0.5
RELACIONES = ("Mismo equipo", "Mismo conjunto", "Misma máquina", "Otra máquina", "Sin equipo elegido")
BONUS = {"Mismo equipo": 0.30, "Mismo conjunto": 0.20, "Misma máquina": 0.10}
ESPECIALIDADES = ["Mecánica", "Eléctrica", "Instrumentación", "Hidráulica / Neumática", "Refrigeración", "Otra"]
MODOS_INICIALES = ["Desgaste", "Rotura", "Falta de lubricación", "Eléctrica", "Falla de control / PLC",
                   "Desajuste / alineación", "Contaminación / suciedad", "Fuga", "Sobrecarga / sobretemperatura",
                   "Material o repuesto defectuoso", "Mala operación", "Causa externa", "Otra"]
PALABRAS_VACIAS = {"el", "la", "los", "las", "lo", "de", "del", "en", "por", "con", "se", "un", "una", "unos", "unas",
                   "y", "e", "o", "u", "a", "al", "que", "su", "sus", "es", "para", "le", "les"}
MINIMO_TEXTO = 4


# ------------------------------------------------------------------
# Cierre de correctivas
# ------------------------------------------------------------------
def es_correctiva(ot):
    return (ot.get("tipo_mantenimiento") or "Correctivo") == "Correctivo"


def _lleno(valor, minimo=3):
    return len(str(valor or "").strip()) >= minimo


def faltan_datos_cierre(ot, cambios=None):
    """Lo que falta para cerrar la OT (lista vacía si está todo o si no es correctiva)."""
    datos = {**(ot or {}), **(cambios or {})}
    if not es_correctiva(datos):
        return []
    faltan = []
    if not datos.get("maquina_id"):
        faltan.append("equipo")
    if not _lleno(datos.get("sintoma")):
        faltan.append("síntoma")
    if not _lleno(datos.get("causa")):
        faltan.append("causa")
    if not _lleno(datos.get("trabajo_realizado")):
        faltan.append("solución")
    if not datos.get("modo_falla_id"):
        faltan.append("modo de falla")
    return faltan


def mensaje_faltan(faltan):
    return (f"Para cerrar una OT correctiva falta: {', '.join(faltan)}. "
            "Usá «Terminar el trabajo» y completá qué se vio, por qué pasó y qué se hizo.")


# ------------------------------------------------------------------
# Texto normalizado y similitud (igual idea que pg_trgm)
# ------------------------------------------------------------------
def normalizar(texto):
    """minúsculas, sin tildes, solo letras y números, sin palabras vacías (como f_normalizar en la base)."""
    plano = unicodedata.normalize("NFKD", str(texto or "")).encode("ascii", "ignore").decode().lower()
    return " ".join(p for p in re.split(r"[^a-z0-9]+", plano) if p and p not in PALABRAS_VACIAS)


def _trigramas(texto):
    salida = set()
    for palabra in texto.split():
        p = f"  {palabra} "
        salida |= {p[i:i + 3] for i in range(len(p) - 2)}
    return salida


def similitud(consulta, documento):
    """Promedio de similitud de frase y de palabra (0 a 1), sobre textos ya normalizados."""
    tq, td = _trigramas(consulta), _trigramas(documento)
    if not tq or not td:
        return 0.0
    comunes = len(tq & td)
    frase = comunes / len(tq | td)
    # parecido de palabra: la mejor ventana de palabras seguidas del documento
    palabras = documento.split()
    n = max(1, len(consulta.split()))
    mejor = 0.0
    for largo in range(max(1, n - 1), n + 2):
        for i in range(0, max(1, len(palabras) - largo + 1)):
            tv = _trigramas(" ".join(palabras[i:i + largo]))
            if tv:
                mejor = max(mejor, len(tq & tv) / len(tq | tv))
    return round((frase + max(mejor, frase)) / 2, 3)


def texto_falla(sintoma, descripcion, causa):
    return normalizar(" ".join(str(x) for x in (sintoma, descripcion, causa) if x))


# ------------------------------------------------------------------
# Relación con el equipo elegido (árbol)
# ------------------------------------------------------------------
def _padres(maquinas):
    return {m["id"]: m.get("parent_id") for m in maquinas}


def _raiz(padres, i):
    vistos = set()
    while i is not None and padres.get(i) is not None and i not in vistos:
        vistos.add(i)
        i = padres[i]
    return i


def relacion(activo_elegido, activo_antecedente, maquinas):
    if activo_elegido is None:
        return "Sin equipo elegido"
    if activo_antecedente == activo_elegido:
        return "Mismo equipo"
    padres = _padres(maquinas)
    padre = padres.get(activo_elegido)
    padre_ant = padres.get(activo_antecedente)
    if activo_antecedente == padre or padre_ant == activo_elegido or (padre is not None and padre_ant == padre):
        return "Mismo conjunto"
    if activo_antecedente is not None and _raiz(padres, activo_antecedente) == _raiz(padres, activo_elegido):
        return "Misma máquina"
    return "Otra máquina"


def _fecha(valor):
    if valor in (None, ""):
        return None
    if isinstance(valor, datetime):
        return valor.date()
    if isinstance(valor, date):
        return valor
    try:
        return date.fromisoformat(str(valor)[:10])
    except ValueError:
        return None


def antecedentes_base(ots, fallas, modos=None):
    """OTs correctivas cerradas y fallas del RCA, con los campos que usa la búsqueda y el historial."""
    nombre_modo = {m["id"]: m.get("nombre") for m in (modos or [])}
    salida = []
    for o in ots or []:
        if o.get("estado") != "Completada" or not es_correctiva(o):
            continue
        salida.append({
            "origen": "ot", "ot_id": o.get("id"), "falla_id": None, "codigo": o.get("codigo"),
            "fecha": _fecha(o.get("fecha_fin") or o.get("fecha_inicio") or o.get("created_at")),
            "activo_id": o.get("maquina_id"),
            "sintoma": (o.get("sintoma") or "").strip() or o.get("descripcion"), "descripcion": o.get("descripcion"),
            "causa": o.get("causa"), "solucion": o.get("trabajo_realizado"),
            "modo_falla": nombre_modo.get(o.get("modo_falla_id")), "modo_falla_id": o.get("modo_falla_id"),
            "especialidad": o.get("especialidad"), "tecnico_id": o.get("tecnico_id"),
            "horas_paro": o.get("horas_paro"), "doc": texto_falla(o.get("sintoma"), o.get("descripcion"), o.get("causa")),
        })
    for f in fallas or []:
        salida.append({
            "origen": "falla", "ot_id": None, "falla_id": f.get("id"), "codigo": f"Falla #{f.get('id')}",
            "fecha": _fecha(f.get("fecha_deteccion") or f.get("created_at")), "activo_id": f.get("maquina_id"),
            "sintoma": (f.get("sintomas") or "").strip() or f.get("descripcion"), "descripcion": f.get("descripcion"),
            "causa": f.get("causa_raiz"), "solucion": f.get("accion"), "modo_falla": None, "modo_falla_id": None,
            "especialidad": None, "tecnico_id": None, "horas_paro": None,
            "doc": texto_falla(f.get("sintomas"), f.get("descripcion"), f.get("causa_raiz")),
        })
    return salida


def buscar_local(texto, activo_id, ots, fallas, maquinas, modos=None, limite=5, excluir_ot_id=None,
                 umbral=UMBRAL_INICIAL):
    """La misma búsqueda que rpc_buscar_fallas_similares, en Python (respaldo y pruebas)."""
    q = normalizar(texto)
    if len(q) < MINIMO_TEXTO:
        return []
    from database.arbol import Arbol
    arbol = Arbol(maquinas)
    salida = []
    for a in antecedentes_base(ots, fallas, modos):
        if excluir_ot_id is not None and a["ot_id"] == excluir_ot_id:
            continue
        sim = similitud(q, a["doc"])
        if sim < umbral:
            continue
        rel = relacion(activo_id, a["activo_id"], maquinas)
        if rel == "Otra máquina" and sim < max(UMBRAL_OTRA_MAQUINA, umbral + 0.2):
            continue
        fila = {k: v for k, v in a.items() if k != "doc"}
        fila.update(similitud=sim, relacion=rel, puntaje=round(sim + BONUS.get(rel, 0), 3),
                    ruta=arbol.ruta(a["activo_id"]) if a["activo_id"] in arbol.nodos else None)
        salida.append(fila)
    salida.sort(key=lambda r: (-r["puntaje"], -(r["fecha"] or date.min).toordinal()))
    return salida[:max(1, int(limite or 5))]


# ------------------------------------------------------------------
# Acceso a datos
# ------------------------------------------------------------------
@st.cache_data(ttl=120, show_spinner=False)
def _rpc_buscar(texto, activo_id, limite, excluir_ot_id):
    from database.conection import supabase
    return supabase.rpc("rpc_buscar_fallas_similares", {
        "p_texto": texto, "p_activo_id": activo_id, "p_limite": limite, "p_excluir_ot_id": excluir_ot_id,
    }).execute().data or []


def buscar(texto, activo_id=None, limite=5, excluir_ot_id=None):
    """Antecedentes parecidos. Lista de dicts (origen, ot_id, falla_id, codigo, fecha, ruta, sintoma, causa,
    solucion, modo_falla, especialidad, similitud, relacion, puntaje). Nunca corta la pantalla."""
    if len(normalizar(texto)) < MINIMO_TEXTO:
        return []
    try:
        filas = [dict(f) for f in _rpc_buscar(texto.strip(), activo_id, int(limite), excluir_ot_id)]
        for f in filas:
            f["fecha"] = _fecha(f.get("fecha"))
        return filas
    except Exception:
        # la base todavía no tiene la migración 12: se busca con lo que ya está en memoria
        try:
            from database.conection import get_fallas
            fallas = st.session_state.get("fallas")
            if fallas is None:
                fallas = get_fallas()
            return buscar_local(texto, activo_id, st.session_state.get("ots", []), fallas,
                                st.session_state.get("maquinas", []), modos(), limite, excluir_ot_id)
        except Exception:
            return []


def modos(solo_activos=False):
    """Catálogo de modos de falla (cacheado en la sesión)."""
    lista = st.session_state.get("modos_falla")
    if lista is None:
        from database.conection import supabase
        try:
            lista = supabase.table("modos_falla").select("*").order("orden").order("nombre").execute().data or []
        except Exception:
            lista = []
        st.session_state["modos_falla"] = lista
    return [m for m in lista if m.get("activo") is not False] if solo_activos else list(lista)


def refrescar_modos():
    st.session_state.pop("modos_falla", None)
    return modos()


def guardar_modo(nombre, orden=None, modo_id=None, activo=True):
    from database.conection import supabase
    nombre = (nombre or "").strip()
    if not nombre:
        raise ValueError("Escribí el nombre del modo de falla.")
    existentes = {normalizar(m.get("nombre")): m for m in modos()}
    previo = existentes.get(normalizar(nombre))
    if previo and previo.get("id") != modo_id:
        raise ValueError(f"Ya existe «{previo.get('nombre')}».")
    datos = {"nombre": nombre, "activo": bool(activo)}
    if orden is not None:
        datos["orden"] = int(orden)
    if modo_id:
        supabase.table("modos_falla").update(datos).eq("id", modo_id).execute()
    else:
        supabase.table("modos_falla").insert(datos).execute()
    return refrescar_modos()


# ------------------------------------------------------------------
# Historial
# ------------------------------------------------------------------
def historial(ots, fallas, maquinas, modos_lista=None, tecnicos=None):
    """Filas del historial de fallas (más nuevas primero)."""
    from database.arbol import Arbol
    arbol = Arbol(maquinas)
    especialidad_tec = {t["id"]: t.get("especialidad") for t in (tecnicos or [])}
    nombre_tec = {t["id"]: t.get("nombre") for t in (tecnicos or [])}
    filas = []
    for a in antecedentes_base(ots, fallas, modos_lista):
        a = {k: v for k, v in a.items() if k != "doc"}
        nodo = a["activo_id"]
        conocido = nodo in arbol.nodos
        raiz = arbol.raiz(nodo) if conocido else None
        a.update(ruta=arbol.ruta(nodo) if conocido else None, raiz_id=raiz,
                 maquina=arbol.nombre(raiz) if raiz is not None else None,
                 especialidad=a.get("especialidad") or especialidad_tec.get(a.get("tecnico_id")),
                 tecnico=nombre_tec.get(a.get("tecnico_id")))
        filas.append(a)
    filas.sort(key=lambda r: (r["fecha"] or date.min, r["codigo"] or ""), reverse=True)
    return filas


def filtrar(filas, activos=None, desde=None, hasta=None, modos_ids=None, especialidades=None, origenes=None):
    """activos: conjunto de ids (máquina o subárbol). Filtros vacíos = sin filtro."""
    salida = []
    for f in filas:
        if activos and f.get("activo_id") not in activos:
            continue
        if desde and (f.get("fecha") is None or f["fecha"] < desde):
            continue
        if hasta and (f.get("fecha") is None or f["fecha"] > hasta):
            continue
        if modos_ids and f.get("modo_falla_id") not in modos_ids:
            continue
        if especialidades and f.get("especialidad") not in especialidades:
            continue
        if origenes and f.get("origen") not in origenes:
            continue
        salida.append(f)
    return salida


SPEC_HISTORIAL = [
    ("origen", "ot = orden de trabajo correctiva cerrada; falla = registro del módulo Fallas y RCA", "texto"),
    ("ot_id", "Identificador de la OT (si es una OT)", "entero"),
    ("falla_id", "Identificador de la falla del módulo RCA (si es una falla)", "entero"),
    ("codigo", "Código de la OT o «Falla #n»", "texto"),
    ("fecha", "Fecha de cierre de la OT o de detección de la falla", "fecha"),
    ("activo_id", "Identificador del nodo del árbol (equipo afectado)", "entero"),
    ("maquina", "Máquina raíz del árbol", "texto"),
    ("ruta", "Ruta completa del equipo en el árbol", "texto"),
    ("sintoma", "Qué se observó", "texto"),
    ("causa", "Por qué pasó", "texto"),
    ("solucion", "Qué se hizo", "texto"),
    ("modo_falla", "Modo de falla (catálogo)", "texto"),
    ("especialidad", "Especialidad (de la OT o del técnico)", "texto"),
    ("tecnico", "Técnico asignado", "texto"),
    ("horas_paro", "Horas de máquina parada", "decimal"),
]


def excel_historial(filas, usuario_nombre=None, desde=None, hasta=None, filtros_texto=None):
    from database import excel_marca as X
    datos = [{c: (float(f[c]) if c == "horas_paro" and f.get(c) not in (None, "") else f.get(c))
              for c, _, _ in SPEC_HISTORIAL} for f in filas]
    rango = f"{desde:%d/%m/%Y} al {hasta:%d/%m/%Y}" if desde and hasta else "Todo el historial"
    notas = [f"Filtros: {filtros_texto}"] if filtros_texto else []
    return X.libro("Historial de fallas", usuario_nombre or "", rango,
                   [("Historial de fallas", "HistorialFallas", "Una fila por falla: OT correctiva cerrada o falla del RCA.")],
                   {"HistorialFallas": SPEC_HISTORIAL}, {"HistorialFallas": datos}, notas=notas)
