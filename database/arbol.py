"""
Árbol de activos: la misma regla de códigos que la base (sql/08_arbol_activos.sql), en Python.

  001        Máquina        (3 dígitos)
  001A       Conjunto       (+ letra mayúscula)
  001A01     Subconjunto    (+ 2 dígitos)
  001A01a    Componente     (+ letra minúscula)
  001A01a01  Componente     (+ 2 dígitos / letra, alternando)

La base genera los códigos de verdad. Acá se usan para armar la vista del árbol, el buscador por
código o ruta, y la vista previa de la carga masiva por Excel (qué código va a recibir cada fila).
Si el SQL del árbol todavía no se aplicó, todo funciona igual: cada máquina es una raíz.

No depende de Streamlit ni de la base: se puede probar solo.
"""
import io
import unicodedata

TIPOS_NODO = ["Maquina", "Conjunto", "Subconjunto", "Componente"]
NOMBRE_TIPO = {"Maquina": "Máquina", "Conjunto": "Conjunto", "Subconjunto": "Subconjunto", "Componente": "Componente"}
TIPOS_TAREA = ["Inspección/Verificación", "Lubricación", "Limpieza", "Ajuste", "Cambio", "Medición"]
ESPECIALIDADES = ["Mecánica", "Eléctrica", "Instrumentación"]
PROFUNDIDAD_MAXIMA = 6
SEPARADOR = " › "

# Carga inicial de sql/08 (la tabla codigos_respuesta es la que manda; esto es por si todavía no existe)
CODIGOS_RESPUESTA = [(2, "Se cambió"), (9, "Se rebobinó"), (10, "Se rectificó"), (-12, "Fuera de servicio"),
                     (-14, "Temperatura alta"), (23, "Funciona OK"), (-26, "Rayado"), (45, "Se realizó"),
                     (-48, "Descalibrado"), (-55, "Sucio"), (-61, "No funciona"), (-64, "No realizado")]


# ------------------------------------------------------------------
# Regla de códigos
# ------------------------------------------------------------------
def segmento(nivel, n):
    if nivel == 1:
        return f"{n:03d}"
    if nivel % 2 == 1:
        return f"{n:02d}"
    return chr(64 + n) if nivel == 2 else chr(96 + n)


def max_hijos(nivel):
    return 999 if nivel == 1 else (99 if nivel % 2 == 1 else 26)


def tipo_por_nivel(nivel):
    return {1: "Maquina", 2: "Conjunto", 3: "Subconjunto"}.get(nivel, "Componente")


def segmento_valido(nivel, seg):
    return any(segmento(nivel, n) == seg for n in range(1, max_hijos(nivel) + 1))


def codigo_valido(codigo, prefijo, nivel):
    """¿«codigo» es un hijo válido de nivel «nivel» del nodo con código «prefijo»?"""
    codigo, prefijo = str(codigo or ""), str(prefijo or "")
    return codigo.startswith(prefijo) and segmento_valido(nivel, codigo[len(prefijo):])


def siguiente_codigo(prefijo, nivel, usados):
    """El primer código libre debajo de «prefijo» (o None si no quedan)."""
    for n in range(1, max_hijos(nivel) + 1):
        c = f"{prefijo or ''}{segmento(nivel, n)}"
        if c not in usados:
            return c
    return None


def normalizar(texto):
    """Minúsculas y sin tildes: 'Reductor Ñandú' y 'reductor nandu' se encuentran."""
    base = unicodedata.normalize("NFKD", str(texto or "")).encode("ascii", "ignore").decode("ascii")
    return " ".join(base.casefold().split())


