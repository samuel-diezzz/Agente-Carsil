import re
import unicodedata
from decimal import Decimal
import pandas as pd
from core.reconciler import parsear_monto_estricto, validar_cuenta_bancaria_estricta


def limpiar_texto_plano(texto: str) -> str:
    """Convierte texto a ASCII seguro en mayúsculas para archivo plano bancario."""
    s = str(texto or "").replace("ñ", "n").replace("Ñ", "N")
    nfkd = unicodedata.normalize("NFD", s)
    sin_tildes = "".join(c for c in nfkd if unicodedata.category(c) != "Mn")
    return sin_tildes.upper()


def _validar_solo_digitos(valor: str, max_len: int, nombre_campo: str, ident: str) -> str:
    limpio = str(valor or "").strip()
    if not re.fullmatch(r"\d+", limpio):
        raise ValueError(f"Campo '{nombre_campo}' inválido ('{limpio}') para cédula {ident}.")
    if len(limpio) > max_len:
        raise ValueError(
            f"Campo '{nombre_campo}' ('{limpio}') excede el máximo de {max_len} dígitos para cédula {ident} (no se recorta)."
        )
    return limpio


def formatear_identificacion_bbva(identificacion: str, digito_v: str = "0") -> str:
    """
    Ocupa exactamente 10 posiciones (indices 2 a 12):
    - Si la cédula tiene 10 dígitos (ej. 1193525647), ocupa las 10 posiciones completas.
    - Si tiene 9 dígitos o menos (ej. 42969914), se rellena a 9 con ceros + 1 dígito de verificación.
    - Si supera 10 dígitos o no es numérica, lanza error sin recortar.
    """
    ident_limpia = _validar_solo_digitos(identificacion, 10, "Identificación", str(identificacion))
    dv_limpio = _validar_solo_digitos(digito_v or "0", 1, "Dígito V", ident_limpia)
    if len(ident_limpia) == 10:
        return ident_limpia
    return f"{ident_limpia.zfill(9)}{dv_limpio}"


def formatear_cuenta_bbva_275(cuenta_raw: str, banco: str, ident: str = "") -> tuple[str, str, str]:
    """
    Formatea oficina (4), cuenta BBVA (9) y bloque ACH (16) SIN recortar ni convertir entradas inválidas en ceros:
    - Para BBVA ('0013'): exige exactamente 9 dígitos -> oficina '0XXX', cuenta '00YYYYYY0', ACH '0'*16.
    - Para otros bancos (ACH): exige entre 6 y 16 dígitos numéricos:
        * Si tiene <= 9 dígitos: cuenta_fmt = digitos.zfill(9), bloque_ach = '0'*16.
        * Si tiene 10 a 16 dígitos: cuenta_fmt = '0'*9, bloque_ach = digitos.zfill(16) (sin truncar).
    """
    digitos = _validar_solo_digitos(cuenta_raw, 16, "No Cuenta", ident)
    if int(digitos) == 0:
        raise ValueError(f"Cuenta bancaria en ceros para cédula {ident}.")

    banco_fmt = _validar_solo_digitos(banco, 4, "Banco", ident).zfill(4)

    if banco_fmt == "0013":
        if len(digitos) != 9:
            raise ValueError(
                f"Cuenta BBVA inválida ('{digitos}') para cédula {ident}: debe tener exactamente 9 dígitos (tiene {len(digitos)})."
            )
        oficina = digitos[:3].zfill(4)
        cuenta_fmt = f"00{digitos[3:]}0"
        bloque_ach = "0" * 16
        return oficina, cuenta_fmt, bloque_ach

    if len(digitos) < 6:
        raise ValueError(f"Cuenta ACH inválida ('{digitos}') para cédula {ident}: mínimo 6 dígitos.")

    if len(digitos) <= 9:
        return "0000", digitos.zfill(9), "0" * 16

    return "0000", "0" * 9, digitos.zfill(16)


