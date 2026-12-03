"""
Núcleo de CargaPlanillas: encontrar los Excel, detectar cambios y subirlos a la app.

No depende de Windows ni de la ventana: lo usa la bandeja del sistema (bandeja.py) y se puede probar solo.
La lógica de qué se guarda es la misma que usa la app (database/planillas_auto.py).
"""
import json
import logging
import os
import shutil
import socket
import tempfile
import time
import unicodedata
from datetime import datetime, timedelta
from pathlib import Path

from database import planillas_auto as A

log = logging.getLogger("carga_planillas")

URL_POR_DEFECTO = "https://jbblzefhxdjgbcauljoa.supabase.co"
CLAVE_PUBLICA_POR_DEFECTO = "sb_publishable_Ab8w32wtmzvVCiyO-lvOsg_8X4vmnds"     # clave pública: sola no permite nada

PLANILLAS = {
    A.PLANIFICACION: {"nombre": "Planificación de la Producción",
                      "archivo": "Planilla de Planificación de la Producción.xlsx", "carpeta": None},
    A.PRODUCTIVIDAD: {"nombre": "Productividad", "archivo": "Productividad.xlsx",
                      "carpeta": "PRODUCCION Y PLANIFICACION"},      # nombre genérico: se exige esta carpeta
}

CONFIG_POR_DEFECTO = {
    "email": "lcaballero@vitopelparaguay.com",
    "supabase_url": URL_POR_DEFECTO,
    "clave_publica": CLAVE_PUBLICA_POR_DEFECTO,
    "intervalo_segundos": 90,
    "rutas": {A.PLANIFICACION: "", A.PRODUCTIVIDAD: ""},
}


class ErrorDeConexion(Exception):
    """Sin internet o Supabase no responde: se reintenta en la próxima vuelta."""


class ErrorDeCredenciales(Exception):
    """Email o contraseña incorrectos: hay que volver a pedir la contraseña."""


# ------------------------------------------------------------------
# Configuración y estado
# ------------------------------------------------------------------
def carpeta_del_programa():
    import sys
    if getattr(sys, "frozen", False):                 # .exe armado con PyInstaller
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def cargar_json(ruta, por_defecto):
    try:
        with open(ruta, encoding="utf-8") as f:
            datos = json.load(f)
    except (OSError, ValueError):
        datos = {}
    resultado = json.loads(json.dumps(por_defecto))
    for k, v in datos.items():
        if isinstance(v, dict) and isinstance(resultado.get(k), dict):
            resultado[k].update(v)
        else:
            resultado[k] = v
    return resultado