# ------------------------------------------------------------------
# El árbol armado desde la lista de máquinas (st.session_state["maquinas"])
# ------------------------------------------------------------------
class Arbol:
    def __init__(self, maquinas):
        self.nodos = {m["id"]: m for m in maquinas or []}
        self.hijos = {}
        for m in self.nodos.values():
            padre = m.get("parent_id") if m.get("parent_id") in self.nodos else None
            self.hijos.setdefault(padre, []).append(m["id"])
        for lista in self.hijos.values():
            lista.sort(key=lambda i: (self.nodos[i].get("orden") or 0, self.codigo(i), str(self.nodos[i].get("nombre") or "").casefold()))

    # datos de un nodo
    def codigo(self, i):
        m = self.nodos.get(i) or {}
        return str(m.get("codigo_jerarquico") or m.get("codigo") or "")

    def nombre(self, i):
        return str((self.nodos.get(i) or {}).get("nombre") or "")

    def padre(self, i):
        p = (self.nodos.get(i) or {}).get("parent_id")
        return p if p in self.nodos else None

    def activo(self, i):
        return (self.nodos.get(i) or {}).get("activo") is not False

    def nivel(self, i):
        n, p = 1, self.padre(i)
        while p is not None and n <= 20:
            n, p = n + 1, self.padre(p)
        return n

    def tipo(self, i):
        m = self.nodos.get(i) or {}
        return m.get("tipo_nodo") or tipo_por_nivel(self.nivel(i))

    def ancestros(self, i):
        """Del nodo raíz al padre (sin el nodo)."""
        cadena, p = [], self.padre(i)
        while p is not None and len(cadena) < 20:
            cadena.append(p)
            p = self.padre(p)
        return list(reversed(cadena))

    def raiz(self, i):
        a = self.ancestros(i)
        return a[0] if a else i

    def ruta(self, i):
        return SEPARADOR.join(self.nombre(x) for x in self.ancestros(i) + [i])

    def etiqueta(self, i):
        """Para los buscadores: «001A01 · COEX R9 › Extrusoras › Reductor»."""
        c = self.codigo(i)
        return f"{c} · {self.ruta(i)}" if c else self.ruta(i)

    # recorridos
    def raices(self, solo_activos=False):
        return [i for i in self.hijos.get(None, []) if not solo_activos or self.activo(i)]

    def hijos_de(self, i, solo_activos=False):
        return [h for h in self.hijos.get(i, []) if not solo_activos or self.activo(h)]

    def descendientes(self, i):
        """Ids del subárbol, incluido el nodo."""
        salida, pila = [], [i]
        while pila:
            x = pila.pop()
            if x in salida:
                continue
            salida.append(x)
            pila.extend(reversed(self.hijos.get(x, [])))
        return salida

    def en_orden(self, desde=None, solo_activos=False):
        """[(id, profundidad)] en el orden del árbol (padre, hijos, nietos...)."""
        salida = []

        def visitar(i, prof):
            if solo_activos and not self.activo(i):
                return
            salida.append((i, prof))
            for h in self.hijos.get(i, []):
                visitar(h, prof + 1)

        for r in ([desde] if desde is not None else self.hijos.get(None, [])):
            visitar(r, 0)
        return salida

    def buscar(self, texto, solo_activos=True):
        """Nodos cuyo código, nombre o ruta contienen todas las palabras (sin tildes ni mayúsculas)."""
        palabras = normalizar(texto).split()
        if not palabras:
            return []
        return [i for i, _ in self.en_orden(solo_activos=solo_activos)
                if all(p in normalizar(f"{self.codigo(i)} {self.ruta(i)} {(self.nodos[i].get('tag') or '')}") for p in palabras)]

    def destinos_posibles(self, i):
        """Dónde se puede mover un nodo: cualquier nodo activo que no sea él ni uno de sus componentes."""
        propios = set(self.descendientes(i))
        return [x for x, _ in self.en_orden(solo_activos=True) if x not in propios]

    def opciones(self, solo_activos=True):
        """Ids en orden de árbol, para un selectbox con buscador (format_func=arbol.etiqueta)."""
        return [i for i, _ in self.en_orden(solo_activos=solo_activos)]


def subarbol_ids(maquinas, maquina_id):
    """Ids de una máquina y todo lo que cuelga de ella (para historiales y filtros)."""
    if maquina_id is None:
        return set()
    return set(Arbol(maquinas).descendientes(maquina_id))


# ------------------------------------------------------------------
# Carga masiva por Excel
# ------------------------------------------------------------------
COLUMNAS_ARBOL = ["codigo_padre", "nombre", "tipo_nodo", "descripcion", "codigo"]
COLUMNAS_TAREAS = ["codigo_nodo", "tipo_tarea", "descripcion", "frecuencia_dias", "duracion_min", "especialidad",
                   "requiere_parada", "punto_lubricacion", "lubricante", "cantidad"]
