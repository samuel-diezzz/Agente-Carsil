import io
import sys
from pathlib import Path
from decimal import Decimal
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.readers import leer_nomina_xlsx, leer_plantilla_xls
from core.reconciler import conciliar_nomina
from core.txt_generator import generar_y_validar_txt, parsear_y_auditar_txt


def construir_excel_bytes(df: pd.DataFrame, sheet_name: str = "Sheet1") -> bytes:
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name=sheet_name)
    return buf.getvalue()


def ejecutar_pruebas_seguimiento():
    print("=" * 78)
    print("PRUEBAS DE SEGUIMIENTO - CARSIL GROUP")
    print("=" * 78)

    # 1. Monto ambiguo "1.000" bloqueado
    df_nom_1 = pd.DataFrame([
        {"Cédula de Ciudadanía": "1001", "Apellidos": "PEREZ", "Nombres": "ANA", "TOTAL A PAGAR": "1.000"},
    ])
    df_bco_1 = pd.DataFrame([
        {"Identificación": "1001", "Tipo Id": "1", "Digito V": "0", "Apellidos y Nombres": "PEREZ ANA", "Forma pago": "1", "Banco": "13", "Tipo Cuenta": "2", "No Cuenta": "836124164"},
    ])
    res_1 = conciliar_nomina(leer_nomina_xlsx(construir_excel_bytes(df_nom_1)), leer_plantilla_xls(construir_excel_bytes(df_bco_1, "Beneficiarios")))
    assert res_1["incidencias"][0]["tipo_error"] == "FORMATO_MONTO_AMBIGUO"
    print("[OK] 1. Monto ambiguo '1.000' bloqueado correctamente.")

    # 2. Encabezados 'Apellidos' y 'Nombres' (minúsculas) conservan fila sin cédula
    df_nom_2 = pd.DataFrame([
        {"Cédula de Ciudadanía": "1001", "Apellidos": "LOPEZ", "Nombres": "LUISA", "TOTAL A PAGAR": "1000.50"},
        {"Cédula de Ciudadanía": "", "Apellidos": "SIN CEDULA", "Nombres": "PEDRO", "TOTAL A PAGAR": "900000.00"},
    ])
    res_2 = conciliar_nomina(leer_nomina_xlsx(construir_excel_bytes(df_nom_2)), leer_plantilla_xls(construir_excel_bytes(df_bco_1, "Beneficiarios")))
    assert res_2["total_registros_leidos"] == 2
    assert Decimal(res_2["total_nomina_original"]) == Decimal("901000.50")
    assert Decimal(res_2["total_excluido"]) == Decimal("900000.00")
    assert Decimal(res_2["total_a_dispersar"]) == Decimal("1000.50")
    print("[OK] 2. Encabezados 'Apellidos'/'Nombres' conservan fila sin cédula y cuadre de $901,000.50.")

    # 3. Cuenta con dígitos de ancho completo rechazada
    df_bco_fw = pd.DataFrame([
        {"Identificación": "1001", "Tipo Id": "1", "Digito V": "0", "Apellidos y Nombres": "PEREZ ANA", "Forma pago": "1", "Banco": "13", "Tipo Cuenta": "2", "No Cuenta": "８３６１２４１６４"},
    ])
    res_3 = conciliar_nomina(leer_nomina_xlsx(construir_excel_bytes(df_nom_2.iloc[:1])), leer_plantilla_xls(construir_excel_bytes(df_bco_fw, "Beneficiarios")))
    assert res_3["incidencias"][0]["tipo_error"] == "CUENTA_BANCARIA_INVALIDA"
    print("[OK] 3. Cuenta con dígitos de ancho completo ('８３６１２４１６４') rechazada.")

    # 4. Tipo Cuenta '2.X' en maestro genera incidencia identificando fila y campo
    df_bco_2x = pd.DataFrame([
        {"Identificación": "1001", "Tipo Id": "1", "Digito V": "0", "Apellidos y Nombres": "PEREZ ANA", "Forma pago": "1", "Banco": "13", "Tipo Cuenta": "2.X", "No Cuenta": "836124164"},
    ])
    res_4 = conciliar_nomina(leer_nomina_xlsx(construir_excel_bytes(df_nom_2.iloc[:1])), leer_plantilla_xls(construir_excel_bytes(df_bco_2x, "Beneficiarios")))
    assert res_4["incidencias"][0]["tipo_error"] == "TIPO_CUENTA_INVALIDO"
    assert "Tipo Cuenta" in res_4["incidencias"][0]["detalle"] and "Fila" in res_4["incidencias"][0]["detalle"]
    print("[OK] 4. Tipo Cuenta '2.X' bloqueado reportando fila y campo exactos.")

    # 5. Auditoría detecta alteraciones en tipo_cuenta, forma_pago, tipo_id y digito_v
    df_nom_ok = leer_nomina_xlsx(construir_excel_bytes(df_nom_2.iloc[:1]))
    datos_bco_ok = leer_plantilla_xls(construir_excel_bytes(df_bco_1, "Beneficiarios"))
    res_ok = conciliar_nomina(df_nom_ok, datos_bco_ok)
    txt_ok, _ = generar_y_validar_txt(res_ok["pagos_validos"], res_ok["total_a_dispersar"], "nomina prueba", "BOGOTA", df_nom_ok, datos_bco_ok, res_ok)

    ln = txt_ok.splitlines()[0]
    mutaciones = {
        "tipo_id": "09" + ln[2:],
        "digito_v": ln[:11] + "9" + ln[12:],
        "forma_pago": ln[:12] + "9" + ln[13:],
        "tipo_cuenta": ln[:21] + "0009" + ln[25:],
    }
    for campo, txt_mut in mutaciones.items():
        aud = parsear_y_auditar_txt(txt_mut + "\r\n", 1, Decimal("1000.50"), df_nom_ok, datos_bco_ok, res_ok)
        assert not aud["valido"], f"No detectó alteración en {campo}"
    print("[OK] 5. Auditoría detectó alteraciones en tipo_id, digito_v, forma_pago y tipo_cuenta.")

    print("=" * 78)
    print("RESULTADO: TODAS LAS PRUEBAS DE SEGUIMIENTO SUPERADAS (5/5)")
    print("=" * 78)


if __name__ == "__main__":
    ejecutar_pruebas_seguimiento()