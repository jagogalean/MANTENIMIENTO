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
    _movimiento_stock(db, p_repuesto_id, "Salida", p_cantidad, p_ot_id=p_ot_id)
    return None


def _reservado_para(db, rep_id, ot_id, parada_id):
    total = 0
    for m in db.tablas["movimientos_stock"]:
        if m["repuesto_id"] == rep_id and m["tipo"] in ("Reserva", "Liberación de reserva") and (
                (ot_id is not None and m.get("ot_id") == ot_id) or (parada_id is not None and m.get("parada_id") == parada_id)):
            total += m["cantidad"] if m["tipo"] == "Reserva" else -m["cantidad"]
    return total


def _movimiento_stock(db, p_repuesto_id, p_tipo, p_cantidad, p_usuario=None, p_ot_id=None, p_activo_id=None, p_destino=None,
                      p_solicitud_compra_id=None, p_costo_unitario=None, p_moneda="PYG", p_observacion=None, p_parada_id=None):
    """Como rpc_movimiento_stock de sql/09_stock.sql."""
    if not p_cantidad or p_cantidad <= 0:
        raise Exception({"message": "La cantidad tiene que ser mayor que cero."})
    rep = next(r for r in db.tablas["repuestos"] if r["id"] == p_repuesto_id)
    rep.setdefault("stock_reservado", 0)
    fis, res = rep.get("stock_actual") or 0, rep.get("stock_reservado") or 0
    activo = p_activo_id
    if p_ot_id is not None and activo is None:
        activo = next((o.get("maquina_id") for o in db.tablas["ots"] if o["id"] == p_ot_id), None)
    costo = p_costo_unitario or rep.get("costo_unitario")
    if p_tipo == "Entrada":
        rep["stock_actual"] = fis + p_cantidad
        if p_costo_unitario:
            rep["costo_unitario"] = p_costo_unitario
    elif p_tipo == "Salida":
        if p_ot_id is None and not (p_destino or "").strip():
            raise Exception({"message": "Una salida tiene que ir a una OT o tener un destino."})
        propio = max(_reservado_para(db, rep["id"], p_ot_id, p_parada_id), 0) if (p_ot_id or p_parada_id) else 0
        if p_cantidad > fis - (res - propio):
            raise Exception({"message": f"STOCK_INSUFICIENTE: disponible {fis - (res - propio)}, pedido {p_cantidad}."})
        libera = min(propio, p_cantidad)
        rep["stock_actual"], rep["stock_reservado"] = fis - p_cantidad, res - libera
        if libera:
            db.nueva_fila("movimientos_stock", {"repuesto_id": rep["id"], "tipo": "Liberación de reserva", "cantidad": libera,
                                                "ot_id": p_ot_id, "parada_id": p_parada_id, "fecha": datetime.now(timezone.utc).isoformat()})
        if p_ot_id is not None:
            db.nueva_fila("ot_repuestos", {"ot_id": p_ot_id, "repuesto_id": rep["id"], "cantidad_usada": p_cantidad,
                                           "costo_unitario": costo, "activo_id": activo})
    elif p_tipo == "Devolución":
        usado = sum(c["cantidad_usada"] for c in db.tablas["ot_repuestos"] if c["ot_id"] == p_ot_id and c["repuesto_id"] == rep["id"])
        if p_ot_id is None or p_cantidad > usado:
            raise Exception({"message": f"Esa OT usó {usado} de este repuesto."})
        rep["stock_actual"] = fis + p_cantidad
        db.nueva_fila("ot_repuestos", {"ot_id": p_ot_id, "repuesto_id": rep["id"], "cantidad_usada": -p_cantidad,
                                       "costo_unitario": costo, "activo_id": activo})
    elif p_tipo == "Reserva":
        if p_cantidad > fis - res:
            raise Exception({"message": f"STOCK_INSUFICIENTE: disponible {fis - res}, pedido {p_cantidad}."})
        rep["stock_reservado"] = res + p_cantidad
    elif p_tipo == "Liberación de reserva":
        if p_cantidad > _reservado_para(db, rep["id"], p_ot_id, p_parada_id):
            raise Exception({"message": "No hay tanto reservado para eso."})
        rep["stock_reservado"] = res - p_cantidad
    else:
        raise Exception({"message": "Tipo de movimiento no válido"})
    m = db.nueva_fila("movimientos_stock", {
        "repuesto_id": rep["id"], "tipo": p_tipo, "cantidad": p_cantidad, "stock_resultante": rep["stock_actual"],
        "reservado_resultante": rep["stock_reservado"], "usuario": p_usuario, "ot_id": p_ot_id, "activo_id": activo,
        "parada_id": p_parada_id, "solicitud_compra_id": p_solicitud_compra_id, "destino": p_destino, "costo_unitario": costo,
        "moneda": p_moneda, "observacion": p_observacion, "fecha": datetime.now(timezone.utc).isoformat()})
    return {"movimiento_id": m["id"], "stock_actual": rep["stock_actual"], "stock_reservado": rep["stock_reservado"],
            "disponible": rep["stock_actual"] - rep["stock_reservado"]}


