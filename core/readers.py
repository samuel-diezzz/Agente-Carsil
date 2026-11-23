import io
import pandas as pd


def _ubicar_fila_encabezado(df_crudo: pd.DataFrame, palabras_clave: list[str]) -> int:
    """Busca dinámicamente en qué fila están los encabezados reales."""
    for idx in range(min(15, len(df_crudo))):
        fila_texto = " ".join(df_crudo.iloc[idx].dropna().astype(str).str.lower().tolist())
        if any(clave in fila_texto for clave in palabras_clave):
            return idx
    return 0


def leer_nomina_xlsx(bytes_xlsx: bytes) -> pd.DataFrame:
    """Lee la nómina XLSX de CARSIL GROUP detectando automáticamente la fila de encabezados."""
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
    df = df[df["Cédula de Ciudadanía"].notna()].copy()
    df["Cédula de Ciudadanía"] = df["Cédula de Ciudadanía"].str.strip()
    return df[df["Cédula de Ciudadanía"] != ""]


def leer_plantilla_xls(bytes_xls: bytes) -> dict[str, pd.DataFrame]:
    """Lee las hojas 'Beneficiarios' y 'Oficinas' de la plantilla BBVA (.xls)."""
    excel_file = pd.ExcelFile(io.BytesIO(bytes_xls), engine="xlrd")

    # 1. Leer Beneficiarios
    crudo_ben = pd.read_excel(excel_file, sheet_name="Beneficiarios", header=None, dtype=str)
    fila_ben = _ubicar_fila_encabezado(crudo_ben, ["identificación", "identificacion", "no cuenta"])

    df_beneficiarios = pd.read_excel(
        excel_file,
        sheet_name="Beneficiarios",
        skiprows=fila_ben,
        dtype=str
    )
    df_beneficiarios.columns = [str(c).strip() for c in df_beneficiarios.columns]

    col_id_banco = next(
        (c for c in df_beneficiarios.columns if "identificaci" in c.lower() or "cedula" in c.lower()),
        None
    )
    if not col_id_banco:
        raise KeyError(f"No se encontró columna 'Identificación' en Beneficiarios. Columnas: {list(df_beneficiarios.columns)}")

    df_beneficiarios = df_beneficiarios.rename(columns={col_id_banco: "Identificación"})
    df_beneficiarios = df_beneficiarios[df_beneficiarios["Identificación"].notna()].copy()
    df_beneficiarios["Identificación"] = df_beneficiarios["Identificación"].str.strip()

    # 2. Leer Oficinas
    crudo_ofi = pd.read_excel(excel_file, sheet_name="Oficinas", header=None, dtype=str)
    fila_ofi = _ubicar_fila_encabezado(crudo_ofi, ["código", "codigo"])

    df_oficinas = pd.read_excel(
        excel_file,
        sheet_name="Oficinas",
        skiprows=fila_ofi,
        dtype=str
    )
    df_oficinas.columns = [str(c).strip() for c in df_oficinas.columns]
    col_cod = next((c for c in df_oficinas.columns if "código" in c.lower() or "codigo" in c.lower()), df_oficinas.columns[0])
    df_oficinas = df_oficinas.rename(columns={col_cod: "Código"})
    df_oficinas = df_oficinas[df_oficinas["Código"].notna()].copy()
    df_oficinas["Código"] = df_oficinas["Código"].str.strip().str.zfill(3)

    return {
        "beneficiarios": df_beneficiarios,
        "oficinas": df_oficinas
    }