def guardar_json(ruta, datos):
    tmp = Path(str(ruta) + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(datos, f, ensure_ascii=False, indent=2, default=str)
    os.replace(tmp, ruta)


# ------------------------------------------------------------------
# Encontrar los archivos sincronizados por OneDrive
# ------------------------------------------------------------------
def _norm(texto):
    return unicodedata.normalize("NFKD", str(texto)).encode("ascii", "ignore").decode("ascii").casefold()


def raices_onedrive(inicio):
    """Carpetas donde OneDrive deja lo sincronizado (OneDrive - Empresa, Vitopel Argentina, etc.)."""
    inicio = Path(inicio)
    raices = []
    for p in sorted(inicio.iterdir()) if inicio.is_dir() else []:
        n = _norm(p.name)
        if p.is_dir() and not p.name.startswith(".") and ("onedrive" in n or "vitopel" in n or "sharepoint" in n):
            raices.append(p)
    return raices


def buscar_archivo(planilla, inicio, profundidad_max=9):
    """Ruta local de la planilla dentro de las carpetas de OneDrive, o None."""
    datos = PLANILLAS[planilla]
    objetivo, carpeta = _norm(datos["archivo"]), _norm(datos["carpeta"]) if datos["carpeta"] else None
    encontrados = []
    for raiz in raices_onedrive(inicio):
        base = len(raiz.parts)
        for actual, dirs, archivos in os.walk(raiz):
            if len(Path(actual).parts) - base >= profundidad_max:
                dirs[:] = []
            dirs[:] = [d for d in dirs if not d.startswith((".", "~"))]
            for nombre in archivos:
                if _norm(nombre) == objetivo and (carpeta is None or carpeta in _norm(actual)):
                    encontrados.append(Path(actual) / nombre)
    encontrados.sort(key=lambda p: p.stat().st_mtime if p.exists() else 0, reverse=True)
    return encontrados[0] if encontrados else None


def leer_copia(ruta, intentos=3, espera=2.0):
    """Lee una copia temporal del Excel (no falla si Excel lo tiene abierto o OneDrive lo está sincronizando)."""
    ultimo = None
    for _ in range(intentos):
        tmp = None
        try:
            fd, tmp = tempfile.mkstemp(suffix=".xlsx")
            os.close(fd)
            shutil.copyfile(ruta, tmp)
            with open(tmp, "rb") as f:
                return f.read()
        except OSError as e:
            ultimo = e
            time.sleep(espera)
        finally:
            if tmp:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
    raise OSError(f"No se pudo leer {ruta}: {ultimo}")


# ------------------------------------------------------------------
# Supabase (con el usuario de la persona, nunca con la clave secreta)
# ------------------------------------------------------------------
class ClienteSupabase:
    def __init__(self, url, clave_publica, email, obtener_contrasena, sesion_http=None):
        import requests
        self.url, self.clave, self.email = url.rstrip("/"), clave_publica, email
        self.obtener_contrasena = obtener_contrasena          # función que devuelve la contraseña (guardada o pedida)
        self.http = sesion_http or requests.Session()
        self.token = self.refresh = None
        self.vence = datetime.min

    def _post(self, ruta, cuerpo, token=None, params=None):
        import requests
        headers = {"apikey": self.clave, "Content-Type": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        try:
            r = self.http.post(f"{self.url}{ruta}", params=params, headers=headers,
                               data=json.dumps(cuerpo, default=str), timeout=60)
        except requests.RequestException as e:
            raise ErrorDeConexion(str(e)) from e
        return r

    def _guardar_sesion(self, r):
        datos = r.json()
        self.token, self.refresh = datos["access_token"], datos.get("refresh_token")
        self.vence = datetime.now() + timedelta(seconds=int(datos.get("expires_in", 3600)) - 120)

    def iniciar_sesion(self, forzar_contrasena=False):
        if self.refresh and not forzar_contrasena:
            r = self._post("/auth/v1/token", {"refresh_token": self.refresh}, params={"grant_type": "refresh_token"})
            if r.status_code == 200:
                self._guardar_sesion(r)
                return
        contrasena = self.obtener_contrasena(forzar_contrasena)
        if not contrasena:
            raise ErrorDeCredenciales("Falta la contraseña.")
        r = self._post("/auth/v1/token", {"email": self.email, "password": contrasena}, params={"grant_type": "password"})
        if r.status_code in (400, 401):
            raise ErrorDeCredenciales("El email o la contraseña no son correctos.")
        if r.status_code >= 500:
            raise ErrorDeConexion(f"Supabase respondió {r.status_code}.")
        r.raise_for_status()
        self._guardar_sesion(r)

    def rpc(self, funcion, parametros=None):
        if not self.token or datetime.now() >= self.vence:
            self.iniciar_sesion()
        r = self._post(f"/rest/v1/rpc/{funcion}", parametros or {}, token=self.token)
        if r.status_code == 401:                                 # sesión vencida: se renueva una vez
            self.iniciar_sesion()
            r = self._post(f"/rest/v1/rpc/{funcion}", parametros or {}, token=self.token)
        if r.status_code >= 500 or r.status_code == 429:
            raise ErrorDeConexion(f"Supabase respondió {r.status_code}.")
        if r.status_code >= 400:
            try:
                mensaje = r.json().get("message") or r.text
            except ValueError:
                mensaje = r.text
            raise RuntimeError(f"{funcion}: {mensaje}")
        return r.json() if r.content else None


# ------------------------------------------------------------------
# Cargador
# ------------------------------------------------------------------
class Cargador:
    """Revisa las dos planillas y sube lo que cambió. Guarda el estado en estado.json."""

    def __init__(self, config, cliente, ruta_estado, inicio_busqueda=None):
        self.config, self.cliente, self.ruta_estado = config, cliente, Path(ruta_estado)
        self.inicio_busqueda = inicio_busqueda or Path.home()
        self.estado = cargar_json(self.ruta_estado, {p: {} for p in PLANILLAS})
        self.mensaje = "Iniciando…"
        self.nombre_usuario = None

    # --- utilidades ---
    def ruta(self, planilla, buscar=True):
        configurada = (self.config.get("rutas") or {}).get(planilla)
        if configurada and Path(configurada).is_file():
            return Path(configurada)
        if not buscar:
            return None
        encontrada = buscar_archivo(planilla, self.inicio_busqueda)
        if encontrada:
            self.config.setdefault("rutas", {})[planilla] = str(encontrada)
            log.info("Encontré %s en %s", PLANILLAS[planilla]["nombre"], encontrada)
        return encontrada

    def _guardar_estado(self):
        guardar_json(self.ruta_estado, self.estado)

    def ultima_carga(self, planilla):
        e = self.estado.get(planilla) or {}
        return e.get("ultima_carga")

    def _quien(self):
        if not self.nombre_usuario:
            self.nombre_usuario = self.cliente.rpc("planillas_quien") or self.config.get("email")
        return f"{self.nombre_usuario} (automático)"

    # --- una vuelta ---
    def revisar_todo(self, forzar=False):
        resultados = {}
        for planilla in PLANILLAS:
            try:
                resultados[planilla] = self.revisar(planilla, forzar)
            except ErrorDeCredenciales:
                raise
            except ErrorDeConexion as e:
                self.mensaje = "Sin conexión: se reintenta en la próxima vuelta."
                log.warning("%s: sin conexión (%s)", PLANILLAS[planilla]["nombre"], e)
                resultados[planilla] = {"estado": "sin_conexion", "detalle": str(e)}
            except Exception as e:                     # un error en una planilla no frena la otra
                log.exception("%s: error", PLANILLAS[planilla]["nombre"])
                self.estado.setdefault(planilla, {})["ultimo_error"] = f"{datetime.now():%d/%m %H:%M} {e}"
                self._guardar_estado()
                resultados[planilla] = {"estado": "error", "detalle": str(e)}
        if all(r.get("estado") in ("igual", "subida") for r in resultados.values()):
            self.mensaje = "Todo al día."
        return resultados

    def revisar(self, planilla, forzar=False):
        nombre = PLANILLAS[planilla]["nombre"]
        ruta = self.ruta(planilla)
        if not ruta:
            self.mensaje = f"No encuentro «{PLANILLAS[planilla]['archivo']}». ¿Está sincronizada la carpeta con OneDrive?"
            return {"estado": "sin_archivo"}
        info = ruta.stat()
        guardado = self.estado.setdefault(planilla, {})
        firma = [info.st_mtime, info.st_size]
        if not forzar and guardado.get("firma") == firma:
            return {"estado": "igual"}
        contenido = leer_copia(ruta)
        h = A.huella(contenido)
        if not forzar and not guardado.get("hash"):      # programa recién instalado: ¿ya se subió esta versión?
            remota = self.cliente.rpc("planillas_ultima_carga", {"p_planilla": planilla}) or {}
            if remota.get("hash"):
                guardado["hash"] = remota["hash"]
                guardado["ultima_carga"] = remota.get("creado_en")
        if not forzar and guardado.get("hash") == h:
            guardado["firma"] = firma                    # OneDrive reescribió el archivo sin cambios
            self._guardar_estado()
            return {"estado": "igual"}
        log.info("%s cambió: subiendo…", nombre)
        self.mensaje = f"Subiendo {nombre}…"
        if planilla == A.PLANIFICACION:
            resultado = self._subir_planificacion(contenido, ruta.name, h)
        else:
            resultado = self._subir_productividad(contenido, ruta.name, h)
        guardado.update({"firma": firma, "hash": h, "ultima_carga": datetime.now().isoformat(timespec="seconds"),
                         "resultado": resultado, "ultimo_error": None})
        self._guardar_estado()
        log.info("%s subida: %s", nombre, json.dumps(resultado, ensure_ascii=False, default=str)[:500])
        return {"estado": "subida", "resultado": resultado}

    def _registrar(self, planilla, archivo, h, resultado):
        self.cliente.rpc("planillas_registrar_carga", {
            "p_planilla": planilla, "p_archivo": archivo, "p_hash": h, "p_resultado": resultado,
            "p_equipo": socket.gethostname()})

    def _subir_planificacion(self, contenido, archivo, h):
        fila = A.preparar_planificacion(contenido, archivo, self._quien())
        self.cliente.rpc("planillas_publicar_planificacion", {"p": fila})
        resultado = {"pedidos": fila["resumen"]["pedidos"], "desarrollos": fila["resumen"]["desarrollos"],
                     "avisos": fila["resumen"]["avisos"]}
        self._registrar(A.PLANIFICACION, archivo, h, resultado)
        return resultado

    def _subir_productividad(self, contenido, archivo, h):
        renglones, desde, hasta = A.rango_productividad(contenido)
        if not desde:
            raise ValueError("La planilla de productividad no tiene turnos con fecha.")
        existentes = self.cliente.rpc("planillas_turnos_existentes", {
            "p_desde": (desde - timedelta(days=1)).isoformat(), "p_hasta": (hasta + timedelta(days=1)).isoformat()}) or []
        categorias = self.cliente.rpc("planillas_categorias_falla") or {}
        plan = A.planificar_productividad(contenido, existentes, categorias, self._quien(), renglones=renglones)
        guardados, fallas = 0, []
        for op in plan["operaciones"]:
            if op["accion"] == "igual":
                continue
            try:
                self.cliente.rpc("planillas_guardar_turno", {"p": op["payload"]})
                guardados += 1
            except ErrorDeConexion:
                raise                                   # sin internet: se reintenta todo en la próxima vuelta
            except Exception as e:
                fallas.append({"donde": op["donde"], "accion": op["accion"], "error": str(e)[:200]})
        resultado = A.resumen_resultado(plan, guardados, fallas)
        self._registrar(A.PRODUCTIVIDAD, archivo, h, resultado)
        return resultado


def autoprueba():
    """Prueba rápida sin internet (la usa el armado del .exe): lee una planilla de ejemplo con la lógica real."""
    import io
    from datetime import date, time as hora
    import openpyxl
    from database.productividad_planilla import COLUMNAS
    libro = openpyxl.Workbook()
    hoja = libro.active
    hoja.title = "Producción"
    hoja.append(COLUMNAS)
    ayer = date.today() - timedelta(days=1)
    fila = {"Día": datetime.combine(ayer, hora()), "No. OP": "1", "Operador": "Prueba", "Hora Inicio de Turno": hora(6),
            "Hora fin de Turno": hora(14), "Kilos Producidos": 100}
    hoja.append([fila.get(c) for c in COLUMNAS])
    buf = io.BytesIO()
    libro.save(buf)
    plan = A.planificar_productividad(buf.getvalue(), [])
    assert [o["accion"] for o in plan["operaciones"]] == ["crear"], plan
    return "OK"
