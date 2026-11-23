from decimal import Decimal


def formatear_identificacion_bbva(identificacion: str, digito_v: str = "0") -> str:
    """
    Ocupa exactamente 10 posiciones (indices 2 a 12):
    - Si la cédula tiene 10 dígitos (ej. 1193525647), ocupa las 10 posiciones completas.
    - Si tiene 9 dígitos o menos (ej. 42969914), se rellena a 9 con ceros + 1 dígito de verificación.
    """
    ident_limpia = str(identificacion).strip()
    dv_limpio = str(digito_v or "0").strip()[:1]
    if len(ident_limpia) >= 10:
        return ident_limpia[:10]
    return f"{ident_limpia.zfill(9)}{dv_limpio}"


def formatear_cuenta_bbva_275(cuenta_raw: str, banco: str) -> tuple[str, str]:
    """
    Transforma una cuenta BBVA de 9 dígitos (ej. 836124164) al formato exacto del plano:
    - Oficina (4 chars): '0836'
    - Cuenta (9 chars): '001241640' ('00' + últimos 6 dígitos + '0')
    """
    digitos = "".join(ch for ch in str(cuenta_raw) if ch.isdigit())
    if str(banco).strip().zfill(4) == "0013" and len(digitos) == 9:
        oficina = digitos[:3].zfill(4)
        cuenta_fmt = f"00{digitos[3:]}0"
        return oficina, cuenta_fmt
    return "0000", digitos.zfill(9)[:9]


def generar_y_validar_txt(
    pagos_validos: list[dict],
    total_esperado: str,
    concepto: str = "nomina noviembre",
    ciudad: str = "BOGOTA"
) -> tuple[str, dict]:
    """
    Genera el archivo plano TXT de 275 caracteres por línea (formato BBVA Cash Colombia)
    y ejecuta la auditoría en reversa sobre los importes y conteos.
    """
    lineas = []

    for pago in pagos_validos:
        tipo_id = str(pago.get("tipo_id", "1")).strip().zfill(2)[:2]
        bloque_id = formatear_identificacion_bbva(
            pago["identificacion"],
            pago.get("digito_v", "0")
        )
        forma_pago = str(pago.get("forma_pago", "1")).strip()[:1]
        cod_banco = str(pago.get("banco", "13")).strip().zfill(4)[:4]
        oficina, cuenta_fmt = formatear_cuenta_bbva_275(pago["cuenta"], cod_banco)
        tipo_cuenta = str(pago.get("tipo_cuenta", "2")).strip().zfill(4)[:4]
        relleno_ach = "0" * 16

        # Valor en centavos a 15 posiciones (13 enteros + 2 decimales)
        valor_centavos = int(Decimal(str(pago["monto"])) * 100)
        campo_valor = f"{valor_centavos:015d}"

        fecha_limite = "0" * 8
        relleno_fecha = "0" * 6
        nombre = str(pago["nombre"]).upper().ljust(36)[:36]
        campo_ciudad = str(ciudad).upper().ljust(36)[:36]
        espacios_intermedios = " " * 84
        campo_concepto = str(concepto).ljust(40)[:40]

        linea = (
            f"{tipo_id}"
            f"{bloque_id}"
            f"{forma_pago}"
            f"{cod_banco}"
            f"{oficina}"
            f"{tipo_cuenta}"
            f"{cuenta_fmt}"
            f"{relleno_ach}"
            f"{campo_valor}"
            f"{fecha_limite}"
            f"{relleno_fecha}"
            f"{nombre}"
            f"{campo_ciudad}"
            f"{espacios_intermedios}"
            f"{campo_concepto}"
        )

        if len(linea) != 275:
            raise ValueError(f"Error de longitud en línea ({len(linea)} != 275) para {pago['identificacion']}")

        lineas.append(linea)

    # Salto de línea estándar Windows (CRLF) igual que Planocash.txt
    contenido_txt = "\r\n".join(lineas) + "\r\n"

    # Auditoría en reversa (Parser TXT)
    auditoria = parsear_y_auditar_txt(contenido_txt, len(pagos_validos), Decimal(total_esperado))
    if not auditoria["valido"]:
        raise ValueError(f"Fallo de integridad al releer el TXT: {auditoria['error']}")

    return contenido_txt, auditoria


def parsear_y_auditar_txt(contenido_txt: str, cantidad_esperada: int, total_esperado: Decimal) -> dict:
    """Relee cada línea de 275 caracteres, extrae el valor en posiciones [50:65] y verifica el total."""
    lineas = [l for l in contenido_txt.splitlines() if l]

    suma_recalculada = Decimal("0.00")
    for idx, linea in enumerate(lineas):
        if len(linea) != 275:
            return {
                "valido": False,
                "registros_leidos": len(lineas),
                "total_verificado": str(suma_recalculada),
                "error": f"Línea {idx + 1} tiene {len(linea)} caracteres en lugar de 275."
            }
        centavos = int(linea[50:65])
        suma_recalculada += (Decimal(centavos) / Decimal("100"))

    coincide_cantidad = len(lineas) == cantidad_esperada
    coincide_total = suma_recalculada == total_esperado

    return {
        "valido": coincide_cantidad and coincide_total,
        "registros_leidos": len(lineas),
        "total_verificado": str(suma_recalculada),
        "error": None if (coincide_cantidad and coincide_total) else "Diferencia en totales o conteo."
    }