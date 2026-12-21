import re
import unicodedata
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import pandas as pd

TOPE_ADVERTENCIA_PAGO = Decimal("20000000.00")


def _normalizar_clave(nombre: str) -> str:
    s = unicodedata.normalize("NFD", str(nombre or ""))
    sin_tildes = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", sin_tildes).strip().lower()


def _obtener_valor_ci(row: dict | pd.Series, nombres_posibles: list[str], default=""):
    """Obtiene el valor de una columna ignorando mayúsculas/minúsculas y tildes."""
    claves = row.index if isinstance(row, pd.Series) else row.keys()
    mapa = {_normalizar_clave(k): k for k in claves}
    for candidato in nombres_posibles:
        k_norm = _normalizar_clave(candidato)
        if k_norm in mapa:
            val = row[mapa[k_norm]]
            if pd.isna(val):
                return default
            return val
    return default


def parsear_monto_estricto(valor) -> tuple[Decimal | None, str | None]:
    """
    Valida estrictamente el formato numérico ASCII del monto:
    - Rechaza comas ('1000,50', '1.000,50') y múltiples puntos.
    - Rechaza dígitos no ASCII (ancho completo).
    - Rechaza formatos ambiguos de miles/decimales con 3 dígitos tras el punto (ej. '1.000').
    """
    if pd.isna(valor):
        return None, "El campo 'TOTAL A PAGAR' está vacío."

    texto = str(valor).strip()
    if not texto or texto.lower() == "nan":
        return None, "El campo 'TOTAL A PAGAR' está vacío."

    if "," in texto:
        return None, f"Formato de monto ambiguo ('{texto}'): contiene coma decimal/miles."
    if texto.count(".") > 1:
        return None, f"Formato de monto ambiguo ('{texto}'): contiene múltiples puntos."

    # Solo dígitos ASCII [0-9]
    if not re.fullmatch(r"-?[0-9]+(\.[0-9]+)?", texto):
        return None, f"Formato de monto inválido ('{texto}'): contiene caracteres no numéricos o no ASCII."

    # Bloquear '1.000' (ambigüedad entre $1.000 miles vs $1,00 decimal)
    if re.fullmatch(r"-?[0-9]+\.[0-9]{3}", texto):
        return None, (
            f"Formato de monto ambiguo ('{texto}'): un punto seguido de exactamente 3 dígitos "
            "puede significar separador de miles o decimales. Aclare el importe."
        )

    try:
        monto = Decimal(texto).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except InvalidOperation:
        return None, f"No se pudo convertir el monto '{texto}' a decimal exacto."

    if monto <= Decimal("0.00"):
        return None, f"El monto (${monto:,.2f}) debe ser mayor a cero."

    if monto > Decimal("9999999999999.99"):
        return None, f"El monto (${monto:,.2f}) excede los 15 dígitos permitidos por el formato BBVA."

    return monto, None


def validar_entero_ascii_estricto(
    valor_raw,
    nombre_campo: str,
    max_len: int,
    fila_banco: int | str,
    valores_permitidos: set[str] | None = None,
    permitir_vacio_default: str | None = None
) -> tuple[str | None, str | None]:
    """
    Valida campos numéricos del maestro bancario SIN usar split('.')[0] permisivo.
    Solo acepta dígitos ASCII [0-9] o sufijo exacto '.0+' generado por Excel.
    Valores como '2.X' se rechazan reportando fila y campo exactos.
    """
    if pd.isna(valor_raw) or str(valor_raw).strip() == "" or str(valor_raw).strip().lower() == "nan":
        if permitir_vacio_default is not None:
            return permitir_vacio_default, None
        return None, f"Fila {fila_banco} del maestro bancario, campo '{nombre_campo}': está vacío."

    texto = str(valor_raw).strip()
    if re.fullmatch(r"[0-9]+\.0+", texto):
        texto = texto.split(".")[0]

    if not re.fullmatch(r"[0-9]+", texto):
        return None, (
            f"Fila {fila_banco} del maestro bancario, campo '{nombre_campo}': "
            f"valor inválido ('{texto}'). Solo se permiten dígitos ASCII."
        )

    if len(texto) > max_len:
        return None, (
            f"Fila {fila_banco} del maestro bancario, campo '{nombre_campo}': "
            f"'{texto}' excede la longitud máxima de {max_len} dígitos."
        )

    if valores_permitidos is not None and texto not in valores_permitidos:
        return None, (
            f"Fila {fila_banco} del maestro bancario, campo '{nombre_campo}': "
            f"valor '{texto}' no permitido (esperados: {sorted(valores_permitidos)})."
        )

    return texto, None


