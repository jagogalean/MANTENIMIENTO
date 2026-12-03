"""Crea una carpeta tipo OneDrive con las dos planillas (y un Productividad.xlsx señuelo) para probar SubirPlanillas.ps1.
Uso: python tests/crear_planillas_prueba.py <perfil_de_usuario> [kg]"""
import os
import stat
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path

import openpyxl

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from database.productividad_planilla import COLUMNAS  # noqa: E402


def productividad(ruta, kg):
    libro = openpyxl.Workbook()
    hoja = libro.active
    hoja.title = "Producción"
    hoja.append(COLUMNAS)
    fila = {"Día": datetime.combine(date.today() - timedelta(days=1), time()), "No. OP": "1", "Operador": "Prueba",
            "Hora Inicio de Turno": time(6), "Hora fin de Turno": time(14), "Kilos Producidos": kg}
    hoja.append([fila.get(c) for c in COLUMNAS])
    ruta.parent.mkdir(parents=True, exist_ok=True)
    libro.save(ruta)


def planificacion(ruta):
    libro = openpyxl.Workbook()
    libro.active.title = "PEDIDOS"
    libro.active.append(["Cliente", "Kg solicitados"])
    libro.active.append(["Acme", 1500])
    ruta.parent.mkdir(parents=True, exist_ok=True)
    libro.save(ruta)


if __name__ == "__main__":
    perfil, kg = Path(sys.argv[1]), float(sys.argv[2]) if len(sys.argv) > 2 else 1000
    od = perfil / "Vitopel Argentina"
    productividad(od / "Stargaze-Operaciones - Operaciones - VPY" / "Planificación" / "PRODUCCION Y PLANIFICACION" / "Productividad.xlsx", kg)
    if len(sys.argv) <= 2:
        plan = od / "VitopelPY - General" / "Planilla de Planificación de la Producción.xlsx"
        planificacion(plan)
        os.chmod(plan, stat.S_IREAD)  # compartida sin permiso de edicion: OneDrive la deja de solo lectura
        productividad(perfil / "OneDrive - Vitopel" / "Viejos" / "Productividad.xlsx", 1)        # señuelo: otra carpeta
    print("Planillas de prueba creadas en", perfil)
