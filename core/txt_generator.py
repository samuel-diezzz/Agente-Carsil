import re
import unicodedata
from decimal import Decimal
import pandas as pd
from core.reconciler import (
    _obtener_valor_ci,
    parsear_monto_estricto,
    validar_cuenta_bancaria_estricta,
    validar_entero_ascii_estricto,
)


def limpiar_texto_plano(texto: str) -> str:
    """Convierte texto a ASCII seguro en mayúsculas para archivo plano bancario."""
    s = str(texto or "").replace("ñ", "n").replace("Ñ", "N")
    nfkd = unicodedata.normalize("NFD", s)
    sin_tildes = "".join(c for c in nfkd if unicodedata.category(c) != "Mn")
    return sin_tildes.encode("ascii", errors="ignore").decode("ascii").upper()


def _validar_solo_digitos_ascii(valor: str, max_len: int, nombre_campo: str, ident: str) -> str:
    limpio = str(valor or "").strip()
    if not re.fullmatch(r"[0-9]+", limpio):
        raise ValueError(f"Campo '{nombre_campo}' inválido ('{limpio}') para cédula {ident}: solo dígitos ASCII.")
    if len(limpio) > max_len:
        raise ValueError(
            f"Campo '{nombre_campo}' ('{limpio}') excede el máximo de {max_len} dígitos para cédula {ident} (no se recorta)."
        )
    return limpio


def formatear_identificacion_bbva(identificacion: str, digito_v: str = "0") -> str:
    ident_limpia = _validar_solo_digitos_ascii(identificacion, 10, "Identificación", str(identificacion))
    dv_limpio = _validar_solo_digitos_ascii(digito_v or "0", 1, "Dígito V", ident_limpia)
    if len(ident_limpia) == 10:
        return ident_limpia
    return f"{ident_limpia.zfill(9)}{dv_limpio}"


def formatear_cuenta_bbva_275(cuenta_raw: str, banco: str, ident: str = "") -> tuple[str, str, str]:
    digitos = _validar_solo_digitos_ascii(cuenta_raw, 16, "No Cuenta", ident)
    if int(digitos) == 0:
        raise ValueError(f"Cuenta bancaria en ceros para cédula {ident}.")

    banco_fmt = _validar_solo_digitos_ascii(banco, 4, "Banco", ident).zfill(4)

    if banco_fmt == "0013":
        if len(digitos) != 9:
            raise ValueError(
                f"Cuenta BBVA inválida ('{digitos}') para cédula {ident}: debe tener exactamente 9 dígitos."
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
    lineas = []

    for pago in pagos_validos:
        ident_raw = str(pago["identificacion"]).strip()
        tipo_id = _validar_solo_digitos_ascii(pago.get("tipo_id", "1"), 2, "Tipo Id", ident_raw).zfill(2)
        bloque_id = formatear_identificacion_bbva(ident_raw, pago.get("digito_v", "0"))
        forma_pago = _validar_solo_digitos_ascii(pago.get("forma_pago", "1"), 1, "Forma pago", ident_raw)
        cod_banco = _validar_solo_digitos_ascii(pago.get("banco", "13"), 4, "Banco", ident_raw).zfill(4)
        oficina, cuenta_fmt, bloque_ach = formatear_cuenta_bbva_275(pago["cuenta"], cod_banco, ident_raw)
        tipo_cuenta = _validar_solo_digitos_ascii(pago.get("tipo_cuenta", "2"), 4, "Tipo Cuenta", ident_raw).zfill(4)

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
            f"{tipo_id}{bloque_id}{forma_pago}{cod_banco}{oficina}{tipo_cuenta}"
            f"{cuenta_fmt}{bloque_ach}{campo_valor}{fecha_limite}{relleno_fecha}"
            f"{nombre}{campo_ciudad}{espacios_intermedios}{campo_concepto}"
        )

        if len(linea) != 275:
            raise ValueError(f"Error de longitud en línea ({len(linea)} != 275) para {ident_raw}")

        lineas.append(linea)

    contenido_txt = "\r\n".join(lineas) + "\r\n"

    # Validar codificación exacta de descarga (cp1252 estricto, sin '?' por reemplazo)
    try:
        bytes_descarga = contenido_txt.encode("cp1252", errors="strict")
    except UnicodeEncodeError as e:
        raise ValueError(f"El archivo TXT contiene caracteres no representables en cp1252: {e}")

    contenido_exacto_descarga = bytes_descarga.decode("cp1252", errors="strict")

    auditoria = parsear_y_auditar_txt(
        contenido_txt=contenido_exacto_descarga,
        cantidad_esperada=len(pagos_validos),
        total_esperado=Decimal(str(total_esperado)),
        df_nomina_original=df_nomina_original,
        datos_banco_original=datos_banco_original,
        resultado_conciliacion=resultado_conciliacion
    )
    if not auditoria["valido"]:
        raise ValueError(f"Fallo de integridad al releer el TXT: {auditoria['error']}")

    return contenido_exacto_descarga, auditoria


