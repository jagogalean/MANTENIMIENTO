"""
Carga de las planillas de producción (lógica compartida por la app y por el programa de Windows).

Sin Streamlit ni Supabase: recibe los bytes del Excel y lo que ya está en la base, y devuelve qué hay
que guardar. Así la carga a mano (arrastrar el Excel en la app) y la carga automática (CargaPlanillas.exe
en la PC de logística) dan exactamente el mismo resultado.

Planificación de la Producción -> una fila de `produccion_planillas` (Ventas ve siempre la última).

Productividad -> turnos de `prod_turnos` con sus setups, fallas y rechazos. EL EXCEL MANDA:
  · cada turno se identifica por fecha + hora de inicio + operador;
  · si no existe, se crea; si existe y cambió algo en el Excel, se actualiza; si está igual, no se toca
    (se compara una huella del contenido, `excel_hash`);
  · si en el Excel se corrigió el horario, se reconoce el turno porque se superpone con uno solo del mismo
    operador ese día;
  · los turnos que están en la app pero no en el Excel NO se borran: se informan.
"""
import hashlib
import json

from database import produccion_logica as L
from database import productividad_importar as IMP
from database import productividad_logica as P

PLANIFICACION, PRODUCTIVIDAD = "planificacion", "productividad"


def huella(contenido: bytes) -> str:
    return hashlib.sha256(contenido).hexdigest()


# ------------------------------------------------------------------
# Planificación de la Producción
# ------------------------------------------------------------------
def fila_planificacion(datos, archivo, cargado_por):
    """La fila que se guarda en produccion_planillas (misma forma que la publicación desde la app)."""
    return {"archivo": archivo, "cargado_por": cargado_por,
            "pedidos": datos["pedidos"], "desarrollos": datos["desarrollos"],
            "resumen": {"pedidos": len(datos["pedidos"]["filas"]), "desarrollos": len(datos["desarrollos"]["filas"]),
                        "avisos": datos.get("avisos", [])}}


def preparar_planificacion(contenido, archivo, cargado_por):
    """Lee el Excel (hojas PEDIDOS y DESARROLLOS) y devuelve la fila a publicar. ValueError si no es la planilla."""
    return fila_planificacion(L.leer_planilla(contenido), archivo, cargado_por)


# ------------------------------------------------------------------
# Productividad
# ------------------------------------------------------------------
def payload_turno(turno, evaluacion, rechazos, usuario_nombre, turno_id=None):
    """Lo que recibe la función prod_guardar_turno de Supabase ('evaluacion' = P.evaluar_formulario)."""
    iso = lambda v: v.isoformat() if v is not None else None
    return {
        "id": turno_id,
        "fecha": iso(turno["fecha"]), "hora_inicio": turno["hora_inicio"].strftime("%H:%M:%S"), "hora_fin": turno["hora_fin"].strftime("%H:%M:%S"),
        "op": str(turno["op"]).strip(), "item": (turno.get("item") or "").strip(), "operador": turno["operador"],
        "producto": (turno.get("producto") or "").strip(), "ancho_cm": turno.get("ancho_cm"), "espesor_um": turno.get("espesor_um"),
        "densidad": turno.get("densidad"), "familia": turno.get("familia"), "maquina": turno.get("maquina"), "barrera": turno.get("barrera"),
        "color": turno.get("color"), "kg_producidos": turno.get("kg_producidos") or 0, "scrap_refile_kg": turno.get("scrap_refile_kg") or 0,
        "observaciones": (turno.get("observaciones") or "").strip(), "usuario": usuario_nombre,
        "setups": [{"tipo": s.get("tipo"), "inicio": s["inicio"].isoformat(), "fin": s["fin"].isoformat(),
                    "scrap_kg": s.get("scrap_kg") or 0, "observaciones": (s.get("observaciones") or "").strip()} for s in evaluacion["setups"]],
        "paradas": [{"tipo_falla": p.get("tipo_falla"), "sistema": p.get("sistema") or "", "detalle": (p.get("detalle") or "").strip(),
                     "categoria": p.get("categoria") or "", "inicio": p["inicio"].isoformat(), "fin": p["fin"].isoformat()} for p in evaluacion["paradas"]],
        "rechazos": [{"kg": r.get("kg") or 0, "motivo": r.get("motivo")} for r in rechazos if (r.get("kg") or 0) > 0 or r.get("motivo")],
    }


