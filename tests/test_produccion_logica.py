"""Lectura de la planilla para Ventas: la Planificación y la PROGRAMACIÓN EXTRUSIÓN (de donde sale)."""
import io
from datetime import datetime

import openpyxl

from database import produccion_logica as L

PEDIDO = ["Fecha de ingreso del pedido", "Fecha planificada de inicio", "Fecha planificada de fin", "Fecha de finalización real",
          "Proceso", "N°  OC", "FAMILIA", "Codigo", "OP", "Cliente", "FAMILIA", "Referencia", "KG Solicitado", "Total KG Producido",
          "Saldo Pendiente a Producir", "KG Entregado al cliente", "Saldo Prod. disponible para entrega", "NUMERO DE REMISION",
          "Estado de entrega", "RECETA ACTUAL", "MAQUINA"]
DESARROLLOS = ["Fecha de ingreso del pedido", "Cliente", "Fecha planificada de inicio", "Fecha planificada de finalización",
               "Fecha de finalización real", "Proceso", "N°  OC", "Codigo", "Referencia", "KG Solicitado", "Total KG Producido",
               "Diferencia de KG Solicitado/Producido", "KG Entregado al cliente", "Diferencia de KG entregado/producido", "RECETA RFH"]


def _libro(hojas):
    libro = openpyxl.Workbook()
    libro.remove(libro.active)
    for titulo, filas in hojas.items():
        hoja = libro.create_sheet(titulo)
        for f in filas:
            hoja.append(f)
    b = io.BytesIO()
    libro.save(b)
    return b.getvalue()


def _fila(columnas, **valores):
    return [valores.get(c) for c in columnas]


def test_programacion_extrusion_se_lee_como_la_planificacion():
    pedido = _fila(PEDIDO, **{"Cliente": "MEGAPACK", "N°  OC": 1744, "Codigo": "BLB29EibM", "KG Solicitado": 2000,
                              "Total KG Producido": 500, "Proceso": "Pendiente", "RECETA ACTUAL": "R9-0033",
                              "Fecha planificada de inicio": datetime(2026, 11, 27, 19)})
    desarrollo = _fila(DESARROLLOS, **{"Cliente": "RAVI", "Codigo": "BLB16EidE-S", "KG Solicitado": 45, "Proceso": "PENDIENTE"})
    contenido = _libro({"RESUMEN": [["x"]], "PEDIDO": [PEDIDO, pedido, [None] * len(PEDIDO)],
                        "DESARROLLOS COMERCIALES": [DESARROLLOS, desarrollo], "PEDIDO PP": [["CLIENTE"], ["PLASTIFLEX"]]})
    datos = L.leer_planilla(contenido)
    assert datos["pedidos"]["columnas"] == [
        "Cliente", "N°  OC", "KG Solicitado", "Total KG Producido", "Saldo Pendiente a Producir", "KG Entregado al cliente",
        "Saldo Prod. disponible para entrega", "Estado de entrega", "Codigo", "Referencia", "Fecha planificada de inicio",
        "Fecha planificada de fin", "Fecha de finalización real", "Proceso", "OP", "MAQUINA"]
    assert datos["pedidos"]["filas"] == [{
        "Cliente": "MEGAPACK", "N°  OC": 1744, "KG Solicitado": 2000, "Total KG Producido": 500, "Saldo Pendiente a Producir": None,
        "KG Entregado al cliente": None, "Saldo Prod. disponible para entrega": None, "Estado de entrega": None, "Codigo": "BLB29EibM",
        "Referencia": None, "Fecha planificada de inicio": "2026-11-27T19:00:00", "Fecha planificada de fin": None,
        "Fecha de finalización real": None, "Proceso": "Pendiente", "OP": None, "MAQUINA": None}]
    assert "RECETA RFH" not in datos["desarrollos"]["columnas"]
    assert datos["desarrollos"]["columnas"][:2] == ["Cliente", "N°  OC"]
    assert [f["Cliente"] for f in datos["desarrollos"]["filas"]] == ["RAVI"]
    assert datos["avisos"] == []


def test_planificacion_conserva_todas_sus_columnas():
    columnas = ["Cliente", "N°  OC", "KG Solicitado", "Total KG Producido", "Nota"]
    contenido = _libro({"PEDIDOS": [columnas, ["ACME", 1, 100, 50, "urgente"]]})
    datos = L.leer_planilla(contenido)
    assert datos["pedidos"]["columnas"] == columnas
    assert datos["pedidos"]["filas"][0]["Nota"] == "urgente"
    assert datos["avisos"] == ["No se encontró la hoja «DESARROLLOS»: esa parte queda vacía."]
