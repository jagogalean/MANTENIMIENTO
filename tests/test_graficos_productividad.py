"""Tests del resumen mensual de productividad y del formato de números de los gráficos."""
from datetime import datetime

from database import productividad_logica as P


def _tramo(mes, kg, setup, refile, rech, setups):
    return {"inicio": datetime(2026, mes, 10, 6), "setups": setups,
            "calculo": {"kg": kg, "scrap_total": setup + refile + rech, "scrap_setup": setup,
                        "scrap_refile": refile, "kg_rechazados": rech}}


def test_resumen_por_mes_suma_y_ordena():
    enr = [_tramo(10, 1000, 300, 50, 10, [{"tipo": "Arranque", "scrap_kg": 300}]),
           _tramo(9, 500, 100, 0, 0, [{"tipo": "Salida", "scrap_kg": 60}, {"tipo": None, "scrap_kg": 40}]),
           _tramo(10, 2000, 0, 50, 0, [{"tipo": "Arranque", "scrap_kg": 0}])]
    filas = P.resumen_por_mes(enr)
    assert [f["mes"] for f in filas] == ["2026-09", "2026-10"]
    octubre = filas[1]
    assert octubre["kg"] == 3000 and octubre["scrap_total"] == 410 and octubre["scrap_refile"] == 100
    assert octubre["setups"] == {"Arranque": 2}
    assert round(octubre["pct_scrap"], 2) == round(410 / 3410 * 100, 2)
    assert filas[0]["setups"] == {"Salida": 1, "(sin tipo)": 1}


def test_numero_formato_paraguay():
    import pytest
    G = pytest.importorskip("views.graficos")
    assert G.numero(1234567) == "1.234.567"
    assert G.numero(1234.56, 1) == "1.234,6"
    assert G.numero(None) == "—"
    assert G._mes_largo("2026-10") == "octubre 26"