def huella_turno(payload):
    """Huella de lo que viene del Excel (sin id, usuario ni observaciones): si no cambia, el turno no se reescribe."""
    datos = {k: v for k, v in payload.items() if k not in ("id", "usuario", "observaciones", "excel_hash")}
    return hashlib.sha256(json.dumps(datos, sort_keys=True, default=str).encode()).hexdigest()


def _misma_clave(t, e):
    return (P.a_fecha(e.get("fecha")) == t["fecha"] and P.a_hora(e.get("hora_inicio")) == t["hora_inicio"]
            and (e.get("operador") or "").strip().casefold() == t["operador"].strip().casefold())


def planificar_productividad(contenido, existentes, categorias_falla=None, usuario_nombre=None, renglones=None):
    """
    Qué hacer con cada turno del Excel.

    existentes: turnos ya guardados en las fechas de la planilla (id, fecha, hora_inicio, hora_fin, operador,
                observaciones, excel_hash).
    Devuelve {"operaciones": [{accion, donde, turno, payload, id}], "errores", "avisos", "desde", "hasta",
              "renglones", "solo_en_app"}. accion: "crear" | "actualizar" | "igual".
    """
    renglones = renglones if renglones is not None else IMP.leer(contenido)
    grupos, errores = IMP.armar_turnos(renglones)
    operaciones, avisos = [], []
    usados = set()                     # ids de la base ya emparejados con un turno del Excel
    del_excel = []                     # turnos del Excel ya aceptados (para detectar repetidos dentro del Excel)
    for g in grupos:
        t = g["turno"]
        donde = (f"Renglón {g['renglones'][0]}" if len(g["renglones"]) == 1
                 else f"Renglones {g['renglones'][0]}-{g['renglones'][-1]}")
        if P.solapa_con(t, del_excel):
            errores.append({"renglon": donde, "motivo": f"{t['operador']} figura dos veces con horarios superpuestos en la "
                                                         "planilla. Se carga solo el primero."})
            continue
        ev = P.evaluar_formulario(t, g["setups"], g["paradas"], g["rechazos"], categorias_falla)
        if ev["errores"]:
            errores.append({"renglon": donde, "motivo": " ".join(ev["errores"])})
            continue

        libres = [e for e in existentes if e.get("id") not in usados]
        candidato = next((e for e in libres if _misma_clave(t, e)), None)
        if candidato is None:
            solapados = P.solapa_con(t, libres)
            if len(solapados) > 1:
                errores.append({"renglon": donde, "motivo": f"Se superpone con {len(solapados)} turnos de {t['operador']} "
                                                             "ya cargados en la app: corregí el horario en el Excel o en la app."})
                continue
            candidato = solapados[0] if solapados else None

        payload = payload_turno(t, ev, g["rechazos"], usuario_nombre, candidato.get("id") if candidato else None)
        payload["horas_planificadas"] = t.get("horas_planificadas")
        payload["excel_hash"] = huella_turno(payload)
        if candidato:
            usados.add(candidato.get("id"))
            payload["observaciones"] = candidato.get("observaciones") or payload["observaciones"]   # se respetan las notas de la app
            accion = "igual" if candidato.get("excel_hash") == payload["excel_hash"] else "actualizar"
        else:
            accion = "crear"
        avisos += g.get("avisos", [])
        operaciones.append({"accion": accion, "donde": donde, "turno": t, "payload": payload,
                            "id": candidato.get("id") if candidato else None})
        del_excel.append({"id": f"excel-{len(del_excel)}", "fecha": t["fecha"].isoformat(), "operador": t["operador"],
                          "hora_inicio": t["hora_inicio"].strftime("%H:%M:%S"), "hora_fin": t["hora_fin"].strftime("%H:%M:%S")})
    fechas = [o["turno"]["fecha"] for o in operaciones] or [g["turno"]["fecha"] for g in grupos]
    desde, hasta = (min(fechas), max(fechas)) if fechas else (None, None)
    solo_en_app = [e for e in existentes if e.get("id") not in usados and desde and hasta
                   and desde <= (P.a_fecha(e.get("fecha")) or desde) <= hasta]
    return {"operaciones": operaciones, "errores": errores, "avisos": avisos, "desde": desde, "hasta": hasta,
            "renglones": len(renglones), "solo_en_app": solo_en_app}


