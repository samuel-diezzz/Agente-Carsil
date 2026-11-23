import re
from decimal import Decimal, ROUND_HALF_UP
import pandas as pd


def normalizar_decimal(valor) -> Decimal:
    """Convierte importes con fórmulas/decimales largos a Decimal exacto de 2 decimales."""
    if pd.isna(valor) or str(valor).strip() == "":
        return Decimal("0.00")
    limpio = str(valor).replace(",", "").strip()
    return Decimal(limpio).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def extraer_datos_cuenta_bbva(no_cuenta_raw: str, banco: str) -> tuple[str, str]:
    """Para BBVA (código 13), extrae los 3 primeros dígitos como código de oficina."""
    digitos = re.sub(r"\D", "", str(no_cuenta_raw))
    cod_oficina = digitos[:3].zfill(3) if str(banco).strip() == "13" and len(digitos) >= 3 else "000"
    return digitos, cod_oficina


def conciliar_nomina(df_nomina: pd.DataFrame, datos_banco: dict[str, pd.DataFrame]) -> dict:
    """Cruza la nómina de CARSIL GROUP contra la hoja 'Beneficiarios' del maestro BBVA."""
    df_maestro = datos_banco["beneficiarios"]
    oficinas_validas = set(datos_banco["oficinas"]["Código"].tolist())

    incidencias = []
    pagos_validos = []
    total_lote = Decimal("0.00")

    # 1. Detectar cédulas duplicadas en nómina
    duplicados = df_nomina[df_nomina.duplicated(subset=["Cédula de Ciudadanía"], keep=False)]
    for _, row in duplicados.iterrows():
        nombre_completo = f"{row.get('APELLIDOS', '')} {row.get('NOMBRES', '')}".strip()
        incidencias.append({
            "identificacion": row.get("Cédula de Ciudadanía", ""),
            "nombre": nombre_completo,
            "monto": str(normalizar_decimal(row.get("TOTAL A PAGAR", "0"))),
            "tipo_error": "DUPLICADO_NOMINA",
            "detalle": "Cédula duplicada en el archivo de nómina."
        })

    df_nom_limpia = df_nomina.drop_duplicates(subset=["Cédula de Ciudadanía"], keep=False)

    # 2. Cruce contra Beneficiarios
    cruce = pd.merge(
        df_nom_limpia,
        df_maestro,
        left_on="Cédula de Ciudadanía",
        right_on="Identificación",
        how="left"
    )

    for _, row in cruce.iterrows():
        ident = row.get("Cédula de Ciudadanía", "")
        nombre_nom = f"{row.get('APELLIDOS', '')} {row.get('NOMBRES', '')}".strip()
        obs = str(row.get("OBSERVACIONES", "") or "").strip()
        monto = normalizar_decimal(row.get("TOTAL A PAGAR", "0"))
        no_cuenta = row.get("No Cuenta")

        if pd.isna(no_cuenta) or str(no_cuenta).strip() == "":
            motivo = "No existe en el maestro 'Beneficiarios' del banco."
            if obs and obs.lower() != "nan":
                motivo += f" (Observación en nómina: {obs})"
            incidencias.append({
                "identificacion": ident,
                "nombre": nombre_nom,
                "monto": str(monto),
                "tipo_error": "NO_EN_MAESTRO",
                "detalle": motivo
            })
            continue

        if monto <= Decimal("0.00"):
            incidencias.append({
                "identificacion": ident,
                "nombre": nombre_nom,
                "monto": str(monto),
                "tipo_error": "MONTO_INVALIDO",
                "detalle": "El total a pagar es menor o igual a cero."
            })
            continue

        banco = str(row.get("Banco", "")).strip()
        cuenta_limpia, cod_oficina = extraer_datos_cuenta_bbva(no_cuenta, banco)

        if banco == "13" and cod_oficina not in oficinas_validas:
            incidencias.append({
                "identificacion": ident,
                "nombre": nombre_nom,
                "monto": str(monto),
                "tipo_error": "OFICINA_BBVA_INVALIDA",
                "detalle": f"El prefijo de oficina '{cod_oficina}' de la cuenta {cuenta_limpia} no existe en el catálogo."
            })
            continue

        pagos_validos.append({
            "identificacion": ident,
            "tipo_id": str(row.get("Tipo Id", "1")).strip(),
            "digito_v": str(row.get("Digito V", "0")).strip(),
            "nombre": str(row.get("Apellidos y Nombres", nombre_nom)).strip(),
            "forma_pago": str(row.get("Forma pago", "1")).strip(),
            "banco": banco,
            "tipo_cuenta": str(row.get("Tipo Cuenta", "2")).strip(),
            "cuenta": cuenta_limpia,
            "cod_oficina": cod_oficina,
            "monto": monto,
            "email": str(row.get("E-mail (Opcional)", "") or "").strip()
        })
        total_lote += monto

    return {
        "total_registros_leidos": len(df_nomina),
        "cantidad_validos": len(pagos_validos),
        "cantidad_incidencias": len(incidencias),
        "total_a_dispersar": str(total_lote),
        "pagos_validos": pagos_validos,
        "incidencias": incidencias
    }