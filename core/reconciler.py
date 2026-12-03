import re
import unicodedata
from decimal import Decimal, ROUND_HALF_UP
import pandas as pd

TOPE_ADVERTENCIA_PAGO = Decimal("20000000.00")


def normalizar_decimal(valor) -> Decimal:
    """Convierte importes con fórmulas/decimales largos a Decimal exacto de 2 decimales."""
    if pd.isna(valor) or str(valor).strip() == "":
        return Decimal("0.00")
    limpio = str(valor).replace(",", "").strip()
    return Decimal(limpio).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def quitar_tildes(texto: str) -> str:
    """Elimina tildes y diacríticos manteniendo la Ñ intacta o normalizada para comparar."""
    nfkd = unicodedata.normalize("NFD", str(texto))
    return "".join(c for c in nfkd if unicodedata.category(c) != "Mn")


def normalizar_tokens_nombre(texto: str) -> set[str]:
    """Extrae las palabras del nombre en mayúsculas y sin tildes para comparar similitud."""
    limpio = re.sub(r"\s+", " ", quitar_tildes(texto).upper()).strip()
    return set(limpio.split(" ")) if limpio else set()


def evaluar_diferencia_nombre(nombre_nomina: str, nombre_banco: str) -> tuple[str | None, str | None]:
    """
    Compara el nombre en nómina vs maestro bancario (priorizando siempre la cédula).
    Retorna (tipo_advertencia, detalle) o (None, None) si son idénticos.
    """
    nom_clean = re.sub(r"\s+", " ", str(nombre_nomina).upper()).strip()
    bco_clean = re.sub(r"\s+", " ", str(nombre_banco).upper()).strip()

    if not nom_clean or not bco_clean or nom_clean == bco_clean:
        return None, None

    if quitar_tildes(nom_clean) == quitar_tildes(bco_clean):
        return (
            "DIFERENCIA_TILDES",
            f"Mismo nombre con distinta acentuación: Nómina '{nom_clean}' vs Banco '{bco_clean}'. Se prioriza cédula."
        )

    tokens_nom = normalizar_tokens_nombre(nom_clean)
    tokens_bco = normalizar_tokens_nombre(bco_clean)
    if tokens_nom != tokens_bco:
        return (
            "NOMBRE_DIFERENTE",
            f"Diferencia en nombres/apellidos: Nómina '{nom_clean}' vs Banco '{bco_clean}'. Se prioriza cédula y se incluye en el pago."
        )

    return None, None


def extraer_datos_cuenta_bbva(no_cuenta_raw: str, banco: str) -> tuple[str, str]:
    """Para BBVA (código 13), extrae los 3 primeros dígitos como código de oficina sin validar catálogo."""
    digitos = re.sub(r"\D", "", str(no_cuenta_raw))
    cod_oficina = digitos[:3].zfill(3) if str(banco).strip() == "13" and len(digitos) >= 3 else "000"
    return digitos, cod_oficina


def conciliar_nomina(df_nomina: pd.DataFrame, datos_banco: dict[str, pd.DataFrame]) -> dict:
    """
    Cruza la nómina de CARSIL GROUP contra la hoja 'Beneficiarios' del maestro BBVA.
    Los empleados con observación de renuncia o novedades SÍ se incluyen en el plano
    siempre que tengan cuenta bancaria válida y monto > 0.
    """
    df_maestro = datos_banco["beneficiarios"]

    incidencias = []      # Errores bloqueantes (no entran al TXT)
    advertencias = []     # Observaciones informativas (sí entran al TXT)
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

    # 2. Cruce contra Beneficiarios por Cédula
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
        obs_raw = str(row.get("OBSERVACIONES", "") or "").strip()
        obs = "" if obs_raw.lower() == "nan" else obs_raw
        monto = normalizar_decimal(row.get("TOTAL A PAGAR", "0"))
        no_cuenta = row.get("No Cuenta")

        # Bloqueante 1: Sin cuenta bancaria en el maestro (imposible generar línea TXT sin cuenta)
        if pd.isna(no_cuenta) or str(no_cuenta).strip() == "" or str(no_cuenta).strip().lower() == "nan":
            en_maestro = pd.notna(row.get("Identificación"))
            motivo = (
                "Usuario existe en maestro bancario pero NO tiene número de cuenta registrado."
                if en_maestro
                else "No existe en el maestro 'Beneficiarios' del banco (sin cuenta para dispersar)."
            )
            if obs:
                motivo += f" [Observación en nómina: {obs}]"
            incidencias.append({
                "identificacion": ident,
                "nombre": nombre_nom,
                "monto": str(monto),
                "tipo_error": "SIN_CUENTA_BANCARIA",
                "detalle": motivo
            })
            continue

        # Bloqueante 2: Monto inválido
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
        nombre_banco = str(row.get("Apellidos y Nombres", nombre_nom)).strip()

        # Advertencia 1: Observación en nómina (ej. RENUNCIA) con cuenta válida -> SÍ se paga
        if obs:
            advertencias.append({
                "identificacion": ident,
                "nombre_nomina": nombre_nom,
                "nombre_banco": nombre_banco,
                "monto": str(monto),
                "tipo_advertencia": "NOVEDAD_EN_NOMINA",
                "detalle": f"Tiene observación '{obs}' en nómina, pero cuenta con datos bancarios válidos; SÍ se incluye en el pago."
            })

        # Advertencia 2: Diferencia en tildes o nombres (se prioriza la cédula)
        tipo_adv, detalle_adv = evaluar_diferencia_nombre(nombre_nom, nombre_banco)
        if tipo_adv:
            advertencias.append({
                "identificacion": ident,
                "nombre_nomina": nombre_nom,
                "nombre_banco": nombre_banco,
                "monto": str(monto),
                "tipo_advertencia": tipo_adv,
                "detalle": detalle_adv
            })

        # Advertencia 3: Pago individual superior a $20.000.000
        if monto > TOPE_ADVERTENCIA_PAGO:
            advertencias.append({
                "identificacion": ident,
                "nombre_nomina": nombre_nom,
                "nombre_banco": nombre_banco,
                "monto": str(monto),
                "tipo_advertencia": "MONTO_SUPERA_20M",
                "detalle": (
                    f"El pago de ${monto:,.2f} supera el umbral de control de $20,000,000.00. "
                    "Se incluye en el lote pero requiere verificación."
                )
            })

        pagos_validos.append({
            "identificacion": ident,
            "tipo_id": str(row.get("Tipo Id", "1")).strip(),
            "digito_v": str(row.get("Digito V", "0")).strip(),
            "nombre": nombre_banco,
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
        "cantidad_advertencias": len(advertencias),
        "total_a_dispersar": str(total_lote),
        "pagos_validos": pagos_validos,
        "incidencias": incidencias,
        "advertencias": advertencias
    }