def rango_productividad(contenido):
    """(renglones, desde, hasta) para pedir a la base solo los turnos de esas fechas."""
    renglones = IMP.leer(contenido)
    fechas = [f for f in (IMP.fecha_del_turno(d)[0] for d in renglones) if f]
    return renglones, (min(fechas) if fechas else None), (max(fechas) if fechas else None)


def resumen_resultado(plan, guardados, fallas):
    """Lo que queda registrado de una carga (y se muestra en la app)."""
    cuenta = {a: len([o for o in plan["operaciones"] if o["accion"] == a]) for a in ("crear", "actualizar", "igual")}
    return {"creados": cuenta["crear"] - len([f for f in fallas if f.get("accion") == "crear"]),
            "actualizados": cuenta["actualizar"] - len([f for f in fallas if f.get("accion") == "actualizar"]),
            "sin_cambios": cuenta["igual"], "errores": len(plan["errores"]) + len(fallas),
            "detalle_errores": [f"{e['renglon']}: {e['motivo']}" for e in plan["errores"]][:50]
                               + [f"{f['donde']}: {f['error']}" for f in fallas][:20],
            "solo_en_app": len(plan["solo_en_app"]), "avisos": plan["avisos"][:20], "guardados": guardados,
            "desde": plan["desde"].isoformat() if plan["desde"] else None,
            "hasta": plan["hasta"].isoformat() if plan["hasta"] else None}


# ------------------------------------------------------------------
# Subir (lo usan CargaPlanillas.exe y la recepción del script de PowerShell)
# rpc(funcion, parametros) -> datos: llama a las funciones planillas_* de Supabase.
# ------------------------------------------------------------------
def _registrar(rpc, planilla, archivo, h, resultado, equipo, cargado_por=None):
    parametros = {"p_planilla": planilla, "p_archivo": archivo, "p_hash": h, "p_resultado": resultado, "p_equipo": equipo}
    if cargado_por:
        parametros["p_cargado_por"] = cargado_por
    rpc("planillas_registrar_carga", parametros)


def subir_planificacion(rpc, contenido, archivo, cargado_por, h, equipo=None, registrar_como=None):
    fila = preparar_planificacion(contenido, archivo, cargado_por)
    rpc("planillas_publicar_planificacion", {"p": fila})
    resultado = {"pedidos": fila["resumen"]["pedidos"], "desarrollos": fila["resumen"]["desarrollos"],
                 "avisos": fila["resumen"]["avisos"]}
    _registrar(rpc, PLANIFICACION, archivo, h, resultado, equipo, registrar_como)
    return resultado


def subir_productividad(rpc, contenido, archivo, cargado_por, h, equipo=None, registrar_como=None, es_error_de_red=None):
    """Aplica «el Excel manda». es_error_de_red(e): True si el error es de conexión (entonces se corta y se reintenta)."""
    from datetime import timedelta
    renglones, desde, hasta = rango_productividad(contenido)
    if not desde:
        raise ValueError("La planilla de productividad no tiene turnos con fecha.")
    existentes = rpc("planillas_turnos_existentes", {"p_desde": (desde - timedelta(days=1)).isoformat(),
                                                    "p_hasta": (hasta + timedelta(days=1)).isoformat()}) or []
    categorias = rpc("planillas_categorias_falla", {}) or {}
    plan = planificar_productividad(contenido, existentes, categorias, cargado_por, renglones=renglones)
    guardados, fallas = 0, []
    for op in plan["operaciones"]:
        if op["accion"] == "igual":
            continue
        try:
            rpc("planillas_guardar_turno", {"p": op["payload"]})
            guardados += 1
        except Exception as e:
            if es_error_de_red and es_error_de_red(e):
                raise
            fallas.append({"donde": op["donde"], "accion": op["accion"], "error": str(e)[:200]})
    resultado = resumen_resultado(plan, guardados, fallas)
    _registrar(rpc, PRODUCTIVIDAD, archivo, h, resultado, equipo, registrar_como)
    return resultado
