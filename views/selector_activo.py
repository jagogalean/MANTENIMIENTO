"""Selector de activo con buscador: máquina o cualquier nodo del árbol, por código, nombre o ruta.

Las opciones salen en el orden del árbol («001 · COEX R9», «001A · COEX R9 › Extrusoras», ...) y el
cuadro de Streamlit filtra mientras se escribe, así que sirve tanto para elegir la máquina como el componente.
"""
import streamlit as st

from database import arbol as A


def selector_activo(etiqueta="Máquina o componente *", key=None, valor=None, placeholder="Escribí código, nombre o ruta",
                    maquinas=None, help=None, **kwargs):
    arbol = A.Arbol(maquinas if maquinas is not None else st.session_state.get("maquinas", []))
    opciones = arbol.opciones(solo_activos=True)
    if valor is not None and valor in arbol.nodos and valor not in opciones:
        opciones.append(valor)
    return st.selectbox(etiqueta, opciones, index=opciones.index(valor) if valor in opciones else None, key=key,
                        placeholder=placeholder, format_func=arbol.etiqueta,
                        help=help or "Elegí la máquina o, si sabés cuál es, la parte exacta (conjunto, subconjunto o componente).",
                        **kwargs)