def parsear_y_auditar_txt(
    contenido_txt: str,
    cantidad_esperada: int,
    total_esperado: Decimal,
    df_nomina_original: pd.DataFrame | None = None,
    datos_banco_original: dict[str, pd.DataFrame] | None = None,
    resultado_conciliacion: dict | None = None
) -> dict:
    """
    Auditoría independiente en reversa sobre los bytes exactos de descarga (cp1252):
    - Valida estructura BBVA Cash de 275 caracteres ASCII.
    - Contrasta contra el maestro: banco, oficina, cuenta, ACH, tipo_cuenta, forma_pago, tipo_id y digito_v.
    - Recalcula independientemente conteo y totales desde df_nomina_original.
    """
    if isinstance(contenido_txt, (bytes, bytearray)):
        contenido_txt = contenido_txt.decode("cp1252", errors="strict")

    lineas = [l for l in contenido_txt.splitlines() if l]
    if len(lineas) != cantidad_esperada:
        return {
            "valido": False, "registros_leidos": len(lineas), "total_verificado": "0.00",
            "contraste_insumos_ok": False,
            "error": f"Cantidad de líneas ({len(lineas)}) != registros válidos ({cantidad_esperada})."
        }

    mapa_nomina = {}
    if df_nomina_original is not None:
        df_valid = df_nomina_original[df_nomina_original["Cédula de Ciudadanía"].str.fullmatch(r"[0-9]+", na=False)]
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
            return {"valido": False, "registros_leidos": len(lineas), "total_verificado": str(suma_recalculada), "contraste_insumos_ok": False, "error": f"Línea {idx} tiene {len(linea)} caracteres en lugar de 275."}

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

        # Validación estricta solo dígitos ASCII [0-9]
        campos_numericos = [
            tipo_id, bloque_id, forma_pago, cod_banco, oficina,
            tipo_cuenta, cuenta_bbva, bloque_ach, valor_str
        ]
        if not all(re.fullmatch(r"[0-9]+", c) for c in campos_numericos):
            return {"valido": False, "registros_leidos": len(lineas), "total_verificado": str(suma_recalculada), "contraste_insumos_ok": False, "error": f"Línea {idx}: contiene caracteres no ASCII o no numéricos en campos fijos."}
        if int(cuenta_bbva) == 0 and int(bloque_ach) == 0:
            return {"valido": False, "registros_leidos": len(lineas), "total_verificado": str(suma_recalculada), "contraste_insumos_ok": False, "error": f"Línea {idx}: cuenta bancaria en ceros."}
        if int(valor_str) <= 0:
            return {"valido": False, "registros_leidos": len(lineas), "total_verificado": str(suma_recalculada), "contraste_insumos_ok": False, "error": f"Línea {idx}: valor de pago inválido."}
        if fecha_limite != "0" * 8 or relleno_fecha != "0" * 6 or espacios != " " * 84:
            return {"valido": False, "registros_leidos": len(lineas), "total_verificado": str(suma_recalculada), "contraste_insumos_ok": False, "error": f"Línea {idx}: rellenos o posiciones fijas BBVA alteradas."}
        if not nombre.strip() or not ciudad.strip():
            return {"valido": False, "registros_leidos": len(lineas), "total_verificado": str(suma_recalculada), "contraste_insumos_ok": False, "error": f"Línea {idx}: nombre o ciudad vacíos."}

        monto_linea = Decimal(valor_str) / Decimal("100")
        suma_recalculada += monto_linea

        if mapa_nomina and mapa_banco:
            id_10 = str(int(bloque_id))
            id_9 = str(int(bloque_id[:9]))
            ident_real = id_10 if id_10 in mapa_nomina else (id_9 if id_9 in mapa_nomina else None)

            if not ident_real or ident_real not in mapa_banco:
                return {"valido": False, "registros_leidos": len(lineas), "total_verificado": str(suma_recalculada), "contraste_insumos_ok": False, "error": f"Línea {idx}: identificación '{bloque_id}' no coincide con un registro único válido en insumos."}
            if ident_real in cedulas_en_txt:
                return {"valido": False, "registros_leidos": len(lineas), "total_verificado": str(suma_recalculada), "contraste_insumos_ok": False, "error": f"Línea {idx}: pago duplicado en TXT para cédula {ident_real}."}
            cedulas_en_txt.add(ident_real)

            val_nom_raw = _obtener_valor_ci(mapa_nomina[ident_real], ["TOTAL A PAGAR", "VALOR A PAGAR", "NETO A PAGAR", "TOTAL"], None)
            monto_nom, err_m = parsear_monto_estricto(val_nom_raw)
            if err_m or monto_nom != monto_linea:
                return {"valido": False, "registros_leidos": len(lineas), "total_verificado": str(suma_recalculada), "contraste_insumos_ok": False, "error": f"Línea {idx}: monto TXT (${monto_linea}) != nómina (${monto_nom}) para cédula {ident_real}."}

            reg_bco = mapa_banco[ident_real]
            fila_b = reg_bco.get("_fila_excel", "?")

            banco_orig, err_b = validar_entero_ascii_estricto(_obtener_valor_ci(reg_bco, ["Banco"], None), "Banco", 4, fila_b)
            tc_orig, err_tc = validar_entero_ascii_estricto(_obtener_valor_ci(reg_bco, ["Tipo Cuenta"], None), "Tipo Cuenta", 4, fila_b, permitir_vacio_default="2")
            fp_orig, err_fp = validar_entero_ascii_estricto(_obtener_valor_ci(reg_bco, ["Forma pago", "Forma de pago"], None), "Forma pago", 1, fila_b, permitir_vacio_default="1")
            tid_orig, err_tid = validar_entero_ascii_estricto(_obtener_valor_ci(reg_bco, ["Tipo Id"], None), "Tipo Id", 2, fila_b, permitir_vacio_default="1")
            dv_orig, err_dv = validar_entero_ascii_estricto(_obtener_valor_ci(reg_bco, ["Digito V", "Dígito V", "DV"], None), "Digito V", 1, fila_b, permitir_vacio_default="0")
            cta_orig, _, err_cta = validar_cuenta_bancaria_estricta(_obtener_valor_ci(reg_bco, ["No Cuenta", "Número de Cuenta", "Numero de Cuenta"], None), banco_orig or "")

            if any([err_b, err_tc, err_fp, err_tid, err_dv, err_cta]):
                return {"valido": False, "registros_leidos": len(lineas), "total_verificado": str(suma_recalculada), "contraste_insumos_ok": False, "error": f"Línea {idx}: dato inválido en maestro para cédula {ident_real}."}

            of_esp, cta_esp, ach_esp = formatear_cuenta_bbva_275(cta_orig, banco_orig, ident_real)
            bloque_id_esp = formatear_identificacion_bbva(ident_real, dv_orig)

            if tipo_id != tid_orig.zfill(2):
                return {"valido": False, "registros_leidos": len(lineas), "total_verificado": str(suma_recalculada), "contraste_insumos_ok": False, "error": f"Línea {idx}: tipo_id en TXT ('{tipo_id}') != maestro ('{tid_orig.zfill(2)}') para {ident_real}."}
            if bloque_id != bloque_id_esp:
                return {"valido": False, "registros_leidos": len(lineas), "total_verificado": str(suma_recalculada), "contraste_insumos_ok": False, "error": f"Línea {idx}: identificación/dígito V en TXT ('{bloque_id}') != maestro ('{bloque_id_esp}') para {ident_real}."}
            if forma_pago != fp_orig:
                return {"valido": False, "registros_leidos": len(lineas), "total_verificado": str(suma_recalculada), "contraste_insumos_ok": False, "error": f"Línea {idx}: forma_pago en TXT ('{forma_pago}') != maestro ('{fp_orig}') para {ident_real}."}
            if tipo_cuenta != tc_orig.zfill(4):
                return {"valido": False, "registros_leidos": len(lineas), "total_verificado": str(suma_recalculada), "contraste_insumos_ok": False, "error": f"Línea {idx}: tipo_cuenta en TXT ('{tipo_cuenta}') != maestro ('{tc_orig.zfill(4)}') para {ident_real}."}
            if (cod_banco, oficina, cuenta_bbva, bloque_ach) != (banco_orig.zfill(4), of_esp, cta_esp, ach_esp):
                return {"valido": False, "registros_leidos": len(lineas), "total_verificado": str(suma_recalculada), "contraste_insumos_ok": False, "error": f"Línea {idx}: datos bancarios en TXT no coinciden con maestro para {ident_real}."}

    if suma_recalculada != total_esperado:
        return {"valido": False, "registros_leidos": len(lineas), "total_verificado": str(suma_recalculada), "contraste_insumos_ok": False, "error": f"Suma TXT (${suma_recalculada}) != total esperado (${total_esperado})."}

    # Recálculo independiente desde df_nomina_original para detectar cualquier omisión de filas
    if resultado_conciliacion is not None and df_nomina_original is not None:
        conteo_original_real = len(df_nomina_original)
        if resultado_conciliacion["total_registros_leidos"] != conteo_original_real:
            return {"valido": False, "registros_leidos": len(lineas), "total_verificado": str(suma_recalculada), "contraste_insumos_ok": False, "error": f"Omisión de filas: conciliación reportó {resultado_conciliacion['total_registros_leidos']} pero Excel original tiene {conteo_original_real}."}

        total_recalculado_excel = Decimal("0.00")
        for _, r_orig in df_nomina_original.iterrows():
            v_raw = _obtener_valor_ci(r_orig, ["TOTAL A PAGAR", "VALOR A PAGAR", "NETO A PAGAR", "TOTAL"], None)
            m_ok, _ = parsear_monto_estricto(v_raw)
            if m_ok is not None:
                total_recalculado_excel += m_ok

        total_orig_reportado = Decimal(str(resultado_conciliacion["total_nomina_original"]))
        total_excl = Decimal(str(resultado_conciliacion["total_excluido"]))
        if total_orig_reportado != total_recalculado_excel:
            return {"valido": False, "registros_leidos": len(lineas), "total_verificado": str(suma_recalculada), "contraste_insumos_ok": False, "error": f"Total original reportado (${total_orig_reportado}) != recalculado desde Excel (${total_recalculado_excel})."}
        if suma_recalculada + total_excl != total_recalculado_excel:
            return {"valido": False, "registros_leidos": len(lineas), "total_verificado": str(suma_recalculada), "contraste_insumos_ok": False, "error": f"Descuadre global: Dispersado (${suma_recalculada}) + Excluido (${total_excl}) != Excel original (${total_recalculado_excel})."}

    return {
        "valido": True,
        "registros_leidos": len(lineas),
        "total_verificado": str(suma_recalculada),
        "contraste_insumos_ok": bool(mapa_nomina and mapa_banco),
        "error": None
    }
