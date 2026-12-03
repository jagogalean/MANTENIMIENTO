"""
CargaPlanillas: sube solas a la app MANTENIMIENTO las planillas de producción cada vez que se guardan.

Corre en segundo plano con un ícono junto al reloj de Windows:
  · verde = todo al día · amarillo = subiendo · rojo = hay un problema (pasá el mouse por encima para ver cuál).
Menú del ícono: Subir ahora · últimas cargas · Ver registro · Cambiar contraseña · Iniciar con Windows · Salir.

Uso:
    CargaPlanillas.exe               normal (con ícono)
    CargaPlanillas.exe --una-vez     revisa y sube una sola vez, sin ícono (para probar)
    CargaPlanillas.exe --autoprueba  prueba interna sin internet (la usa el armado del .exe)
"""
import logging
import os
import socket
import sys
import threading
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path

if getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(sys.executable).resolve().parent))
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))     # para encontrar el paquete «database»

from cargador import nucleo as N                    # noqa: E402

APP = "CargaPlanillas"
CARPETA = N.carpeta_del_programa()
RUTA_CONFIG, RUTA_ESTADO, RUTA_LOG = CARPETA / "config.json", CARPETA / "estado.json", CARPETA / "carga_planillas.log"
PUERTO_UNICO = 47613                                 # evita que queden dos copias corriendo
log = logging.getLogger("carga_planillas")


def configurar_log():
    manejador = RotatingFileHandler(RUTA_LOG, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    manejador.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%d/%m/%Y %H:%M:%S"))
    raiz = logging.getLogger()
    raiz.setLevel(logging.INFO)
    raiz.addHandler(manejador)
    if not getattr(sys, "frozen", False):
        raiz.addHandler(logging.StreamHandler())


# ------------------------------------------------------------------
# Contraseña: se guarda solo en esta PC (Administrador de credenciales de Windows)
# ------------------------------------------------------------------
def pedir_contrasena(email, motivo=""):
    import tkinter as tk
    from tkinter import simpledialog
    raiz = tk.Tk()
    raiz.withdraw()
    raiz.attributes("-topmost", True)
    texto = (motivo + "\n\n" if motivo else "") + f"Contraseña de la app MANTENIMIENTO para\n{email}:"
    valor = simpledialog.askstring("CargaPlanillas", texto, show="•", parent=raiz)
    raiz.destroy()
    return valor


def obtener_contrasena_factory(email):
    def obtener(forzar=False, motivo=""):
        import keyring
        guardada = None if forzar else keyring.get_password(APP, email)
        if guardada:
            return guardada
        nueva = pedir_contrasena(email, motivo or ("La contraseña guardada no funcionó." if forzar else ""))
        if nueva:
            keyring.set_password(APP, email, nueva)
        return nueva
    return obtener


# ------------------------------------------------------------------
# Iniciar con Windows (clave «Run» del usuario: no hace falta ser administrador)
# ------------------------------------------------------------------
RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"


def arranca_con_windows():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN) as k:
            winreg.QueryValueEx(k, APP)
            return True
    except (OSError, ImportError):
        return False


def cambiar_arranque(activar):
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN, 0, winreg.KEY_SET_VALUE) as k:
        if activar:
            winreg.SetValueEx(k, APP, 0, winreg.REG_SZ, f'"{sys.executable}"')
        else:
            try:
                winreg.DeleteValue(k, APP)
            except OSError:
                pass


# ------------------------------------------------------------------
# Ícono
# ------------------------------------------------------------------
def imagen(color):
    from PIL import Image, ImageDraw
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((6, 4, 58, 60), radius=8, fill="#0E5A75")
    for y in (18, 30, 42):
        d.rectangle((16, y, 48, y + 4), fill="#FFFFFF")
    d.ellipse((38, 38, 62, 62), fill=color, outline="#FFFFFF", width=3)
    return img


COLORES = {"ok": "#1E9E4A", "trabajando": "#F2A600", "error": "#D93025"}


