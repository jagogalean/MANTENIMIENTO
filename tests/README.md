# Tests

Corren sin tocar la base real: las pantallas usan una base en memoria (`fake_supabase.py`).

    pip install -r requirements.txt pytest
    python -m pytest -q

- `test_indicadores.py`: disponibilidad, MTBF, MTTR y costos.
- `test_ot_etapas.py`: reglas de las etapas de la OT, parada y WhatsApp.
- `test_pantallas.py`: recorre las pantallas como el coordinador y gerencia
  (crear OT, repararla, pasarla a un tercero, cotizar, aprobar, facturar y cerrar).