def _ajuste_stock(db, p_repuesto_id, p_stock_contado, p_usuario=None, p_observacion=None):
    rep = next(r for r in db.tablas["repuestos"] if r["id"] == p_repuesto_id)
    dif = p_stock_contado - (rep.get("stock_actual") or 0)
    if dif:
        rep["stock_actual"] = p_stock_contado
        db.nueva_fila("movimientos_stock", {"repuesto_id": rep["id"], "tipo": "Ajuste", "cantidad": dif, "usuario": p_usuario,
                                            "stock_resultante": p_stock_contado, "observacion": p_observacion or "Ajuste por conteo físico",
                                            "fecha": datetime.now(timezone.utc).isoformat()})
    return {"stock_actual": rep["stock_actual"]}


def _parecidos(db, p_texto, p_limite=5):
    from database import stock as K
    return [{"id": r["id"], "codigo_interno": r.get("codigo_interno"), "nombre": r.get("nombre"), "similitud": s}
            for r, s in K.parecidos(p_texto, db.tablas["repuestos"], p_limite)]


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


# ------------------------------------------------------------------
# Paradas (como sql/10_paradas.sql; las reglas finas se prueban en Postgres con test_10_paradas.sql)
# ------------------------------------------------------------------
def _p_fila(db, tabla, i):
    return next((f for f in db.tablas[tabla] if f["id"] == i), None)


def _p_ok_estado(item):
    item["ok"] = item.get("estado") == "Realizado"


def _p_estado_item(db, item_id):
    reps = [r for r in db.tablas["parada_item_repuestos"] if r["item_id"] == item_id]
    item = _p_fila(db, "parada_items", item_id)
    listo = all(r.get("estado_compra") == "Recibido" or (r.get("repuesto_id") and r["cantidad_reservada"] >= r["cantidad"])
                for r in reps)
    if reps and listo and item["estado"] in ("Pendiente", "Planificado"):
        item["estado"] = "Repuestos OK"
    elif reps and not listo and item["estado"] == "Repuestos OK":
        item["estado"] = "Planificado"


def _p_reservar(db, ir, usuario=None):
    if not ir.get("repuesto_id") or ir["cantidad_reservada"] >= ir["cantidad"]:
        return 0
    item = _p_fila(db, "parada_items", ir["item_id"])
    rep = _p_fila(db, "repuestos", ir["repuesto_id"])
    n = min(ir["cantidad"] - ir["cantidad_reservada"], max((rep.get("stock_actual") or 0) - (rep.get("stock_reservado") or 0), 0))
    if n <= 0:
        return 0
    if item.get("ot_generada_id"):
        _movimiento_stock(db, ir["repuesto_id"], "Reserva", n, usuario, p_ot_id=item["ot_generada_id"])
    else:
        _movimiento_stock(db, ir["repuesto_id"], "Reserva", n, usuario, p_parada_id=item["parada_id"])
    ir["cantidad_reservada"] += n
    if ir["cantidad_reservada"] >= ir["cantidad"] and ir["estado_compra"] == "Pendiente":
        ir["estado_compra"] = "Reservado"
    return n


def _p_liberar(db, ir, usuario=None):
    if not ir.get("repuesto_id") or ir["cantidad_reservada"] <= 0:
        return 0
    item = _p_fila(db, "parada_items", ir["item_id"])
    ot, par = (item.get("ot_generada_id"), None) if item.get("ot_generada_id") else (None, item["parada_id"])
    n = min(ir["cantidad_reservada"], _reservado_para(db, ir["repuesto_id"], ot, par))
    if n > 0:
        _movimiento_stock(db, ir["repuesto_id"], "Liberación de reserva", n, usuario, p_ot_id=ot, p_parada_id=par)
    ir["cantidad_reservada"] = 0
    if ir["estado_compra"] == "Reservado":
        ir["estado_compra"] = "Pendiente"
    return n


