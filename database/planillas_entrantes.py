"""
Procesa las planillas que sube el script de PowerShell (cargador/SubirPlanillas.ps1) a la carpeta privada
«planillas-entrantes» de Supabase. Ver sql/07_planillas_entrantes.sql.

Lo llaman la app (al abrirse, si hay algo nuevo) y GitHub cada 10 minutos (tareas/procesar_planillas.py),
siempre con la clave secreta. Usa la misma lógica que la carga a mano y CargaPlanillas.exe
(database/planillas_auto.py): la Planificación se publica para Ventas; en Productividad el Excel manda.

Por cada planilla se procesa solo el archivo MÁS NUEVO (trae todo) y después se borran los recibidos.
Si el contenido es igual a la última carga, no se vuelve a procesar.
"""
import logging

from database import planillas_auto as A

log = logging.getLogger("cmms")
BUCKET = "planillas-entrantes"
EQUIPO = "PC de logística (script)"


def _rpc(cliente):
    def llamar(funcion, parametros=None):
        return cliente.rpc(funcion, parametros or {}).execute().data
    return llamar


def pendientes(cliente):
    """[{ruta, planilla, creado_en, cargado_por}] de lo recibido, del más viejo al más nuevo."""
    return _rpc(cliente)("planillas_pendientes") or []


def _nombre_original(ruta):
    archivo = ruta.rsplit("/", 1)[-1]
    return archivo.split("__", 1)[1] if "__" in archivo else archivo


def procesar(cliente):
    """Procesa lo recibido. Devuelve {planilla: {estado, archivo, resultado|detalle}}."""
    rpc = _rpc(cliente)
    recibidos = pendientes(cliente)
    salida = {}
    for planilla in (A.PLANIFICACION, A.PRODUCTIVIDAD):
        archivos = [r for r in recibidos if r.get("planilla") == planilla]
        if not archivos:
            continue
        ultimo = archivos[-1]
        archivo = _nombre_original(ultimo["ruta"])
        quien = f"{ultimo.get('cargado_por') or 'Logística'} (automático)"
        try:
            contenido = cliente.storage.from_(BUCKET).download(ultimo["ruta"])
            h = A.huella(contenido)
            anterior = rpc("planillas_ultima_carga", {"p_planilla": planilla}) or {}
            if anterior.get("hash") == h:
                salida[planilla] = {"estado": "igual", "archivo": archivo}
            elif planilla == A.PLANIFICACION:
                salida[planilla] = {"estado": "subida", "archivo": archivo, "resultado": A.subir_planificacion(
                    rpc, contenido, archivo, quien, h, EQUIPO, registrar_como=ultimo.get("cargado_por"))}
            else:
                salida[planilla] = {"estado": "subida", "archivo": archivo, "resultado": A.subir_productividad(
                    rpc, contenido, archivo, quien, h, EQUIPO, registrar_como=ultimo.get("cargado_por"))}
        except ValueError as e:
            # el archivo no es la planilla esperada: se deja registrado y se descarta (no se reintenta)
            log.warning("Planilla %s recibida con problemas: %s", planilla, e)
            try:
                rpc("planillas_registrar_carga", {"p_planilla": planilla, "p_archivo": archivo, "p_hash": None,
                                                 "p_resultado": {"errores": 1, "detalle_errores": [str(e)]},
                                                 "p_equipo": EQUIPO, "p_cargado_por": ultimo.get("cargado_por")})
            except Exception:
                pass
            salida[planilla] = {"estado": "error", "archivo": archivo, "detalle": str(e)}
        except Exception as e:
            # conexión u otro problema: se deja el archivo para reintentar en la próxima vuelta
            log.exception("No se pudo procesar la planilla %s", planilla)
            salida[planilla] = {"estado": "reintentar", "archivo": archivo, "detalle": str(e)}
            continue
        cliente.storage.from_(BUCKET).remove([a["ruta"] for a in archivos])
    return salida