class Aplicacion:
    def __init__(self):
        self.config = N.cargar_json(RUTA_CONFIG, N.CONFIG_POR_DEFECTO)
        N.guardar_json(RUTA_CONFIG, self.config)                          # deja el config.json para editar a mano
        self.obtener = obtener_contrasena_factory(self.config["email"])
        self.cliente = N.ClienteSupabase(self.config["supabase_url"], self.config["clave_publica"], self.config["email"],
                                         self.obtener)
        self.cargador = N.Cargador(self.config, self.cliente, RUTA_ESTADO)
        self.icono = None
        self.despertar = threading.Event()
        self.forzar = False
        self.salir = False
        self.situacion = "trabajando"
        self.credenciales_malas = False          # si la contraseña falla, no se insiste hasta que la cambien

    # --- vueltas ---
    def vuelta(self):
        if self.credenciales_malas:
            return
        self.poner("trabajando")
        try:
            resultados = self.cargador.revisar_todo(forzar=self.forzar)
        except N.ErrorDeCredenciales as e:
            log.warning("Credenciales: %s", e)
            try:                                     # se pide la contraseña UNA vez; si tampoco sirve, se espera
                self.cliente.iniciar_sesion(forzar_contrasena=True)
                resultados = self.cargador.revisar_todo(forzar=self.forzar)
            except N.ErrorDeCredenciales:
                self.credenciales_malas = True
                self.cargador.mensaje = "La contraseña no es correcta: tocá «Cambiar contraseña»."
                self.poner("error")
                return
        finally:
            self.forzar = False
        N.guardar_json(RUTA_CONFIG, self.config)                          # guarda las rutas encontradas
        hay_error = any(r.get("estado") in ("error", "sin_archivo", "sin_conexion") for r in resultados.values())
        if not hay_error:
            self.cargador.mensaje = "Todo al día."
        self.poner("error" if hay_error else "ok")

    def bucle(self):
        while not self.salir:
            try:
                self.vuelta()
            except Exception:
                log.exception("Error inesperado")
                self.poner("error")
            self.despertar.wait(max(30, int(self.config.get("intervalo_segundos") or 90)))
            self.despertar.clear()

    # --- ícono ---
    def poner(self, situacion):
        self.situacion = situacion
        if self.icono:
            self.icono.icon = imagen(COLORES[situacion])
            self.icono.title = f"CargaPlanillas · {self.cargador.mensaje}"[:127]
            self.icono.update_menu()

    def texto_ultima(self, planilla):
        def texto(_item):
            e = self.cargador.estado.get(planilla) or {}
            cuando = e.get("ultima_carga")
            try:
                cuando = datetime.fromisoformat(str(cuando)).strftime("%d/%m/%Y %H:%M") if cuando else "todavía no"
            except ValueError:
                pass
            error = " ⚠" if e.get("ultimo_error") else ""
            return f"{N.PLANILLAS[planilla]['nombre']}: {cuando}{error}"
        return texto

    def subir_ahora(self, *_):
        self.forzar = True
        self.despertar.set()

    def ver_log(self, *_):
        os.startfile(RUTA_LOG)                                            # abre el registro con el Bloc de notas

    def abrir_config(self, *_):
        os.startfile(RUTA_CONFIG)

    def cambiar_contrasena(self, *_):
        def tarea():
            try:
                self.cliente.token = self.cliente.refresh = None
                self.cliente.obtener_contrasena = lambda forzar=False: self.obtener(True, "Escribí la contraseña nueva.")
                self.cliente.iniciar_sesion(forzar_contrasena=True)
                self.cargador.mensaje = "Contraseña actualizada."
                self.credenciales_malas = False
                self.poner("ok")
            except Exception as e:
                log.warning("No se pudo cambiar la contraseña: %s", e)
                self.cargador.mensaje = "La contraseña no es correcta."
                self.poner("error")
            finally:
                self.cliente.obtener_contrasena = self.obtener
            self.despertar.set()
        threading.Thread(target=tarea, daemon=True).start()

    def alternar_arranque(self, *_):
        cambiar_arranque(not arranca_con_windows())

    def terminar(self, icono, *_):
        self.salir = True
        self.despertar.set()
        icono.stop()

    def correr(self):
        import pystray
        menu = pystray.Menu(
            pystray.MenuItem(lambda _i: self.cargador.mensaje, None, enabled=False),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Subir ahora", self.subir_ahora, default=True),
            pystray.MenuItem(self.texto_ultima(N.A.PLANIFICACION), None, enabled=False),
            pystray.MenuItem(self.texto_ultima(N.A.PRODUCTIVIDAD), None, enabled=False),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Ver registro", self.ver_log),
            pystray.MenuItem("Abrir configuración", self.abrir_config),
            pystray.MenuItem("Cambiar contraseña", self.cambiar_contrasena),
            pystray.MenuItem("Iniciar con Windows", self.alternar_arranque, checked=lambda _i: arranca_con_windows()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Salir", self.terminar),
        )
        self.icono = pystray.Icon(APP, imagen(COLORES["trabajando"]), "CargaPlanillas", menu)
        if not self.config.get("arranque_configurado"):                   # la primera vez queda arrancando con Windows
            try:
                cambiar_arranque(True)
            except OSError:
                log.warning("No se pudo configurar el inicio con Windows.")
            self.config["arranque_configurado"] = True
        threading.Thread(target=self.bucle, daemon=True).start()
        self.icono.run()


def una_sola_copia():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", PUERTO_UNICO))
        return s
    except OSError:
        return None


def main():
    if "--autoprueba" in sys.argv:
        salida = CARPETA / "autoprueba.txt"
        try:
            resultado = N.autoprueba()
            import keyring, pystray, PIL, openpyxl, requests     # noqa: F401,E401 (todo lo que el .exe necesita está adentro)
            salida.write_text(resultado, encoding="utf-8")
            return 0
        except Exception as e:
            salida.write_text(f"ERROR: {type(e).__name__}: {e}", encoding="utf-8")
            return 1
    configurar_log()
    candado = una_sola_copia()
    if candado is None:
        log.info("Ya hay una copia de CargaPlanillas abierta.")
        return 0
    log.info("CargaPlanillas iniciado en %s", socket.gethostname())
    app = Aplicacion()
    if "--una-vez" in sys.argv:
        app.forzar = "--forzar" in sys.argv
        app.vuelta()
        print(app.cargador.mensaje)
        return 0
    app.correr()
    return 0


if __name__ == "__main__":
    sys.exit(main())