def validar_cuenta_bancaria_estricta(no_cuenta_raw, banco: str) -> tuple[str | None, str, str | None]:
    """
    Valida el número de cuenta usando estrictamente dígitos ASCII [0-9]:
    - Rechaza dígitos de ancho completo (ej. '８３６１２４１６４'), letras o espacios.
    - BBVA (código '13'): exige exactamente 9 dígitos.
    - Otros bancos (ACH): exige entre 6 y 16 dígitos numéricos.
    """
    if pd.isna(no_cuenta_raw):
        return None, "", "No tiene número de cuenta registrado en el maestro bancario."

    texto = str(no_cuenta_raw).strip()
    if not texto or texto.lower() == "nan":
        return None, "", "No tiene número de cuenta registrado en el maestro bancario."

    if re.fullmatch(r"[0-9]+\.0+", texto):
        texto = texto.split(".")[0]

    if not re.fullmatch(r"[0-9]+", texto):
        return None, "", (
            f"Cuenta bancaria inválida ('{texto}'): contiene caracteres no numéricos, espacios "
            "o dígitos especiales no ASCII (ancho completo)."
        )

    if int(texto) == 0:
        return None, "", f"Cuenta bancaria inválida ('{texto}'): no puede estar compuesta solo por ceros."

    banco_norm = str(banco).strip().zfill(4)
    if banco_norm == "0013":
        if len(texto) != 9:
            return None, "", (
                f"Cuenta BBVA inválida ('{texto}'): tiene {len(texto)} dígitos y BBVA exige exactamente 9 dígitos (no se recorta)."
            )
        return texto, texto[:3].zfill(3), None

    if len(texto) < 6 or len(texto) > 16:
        return None, "", (
            f"Cuenta ACH inválida ('{texto}'): tiene {len(texto)} dígitos y debe estar entre 6 y 16 dígitos (no se recorta)."
        )

    return texto, "000", None


def quitar_tildes(texto: str) -> str:
    nfkd = unicodedata.normalize("NFD", str(texto))
    return "".join(c for c in nfkd if unicodedata.category(c) != "Mn")


def normalizar_tokens_nombre(texto: str) -> set[str]:
    limpio = re.sub(r"\s+", " ", quitar_tildes(texto).upper()).strip()
    return set(limpio.split(" ")) if limpio else set()


def evaluar_diferencia_nombre(nombre_nomina: str, nombre_banco: str) -> tuple[str | None, str | None]:
    nom_clean = re.sub(r"\s+", " ", str(nombre_nomina).upper()).strip()
    bco_clean = re.sub(r"\s+", " ", str(nombre_banco).upper()).strip()

    if not nom_clean or not bco_clean or nom_clean == bco_clean:
        return None, None

    if quitar_tildes(nom_clean) == quitar_tildes(bco_clean):
        return (
            "DIFERENCIA_TILDES",
            f"Distinta acentuación: Nómina '{nom_clean}' vs Banco '{bco_clean}'. Se prioriza cédula."
        )

    if normalizar_tokens_nombre(nom_clean) != normalizar_tokens_nombre(bco_clean):
        return (
            "NOMBRE_DIFERENTE",
            f"Diferencia en nombres/apellidos: Nómina '{nom_clean}' vs Banco '{bco_clean}'. Se prioriza cédula y se paga."
        )

    return None, None


