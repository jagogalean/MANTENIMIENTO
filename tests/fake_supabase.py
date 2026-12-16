"""
Supabase en memoria para probar las pantallas sin tocar la base real.

Implementa lo que usa la app: table().select/insert/update/upsert/delete con
eq/neq/like/in_/gte/lte/gt/lt/is_/order/limit/range, rpc() y storage.
"""
import itertools
import re
from collections import defaultdict
from datetime import datetime, timezone


class Resp:
    def __init__(self, data, count=None):
        self.data = data
        self.count = count


class Query:
    def __init__(self, db, tabla):
        self.db, self.tabla = db, tabla
        self.op, self.payload, self.filtros, self.orden = "select", None, [], []
        self._limit, self._range, self._count, self._on_conflict = None, None, None, None

    # operaciones
    def select(self, *_, count=None):
        self._count = count
        return self

    def insert(self, data):
        self.op, self.payload = "insert", data
        return self

    def update(self, patch):
        self.op, self.payload = "update", patch
        return self

    def upsert(self, data, on_conflict=None):
        self.op, self.payload, self._on_conflict = "upsert", data, on_conflict
        return self

    def delete(self):
        self.op = "delete"
        return self

    # filtros
    def _f(self, fn):
        self.filtros.append(fn)
        return self

    def eq(self, c, v):
        return self._f(lambda r: r.get(c) == v or str(r.get(c)) == str(v))

    def neq(self, c, v):
        return self._f(lambda r: r.get(c) != v)

    def like(self, c, patron):
        rx = re.compile("^" + re.escape(patron).replace("%", ".*") + "$")
        return self._f(lambda r: bool(rx.match(str(r.get(c) or ""))))

    def in_(self, c, vals):
        vals = list(vals)
        return self._f(lambda r: r.get(c) in vals)

    def gte(self, c, v):
        return self._f(lambda r: r.get(c) is not None and str(r.get(c)) >= str(v))

    def lte(self, c, v):
        return self._f(lambda r: r.get(c) is not None and str(r.get(c)) <= str(v))

    def gt(self, c, v):
        return self._f(lambda r: r.get(c) is not None and str(r.get(c)) > str(v))

    def lt(self, c, v):
        return self._f(lambda r: r.get(c) is not None and str(r.get(c)) < str(v))

    def is_(self, c, v):
        return self._f(lambda r: r.get(c) is None if v in (None, "null") else r.get(c) == v)

    def order(self, c, desc=False):
        self.orden.append((c, desc))
        return self

    def limit(self, n):
        self._limit = n
        return self

    def range(self, a, b):
        self._range = (a, b)
        return self

    def _filas(self):
        return [r for r in self.db.tablas[self.tabla] if all(f(r) for f in self.filtros)]

    def execute(self):
        db = self.db
        if self.op == "insert" or (self.op == "upsert" and not self._on_conflict and not any(
                "id" in x for x in (self.payload if isinstance(self.payload, list) else [self.payload]))):
            filas = self.payload if isinstance(self.payload, list) else [self.payload]
            nuevas = [db.nueva_fila(self.tabla, f) for f in filas]
            return Resp([dict(n) for n in nuevas])
        if self.op == "upsert":
            filas = self.payload if isinstance(self.payload, list) else [self.payload]
            claves = (self._on_conflict or "id").split(",")
            salida = []
            for f in filas:
                existe = next((r for r in db.tablas[self.tabla] if all(r.get(k) == f.get(k) for k in claves)), None)
                if existe:
                    existe.update(f)
                    salida.append(dict(existe))
                else:
                    salida.append(dict(db.nueva_fila(self.tabla, f)))
            return Resp(salida)
        filas = self._filas()
        if self.op == "update":
            for r in filas:
                r.update(self.payload)
            return Resp([dict(r) for r in filas])
        if self.op == "delete":
            db.tablas[self.tabla] = [r for r in db.tablas[self.tabla] if r not in filas]
            return Resp([dict(r) for r in filas])
        for c, desc in reversed(self.orden):
            filas = sorted(filas, key=lambda r: (r.get(c) is None, str(r.get(c)) if not isinstance(r.get(c), (int, float))
                                                 else r.get(c)), reverse=desc)
        total = len(filas)
        if self._range:
            filas = filas[self._range[0]: self._range[1] + 1]
        if self._limit is not None:
            filas = filas[: self._limit]
        return Resp([dict(r) for r in filas], total if self._count else None)


