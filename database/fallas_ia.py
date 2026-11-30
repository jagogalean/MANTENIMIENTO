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


REGLAS_DESCRIPCION = """- Redactala como un técnico de mantenimiento: nombrá el componente, el modo de falla y el efecto observado, con vocabulario técnico correcto (por ejemplo "disparo por protección térmica" en vez de "se apagó solo").
- Mantené TODOS los hechos que informó la persona; no agregues hechos, mediciones, valores ni causas que no estén en el texto.
- Si un dato no está, no lo inventes. No incluyas la causa raíz: solo qué se observó.
- Máximo 4 oraciones, en tercera persona e impersonal."""


def _datos_maquina(maquina):
    return (f"{maquina.get('nombre') or 'sin nombre'} (código: {maquina.get('codigo') or '—'}, "
            f"sección: {maquina.get('seccion') or '—'}, criticidad: {maquina.get('criticidad') or '—'})")


def mejorar_descripcion(falla, maquina):
    """Reescribe en lenguaje técnico la descripción y los síntomas de la falla.
    Devuelve {"descripcion": str, "sintomas": str}."""
    prompt = f"""Sos un ingeniero de mantenimiento industrial. Una persona reportó una falla con sus palabras. Reescribí el reporte en lenguaje técnico, claro y preciso.

Máquina: {_datos_maquina(maquina)}
Descripción tal como se reportó: {falla.get('descripcion') or 'sin descripción'}
Síntomas previos tal como se reportaron: {falla.get('sintomas') or 'no informados'}

Reglas:
{REGLAS_DESCRIPCION}
- Si no se informaron síntomas, devolvé "sintomas" vacío.

Devolvé SOLO un JSON con las claves "descripcion" y "sintomas"."""
    crudo = _json_de_la_ia(prompt)
    descripcion = str(crudo.get("descripcion") or "").strip()
    if not descripcion:
        raise RuntimeError("La IA no devolvió una descripción utilizable. Probá de nuevo.")
    return {"descripcion": descripcion, "sintomas": str(crudo.get("sintomas") or "").strip()}


def _json_de_la_ia(prompt):
    texto = _llamar_gemini(prompt)
    try:
        crudo = _parsear_json(texto)
    except (json.JSONDecodeError, ValueError):
        raise RuntimeError("La IA devolvió una respuesta que no se pudo interpretar. Probá de nuevo.")
    if isinstance(crudo, list) and crudo:
        crudo = crudo[0]
    if not isinstance(crudo, dict):
        raise RuntimeError("La IA devolvió una respuesta que no se pudo interpretar. Probá de nuevo.")
    return crudo


def _analisis_actual_como_texto(actual, causa_raiz):
    """El análisis tal como está en pantalla (con las correcciones del equipo), para dárselo a la IA."""
    lineas = ["Ishikawa:"]
    lineas += [f"  - {n}: {actual['ishikawa'].get(c) or '(vacío)'}" for c, n in CATEGORIAS]
    cat = NOMBRE_CATEGORIA.get(actual.get("causa_probable_cat") or "", "sin categoría")
    lineas.append(f"Causa más probable ({cat}): {actual.get('causa_probable') or '(vacío)'}")
    lineas += [f"¿Por qué? {i}: {p or '(vacío)'}" for i, p in enumerate(actual.get("porques") or [], 1)]
    lineas.append(f"Causa raíz: {causa_raiz or '(vacío)'}")
    if actual.get("revisiones"):
        lineas.append("Revisiones en planta (resultado real):")
        lineas += [f"  - {r['revision']} -> {r['resultado']}" + (f" ({r['observacion']})" if r.get("observacion") else "")
                   for r in actual["revisiones"]]
    if actual.get("acciones"):
        lineas.append("Plan de acción:")
        lineas += [f"  - {a['accion']}" + (f" [{a['responsable']}]" if a.get("responsable") else "") for a in actual["acciones"]]
    detalle = (actual.get("impacto") or {}).get("detalle")
    if detalle:
        lineas.append(f"Detalle del impacto: {detalle}")
    return "\n".join(lineas)


