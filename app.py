import os
import time
from pathlib import Path
import streamlit as st
import pandas as pd
from dotenv import load_dotenv
from google import genai
from google.genai import types
from google.genai.errors import APIError

from core.readers import leer_nomina_xlsx, leer_plantilla_xls
from core.reconciler import conciliar_nomina
from core.txt_generator import generar_y_validar_txt

ruta_env = Path(__file__).resolve().parent / ".env"
load_dotenv(dotenv_path=ruta_env, override=True)

st.set_page_config(page_title="Agente de Conciliación de Nómina", layout="wide")
st.title("Agente IA de Conciliación Bancaria de Nómina - GRUPO CARSIL")

if "resultado_conciliacion" not in st.session_state:
    st.session_state.resultado_conciliacion = None
if "aprobado" not in st.session_state:
    st.session_state.aprobado = False
if "txt_generado" not in st.session_state:
    st.session_state.txt_generado = None
if "mensajes" not in st.session_state:
    st.session_state.mensajes = []


@st.cache_data(show_spinner=False)
def procesar_archivos_cacheados(bytes_xlsx: bytes, bytes_xls: bytes) -> dict:
    """Cachea el cruce para que el archivo XLS de 3MB se lea solo una vez."""
    df_nom = leer_nomina_xlsx(bytes_xlsx)
    datos_banco = leer_plantilla_xls(bytes_xls)
    return conciliar_nomina(df_nom, datos_banco)


# --- BARRA LATERAL ---
with st.sidebar:
    st.header("0. Configuración API")
    api_key = st.text_input(
        "Gemini API Key",
        value=os.getenv("GEMINI_API_KEY", ""),
        type="password"
    )
    modelo_principal = st.selectbox(
        "Modelo Gemini",
        ["gemini-3.8-flash", "gemini-3.8-flash-lite", "gemini-3.0-flash"],
        index=0
    )

    st.header("1. Insumos del Lote")
    archivo_xlsx = st.file_uploader("Nómina Empresa (.xlsx)", type=["xlsx"])
    archivo_xls = st.file_uploader("Plantilla / Maestro Banco (.xls)", type=["xls"])


# --- HERRAMIENTAS DEL AGENTE ---
def ejecutar_cruce_herramienta() -> dict:
    """Cruza la nómina XLSX contra la hoja Beneficiarios del XLS del banco."""
    if not archivo_xlsx or not archivo_xls:
        return {"error": "Falta cargar el archivo XLSX de nómina o el XLS del banco."}

    resultado = procesar_archivos_cacheados(
        archivo_xlsx.getvalue(),
        archivo_xls.getvalue()
    )
    st.session_state.resultado_conciliacion = resultado
    st.session_state.aprobado = False
    st.session_state.txt_generado = None

    return {
        "total_registros_leidos": resultado["total_registros_leidos"],
        "cantidad_validos": resultado["cantidad_validos"],
        "cantidad_incidencias": resultado["cantidad_incidencias"],
        "total_a_dispersar": resultado["total_a_dispersar"],
        "incidencias": resultado["incidencias"]
    }


def aprobar_y_generar_txt_herramienta() -> dict:
    """Genera y audita el archivo plano TXT únicamente si existe un cruce conciliado."""
    res = st.session_state.resultado_conciliacion
    if not res:
        return {"error": "Primero debes ejecutar el cruce de la nómina antes de generar el TXT."}

    if res["cantidad_validos"] == 0:
        return {"error": "No hay registros válidos para generar el archivo plano."}

    txt_content, auditoria = generar_y_validar_txt(
        res["pagos_validos"],
        res["total_a_dispersar"]
    )
    st.session_state.aprobado = True
    st.session_state.txt_generado = txt_content

    return {
        "estado": "TXT_GENERADO_Y_AUDITADO",
        "registros_incluidos": auditoria["registros_leidos"],
        "total_verificado": auditoria["total_verificado"]
    }