class Bucket:
    def __init__(self, db, nombre):
        self.db, self.nombre = db, nombre

    def upload(self, ruta, contenido, opciones=None):
        self.db.archivos[(self.nombre, ruta)] = contenido
        return {"path": ruta}

    def download(self, ruta):
        return self.db.archivos[(self.nombre, ruta)]

    def create_signed_url(self, ruta, segundos):
        return {"signedURL": f"https://fake.storage/{self.nombre}/{ruta}"}

    def get_public_url(self, ruta):
        return f"https://fake.storage/{self.nombre}/{ruta}"

    def remove(self, rutas):
        for r in rutas:
            self.db.archivos.pop((self.nombre, r), None)


class Storage:
    def __init__(self, db):
        self.db = db

    def from_(self, nombre):
        return Bucket(self.db, nombre)


class RPC:
    def __init__(self, db, nombre, params):
        self.db, self.nombre, self.params = db, nombre, params

    def execute(self):
        return Resp(self.db.rpcs[self.nombre](self.db, **(self.params or {})))


def _siguiente_codigo_ot(db):
    db.contador_ot += 1
    return f"OT-{datetime.now().year}-{db.contador_ot:04d}"


def _consumir_repuesto(db, p_ot_id, p_repuesto_id, p_cantidad):
    rep = next(r for r in db.tablas["repuestos"] if r["id"] == p_repuesto_id)
    if (rep.get("stock_actual") or 0) < p_cantidad:
        raise Exception("STOCK_INSUFICIENTE")
    rep["stock_actual"] -= p_cantidad
    db.nueva_fila("ot_repuestos", {"ot_id": p_ot_id, "repuesto_id": p_repuesto_id, "cantidad_usada": p_cantidad})
    return None


# --- Funciones de la carga de planillas (sql/06 y sql/07), como las llama la app con la clave secreta ---
def _pendientes(db):
    return [{"ruta": ruta, "planilla": ruta.split("/")[0], "creado_en": None,
             "cargado_por": db.duenos.get((b, ruta), "Desconocido")}
            for (b, ruta) in sorted(db.archivos) if b == "planillas-entrantes"]


def _ultima_carga(db, p_planilla):
    filas = [c for c in db.tablas["cargas_automaticas"] if c["planilla"] == p_planilla and c.get("automatica", True)]
    return dict(filas[-1]) if filas else None


def _turnos_existentes(db, p_desde, p_hasta):
    return [dict(t) for t in db.tablas["prod_turnos"] if p_desde <= str(t["fecha"]) <= p_hasta]


def _guardar_turno(db, p):
    datos = {k: v for k, v in p.items() if k not in ("setups", "paradas", "rechazos")}
    if p.get("id"):
        fila = next(t for t in db.tablas["prod_turnos"] if t["id"] == p["id"])
        fila.update(datos)
        return fila["id"]
    datos.pop("id", None)
    return db.nueva_fila("prod_turnos", datos)["id"]


def _publicar(db, p):
    return db.nueva_fila("produccion_planillas", dict(p))["id"]


def _registrar(db, p_planilla, p_archivo, p_hash, p_resultado, p_equipo=None, p_automatica=True, p_cargado_por=None):
    return db.nueva_fila("cargas_automaticas", {"planilla": p_planilla, "archivo": p_archivo, "hash": p_hash,
                                                "resultado": p_resultado, "equipo": p_equipo, "automatica": p_automatica,
                                                "cargado_por": p_cargado_por or "App"})["id"]


def _arbol_nivel(db, i):
    n, m = 1, _arbol_nodo(db, i)
    while m and m.get("parent_id"):
        n, m = n + 1, _arbol_nodo(db, m["parent_id"])
    return n


def _arbol_nodo(db, i):
    return next((m for m in db.tablas["maquinas"] if m.get("id") == i), None)


def _arbol_codigo_libre(db, padre, nivel):
    from database import arbol as A
    usados = {m.get("codigo_jerarquico") for m in db.tablas["maquinas"]}
    return A.siguiente_codigo(padre.get("codigo_jerarquico") if padre else "", nivel, usados)