def _p_abierta(db, parada_id):
    p = _p_fila(db, "paradas", parada_id)
    if p is None:
        raise Exception({"message": f"No existe la parada {parada_id}."})
    if p["estado"] == "Cerrada":
        raise Exception({"message": f"La parada «{p['nombre']}» ya está cerrada."})
    return p


def _crear_parada(db, p_nombre, p_tipo, p_fecha, p_hora_inicio="06:00", p_duracion_h=None, p_linea_id=None,
                  p_aclaracion=None, p_notas=None, p_usuario=None):
    tipo = next((t for t in db.tablas["tipos_parada"] if t["nombre"] == p_tipo), None)
    if tipo and tipo.get("requiere_aclaracion") and not (p_aclaracion or "").strip():
        raise Exception({"message": f"Para «{p_tipo}» hay que aclarar el motivo."})
    p = db.nueva_fila("paradas", {"nombre": p_nombre, "tipo_parada": p_tipo, "aclaracion": p_aclaracion, "linea_id": p_linea_id,
                                  "fecha": str(p_fecha), "hora_inicio": p_hora_inicio or "06:00", "duracion_h": p_duracion_h,
                                  "estado": "Planificación", "notas": p_notas, "creado_por": p_usuario,
                                  "inicio_real": None, "fin_real": None})
    n = prev = fuera = 0
    for t in db.tablas["plantillas_parada"]:
        if t.get("activo", True) and t["tipo_parada"] == p_tipo and t.get("linea_id") in (None, p_linea_id) and t.get("plan_id"):
            plan = _p_fila(db, "planes_preventivos", t["plan_id"])
            if not plan:
                continue
            from database.paradas import plan_toca
            if not plan_toca(plan, p_fecha):
                fuera += 1
            elif _agregar_plan(db, p["id"], plan["id"], p_usuario, "Preventivo (tarea fija)", t.get("bloque"), t.get("prioridad")):
                prev += 1
            continue
        if t.get("activo", True) and t["tipo_parada"] == p_tipo and t.get("linea_id") in (None, p_linea_id):
            db.nueva_fila("parada_items", {"parada_id": p["id"], "origen_tipo": "manual", "origen_id": None, "bloque": t["bloque"],
                                           "activo_id": t.get("activo_id") or p_linea_id, "descripcion": t["descripcion"],
                                           "prioridad": t.get("prioridad", "B"), "duracion_h": t.get("duracion_h"),
                                           "estado": "Pendiente", "ok": False, "ot_generada_id": None, "costo_gs": 0, "costo_usd": 0,
                                           "motivo": "Tarea fija de la parada"})
            n += 1
    return {"parada_id": p["id"], "tareas_fijas": n + prev, "preventivos": prev, "preventivos_no_vencen": fuera}


def _agregar_plan(db, parada_id, plan_id, usuario, motivo, bloque=None, prioridad=None):
    plan = _p_fila(db, "planes_preventivos", plan_id)
    if not plan:
        raise Exception({"message": f"No existe el plan preventivo {plan_id}."})
    if any(i.get("origen_tipo") == "plan" and i.get("origen_id") == plan_id and i["estado"] in ("Pendiente", "Planificado", "Repuestos OK")
           for i in db.tablas["parada_items"]):
        return None
    hp = float(plan.get("horas_parada") or 0)
    return db.nueva_fila("parada_items", {
        "parada_id": parada_id, "origen_tipo": "plan", "origen_id": plan_id, "bloque": bloque or "Planificado",
        "activo_id": plan.get("maquina_id"), "descripcion": plan["nombre_plan"], "motivo": motivo,
        "prioridad": prioridad or ("A" if hp >= 4 or plan.get("frecuencia_dias", 0) >= 365 else "B"),
        "duracion_h": hp or plan.get("horas_hombre"), "estado": "Pendiente", "ok": False, "ot_generada_id": None,
        "requiere_terceros": plan.get("tipo") == "Tercerizado", "tercero_id": plan.get("tercero_id"),
        "costo_gs": plan.get("costo_estimado") or 0, "costo_usd": 0, "creado_por": usuario})["id"]


def _parada_traer_planes(db, p_parada_id, p_plan_ids, p_usuario=None):
    p = _p_abierta(db, p_parada_id)
    return sum(1 for pid in p_plan_ids or [] if _agregar_plan(db, p["id"], pid, p_usuario, "Preventivo"))


