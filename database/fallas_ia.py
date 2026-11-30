"""
Análisis de causa raíz (RCA) asistido por IA (Gemini) para el módulo Fallas.

Lo que devuelve la IA es siempre un BORRADOR: se carga en el formulario y una
persona lo revisa y corrige antes de cerrar la falla. Nada se guarda solo.

Usa los mismos secrets que el resto de la app:
    GEMINI_API_KEY = "..."
    GEMINI_MODEL   = "gemini-3.5-flash"   (opcional)
"""
import json
import time

import streamlit as st

from database.cotizaciones_ia import _modelos_candidatos, _parsear_json

# Límite de espera: sin esto, la librería de Gemini reintenta sola durante
# varios minutos cuando el servicio está saturado y la pantalla queda colgada.
ESPERA_POR_INTENTO = 40   # segundos por llamada
ESPERA_TOTAL = 75         # segundos como máximo entre todos los modelos


def _llamar_gemini(prompt):
    try:
        import google.generativeai as genai
        from google.api_core import retry as reintentos
    except ImportError:
        raise RuntimeError("Falta instalar 'google-generativeai' en requirements.txt.")
    api_key = st.secrets.get("GEMINI_API_KEY", "")
    if not api_key:
        raise RuntimeError("Falta configurar GEMINI_API_KEY en los secrets de Streamlit.")
    genai.configure(api_key=api_key)

    inicio = time.monotonic()
    ultimo_error = None
    for nombre in _modelos_candidatos():
        restante = ESPERA_TOTAL - (time.monotonic() - inicio)
        if restante < 10:
            break
        limite = min(ESPERA_POR_INTENTO, restante)
        try:
            respuesta = genai.GenerativeModel(nombre).generate_content(
                prompt,
                generation_config={"response_mime_type": "application/json"},
                request_options={"timeout": limite,
                                 "retry": reintentos.Retry(initial=1, maximum=4, multiplier=2, timeout=limite)},
            )
            return respuesta.text
        except Exception as e:  # probamos el siguiente modelo
            ultimo_error = e
    if ultimo_error is None or "deadline" in str(ultimo_error).lower() or "timeout" in str(ultimo_error).lower():
        raise RuntimeError("La IA tardó demasiado en responder. Esperá un momento y probá de nuevo.")
    raise RuntimeError(f"La IA no respondió. Último error: {ultimo_error}")

METODOS = ("5porques", "ishikawa")
CAMPOS = {
    "5porques": ("porque1", "porque2", "porque3", "porque4", "porque5"),
    "ishikawa": ("metodo", "maquina", "manoObra", "material", "medicion", "medioAmbiente"),
}


def _historial(fallas, maquina_id, falla_id, maximo=5):
    """Fallas anteriores YA CERRADAS de la misma máquina, para dar contexto."""
    previas = [f for f in fallas
               if f.get("maquina_id") == maquina_id and f.get("id") != falla_id
               and f.get("estado") == "Cerrada" and (f.get("causa_raiz") or "").strip()]
    previas.sort(key=lambda f: str(f.get("fecha_deteccion") or ""), reverse=True)
    return [
        f"- {f.get('fecha_deteccion') or 's/f'}: {(f.get('descripcion') or '')[:200]} "
        f"→ causa raíz: {(f.get('causa_raiz') or '')[:200]} → acción: {(f.get('accion') or '')[:200]}"
        for f in previas[:maximo]
    ]