def analizar_falla(falla, maquina, fallas, actual=None, causa_raiz_actual="", indicaciones="",
                   redactar_descripcion=False):
    """
    Pide a la IA un borrador del análisis combinado (Ishikawa -> causa más
    probable -> 5 porqués -> causa raíz -> plan de acción). Devuelve:
        {"ishikawa": {6M}, "causa_probable_cat": str, "causa_probable": str,
         "porques": [5], "causa_raiz": str,
         "acciones": [{"accion", "responsable"}], "revisiones": [str],
         "descripcion": str | None}

    actual / causa_raiz_actual: el análisis como está en pantalla. Si tiene
      contenido, la IA lo toma como base y respeta lo que el equipo corrigió
      (sobre todo las revisiones confirmadas o descartadas).
    indicaciones: comentarios libres del equipo para la IA.
    redactar_descripcion: si es True, primero reescribe la descripción en
      lenguaje técnico y hace el análisis sobre esa versión.
    Lanza RuntimeError con un mensaje claro si no se puede.
    """
    historial = _historial(fallas, falla.get("maquina_id"), falla.get("id"))
    claves_6m = ", ".join(f'"{c}" ({n})' for c, n in CATEGORIAS)

    paso_descripcion = ""
    if redactar_descripcion:
        paso_descripcion = f"""
ANTES DE ANALIZAR: la descripción la escribió una persona con sus palabras. Reescribila en lenguaje técnico (clave "descripcion") y hacé todo el análisis sobre esa versión técnica. Reglas para la descripción:
{REGLAS_DESCRIPCION}
"""
    tiene_actual = bool(actual) and (any((actual.get("ishikawa") or {}).values()) or any(actual.get("porques") or [])
                                     or causa_raiz_actual or actual.get("revisiones") or actual.get("acciones"))
    bloque_actual = ""
    if tiene_actual:
        bloque_actual = f"""
El equipo ya trabajó este análisis y lo corrigió. Este es el análisis ACTUAL:
{_analisis_actual_como_texto(actual, causa_raiz_actual)}

Rehacé el análisis TOMANDO COMO BASE estas correcciones: respetá lo que el equipo escribió y mejoralo o completalo. Lo que en las revisiones figura como "Confirmada" es un hecho comprobado en planta: tenelo como base. Lo que figura como "Descartada" NO puede ser la causa. Usá las observaciones de las revisiones como datos reales.
"""
    bloque_indicaciones = ""
    if (indicaciones or "").strip():
        bloque_indicaciones = f"""
Indicaciones del equipo para este análisis (tenelas en cuenta, son datos de planta): {indicaciones.strip()}
"""

    prompt = f"""Sos un ingeniero de confiabilidad con experiencia en mantenimiento industrial. Hacé un análisis de causa raíz (RCA) de esta falla.

Máquina: {_datos_maquina(maquina)}
Fecha de detección: {falla.get('fecha_deteccion') or 'no indicada'}
Síntomas previos: {falla.get('sintomas') or 'no informados'}
Descripción de la falla: {falla.get('descripcion') or 'sin descripción'}

Fallas anteriores ya analizadas en esta misma máquina:
{chr(10).join(historial) if historial else '- ninguna registrada'}
{paso_descripcion}{bloque_actual}{bloque_indicaciones}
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
- "revisiones": lista de 3 a 6 textos cortos (si el equipo ya hizo revisiones, sugerí solo las que falten)"""
    if redactar_descripcion:
        prompt += '\n- "descripcion": la descripción reescrita en lenguaje técnico'

    crudo = _json_de_la_ia(prompt)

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
        "descripcion": (str(crudo.get("descripcion") or "").strip() or None) if redactar_descripcion else None,
    }
