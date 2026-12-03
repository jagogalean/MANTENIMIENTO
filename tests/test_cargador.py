"""Tests del programa CargaPlanillas (cargador/nucleo.py) con un Supabase simulado y una carpeta de OneDrive de prueba."""
import io
import json
from datetime import datetime, time, timedelta
from urllib.parse import urlparse

import openpyxl
import pytest

from cargador import nucleo as N
from database import productividad_logica as P
from database.productividad_planilla import COLUMNAS

AYER = P.hoy_paraguay() - timedelta(days=1)


# ------------------------------------------------------------------
# Supabase simulado (mismas reglas: contraseña, sesión y funciones)
# ------------------------------------------------------------------
class Resp:
    def __init__(self, status, datos=None):
        self.status_code, self._datos = status, datos
        self.content = b"" if datos is None else json.dumps(datos).encode()
        self.text = self.content.decode()

    def json(self):
        return self._datos

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)


class SupabaseSimulado:
    def __init__(self, contrasena="secreta"):
        self.contrasena, self.sin_internet = contrasena, False
        self.turnos, self.planillas, self.cargas, self.llamadas = [], [], [], []

    def post(self, url, params=None, headers=None, data=None, timeout=None):
        import requests
        if self.sin_internet:
            raise requests.ConnectionError("sin internet")
        assert headers["apikey"].startswith("sb_publishable_")          # nunca la clave secreta
        cuerpo, ruta = json.loads(data or "{}"), urlparse(url).path
        if ruta == "/auth/v1/token":
            if params["grant_type"] == "password":
                if cuerpo.get("password") != self.contrasena:
                    return Resp(400, {"error": "invalid_grant"})
                return Resp(200, {"access_token": "T", "refresh_token": "R", "expires_in": 3600})
            return Resp(200, {"access_token": "T2", "refresh_token": "R2", "expires_in": 3600})
        assert headers.get("Authorization", "").startswith("Bearer T")      # siempre con la sesión de Luis
        funcion = ruta.rsplit("/", 1)[1]
        self.llamadas.append(funcion)
        return Resp(200, getattr(self, funcion)(**cuerpo))

    def planillas_quien(self):
        return "Luis Caballero"

    def planillas_categorias_falla(self):
        return {}

    def planillas_turnos_existentes(self, p_desde, p_hasta):
        return [t for t in self.turnos if p_desde <= t["fecha"] <= p_hasta]

    def planillas_guardar_turno(self, p):
        if p.get("id"):
            t = next(t for t in self.turnos if t["id"] == p["id"])
        else:
            t = {"id": len(self.turnos) + 1}
            self.turnos.append(t)
        t.update(p, id=t["id"])
        return t["id"]

    def planillas_publicar_planificacion(self, p):
        self.planillas.append(p)
        return len(self.planillas)

    def planillas_registrar_carga(self, p_planilla, p_archivo, p_hash, p_resultado, p_equipo):
        self.cargas.append({"planilla": p_planilla, "archivo": p_archivo, "hash": p_hash, "resultado": p_resultado,
                            "creado_en": datetime.now().isoformat()})
        return len(self.cargas)

    def planillas_ultima_carga(self, p_planilla):
        return next((c for c in reversed(self.cargas) if c["planilla"] == p_planilla), None)


# ------------------------------------------------------------------
# Planillas de prueba en una carpeta tipo OneDrive
# ------------------------------------------------------------------
def guardar_productividad(ruta, kg=1000):
    libro = openpyxl.Workbook()
    hoja = libro.active
    hoja.title = "Producción"
    hoja.append(COLUMNAS)
    for operador, ini, fin in (("Juan Benítez", time(6), time(14)), ("Carlos Duarte", time(14), time(22))):
        fila = {"Día": datetime.combine(AYER, time()), "No. OP": "4501", "Operador": operador,
                "Hora Inicio de Turno": ini, "Hora fin de Turno": fin, "Kilos Producidos": kg}
        hoja.append([fila.get(c) for c in COLUMNAS])
    ruta.parent.mkdir(parents=True, exist_ok=True)
    libro.save(ruta)


def guardar_planificacion(ruta, cliente="Acme"):
    libro = openpyxl.Workbook()
    hoja = libro.active
    hoja.title = "PEDIDOS"
    hoja.append(["Cliente", "Kg solicitados"])
    hoja.append([cliente, 1500])
    libro.create_sheet("DESARROLLOS").append(["Cliente"])
    ruta.parent.mkdir(parents=True, exist_ok=True)
    libro.save(ruta)


