"""
Sesión persistente y detalles del celular.

- La cookie «cmms_sesion» guarda un token al azar (el hash vive en sesiones_app). Streamlit la lee con
  st.context.cookies al abrir la app; se escribe y se borra con un pequeño script.
- Acceso directo en la pantalla de inicio: nombre «Mantenimiento» e ícono, y aviso cuando se corta el WiFi.
"""
import json

import streamlit as st

COOKIE = "cmms_sesion"


def token_guardado():
    try:
        return st.context.cookies.get(COOKIE)
    except Exception:
        return None


def _script(js):
    import streamlit.components.v1 as components
    components.html(f"<script>{js}</script>", height=0)


def guardar_cookie(token, dias=60):
    valor = json.dumps(f"{COOKIE}={token}; max-age={dias * 86400}; path=/; SameSite=Lax")
    _script(f"""
      const v = {valor} + (location.protocol === 'https:' ? '; Secure' : '');
      try {{ window.parent.document.cookie = v; }} catch (e) {{}}
      document.cookie = v;
    """)


def borrar_cookie():
    valor = json.dumps(f"{COOKIE}=; max-age=0; path=/; SameSite=Lax")
    _script(f"""
      try {{ window.parent.document.cookie = {valor}; }} catch (e) {{}}
      document.cookie = {valor};
    """)


def cabecera_movil(logo_base64=None):
    """Nombre e ícono para «Agregar a la pantalla de inicio» y un aviso claro cuando no hay conexión."""
    icono = json.dumps(f"data:image/png;base64,{logo_base64}" if logo_base64 else "")
    _script(f"""
      const d = window.parent.document;
      const meta = (n, c) => {{ if (!d.querySelector('meta[name="' + n + '"]')) {{
          const m = d.createElement('meta'); m.name = n; m.content = c; d.head.appendChild(m); }} }};
      meta('application-name', 'Mantenimiento');
      meta('apple-mobile-web-app-title', 'Mantenimiento');
      meta('apple-mobile-web-app-capable', 'yes');
      meta('mobile-web-app-capable', 'yes');
      meta('theme-color', '#1F3A5F');
      const icono = {icono};
      if (icono && !d.querySelector('link[rel="apple-touch-icon"]')) {{
          const l = d.createElement('link'); l.rel = 'apple-touch-icon'; l.href = icono; d.head.appendChild(l);
      }}
      if (!d.getElementById('aviso-sin-red')) {{
          const a = d.createElement('div'); a.id = 'aviso-sin-red';
          a.textContent = 'Sin conexión. Conectate al WiFi de la planta y volvé a intentar.';
          a.style.cssText = 'display:none;position:fixed;top:0;left:0;right:0;z-index:999999;padding:14px;' +
                            'background:#C00000;color:#fff;font:600 16px sans-serif;text-align:center';
          d.body.appendChild(a);
          const w = window.parent;
          const ver = () => {{ a.style.display = w.navigator.onLine ? 'none' : 'block'; }};
          w.addEventListener('online', ver); w.addEventListener('offline', ver); ver();
      }}
    """)