def _diferir_a_parada(db, p_parada_id, p_origen_tipo, p_origen_id, p_descripcion, p_motivo=None, p_activo_id=None,
                      p_prioridad="B", p_bloque="Planificado", p_duracion_h=None, p_especialidad=None, p_repuestos=None,
                      p_usuario=None, p_responsable=None, p_requiere_terceros=False, p_tercero_id=None, p_costo_gs=0,
                      p_costo_usd=0, p_tarjeta_numero=None, p_tarjeta_color=None):
    if p_parada_id is None:
        abiertas = sorted([p for p in db.tablas["paradas"] if p["estado"] in ("Planificación", "Confirmada")],
                          key=lambda p: p["fecha"])
        if not abiertas:
            raise Exception({"message": "No hay ninguna parada abierta: creá una primero."})
        p_parada_id = abiertas[0]["id"]
    p = _p_abierta(db, p_parada_id)
    if p_origen_tipo in ("aviso", "ot", "preventivo") and any(
            i["origen_tipo"] == p_origen_tipo and i["origen_id"] == p_origen_id
            and i["estado"] in ("Pendiente", "Planificado", "Repuestos OK") for i in db.tablas["parada_items"]):
        raise Exception({"message": "Eso ya está diferido a una parada."})
    activo = p_activo_id
    if p_origen_tipo == "ot":
        ot = _p_fila(db, "ots", p_origen_id)
        activo = activo or ot.get("maquina_id")
        ot.update({"etapa": "diferida", "estado": "Diferida a parada", "esperando_a": p["nombre"], "fecha_prometida": None})
        db.nueva_fila("ot_eventos", {"ot_id": ot["id"], "tipo": "etapa", "texto": f"Pasó a «Diferida a parada» · {p['nombre']}",
                                     "usuario": p_usuario, "etapa": "diferida"})
    elif p_origen_tipo == "aviso":
        av = _p_fila(db, "solicitudes_falla", p_origen_id)
        activo = activo or av.get("equipo_id")
        av["estado"] = "Diferido a parada"
    elif p_origen_tipo == "preventivo":
        paso = _p_fila(db, "ot_pasos", p_origen_id)
        activo = activo or paso.get("activo_id")
    item = db.nueva_fila("parada_items", {
        "parada_id": p["id"], "origen_tipo": p_origen_tipo, "origen_id": p_origen_id, "bloque": p_bloque or "Planificado",
        "activo_id": activo or p.get("linea_id"), "descripcion": p_descripcion, "motivo": p_motivo, "prioridad": p_prioridad or "B",
        "duracion_h": p_duracion_h, "especialidad": p_especialidad, "responsable": p_responsable, "ok": False,
        "requiere_terceros": bool(p_requiere_terceros), "tercero_id": p_tercero_id, "costo_gs": p_costo_gs or 0,
        "costo_usd": p_costo_usd or 0, "tarjeta_numero": p_tarjeta_numero, "tarjeta_color": p_tarjeta_color,
        "estado": "Pendiente", "ot_generada_id": None, "movido_a_item_id": None, "creado_por": p_usuario})
    reservados = 0
    for r in p_repuestos or []:
        ir = db.nueva_fila("parada_item_repuestos", {"item_id": item["id"], "repuesto_id": r.get("repuesto_id"),
                                                     "texto": r.get("texto"), "cantidad": int(r.get("cantidad") or 1),
                                                     "cantidad_reservada": 0, "estado_compra": "Pendiente",
                                                     "solicitud_compra_id": None})
        reservados += _p_reservar(db, ir, p_usuario)
    _p_estado_item(db, item["id"])
    faltan = sum(max(r["cantidad"] - r["cantidad_reservada"], 0) for r in db.tablas["parada_item_repuestos"]
                 if r["item_id"] == item["id"])
    return {"item_id": item["id"], "parada_id": p["id"], "parada": p["nombre"], "reservados": reservados, "faltan": faltan}


def _parada_item_repuesto(db, p_item_id, p_repuesto_id, p_texto, p_cantidad, p_usuario=None):
    item = _p_fila(db, "parada_items", p_item_id)
    _p_abierta(db, item["parada_id"])
    ir = db.nueva_fila("parada_item_repuestos", {"item_id": p_item_id, "repuesto_id": p_repuesto_id, "texto": p_texto,
                                                 "cantidad": p_cantidad, "cantidad_reservada": 0, "estado_compra": "Pendiente",
                                                 "solicitud_compra_id": None})
    n = _p_reservar(db, ir, p_usuario)
    _p_estado_item(db, p_item_id)
    return {"id": ir["id"], "reservados": n, "faltan": p_cantidad - n}


