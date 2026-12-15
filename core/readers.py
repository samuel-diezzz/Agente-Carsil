import io
import re
import pandas as pd


def _ubicar_fila_encabezado(df_crudo: pd.DataFrame, palabras_clave: list[str]) -> int:
    """Busca dinámicamente en qué fila están los encabezados reales."""
    for idx in range(min(15, len(df_crudo))):
        fila_texto = " ".join(df_crudo.iloc[idx].dropna().astype(str).str.lower().tolist())
        if any(clave in fila_texto for clave in palabras_clave):
            return idx
    return 0


def _normalizar_id(valor) -> str:
    """Limpia espacios y decimales '.0' sin eliminar registros vacíos."""
    if pd.isna(valor):
        return ""
    texto = str(valor).strip()
    if not texto or texto.lower() == "nan":
        return ""
    if re.fullmatch(r"\d+\.0+", texto):
        texto = texto.split(".")[0]
    return texto


def leer_nomina_xlsx(bytes_xlsx: bytes) -> pd.DataFrame:
    """
    Lee la nómina XLSX de CARSIL GROUP detectando automáticamente la fila de encabezados.
    Conserva TODAS las filas de empleados (incluyendo filas sin cédula) para que el
    conciliador las registre como incidencias bloqueantes sin perder conteo ni totales.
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

    # Buscar columna de cédula sin importar mayúsculas o tildes
    col_cedula = next(
        (c for c in df.columns if "cédula" in c.lower() or "cedula" in c.lower() or "identificaci" in c.lower()),
        None
    )
    if not col_cedula:
        raise KeyError(f"No se encontró columna de cédula en la nómina. Columnas detectadas: {list(df.columns)}")

    df = df.rename(columns={col_cedula: "Cédula de Ciudadanía"})

    # Eliminar únicamente filas 100% vacías en Excel
    df = df.dropna(how="all").copy()

    # Guardar número de fila real de Excel y valor crudo de cédula antes de normalizar
    df["_fila_excel"] = df.index + fila_header + 2
    df["Cédula_Raw"] = df["Cédula de Ciudadanía"].fillna("").astype(str).str.strip()
    df["Cédula de Ciudadanía"] = df["Cédula de Ciudadanía"].apply(_normalizar_id)

    # Filtrar filas de pie de página/totales que no tienen cédula NI apellidos/nombres
    tiene_cedula = df["Cédula_Raw"] != ""
    tiene_nombre = (
        df.get("APELLIDOS", pd.Series("", index=df.index)).fillna("").str.strip().ne("")
        | df.get("NOMBRES", pd.Series("", index=df.index)).fillna("").str.strip().ne("")
    )
    df = df[tiene_cedula | tiene_nombre].copy()

    return df


def leer_plantilla_xls(bytes_xls: bytes) -> dict[str, pd.DataFrame]:
    """
    Lee las hojas 'Beneficiarios' y 'Oficinas' de la plantilla BBVA (.xls).
    No elimina duplicados silenciosamente para que el conciliador los detecte y bloquee.
    """
    # Detectar motor automáticamente (.xls legacy con xlrd o .xlsx de pruebas con openpyxl)
    try:
        excel_file = pd.ExcelFile(io.BytesIO(bytes_xls), engine="xlrd")
    except Exception:
        excel_file = pd.ExcelFile(io.BytesIO(bytes_xls), engine="openpyxl")

    # 1. Leer Beneficiarios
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
        (c for c in df_beneficiarios.columns if "identificaci" in c.lower() or "cedula" in c.lower()),
        None
    )
    if not col_id_banco:
        raise KeyError(f"No se encontró columna 'Identificación' en {hoja_benef}. Columnas: {list(df_beneficiarios.columns)}")

    df_beneficiarios = df_beneficiarios.rename(columns={col_id_banco: "Identificación"})
    df_beneficiarios = df_beneficiarios[df_beneficiarios["Identificación"].notna()].copy()
    df_beneficiarios["Identificación"] = df_beneficiarios["Identificación"].apply(_normalizar_id)
    df_beneficiarios = df_beneficiarios[df_beneficiarios["Identificación"] != ""].copy()

    # 2. Leer Oficinas (si existe la hoja en el libro)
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
        col_cod = next((c for c in df_oficinas.columns if "código" in c.lower() or "codigo" in c.lower()), df_oficinas.columns[0])
        df_oficinas = df_oficinas.rename(columns={col_cod: "Código"})
        df_oficinas = df_oficinas[df_oficinas["Código"].notna()].copy()
        df_oficinas["Código"] = df_oficinas["Código"].str.strip().str.zfill(3)
    else:
        df_oficinas = pd.DataFrame(columns=["Código"])

    return {
        "beneficiarios": df_beneficiarios,
        "oficinas": df_oficinas
    }