AYUDA_ARBOL = {
    "codigo_padre": "Código del nodo del que cuelga (vacío = máquina nueva). Puede ser un código de esta misma planilla.",
    "nombre": "Obligatorio.",
    "tipo_nodo": "Maquina, Conjunto, Subconjunto o Componente. Vacío = según el nivel.",
    "descripcion": "Opcional.",
    "codigo": "Opcional. Solo para cargar un árbol completo: tiene que respetar la regla (001, 001A, 001A01, 001A01a...).",
}
AYUDA_TAREAS = {
    "codigo_nodo": "Código del nodo del árbol (ej. 001A01a).",
    "tipo_tarea": " / ".join(TIPOS_TAREA),
    "descripcion": "Qué hay que hacer. Obligatorio.",
    "frecuencia_dias": "Cada cuántos días. Obligatorio.",
    "duracion_min": "Duración estimada en minutos.",
    "especialidad": " / ".join(ESPECIALIDADES),
    "requiere_parada": "Sí / No",
    "punto_lubricacion": "Solo lubricación.",
    "lubricante": "Solo lubricación.",
    "cantidad": "Solo lubricación (ej. 20 g).",
}


def _plantilla(columnas, ayuda, ejemplos, titulo):
    import openpyxl
    from openpyxl.styles import Font, PatternFill
    libro = openpyxl.Workbook()
    hoja = libro.active
    hoja.title = titulo
    hoja.append(columnas)
    for e in ejemplos:
        hoja.append([e.get(c) for c in columnas])
    for celda in hoja[1]:
        celda.font = Font(bold=True, color="FFFFFF")
        celda.fill = PatternFill("solid", fgColor="1F3A5F")
    for i, c in enumerate(columnas, 1):
        hoja.column_dimensions[openpyxl.utils.get_column_letter(i)].width = max(16, len(c) + 4)
    ayuda_h = libro.create_sheet("Ayuda")
    ayuda_h.append(["Columna", "Qué poner"])
    for c in columnas:
        ayuda_h.append([c, ayuda.get(c, "")])
    ayuda_h.column_dimensions["A"].width = 22
    ayuda_h.column_dimensions["B"].width = 90
    b = io.BytesIO()
    libro.save(b)
    return b.getvalue()


def plantilla_arbol():
    return _plantilla(COLUMNAS_ARBOL, AYUDA_ARBOL, [
        {"codigo_padre": "001", "nombre": "Extrusor principal", "tipo_nodo": "Conjunto", "codigo": "001V"},
        {"codigo_padre": "001V", "nombre": "Reductor", "tipo_nodo": "Subconjunto"},
    ], "Arbol")


def plantilla_tareas():
    return _plantilla(COLUMNAS_TAREAS, AYUDA_TAREAS, [
        {"codigo_nodo": "001A01a", "tipo_tarea": "Lubricación", "descripcion": "Engrasar rodamiento lado motor", "frecuencia_dias": 30,
         "duracion_min": 15, "especialidad": "Mecánica", "requiere_parada": "No", "punto_lubricacion": "Alemite superior",
         "lubricante": "Grasa EP2", "cantidad": "20 g"},
    ], "Tareas")


def _clave(texto):
    return normalizar(texto).replace(" ", "_")


def leer_plantilla(contenido):
    """Filas del Excel como dicts con claves normalizadas ('Código padre' -> 'codigo_padre'). Ignora filas vacías."""
    import openpyxl
    try:
        libro = openpyxl.load_workbook(io.BytesIO(contenido), read_only=True, data_only=True)
    except Exception as e:
        raise ValueError(f"No se pudo abrir el archivo como Excel (.xlsx): {type(e).__name__}.")
    hoja = libro.worksheets[0]
    filas = hoja.iter_rows(values_only=True)
    encabezado = [_clave(c) for c in (next(filas, None) or [])]
    salida = []
    for n, r in enumerate(filas, start=2):
        fila = {c: (v.strip() if isinstance(v, str) else v) for c, v in zip(encabezado, r) if c}
        if any(v not in (None, "") for v in fila.values()):
            salida.append({"_fila": n, **fila})
    libro.close()
    return salida


def _texto(v):
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip()