def _parada_quitar_repuesto(db, p_item_rep_id, p_usuario=None):
    ir = _p_fila(db, "parada_item_repuestos", p_item_rep_id)
    n = _p_liberar(db, ir, p_usuario)
    db.tablas["parada_item_repuestos"].remove(ir)
    _p_estado_item(db, ir["item_id"])
    return n


def _parada_reservar(db, p_parada_id, p_usuario=None):
    _p_abierta(db, p_parada_id)
    total = 0
    for i in [i for i in db.tablas["parada_items"] if i["parada_id"] == p_parada_id]:
        for ir in [r for r in db.tablas["parada_item_repuestos"] if r["item_id"] == i["id"]]:
            total += _p_reservar(db, ir, p_usuario)
        _p_estado_item(db, i["id"])
    return total


def _parada_cancelar_item(db, p_item_id, p_usuario=None, p_motivo=None):
    item = _p_fila(db, "parada_items", p_item_id)
    for ir in [r for r in db.tablas["parada_item_repuestos"] if r["item_id"] == p_item_id]:
        _p_liberar(db, ir, p_usuario)
    item.update({"estado": "Cancelado", "ok": False})
    if item["origen_tipo"] == "ot" and not item.get("ot_generada_id"):
        ot = _p_fila(db, "ots", item["origen_id"])
        if ot and ot.get("etapa") == "diferida":
            ot.update({"etapa": "nueva", "estado": "Pendiente", "esperando_a": None})
    elif item["origen_tipo"] == "aviso":
        av = _p_fila(db, "solicitudes_falla", item["origen_id"])
        if av and av.get("estado") == "Diferido a parada":
            av["estado"] = "Pendiente"


def _parada_generar_ots(db, p_parada_id, p_usuario=None):
    p = _p_abierta(db, p_parada_id)
    n = 0
    for i in [i for i in db.tablas["parada_items"] if i["parada_id"] == p["id"] and i["bloque"] == "Planificado"
              and not i.get("ot_generada_id") and i["estado"] in ("Pendiente", "Planificado", "Repuestos OK")]:
        abierta_plan = next((o for o in db.tablas["ots"] if i["origen_tipo"] == "plan" and o.get("plan_id") == i["origen_id"]
                             and o.get("estado") != "Completada"), None)
        if i["origen_tipo"] == "ot" and (_p_fila(db, "ots", i["origen_id"]) or {}).get("estado") != "Completada":
            ot = _p_fila(db, "ots", i["origen_id"])
            ot.update({"etapa": "programada", "estado": "Pendiente", "esperando_a": None, "fecha_prometida": p["fecha"]})
        elif abierta_plan:
            ot = abierta_plan
            ot.update({"etapa": "programada", "estado": "Pendiente", "fecha_prometida": p["fecha"]})
        elif i["origen_tipo"] == "plan":
            plan = _p_fila(db, "planes_preventivos", i["origen_id"])
            acts = "\n".join(f"- {a['actividad']}" for a in db.tablas["plan_actividades"] if a.get("plan_id") == plan["id"])
            ot = db.nueva_fila("ots", {"codigo": _siguiente_codigo_ot(db), "maquina_id": i["activo_id"] or plan["maquina_id"],
                                       "tipo_mantenimiento": "Preventivo", "plan_id": plan["id"],
                                       "descripcion": f"[Parada {p['nombre']}] {plan['nombre_plan']}" + (f"\n{acts}" if acts else ""),
                                       "estado": "Pendiente", "etapa": "programada", "origen": "parada",
                                       "prioridad": {"A": "Alta", "C": "Baja"}.get(i["prioridad"], "Media"),
                                       "fecha_inicio": datetime.now(timezone.utc).isoformat(), "fecha_prometida": p["fecha"]})
        else:
            if not i.get("activo_id"):
                continue
            ot = db.nueva_fila("ots", {"codigo": _siguiente_codigo_ot(db), "maquina_id": i["activo_id"],
                                       "tipo_mantenimiento": "Correctivo", "descripcion": f"[Parada {p['nombre']}] {i['descripcion']}",
                                       "estado": "Pendiente", "etapa": "programada", "origen": "parada",
                                       "prioridad": {"A": "Alta", "C": "Baja"}.get(i["prioridad"], "Media"),
                                       "fecha_inicio": datetime.now(timezone.utc).isoformat(), "fecha_prometida": p["fecha"]})
            if i["origen_tipo"] == "aviso":
                _p_fila(db, "solicitudes_falla", i["origen_id"]).update({"estado": "Convertido a OT", "ot_id": ot["id"]})
        for ir in [r for r in db.tablas["parada_item_repuestos"] if r["item_id"] == i["id"] and r.get("repuesto_id")
                   and r["cantidad_reservada"] > 0]:
            v = min(ir["cantidad_reservada"], _reservado_para(db, ir["repuesto_id"], None, p["id"]))
            if v > 0:
                _movimiento_stock(db, ir["repuesto_id"], "Liberación de reserva", v, p_usuario, p_parada_id=p["id"])
                _movimiento_stock(db, ir["repuesto_id"], "Reserva", v, p_usuario, p_ot_id=ot["id"])
            ir["cantidad_reservada"] = v
        i["ot_generada_id"] = ot["id"]
        if i["estado"] == "Pendiente":
            i["estado"] = "Planificado"
        n += 1
    return n


