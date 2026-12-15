import io
import sys
from pathlib import Path
from decimal import Decimal
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.readers import leer_nomina_xlsx, leer_plantilla_xls
from core.reconciler import conciliar_nomina
from core.txt_generator import generar_y_validar_txt, parsear_y_auditar_txt
from app import calcular_firma_archivos


def construir_excel_bytes(df: pd.DataFrame, sheet_name: str = "Sheet1") -> bytes:
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name=sheet_name)
    return buf.getvalue()


def ejecutar_bateria_pruebas():
    print("=" * 78)
    print("PRUEBAS DE AUDITORIA Y FORMATO BBVA CASH (275 CHARS) - CARSIL GROUP")
    print("=" * 78)

    df_nom_raw = pd.DataFrame([
        {"Cédula de Ciudadanía": "1193525647", "APELLIDOS": "LÓPEZ RAMÍREZ", "NOMBRES": "LUISA FERNANDA", "TOTAL A PAGAR": "1500000", "OBSERVACIONES": ""},
        {"Cédula de Ciudadanía": "42969914", "APELLIDOS": "GOMEZ", "NOMBRES": "CARLOS", "TOTAL A PAGAR": "2500000.50", "OBSERVACIONES": ""},
        {"Cédula de Ciudadanía": "1003", "APELLIDOS": "PEREZ", "NOMBRES": "JUAN", "TOTAL A PAGAR": "1200000", "OBSERVACIONES": ""},
        {"Cédula de Ciudadanía": "1004", "APELLIDOS": "DIAZ", "NOMBRES": "ANA", "TOTAL A PAGAR": "1000,50", "OBSERVACIONES": ""},
        {"Cédula de Ciudadanía": "1005", "APELLIDOS": "RUIZ", "NOMBRES": "PEDRO", "TOTAL A PAGAR": "1.000,50", "OBSERVACIONES": ""},
        {"Cédula de Ciudadanía": "1006", "APELLIDOS": "TORRES", "NOMBRES": "MARIA", "TOTAL A PAGAR": "1800000", "OBSERVACIONES": ""},
        {"Cédula de Ciudadanía": "1007", "APELLIDOS": "MORALES", "NOMBRES": "LUIS", "TOTAL A PAGAR": "1900000", "OBSERVACIONES": ""},
        {"Cédula de Ciudadanía": "", "APELLIDOS": "SIN DOCUMENTO", "NOMBRES": "EMPLEADO", "TOTAL A PAGAR": "900000", "OBSERVACIONES": ""},
    ])

    df_bco_raw = pd.DataFrame([
        {"Identificación": "1193525647", "Tipo Id": "1", "Digito V": "0", "Apellidos y Nombres": "LOPEZ RAMIREZ LUISA FERNANDA", "Forma pago": "1", "Banco": "13", "Tipo Cuenta": "2", "No Cuenta": "836124164", "E-mail (Opcional)": ""},
        {"Identificación": "42969914", "Tipo Id": "1", "Digito V": "5", "Apellidos y Nombres": "GOMEZ CARLOS", "Forma pago": "1", "Banco": "7", "Tipo Cuenta": "2", "No Cuenta": "12345678901", "E-mail (Opcional)": ""},
        {"Identificación": "1003", "Tipo Id": "1", "Digito V": "0", "Apellidos y Nombres": "PEREZ JUAN", "Forma pago": "1", "Banco": "13", "Tipo Cuenta": "2", "No Cuenta": "915000111", "E-mail (Opcional)": ""},
        {"Identificación": "1003", "Tipo Id": "1", "Digito V": "0", "Apellidos y Nombres": "PEREZ JUAN", "Forma pago": "1", "Banco": "13", "Tipo Cuenta": "2", "No Cuenta": "915000222", "E-mail (Opcional)": ""},
        {"Identificación": "1004", "Tipo Id": "1", "Digito V": "0", "Apellidos y Nombres": "DIAZ ANA", "Forma pago": "1", "Banco": "13", "Tipo Cuenta": "2", "No Cuenta": "915000333", "E-mail (Opcional)": ""},
        {"Identificación": "1005", "Tipo Id": "1", "Digito V": "0", "Apellidos y Nombres": "RUIZ PEDRO", "Forma pago": "1", "Banco": "13", "Tipo Cuenta": "2", "No Cuenta": "915000444", "E-mail (Opcional)": ""},
        {"Identificación": "1006", "Tipo Id": "1", "Digito V": "0", "Apellidos y Nombres": "TORRES MARIA", "Forma pago": "1", "Banco": "13", "Tipo Cuenta": "2", "No Cuenta": "ABC-123", "E-mail (Opcional)": ""},
        {"Identificación": "1007", "Tipo Id": "1", "Digito V": "0", "Apellidos y Nombres": "MORALES LUIS", "Forma pago": "1", "Banco": "13", "Tipo Cuenta": "2", "No Cuenta": "836124164999", "E-mail (Opcional)": ""},
    ])

    bytes_nom = construir_excel_bytes(df_nom_raw)
    bytes_bco = construir_excel_bytes(df_bco_raw, sheet_name="Beneficiarios")

    df_nom = leer_nomina_xlsx(bytes_nom)
    datos_bco = leer_plantilla_xls(bytes_bco)
    res = conciliar_nomina(df_nom, datos_bco)

    errores_por_id = {inc["identificacion"]: inc["tipo_error"] for inc in res["incidencias"]}

    assert errores_por_id.get("1003") == "DUPLICADO_MAESTRO_BANCARIO"
    print("[OK] 1. Duplicado en maestro bancario (1003) detectado y bloqueado.")

    assert errores_por_id.get("1004") == "FORMATO_MONTO_AMBIGUO"
    assert errores_por_id.get("1005") == "FORMATO_MONTO_AMBIGUO"
    print("[OK] 2. Montos ambiguos ('1000,50' y '1.000,50') rechazados.")

    assert errores_por_id.get("1006") == "CUENTA_BANCARIA_INVALIDA"
    assert errores_por_id.get("1007") == "CUENTA_BANCARIA_INVALIDA"
    print("[OK] 3. Cuentas inválidas ('ABC-123' y BBVA >9 dígitos) bloqueadas sin recortar ni volver ceros.")

    assert calcular_firma_archivos(bytes_nom, bytes_bco) != calcular_firma_archivos(bytes_nom + b" ", bytes_bco)
    print("[OK] 4. Cambio de archivos invalida estado anterior mediante huella SHA-256.")

    assert res["total_registros_leidos"] == 8
    assert errores_por_id.get("SIN_CEDULA") == "SIN_CEDULA"
    assert Decimal(res["total_nomina_original"]) == Decimal("9800000.50")
    print("[OK] 5. Empleado sin cédula conservado en conteo (8) y total original ($9,800,000.50).")

    txt, aud = generar_y_validar_txt(
        pagos_validos=res["pagos_validos"],
        total_esperado=res["total_a_dispersar"],
        concepto="nomina prueba",
        df_nomina_original=df_nom,
        datos_banco_original=datos_bco,
        resultado_conciliacion=res
    )
    lineas = txt.splitlines()
    assert len(lineas) == 2
    assert all(len(l) == 275 for l in lineas)
    assert lineas[0][17:21] == "0836" and lineas[0][25:34] == "001241640"
    assert lineas[1][2:12] == "0429699145" and lineas[1][34:50] == "0000012345678901"
    print("[OK] 6. Formato posicional BBVA Cash (275 chars) verificado exactamente.")

    txt_falso = txt.replace("000000150000000", "000000999999900")
    aud_falsa = parsear_y_auditar_txt(txt_falso, 2, Decimal("4000000.50"), df_nom, datos_bco, res)
    assert not aud_falsa["valido"]
    print(f"[OK] 7. Auditoría en reversa bloqueó manipulación ficticia: {aud_falsa['error']}")

    print("=" * 78)
    print("RESULTADO FINAL: TODAS LAS PRUEBAS SUPERADAS EXITOSAMENTE (7/7)")
    print("=" * 78)


if __name__ == "__main__":
    ejecutar_bateria_pruebas()