def _entero(v):
    try:
        f = float(str(v).replace(",", "."))
    except (TypeError, ValueError):
        return None
    return int(f) if f.is_integer() else None


def _si_no(v):
    t = normalizar(v)
    if t in ("", "no", "n", "false", "0", "falso"):
        return False
    if t in ("si", "s", "true", "1", "verdadero", "x"):
        return True
    return None


def _tipo_valido(texto, opciones):
    t = normalizar(texto)
    return next((o for o in opciones if normalizar(o) == t or normalizar(o).split("/")[0] == t), None)


def validar_arbol(filas, maquinas, profundidad_maxima=PROFUNDIDAD_MAXIMA):
    """Vista previa de la carga del árbol: a cada fila le asigna el código que va a recibir y sus errores.
    Devuelve [{fila, codigo, codigo_padre, nombre, tipo_nodo, nivel, descripcion, codigo_dado, errores}]."""
    arbol = Arbol(maquinas)
    por_codigo = {arbol.codigo(i): {"codigo": arbol.codigo(i), "nivel": arbol.nivel(i), "activo": arbol.activo(i)}
                  for i in arbol.nodos if arbol.codigo(i)}
    usados = set(por_codigo)
    salida = []
    for f in filas:
        padre_cod, nombre = _texto(f.get("codigo_padre")), _texto(f.get("nombre"))
        dado, tipo_txt = _texto(f.get("codigo")), _texto(f.get("tipo_nodo"))
        errores = []
        padre = por_codigo.get(padre_cod) if padre_cod else None
        if padre_cod and padre is None:
            errores.append(f"No existe el padre «{padre_cod}» (ni en la app ni más arriba en la planilla).")
        elif padre is not None and not padre["activo"]:
            errores.append(f"El padre «{padre_cod}» está dado de baja.")
        if not nombre:
            errores.append("Falta el nombre.")
        nivel = (padre["nivel"] + 1) if padre else 1
        if nivel > profundidad_maxima:
            errores.append(f"Pasa la profundidad máxima ({profundidad_maxima} niveles).")
        tipo = tipo_por_nivel(nivel)
        if tipo_txt:
            tipo = _tipo_valido(tipo_txt, TIPOS_NODO) or tipo
            if not _tipo_valido(tipo_txt, TIPOS_NODO):
                errores.append(f"Tipo «{tipo_txt}» no válido (Maquina, Conjunto, Subconjunto o Componente).")
        codigo = None
        if dado:
            if dado in usados:
                errores.append(f"El código {dado} ya existe.")
            elif not codigo_valido(dado, padre["codigo"] if padre else "", nivel) and not (padre_cod and padre is None):
                errores.append(f"El código {dado} no respeta la regla para un nivel {nivel} debajo de «{padre_cod or 'la raíz'}».")
            codigo = dado
        elif not errores:
            codigo = siguiente_codigo(padre["codigo"] if padre else "", nivel, usados)
            if codigo is None:
                errores.append("No quedan códigos libres debajo de ese padre.")
        if codigo and not errores:
            usados.add(codigo)
            por_codigo[codigo] = {"codigo": codigo, "nivel": nivel, "activo": True}
        salida.append({"fila": f.get("_fila"), "codigo": codigo if not errores else None, "codigo_padre": padre_cod or None,
                       "nombre": nombre, "tipo_nodo": tipo, "nivel": nivel, "descripcion": _texto(f.get("descripcion")) or None,
                       "codigo_dado": bool(dado), "errores": errores})
    # códigos repetidos dentro de la misma planilla
    vistos = {}
    for s in salida:
        if s["codigo"] and s["codigo_dado"]:
            if s["codigo"] in vistos:
                s["errores"].append(f"El código {s['codigo']} está repetido en la planilla (fila {vistos[s['codigo']]}).")
                s["codigo"] = None
            else:
                vistos[s["codigo"]] = s["fila"]
    return salida