def analizar_falla(falla, maquina, fallas, metodo=None):
    """
    Pide a la IA un borrador de RCA. Si `metodo` es None, la IA elige entre
    5 porqués e Ishikawa. Devuelve:
        {"metodo": "5porques"|"ishikawa", "rca": {...}, "causa_raiz": str,
         "accion": str, "justificacion_metodo": str}
    Lanza RuntimeError con un mensaje claro si no se puede.
    """
    historial = _historial(fallas, falla.get("maquina_id"), falla.get("id"))
    if metodo in METODOS:
        instruccion_metodo = f'Usá el método "{metodo}".'
    else:
        instruccion_metodo = ('Elegí el método más adecuado: "5porques" si la falla parece tener una cadena causal '
                              'directa y simple, o "ishikawa" si es compleja o con varias causas posibles.')

    prompt = f"""Sos un ingeniero de confiabilidad con experiencia en mantenimiento industrial. Hacé un análisis de causa raíz (RCA) de esta falla.

Máquina: {maquina.get('nombre') or 'sin nombre'} (código: {maquina.get('codigo') or '—'}, sección: {maquina.get('seccion') or '—'}, criticidad: {maquina.get('criticidad') or '—'})
Fecha de detección: {falla.get('fecha_deteccion') or 'no indicada'}
Síntomas previos: {falla.get('sintomas') or 'no informados'}
Descripción de la falla: {falla.get('descripcion') or 'sin descripción'}

Fallas anteriores ya analizadas en esta misma máquina:
{chr(10).join(historial) if historial else '- ninguna registrada'}

{instruccion_metodo}

Reglas:
- Escribí en español claro y concreto, frases cortas (máximo 2 oraciones por campo).
- Basate SOLO en los datos de arriba. Si algo no se puede saber, planteá la hipótesis más probable y decí qué verificar en planta; no inventes mediciones, valores ni marcas.
- Si hay fallas anteriores parecidas, tenelas en cuenta (puede ser una falla repetitiva).
- La acción debe incluir la corrección inmediata y una medida preventiva para que no se repita.
- Sugerí revisiones concretas para hacer en planta que permitan confirmar o descartar la causa raíz (qué mirar, medir o probar y en qué componente).

Devolvé SOLO un JSON con estas claves:
- "metodo": "5porques" o "ishikawa"
- "justificacion_metodo": por qué ese método (1 oración)
- "rca": si es 5porques, un objeto con "porque1".."porque5"; si es ishikawa, un objeto con "metodo", "maquina", "manoObra", "material", "medicion", "medioAmbiente" (si una categoría no aplica, poné "No aplica")
- "causa_raiz": la causa raíz identificada
- "accion": acción correctiva y preventiva
- "revisiones": lista de 3 a 6 revisiones cortas para hacer en planta"""

    texto = _llamar_gemini(prompt)
    try:
        crudo = _parsear_json(texto)
    except (json.JSONDecodeError, ValueError):
        raise RuntimeError("La IA devolvió una respuesta que no se pudo interpretar. Probá de nuevo.")
    if isinstance(crudo, list) and crudo:
        crudo = crudo[0]
    if not isinstance(crudo, dict):
        raise RuntimeError("La IA devolvió una respuesta que no se pudo interpretar. Probá de nuevo.")

    elegido = metodo if metodo in METODOS else crudo.get("metodo")
    if elegido not in METODOS:
        elegido = "5porques"
    rca_crudo = crudo.get("rca") if isinstance(crudo.get("rca"), dict) else {}
    rca = {c: str(rca_crudo.get(c) or "").strip() for c in CAMPOS[elegido]}

    causa = str(crudo.get("causa_raiz") or "").strip()
    accion = str(crudo.get("accion") or "").strip()
    if not causa and not any(rca.values()):
        raise RuntimeError("La IA no devolvió un análisis utilizable. Probá de nuevo.")

    revisiones = crudo.get("revisiones")
    if isinstance(revisiones, str):
        revisiones = [r for r in revisiones.splitlines()]
    revisiones = [str(r).strip(" -•\t") for r in (revisiones or []) if str(r).strip(" -•\t")][:8]

    return {
        "metodo": elegido,
        "revisiones": revisiones,
        "rca": rca,
        "causa_raiz": causa,
        "accion": accion,
        "justificacion_metodo": str(crudo.get("justificacion_metodo") or "").strip(),
    }