# --- CONTROLES DE RESPALDO EN BARRA LATERAL ---
with st.sidebar:
    st.divider()
    st.caption("Ejecución directa (respaldo si la API tiene saturación 503):")
    if st.button("1. Cruzar Archivos", use_container_width=True):
        res_directo = ejecutar_cruce_herramienta()
        if "error" in res_directo:
            st.error(res_directo["error"])
        else:
            st.rerun()

    if st.session_state.resultado_conciliacion and st.button("2. Generar Planocash.txt", use_container_width=True):
        res_txt = aprobar_y_generar_txt_herramienta()
        if "error" in res_txt:
            st.error(res_txt["error"])
        else:
            st.rerun()

    st.divider()
    if st.button("Reiniciar / Limpiar Lote", use_container_width=True):
        st.session_state.resultado_conciliacion = None
        st.session_state.aprobado = False
        st.session_state.txt_generado = None
        st.session_state.mensajes = []
        st.cache_data.clear()
        st.rerun()


# --- PANELES DE MÉTRICAS Y DESCARGA ---
if st.session_state.resultado_conciliacion:
    res = st.session_state.resultado_conciliacion
    col1, col2, col3 = st.columns(3)
    col1.metric("Pagos Válidos", res["cantidad_validos"])
    col2.metric("Incidencias Detectadas", res["cantidad_incidencias"])
    col3.metric("Total a Dispersar", f"${float(res['total_a_dispersar']):,.2f}")

    if res["incidencias"]:
        with st.expander("Ver detalle de incidencias", expanded=True):
            st.dataframe(pd.DataFrame(res["incidencias"]), use_container_width=True)

if st.session_state.aprobado and st.session_state.txt_generado:
    st.success("Archivo plano auditado y listo para descarga.")
    st.download_button(
        label="Descargar Archivo Plano (.TXT)",
        data=st.session_state.txt_generado.encode("cp1252", errors="replace"),
        file_name="Planocash.txt",
        mime="text/plain"
    )

# --- CHAT CON EL AGENTE ---
st.divider()
for msg in st.session_state.mensajes:
    with st.chat_message(msg["role"]):
        st.markdown(msg["content"])

if prompt_usuario := st.chat_input("Ej: Cruza los archivos cargados y dime qué incidencias hay"):
    if not api_key or not api_key.strip():
        st.error("Falta la GEMINI_API_KEY.")
        st.stop()

    st.session_state.mensajes.append({"role": "user", "content": prompt_usuario})
    with st.chat_message("user"):
        st.markdown(prompt_usuario)

    with st.chat_message("assistant"):
        with st.spinner("Procesando archivos y consultando al agente..."):
            try:
                client = genai.Client(api_key=api_key.strip())
                config = types.GenerateContentConfig(
                    system_instruction=(
                        "Eres el Agente de Conciliación de Nómina de CARSIL GROUP. "
                        "Nunca calcules montos ni inventes datos bancarios. "
                        "Usa 'ejecutar_cruce_herramienta' cuando el usuario pida analizar o cruzar los archivos. "
                        "Usa 'aprobar_y_generar_txt_herramienta' SOLO cuando el usuario confirme explícitamente "
                        "que desea generar el archivo plano después de revisar las incidencias."
                    ),
                    tools=[ejecutar_cruce_herramienta, aprobar_y_generar_txt_herramienta],
                    temperature=0.0
                )

                modelos_a_intentar = list(dict.fromkeys([
                    modelo_principal,
                    "gemini-3.8-flash-lite",
                    "gemini-3.0-flash"
                ]))

                respuesta = None
                ultimo_error = None

                for modelo in modelos_a_intentar:
                    try:
                        respuesta = client.models.generate_content(
                            model=modelo,
                            contents=prompt_usuario,
                            config=config
                        )
                        break
                    except APIError as e:
                        ultimo_error = e
                        if e.code in (503, 429):
                            st.toast(f"Modelo {modelo} saturado ({e.code}). Probando respaldo...", icon="⏳")
                            time.sleep(2)
                            continue
                        raise e

                if respuesta is None:
                    st.error(
                        f"Todos los modelos de Gemini están temporalmente saturados ({ultimo_error}). "
                        "Usa los botones '1. Cruzar Archivos' y '2. Generar Planocash.txt' en la barra lateral mientras se normaliza."
                    )
                else:
                    texto_respuesta = respuesta.text or "Operación ejecutada. Revisa los paneles superiores."
                    st.markdown(texto_respuesta)
                    st.session_state.mensajes.append({"role": "assistant", "content": texto_respuesta})
                    st.rerun()

            except Exception as e:
                st.error(f"Error al ejecutar el agente: {type(e).__name__}: {e}")