def _crear_nodo(db, p_parent_id, p_nombre, p_tipo_nodo=None, p_descripcion=None, p_codigo=None):
    """Como rpc_crear_nodo de sql/08_arbol_activos.sql (sin el bloqueo, que en memoria no hace falta)."""
    from database import arbol as A
    padre = _arbol_nodo(db, p_parent_id) if p_parent_id is not None else None
    if p_parent_id is not None and (padre is None or padre.get("activo") is False):
        raise Exception({"message": "El padre no existe o está dado de baja."})
    nivel = _arbol_nivel(db, p_parent_id) + 1 if padre else 1
    if nivel > A.PROFUNDIDAD_MAXIMA:
        raise Exception({"message": f"Se superó la profundidad máxima ({A.PROFUNDIDAD_MAXIMA} niveles)."})
    codigo = p_codigo or _arbol_codigo_libre(db, padre, nivel)
    if any(m.get("codigo_jerarquico") == codigo for m in db.tablas["maquinas"]):
        raise Exception({"message": f"El código {codigo} ya existe."})
    fila = db.nueva_fila("maquinas", {
        "nombre": p_nombre, "descripcion": p_descripcion, "parent_id": p_parent_id, "codigo_jerarquico": codigo,
        "codigo": codigo, "nivel": nivel, "tipo_nodo": p_tipo_nodo or A.tipo_por_nivel(nivel), "activo": True,
        "seccion": (padre or {}).get("seccion"), "linea": (padre or {}).get("linea"),
        "orden": len([m for m in db.tablas["maquinas"] if m.get("parent_id") == p_parent_id]) + 1})
    return {"id": fila["id"], "codigo_jerarquico": codigo, "nivel": nivel, "tipo_nodo": fila["tipo_nodo"]}


def _mover_nodo(db, p_nodo_id, p_nuevo_parent_id):
    from database import arbol as A
    arbol = A.Arbol(db.tablas["maquinas"])
    if p_nuevo_parent_id is not None and p_nuevo_parent_id in arbol.descendientes(p_nodo_id):
        raise Exception({"message": "No se puede mover un nodo debajo de sí mismo."})
    nodo = _arbol_nodo(db, p_nodo_id)
    nodo["parent_id"] = p_nuevo_parent_id
    cambios = 0
    for i in A.Arbol(db.tablas["maquinas"]).descendientes(p_nodo_id):     # padres antes que hijos
        m = _arbol_nodo(db, i)
        anterior, nivel = m.get("codigo_jerarquico"), _arbol_nivel(db, i)
        m["codigo_jerarquico"] = None
        m["codigo_jerarquico"] = _arbol_codigo_libre(db, _arbol_nodo(db, m.get("parent_id")), nivel)
        m["nivel"], m["tipo_nodo"] = nivel, A.tipo_por_nivel(nivel)
        if m.get("codigo") == anterior:
            m["codigo"] = m["codigo_jerarquico"]
        db.nueva_fila("historial_codigos_activos", {"activo_id": i, "codigo_anterior": anterior,
                                                    "codigo_nuevo": m["codigo_jerarquico"], "motivo": "Movido"})
        cambios += 1
    return {"id": p_nodo_id, "codigo_jerarquico": nodo["codigo_jerarquico"], "cambios": cambios}


def _baja_nodo(db, p_nodo_id, p_activo=False):
    from database import arbol as A
    ids = A.Arbol(db.tablas["maquinas"]).descendientes(p_nodo_id) if not p_activo else [p_nodo_id]
    for i in ids:
        _arbol_nodo(db, i)["activo"] = bool(p_activo)
    return len(ids)


class FakeSupabase:
    DEFECTOS = {
        "ots": {"responsable": "yo", "maquina_parada": False},
        "ot_cotizaciones": {"estado": "Por aprobar", "moneda": "PYG"},
        "ot_eventos": {"tipo": "nota"},
    }

    def __init__(self):
        self.tablas = defaultdict(list)
        self.archivos = {}
        self._ids = defaultdict(lambda: itertools.count(1))
        self.contador_ot = 0
        self.storage = Storage(self)
        self.duenos = {}
        self.rpcs = {"siguiente_codigo_ot": _siguiente_codigo_ot, "consumir_repuesto": _consumir_repuesto,
                     "planillas_pendientes": _pendientes, "planillas_ultima_carga": _ultima_carga,
                     "planillas_turnos_existentes": _turnos_existentes, "planillas_categorias_falla": lambda db: {},
                     "planillas_guardar_turno": _guardar_turno, "planillas_publicar_planificacion": _publicar,
                     "planillas_registrar_carga": _registrar,
                     "rpc_crear_nodo": _crear_nodo, "rpc_mover_nodo": _mover_nodo, "rpc_baja_nodo": _baja_nodo}

    def nueva_fila(self, tabla, datos):
        ahora = datetime.now(timezone.utc).isoformat()
        fila = {**self.DEFECTOS.get(tabla, {}), "created_at": ahora, "creado_en": ahora, **datos}
        fila.setdefault("id", next(self._ids[tabla]))
        self.tablas[tabla].append(fila)
        return fila

    def table(self, nombre):
        return Query(self, nombre)

    def rpc(self, nombre, params=None):
        return RPC(self, nombre, params)


FAKE = FakeSupabase()


def instalar():
    """Hace que create_client devuelva la base en memoria (llamar antes de importar la app)."""
    import supabase
    supabase.create_client = lambda *a, **k: FAKE
    return FAKE
