"""
Estructura del análisis de causa raíz (RCA) de una falla.

El análisis combina los dos métodos en un solo flujo:
  1. Ishikawa (6M): posibles causas por categoría.
  2. Causa más probable: la categoría y la causa que se elige del Ishikawa.
  3. 5 porqués: se parte de esa causa hasta llegar a la causa raíz.
Además guarda el impacto (horas de parada), las revisiones hechas en planta,
el plan de acción con responsables y los participantes del análisis.

Todo vive en la columna jsonb `rca` de la tabla `fallas` (no hace falta
crear columnas nuevas). Las columnas `causa_raiz` y `accion` se siguen
llenando para que el resto de la app (reportes, historial, IA) las use.

Las fallas analizadas con el formato viejo (solo 5 porqués o solo
Ishikawa) se convierten al vuelo con `normalizar_rca`.
"""
from datetime import date, datetime

CATEGORIAS = (
    ("metodo", "Método"),
    ("maquina", "Máquina"),
    ("manoObra", "Mano de obra"),
    ("material", "Material"),
    ("medicion", "Medición"),
    ("medioAmbiente", "Medio ambiente"),
)
NOMBRE_CATEGORIA = dict(CATEGORIAS)
ESTADOS_ACCION = ("Pendiente", "En curso", "Hecha")
RESULTADOS_REVISION = ("Pendiente", "Confirmada", "Descartada")
AREAS_IMPACTO = (("produccion", "Producción"), ("calidad", "Calidad"), ("seguridad", "Seguridad"))
SIN_COSTO_HORA = "No se cargó el costo todavía (falta el costo por hora de parada de la máquina)."
SIN_HORAS = "No se cargó el costo todavía (faltan las horas de parada)."


def _texto(valor):
    return str(valor).strip() if valor not in (None, "") else ""


def _numero(valor):
    try:
        n = float(valor)
    except (TypeError, ValueError):
        return 0.0
    return n if n == n else 0.0  # descarta NaN


def fecha_iso(valor):
    """date/datetime/str -> 'YYYY-MM-DD' (o '' si no hay fecha válida)."""
    if valor in (None, ""):
        return ""
    if isinstance(valor, datetime):
        return valor.date().isoformat()
    if isinstance(valor, date):
        return valor.isoformat()
    texto = str(valor)[:10]
    try:
        return date.fromisoformat(texto).isoformat()
    except ValueError:
        return ""


def _lista_de_dicts(valor, campos, obligatorio):
    filas = []
    for fila in valor or []:
        if not isinstance(fila, dict):
            fila = {obligatorio: fila}
        limpia = {c: _texto(fila.get(c)) for c in campos}
        if limpia[obligatorio]:
            filas.append(limpia)
    return filas


def normalizar_rca(falla: dict) -> dict:
    """Devuelve el análisis de la falla siempre con la estructura nueva."""
    crudo = falla.get("rca") if isinstance(falla.get("rca"), dict) else {}

    if isinstance(crudo.get("ishikawa"), dict):
        ishikawa = {c: _texto(crudo["ishikawa"].get(c)) for c, _ in CATEGORIAS}
    else:  # formato viejo de Ishikawa: las 6M sueltas en la raíz
        ishikawa = {c: _texto(crudo.get(c)) for c, _ in CATEGORIAS}

    if isinstance(crudo.get("porques"), list):
        porques = [_texto(p) for p in crudo["porques"]]
    else:  # formato viejo de 5 porqués
        porques = [_texto(crudo.get(f"porque{i}")) for i in range(1, 6)]
    porques = (porques + [""] * 5)[:5]

    impacto_crudo = crudo.get("impacto") if isinstance(crudo.get("impacto"), dict) else {}
    impacto = {
        "horas_parada": _numero(impacto_crudo.get("horas_parada")),
        "costo_hora": _numero(impacto_crudo.get("costo_hora")),
        "detalle": _texto(impacto_crudo.get("detalle")),
    }
    for clave, _ in AREAS_IMPACTO:
        impacto[clave] = bool(impacto_crudo.get(clave))

    acciones = _lista_de_dicts(crudo.get("acciones"), ("accion", "responsable", "fecha", "estado"), "accion")
    if not acciones and _texto(falla.get("accion")):
        acciones = [{"accion": _texto(falla.get("accion")), "responsable": "", "fecha": "", "estado": "Pendiente"}]
    for a in acciones:
        a["fecha"] = fecha_iso(a["fecha"])
        if a["estado"] not in ESTADOS_ACCION:
            a["estado"] = "Pendiente"

    revisiones = _lista_de_dicts(crudo.get("revisiones"), ("revision", "resultado", "observacion"), "revision")
    for r in revisiones:
        if r["resultado"] not in RESULTADOS_REVISION:
            r["resultado"] = "Pendiente"

    cat = _texto(crudo.get("causa_probable_cat"))
    return {
        "version": 2,
        "ishikawa": ishikawa,
        "causa_probable_cat": cat if cat in NOMBRE_CATEGORIA else "",
        "causa_probable": _texto(crudo.get("causa_probable")),
        "porques": porques,
        "impacto": impacto,
        "acciones": acciones,
        "revisiones": revisiones,
        "participantes": _lista_de_dicts(crudo.get("participantes"), ("nombre", "cargo"), "nombre"),
        # Descripción: lo que se reportó originalmente (si después se corrigió) y si ya se pasó a lenguaje técnico
        "descripcion_original": _texto(crudo.get("descripcion_original")),
        "descripcion_revisada": bool(crudo.get("descripcion_revisada")),
    }


def costo_parada(rca: dict, maquina: dict):
    """
    Costo estimado de la parada. Devuelve (monto, mensaje):
      - (monto, None) si se puede calcular;
      - (None, "No se cargó el costo todavía (...)") si falta algún dato.
    Usa el costo por hora guardado en el análisis (el de cuando se analizó)
    y, si no hay, el que tiene cargado hoy la máquina.
    """
    impacto = rca.get("impacto") or {}
    costo_hora = _numero(impacto.get("costo_hora")) or _numero((maquina or {}).get("costo_hora_parada"))
    horas = _numero(impacto.get("horas_parada"))
    if not costo_hora:
        return None, SIN_COSTO_HORA
    if not horas:
        return None, SIN_HORAS
    return horas * costo_hora, None


def acciones_como_texto(acciones) -> str:
    """Resumen del plan de acción para la columna `accion` (la leen otras pantallas)."""
    lineas = []
    for a in acciones:
        extra = ", ".join(x for x in (a.get("responsable"), a.get("fecha")) if x)
        lineas.append(f"- {a['accion']}" + (f" ({extra})" if extra else ""))
    return "\n".join(lineas)


def a_date(valor):
    """'YYYY-MM-DD' -> date (o None). Para las columnas de fecha de st.data_editor."""
    iso = fecha_iso(valor)
    return date.fromisoformat(iso) if iso else None
