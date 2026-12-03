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
if "concepto_aplicado" not in st.session_state:
    st.session_state.concepto_aplicado = "nomina noviembre"
if "nombre_archivo_aplicado" not in st.session_state:
    st.session_state.nombre_archivo_aplicado = "Planocash.txt"
if "mensajes" not in st.session_state:
    st.session_state.mensajes = []


def normalizar_nombre_txt(nombre: str) -> str:
    """Asegura que el nombre del archivo sea válido y termine en .txt."""
    limpio = (nombre or "").strip()
    if not limpio:
        limpio = "Planocash.txt"
    for invalido in ['\\', '/', ':', '*', '?', '"', '<', '>', '|']:
        limpio = limpio.replace(invalido, "_")
    if not limpio.lower().endswith(".txt"):
        limpio += ".txt"
    return limpio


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
        ["gemini-3.8-flash", "gemini-3.5-flash-lite", "gemini-3.8-pro"],
        index=0
    )

    st.header("1. Insumos del Lote")
    archivo_xlsx = st.file_uploader("Nómina Empresa (.xlsx)", type=["xlsx"])
    archivo_xls = st.file_uploader("Plantilla / Maestro Banco (.xls)", type=["xls"])

    st.header("2. Parámetros del Archivo Plano")
    concepto_input = st.text_input(
        "Concepto del pago (máx. 40 caracteres)",
        value=st.session_state.concepto_aplicado,
        max_chars=40,
        help="Texto que va en las posiciones 236 a 275 de cada línea del plano BBVA."
    )
    nombre_archivo_input = st.text_input(
        "Nombre del archivo de salida (.txt)",
        value=st.session_state.nombre_archivo_aplicado,
        help="Ejemplo: Planocash_noviembre.txt"
    )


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
        "cantidad_incidencias_bloqueantes": resultado["cantidad_incidencias"],
        "cantidad_advertencias_informativas": resultado.get("cantidad_advertencias", 0),
        "total_a_dispersar": resultado["total_a_dispersar"],
        "incidencias_bloqueantes": resultado["incidencias"],
        "advertencias_informativas": resultado.get("advertencias", [])
    }


def aprobar_y_generar_txt_herramienta(
    concepto: str = "",
    nombre_archivo: str = ""
) -> dict:
    """
    Genera y audita el archivo plano TXT únicamente si existe un cruce conciliado.
    Permite personalizar opcionalmente el 'concepto' (ej. 'nomina diciembre')
    y el 'nombre_archivo' (ej. 'Planocash_dic.txt').
    """
    res = st.session_state.resultado_conciliacion
    if not res:
        return {"error": "Primero debes ejecutar el cruce de la nómina antes de generar el TXT."}

    if res["cantidad_validos"] == 0:
        return {"error": "No hay registros válidos para generar el archivo plano."}

    concepto_final = (concepto.strip() if concepto and concepto.strip() else concepto_input.strip()) or "nomina noviembre"
    concepto_final = concepto_final[:40]
    nombre_final = normalizar_nombre_txt(nombre_archivo if nombre_archivo and nombre_archivo.strip() else nombre_archivo_input)

    txt_content, auditoria = generar_y_validar_txt(
        res["pagos_validos"],
        res["total_a_dispersar"],
        concepto=concepto_final
    )

    st.session_state.concepto_aplicado = concepto_final
    st.session_state.nombre_archivo_aplicado = nombre_final
    st.session_state.aprobado = True
    st.session_state.txt_generado = txt_content

    return {
        "estado": "TXT_GENERADO_Y_AUDITADO",
        "nombre_archivo": nombre_final,
        "concepto_aplicado": concepto_final,
        "registros_incluidos": auditoria["registros_leidos"],
        "total_verificado": auditoria["total_verificado"]
    }


# --- CONTROLES DE RESPALDO EN BARRA LATERAL ---
with st.sidebar:
    st.divider()
    st.caption("Ejecución directa:")
    if st.button("1. Cruzar Archivos", use_container_width=True):
        res_directo = ejecutar_cruce_herramienta()
        if "error" in res_directo:
            st.error(res_directo["error"])
        else:
            st.rerun()

    if st.session_state.resultado_conciliacion and st.button("2. Generar Archivo Plano", use_container_width=True):
        res_txt = aprobar_y_generar_txt_herramienta(
            concepto=concepto_input,
            nombre_archivo=nombre_archivo_input
        )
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


