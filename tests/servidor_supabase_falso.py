"""
Supabase simulado para probar SubirPlanillas.ps1 en Windows (GitHub Actions).
Exige clave pública + contraseña «secreta» para entrar y la sesión para subir. Guarda lo subido en una carpeta.
Uso: python tests/servidor_supabase_falso.py <carpeta_recibidos> [puerto]
"""
import json
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

CARPETA = Path(sys.argv[1])
CARPETA.mkdir(parents=True, exist_ok=True)


class Manejador(BaseHTTPRequestHandler):
    def _responder(self, codigo, datos):
        cuerpo = json.dumps(datos).encode()
        self.send_response(codigo)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(cuerpo)))
        self.end_headers()
        self.wfile.write(cuerpo)

    def do_POST(self):
        largo = int(self.headers.get("Content-Length") or 0)
        cuerpo = self.rfile.read(largo)
        url = urlparse(self.path)
        if not (self.headers.get("apikey") or "").startswith("sb_publishable_"):
            return self._responder(401, {"message": "falta la clave pública"})
        if url.path == "/auth/v1/token":
            datos = json.loads(cuerpo or b"{}")
            if datos.get("password") != "secreta":
                return self._responder(400, {"error": "invalid_grant"})
            return self._responder(200, {"access_token": "T", "refresh_token": "R", "expires_in": 3600})
        prefijo = "/storage/v1/object/planillas-entrantes/"
        if url.path.startswith(prefijo):
            if self.headers.get("Authorization") != "Bearer T":
                return self._responder(401, {"message": "sin sesión"})
            nombre = unquote(url.path[len(prefijo):])
            destino = CARPETA / nombre.replace("/", "__CARPETA__")
            destino.write_bytes(cuerpo)
            return self._responder(200, {"Key": "planillas-entrantes/" + nombre})
        return self._responder(404, {"message": "no existe"})

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    HTTPServer(("127.0.0.1", int(sys.argv[2]) if len(sys.argv) > 2 else 8765), Manejador).serve_forever()
