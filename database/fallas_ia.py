"""
Análisis de causa raíz (RCA) asistido por IA (Gemini) para el módulo Fallas
(análisis combinado: Ishikawa -> causa más probable -> 5 porqués).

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

from database.fallas_rca import CATEGORIAS, NOMBRE_CATEGORIA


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


def _lista_textos(valor, maximo):
    if isinstance(valor, str):
        valor = valor.splitlines()
    salida = []
    for v in valor or []:
        if isinstance(v, dict):
            v = v.get("accion") or v.get("revision") or ""
        t = str(v).strip(" -•\t")
        if t:
            salida.append(t)
    return salida[:maximo]


def analizar_falla(falla, maquina, fallas):
    """
    Pide a la IA un borrador del análisis combinado (Ishikawa -> causa más
    probable -> 5 porqués -> causa raíz -> plan de acción). Devuelve:
        {"ishikawa": {6M}, "causa_probable_cat": str, "causa_probable": str,
         "porques": [5], "causa_raiz": str,
         "acciones": [{"accion", "responsable"}], "revisiones": [str]}
    Lanza RuntimeError con un mensaje claro si no se puede.
    """
    historial = _historial(fallas, falla.get("maquina_id"), falla.get("id"))
    claves_6m = ", ".join(f'"{c}" ({n})' for c, n in CATEGORIAS)

    prompt = f"""Sos un ingeniero de confiabilidad con experiencia en mantenimiento industrial. Hacé un análisis de causa raíz (RCA) de esta falla.

Máquina: {maquina.get('nombre') or 'sin nombre'} (código: {maquina.get('codigo') or '—'}, sección: {maquina.get('seccion') or '—'}, criticidad: {maquina.get('criticidad') or '—'})
Fecha de detección: {falla.get('fecha_deteccion') or 'no indicada'}
Síntomas previos: {falla.get('sintomas') or 'no informados'}
Descripción de la falla: {falla.get('descripcion') or 'sin descripción'}

Fallas anteriores ya analizadas en esta misma máquina:
{chr(10).join(historial) if historial else '- ninguna registrada'}

Seguí este método, en orden:
1. Ishikawa (6M): para cada categoría, las causas posibles de esta falla. Si una categoría no aplica, poné "No aplica".
2. Elegí la causa MÁS PROBABLE de todo el Ishikawa y su categoría.
3. 5 porqués: partiendo de esa causa más probable, preguntá "¿por qué?" cinco veces hasta llegar a la causa raíz.
4. Causa raíz: la conclusión del paso 3.
5. Plan de acción: acciones concretas (corrección inmediata y medidas preventivas para que no se repita), cada una con el área o puesto responsable sugerido (por ejemplo "Mantenimiento mecánico", "Producción", "Mantenimiento eléctrico"). NO inventes nombres de personas.
6. Revisiones: qué mirar, medir o probar en planta, y en qué componente, para confirmar o descartar la causa raíz.

Reglas:
- Español claro y concreto, frases cortas (máximo 2 oraciones por campo).
- Basate SOLO en los datos de arriba. Si algo no se puede saber, planteá la hipótesis más probable; no inventes mediciones, valores ni marcas.
- Si hay fallas anteriores parecidas, tenelas en cuenta (puede ser una falla repetitiva).

Devolvé SOLO un JSON con estas claves:
- "ishikawa": objeto con las claves {claves_6m}
- "causa_probable_cat": la clave de la categoría elegida (una de: {", ".join(c for c, _ in CATEGORIAS)})
- "causa_probable": la causa más probable, en una frase
- "porques": lista de exactamente 5 textos
- "causa_raiz": la causa raíz
- "acciones": lista de 2 a 5 objetos con "accion" y "responsable"
- "revisiones": lista de 3 a 6 textos cortos"""

    texto = _llamar_gemini(prompt)
    try:
        crudo = _parsear_json(texto)
    except (json.JSONDecodeError, ValueError):
        raise RuntimeError("La IA devolvió una respuesta que no se pudo interpretar. Probá de nuevo.")
    if isinstance(crudo, list) and crudo:
        crudo = crudo[0]
    if not isinstance(crudo, dict):
        raise RuntimeError("La IA devolvió una respuesta que no se pudo interpretar. Probá de nuevo.")

    ish = crudo.get("ishikawa") if isinstance(crudo.get("ishikawa"), dict) else {}
    ishikawa = {c: str(ish.get(c) or "").strip() for c, _ in CATEGORIAS}
    porques = (_lista_textos(crudo.get("porques"), 5) + [""] * 5)[:5]
    cat = str(crudo.get("causa_probable_cat") or "").strip()

    acciones = []
    for a in crudo.get("acciones") or []:
        if isinstance(a, dict) and str(a.get("accion") or "").strip():
            acciones.append({"accion": str(a["accion"]).strip(), "responsable": str(a.get("responsable") or "").strip()})
        elif isinstance(a, str) and a.strip():
            acciones.append({"accion": a.strip(), "responsable": ""})

    causa = str(crudo.get("causa_raiz") or "").strip()
    if not causa and not any(ishikawa.values()) and not any(porques):
        raise RuntimeError("La IA no devolvió un análisis utilizable. Probá de nuevo.")

    return {
        "ishikawa": ishikawa,
        "causa_probable_cat": cat if cat in NOMBRE_CATEGORIA else "",
        "causa_probable": str(crudo.get("causa_probable") or "").strip(),
        "porques": porques,
        "causa_raiz": causa,
        "acciones": acciones[:6],
        "revisiones": _lista_textos(crudo.get("revisiones"), 8),
    }