@pytest.fixture
def entorno(tmp_path):
    casa = tmp_path / "Usuarios" / "lcaballero"
    od = casa / "Vitopel Argentina"
    planif = od / "VitopelPY - Documentos compartidos" / "General" / "Planilla de Planificación de la Producción.xlsx"
    produc = od / "Operaciones - VPY" / "Planificación" / "PRODUCCION Y PLANIFICACION" / "Productividad.xlsx"
    otra = casa / "OneDrive - Vitopel" / "Viejos" / "Productividad.xlsx"           # mismo nombre, otra carpeta: se ignora
    guardar_planificacion(planif)
    guardar_productividad(produc)
    guardar_productividad(otra, kg=1)
    supa = SupabaseSimulado()
    pedidas = []

    def contrasena(forzar=False):
        pedidas.append(forzar)
        return "secreta"
    config = N.cargar_json(tmp_path / "config.json", N.CONFIG_POR_DEFECTO)
    cliente = N.ClienteSupabase(config["supabase_url"], config["clave_publica"], config["email"], contrasena, sesion_http=supa)
    cargador = N.Cargador(config, cliente, tmp_path / "estado.json", inicio_busqueda=casa)
    return {"casa": casa, "planif": planif, "produc": produc, "supa": supa, "cargador": cargador, "pedidas": pedidas}


def test_encuentra_los_archivos_en_onedrive(entorno):
    assert N.buscar_archivo("planificacion", entorno["casa"]) == entorno["planif"]
    assert N.buscar_archivo("productividad", entorno["casa"]) == entorno["produc"]     # no la de «Viejos»


def test_primera_vuelta_sube_las_dos_y_la_segunda_no_repite(entorno):
    supa, c = entorno["supa"], entorno["cargador"]
    r = c.revisar_todo()
    assert {k: v["estado"] for k, v in r.items()} == {"planificacion": "subida", "productividad": "subida"}
    assert len(supa.planillas) == 1 and supa.planillas[0]["cargado_por"] == "Luis Caballero (automático)"
    assert len(supa.turnos) == 2 and all(t["excel_hash"] for t in supa.turnos)
    assert r["productividad"]["resultado"]["creados"] == 2 and len(supa.cargas) == 2
    assert entorno["pedidas"] == [False]                                    # la contraseña se pidió una sola vez
    llamadas = len(supa.llamadas)
    r = c.revisar_todo()
    assert {v["estado"] for v in r.values()} == {"igual"} and len(supa.llamadas) == llamadas   # ni siquiera consulta


def test_un_cambio_en_el_excel_actualiza_solo_lo_que_cambio(entorno):
    supa, c = entorno["supa"], entorno["cargador"]
    c.revisar_todo()
    guardar_productividad(entorno["produc"], kg=1250)                       # Luis corrige los kilos y guarda
    r = c.revisar_todo()
    assert r["planificacion"]["estado"] == "igual"
    res = r["productividad"]["resultado"]
    assert (res["creados"], res["actualizados"], res["sin_cambios"]) == (0, 2, 0)
    assert len(supa.turnos) == 2 and {t["kg_producidos"] for t in supa.turnos} == {1250}


def test_reinstalado_no_vuelve_a_publicar_la_misma_planificacion(entorno, tmp_path):
    supa, c = entorno["supa"], entorno["cargador"]
    c.revisar_todo()
    nuevo = N.Cargador(c.config, c.cliente, tmp_path / "estado_nuevo.json", inicio_busqueda=entorno["casa"])
    r = nuevo.revisar_todo()
    assert r["planificacion"]["estado"] == "igual" and len(supa.planillas) == 1


def test_sin_internet_reintenta_en_la_proxima_vuelta(entorno):
    supa, c = entorno["supa"], entorno["cargador"]
    supa.sin_internet = True
    r = c.revisar_todo()
    assert {v["estado"] for v in r.values()} == {"sin_conexion"} and "Sin conexión" in c.mensaje
    supa.sin_internet = False
    r = c.revisar_todo()
    assert {v["estado"] for v in r.values()} == {"subida"}


def test_contrasena_incorrecta(entorno):
    entorno["supa"].contrasena = "otra"
    with pytest.raises(N.ErrorDeCredenciales):
        entorno["cargador"].revisar_todo()


def test_sin_archivo_avisa(entorno, tmp_path):
    c = N.Cargador(dict(N.CONFIG_POR_DEFECTO, rutas={}), entorno["cargador"].cliente, tmp_path / "e.json",
                   inicio_busqueda=tmp_path / "vacia")
    r = c.revisar_todo()
    assert r["planificacion"]["estado"] == "sin_archivo" and "No encuentro" in c.mensaje


def test_autoprueba():
    assert N.autoprueba() == "OK"
