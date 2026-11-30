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
APP_VERSION = "1.18.0"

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
    base["