def _parada_iniciar(db, p_parada_id, p_usuario=None, p_inicio=None):
    p = _p_abierta(db, p_parada_id)
    p.update({"estado": "En curso", "inicio_real": p_inicio or datetime.now(timezone.utc).isoformat()})
    return {"ots_generadas": _parada_generar_ots(db, p_parada_id, p_usuario)}


def _parada_mover_pendientes(db, p_origen_id, p_destino_id, p_usuario=None, p_items=None):
    po = _p_fila(db, "paradas", p_origen_id)
    pd = _p_abierta(db, p_destino_id)
    n = 0
    for i in [i for i in db.tablas["parada_items"] if i["parada_id"] == po["id"] and not i.get("movido_a_item_id")
              and (i["estado"] == "No realizado" or (po["estado"] != "Cerrada" and i["estado"] in ("Pendiente", "Planificado", "Repuestos OK")))
              and (not p_items or i["id"] in p_items)]:
        for ir in [r for r in db.tablas["parada_item_repuestos"] if r["item_id"] == i["id"]]:
            _p_liberar(db, ir, p_usuario)
        tipo, oid = i["origen_tipo"], i["origen_id"]
        if i.get("ot_generada_id") and (_p_fila(db, "ots", i["ot_generada_id"]) or {}).get("estado") != "Completada":
            tipo, oid = "ot", i["ot_generada_id"]
        i["estado"] = "No realizado"
        nuevo = db.nueva_fila("parada_items", {**{k: v for k, v in i.items() if k not in ("id", "parada_id")},
                                               "parada_id": pd["id"], "origen_tipo": tipo, "origen_id": oid, "estado": "Pendiente",
                                               "ok": False, "ot_generada_id": None, "movido_a_item_id": None,
                                               "item_anterior_id": i["id"]})
        i["movido_a_item_id"] = nuevo["id"]
        if tipo == "ot":
            _p_fila(db, "ots", oid).update({"etapa": "diferida", "estado": "Diferida a parada", "esperando_a": pd["nombre"]})
        for ir in [r for r in db.tablas["parada_item_repuestos"] if r["item_id"] == i["id"]]:
            nir = db.nueva_fila("parada_item_repuestos", {**{k: v for k, v in ir.items() if k not in ("id", "item_id")},
                                                          "item_id": nuevo["id"], "cantidad_reservada": 0})
            _p_reservar(db, nir, p_usuario)
        _p_estado_item(db, nuevo["id"])
        n += 1
    return n


def _parada_cerrar(db, p_parada_id, p_usuario=None, p_fin=None, p_mover_a=None):
    p = _p_abierta(db, p_parada_id)
    for i in [i for i in db.tablas["parada_items"] if i["parada_id"] == p["id"]]:
        ot = _p_fila(db, "ots", i.get("ot_generada_id")) if i.get("ot_generada_id") else None
        if ot and ot.get("estado") == "Completada" and i["estado"] not in ("Cancelado", "Realizado"):
            i["estado"] = "Realizado"
        if i["estado"] in ("Pendiente", "Planificado", "Repuestos OK"):
            i["estado"] = "No realizado"
        _p_ok_estado(i)
    p.update({"estado": "Cerrada", "fin_real": p_fin or datetime.now(timezone.utc).isoformat()})
    p["inicio_real"] = p.get("inicio_real") or p["fin_real"]
    movidos = _parada_mover_pendientes(db, p["id"], p_mover_a, p_usuario) if p_mover_a else 0
    if not p_mover_a:
        for i in [i for i in db.tablas["parada_items"] if i["parada_id"] == p["id"] and i["estado"] == "No realizado"
                  and not i.get("ot_generada_id")]:
            for ir in [r for r in db.tablas["parada_item_repuestos"] if r["item_id"] == i["id"]]:
                _p_liberar(db, ir, p_usuario)
    de = [i for i in db.tablas["parada_items"] if i["parada_id"] == p["id"]]
    return {"realizados": len([i for i in de if i["estado"] == "Realizado"]),
            "no_realizados": len([i for i in de if i["estado"] == "No realizado"]), "movidos": movidos}


