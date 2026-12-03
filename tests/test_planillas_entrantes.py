"""Tests de la recepción de planillas del script de PowerShell (database/planillas_entrantes.py)."""
from tests.fake_supabase import FakeSupabase
from tests.test_cargador import guardar_planificacion, guardar_productividad

from database import planillas_entrantes as R


def _recibir(db, tmp_path, ruta, crear, **kw):
    archivo = tmp_path / ruta.replace("/", "_")
    crear(archivo, **kw)
    db.archivos[("planillas-entrantes", ruta)] = archivo.read_bytes()
    db.duenos[("planillas-entrantes", ruta)] = "Luis Caballero"


def test_procesa_lo_recibido_y_lo_borra(tmp_path):
    db = FakeSupabase()
    _recibir(db, tmp_path, "planificacion/20261203T150000__Planilla de Planificación de la Producción.xlsx", guardar_planificacion)
    _recibir(db, tmp_path, "productividad/20261203T150000__Productividad.xlsx", guardar_productividad, kg=900)
    _recibir(db, tmp_path, "productividad/20261203T151500__Productividad.xlsx", guardar_productividad, kg=1000)
    r = R.procesar(db)
    assert r["planificacion"]["estado"] == "subida" and r["planificacion"]["archivo"].startswith("Planilla de Planificación")
    assert r["productividad"]["estado"] == "subida" and r["productividad"]["resultado"]["creados"] == 2
    assert {t["kg_producidos"] for t in db.tablas["prod_turnos"]} == {1000}        # se usó el archivo más nuevo
    assert db.tablas["produccion_planillas"][0]["cargado_por"] == "Luis Caballero (automático)"
    assert {c["cargado_por"] for c in db.tablas["cargas_automaticas"]} == {"Luis Caballero"}
    assert not [k for k in db.archivos if k[0] == "planillas-entrantes"]             # se borraron los recibidos


def test_mismo_contenido_no_se_vuelve_a_procesar(tmp_path):
    db = FakeSupabase()
    _recibir(db, tmp_path, "planificacion/20261203T150000__Plan.xlsx", guardar_planificacion)
    R.procesar(db)
    _recibir(db, tmp_path, "planificacion/20261203T160000__Plan.xlsx", guardar_planificacion)
    r = R.procesar(db)
    assert r["planificacion"]["estado"] == "igual" and len(db.tablas["produccion_planillas"]) == 1


def test_archivo_que_no_es_la_planilla_se_registra_y_se_descarta(tmp_path):
    db = FakeSupabase()
    db.archivos[("planillas-entrantes", "productividad/20261203T150000__Productividad.xlsx")] = b"no es un excel"
    r = R.procesar(db)
    assert r["productividad"]["estado"] == "error"
    assert db.tablas["cargas_automaticas"][0]["resultado"]["errores"] == 1
    assert not db.archivos


def test_sin_nada_recibido():
    assert R.procesar(FakeSupabase()) == {}
