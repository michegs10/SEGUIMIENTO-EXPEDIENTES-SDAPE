from __future__ import annotations

import hashlib
import json
import re
import unicodedata

import altair as alt
import gspread
import pandas as pd
import streamlit as st


# =============================================================================
# CONFIGURACIÓN GENERAL
# =============================================================================
APP_VERSION = "1.24.0"

st.set_page_config(
    page_title="Expedientes por año de creación",
    page_icon="📊",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown(
    """
    <style>
      .block-container {max-width: 1450px; padding-top: 1.5rem; padding-bottom: 2rem;}
      .titulo-principal {text-align:center; color:#17324D; font-weight:750; margin-bottom:.2rem;}
      .subtitulo {text-align:center; color:#718096; margin-bottom:1.5rem;}
      .barra-azul {background:#287FB4; color:white; text-align:center; font-weight:750;
        padding:9px 12px; border-radius:7px 7px 0 0; margin-top:8px;}
      div[data-testid="stMetric"] {background:#FFFFFF; border:1px solid #D9E2EC;
        border-bottom:4px solid #287FB4; border-radius:9px; padding:12px 15px;}
      div[data-testid="stTabs"] button {font-weight:600;}
      .nota {font-size:0.86rem; color:#687A8D; margin-top: 0.25rem; margin-bottom: 0.5rem;}
      .tarjeta-lateral {background:#F8FAFC; border:1px solid #D9E2EC; border-left:4px solid #287FB4;
        border-radius:8px; padding:12px 14px; margin-top:4px;}
    </style>
    """,
    unsafe_allow_html=True,
)


# =============================================================================
# CONEXIÓN DIRECTA A GOOGLE SHEETS
# =============================================================================
@st.cache_data(ttl=120, show_spinner=False)
def cargar_google_sheets(
    spreadsheet_id: str,
    nombre_pestana: str,
    huella_credenciales: str,
) -> pd.DataFrame:
    """Lee una pestaña privada de Google Sheets con una cuenta de servicio."""
    del huella_credenciales
    credenciales = dict(st.secrets["gcp_service_account"])
    cliente = gspread.service_account_from_dict(credenciales)
    hoja = cliente.open_by_key(spreadsheet_id).worksheet(nombre_pestana)
    valores = hoja.get_all_values()

    if not valores:
        return pd.DataFrame()

    encabezados = []
    usados: dict[str, int] = {}
    for indice, valor in enumerate(valores[0], start=1):
        nombre = str(valor).strip() or f"Columna_{indice}"
        usados[nombre] = usados.get(nombre, 0) + 1
        if usados[nombre] > 1:
            nombre = f"{nombre}_{usados[nombre]}"
        encabezados.append(nombre)

    filas = valores[1:]
    return pd.DataFrame(filas, columns=encabezados)


# =============================================================================
# FUNCIONES DE NORMALIZACIÓN Y ANÁLISIS
# =============================================================================
COLUMNAS_SALIDA = [
    "Expediente",
    "Fecha de creación",
    "Fecha de cierre",
    "Año",
    "Procedimiento",
    "Equipo",
    "Brigada",
    "Estado",
    "Estado normalizado",
]

NOMBRES_MESES = {
    1: "01 - Enero",
    2: "02 - Febrero",
    3: "03 - Marzo",
    4: "04 - Abril",
    5: "05 - Mayo",
    6: "06 - Junio",
    7: "07 - Julio",
    8: "08 - Agosto",
    9: "09 - Septiembre",
    10: "10 - Octubre",
    11: "11 - Noviembre",
    12: "12 - Diciembre",
}

MODELOS_PROYECCION = [
    "Híbrido estacional (Actual + Año anterior)",
    "Ritmo lineal en curso",
    "Estacionalidad del año anterior",
    "Conservador (-15% sobre híbrido)",
    "Optimista (+15% sobre híbrido)",
]


def normalizar_texto(valor: object) -> str:
    if valor is None or pd.isna(valor):
        return ""
    texto = str(valor).strip().upper()
    texto = unicodedata.normalize("NFKD", texto)
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    texto = re.sub(r"[^A-Z0-9]+", " ", texto)
    return re.sub(r"\s+", " ", texto).strip()


def clave_alfabetica(valor: object) -> tuple[str, str]:
    return (normalizar_texto(valor), str(valor).upper())


def es_estado_archivado(estado_nombre: str) -> bool:
    """Retorna True si el estado corresponde a ARCHIVADO (o variantes)."""
    return bool(re.search(r"\bARCHIVAD[OA]S?\b", normalizar_texto(estado_nombre)))


def es_estado_cerrado(estado_norm: str) -> bool:
    """Retorna True si el estado indica cierre, archivo o resolución final."""
    return bool(
        re.search(
            r"\b(?:ARCHIVAD[OA]S?|CERRAD[OA]S?|CONCLUID[OA]S?|FINALIZAD[OA]S?|RESUELT[OA]S?|CONSENTID[OA]S?|EMITID[OA]S?)\b",
            estado_norm,
        )
    )


def valor_inicial_estado(estado_nombre: str, valor_defecto_global: bool) -> bool:
    """Por defecto ARCHIVADO inicia desmarcado; los demás siguen el valor global."""
    if es_estado_archivado(estado_nombre):
        return False
    return valor_defecto_global


def detectar_columna(columnas: list[str], alias: list[str]) -> str | None:
    mapa = {normalizar_texto(c): c for c in columnas}
    for nombre in alias:
        encontrada = mapa.get(normalizar_texto(nombre))
        if encontrada is not None:
            return encontrada
    return None


def detectar_mapeo_columnas(columnas: list[str]) -> dict[str, str | None]:
    alias = {
        "expediente": ["expediente", "Expediente", "N° Expediente", "Nro Expediente", "Número de expediente"],
        "fecha_creacion": ["Fec_Creacion", "Fecha de creación", "Fecha Creacion", "Fec Creacion", "Fecha ingreso"],
        "fecha_cierre": [
            "Fec_Cierre",
            "Fecha de cierre",
            "Fecha Cierre",
            "Fec Cierre",
            "Fecha archivo",
            "Fecha resolucion",
            "Fecha de resolución",
        ],
        "anio_creacion": ["Año de creación", "Año Creacion", "Anio", "Año"],
        "procedimiento": [
            "tramite_inicio",
            "tramite inicio",
            "Procedimiento",
            "Tipo de procedimiento",
            "Nombre del procedimiento",
            "Trámite",
            "Tramite",
        ],
        "equipo": ["equipo", "Equipo", "Equipo de trabajo", "Responsable técnico", "Área", "Area"],
        "brigada": ["brigada", "Brigada", "Brigada asignada", "Equipo / Brigada"],
        "estado": ["estado", "Estado", "Estado actual", "Situación", "Situacion"],
    }
    return {campo: detectar_columna(columnas, nombres) for campo, nombres in alias.items()}


def sugerir_columna_equipo(
    origen: pd.DataFrame,
    columnas: list[str],
    col_expediente: str | None,
    col_estado: str | None,
    col_procedimiento: str | None,
    candidata_actual: str | None,
) -> str | None:
    """Sugiere una columna para Equipo evitando Estado, Procedimiento, Expediente o IDs únicos."""
    prohibidas = {c for c in (col_expediente, col_estado, col_procedimiento) if c}

    if candidata_actual and candidata_actual not in prohibidas:
        serie_cand = origen[candidata_actual].fillna("").astype(str).str.strip()
        no_vacios = serie_cand[serie_cand.ne("")]
        if no_vacios.empty or no_vacios.nunique() < max(len(no_vacios), 2):
            return candidata_actual

    total_filas = max(len(origen), 1)
    for col in columnas:
        if col in prohibidas:
            continue
        serie_norm = origen[col].fillna("").astype(str).str.strip()
        no_vacios = serie_norm[serie_norm.ne("")]
        if no_vacios.empty:
            continue
        unicos = no_vacios.nunique()
        if unicos < len(no_vacios) and (unicos / total_filas) < 0.5:
            return col

    return None


def sugerir_columna_procedimiento(
    origen: pd.DataFrame,
    columnas: list[str],
    col_expediente: str | None,
    col_equipo: str | None,
    col_estado: str | None,
    candidata_actual: str | None,
) -> str | None:
    """Sugiere una columna para Procedimiento evitando Expediente, Equipo, Estado e IDs únicos."""
    prohibidas = {c for c in (col_expediente, col_equipo, col_estado) if c}

    if candidata_actual and candidata_actual not in prohibidas:
        serie_cand = origen[candidata_actual].fillna("").astype(str).str.strip()
        no_vacios = serie_cand[serie_cand.ne("")]
        if no_vacios.empty or no_vacios.nunique() < max(len(no_vacios), 2):
            return candidata_actual

    total_filas = max(len(origen), 1)
    for col in columnas:
        if col in prohibidas:
            continue
        serie_norm = origen[col].fillna("").astype(str).str.strip()
        no_vacios = serie_norm[serie_norm.ne("")]
        if no_vacios.empty:
            continue
        unicos = no_vacios.nunique()
        if unicos < len(no_vacios) and (unicos / total_filas) < 0.5:
            return col

    return None


def preparar_datos(
    origen: pd.DataFrame,
    mapeo: dict[str, str | None],
) -> tuple[pd.DataFrame, dict[str, int]]:
    if origen.empty:
        return pd.DataFrame(columns=COLUMNAS_SALIDA), {
            "filas_origen": 0,
            "duplicados_expediente": 0,
            "fechas_invalidas": 0,
            "sin_anio": 0,
        }

    requeridas = ["expediente", "equipo", "estado"]
    faltantes = [campo for campo in requeridas if not mapeo.get(campo)]
    if faltantes:
        raise ValueError("No se identificó la(s) columna(s): " + ", ".join(faltantes))
    if not mapeo.get("fecha_creacion") and not mapeo.get("anio_creacion"):
        raise ValueError("Se necesita una columna Fecha de creación o Año de creación.")

    def serie(campo: str) -> pd.Series:
        columna = mapeo.get(campo)
        if columna and columna in origen.columns:
            return origen[columna].copy()
        return pd.Series([""] * len(origen), index=origen.index, dtype="object")

    salida = pd.DataFrame(index=origen.index)
    salida["Expediente"] = serie("expediente").fillna("").astype(str).str.strip()
    salida["Procedimiento"] = (
        serie("procedimiento").fillna("").astype(str).str.strip().replace("", "SIN ESPECIFICAR")
    )
    salida["Equipo"] = serie("equipo").fillna("").astype(str).str.strip().replace("", "SIN EQUIPO")
    salida["Brigada"] = (
        serie("brigada").fillna("").astype(str).str.strip().replace("", "SIN BRIGADA")
    )
    salida["Estado"] = serie("estado").fillna("").astype(str).str.strip().replace("", "SIN ESTADO")

    if mapeo.get("fecha_creacion"):
        fechas = pd.to_datetime(
            serie("fecha_creacion"), errors="coerce", dayfirst=True, format="mixed"
        )
    else:
        fechas = pd.Series(pd.NaT, index=origen.index, dtype="datetime64[ns]")

    if mapeo.get("fecha_cierre"):
        fechas_cierre = pd.to_datetime(
            serie("fecha_cierre"), errors="coerce", dayfirst=True, format="mixed"
        )
    else:
        fechas_cierre = pd.Series(pd.NaT, index=origen.index, dtype="datetime64[ns]")

    salida["Fecha de creación"] = fechas
    salida["Fecha de cierre"] = fechas_cierre

    if mapeo.get("anio_creacion"):
        anios_raw = serie("anio_creacion").astype(str).str.extract(r"((?:19|20)\d{2})", expand=False)
        anios_aux = pd.to_numeric(anios_raw, errors="coerce")
    else:
        anios_aux = pd.Series(float("nan"), index=origen.index)

    salida["Año"] = fechas.dt.year.fillna(anios_aux)
    salida["Estado normalizado"] = salida["Estado"].map(normalizar_texto)

    filas_origen = len(salida)
    salida = salida[salida["Expediente"].ne("")].copy()

    fechas_invalidas = int(salida["Fecha de creación"].isna().sum()) if mapeo.get("fecha_creacion") else 0

    duplicados = int(salida["Expediente"].duplicated(keep="last").sum())
    if duplicados:
        salida = salida.drop_duplicates(subset=["Expediente"], keep="last")

    sin_anio = int(salida["Año"].isna().sum())
    salida = salida.dropna(subset=["Año"]).copy()
    salida["Año"] = salida["Año"].astype(int)
    salida = salida.sort_values(["Año", "Expediente"], ascending=[True, True]).reset_index(drop=True)
    salida = salida[COLUMNAS_SALIDA]

    calidad = {
        "filas_origen": filas_origen,
        "duplicados_expediente": duplicados,
        "fechas_invalidas": fechas_invalidas,
        "sin_anio": sin_anio,
    }
    return salida, calidad


def construir_matriz(datos: pd.DataFrame, dimension: str) -> pd.DataFrame:
    if dimension not in {"Procedimiento", "Equipo", "Estado"}:
        raise ValueError("La dimensión debe ser Procedimiento, Equipo o Estado.")
    if datos.empty:
        return pd.DataFrame()

    base = datos.copy()
    base[dimension] = base[dimension].replace("", "SIN ESPECIFICAR")
    matriz = pd.pivot_table(
        base,
        index=dimension,
        columns="Año",
        values="Expediente",
        aggfunc=pd.Series.nunique,
        fill_value=0,
    )
    matriz = matriz.reindex(sorted(matriz.columns), axis=1)
    matriz["TOTAL"] = matriz.sum(axis=1).astype(int)

    orden_alfabetico = sorted(matriz.index, key=clave_alfabetica)
    matriz = matriz.reindex(orden_alfabetico)

    total = matriz.sum(axis=0).to_frame().T
    total.index = ["TOTAL GENERAL"]
    total = total.astype(int)
    resultado = pd.concat([matriz.astype(int), total], axis=0)
    resultado.index.name = dimension
    return resultado


def construir_equipos_con_brigadas(
    datos: pd.DataFrame,
    equipos_expandidos: set[str],
) -> tuple[pd.DataFrame, list[str]]:
    """Construye tabla con Equipo y debajo sus Brigadas en filas, y Años de creación en columnas."""
    if datos.empty:
        return pd.DataFrame(), []

    base = datos.copy()
    base["Equipo"] = base["Equipo"].replace("", "SIN EQUIPO")
    base["Brigada"] = base["Brigada"].replace("", "SIN BRIGADA")

    anios = sorted(base["Año"].unique().tolist())
    equipos_ordenados = sorted(base["Equipo"].unique().tolist(), key=clave_alfabetica)

    filas_visibles: list[dict[str, object]] = []

    for eq in equipos_ordenados:
        sub_eq = base[base["Equipo"] == eq]
        piv_eq = pd.pivot_table(
            sub_eq,
            index="Brigada",
            columns="Año",
            values="Expediente",
            aggfunc=pd.Series.nunique,
            fill_value=0,
        ).reindex(columns=anios, fill_value=0)

        brigadas_ordenadas = sorted(piv_eq.index.tolist(), key=clave_alfabetica)
        piv_eq = piv_eq.reindex(brigadas_ordenadas).astype(int)

        esta_expandido = eq in equipos_expandidos
        icono = "▾" if esta_expandido else "▸"

        fila_eq: dict[str, object] = {
            "Equipo / Brigada": f"{icono} {eq}",
            "Tipo": "EQUIPO",
        }
        total_eq = 0
        for anio in anios:
            val_anio = int(sub_eq[sub_eq["Año"] == anio]["Expediente"].nunique())
            fila_eq[str(anio)] = val_anio
            total_eq += val_anio
        fila_eq["TOTAL"] = total_eq
        filas_visibles.append(fila_eq)

        if esta_expandido:
            for bri in brigadas_ordenadas:
                fila_bri: dict[str, object] = {
                    "Equipo / Brigada": f"    └─ {bri}",
                    "Tipo": "BRIGADA",
                }
                total_bri = 0
                for anio in anios:
                    val_bri = int(piv_eq.loc[bri, anio])
                    fila_bri[str(anio)] = val_bri
                    total_bri += val_bri
                fila_bri["TOTAL"] = total_bri
                filas_visibles.append(fila_bri)

    fila_total_gral: dict[str, object] = {
        "Equipo / Brigada": "TOTAL GENERAL",
        "Tipo": "TOTAL",
    }
    total_gral = 0
    for anio in anios:
        val_g = int(base[base["Año"] == anio]["Expediente"].nunique())
        fila_total_gral[str(anio)] = val_g
        total_gral += val_g
    fila_total_gral["TOTAL"] = total_gral
    filas_visibles.append(fila_total_gral)

    return pd.DataFrame(filas_visibles), equipos_ordenados


def mostrar_equipos_con_brigadas(df_tabla: pd.DataFrame, nombre_archivo: str) -> None:
    if df_tabla.empty:
        st.info("No hay expedientes para los estados seleccionados.")
        return

    tipos = df_tabla["Tipo"].tolist()
    visible = df_tabla.drop(columns=["Tipo"]).copy()

    def estilo_fila(fila: pd.Series) -> list[str]:
        tipo = tipos[fila.name]
        if tipo == "EQUIPO":
            return [
                "background-color: #DCE7F2; color: #162B40; font-weight: 700; "
                "border-top: 1px solid #B8CCE0;"
            ] * len(fila)
        if tipo == "TOTAL":
            return [
                "background-color: #EBF1F6; color: #17324D; font-weight: 800; "
                "border-top: 2px solid #287FB4;"
            ] * len(fila)
        return [
            "background-color: #FFFFFF; color: #334E68; font-weight: 400;"
        ] * len(fila)

    altura_tabla = min(650, 42 + len(visible) * 34)
    st.dataframe(
        visible.style.apply(estilo_fila, axis=1),
        width="stretch",
        hide_index=True,
        height=altura_tabla,
    )

    csv_bytes = visible.to_csv(index=False).encode("utf-8-sig")
    st.download_button(
        label=f"⬇️ Descargar {nombre_archivo} (.csv)",
        data=csv_bytes,
        file_name=f"{nombre_archivo}.csv",
        mime="text/csv",
    )


def construir_equipos_con_estados(
    datos: pd.DataFrame,
    equipos_expandidos: set[str],
) -> tuple[pd.DataFrame, list[str]]:
    """Construye tabla donde cada Equipo muestra o contrae sus Estados por Año, ordenados de la A a la Z."""
    if datos.empty:
        return pd.DataFrame(), []

    base = datos.copy()
    base["Equipo"] = base["Equipo"].replace("", "SIN EQUIPO")
    base["Estado"] = base["Estado"].replace("", "SIN ESTADO")

    anios = sorted(base["Año"].unique().tolist())
    equipos_ordenados = sorted(base["Equipo"].unique().tolist(), key=clave_alfabetica)

    filas_visibles: list[dict[str, object]] = []

    for eq in equipos_ordenados:
        sub_eq = base[base["Equipo"] == eq]
        piv_eq = pd.pivot_table(
            sub_eq,
            index="Estado",
            columns="Año",
            values="Expediente",
            aggfunc=pd.Series.nunique,
            fill_value=0,
        ).reindex(columns=anios, fill_value=0)

        estados_ordenados = sorted(piv_eq.index.tolist(), key=clave_alfabetica)
        piv_eq = piv_eq.reindex(estados_ordenados).astype(int)

        esta_expandido = eq in equipos_expandidos
        icono = "▾" if esta_expandido else "▸"

        fila_eq: dict[str, object] = {
            "Equipo / Estado": f"{icono} {eq}",
            "Tipo": "EQUIPO",
        }
        total_eq = 0
        for anio in anios:
            val_anio = int(piv_eq[anio].sum())
            fila_eq[str(anio)] = val_anio
            total_eq += val_anio
        fila_eq["TOTAL"] = total_eq
        filas_visibles.append(fila_eq)

        if esta_expandido:
            for est in estados_ordenados:
                fila_est: dict[str, object] = {
                    "Equipo / Estado": f"    └─ {est}",
                    "Tipo": "ESTADO",
                }
                total_est = 0
                for anio in anios:
                    val_est = int(piv_eq.loc[est, anio])
                    fila_est[str(anio)] = val_est
                    total_est += val_est
                fila_est["TOTAL"] = total_est
                filas_visibles.append(fila_est)

    fila_total_gral: dict[str, object] = {
        "Equipo / Estado": "TOTAL GENERAL",
        "Tipo": "TOTAL",
    }
    total_gral = 0
    for anio in anios:
        val_g = int(base[base["Año"] == anio]["Expediente"].nunique())
        fila_total_gral[str(anio)] = val_g
        total_gral += val_g
    fila_total_gral["TOTAL"] = total_gral
    filas_visibles.append(fila_total_gral)

    return pd.DataFrame(filas_visibles), equipos_ordenados


def mostrar_equipos_con_estados(df_equipos: pd.DataFrame, nombre_archivo: str) -> None:
    if df_equipos.empty:
        st.info("No hay expedientes para los estados seleccionados.")
        return

    tipos = df_equipos["Tipo"].tolist()
    visible = df_equipos.drop(columns=["Tipo"]).copy()

    def estilo_fila(fila: pd.Series) -> list[str]:
        tipo = tipos[fila.name]
        if tipo == "EQUIPO":
            return [
                "background-color: #DCE7F2; color: #162B40; font-weight: 700; "
                "border-top: 1px solid #B8CCE0;"
            ] * len(fila)
        if tipo == "TOTAL":
            return [
                "background-color: #EBF1F6; color: #17324D; font-weight: 800; "
                "border-top: 2px solid #287FB4;"
            ] * len(fila)
        return [
            "background-color: #FFFFFF; color: #334E68; font-weight: 400;"
        ] * len(fila)

    altura_tabla = min(650, 42 + len(visible) * 34)
    st.dataframe(
        visible.style.apply(estilo_fila, axis=1),
        width="stretch",
        hide_index=True,
        height=altura_tabla,
    )

    csv_bytes = visible.to_csv(index=False).encode("utf-8-sig")
    st.download_button(
        label=f"⬇️ Descargar {nombre_archivo} (.csv)",
        data=csv_bytes,
        file_name=f"{nombre_archivo}.csv",
        mime="text/csv",
    )


def construir_resumen_mensual(
    datos_universo: pd.DataFrame,
    anio_seleccionado: int,
    tiene_columna_cierre: bool,
) -> tuple[pd.DataFrame, str]:
    """Construye serie mensual (Enero a Diciembre) de expedientes creados y cerrados."""
    creados_anio = datos_universo[datos_universo["Año"] == anio_seleccionado]
    conteo_creados = creados_anio.assign(_mes=creados_anio["Fecha de creación"].dt.month).dropna(subset=["_mes"])
    conteo_creados["_mes"] = conteo_creados["_mes"].astype(int)
    creados_por_mes = conteo_creados.groupby("_mes")["Expediente"].nunique()

    if tiene_columna_cierre and datos_universo["Fecha de cierre"].notna().any():
        cerrados_df = datos_universo[datos_universo["Fecha de cierre"].dt.year == anio_seleccionado].copy()
        cerrados_df["_mes"] = cerrados_df["Fecha de cierre"].dt.month.astype(int)
        cerrados_por_mes = cerrados_df.groupby("_mes")["Expediente"].nunique()
        modo_cierre = "Por fecha de cierre configurada"
    else:
        mascara_cerrados = datos_universo["Estado normalizado"].map(es_estado_cerrado)
        cerrados_df = datos_universo[
            mascara_cerrados & (datos_universo["Año"] == anio_seleccionado)
        ].copy()
        cerrados_df["_mes"] = cerrados_df["Fecha de creación"].dt.month.astype(int)
        cerrados_por_mes = cerrados_df.groupby("_mes")["Expediente"].nunique()
        modo_cierre = "Estimado por estado cerrado/archivado/resuelto y fecha de creación"

    filas = []
    for mes_num, mes_nombre in NOMBRES_MESES.items():
        filas.append(
            {
                "Mes": mes_nombre,
                "Expedientes creados": int(creados_por_mes.get(mes_num, 0)),
                "Expedientes cerrados": int(cerrados_por_mes.get(mes_num, 0)),
            }
        )

    return pd.DataFrame(filas), modo_cierre


def _proyeccion_mensual_por_mes(
    acum_actual: int,
    mes_corte: int,
    prev_por_mes: dict[int, int],
    modelo: str,
) -> dict[int, int]:
    """Retorna un diccionario {mes: valor_proyectado} para los meses posteriores a mes_corte."""
    total_prev = sum(int(prev_por_mes.get(m, 0)) for m in range(1, 13))
    tasa_actual = (acum_actual / mes_corte) if mes_corte > 0 else 0.0
    tasa_prev = total_prev / 12.0
    meses_restantes = list(range(mes_corte + 1, 13))
    resultado: dict[int, int] = {}

    if not meses_restantes:
        return resultado

    if modelo == "Ritmo lineal en curso":
        base_mensual = tasa_actual if mes_corte > 0 else tasa_prev
        for m in meses_restantes:
            resultado[m] = max(0, int(round(base_mensual)))
        return resultado

    if modelo == "Estacionalidad del año anterior":
        for m in meses_restantes:
            val_prev_mes = float(prev_por_mes.get(m, 0))
            if tasa_prev > 0:
                resultado[m] = max(0, int(round(val_prev_mes)))
            else:
                resultado[m] = max(0, int(round(tasa_actual)))
        return resultado

    if mes_corte > 0 and total_prev > 0:
        ritmo_base = 0.65 * tasa_actual + 0.35 * tasa_prev
    elif mes_corte > 0:
        ritmo_base = tasa_actual
    elif total_prev > 0:
        ritmo_base = tasa_prev
    else:
        ritmo_base = 0.0

    factor_escenario = 1.0
    if modelo == "Conservador (-15% sobre híbrido)":
        factor_escenario = 0.85
    elif modelo == "Optimista (+15% sobre híbrido)":
        factor_escenario = 1.15

    for m in meses_restantes:
        val_prev_mes = float(prev_por_mes.get(m, 0))
        factor_estacional = (val_prev_mes / tasa_prev) if (tasa_prev > 0 and val_prev_mes > 0) else 1.0
        resultado[m] = max(0, int(round(ritmo_base * factor_estacional * factor_escenario)))
    return resultado


def construir_proyeccion_procedimiento(
    datos_filtrados: pd.DataFrame,
    anio_objetivo: int,
    modelo: str = "Híbrido estacional (Actual + Año anterior)",
) -> tuple[pd.DataFrame, int]:
    """Proyecta por procedimiento los expedientes a generarse hasta diciembre según el modelo elegido."""
    if datos_filtrados.empty:
        return pd.DataFrame(), 0

    base = datos_filtrados.copy()
    base["Procedimiento"] = base["Procedimiento"].replace("", "SIN ESPECIFICAR")
    base["_mes"] = base["Fecha de creación"].dt.month

    anio_previo = anio_objetivo - 1
    df_actual = base[base["Año"] == anio_objetivo].copy()
    df_prev = base[base["Año"] == anio_previo].copy()

    meses_actual_validos = df_actual["_mes"].dropna().astype(int)
    mes_corte = int(meses_actual_validos.max()) if not meses_actual_validos.empty else 0
    mes_corte = max(0, min(12, mes_corte))

    procedimientos_ordenados = sorted(base["Procedimiento"].unique().tolist(), key=clave_alfabetica)

    piv_act = (
        pd.pivot_table(
            df_actual.dropna(subset=["_mes"]).assign(_mes=lambda d: d["_mes"].astype(int)),
            index="Procedimiento",
            columns="_mes",
            values="Expediente",
            aggfunc=pd.Series.nunique,
            fill_value=0,
        ).reindex(index=procedimientos_ordenados, columns=list(range(1, 13)), fill_value=0)
        if not df_actual.dropna(subset=["_mes"]).empty
        else pd.DataFrame(0, index=procedimientos_ordenados, columns=list(range(1, 13)))
    )

    piv_prev = (
        pd.pivot_table(
            df_prev.dropna(subset=["_mes"]).assign(_mes=lambda d: d["_mes"].astype(int)),
            index="Procedimiento",
            columns="_mes",
            values="Expediente",
            aggfunc=pd.Series.nunique,
            fill_value=0,
        ).reindex(index=procedimientos_ordenados, columns=list(range(1, 13)), fill_value=0)
        if not df_prev.dropna(subset=["_mes"]).empty
        else pd.DataFrame(0, index=procedimientos_ordenados, columns=list(range(1, 13)))
    )

    filas: list[dict[str, object]] = []

    for proc in procedimientos_ordenados:
        meses_transcurridos_cols = list(range(1, mes_corte + 1)) if mes_corte > 0 else []
        acum_actual = int(piv_act.loc[proc, meses_transcurridos_cols].sum()) if meses_transcurridos_cols else 0
        total_prev = int(piv_prev.loc[proc, list(range(1, 13))].sum())
        prev_dict = {m: int(piv_prev.loc[proc, m]) for m in range(1, 13)}

        proy_por_mes = _proyeccion_mensual_por_mes(acum_actual, mes_corte, prev_dict, modelo)
        proy_restante = int(sum(proy_por_mes.values()))
        proy_total = acum_actual + proy_restante

        filas.append(
            {
                "Procedimiento": proc,
                f"Acumulado {anio_objetivo} (1-{max(mes_corte, 1):02d})" if mes_corte > 0 else f"Acumulado {anio_objetivo}",
                f"Total {anio_previo}": total_prev,
                "Proyección restante (a Dic)": proy_restante,
                f"Proyectado total {anio_objetivo}": proy_total,
            }
        )

    df_res = pd.DataFrame(filas)
    if not df_res.empty:
        totales: dict[str, object] = {"Procedimiento": "TOTAL GENERAL"}
        for col_num in df_res.columns[1:]:
            totales[col_num] = int(df_res[col_num].sum())
        df_res = pd.concat([df_res, pd.DataFrame([totales])], ignore_index=True)

    return df_res, mes_corte


def construir_serie_mensual_proyeccion(
    datos_filtrados: pd.DataFrame,
    anio_objetivo: int,
    procedimiento_filtro: str = "TODOS LOS PROCEDIMIENTOS",
    modelo: str = "Híbrido estacional (Actual + Año anterior)",
) -> tuple[pd.DataFrame, int]:
    """Genera serie mensual (Ene-Dic) separando valores Reales y Proyectados según el modelo elegido."""
    base = datos_filtrados.copy()
    base["Procedimiento"] = base["Procedimiento"].replace("", "SIN ESPECIFICAR")
    if procedimiento_filtro != "TODOS LOS PROCEDIMIENTOS":
        base = base[base["Procedimiento"] == procedimiento_filtro].copy()

    base["_mes"] = base["Fecha de creación"].dt.month
    anio_previo = anio_objetivo - 1

    df_act = base[(base["Año"] == anio_objetivo) & base["_mes"].notna()].copy()
    df_act["_mes"] = df_act["_mes"].astype(int)
    real_por_mes = df_act.groupby("_mes")["Expediente"].nunique().to_dict()

    df_prev = base[(base["Año"] == anio_previo) & base["_mes"].notna()].copy()
    df_prev["_mes"] = df_prev["_mes"].astype(int)
    prev_por_mes = df_prev.groupby("_mes")["Expediente"].nunique().to_dict()

    mes_corte = max(real_por_mes.keys()) if real_por_mes else 0
    mes_corte = max(0, min(12, mes_corte))

    acum_actual = sum(int(real_por_mes.get(m, 0)) for m in range(1, mes_corte + 1))
    proy_por_mes = _proyeccion_mensual_por_mes(acum_actual, mes_corte, prev_por_mes, modelo)

    filas: list[dict[str, object]] = []
    for mes_num, mes_nombre in NOMBRES_MESES.items():
        val_prev = int(prev_por_mes.get(mes_num, 0))
        if mes_num <= mes_corte:
            val_real = int(real_por_mes.get(mes_num, 0))
            filas.append(
                {
                    "Mes": mes_nombre,
                    "Serie": f"Real {anio_objetivo}",
                    "Cantidad": val_real,
                    "Año anterior": val_prev,
                }
            )
            if mes_num == mes_corte and mes_corte < 12:
                filas.append(
                    {
                        "Mes": mes_nombre,
                        "Serie": f"Proyectado {anio_objetivo}",
                        "Cantidad": val_real,
                        "Año anterior": val_prev,
                    }
                )
        else:
            val_proy = int(proy_por_mes.get(mes_num, 0))
            filas.append(
                {
                    "Mes": mes_nombre,
                    "Serie": f"Proyectado {anio_objetivo}",
                    "Cantidad": val_proy,
                    "Año anterior": val_prev,
                }
            )

    return pd.DataFrame(filas), mes_corte


def crear_grafico_curva_proyeccion(df_curva: pd.DataFrame, anio_objetivo: int) -> alt.Chart:
    """Curva mensual con marcadores y etiquetas numéricas diferenciando Real vs. Proyectado."""
    orden_meses = list(NOMBRES_MESES.values())
    curva = df_curva.copy()
    curva["Etiqueta"] = curva["Cantidad"].map(lambda n: f"{int(n):,}")

    serie_real = f"Real {anio_objetivo}"
    serie_proy = f"Proyectado {anio_objetivo}"

    base = alt.Chart(curva).encode(
        x=alt.X("Mes:N", sort=orden_meses, title="Mes"),
        y=alt.Y("Cantidad:Q", title="Cantidad de expedientes"),
        color=alt.Color(
            "Serie:N",
            title="Tipo de dato",
            scale=alt.Scale(
                domain=[serie_real, serie_proy],
                range=["#287FB4", "#E06D53"],
            ),
        ),
        strokeDash=alt.StrokeDash(
            "Serie:N",
            scale=alt.Scale(
                domain=[serie_real, serie_proy],
                range=[[1, 0], [6, 4]],
            ),
        ),
        tooltip=[
            alt.Tooltip("Mes:N", title="Mes"),
            alt.Tooltip("Serie:N", title="Serie"),
            alt.Tooltip("Cantidad:Q", title="Expedientes", format=","),
            alt.Tooltip("Año anterior:Q", title=f"Ref. {anio_objetivo - 1}", format=","),
        ],
    )

    lineas = base.mark_line(strokeWidth=2.5)
    puntos = base.mark_point(filled=True, size=65)
    etiquetas = base.mark_text(dy=-12, fontSize=11, fontWeight="bold").encode(text="Etiqueta:N")
    return (lineas + puntos + etiquetas).properties(height=380).interactive()


def crear_grafico_lineas_mensual(serie_mensual: pd.DataFrame, altura: int = 420) -> alt.Chart:
    """Genera gráfico de líneas con marcadores y etiquetas numéricas con las cantidades."""
    orden_meses = list(NOMBRES_MESES.values())
    largo = serie_mensual.melt(
        id_vars="Mes",
        value_vars=["Expedientes creados", "Expedientes cerrados"],
        var_name="Serie",
        value_name="Cantidad",
    )
    largo["Etiqueta"] = largo["Cantidad"].map(lambda n: f"{int(n):,}")

    base = alt.Chart(largo).encode(
        x=alt.X("Mes:N", sort=orden_meses, title="Mes"),
        y=alt.Y("Cantidad:Q", title="Cantidad de expedientes"),
        color=alt.Color(
            "Serie:N",
            title="Tipo",
            scale=alt.Scale(
                domain=["Expedientes creados", "Expedientes cerrados"],
                range=["#287FB4", "#E06D53"],
            ),
        ),
        tooltip=[
            alt.Tooltip("Mes:N", title="Mes"),
            alt.Tooltip("Serie:N", title="Serie"),
            alt.Tooltip("Cantidad:Q", title="Expedientes", format=","),
        ],
    )

    lineas = base.mark_line(strokeWidth=2.5)
    puntos = base.mark_point(filled=True, size=65)
    etiquetas = base.mark_text(
        dy=-12,
        fontSize=11,
        fontWeight="bold",
    ).encode(text="Etiqueta:N")

    return (lineas + puntos + etiquetas).properties(height=altura).interactive()


def mostrar_tabla(datos: pd.DataFrame, mensaje_vacio: str, nombre_archivo: str) -> None:
    if datos.empty:
        st.info(mensaje_vacio)
        return

    if isinstance(datos.index, pd.RangeIndex):
        visible = datos.copy()
    else:
        nombre_indice = datos.index.name or "Categoría"
        visible = datos.rename_axis(nombre_indice).reset_index()

    altura_tabla = min(560, 38 + len(visible) * 35)

    st.dataframe(
        visible,
        width="stretch",
        hide_index=True,
        height=altura_tabla,
    )

    csv_bytes = visible.to_csv(index=False).encode("utf-8-sig")
    st.download_button(
        label=f"⬇️ Descargar {nombre_archivo} (.csv)",
        data=csv_bytes,
        file_name=f"{nombre_archivo}.csv",
        mime="text/csv",
    )


def seleccionar_columna(
    columnas: list[str], sugerida: str | None, clave: str, etiqueta: str, opcional: bool = False
) -> str | None:
    opciones = (["— No seleccionar —"] if opcional else []) + columnas
    indice = opciones.index(sugerida) if sugerida in opciones else 0
    seleccion = st.selectbox(etiqueta, opciones, index=indice, key=clave)
    if opcional and seleccion == "— No seleccionar —":
        return None
    return seleccion


# =============================================================================
# CABECERA Y CONFIGURACIÓN DE LA HOJA
# =============================================================================
st.markdown('<h1 class="titulo-principal">Expedientes por año de creación</h1>', unsafe_allow_html=True)
st.markdown(
    '<p class="subtitulo">Análisis por año, procedimiento y equipo · Python + Streamlit + Google Sheets</p>',
    unsafe_allow_html=True,
)

with st.sidebar:
    st.header("Origen de información")
    st.caption("La información se consulta directamente desde una Hoja de cálculo de Google.")

    try:
        config_hoja = dict(st.secrets.get("google_sheets", {}))
    except Exception:
        config_hoja = {}

    spreadsheet_id = str(config_hoja.get("spreadsheet_id", "")).strip()
    nombre_pestana = str(config_hoja.get("worksheet", "Datos")).strip()

    if spreadsheet_id:
        st.success("ID de Google Sheets configurado")
    else:
        st.error("Falta configurar google_sheets.spreadsheet_id en Secrets.")

    if "gcp_service_account" not in st.secrets:
        st.error("Faltan las credenciales de la cuenta de servicio en Secrets.")

    actualizar = st.button("Actualizar datos desde Google Sheets", width="stretch")
    st.caption("La consulta se almacena en caché durante 2 minutos para reducir lecturas repetidas.")

if actualizar:
    cargar_google_sheets.clear()

if not spreadsheet_id or not nombre_pestana or "gcp_service_account" not in st.secrets:
    st.warning(
        "Configuración incompleta en Secrets: revisa `google_sheets.spreadsheet_id`, "
        "`google_sheets.worksheet` y `gcp_service_account` en la barra lateral."
    )
    st.stop()

try:
    credenciales = dict(st.secrets["gcp_service_account"])
    huella = hashlib.sha256(json.dumps(credenciales, sort_keys=True).encode("utf-8")).hexdigest()
    with st.spinner("Conectando con Google Sheets y leyendo los registros..."):
        raw = cargar_google_sheets(spreadsheet_id, nombre_pestana, huella)
    st.sidebar.success(f"Lectura completada: {len(raw):,} filas de Google Sheets.")
except Exception as exc:
    st.error(
        "No se pudo conectar con Google Sheets. Revisa que el ID sea correcto, que exista la pestaña "
        f"«{nombre_pestana}» y que hayas compartido la hoja con el correo de la cuenta de servicio como Lector. "
        f"Detalle técnico: {type(exc).__name__}: {exc}"
    )
    st.stop()

if raw.empty:
    st.warning("La pestaña configurada no contiene registros. Verifica la primera fila de encabezados y los datos.")
    st.stop()


# =============================================================================
# RELACIÓN DE COLUMNAS DE GOOGLE SHEETS CON LOS CAMPOS DEL PANEL
# =============================================================================
columnas = [str(columna) for columna in raw.columns]
sugerencias = detectar_mapeo_columnas(columnas)
sugerencias["equipo"] = sugerir_columna_equipo(
    raw,
    columnas,
    sugerencias["expediente"],
    sugerencias["estado"],
    sugerencias["procedimiento"],
    sugerencias["equipo"],
)
sugerencias["procedimiento"] = sugerir_columna_procedimiento(
    raw,
    columnas,
    sugerencias["expediente"],
    sugerencias["equipo"],
    sugerencias["estado"],
    sugerencias["procedimiento"],
)
expandir_mapeo = sugerencias["procedimiento"] is None or sugerencias["equipo"] is None

with st.sidebar.expander("Configurar columnas del origen", expanded=expandir_mapeo):
    st.caption("El panel intenta reconocer los encabezados automáticamente. Puedes corregirlos aquí.")
    col_exp = seleccionar_columna(columnas, sugerencias["expediente"], "map_exp_v2", "Expediente")
    col_fecha = seleccionar_columna(columnas, sugerencias["fecha_creacion"], "map_fecha_v2", "Fecha de creación", True)
    col_fecha_cierre = seleccionar_columna(
        columnas, sugerencias["fecha_cierre"], "map_fecha_cierre_v2", "Fecha de cierre (opcional)", True
    )
    col_anio = seleccionar_columna(columnas, sugerencias["anio_creacion"], "map_anio_v2", "Año de creación (alternativo)", True)
    col_equipo = seleccionar_columna(columnas, sugerencias["equipo"], "map_equipo_v2", "Equipo")
    col_brigada = seleccionar_columna(columnas, sugerencias["brigada"], "map_brigada_v2", "Brigada (opcional)", True)
    col_proc = seleccionar_columna(columnas, sugerencias["procedimiento"], "map_proc_v2", "Procedimiento", True)
    col_estado = seleccionar_columna(columnas, sugerencias["estado"], "map_estado_v2", "Estado")

mapeo = {
    "expediente": col_exp,
    "fecha_creacion": col_fecha,
    "fecha_cierre": col_fecha_cierre,
    "anio_creacion": col_anio,
    "procedimiento": col_proc,
    "equipo": col_equipo,
    "brigada": col_brigada,
    "estado": col_estado,
}

try:
    datos, calidad = preparar_datos(raw, mapeo)
except ValueError as exc:
    st.error(str(exc))
    st.info("Abre «Configurar columnas del origen» en el panel izquierdo y relaciona cada campo.")
    st.stop()

if datos.empty:
    st.warning("No hay expedientes válidos con identificador y año de creación reconocibles.")
    st.stop()

if col_proc and len(datos) > 10 and datos["Procedimiento"].nunique() >= len(datos) * 0.9:
    st.warning(
        f"⚠️ La columna seleccionada para **Procedimiento** (`{col_proc}`) tiene "
        f"{datos['Procedimiento'].nunique():,} valores distintos para {len(datos):,} expedientes. "
        "Verifica en el menú lateral («Configurar columnas del origen») si elegiste la columna correcta."
    )


# =============================================================================
# FILTROS DINÁMICOS SUPERIORES POR ESTADO
# =============================================================================
st.markdown("#### Estado de los expedientes (actualiza dinámicamente todos los cuadros)")
st.markdown(
    '<p class="nota">Selecciona o deselecciona cualquier estado para actualizar al instante '
    "los cuadros y totales según los estados marcados (<b>ARCHIVADO</b> inicia desmarcado por defecto).</p>",
    unsafe_allow_html=True,
)

conteo_estados = datos["Estado"].value_counts()
lista_estados = list(conteo_estados.index)

if "filtro_version" not in st.session_state:
    st.session_state["filtro_version"] = 0
if "filtro_default_all" not in st.session_state:
    st.session_state["filtro_default_all"] = True

b1, b2, _ = st.columns([1.1, 1.1, 4.8])
with b1:
    if st.button("Marcar todos", key="btn_marcar_todos_estados", width="stretch"):
        st.session_state["filtro_default_all"] = True
        st.session_state["filtro_version"] += 1
        st.rerun()
with b2:
    if st.button("Desmarcar todos", key="btn_desmarcar_todos_estados", width="stretch"):
        st.session_state["filtro_default_all"] = False
        st.session_state["filtro_version"] += 1
        st.rerun()

version_actual = st.session_state["filtro_version"]
valor_defecto = st.session_state["filtro_default_all"]

num_cols = 4
estados_activos: list[str] = []
for inicio in range(0, len(lista_estados), num_cols):
    fila_estados = lista_estados[inicio : inicio + num_cols]
    cols_chk = st.columns(num_cols)
    for idx, estado_nombre in enumerate(fila_estados):
        clave_chk = f"chk_v{version_actual}_{idx}_{abs(hash(estado_nombre)) % 10**8}"
        etiqueta = f"{estado_nombre} ({int(conteo_estados[estado_nombre]):,})"
        valor_chk = valor_inicial_estado(estado_nombre, valor_defecto)
        marcado = cols_chk[idx].checkbox(etiqueta, value=valor_chk, key=clave_chk)
        if marcado:
            estados_activos.append(estado_nombre)

filtrados = datos.loc[datos["Estado"].isin(estados_activos)].copy()

if calidad["duplicados_expediente"]:
    st.warning(
        f"Se detectaron {calidad['duplicados_expediente']:,} filas duplicadas por expediente. "
        "Para evitar el doble conteo, se conservó la última aparición de cada expediente."
    )
if calidad["fechas_invalidas"] or calidad["sin_anio"]:
    st.warning(
        f"Hay {calidad['fechas_invalidas']:,} fechas no interpretables y "
        f"{calidad['sin_anio']:,} registros sin año. Esos registros no participan en los reportes."
    )

m1, m2, m3, m4 = st.columns(4)
m1.metric("Expedientes del origen", f"{len(datos):,}")
m2.metric("Expedientes filtrados", f"{len(filtrados):,}")
m3.metric("Años identificados", f"{filtrados['Año'].nunique():,}")
m4.metric("Procedimientos", f"{filtrados['Procedimiento'].nunique():,}")


# =============================================================================
# PESTAÑAS DEL PANEL
# =============================================================================
tab_resumen, tab_procedimiento, tab_equipos, tab_equipo_brigada, tab_mensual, tab_proyeccion = st.tabs(
    [
        "📊 Resumen General",
        "📋 Por Procedimiento",
        "🏢 Comparativo por Equipos",
        "👥 Equipo y Brigada",
        "📅 Creados vs. Cerrados (Mensual)",
        "🔮 Proyección a Diciembre",
    ]
)

with tab_resumen:
    st.markdown(
        f'<div class="barra-azul">RESUMEN GENERAL POR ESTADO Y AÑO DE GENERACIÓN: {len(filtrados):,}</div>',
        unsafe_allow_html=True,
    )
    matriz_resumen_general = construir_matriz(filtrados, "Estado")
    mostrar_tabla(
        matriz_resumen_general,
        "No hay expedientes para los estados seleccionados.",
        "resumen_general_estado_anio",
    )

with tab_procedimiento:
    st.markdown(
        f'<div class="barra-azul">EXPEDIENTES POR PROCEDIMIENTO Y AÑO: {len(filtrados):,}</div>',
        unsafe_allow_html=True,
    )
    matriz_procedimiento = construir_matriz(filtrados, "Procedimiento")
    mostrar_tabla(
        matriz_procedimiento,
        "No hay expedientes para los estados seleccionados.",
        "expedientes_por_procedimiento",
    )

with tab_equipos:
    st.markdown(
        f'<div class="barra-azul">COMPARATIVO DE EXPEDIENTES POR EQUIPO Y ESTADO: {len(filtrados):,}</div>',
        unsafe_allow_html=True,
    )

    _, equipos_disp = construir_equipos_con_estados(filtrados, set())

    c_modo, c_sel = st.columns([2.0, 4.0])
    with c_modo:
        modo_estados = st.radio(
            "Estados debajo de cada equipo",
            options=["Expandir todos", "Contraer todos"],
            horizontal=True,
            key="modo_estados_equipos",
        )
    with c_sel:
        equipos_extra = st.multiselect(
            "Mostrar/ocultar detalle de estados por equipo",
            options=equipos_disp,
            default=[],
            placeholder="Elige equipos específicos si deseas ajustar el detalle...",
            key="detalle_estados_equipos",
        )

    expandidos: set[str] = set(equipos_disp) if modo_estados == "Expandir todos" else set()
    for eq_nombre in equipos_extra:
        if eq_nombre in expandidos:
            expandidos.remove(eq_nombre)
        else:
            expandidos.add(eq_nombre)

    st.markdown(
        '<p class="nota">Los equipos se muestran en tono azul pizarra sobrio y ordenados de la A a la Z; '
        "puedes contraer o expandir sus estados en cualquier momento.</p>",
        unsafe_allow_html=True,
    )
    tabla_equipos_estados, _ = construir_equipos_con_estados(filtrados, expandidos)
    mostrar_equipos_con_estados(
        tabla_equipos_estados,
        "expedientes_por_equipo_y_estado",
    )

with tab_equipo_brigada:
    st.markdown(
        f'<div class="barra-azul">EXPEDIENTES POR EQUIPO, BRIGADA Y AÑO DE CREACIÓN: {len(filtrados):,}</div>',
        unsafe_allow_html=True,
    )

    _, equipos_bri_disp = construir_equipos_con_brigadas(filtrados, set())

    cb_modo, cb_sel = st.columns([2.0, 4.0])
    with cb_modo:
        modo_brigadas = st.radio(
            "Brigadas debajo de cada equipo",
            options=["Expandir todos", "Contraer todos"],
            horizontal=True,
            key="modo_brigadas_equipos",
        )
    with cb_sel:
        equipos_bri_extra = st.multiselect(
            "Mostrar/ocultar detalle de brigadas por equipo",
            options=equipos_bri_disp,
            default=[],
            placeholder="Elige equipos específicos si deseas ajustar el detalle...",
            key="detalle_brigadas_equipos",
        )

    expandidos_bri: set[str] = set(equipos_bri_disp) if modo_brigadas == "Expandir todos" else set()
    for eq_nombre in equipos_bri_extra:
        if eq_nombre in expandidos_bri:
            expandidos_bri.remove(eq_nombre)
        else:
            expandidos_bri.add(eq_nombre)

    st.markdown(
        '<p class="nota">En la primera columna se muestra el <b>Equipo</b> (resaltado en tono azul pizarra sobrio) '
        "y debajo cada <b>Brigada</b>; en las columnas horizontales se muestran los <b>años de creación</b>.</p>",
        unsafe_allow_html=True,
    )
    tabla_equipos_brigadas, _ = construir_equipos_con_brigadas(filtrados, expandidos_bri)
    mostrar_equipos_con_brigadas(
        tabla_equipos_brigadas,
        "expedientes_por_equipo_y_brigada",
    )

with tab_mensual:
    anios_disponibles = sorted(datos["Año"].unique().tolist(), reverse=True)
    col_sel_anio, col_panel_costado = st.columns([1.4, 4.6])
    with col_sel_anio:
        anio_mensual = st.selectbox(
            "Selecciona el año",
            options=anios_disponibles,
            index=0,
            key="anio_creados_cerrados_mensual",
        )

    serie_mensual, criterio_cierre = construir_resumen_mensual(
        datos,
        anio_seleccionado=int(anio_mensual),
        tiene_columna_cierre=bool(col_fecha_cierre),
    )
    total_creados_sel = int(serie_mensual["Expedientes creados"].sum())
    total_cerrados_sel = int(serie_mensual["Expedientes cerrados"].sum())
    balance_neto_sel = total_creados_sel - total_cerrados_sel
    tasa_cierre_sel = (total_cerrados_sel / total_creados_sel * 100) if total_creados_sel > 0 else 0.0

    with col_panel_costado:
        st.markdown(
            f'<div class="tarjeta-lateral">'
            f"<b>Resumen mensual ({anio_mensual})</b> · Criterio: <b>{criterio_cierre}</b><br>"
            f"Creados: <b>{total_creados_sel:,}</b> · Cerrados: <b>{total_cerrados_sel:,}</b> · "
            f"Balance neto: <b>{balance_neto_sel:+,}</b> · Cierre/Creación: <b>{tasa_cierre_sel:.1f}%</b>"
            f"</div>",
            unsafe_allow_html=True,
        )

    st.markdown(
        f'<div class="barra-azul">EXPEDIENTES CREADOS VS. CERRADOS POR MES ({anio_mensual}) · '
        f"CREADOS: {total_creados_sel:,} | CERRADOS: {total_cerrados_sel:,}</div>",
        unsafe_allow_html=True,
    )

    col_graf_mensual, col_detalle_mensual = st.columns([4.2, 1.8])
    with col_graf_mensual:
        grafico_altair = crear_grafico_lineas_mensual(serie_mensual, altura=420)
        st.altair_chart(grafico_altair, width="stretch")

    with col_detalle_mensual:
        st.markdown("##### Indicadores del año")
        st.metric("Total creados", f"{total_creados_sel:,}")
        st.metric("Total cerrados", f"{total_cerrados_sel:,}")
        st.metric("Balance neto (Creados - Cerrados)", f"{balance_neto_sel:+,}")
        st.caption(f"Cobertura de cierre: {tasa_cierre_sel:.1f}%")

    csv_mensual = serie_mensual.to_csv(index=False).encode("utf-8-sig")
    st.download_button(
        label=f"⬇️ Descargar expedientes_creados_cerrados_mensual_{anio_mensual} (.csv)",
        data=csv_mensual,
        file_name=f"expedientes_creados_cerrados_mensual_{anio_mensual}.csv",
        mime="text/csv",
    )

with tab_proyeccion:
    anios_proy = sorted(filtrados["Año"].unique().tolist(), reverse=True)
    if not anios_proy:
        st.info("No hay expedientes para los estados seleccionados.")
    else:
        cp_anio, cp_proc, cp_modelo = st.columns([1.3, 2.4, 2.3])
        with cp_anio:
            anio_proy = st.selectbox(
                "Año ejecutado / a proyectar",
                options=anios_proy,
                index=0,
                key="anio_ejecutado_proyectado_desplegable",
            )

        procs_ordenados = ["TODOS LOS PROCEDIMIENTOS"] + sorted(
            filtrados["Procedimiento"].dropna().unique().tolist(),
            key=clave_alfabetica,
        )
        with cp_proc:
            proc_seleccionado = st.selectbox(
                "Selecciona el procedimiento",
                options=procs_ordenados,
                index=0,
                key="proc_proyeccion_desplegable",
            )

        with cp_modelo:
            modelo_seleccionado = st.selectbox(
                "Modelo de proyección",
                options=MODELOS_PROYECCION,
                index=0,
                key="modelo_proyeccion_desplegable",
            )

        df_proy, mes_corte_proy = construir_serie_mensual_proyeccion(
            filtrados,
            anio_objetivo=int(anio_proy),
            procedimiento_filtro=proc_seleccionado,
            modelo=modelo_seleccionado,
        )

        etiqueta_mes = NOMBRES_MESES.get(mes_corte_proy, "Sin meses registrados")
        st.markdown(
            f'<p class="nota">Año elegido: <b>{anio_proy}</b> (corte en <b>{etiqueta_mes}</b>) · '
            f"Modelo: <b>{modelo_seleccionado}</b> · Referencia: <b>{int(anio_proy) - 1}</b>.</p>",
            unsafe_allow_html=True,
        )

        mapa_mes_num = {nombre: num for num, nombre in NOMBRES_MESES.items()}
        df_proy_sin_empalme = df_proy.copy()
        df_proy_sin_empalme["_num_mes"] = df_proy_sin_empalme["Mes"].map(mapa_mes_num)

        acum_sel = int(
            df_proy_sin_empalme[
                (df_proy_sin_empalme["Serie"] == f"Real {anio_proy}")
                & (df_proy_sin_empalme["_num_mes"] <= mes_corte_proy)
            ]["Cantidad"].sum()
        )
        proy_sel = int(
            df_proy_sin_empalme[
                (df_proy_sin_empalme["Serie"] == f"Proyectado {anio_proy}")
                & (df_proy_sin_empalme["_num_mes"] > mes_corte_proy)
            ]["Cantidad"].sum()
        )
        total_dic_sel = acum_sel + proy_sel

        st.markdown(
            f'<div class="barra-azul">PROYECCIÓN A DICIEMBRE · AÑO {anio_proy} · '
            f"{proc_seleccionado} · ACUMULADO: {acum_sel:,} | RESTANTE: +{proy_sel:,} | TOTAL: {total_dic_sel:,}</div>",
            unsafe_allow_html=True,
        )
        st.altair_chart(crear_grafico_curva_proyeccion(df_proy, int(anio_proy)), width="stretch")

        df_tabla_proy, _ = construir_proyeccion_procedimiento(
            filtrados,
            int(anio_proy),
            modelo=modelo_seleccionado,
        )
        if proc_seleccionado != "TODOS LOS PROCEDIMIENTOS":
            df_tabla_proy = df_tabla_proy[
                df_tabla_proy["Procedimiento"].isin([proc_seleccionado, "TOTAL GENERAL"])
            ].copy()

        mostrar_tabla(
            df_tabla_proy,
            f"No hay datos suficientes para proyectar el año {anio_proy}.",
            f"proyeccion_diciembre_{anio_proy}",
        )

st.divider()
st.caption(
    f"Versión {APP_VERSION} · Fuente: Google Sheets · "
    "Incluye desgloses, comparativo mensual con panel lateral y proyección a diciembre con desplegables."
)