def generar_y_validar_txt(
    pagos_validos: list[dict],
    total_esperado: str,
    concepto: str = "nomina noviembre",
    ciudad: str = "BOGOTA",
    df_nomina_original: pd.DataFrame | None = None,
    datos_banco_original: dict[str, pd.DataFrame] | None = None,
    resultado_conciliacion: dict | None = None
) -> tuple[str, dict]:
    """
    Genera el archivo plano TXT de 275 caracteres por línea (formato BBVA Cash Colombia)
    y ejecuta la auditoría en reversa contra el formato BBVA y los insumos originales.
    """
    lineas = []

    for pago in pagos_validos:
        ident_raw = str(pago["identificacion"]).strip()
        tipo_id = _validar_solo_digitos(pago.get("tipo_id", "1"), 2, "Tipo Id", ident_raw).zfill(2)
        bloque_id = formatear_identificacion_bbva(ident_raw, pago.get("digito_v", "0"))
        forma_pago = _validar_solo_digitos(pago.get("forma_pago", "1"), 1, "Forma pago", ident_raw)
        cod_banco = _validar_solo_digitos(pago.get("banco", "13"), 4, "Banco", ident_raw).zfill(4)
        oficina, cuenta_fmt, bloque_ach = formatear_cuenta_bbva_275(pago["cuenta"], cod_banco, ident_raw)
        tipo_cuenta = _validar_solo_digitos(pago.get("tipo_cuenta", "2"), 4, "Tipo Cuenta", ident_raw).zfill(4)

        monto_dec = Decimal(str(pago["monto"]))
        if monto_dec <= Decimal("0.00"):
            raise ValueError(f"Monto no positivo ({monto_dec}) para cédula {ident_raw}.")
        valor_centavos = int((monto_dec * 100).to_integral_value())
        campo_valor = f"{valor_centavos:015d}"
        if len(campo_valor) != 15:
            raise ValueError(f"Monto excede 15 dígitos en centavos para cédula {ident_raw}.")

        fecha_limite = "0" * 8
        relleno_fecha = "0" * 6
        nombre = limpiar_texto_plano(pago["nombre"]).ljust(36)[:36]
        campo_ciudad = limpiar_texto_plano(ciudad).ljust(36)[:36]
        espacios_intermedios = " " * 84
        campo_concepto = limpiar_texto_plano(concepto).ljust(40)[:40]

        linea = (
            f"{tipo_id}"
            f"{bloque_id}"
            f"{forma_pago}"
            f"{cod_banco}"
            f"{oficina}"
            f"{tipo_cuenta}"
            f"{cuenta_fmt}"
            f"{bloque_ach}"
            f"{campo_valor}"
            f"{fecha_limite}"
            f"{relleno_fecha}"
            f"{nombre}"
            f"{campo_ciudad}"
            f"{espacios_intermedios}"
            f"{campo_concepto}"
        )

        if len(linea) != 275:
            raise ValueError(f"Error de longitud en línea ({len(linea)} != 275) para {ident_raw}")

        lineas.append(linea)

    contenido_txt = "\r\n".join(lineas) + "\r\n"

    auditoria = parsear_y_auditar_txt(
        contenido_txt=contenido_txt,
        cantidad_esperada=len(pagos_validos),
        total_esperado=Decimal(str(total_esperado)),
        df_nomina_original=df_nomina_original,
        datos_banco_original=datos_banco_original,
        resultado_conciliacion=resultado_conciliacion
    )
    if not auditoria["valido"]:
        raise ValueError(f"Fallo de integridad al releer el TXT: {auditoria['error']}")

    return contenido_txt, auditoria


