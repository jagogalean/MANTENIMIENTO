"""
Piezas de pantalla de la Fase 3 (fallas similares):

- campos_cierre(): lo que se pide al cerrar una OT correctiva (equipo, síntoma, causa,
  solución, modo de falla, especialidad). Lo usan el expediente de la OT y Mis OTs.
- tarjetas_antecedentes(): «⚠️ Esto ya pasó» con fecha, causa, solución y enlace a la OT anterior.
  Solo para usuarios con sesión (el QR público no la usa nunca).
"""
import streamlit as st

from database import arbol as A
from database import fallas_similares as F
from views import ui

COLOR_RELACION = {"Mismo equipo": "red", "Mismo conjunto": "orange", "Misma máquina": "blue",
                  "Otra máquina": "gray", "Sin equipo elegido": "gray"}


def _subarbol_de_la_maquina(maquina_id):
    """Para elegir la parte exacta: todo el árbol de la máquina raíz de la OT."""
    maquinas = st.session_state.get("maquinas", [])
    if maquina_id is None:
        return maquinas
    arbol = A.Arbol(maquinas)
    if maquina_id not in arbol.nodos:
        return maquinas
    ids = set(A.subarbol_ids(maquinas, arbol.raiz(maquina_id)))
    return [m for m in maquinas if m["id"] in ids]


def campos_cierre(ot, key, trabajo_inicial=None):
    """Dibuja los campos del cierre y devuelve un dict con lo cargado.
    En una correctiva todo es obligatorio; en preventivo/predictivo solo «qué se hizo»."""
    correctiva = F.es_correctiva(ot)
    datos = {}
    if correctiva:
        from views.selector_activo import selector_activo
        datos["maquina_id"] = selector_activo("Equipo afectado *", key=f"{key}_nodo", valor=ot.get("maquina_id"),
                                              maquinas=_subarbol_de_la_maquina(ot.get("maquina_id")),
                                              help="Si sabés la parte exacta (conjunto o componente), elegila: "
                                                   "así el historial avisa mejor la próxima vez.")
        datos["sintoma"] = st.text_area("Síntoma: ¿qué se observó? *", value=ot.get("sintoma") or "", key=f"{key}_sint",
                                        height=70, placeholder="Ej.: mancha de aceite debajo del reductor, ruido metálico")
        datos["causa"] = st.text_area("Causa: ¿por qué pasó? *", value=_causa_inicial(ot), key=f"{key}_causa", height=70,
                                      placeholder="Ej.: retén del eje de salida gastado por las horas de uso")
    datos["trabajo_realizado"] = st.text_area("Solución: ¿qué se hizo? *",
                                              value=trabajo_inicial if trabajo_inicial is not None
                                              else (ot.get("trabajo_realizado") or ""), key=f"{key}_trab", height=80,
                                              placeholder="Ej.: se cambió el retén 45x62x8 y se repuso aceite ISO 220")
    if correctiva:
        modos = F.modos(solo_activos=True)
        if not modos:
            st.warning("Todavía no está el catálogo de modos de falla (falta aplicar la migración 12 en la base).")
        ids = [m["id"] for m in modos]
        nombres = {m["id"]: m["nombre"] for m in modos}
        actual = ot.get("modo_falla_id")
        c1, c2 = st.columns(2)
        datos["modo_falla_id"] = c1.selectbox("Modo de falla *", ids, index=ids.index(actual) if actual in ids else None,
                                              format_func=nombres.get, key=f"{key}_modo", placeholder="Elegí el modo")
        esp = ot.get("especialidad")
        opciones = F.ESPECIALIDADES
        datos["especialidad"] = c2.selectbox("Especialidad", opciones, index=opciones.index(esp) if esp in opciones else None,
                                             key=f"{key}_esp", placeholder="Opcional")
    return datos


def _causa_inicial(ot):
    """Antes «causa» era una categoría fija; si coincide con un modo, no se repite como texto."""
    causa = ot.get("causa") or ""
    from database.ot_etapas import CAUSAS
    return "" if causa in CAUSAS else causa


def faltan(ot, datos):
    return F.faltan_datos_cierre(ot, datos)


# ------------------------------------------------------------------
# «⚠️ Esto ya pasó»
# ------------------------------------------------------------------
def _puede_abrir_ots():
    usuario = st.session_state.get("usuario_actual") or {}
    roles = {r.strip() for r in str(usuario.get("rol") or "").split(",")}
    return bool(roles & {"admin", "gerente"})


def _abrir(codigo):
    st.session_state["ot_sel_codigo"] = codigo
    st.session_state["ir_a_ots"] = True
    st.rerun()


def tarjetas_antecedentes(texto, activo_id, key, excluir_ot_id=None, limite=3, compacto=False, plegado=False):
    """Muestra los antecedentes parecidos (si hay). Devuelve la lista encontrada."""
    if len(F.normalizar(texto)) < F.MINIMO_TEXTO:
        return []
    encontrados = F.buscar(texto, activo_id, limite=limite, excluir_ot_id=excluir_ot_id)
    if not encontrados:
        return []
    titulo = f"⚠️ Esto ya pasó · {len(encontrados)} antecedente(s) parecido(s)"
    if plegado:
        with st.expander(titulo):
            _dibujar(encontrados, key, compacto)
    else:
        st.markdown(f"**⚠️ Esto ya pasó** · {len(encontrados)} antecedente(s) parecido(s)")
        _dibujar(encontrados, key, compacto)
    return encontrados


def _dibujar(encontrados, key, compacto):
    puede_abrir = _puede_abrir_ots()
    for i, r in enumerate(encontrados):
        with st.container(border=True):
            rel = r.get("relacion") or ""
            fecha = ui.fecha_corta(r.get("fecha")) if r.get("fecha") else "sin fecha"
            pct = f"{float(r.get('similitud') or 0) * 100:.0f} %"
            cab = (f"**{ui.texto_md(r.get('codigo') or '')}** · {fecha} · "
                   f":{COLOR_RELACION.get(rel, 'gray')}-badge[{rel}] :gray-badge[Parecido {pct}]")
            if compacto or not puede_abrir or not r.get("ot_id"):
                st.markdown(cab)
            else:
                c1, c2 = st.columns([4, 1], vertical_alignment="center")
                c1.markdown(cab)
                if c2.button("Ver OT", key=f"{key}_ver_{i}", use_container_width=True):
                    _abrir(r.get("codigo"))
            if r.get("ruta"):
                st.caption(ui.texto_md(r["ruta"]))
            st.markdown(f"**Síntoma:** {ui.texto_md(r.get('sintoma') or '—')}  \n"
                        f"**Causa:** {ui.texto_md(r.get('causa') or '—')}  \n"
                        f"**Solución:** {ui.texto_md(r.get('solucion') or '—')}"
                        + (f"  \n:gray[Modo de falla: {ui.texto_md(r['modo_falla'])}]" if r.get("modo_falla") else ""))
