"""Crea icono.ico para el .exe (mismo dibujo que el ícono de la bandeja). Lo usa el armado en GitHub."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from cargador.carga_planillas import COLORES, imagen      # noqa: E402

imagen(COLORES["ok"]).save(Path(__file__).with_name("icono.ico"), sizes=[(16, 16), (32, 32), (48, 48), (64, 64)])