# --- REGENERACIÓN AUTOMÁTICA SI SE EDITA EL CONCEPTO O NOMBRE TRAS GENERAR ---
if st.session_state.aprobado and st.session_state.resultado_conciliacion:
    concepto_actual = (concepto_input.strip() or "nomina noviembre")[:40]
    nombre_actual = normalizar_nombre_txt(nombre_archivo_input)
    if (
        concepto_actual != st.session_state.concepto_aplicado
        or nombre_actual != st.session_state.nombre_archivo_aplicado
    ):
        aprobar_y_generar_txt_herramienta(
            concepto=concepto_actual,
            nombre_archivo=nombre_actual
        )
        st.rerun()


# --- PANELES DE MÉTRICAS Y DESCARGA ---
if st.session_state.resultado_conciliacion:
    res = st.session_state.resultado_conciliacion
    col1, col2, col3, col4 = st.columns(4)
    col1.metric("Pagos Válidos", res["cantidad_validos"])
    col2.metric("Incidencias (Bloquean)", res["cantidad_incidencias"])
    col3.metric("Advertencias (No bloquean)", res.get("cantidad_advertencias", 0))
    col4.metric("Total a Dispersar", f"${float(res['total_a_dispersar']):,.2f}")

    if res["incidencias"]:
        with st.expander("Ver detalle de incidencias bloqueantes (excluidas del TXT)", expanded=True):
            st.dataframe(pd.DataFrame(res["incidencias"]), use_container_width=True)

    if res.get("advertencias"):
        with st.expander("Ver advertencias informativas: tildes / nombres (incluidas en el TXT)", expanded=True):
            st.dataframe(pd.DataFrame(res["advertencias"]), use_container_width=True)

if st.session_state.aprobado and st.session_state.txt_generado:
    st.success(
        f"Archivo **{st.session_state.nombre_archivo_aplicado}** auditado y listo "
        f"(Concepto aplicado: `{st.session_state.concepto_aplicado}`)."
    )
    with st.expander("Vista previa de las primeras líneas del archivo plano", expanded=False):
        primeras_lineas = "\n".join(st.session_state.txt_generado.splitlines()[:5])
        st.code(primeras_lineas, language="text")

    st.download_button(
        label=f"Descargar {st.session_state.nombre_archivo_aplicado}",
        data=st.session_state.txt_generado.encode("cp1252", errors="replace"),
        file_name=st.session_state.nombre_archivo_aplicado,
        mime="text/plain"
    )

# --- CHAT CON EL AGENTE ---
st.divider()
for msg in st.session_state.mensajes:
    with st.chat_message(msg["role"]):
        st.markdown(msg["content"])

if prompt_usuario := st.chat_input("Ej: Cruza los archivos cargados y dime qué incidencias y advertencias hay"):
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
                        "En el cruce se prioriza siempre la cédula: "
                        "1) Lista primero las 'incidencias_bloqueantes' (estos registros NO se pagan). "
                        "2) Lista después cada elemento de 'advertencias_informativas' detallando explícitamente "
                        "la cédula, el nombre en nómina y el nombre en el banco, aclarando que NO es un error "
                        "y que el registro SÍ está incluido dentro de los pagos válidos. "
                        "Usa 'aprobar_y_generar_txt_herramienta' cuando el usuario confirme generar el archivo plano, "
                        "pasando 'concepto' y/o 'nombre_archivo' si el usuario los especifica en su mensaje."
                    ),
                    tools=[ejecutar_cruce_herramienta, aprobar_y_generar_txt_herramienta],
                    temperature=0.0
                )

                modelos_a_intentar = list(dict.fromkeys([
                    modelo_principal,
                    modelo_principal,
                    "gemini-3.5-flash-lite",
                    "gemini-3.8-pro"
                ]))

                respuesta = None
                ultimo_error = None

                for intento, modelo in enumerate(modelos_a_intentar):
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
                            st.toast(f"Modelo {modelo} ocupado ({e.code}). Reintentando...", icon="⏳")
                            time.sleep(2 + intento)
                            continue
                        if e.code == 404:
                            continue
                        raise e

                if respuesta is None:
                    st.error(
                        f"Los servidores de Gemini están temporalmente congestionados ({ultimo_error}). "
                        "Usa los botones de la barra lateral mientras se normaliza."
                    )
                else:
                    texto_respuesta = respuesta.text or "Operación ejecutada. Revisa los paneles superiores."
                    st.markdown(texto_respuesta)
                    st.session_state.mensajes.append({"role": "assistant", "content": texto_respuesta})
                    st.rerun()

            except Exception as e:
                st.error(f"Error al ejecutar el agente: {type(e).__name__}: {e}")