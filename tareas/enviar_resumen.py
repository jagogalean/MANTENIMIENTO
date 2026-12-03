"""
Envía el resumen diario de mantenimiento por correo.

Lo corre GitHub Actions de lunes a sábado a las 7:00 (ver .github/workflows/resumen_diario.yml).
Lee la configuración de variables de entorno (en GitHub: Settings → Secrets and variables → Actions):

    SUPABASE_URL, SUPABASE_KEY        la misma URL y clave secreta que usa la app
    SMTP_USER, SMTP_PASSWORD          la cuenta de Gmail con la que la app ya manda correos
    APP_BASE_URL                      (opcional) dirección de la app, para el botón «Abrir la app»

Para ver el resumen sin mandarlo:  python -m tareas.enviar_resumen --vista-previa
"""
import os
import sys

from supabase import create_client

from database import resumen_diario as R


def main():
    url, clave = os.environ.get("SUPABASE_URL"), os.environ.get("SUPABASE_KEY")
    if not url or not clave:
        sys.exit("Faltan SUPABASE_URL y/o SUPABASE_KEY.")
    cliente = create_client(url, clave)
    try:                                   # primero, las planillas que llegaron de logística (para que el resumen esté al día)
        from database import planillas_entrantes
        planillas_entrantes.procesar(cliente)
    except Exception as e:
        print(f"No se pudieron procesar las planillas recibidas: {e}")
    datos = R.leer_datos(cliente)
    asunto, html_cuerpo, texto = R.armar_resumen(datos, R.ahora_paraguay(), os.environ.get("APP_BASE_URL") or None)
    if "--vista-previa" in sys.argv:
        print(asunto, "\n", texto, sep="\n")
        return
    para = R.DESTINATARIOS
    R.enviar(asunto, html_cuerpo, texto, para, {
        "user": os.environ.get("SMTP_USER"), "password": os.environ.get("SMTP_PASSWORD"),
        "host": os.environ.get("SMTP_HOST"), "port": os.environ.get("SMTP_PORT"),
    })
    print(f"Resumen enviado a {len(para)} destinatario(s): {asunto}")


if __name__ == "__main__":
    main()
