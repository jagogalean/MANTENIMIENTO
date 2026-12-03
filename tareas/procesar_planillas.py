"""
Procesa las planillas que subió el script de PowerShell de la PC de logística (carpeta «planillas-entrantes»).

Lo corre GitHub Actions cada 10 minutos (.github/workflows/procesar_planillas.yml), con los secrets
SUPABASE_URL y SUPABASE_KEY (la clave secreta, la misma de la app). La app también lo hace al abrirse.
"""
import json
import os
import sys

from supabase import create_client

from database import planillas_entrantes


def main():
    url, clave = os.environ.get("SUPABASE_URL"), os.environ.get("SUPABASE_KEY")
    if not url or not clave:
        sys.exit("Faltan SUPABASE_URL y/o SUPABASE_KEY.")
    resultado = planillas_entrantes.procesar(create_client(url, clave))
    print(json.dumps(resultado, ensure_ascii=False, indent=2, default=str) if resultado else "No hay planillas nuevas.")
    if any(r.get("estado") == "reintentar" for r in resultado.values()):
        sys.exit(1)                     # queda marcado en Actions; se reintenta en la próxima vuelta


if __name__ == "__main__":
    main()