def _buscar_fallas_similares(db, p_texto, p_activo_id=None, p_limite=5, p_excluir_ot_id=None, p_umbral=None):
    """Misma búsqueda que la RPC real, hecha en Python (database/fallas_similares.buscar_local)."""
    from database import fallas_similares as F
    config = next((c for c in db.tablas["configuracion_empresa"] if c.get("id") == 1), {})
    umbral = p_umbral or config.get("umbral_fallas_similares") or F.UMBRAL_INICIAL
    filas = F.buscar_local(p_texto, p_activo_id, db.tablas["ots"], db.tablas["fallas"], db.tablas["maquinas"],
                           db.tablas["modos_falla"], p_limite, p_excluir_ot_id, umbral)
    return [{**f, "fecha": f["fecha"].isoformat() if f.get("fecha") else None} for f in filas]


def sembrar_modos(db):
    from database import fallas_similares as F
    if not db.tablas["modos_falla"]:
        for i, nombre in enumerate(F.MODOS_INICIALES):
            db.nueva_fila("modos_falla", {"nombre": nombre, "orden": (i + 1) * 10, "activo": True})
    return db.tablas["modos_falla"]


# ---- TNP (sql/13_tnp.sql) ----
def _tnp_importar(db, p_filas, p_archivo=None, p_usuario=None):
    from database import tnp as T
    nuevos = actualizados = 0
    for f in p_filas:
        datos = {**f, "codigo_evento": int(f["codigo_evento"]), "archivo": p_archivo, "cargado_por": p_usuario,
                 "activo_id": T.resolver_activo(db.tablas["mapeo_causas_tnp"], f["maquina"], f.get("codigo"), f.get("subcodigo"))}
        if datos.get("minutos") is None and datos.get("fin"):
            datos["minutos"] = max((T.a_datetime(datos["fin"]) - T.a_datetime(datos["inicio"])).total_seconds() / 60, 0)
        existente = next((r for r in db.tablas["registro_paradas"] if r["codigo_evento"] == datos["codigo_evento"]), None)
        if existente:
            existente.update(datos)
            actualizados += 1
        else:
            db.nueva_fila("registro_paradas", datos)
            nuevos += 1
    return {"nuevos": nuevos, "actualizados": actualizados, "total": nuevos + actualizados}


def _tnp_guardar_mapeo(db, p_maquina, p_codigo, p_subcodigo, p_activo_id, p_usuario=None):
    from database import tnp as T
    k = lambda v: (v or "").strip().lower()
    db.tablas["mapeo_causas_tnp"] = [m for m in db.tablas["mapeo_causas_tnp"]
                                     if (k(m["maquina"]), k(m.get("codigo")), k(m.get("subcodigo")))
                                     != (k(p_maquina), k(p_codigo), k(p_subcodigo))]
    if p_activo_id is not None:
        db.nueva_fila("mapeo_causas_tnp", {"maquina": p_maquina.strip(), "codigo": p_codigo or None,
                                           "subcodigo": p_subcodigo or None, "activo_id": p_activo_id})
    n = 0
    for r in db.tablas["registro_paradas"]:
        if k(r["maquina"]) == k(p_maquina):
            nuevo = T.resolver_activo(db.tablas["mapeo_causas_tnp"], r["maquina"], r.get("codigo"), r.get("subcodigo"))
            if nuevo != r.get("activo_id"):
                r["activo_id"] = nuevo
                n += 1
    return {"reubicados": n}