def parsear_y_auditar_txt(
    contenido_txt: str,
    cantidad_esperada: int,
    total_esperado: Decimal,
    df_nomina_original: pd.DataFrame | None = None,
    datos_banco_original: dict[str, pd.DataFrame] | None = None,
    resultado_conciliacion: dict | None = None
) -> dict:
    """
    Auditoría independiente en reversa sobre el formato BBVA Cash (275 caracteres):
    - Valida estructura posicional completa [0:275].
    - Contrasta cada línea contra el Excel de nómina y el maestro bancario original.
    - Verifica cuadre global (Dispersado + Excluido == Nómina Original).
    """
    lineas = [l for l in contenido_txt.splitlines() if l]

    if len(lineas) != cantidad_esperada:
        return {
            "valido": False,
            "registros_leidos": len(lineas),
            "total_verificado": "0.00",
            "contraste_insumos_ok": False,
            "error": f"Cantidad de líneas ({len(lineas)}) != registros válidos ({cantidad_esperada})."
        }

    mapa_nomina = {}
    if df_nomina_original is not None:
        df_valid = df_nomina_original[df_nomina_original["Cédula de Ciudadanía"].str.fullmatch(r"\d+", na=False)]
        dups_nom = set(df_valid[df_valid.duplicated(subset=["Cédula de Ciudadanía"], keep=False)]["Cédula de Ciudadanía"])
        df_valid = df_valid[~df_valid["Cédula de Ciudadanía"].isin(dups_nom)]
        mapa_nomina = df_valid.set_index("Cédula de Ciudadanía").to_dict(orient="index")

    mapa_banco = {}
    if datos_banco_original is not None:
        df_bco = datos_banco_original["beneficiarios"]
        dups_bco = set(df_bco[df_bco.duplicated(subset=["Identificación"], keep=False)]["Identificación"])
        df_bco = df_bco[~df_bco["Identificación"].isin(dups_bco)]
        mapa_banco = df_bco.set_index("Identificación").to_dict(orient="index")

    cedulas_en_txt = set()
    suma_recalculada = Decimal("0.00")

    for idx, linea in enumerate(lineas, start=1):
        if len(linea) != 275:
            return {
                "valido": False,
                "registros_leidos": len(lineas),
                "total_verificado": str(suma_recalculada),
                "contraste_insumos_ok": False,
                "error": f"Línea {idx} tiene {len(linea)} caracteres en lugar de 275."
            }

        tipo_id = linea[0:2]
        bloque_id = linea[2:12]
        forma_pago = linea[12:13]
        cod_banco = linea[13:17]
        oficina = linea[17:21]
        tipo_cuenta = linea[21:25]
        cuenta_bbva = linea[25:34]
        bloque_ach = linea[34:50]
        valor_str = linea[50:65]
        fecha_limite = linea[65:73]
        relleno_fecha = linea[73:79]
        nombre = linea[79:115]
        ciudad = linea[115:151]
        espacios = linea[151:235]

        # Validación estricta de posiciones BBVA
        if not (tipo_id.isdigit() and bloque_id.isdigit() and forma_pago.isdigit() and cod_banco.isdigit()):
            return {"valido": False, "registros_leidos": len(lineas), "total_verificado": str(suma_recalculada), "contraste_insumos_ok": False, "error": f"Línea {idx}: encabezado numérico inválido."}
        if not (oficina.isdigit() and tipo_cuenta.isdigit() and cuenta_bbva.isdigit() and bloque_ach.isdigit()):
            return {"valido": False, "registros_leidos": len(lineas), "total_verificado": str(suma_recalculada), "contraste_insumos_ok": False, "error": f"Línea {idx}: campos bancarios no numéricos."}
        if int(cuenta_bbva) == 0 and int(bloque_ach) == 0:
            return {"valido": False, "registros_leidos": len(lineas), "total_verificado": str(suma_recalculada), "contraste_insumos_ok": False, "error": f"Línea {idx}: cuenta bancaria en ceros."}
        if not valor_str.isdigit() or int(valor_str) <= 0:
            return {"valido": False, "registros_leidos": len(lineas), "total_verificado": str(suma_recalculada), "contraste_insumos_ok": False, "error": f"Línea {idx}: valor de pago inválido."}
        if fecha_limite != "0" * 8 or relleno_fecha != "0" * 6 or espacios != " " * 84:
            return {"valido": False, "registros_leidos": len(lineas), "total_verificado": str(suma_recalculada), "contraste_insumos_ok": False, "error": f"Línea {idx}: rellenos o posiciones fijas BBVA alteradas."}
        if not nombre.strip() or not ciudad.strip():
            return {"valido": False, "registros_leidos": len(lineas), "total_verificado": str(suma_recalculada), "contraste_insumos_ok": False, "error": f"Línea {idx}: nombre o ciudad vacíos."}

        monto_linea = Decimal(valor_str) / Decimal("100")
        suma_recalculada += monto_linea

        # Contraste contra insumos originales (si fueron provistos)
        if mapa_nomina and mapa_banco:
            # Resolver cédula (10 dígitos directos o 9 dígitos + 1 DV)
            id_10 = str(int(bloque_id))
            id_9 = str(int(bloque_id[:9]))
            ident_real = id_10 if id_10 in mapa_nomina else (id_9 if id_9 in mapa_nomina else None)

            if not ident_real or ident_real not in mapa_banco:
                return {"valido": False, "registros_leidos": len(lineas), "total_verificado": str(suma_recalculada), "contraste_insumos_ok": False, "error": f"Línea {idx}: identificación '{bloque_id}' no coincide con un registro único válido en insumos."}

            if ident_real in cedulas_en_txt:
                return {"valido": False, "registros_leidos": len(lineas), "total_verificado": str(suma_recalculada), "contraste_insumos_ok": False, "error": f"Línea {idx}: pago duplicado en TXT para cédula {ident_real}."}
            cedulas_en_txt.add(ident_real)

            monto_nom, err_m = parsear_monto_estricto(mapa_nomina[ident_real].get("TOTAL A PAGAR"))
            if err_m or monto_nom != monto_linea:
                return {"valido": False, "registros_leidos": len(lineas), "total_verificado": str(suma_recalculada), "contraste_insumos_ok": False, "error": f"Línea {idx}: monto TXT (${monto_linea}) != nómina (${monto_nom}) para cédula {ident_real}."}

            reg_bco = mapa_banco[ident_real]
            banco_orig = str(reg_bco.get("Banco", "")).strip().split(".")[0]
            cta_orig, _, err_cta = validar_cuenta_bancaria_estricta(reg_bco.get("No Cuenta"), banco_orig)
            if err_cta:
                return {"valido": False, "registros_leidos": len(lineas), "total_verificado": str(suma_recalculada), "contraste_insumos_ok": False, "error": f"Línea {idx}: cuenta inválida en maestro para {ident_real}."}

            of_esp, cta_esp, ach_esp = formatear_cuenta_bbva_275(cta_orig, banco_orig, ident_real)
            if (cod_banco, oficina, cuenta_bbva, bloque_ach) != (banco_orig.zfill(4), of_esp, cta_esp, ach_esp):
                return {"valido": False, "registros_leidos": len(lineas), "total_verificado": str(suma_recalculada), "contraste_insumos_ok": False, "error": f"Línea {idx}: datos bancarios en TXT no coinciden con maestro para cédula {ident_real}."}

    if suma_recalculada != total_esperado:
        return {
            "valido": False,
            "registros_leidos": len(lineas),
            "total_verificado": str(suma_recalculada),
            "contraste_insumos_ok": False,
            "error": f"Suma TXT (${suma_recalculada}) != total esperado (${total_esperado})."
        }

    if resultado_conciliacion is not None:
        total_orig = Decimal(str(resultado_conciliacion["total_nomina_original"]))
        total_excl = Decimal(str(resultado_conciliacion["total_excluido"]))
        if suma_recalculada + total_excl != total_orig:
            return {
                "valido": False,
                "registros_leidos": len(lineas),
                "total_verificado": str(suma_recalculada),
                "contraste_insumos_ok": False,
                "error": f"Descuadre global: Dispersado (${suma_recalculada}) + Excluido (${total_excl}) != Original (${total_orig})."
            }

    return {
        "valido": True,
        "registros_leidos": len(lineas),
        "total_verificado": str(suma_recalculada),
        "contraste_insumos_ok": bool(mapa_nomina and mapa_banco),
        "error": None
    }