def validar_tareas(filas, maquinas):
    """Vista previa de la carga de tareas. Devuelve [{fila, activo_id, ruta, ...campos, errores}]."""
    arbol = Arbol(maquinas)
    por_codigo = {arbol.codigo(i): i for i in arbol.nodos if arbol.codigo(i)}
    salida = []
    for f in filas:
        errores = []
        cod = _texto(f.get("codigo_nodo"))
        nodo = por_codigo.get(cod)
        if not cod:
            errores.append("Falta el código del nodo.")
        elif nodo is None:
            errores.append(f"No existe el nodo «{cod}».")
        elif not arbol.activo(nodo):
            errores.append(f"El nodo «{cod}» está dado de baja.")
        tipo_txt = _texto(f.get("tipo_tarea"))
        tipo = _tipo_valido(tipo_txt, TIPOS_TAREA) if tipo_txt else None
        if tipo_txt and tipo is None:
            errores.append(f"Tipo de tarea «{tipo_txt}» no válido.")
        descripcion = _texto(f.get("descripcion"))
        if not descripcion:
            errores.append("Falta la descripción.")
        frecuencia = _entero(f.get("frecuencia_dias"))
        if not frecuencia or frecuencia <= 0:
            errores.append("La frecuencia (días) tiene que ser un número entero mayor a 0.")
        duracion = _entero(f.get("duracion_min")) if _texto(f.get("duracion_min")) else None
        if _texto(f.get("duracion_min")) and (duracion is None or duracion < 0):
            errores.append("La duración tiene que ser un número entero de minutos.")
        esp_txt = _texto(f.get("especialidad"))
        especialidad = _tipo_valido(esp_txt, ESPECIALIDADES) if esp_txt else None
        if esp_txt and especialidad is None:
            errores.append(f"Especialidad «{esp_txt}» no válida.")
        parada = _si_no(f.get("requiere_parada"))
        if parada is None:
            errores.append("«requiere_parada» tiene que ser Sí o No.")
        salida.append({
            "fila": f.get("_fila"), "codigo_nodo": cod, "activo_id": nodo, "raiz_id": arbol.raiz(nodo) if nodo is not None else None,
            "ruta": arbol.ruta(nodo) if nodo is not None else "", "tipo_tarea": tipo, "actividad": descripcion,
            "frecuencia_dias": frecuencia, "duracion_min": duracion, "especialidad": especialidad, "requiere_parada": bool(parada),
            "punto_lubricacion": _texto(f.get("punto_lubricacion")) or None, "lubricante": _texto(f.get("lubricante")) or None,
            "cantidad_lubricante": _texto(f.get("cantidad")) or None, "errores": errores})
    return salida


def nombre_plan(frecuencia):
    return f"Preventivo cada {frecuencia} días"


def agrupar_tareas(tareas, planes):
    """Las tareas válidas, agrupadas en planes por (máquina raíz, frecuencia). Si ya existe un plan con ese nombre
    para esa máquina, se le suman. Devuelve [{maquina_id, frecuencia_dias, plan_id|None, nombre_plan, tareas}]."""
    existentes = {(p.get("maquina_id"), p.get("nombre_plan")): p.get("id") for p in planes or []}
    grupos = {}
    for t in tareas:
        if t["errores"]:
            continue
        clave = (t["raiz_id"], t["frecuencia_dias"])
        g = grupos.setdefault(clave, {"maquina_id": t["raiz_id"], "frecuencia_dias": t["frecuencia_dias"],
                                      "nombre_plan": nombre_plan(t["frecuencia_dias"]), "tareas": []})
        g["plan_id"] = existentes.get((t["raiz_id"], g["nombre_plan"]))
        g["tareas"].append(t)
    return list(grupos.values())


CAMPOS_ACTIVIDAD = ["activo_id", "tipo_tarea", "frecuencia_dias", "duracion_min", "especialidad", "requiere_parada",
                    "punto_lubricacion", "lubricante", "cantidad_lubricante"]


def fila_actividad(tarea, plan_id):
    """Lo que se inserta en plan_actividades."""
    return {"plan_id": plan_id, "actividad": tarea["actividad"], **{c: tarea.get(c) for c in CAMPOS_ACTIVIDAD}}


# ------------------------------------------------------------------
# Pasos de la OT preventiva
# ------------------------------------------------------------------
def es_negativo(codigo):
    try:
        return int(codigo) < 0
    except (TypeError, ValueError):
        return False


def texto_codigo(codigo, descripcion):
    return f"{'+' if int(codigo) > 0 else '−'}{abs(int(codigo))} · {descripcion}"