def conciliar_nomina(df_nomina: pd.DataFrame, datos_banco: dict[str, pd.DataFrame]) -> dict:
    """
    Concilia la nómina contra el maestro bancario con controles estrictos de integridad,
    duplicidad en ambos archivos, formatos monetarios, dígitos ASCII y campos bancarios.
    """
    df_maestro = datos_banco["beneficiarios"]

    incidencias = []
    advertencias = []
    pagos_validos = []

    total_nomina_original = Decimal("0.00")
    total_excluido = Decimal("0.00")
    total_lote = Decimal("0.00")

    # 1. Detectar cédulas duplicadas en el MAESTRO BANCARIO
    duplicados_maestro = set(
        df_maestro[df_maestro.duplicated(subset=["Identificación"], keep=False)]["Identificación"].tolist()
    )
    df_maestro_unico = df_maestro[~df_maestro["Identificación"].isin(duplicados_maestro)].copy()

    # 2. Detectar cédulas duplicadas en la NÓMINA (solo entre filas con cédula ASCII válida)
    con_cedula_mask = df_nomina["Cédula de Ciudadanía"].str.fullmatch(r"[0-9]+", na=False)
    duplicados_nomina = set(
        df_nomina[con_cedula_mask & df_nomina.duplicated(subset=["Cédula de Ciudadanía"], keep=False)][
            "Cédula de Ciudadanía"
        ].tolist()
    )

    mapa_maestro = df_maestro_unico.set_index("Identificación").to_dict(orient="index")

    for _, row in df_nomina.iterrows():
        fila_excel = row.get("_fila_excel", "?")
        ident = str(row.get("Cédula de Ciudadanía", "")).strip()
        ident_raw = str(row.get("Cédula_Raw", ident)).strip()

        apellidos = str(_obtener_valor_ci(row, ["APELLIDOS", "APELLIDO"], "") or "").strip()
        nombres = str(_obtener_valor_ci(row, ["NOMBRES", "NOMBRE"], "") or "").strip()
        nombre_nom = f"{apellidos} {nombres}".strip()
        if not nombre_nom:
            nombre_nom = str(_obtener_valor_ci(row, ["APELLIDOS Y NOMBRES"], "") or "").strip() or "(Sin nombre)"

        obs_raw = str(_obtener_valor_ci(row, ["OBSERVACIONES", "OBSERVACION"], "") or "").strip()
        obs = "" if obs_raw.lower() == "nan" else obs_raw

        valor_total_raw = _obtener_valor_ci(row, ["TOTAL A PAGAR", "VALOR A PAGAR", "NETO A PAGAR", "TOTAL"], None)
        monto_valido, error_monto = parsear_monto_estricto(valor_total_raw)
        monto_contable = monto_valido if monto_valido is not None else Decimal("0.00")
        total_nomina_original += monto_contable
        monto_str = str(monto_valido) if monto_valido is not None else str(valor_total_raw or "0")

        # Bloqueante A: Fila sin cédula o cédula no ASCII
        if not ident or not re.fullmatch(r"[0-9]+", ident):
            total_excluido += monto_contable
            incidencias.append({
                "fila_excel": fila_excel,
                "identificacion": ident_raw or "SIN_CEDULA",
                "nombre": nombre_nom,
                "monto": monto_str,
                "tipo_error": "SIN_CEDULA",
                "detalle": f"Fila {fila_excel} sin cédula válida ('{ident_raw}'). Registro bloqueado y conservado en auditoría."
            })
            continue

        # Bloqueante B: Cédula duplicada en nómina
        if ident in duplicados_nomina:
            total_excluido += monto_contable
            incidencias.append({
                "fila_excel": fila_excel,
                "identificacion": ident,
                "nombre": nombre_nom,
                "monto": monto_str,
                "tipo_error": "DUPLICADO_NOMINA",
                "detalle": "Cédula duplicada en el archivo de nómina."
            })
            continue

        # Bloqueante C: Cédula duplicada en el maestro bancario
        if ident in duplicados_maestro:
            total_excluido += monto_contable
            incidencias.append({
                "fila_excel": fila_excel,
                "identificacion": ident,
                "nombre": nombre_nom,
                "monto": monto_str,
                "tipo_error": "DUPLICADO_MAESTRO_BANCARIO",
                "detalle": "La cédula aparece repetida en el maestro 'Beneficiarios' del banco. Bloqueado hasta depurar."
            })
            continue

        # Bloqueante D: Formato de monto ambiguo o inválido
        if error_monto is not None:
            incidencias.append({
                "fila_excel": fila_excel,
                "identificacion": ident,
                "nombre": nombre_nom,
                "monto": monto_str,
                "tipo_error": "FORMATO_MONTO_AMBIGUO",
                "detalle": error_monto
            })
            continue

        # Bloqueante E: No existe en maestro bancario
        if ident not in mapa_maestro:
            total_excluido += monto_valido
            motivo = "No existe en el maestro 'Beneficiarios' del banco."
            if obs:
                motivo += f" [Observación en nómina: {obs}]"
            incidencias.append({
                "fila_excel": fila_excel,
                "identificacion": ident,
                "nombre": nombre_nom,
                "monto": str(monto_valido),
                "tipo_error": "NO_EXISTE_EN_MAESTRO",
                "detalle": motivo
            })
            continue

        datos_bco = mapa_maestro[ident]
        fila_banco = datos_bco.get("_fila_excel", "?")

        # Bloqueante F: Validación estricta de Banco, Tipo Cuenta, Forma pago, Tipo Id y Digito V
        banco, err_banco = validar_entero_ascii_estricto(
            _obtener_valor_ci(datos_bco, ["Banco"], None),
            nombre_campo="Banco",
            max_len=4,
            fila_banco=fila_banco
        )
        if err_banco or int(banco) == 0:
            total_excluido += monto_valido
            incidencias.append({
                "fila_excel": fila_banco,
                "identificacion": ident,
                "nombre": nombre_nom,
                "monto": str(monto_valido),
                "tipo_error": "BANCO_INVALIDO",
                "detalle": err_banco or f"Fila {fila_banco} del maestro bancario, campo 'Banco': no puede ser 0."
            })
            continue

        tipo_cuenta, err_tc = validar_entero_ascii_estricto(
            _obtener_valor_ci(datos_bco, ["Tipo Cuenta"], None),
            nombre_campo="Tipo Cuenta",
            max_len=4,
            fila_banco=fila_banco,
            permitir_vacio_default="2"
        )
        if err_tc:
            total_excluido += monto_valido
            incidencias.append({
                "fila_excel": fila_banco,
                "identificacion": ident,
                "nombre": nombre_nom,
                "monto": str(monto_valido),
                "tipo_error": "TIPO_CUENTA_INVALIDO",
                "detalle": err_tc
            })
            continue

        forma_pago, err_fp = validar_entero_ascii_estricto(
            _obtener_valor_ci(datos_bco, ["Forma pago", "Forma de pago"], None),
            nombre_campo="Forma pago",
            max_len=1,
            fila_banco=fila_banco,
            permitir_vacio_default="1"
        )
        if err_fp:
            total_excluido += monto_valido
            incidencias.append({
                "fila_excel": fila_banco,
                "identificacion": ident,
                "nombre": nombre_nom,
                "monto": str(monto_valido),
                "tipo_error": "FORMA_PAGO_INVALIDA",
                "detalle": err_fp
            })
            continue

        tipo_id, err_tid = validar_entero_ascii_estricto(
            _obtener_valor_ci(datos_bco, ["Tipo Id"], None),
            nombre_campo="Tipo Id",
            max_len=2,
            fila_banco=fila_banco,
            permitir_vacio_default="1"
        )
        if err_tid:
            total_excluido += monto_valido
            incidencias.append({
                "fila_excel": fila_banco,
                "identificacion": ident,
                "nombre": nombre_nom,
                "monto": str(monto_valido),
                "tipo_error": "TIPO_ID_INVALIDO",
                "detalle": err_tid
            })
            continue

        digito_v, err_dv = validar_entero_ascii_estricto(
            _obtener_valor_ci(datos_bco, ["Digito V", "Dígito V", "DV"], None),
            nombre_campo="Digito V",
            max_len=1,
            fila_banco=fila_banco,
            permitir_vacio_default="0"
        )
        if err_dv:
            total_excluido += monto_valido
            incidencias.append({
                "fila_excel": fila_banco,
                "identificacion": ident,
                "nombre": nombre_nom,
                "monto": str(monto_valido),
                "tipo_error": "DIGITO_V_INVALIDO",
                "detalle": err_dv
            })
            continue

        # Bloqueante G: Cuenta bancaria inválida (solo ASCII [0-9], sin recortar ni volver ceros)
        cuenta_ok, cod_oficina, error_cuenta = validar_cuenta_bancaria_estricta(
            _obtener_valor_ci(datos_bco, ["No Cuenta", "Número de Cuenta", "Numero de Cuenta"], None),
            banco
        )
        if error_cuenta is not None:
            total_excluido += monto_valido
            motivo = f"Fila {fila_banco} del maestro bancario, campo 'No Cuenta': {error_cuenta}"
            if obs:
                motivo += f" [Observación en nómina: {obs}]"
            incidencias.append({
                "fila_excel": fila_banco,
                "identificacion": ident,
                "nombre": nombre_nom,
                "monto": str(monto_valido),
                "tipo_error": "CUENTA_BANCARIA_INVALIDA",
                "detalle": motivo
            })
            continue

        nombre_banco = str(_obtener_valor_ci(datos_bco, ["Apellidos y Nombres"], nombre_nom) or nombre_nom).strip()

        # Advertencias no bloqueantes
        if obs:
            advertencias.append({
                "identificacion": ident,
                "nombre_nomina": nombre_nom,
                "nombre_banco": nombre_banco,
                "monto": str(monto_valido),
                "tipo_advertencia": "NOVEDAD_EN_NOMINA",
                "detalle": f"Tiene observación '{obs}', pero cuenta con datos bancarios válidos; SÍ se incluye en el pago."
            })

        tipo_adv, detalle_adv = evaluar_diferencia_nombre(nombre_nom, nombre_banco)
        if tipo_adv:
            advertencias.append({
                "identificacion": ident,
                "nombre_nomina": nombre_nom,
                "nombre_banco": nombre_banco,
                "monto": str(monto_valido),
                "tipo_advertencia": tipo_adv,
                "detalle": detalle_adv
            })

        if monto_valido > TOPE_ADVERTENCIA_PAGO:
            advertencias.append({
                "identificacion": ident,
                "nombre_nomina": nombre_nom,
                "nombre_banco": nombre_banco,
                "monto": str(monto_valido),
                "tipo_advertencia": "MONTO_SUPERA_20M",
                "detalle": f"El pago de ${monto_valido:,.2f} supera el umbral de $20,000,000.00. Se incluye pero requiere verificación."
            })

        pagos_validos.append({
            "identificacion": ident,
            "tipo_id": tipo_id,
            "digito_v": digito_v,
            "nombre": nombre_banco,
            "forma_pago": forma_pago,
            "banco": banco,
            "tipo_cuenta": tipo_cuenta,
            "cuenta": cuenta_ok,
            "cod_oficina": cod_oficina,
            "monto": monto_valido,
            "email": str(_obtener_valor_ci(datos_bco, ["E-mail (Opcional)", "Email", "Correo"], "") or "").strip()
        })
        total_lote += monto_valido

    return {
        "total_registros_leidos": len(df_nomina),
        "cantidad_validos": len(pagos_validos),
        "cantidad_incidencias": len(incidencias),
        "cantidad_advertencias": len(advertencias),
        "total_nomina_original": str(total_nomina_original),
        "total_excluido": str(total_excluido),
        "total_a_dispersar": str(total_lote),
        "pagos_validos": pagos_validos,
        "incidencias": incidencias,
        "advertencias": advertencias
    }
