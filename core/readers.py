import io
import re
import unicodedata
import pandas as pd


def _normalizar_clave_columna(nombre: str) -> str:
    """Normaliza encabezados a minúsculas sin tildes ni espacios extra."""
    s = unicodedata.normalize("NFD", str(nombre or ""))
    sin_tildes = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", sin_tildes).strip().lower()


def _ubicar_fila_encabezado(df_crudo: pd.DataFrame, palabras_clave: list[str]) -> int:
    """Busca dinámicamente en qué fila están los encabezados reales."""
    for idx in range(min(15, len(df_crudo))):
        fila_texto = " ".join(df_crudo.iloc[idx].dropna().astype(str).str.lower().tolist())
        if any(clave in fila_texto for clave in palabras_clave):
            return idx
    return 0


def _normalizar_id(valor) -> str:
    """Limpia espacios y decimales exactos '.0' sin aceptar dígitos no ASCII ni borrar filas vacías."""
    if pd.isna(valor):
        return ""
    texto = str(valor).strip()
    if not texto or texto.lower() == "nan":
        return ""
    if re.fullmatch(r"[0-9]+\.0+", texto):
        texto = texto.split(".")[0]
    return texto


def _buscar_columna(columnas: list[str], nombres_posibles: list[str]) -> str | None:
    mapa = {_normalizar_clave_columna(c): c for c in columnas}
    for candidato in nombres_posibles:
        clave = _normalizar_clave_columna(candidato)
        if clave in mapa:
            return mapa[clave]
    return None


def leer_nomina_xlsx(bytes_xlsx: bytes) -> pd.DataFrame:
    """
    Lee la nómina XLSX detectando dinámicamente encabezados y tolerando diferencias
    de mayúsculas/minúsculas o tildes. Conserva filas sin cédula siempre que tengan
    nombre, apellido o valor a pagar.
    """
    crudo = pd.read_excel(io.BytesIO(bytes_xlsx), sheet_name=0, header=None, engine="openpyxl", dtype=str)
    fila_header = _ubicar_fila_encabezado(crudo, ["cédula", "cedula", "identificación", "identificacion"])

    df = pd.read_excel(
        io.BytesIO(bytes_xlsx),
        sheet_name=0,
        skiprows=fila_header,
        engine="openpyxl",
        dtype=str
    )
    df.columns = [str(c).strip() for c in df.columns]

    col_cedula = next(
        (c for c in df.columns if "cedula" in _normalizar_clave_columna(c) or "identificaci" in _normalizar_clave_columna(c)),
        None
    )
    if not col_cedula:
        raise KeyError(f"No se encontró columna de cédula en la nómina. Columnas detectadas: {list(df.columns)}")

    df = df.rename(columns={col_cedula: "Cédula de Ciudadanía"})
    df = df.dropna(how="all").copy()

    # Guardar fila real de Excel y valor crudo de cédula antes de normalizar
    df["_fila_excel"] = df.index + fila_header + 2
    df["Cédula_Raw"] = df["Cédula de Ciudadanía"].fillna("").astype(str).str.strip()
    df["Cédula de Ciudadanía"] = df["Cédula de Ciudadanía"].apply(_normalizar_id)

    # Búsqueda insensible a mayúsculas/minúsculas/tildes para decidir qué filas son datos reales
    col_apellidos = _buscar_columna(list(df.columns), ["APELLIDOS", "APELLIDO"])
    col_nombres = _buscar_columna(list(df.columns), ["NOMBRES", "NOMBRE", "APELLIDOS Y NOMBRES"])
    col_total = _buscar_columna(list(df.columns), ["TOTAL A PAGAR", "VALOR A PAGAR", "NETO A PAGAR", "TOTAL"])

    tiene_cedula = df["Cédula_Raw"].ne("")
    tiene_apellido = df[col_apellidos].fillna("").astype(str).str.strip().ne("") if col_apellidos else pd.Series(False, index=df.index)
    tiene_nombre = df[col_nombres].fillna("").astype(str).str.strip().ne("") if col_nombres else pd.Series(False, index=df.index)
    tiene_monto = df[col_total].fillna("").astype(str).str.strip().ne("") if col_total else pd.Series(False, index=df.index)

    # Solo descarta filas totalmente vacías o pies sin cédula ni nombre ni monto
    df = df[tiene_cedula | tiene_apellido | tiene_nombre | tiene_monto].copy()

    return df


def leer_plantilla_xls(bytes_xls: bytes) -> dict[str, pd.DataFrame]:
    """
    Lee 'Beneficiarios' y 'Oficinas' sin eliminar duplicados ni truncar valores.
    Conserva '_fila_excel' en el maestro para reportar incidencias con fila y campo exactos.
    """
    try:
        excel_file = pd.ExcelFile(io.BytesIO(bytes_xls), engine="xlrd")
    except Exception:
        excel_file = pd.ExcelFile(io.BytesIO(bytes_xls), engine="openpyxl")

    hoja_benef = next((h for h in excel_file.sheet_names if "beneficiario" in h.lower()), excel_file.sheet_names[0])
    crudo_ben = pd.read_excel(excel_file, sheet_name=hoja_benef, header=None, dtype=str)
    fila_ben = _ubicar_fila_encabezado(crudo_ben, ["identificación", "identificacion", "no cuenta"])

    df_beneficiarios = pd.read_excel(
        excel_file,
        sheet_name=hoja_benef,
        skiprows=fila_ben,
        dtype=str
    )
    df_beneficiarios.columns = [str(c).strip() for c in df_beneficiarios.columns]

    col_id_banco = next(
        (c for c in df_beneficiarios.columns if "identificaci" in _normalizar_clave_columna(c) or "cedula" in _normalizar_clave_columna(c)),
        None
    )
    if not col_id_banco:
        raise KeyError(f"No se encontró columna 'Identificación' en {hoja_benef}. Columnas: {list(df_beneficiarios.columns)}")

    df_beneficiarios = df_beneficiarios.rename(columns={col_id_banco: "Identificación"})
    df_beneficiarios = df_beneficiarios.dropna(how="all").copy()
    df_beneficiarios["_fila_excel"] = df_beneficiarios.index + fila_ben + 2
    df_beneficiarios["Identificación"] = df_beneficiarios["Identificación"].apply(_normalizar_id)
    df_beneficiarios = df_beneficiarios[df_beneficiarios["Identificación"] != ""].copy()

    hoja_ofi = next((h for h in excel_file.sheet_names if "oficina" in h.lower()), None)
    if hoja_ofi:
        crudo_ofi = pd.read_excel(excel_file, sheet_name=hoja_ofi, header=None, dtype=str)
        fila_ofi = _ubicar_fila_encabezado(crudo_ofi, ["código", "codigo"])

        df_oficinas = pd.read_excel(
            excel_file,
            sheet_name=hoja_ofi,
            skiprows=fila_ofi,
            dtype=str
        )
        df_oficinas.columns = [str(c).strip() for c in df_oficinas.columns]
        col_cod = next((c for c in df_oficinas.columns if "codigo" in _normalizar_clave_columna(c)), df_oficinas.columns[0])
        df_oficinas = df_oficinas.rename(columns={col_cod: "Código"})
        df_oficinas = df_oficinas[df_oficinas["Código"].notna()].copy()
        df_oficinas["Código"] = df_oficinas["Código"].str.strip().str.zfill(3)
    else:
        df_oficinas = pd.DataFrame(columns=["Código"])

    return {
        "beneficiarios": df_beneficiarios,
        "oficinas": df_oficinas
    }