def _tnp_accion_crear_ot(db, p_accion_id, p_usuario=None, p_activo_id=None):
    from database import tnp as T
    a = next((x for x in db.tablas["acciones_tnp"] if x["id"] == p_accion_id), None)
    if a is None:
        raise Exception(f"No existe la acción {p_accion_id}.")
    if a.get("ot_id"):
        raise Exception("La acción ya tiene OT.")
    activo = p_activo_id or a.get("activo_id") or T.resolver_activo(db.tablas["mapeo_causas_tnp"], a["linea"], a.get("codigo"),
                                                                    a.get("subcodigo"))
    if activo is None:
        raise Exception("Elegí el equipo de la OT (la causa no está mapeada al árbol).")
    texto = " · ".join(x for x in (a.get("issue"), a.get("accion")) if x)
    ot = db.nueva_fila("ots", {"codigo": _siguiente_codigo_ot(db), "maquina_id": activo, "tipo_mantenimiento": "Correctivo",
                               "descripcion": f"[TNP {a['linea']} {int(a['mes']):02d}/{a['anio']}] {texto}",
                               "estado": "Pendiente", "etapa": "nueva", "origen": "tnp", "prioridad": "Media",
                               "fecha_inicio": datetime.now(timezone.utc).isoformat()})
    a.update({"ot_id": ot["id"], "activo_id": a.get("activo_id") or activo,
              "estado": "En proceso" if a.get("estado") == "Pendiente" else a.get("estado")})
    return {"ot_id": ot["id"], "codigo": ot["codigo"]}


def _ot_tiempo(db, p_ot_id, p_accion, p_usuario, p_tecnico_id=None, p_momento=None):
    """Como rpc_ot_tiempo de sql/14_vista_campo.sql (tramos de trabajo por técnico)."""
    ot = next((o for o in db.tablas["ots"] if o["id"] == p_ot_id), None)
    if ot is None:
        raise Exception({"message": "La OT no existe."})
    momento = p_momento or datetime.now().isoformat()
    abierto = next((t for t in db.tablas["ot_tiempos"] if t["ot_id"] == p_ot_id and t["usuario"] == p_usuario
                    and not t.get("fin")), None)
    if p_accion == "iniciar":
        if ot.get("estado") == "Completada":
            raise Exception({"message": "La OT ya está cerrada."})
        if abierto is None:
            db.nueva_fila("ot_tiempos", {"ot_id": p_ot_id, "usuario": p_usuario, "tecnico_id": p_tecnico_id,
                                         "inicio": momento, "fin": None})
    elif p_accion in ("pausar", "terminar"):
        if abierto is not None:
            abierto["fin"] = momento
    else:
        raise Exception({"message": "Acción no válida."})
    cerrados = [t for t in db.tablas["ot_tiempos"] if t["ot_id"] == p_ot_id and t.get("fin")]
    horas = round(sum((datetime.fromisoformat(t["fin"]) - datetime.fromisoformat(t["inicio"])).total_seconds() / 3600
                      for t in cerrados), 2)
    ot["horas_trabajadas"] = horas
    return {"abierto": any(not t.get("fin") for t in db.tablas["ot_tiempos"] if t["ot_id"] == p_ot_id), "horas": horas,
            "tramos": len([t for t in db.tablas["ot_tiempos"] if t["ot_id"] == p_ot_id])}


RPCS_TNP = {"rpc_tnp_importar": _tnp_importar, "rpc_tnp_guardar_mapeo": _tnp_guardar_mapeo,
            "rpc_tnp_accion_crear_ot": _tnp_accion_crear_ot}


RPCS_PARADAS = {"rpc_crear_parada": _crear_parada, "rpc_diferir_a_parada": _diferir_a_parada,
                "rpc_parada_item_repuesto": _parada_item_repuesto, "rpc_parada_quitar_repuesto": _parada_quitar_repuesto,
                "rpc_parada_reservar": _parada_reservar, "rpc_parada_cancelar_item": _parada_cancelar_item,
                "rpc_parada_generar_ots": _parada_generar_ots, "rpc_parada_iniciar": _parada_iniciar,
                "rpc_parada_mover_pendientes": _parada_mover_pendientes, "rpc_parada_cerrar": _parada_cerrar,
                "rpc_parada_traer_planes": _parada_traer_planes}


class FakeSupabase:
    DEFECTOS = {
        "ots": {"responsable": "yo", "maquina_parada": False},
        "ot_cotizaciones": {"estado": "Por aprobar", "moneda": "PYG"},
        "ot_eventos": {"tipo": "nota"},
        "acciones_tnp": {"estado": "Pendiente", "ot_id": None, "parada_item_id": None, "activo_id": None},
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
                     "rpc_crear_nodo": _crear_nodo, "rpc_movimiento_stock": _movimiento_stock, "rpc_ajuste_stock": _ajuste_stock,
                     "rpc_repuestos_parecidos": _parecidos, "rpc_mover_nodo": _mover_nodo, "rpc_baja_nodo": _baja_nodo,
                     "rpc_buscar_fallas_similares": _buscar_fallas_similares,
                     "rpc_ot_tiempo": _ot_tiempo,
                     **RPCS_PARADAS, **RPCS_TNP}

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
