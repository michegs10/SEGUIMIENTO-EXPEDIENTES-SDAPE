from __future__ import annotations

from datetime import date
import hashlib
import io
import json
import re
import unicodedata

import altair as alt
import gspread
import numpy as np
import pandas as pd
import streamlit as st


# =============================================================================
# CONFIGURACIÓN GENERAL
# =============================================================================
APP_VERSION = "1.20.9"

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
      .ultima-mod {background:#F0F6FC; border:1px solid #C8DDF2; border-left:4px solid #287FB4; color:#17324D; border-radius:7px; padding:8px 14px; font-size:0.9rem; margin-bottom:1rem; display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:8px;}
    </style>
    """,
    unsafe_allow_html=True,
)


# =============================================================================
# ÚLTIMA MODIFICACIÓN DEL ARCHIVO COMPARTIDO (GOOGLE DRIVE / SHEETS)
# =============================================================================
@st.cache_data(ttl=60, show_spinner=False)
def obtener_ultima_modificacion_archivo(
    spreadsheet_id: str,
    huella_credenciales: str,
) -> dict[str, str]:
    """Consulta la fecha y hora de última modificación del archivo en Google Drive."""
    del huella_credenciales
    from google.oauth2.service_account import Credentials
    from googleapiclient.discovery import build

    credenciales = dict(st.secrets["gcp_service_account"])
    scopes = [
        "https://www.googleapis.com/auth/spreadsheets.readonly",
        "https://www.googleapis.com/auth/drive.metadata.readonly",
    ]
    creds = Credentials.from_service_account_info(credenciales, scopes=scopes)
    servicio_drive = build("drive", "v3", credentials=creds, cache_discovery=False)
    meta = (
        servicio_drive.files()
        .get(
            fileId=spreadsheet_id,
            fields="name,modifiedTime,lastModifyingUser(displayName,emailAddress)",
            supportsAllDrives=True,
        )
        .execute()
    )

    mod_raw = str(meta.get("modifiedTime", "")).strip()
    dt_utc = pd.to_datetime(mod_raw, utc=True, errors="coerce")
    if pd.notna(dt_utc):
        # Zona horaria de Lima, Perú (America/Lima)
        dt_local = dt_utc.tz_convert("America/Lima")
        texto_mod = dt_local.strftime("%d/%m/%Y %H:%M:%S") + " (hora Perú)"
        iso_mod = dt_local.isoformat()
    else:
        texto_mod = mod_raw or "No disponible"
        iso_mod = mod_raw

    usuario_info = meta.get("lastModifyingUser") or {}
    autor = (
        str(usuario_info.get("displayName") or usuario_info.get("emailAddress") or "")
        .strip()
    )
    nombre_archivo = str(meta.get("name") or "").strip()

    return {
        "texto": texto_mod,
        "iso": iso_mod,
        "autor": autor,
        "nombre_archivo": nombre_archivo,
    }


def formatear_hora_lectura_actual() -> str:
    """Devuelve la fecha y hora local actual de consulta en zona horaria de Perú."""
    return pd.Timestamp.now(tz="America/Lima").strftime("%d/%m/%Y %H:%M:%S") + " (hora Perú)"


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
    "Tendencia + Estacionalidad",
    "Regresión Lineal",
    "Promedio Móvil",
    "Promedio Histórico",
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
        "expediente": [
            "expediente",
            "Expediente",
            "N° Expediente",
            "Nro Expediente",
            "Número de expediente",
        ],
        "fecha_creacion": [
            "Fec_Creacion",
            "Fecha de creación",
            "Fecha Creacion",
            "Fec Creacion",
            "Fecha ingreso",
        ],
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
        "equipo": [
            "equipo",
            "Equipo",
            "Equipo de trabajo",
            "Responsable técnico",
            "Área",
            "Area",
        ],
        "brigada": [
            "responsable_nom_compl",
            "brigada",
            "Brigada",
            "Brigada asignada",
            "Equipo / Brigada",
        ],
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
        serie("procedimiento")
        .fillna("")
        .astype(str)
        .str.strip()
        .replace("", "SIN ESPECIFICAR")
    )
    salida["Equipo"] = (
        serie("equipo").fillna("").astype(str).str.strip().replace("", "SIN EQUIPO")
    )
    salida["Brigada"] = (
        serie("brigada").fillna("").astype(str).str.strip().replace("", "SIN BRIGADA")
    )
    salida["Estado"] = (
        serie("estado").fillna("").astype(str).str.strip().replace("", "SIN ESTADO")
    )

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
        anios_raw = (
            serie("anio_creacion")
            .astype(str)
            .str.extract(r"((?:19|20)\d{2})", expand=False)
        )
        anios_aux = pd.to_numeric(anios_raw, errors="coerce")
    else:
        anios_aux = pd.Series(float("nan"), index=origen.index)

    salida["Año"] = fechas.dt.year.fillna(anios_aux)
    salida["Estado normalizado"] = salida["Estado"].map(normalizar_texto)

    filas_origen = len(salida)
    salida = salida[salida["Expediente"].ne("")].copy()

    fechas_invalidas = (
        int(salida["Fecha de creación"].isna().sum())
        if mapeo.get("fecha_creacion")
        else 0
    )

    duplicados = int(salida["Expediente"].duplicated(keep="last").sum())
    if duplicados:
        salida = salida.drop_duplicates(subset=["Expediente"], keep="last")

    sin_anio = int(salida["Año"].isna().sum())
    salida = salida.dropna(subset=["Año"]).copy()
    salida["Año"] = salida["Año"].astype(int)
    salida = salida.sort_values(["Año", "Expediente"], ascending=[True, True]).reset_index(
        drop=True
    )
    salida = salida[COLUMNAS_SALIDA]

    calidad = {
        "filas_origen": filas_origen,
        "duplicados_expediente": duplicados,
        "fechas_invalidas": fechas_invalidas,
        "sin_anio": sin_anio,
    }
    return salida, calidad


# =============================================================================
# APARTADO DE BÚSQUEDA POR EXPEDIENTE Y/O RAZÓN SOCIAL
# =============================================================================
def detectar_columna_razon_social(columnas: list[str]) -> str | None:
    """Detecta automáticamente una columna asociada a Razón social si existe en el origen."""
    alias_rs = [
        "Razon_social",
        "Razón social",
        "Razon social",
        "RAZON_SOCIAL",
        "Administrado",
        "Solicitante",
        "Titular",
        "Empresa",
        "Cliente",
    ]
    return detectar_columna(columnas, alias_rs)


def buscar_expedientes_y_razon_social(
    raw_df: pd.DataFrame,
    datos_df: pd.DataFrame,
    mapeo: dict[str, str | None],
    col_razon_social: str | None = None,
    termino_expediente: str = "",
    termino_razon_social: str = "",
) -> pd.DataFrame:
    """Busca directamente por Expediente y/o Razon_social sobre todos los registros sin filtros adicionales."""
    q_exp = normalizar_texto(termino_expediente)
    q_rs = normalizar_texto(termino_razon_social)

    if not q_exp and not q_rs:
        return pd.DataFrame()

    col_exp_raw = mapeo.get("expediente")

    if raw_df is not None and not raw_df.empty:
        base_busq = raw_df.copy()
        mascara = pd.Series([True] * len(base_busq), index=base_busq.index)

        if q_exp:
            if col_exp_raw and col_exp_raw in base_busq.columns:
                serie_exp = base_busq[col_exp_raw].map(normalizar_texto)
                mascara = mascara & serie_exp.str.contains(re.escape(q_exp), na=False)
            else:
                mascara = pd.Series([False] * len(base_busq), index=base_busq.index)

        if q_rs:
            if col_razon_social and col_razon_social in base_busq.columns:
                serie_rs = base_busq[col_razon_social].map(normalizar_texto)
                mascara = mascara & serie_rs.str.contains(re.escape(q_rs), na=False)
            else:
                cols_texto = [
                    c for c in base_busq.columns if c != col_exp_raw
                ]
                if cols_texto:
                    texto_combinado = (
                        base_busq[cols_texto]
                        .fillna("")
                        .astype(str)
                        .agg(" ".join, axis=1)
                        .map(normalizar_texto)
                    )
                    mascara = mascara & texto_combinado.str.contains(
                        re.escape(q_rs), na=False
                    )
                else:
                    mascara = pd.Series([False] * len(base_busq), index=base_busq.index)

        return base_busq[mascara].reset_index(drop=True)

    if datos_df is None or datos_df.empty:
        return pd.DataFrame()

    base_fallback = datos_df.copy()
    mascara_fb = pd.Series([True] * len(base_fallback), index=base_fallback.index)
    if q_exp and "Expediente" in base_fallback.columns:
        mascara_fb = mascara_fb & base_fallback["Expediente"].map(normalizar_texto).str.contains(
            re.escape(q_exp), na=False
        )
    if q_rs:
        cols_busq = [
            c for c in ["Procedimiento", "Equipo", "Brigada", "Estado"] if c in base_fallback.columns
        ]
        if cols_busq:
            texto_fb = (
                base_fallback[cols_busq]
                .fillna("")
                .astype(str)
                .agg(" ".join, axis=1)
                .map(normalizar_texto)
            )
            mascara_fb = mascara_fb & texto_fb.str.contains(re.escape(q_rs), na=False)
        else:
            mascara_fb = pd.Series([False] * len(base_fallback), index=base_fallback.index)

    return base_fallback[mascara_fb].reset_index(drop=True)


def renderizar_apartado_busqueda(
    raw_df: pd.DataFrame,
    datos_df: pd.DataFrame,
    mapeo: dict[str, str | None],
) -> None:
    """Renderiza el apartado de búsqueda directa por Expediente y/o Razon_social sin filtros."""
    st.markdown(
        '<div class="barra-azul">BÚSQUEDA POR EXPEDIENTE Y/O RAZÓN SOCIAL</div>',
        unsafe_allow_html=True,
    )

    columnas_origen = [str(c) for c in raw_df.columns] if raw_df is not None and not raw_df.empty else []
    rs_sugerida = detectar_columna_razon_social(columnas_origen)

    col_rs_map, _ = st.columns([2.5, 2.5], gap="large")
    with col_rs_map:
        opciones_rs = ["— No seleccionar —"] + columnas_origen
        idx_rs = opciones_rs.index(rs_sugerida) if rs_sugerida in opciones_rs else 0
        col_rs_sel = st.selectbox(
            "Columna de Razón social en el origen",
            options=opciones_rs,
            index=idx_rs,
            key="busq_col_razon_social",
        )
        col_razon_social = None if col_rs_sel == "— No seleccionar —" else col_rs_sel

    col_b1, col_b2, col_b3 = st.columns([2.2, 2.2, 1.0], gap="medium")
    with col_b1:
        termino_exp = st.text_input(
            "Buscar por Expediente",
            value="",
            placeholder="Ej. EXP-2025-00123 o número...",
            key="input_busqueda_expediente",
        )
    with col_b2:
        termino_rs = st.text_input(
            "Buscar por Razon_social",
            value="",
            placeholder="Ej. CONSTRUCTORA, MUNICIPALIDAD...",
            key="input_busqueda_razon_social",
        )
    with col_b3:
        st.write("")
        st.write("")
        if st.button("Limpiar", key="btn_limpiar_busqueda", width="stretch"):
            st.session_state["input_busqueda_expediente"] = ""
            st.session_state["input_busqueda_razon_social"] = ""
            st.rerun()

    if not termino_exp.strip() and not termino_rs.strip():
        st.info(
            "Ingresa un **Expediente**, una **Razon_social** (o ambos criterios a la vez) para consultar los registros coincidentes."
        )
        return

    resultados = buscar_expedientes_y_razon_social(
        raw_df=raw_df,
        datos_df=datos_df,
        mapeo=mapeo,
        col_razon_social=col_razon_social,
        termino_expediente=termino_exp,
        termino_razon_social=termino_rs,
    )

    if resultados.empty:
        st.warning("No se encontraron expedientes que coincidan con los criterios ingresados.")
        return

    col_exp_ref = mapeo.get("expediente")
    total_hallados = (
        int(resultados[col_exp_ref].nunique())
        if (col_exp_ref and col_exp_ref in resultados.columns)
        else len(resultados)
    )
    st.success(f"Se encontraron **{total_hallados:,}** expediente(s) ({len(resultados):,} fila(s) en el origen).")

    st.dataframe(
        resultados,
        width="stretch",
        hide_index=True,
        height=min(520, 40 + len(resultados) * 35),
    )

    csv_busq = resultados.to_csv(index=False, sep=";").encode("utf-8-sig")
    xlsx_busq = construir_excel_expedientes(resultados, nombre_hoja="Busqueda")
    c_dl1, c_dl2, _ = st.columns([1.8, 1.8, 3.4])
    with c_dl1:
        st.download_button(
            label=f"⬇️ Descargar búsqueda ({len(resultados):,}) .csv",
            data=csv_busq,
            file_name="busqueda_expediente_razon_social.csv",
            mime="text/csv",
            key="dl_busq_csv",
            width="stretch",
        )
    if xlsx_busq is not None:
        with c_dl2:
            st.download_button(
                label=f"📊 Descargar búsqueda ({len(resultados):,}) .xlsx",
                data=xlsx_busq,
                file_name="busqueda_expediente_razon_social.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                key="dl_busq_xlsx",
                width="stretch",
            )


# =============================================================================
# EXPORTACIÓN DEL LISTADO DE EXPEDIENTES (LISTADO REAL DESDE EL ORIGEN)
# =============================================================================
def preparar_listado_expedientes(
    datos_df: pd.DataFrame,
    raw_df: pd.DataFrame | None = None,
    mapeo: dict[str, str | None] | None = None,
) -> pd.DataFrame:
    """Devuelve el listado de expedientes únicos con su información del origen."""
    if datos_df.empty:
        return pd.DataFrame()

    base_det = datos_df.drop_duplicates(subset=["Expediente"], keep="last").copy()

    if raw_df is not None and not raw_df.empty and mapeo and mapeo.get("expediente"):
        col_exp_raw = mapeo["expediente"]
        raw_prep = raw_df.copy()
        raw_prep["_exp_clave"] = raw_prep[col_exp_raw].fillna("").astype(str).str.strip()
        raw_prep = raw_prep[raw_prep["_exp_clave"].ne("")]
        raw_prep = raw_prep.drop_duplicates(subset=["_exp_clave"], keep="last").set_index(
            "_exp_clave"
        )

        expedientes_ordenados = base_det["Expediente"].tolist()
        indices_presentes = [e for e in expedientes_ordenados if e in raw_prep.index]
        if indices_presentes:
            listado_raw = raw_prep.loc[indices_presentes].reset_index(drop=True)
            return listado_raw

    cols_resumen = [
        c
        for c in [
            "Expediente",
            "Fecha de creación",
            "Fecha de cierre",
            "Año",
            "Procedimiento",
            "Equipo",
            "Brigada",
            "Estado",
        ]
        if c in base_det.columns
    ]
    return base_det[cols_resumen].reset_index(drop=True)


def construir_excel_expedientes(
    df_listado: pd.DataFrame, nombre_hoja: str = "Expedientes"
) -> bytes | None:
    """Genera un archivo .xlsx si openpyxl está instalado; retorna None si no está disponible."""
    try:
        import openpyxl  # noqa: F401
    except ImportError:
        return None

    salida = io.BytesIO()
    hoja_limpia = re.sub(r"[\[\]:*?/\\]", "_", nombre_hoja)[:31] or "Expedientes"

    df_export = df_listado.copy()
    for col in df_export.columns:
        if pd.api.types.is_datetime64_any_dtype(df_export[col]):
            df_export[col] = df_export[col].dt.strftime("%Y-%m-%d").fillna("")

    with pd.ExcelWriter(salida, engine="openpyxl") as writer:
        df_export.to_excel(writer, sheet_name=hoja_limpia, index=False)
        ws = writer.sheets[hoja_limpia]
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions

        for col_cells in ws.columns:
            col_letter = col_cells[0].column_letter
            max_len = max(len(str(cell.value or "")) for cell in col_cells)
            ws.column_dimensions[col_letter].width = min(max(max_len + 3, 12), 45)

    return salida.getvalue()


def boton_descarga_listado_expedientes(
    datos_df: pd.DataFrame,
    raw_df: pd.DataFrame | None,
    mapeo: dict[str, str | None] | None,
    nombre_base: str,
    clave_unica: str,
    etiqueta_contexto: str = "",
) -> None:
    """Muestra botones para descargar el listado de expedientes del subconjunto actual (.csv y .xlsx)."""
    listado = preparar_listado_expedientes(datos_df, raw_df=raw_df, mapeo=mapeo)
    total_exp = (
        int(listado["Expediente"].nunique())
        if "Expediente" in listado.columns and not listado.empty
        else len(listado)
    )

    if listado.empty:
        st.caption("No hay expedientes para descargar en este filtro.")
        return

    texto_ctx = f" ({etiqueta_contexto})" if etiqueta_contexto else ""
    st.caption(f"Listado disponible: **{total_exp:,}** expediente(s){texto_ctx}.")

    csv_bytes = listado.to_csv(index=False, sep=";").encode("utf-8-sig")
    xlsx_bytes = construir_excel_expedientes(listado, nombre_hoja=nombre_base)

    if xlsx_bytes is not None:
        col_csv, col_xlsx, _ = st.columns([1.8, 1.8, 3.4])
        with col_csv:
            st.download_button(
                label=f"⬇️ Listado expedientes ({total_exp:,}) .csv",
                data=csv_bytes,
                file_name=f"{nombre_base}_expedientes.csv",
                mime="text/csv",
                key=f"dl_csv_{clave_unica}",
                width="stretch",
            )
        with col_xlsx:
            st.download_button(
                label=f"📊 Listado expedientes ({total_exp:,}) .xlsx",
                data=xlsx_bytes,
                file_name=f"{nombre_base}_expedientes.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                key=f"dl_xlsx_{clave_unica}",
                width="stretch",
            )
    else:
        col_csv, _ = st.columns([2.2, 4.8])
        with col_csv:
            st.download_button(
                label=f"⬇️ Listado expedientes ({total_exp:,}) .csv",
                data=csv_bytes,
                file_name=f"{nombre_base}_expedientes.csv",
                mime="text/csv",
                key=f"dl_csv_{clave_unica}",
                width="stretch",
            )
        st.caption(
            "Para habilitar también la descarga `.xlsx`, agrega `openpyxl` a `requirements.txt` y reinicia la app."
        )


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
    equipo_seleccionado: str | None = None,
) -> tuple[pd.DataFrame, list[str]]:
    """Construye tabla con Equipo y debajo sus Brigadas; si se elige un equipo, muestra solo ese."""
    if datos.empty:
        return pd.DataFrame(), []

    base = datos.copy()
    base["Equipo"] = base["Equipo"].replace("", "SIN EQUIPO")
    base["Brigada"] = base["Brigada"].replace("", "SIN BRIGADA")

    anios = sorted(base["Año"].unique().tolist())
    equipos_ordenados = sorted(base["Equipo"].unique().tolist(), key=clave_alfabetica)

    if equipo_seleccionado and equipo_seleccionado != "Todos los equipos":
        equipos_a_mostrar = [eq for eq in equipos_ordenados if eq == equipo_seleccionado]
    else:
        equipos_a_mostrar = equipos_ordenados

    filas_visibles: list[dict[str, object]] = []

    for eq in equipos_a_mostrar:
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

        esta_expandido = (
            True
            if (equipo_seleccionado and equipo_seleccionado != "Todos los equipos")
            else (eq in equipos_expandidos)
        )
        icono = "▾" if esta_expandido else "▸"

        fila_eq: dict[str, object] = {"Equipo / Brigada": f"{icono} {eq}", "Tipo": "EQUIPO"}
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

    base_total = (
        base[base["Equipo"] == equipo_seleccionado]
        if (equipo_seleccionado and equipo_seleccionado != "Todos los equipos")
        else base
    )
    fila_total_gral: dict[str, object] = {
        "Equipo / Brigada": "TOTAL GENERAL",
        "Tipo": "TOTAL",
    }
    total_gral = 0
    for anio in anios:
        val_g = int(base_total[base_total["Año"] == anio]["Expediente"].nunique())
        fila_total_gral[str(anio)] = val_g
        total_gral += val_g
    fila_total_gral["TOTAL"] = total_gral
    filas_visibles.append(fila_total_gral)

    return pd.DataFrame(filas_visibles), equipos_ordenados


def mostrar_equipos_con_brigadas(
    df_tabla: pd.DataFrame,
    nombre_archivo: str,
    datos_subconjunto: pd.DataFrame | None = None,
    raw_df: pd.DataFrame | None = None,
    mapeo: dict[str, str | None] | None = None,
    etiqueta_contexto: str = "",
) -> None:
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

    if datos_subconjunto is not None:
        boton_descarga_listado_expedientes(
            datos_df=datos_subconjunto,
            raw_df=raw_df,
            mapeo=mapeo,
            nombre_base=nombre_archivo,
            clave_unica=f"eq_bri_{nombre_archivo}",
            etiqueta_contexto=etiqueta_contexto,
        )


def construir_equipos_con_estados(
    datos: pd.DataFrame,
    equipos_expandidos: set[str],
    equipo_seleccionado: str | None = None,
) -> tuple[pd.DataFrame, list[str]]:
    """Construye tabla con Equipo y debajo sus Estados; si se elige un equipo, muestra solo ese."""
    if datos.empty:
        return pd.DataFrame(), []

    base = datos.copy()
    base["Equipo"] = base["Equipo"].replace("", "SIN EQUIPO")
    base["Estado"] = base["Estado"].replace("", "SIN ESTADO")

    anios = sorted(base["Año"].unique().tolist())
    equipos_ordenados = sorted(base["Equipo"].unique().tolist(), key=clave_alfabetica)

    if equipo_seleccionado and equipo_seleccionado != "Todos los equipos":
        equipos_a_mostrar = [eq for eq in equipos_ordenados if eq == equipo_seleccionado]
    else:
        equipos_a_mostrar = equipos_ordenados

    filas_visibles: list[dict[str, object]] = []

    for eq in equipos_a_mostrar:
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

        esta_expandido = (
            True
            if (equipo_seleccionado and equipo_seleccionado != "Todos los equipos")
            else (eq in equipos_expandidos)
        )
        icono = "▾" if esta_expandido else "▸"

        fila_eq: dict[str, object] = {
            "Equipo / Estado": f"{icono} {eq}",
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

    base_total = (
        base[base["Equipo"] == equipo_seleccionado]
        if (equipo_seleccionado and equipo_seleccionado != "Todos los equipos")
        else base
    )
    fila_total_gral: dict[str, object] = {
        "Equipo / Estado": "TOTAL GENERAL",
        "Tipo": "TOTAL",
    }
    total_gral = 0
    for anio in anios:
        val_g = int(base_total[base_total["Año"] == anio]["Expediente"].nunique())
        fila_total_gral[str(anio)] = val_g
        total_gral += val_g
    fila_total_gral["TOTAL"] = total_gral
    filas_visibles.append(fila_total_gral)

    return pd.DataFrame(filas_visibles), equipos_ordenados


def mostrar_equipos_con_estados(
    df_equipos: pd.DataFrame,
    nombre_archivo: str,
    datos_subconjunto: pd.DataFrame | None = None,
    raw_df: pd.DataFrame | None = None,
    mapeo: dict[str, str | None] | None = None,
    etiqueta_contexto: str = "",
) -> None:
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

    if datos_subconjunto is not None:
        boton_descarga_listado_expedientes(
            datos_df=datos_subconjunto,
            raw_df=raw_df,
            mapeo=mapeo,
            nombre_base=nombre_archivo,
            clave_unica=f"eq_est_{nombre_archivo}",
            etiqueta_contexto=etiqueta_contexto,
        )


def construir_resumen_mensual(
    datos_universo: pd.DataFrame,
    anio_seleccionado: int,
    tiene_columna_cierre: bool,
) -> tuple[pd.DataFrame, str, pd.DataFrame]:
    """Construye serie mensual (Enero a Diciembre) de expedientes creados y cerrados con total acumulado."""
    creados_anio = datos_universo[datos_universo["Año"] == anio_seleccionado]
    conteo_creados = creados_anio.assign(
        _mes=creados_anio["Fecha de creación"].dt.month
    ).dropna(subset=["_mes"])
    conteo_creados["_mes"] = conteo_creados["_mes"].astype(int)
    creados_por_mes = conteo_creados.groupby("_mes")["Expediente"].nunique()

    if tiene_columna_cierre and datos_universo["Fecha de cierre"].notna().any():
        cerrados_df = datos_universo[
            datos_universo["Fecha de cierre"].dt.year == anio_seleccionado
        ].copy()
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
    total_creados = 0
    total_cerrados = 0
    for mes_num, mes_nombre in NOMBRES_MESES.items():
        c_val = int(creados_por_mes.get(mes_num, 0))
        r_val = int(cerrados_por_mes.get(mes_num, 0))
        total_creados += c_val
        total_cerrados += r_val
        filas.append(
            {
                "Mes": mes_nombre,
                "Expedientes creados": c_val,
                "Expedientes cerrados": r_val,
            }
        )

    filas.append(
        {
            "Mes": "TOTAL ACUMULADO",
            "Expedientes creados": total_creados,
            "Expedientes cerrados": total_cerrados,
        }
    )

    expedientes_vinculados = pd.concat(
        [creados_anio, cerrados_df], ignore_index=True
    ).drop_duplicates(subset=["Expediente"], keep="last")
    return pd.DataFrame(filas), modo_cierre, expedientes_vinculados


def crear_grafico_lineas_mensual(serie_mensual: pd.DataFrame) -> alt.Chart:
    """Genera gráfico de líneas con marcadores y etiquetas numéricas con las cantidades."""
    orden_meses = list(NOMBRES_MESES.values())
    datos_graf = serie_mensual[serie_mensual["Mes"].isin(orden_meses)]
    largo = datos_graf.melt(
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

    return (lineas + puntos + etiquetas).properties(height=420).interactive()


def construir_proyeccion_mensual(
    datos_universo: pd.DataFrame,
    anio_base: int,
    modelo: str = "Tendencia + Estacionalidad",
    ventana_meses: int = 6,
    procedimientos_seleccionados: list[str] | None = None,
    meses_nombres: dict[int, str] | None = None,
    fecha_hoy: date | None = None,
) -> tuple[pd.DataFrame, dict[str, float]]:
    if meses_nombres is None:
        meses_nombres = NOMBRES_MESES
    if fecha_hoy is None:
        fecha_hoy = date.today()

    anio_hoy = int(fecha_hoy.year)
    mes_hoy = int(fecha_hoy.month)

    cols_out = [
        "Año calendario",
        "Mes",
        "Mes_num",
        "Periodo",
        "Tipo",
        "Expedientes proyectados",
    ]
    base_df = datos_universo.copy()
    if procedimientos_seleccionados and "Procedimiento" in base_df.columns:
        base_df = base_df[base_df["Procedimiento"].isin(procedimientos_seleccionados)]

    serie = base_df.dropna(subset=["Fecha de creación", "Año"]).copy()
    if serie.empty:
        return pd.DataFrame(columns=cols_out), {
            "ritmo_base": 0.0,
            "factor_tendencia": 1.0,
            "ultimo_mes_real": 0.0,
            "meses_proyectados": 0.0,
        }

    serie["_anio"] = serie["Fecha de creación"].dt.year.astype(int)
    serie["_mes"] = serie["Fecha de creación"].dt.month.astype(int)
    hist = (
        serie.groupby(["_anio", "_mes"])["Expediente"]
        .nunique()
        .unstack(fill_value=0)
        .reindex(columns=list(range(1, 13)), fill_value=0)
    )

    anios_h = sorted(hist.index.tolist())
    crono = [int(hist.loc[a, m]) for a in anios_h for m in range(1, 13)]

    if len(hist) >= 2:
        prom_m = hist.mean(axis=0)
        media_g = max(float(prom_m.mean()), 1e-6)
        estac = {
            m: max(float(prom_m.get(m, media_g)) / media_g, 0.25) for m in range(1, 13)
        }
    else:
        estac = {m: 1.0 for m in range(1, 13)}

    if anio_base in hist.index:
        fila_b = hist.loc[anio_base]
        if anio_base < anio_hoy:
            meses_ref = list(range(1, 13))
            ult_mes = 12
        elif anio_base == anio_hoy:
            meses_ref = [m for m in range(1, mes_hoy + 1)]
            ult_mes = mes_hoy
        else:
            meses_ref = []
            ult_mes = 0
        ritmo = (
            float(np.mean([int(fila_b[m]) for m in meses_ref]))
            if meses_ref
            else (float(np.mean(crono)) if crono else 0.0)
        )
    else:
        ult_mes = 12 if anio_base < anio_hoy else (mes_hoy if anio_base == anio_hoy else 0)
        ritmo = float(np.mean(crono)) if crono else 0.0

    tendencia = 1.0
    if len(anios_h) >= 2:
        tot_a = hist.sum(axis=1)
        v_prev = float(tot_a.get(anios_h[-2], 0.0))
        v_ult = float(tot_a.get(anios_h[-1], 0.0))
        if v_prev > 0 and v_ult > 0:
            tendencia = max(0.75, min(1.35, v_ult / v_prev))

    win = max(1, min(ventana_meses, len(crono))) if crono else 1
    pm_val = float(np.mean(crono[-win:])) if crono else ritmo

    pendiente, intercepto, t_idx = 0.0, ritmo, float(len(crono))
    if len(crono) >= 3:
        pendiente, intercepto = np.polyfit(
            np.arange(len(crono), dtype=float), np.array(crono, dtype=float), 1
        )

    def es_futuro(anio_obj: int, mes_obj: int) -> bool:
        return (anio_obj, mes_obj) > (anio_hoy, mes_hoy)

    def estimar(anio_obj: int, mes_obj: int, paso_f: int) -> int:
        if modelo == "Promedio Móvil":
            val = pm_val
        elif modelo == "Regresión Lineal":
            val = float(pendiente * (t_idx + max(0, paso_f - 1)) + intercepto)
        elif modelo == "Promedio Histórico":
            val = ritmo
        else:
            f_anio = 1.0 if anio_obj == anio_base else tendencia
            val = ritmo * f_anio * estac[mes_obj]
        return max(0, round(val))

    filas, paso, meses_proy = [], 0, 0
    for anio_obj in (anio_base, anio_base + 1):
        for m_num, m_nom in meses_nombres.items():
            if not es_futuro(anio_obj, m_num):
                real_v = (
                    int(hist.loc[anio_obj, m_num])
                    if (anio_obj in hist.index)
                    else 0
                )
                v_fin, tipo_d = real_v, "Real"
            else:
                paso += 1
                meses_proy += 1
                v_fin, tipo_d = estimar(anio_obj, m_num, paso), "Proyectado"

            filas.append(
                {
                    "Año calendario": anio_obj,
                    "Mes": m_nom,
                    "Mes_num": m_num,
                    "Periodo": f"{anio_obj}-{m_num:02d}",
                    "Tipo": tipo_d,
                    "Expedientes proyectados": v_fin,
                }
            )

    return pd.DataFrame(filas, columns=cols_out), {
        "ritmo_base": ritmo,
        "factor_tendencia": tendencia,
        "ultimo_mes_real": float(ult_mes),
        "meses_proyectados": float(meses_proy),
    }


def crear_grafico_lineas_proyeccion(df_proy: pd.DataFrame) -> alt.Chart:
    """Genera gráfico lineal mensual con marcadores y etiquetas para valores reales y proyectados."""
    grafico = df_proy.copy()
    grafico["Etiqueta"] = grafico["Expedientes proyectados"].map(lambda n: f"{int(n):,}")
    orden_periodos = grafico["Periodo"].tolist()

    base = alt.Chart(grafico).encode(
        x=alt.X("Periodo:N", sort=orden_periodos, title="Mes / Año"),
        y=alt.Y("Expedientes proyectados:Q", title="Expedientes creados"),
        tooltip=[
            alt.Tooltip("Periodo:N", title="Periodo"),
            alt.Tooltip("Tipo:N", title="Tipo de dato"),
            alt.Tooltip("Expedientes proyectados:Q", title="Expedientes", format=","),
        ],
    )

    linea_continua = base.mark_line(strokeWidth=2.5, color="#287FB4")
    puntos = base.mark_point(filled=True, size=70).encode(
        color=alt.Color(
            "Tipo:N",
            title="Tipo de dato",
            scale=alt.Scale(
                domain=["Real", "Proyectado"],
                range=["#287FB4", "#E06D53"],
            ),
        )
    )
    etiquetas = base.mark_text(
        dy=-12,
        fontSize=10,
        fontWeight="bold",
    ).encode(text="Etiqueta:N")

    return (linea_continua + puntos + etiquetas).properties(height=420).interactive()


def renderizar_pestana_proyecciones(
    datos_universo: pd.DataFrame,
    meses_nombres: dict[int, str] | None = None,
    raw_df: pd.DataFrame | None = None,
    mapeo: dict[str, str | None] | None = None,
) -> None:
    """Renderiza la pestaña de Proyecciones Mensuales con horizonte desde hoy hacia el futuro."""
    st.markdown(
        '<div class="barra-azul">PROYECCIÓN MENSUAL DE EXPEDIENTES CREADOS</div>',
        unsafe_allow_html=True,
    )

    if datos_universo.empty or datos_universo["Fecha de creación"].isna().all():
        st.info("No hay fechas de creación válidas para generar proyecciones mensuales.")
        return

    hoy_ref = date.today()
    anios_datos = sorted(
        datos_universo["Año"].dropna().unique().astype(int).tolist(),
        reverse=True,
    )
    anios_disponibles = sorted(set(anios_datos + [hoy_ref.year]), reverse=True)

    procedimientos_disponibles: list[str] = []
    if "Procedimiento" in datos_universo.columns:
        procedimientos_disponibles = sorted(
            datos_universo["Procedimiento"].dropna().astype(str).unique().tolist(),
            key=clave_alfabetica,
        )

    col_anio, _ = st.columns([2, 3])
    with col_anio:
        idx_defecto = (
            anios_disponibles.index(hoy_ref.year)
            if hoy_ref.year in anios_disponibles
            else 0
        )
        anio_ref = st.selectbox(
            "Año base de consulta (se proyectan solo periodos posteriores a hoy)",
            options=anios_disponibles,
            index=idx_defecto,
            key="anio_base_proyeccion",
        )

    with st.expander("📁 Elegir procedimiento (opcional)", expanded=False):
        modo_proc = st.radio(
            "Alcance de procedimientos",
            options=["Todos los procedimientos", "Seleccionar procedimiento(s)"],
            index=0,
            horizontal=True,
            key="modo_proc_proy",
        )
        if modo_proc == "Seleccionar procedimiento(s)" and procedimientos_disponibles:
            procs_elegidos = st.multiselect(
                "Procedimientos a proyectar",
                options=procedimientos_disponibles,
                default=[procedimientos_disponibles[0]],
                key="lista_proc_proy",
            )
        else:
            procs_elegidos = None

    with st.expander("⚙️ Elegir modelo estadístico de proyección", expanded=False):
        col_mod, col_win = st.columns([2, 1])
        with col_mod:
            modelo_elegido = st.selectbox(
                "Tipo de modelo estadístico",
                options=MODELOS_PROYECCION,
                index=0,
                key="modelo_estadistico_proy",
            )
        with col_win:
            ventana_pm = st.slider(
                "Ventana (meses) para Promedio Móvil",
                min_value=2,
                max_value=24,
                value=6,
                step=1,
                key="ventana_pm_proy",
                disabled=(modelo_elegido != "Promedio Móvil"),
            )

        st.caption(
            "• Tendencia + Estacionalidad: ritmo base ajustado por variación interanual y estacionalidad por mes. "
            "• Regresión Lineal: recta de tendencia ajustada sobre la serie cronológica histórica. "
            "• Promedio Móvil: promedio de los últimos meses seleccionados. "
            "• Promedio Histórico: ritmo mensual promedio sin ajustes adicionales."
        )

    df_proy, info_proy = construir_proyeccion_mensual(
        datos_universo=datos_universo,
        anio_base=anio_ref,
        modelo=modelo_elegido,
        ventana_meses=ventana_pm,
        procedimientos_seleccionados=procs_elegidos,
        meses_nombres=meses_nombres,
        fecha_hoy=hoy_ref,
    )

    if df_proy.empty or df_proy["Expedientes proyectados"].sum() == 0:
        st.info("No hay suficientes registros para el procedimiento o año seleccionado.")
        return

    total_anio_base = int(
        df_proy[df_proy["Año calendario"] == anio_ref]["Expedientes proyectados"].sum()
    )
    proy_resto_base = int(
        df_proy[
            (df_proy["Año calendario"] == anio_ref) & (df_proy["Tipo"] == "Proyectado")
        ]["Expedientes proyectados"].sum()
    )
    total_anio_sig = int(
        df_proy[df_proy["Año calendario"] == anio_ref + 1][
            "Expedientes proyectados"
        ].sum()
    )

    m1, m2, m3, m4 = st.columns(4)
    m1.metric(f"Ritmo base mensual ({anio_ref})", f"{info_proy['ritmo_base']:,.1f}")
    m2.metric(f"Proyectado futuro {anio_ref}", f"{proy_resto_base:,}")
    m3.metric(f"Total {anio_ref} (real + futuro)", f"{total_anio_base:,}")
    m4.metric(f"Total {anio_ref + 1} (real + futuro)", f"{total_anio_sig:,}")

    etiqueta_proc = (
        "Todos los procedimientos"
        if not procs_elegidos
        else ", ".join(procs_elegidos)
    )
    st.caption(
        f"Fecha de corte: **{hoy_ref.strftime('%d/%m/%Y')}** (solo periodos posteriores a hoy se marcan como *Proyectado*) · "
        f"Procedimiento: **{etiqueta_proc}** · Modelo activo: **{modelo_elegido}**"
    )

    st.altair_chart(crear_grafico_lineas_proyeccion(df_proy), width="stretch")

    tabla_visible = df_proy[
        ["Año calendario", "Mes", "Periodo", "Tipo", "Expedientes proyectados"]
    ]
    st.dataframe(
        tabla_visible,
        width="stretch",
        hide_index=True,
        height=min(560, 38 + len(tabla_visible) * 35),
    )

    sub_proy = datos_universo[
        datos_universo["Año"].isin([anio_ref, anio_ref + 1])
    ].copy()
    if procs_elegidos and "Procedimiento" in sub_proy.columns:
        sub_proy = sub_proy[sub_proy["Procedimiento"].isin(procs_elegidos)]

    boton_descarga_listado_expedientes(
        datos_df=sub_proy,
        raw_df=raw_df,
        mapeo=mapeo,
        nombre_base=f"proyeccion_{anio_ref}_{anio_ref + 1}",
        clave_unica=f"proy_{anio_ref}",
        etiqueta_contexto=f"años {anio_ref}-{anio_ref + 1}",
    )


def mostrar_tabla(
    datos: pd.DataFrame,
    mensaje_vacio: str,
    nombre_archivo: str,
    datos_subconjunto: pd.DataFrame | None = None,
    raw_df: pd.DataFrame | None = None,
    mapeo: dict[str, str | None] | None = None,
    etiqueta_contexto: str = "",
) -> None:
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

    if datos_subconjunto is not None:
        boton_descarga_listado_expedientes(
            datos_df=datos_subconjunto,
            raw_df=raw_df,
            mapeo=mapeo,
            nombre_base=nombre_archivo,
            clave_unica=f"tabla_{nombre_archivo}",
            etiqueta_contexto=etiqueta_contexto,
        )


def seleccionar_columna(
    columnas: list[str],
    sugerida: str | None,
    clave: str,
    etiqueta: str,
    opcional: bool = False,
) -> str | None:
    opciones = (["— No seleccionar —"] if opcional else []) + columnas
    indice = opciones.index(sugerida) if sugerida in opciones else 0
    seleccion = st.selectbox(etiqueta, opciones, index=indice, key=clave)
    if opcional and seleccion == "— No seleccionar —":
        return None
    return seleccion


# =============================================================================
# MÓDULO AJUSTADO: TODOS LOS EQUIPOS, TODAS LAS BRIGADAS Y ESTADOS DE EXPEDIENTES
# =============================================================================
def construir_tabla_brigada_estados(
    datos_base: pd.DataFrame,
    equipo_sel: str = "Todos los equipos",
    brigada_sel: str = "Todas las brigadas",
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Construye tabla mostrando la Brigada y los estados de sus expedientes, junto al detalle filtrado."""
    if datos_base.empty:
        return pd.DataFrame(), pd.DataFrame()

    df_f = datos_base.copy()
    df_f["Equipo"] = (
        df_f["Equipo"].fillna("").astype(str).str.strip().replace("", "SIN EQUIPO")
    )
    df_f["Brigada"] = (
        df_f["Brigada"].fillna("").astype(str).str.strip().replace("", "SIN BRIGADA")
    )
    df_f["Estado"] = (
        df_f["Estado"].fillna("").astype(str).str.strip().replace("", "SIN ESTADO")
    )

    if equipo_sel and equipo_sel != "Todos los equipos":
        df_f = df_f[df_f["Equipo"] == equipo_sel]

    if brigada_sel and brigada_sel != "Todas las brigadas":
        df_f = df_f[df_f["Brigada"] == brigada_sel]

    if df_f.empty:
        return pd.DataFrame(), pd.DataFrame()

    piv = pd.pivot_table(
        df_f,
        index="Brigada",
        columns="Estado",
        values="Expediente",
        aggfunc=pd.Series.nunique,
        fill_value=0,
    ).astype(int)

    estados_ord = sorted(piv.columns.tolist(), key=clave_alfabetica)
    piv = piv.reindex(columns=estados_ord, fill_value=0)
    piv["TOTAL"] = piv.sum(axis=1).astype(int)

    brigadas_ord = sorted(piv.index.tolist(), key=clave_alfabetica)
    piv = piv.reindex(brigadas_ord)

    fila_tot = piv.sum(axis=0).to_frame().T
    fila_tot.index = ["TOTAL GENERAL"]
    fila_tot = fila_tot.astype(int)

    out = pd.concat([piv, fila_tot], axis=0).reset_index()
    out = out.rename(columns={"index": "Brigada"})
    out.columns = [str(c) for c in out.columns]
    return out, df_f


def renderizar_modulo_desglose_prof_estado(
    datos_df: pd.DataFrame,
    raw_df: pd.DataFrame | None = None,
    mapeo: dict[str, str | None] | None = None,
) -> None:
    """Renderiza el desglose con 'Todos los equipos', 'Todas las brigadas' y estados de expedientes."""
    st.markdown(
        '<div class="barra-azul">DESGLOSE POR EQUIPO, BRIGADA, PROFESIONAL Y ESTADO</div>',
        unsafe_allow_html=True,
    )

    if datos_df.empty:
        st.info("No hay expedientes para mostrar en el desglose.")
        return

    trabajo = datos_df.copy()
    trabajo["Equipo"] = (
        trabajo["Equipo"].fillna("").astype(str).str.strip().replace("", "SIN EQUIPO")
    )
    trabajo["Brigada"] = (
        trabajo["Brigada"].fillna("").astype(str).str.strip().replace("", "SIN BRIGADA")
    )

    opciones_equipos = ["Todos los equipos"] + sorted(
        trabajo["Equipo"].unique().tolist(), key=clave_alfabetica
    )

    col_eq_box, col_bri_box = st.columns(2, gap="large")
    with col_eq_box:
        equipo_elegido = st.selectbox(
            "Desplegable de equipos",
            options=opciones_equipos,
            index=0,
            key="mod_nuevo_equipo_sel",
        )

    sub_bri = (
        trabajo[trabajo["Equipo"] == equipo_elegido]
        if equipo_elegido != "Todos los equipos"
        else trabajo
    )
    opciones_brigadas = ["Todas las brigadas"] + sorted(
        sub_bri["Brigada"].unique().tolist(), key=clave_alfabetica
    )

    with col_bri_box:
        brigada_elegida = st.selectbox(
            "Desplegable de brigadas",
            options=opciones_brigadas,
            index=0,
            key="mod_nuevo_brigada_sel",
        )

    tabla_res, sub_detalle = construir_tabla_brigada_estados(
        datos_base=trabajo,
        equipo_sel=equipo_elegido,
        brigada_sel=brigada_elegida,
    )

    if tabla_res.empty:
        st.info("No hay registros para la combinación seleccionada.")
        return

    st.caption(f"Equipo: **{equipo_elegido}** · Brigada: **{brigada_elegida}**")
    st.dataframe(
        tabla_res,
        width="stretch",
        hide_index=True,
        height=min(560, 40 + len(tabla_res) * 35),
    )

    boton_descarga_listado_expedientes(
        datos_df=sub_detalle,
        raw_df=raw_df,
        mapeo=mapeo,
        nombre_base="brigada_y_estados",
        clave_unica="desglose_brigada_estados",
        etiqueta_contexto=f"{equipo_elegido} / {brigada_elegida}",
    )


# =============================================================================
# CABECERA Y CONFIGURACIÓN DE LA HOJA
# =============================================================================
st.markdown(
    '<h1 class="titulo-principal">Expedientes por año de creación</h1>',
    unsafe_allow_html=True,
)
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
    st.caption(
        "La consulta se almacena en caché durante 2 minutos para reducir lecturas repetidas."
    )

if actualizar:
    cargar_google_sheets.clear()
    obtener_ultima_modificacion_archivo.clear()

if not spreadsheet_id or not nombre_pestana or "gcp_service_account" not in st.secrets:
    st.info(
        "Para iniciar, configura el ID de la hoja, el nombre de la pestaña y las credenciales "
        "de Google en la sección Secrets de Streamlit Community Cloud."
    )
    st.stop()

info_modificacion: dict[str, str] = {
    "texto": "No disponible",
    "iso": "",
    "autor": "",
    "nombre_archivo": "",
}
try:
    _cred_mod = dict(st.secrets["gcp_service_account"])
    _huella_mod = hashlib.sha256(
        json.dumps(_cred_mod, sort_keys=True).encode("utf-8")
    ).hexdigest()
    info_modificacion = obtener_ultima_modificacion_archivo(spreadsheet_id, _huella_mod)
    if actualizar and info_modificacion.get("iso"):
        st.session_state["ultima_mod_detectada"] = info_modificacion["iso"]
except Exception:
    info_modificacion = {
        "texto": "No disponible (revisa permisos de Drive API / metadata)",
        "iso": "",
        "autor": "",
        "nombre_archivo": "",
    }

# Si cambia la fecha de última modificación del archivo compartido, refresca los datos automáticamente
if info_modificacion.get("iso"):
    prev_mod = st.session_state.get("ultima_mod_detectada")
    if prev_mod and prev_mod != info_modificacion["iso"]:
        cargar_google_sheets.clear()
    st.session_state["ultima_mod_detectada"] = info_modificacion["iso"]

try:
    credenciales = dict(st.secrets["gcp_service_account"])
    huella = hashlib.sha256(
        json.dumps(credenciales, sort_keys=True).encode("utf-8")
    ).hexdigest()
    with st.spinner("Conectando con Google Sheets y leyendo los registros..."):
        raw = cargar_google_sheets(spreadsheet_id, nombre_pestana, huella)
    hora_consulta = formatear_hora_lectura_actual()
    st.sidebar.success(f"Lectura completada: {len(raw):,} filas de Google Sheets.")
    st.sidebar.caption(f"🕒 Última modificación del archivo: **{info_modificacion['texto']}**")
    if info_modificacion.get("autor"):
        st.sidebar.caption(f"Modificado por: {info_modificacion['autor']}")
    st.sidebar.caption(f"Última lectura del tablero: {hora_consulta}")
    autor_txt = f" · Por: <b>{info_modificacion['autor']}</b>" if info_modificacion.get("autor") else ""
    st.markdown(
        f'<div class="ultima-mod">'
        f'<span>🕒 <b>Última modificación del archivo compartido:</b> {info_modificacion["texto"]}{autor_txt}</span>'
        f'<span>🔄 Última lectura: <b>{hora_consulta}</b></span>'
        f'</div>',
        unsafe_allow_html=True,
    )
except Exception as exc:
    st.error(
        "No se pudo conectar con Google Sheets. Revisa que el ID sea correcto, que exista la pestaña "
        "indicada y que hayas compartido la hoja con el correo de la cuenta de servicio como Lector. "
        f"Detalle técnico: {type(exc).__name__}."
    )
    st.stop()

if raw.empty:
    st.warning(
        "La pestaña configurada no contiene registros. Verifica la primera fila de encabezados y los datos."
    )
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
    st.caption(
        "El panel intenta reconocer los encabezados automáticamente. Puedes corregirlos aquí."
    )
    col_exp = seleccionar_columna(
        columnas, sugerencias["expediente"], "map_exp_v2", "Expediente"
    )
    col_fecha = seleccionar_columna(
        columnas, sugerencias["fecha_creacion"], "map_fecha_v2", "Fecha de creación", True
    )
    col_fecha_cierre = seleccionar_columna(
        columnas,
        sugerencias["fecha_cierre"],
        "map_fecha_cierre_v2",
        "Fecha de cierre (opcional)",
        True,
    )
    col_anio = seleccionar_columna(
        columnas,
        sugerencias["anio_creacion"],
        "map_anio_v2",
        "Año de creación (alternativo)",
        True,
    )
    col_equipo = seleccionar_columna(
        columnas, sugerencias["equipo"], "map_equipo_v2", "Equipo"
    )
    col_brigada = seleccionar_columna(
        columnas, sugerencias["brigada"], "map_brigada_v2", "Brigada (opcional)", True
    )
    col_proc = seleccionar_columna(
        columnas, sugerencias["procedimiento"], "map_proc_v2", "Procedimiento", True
    )
    col_estado = seleccionar_columna(
        columnas, sugerencias["estado"], "map_estado_v2", "Estado"
    )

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
    st.info(
        "Abre «Configurar columnas del origen» en el panel izquierdo y relaciona cada campo."
    )
    st.stop()

if datos.empty:
    st.warning(
        "No hay expedientes válidos con identificador y año de creación reconocibles."
    )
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
st.markdown(
    "#### Estado de los expedientes (actualiza dinámicamente todos los cuadros)"
)
st.markdown(
    '<p class="nota">Selecciona o deselecciona cualquier estado para actualizar al instante los cuadros y totales según los estados marcados (<b>ARCHIVADO</b> inicia desmarcado por defecto).</p>',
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
cols_estado = st.columns(num_cols)

for idx, estado_nombre in enumerate(lista_estados):
    with cols_estado[idx % num_cols]:
        checked = st.checkbox(
            f"{estado_nombre} ({int(conteo_estados[estado_nombre]):,})",
            value=valor_inicial_estado(estado_nombre, valor_defecto),
            key=f"chk_estado_{version_actual}_{idx}",
        )
        if checked:
            estados_activos.append(estado_nombre)

datos_filtrados = datos[datos["Estado"].isin(estados_activos)].copy()


# =============================================================================
# INDICADORES PRINCIPALES (KPIs)
# =============================================================================
total_exp = int(datos_filtrados["Expediente"].nunique())
total_proc = int(datos_filtrados["Procedimiento"].nunique())
total_eq = int(datos_filtrados["Equipo"].nunique())
anios_unicos = sorted(datos_filtrados["Año"].unique().tolist())
rango_anios = (
    f"{anios_unicos[0]} - {anios_unicos[-1]}"
    if len(anios_unicos) > 1
    else (str(anios_unicos[0]) if anios_unicos else "-")
)

k1, k2, k3, k4 = st.columns(4)
k1.metric("Expedientes activos (filtro)", f"{total_exp:,}")
k2.metric("Procedimientos distintos", f"{total_proc:,}")
k3.metric("Equipos distintos", f"{total_eq:,}")
k4.metric("Rango de años", rango_anios)


# =============================================================================
# PESTAÑAS DE ANÁLISIS
# =============================================================================
(
    tab_busqueda,
    tab_proc,
    tab_eq_bri,
    tab_eq_est,
    tab_mensual,
    tab_proyecciones,
    tab_calidad,
) = st.tabs(
    [
        "Búsqueda",
        "Por Procedimiento",
        "Equipos y Brigadas",
        "Equipos y Estados",
        "Creados vs. Cerrados (Mensual)",
        "Proyecciones Mensuales",
        "Calidad de datos",
    ]
)

with tab_busqueda:
    renderizar_apartado_busqueda(
        raw_df=raw,
        datos_df=datos,
        mapeo=mapeo,
    )

with tab_proc:
    st.markdown(
        '<div class="barra-azul">EXPEDIENTES POR PROCEDIMIENTO Y AÑO DE CREACIÓN</div>',
        unsafe_allow_html=True,
    )
    matriz_proc = construir_matriz(datos_filtrados, "Procedimiento")
    mostrar_tabla(
        matriz_proc,
        "No hay expedientes para los estados seleccionados.",
        "expedientes_por_procedimiento",
        datos_subconjunto=datos_filtrados,
        raw_df=raw,
        mapeo=mapeo,
        etiqueta_contexto="estados activos",
    )

with tab_eq_bri:
    st.markdown(
        '<div class="barra-azul">EXPEDIENTES POR EQUIPO Y BRIGADA</div>',
        unsafe_allow_html=True,
    )
    if "equipos_expandidos_bri" not in st.session_state:
        st.session_state["equipos_expandidos_bri"] = set()

    equipos_disp_bri = sorted(
        datos_filtrados["Equipo"].replace("", "SIN EQUIPO").unique().tolist(),
        key=clave_alfabetica,
    )
    if equipos_disp_bri:
        col_sel_b, col_btn_b = st.columns([3.5, 1.5])
        with col_sel_b:
            eq_objetivo_bri = st.selectbox(
                "Seleccionar equipo (muestra su contenido; elige 'Todos los equipos' para ver todos)",
                options=["Todos los equipos"] + equipos_disp_bri,
                key="sel_eq_bri",
            )
        with col_btn_b:
            st.write("")
            if st.button(
                "Expandir / Contraer todos",
                key="btn_todos_bri",
                width="stretch",
                disabled=(eq_objetivo_bri != "Todos los equipos"),
            ):
                if len(st.session_state["equipos_expandidos_bri"]) == len(equipos_disp_bri):
                    st.session_state["equipos_expandidos_bri"] = set()
                else:
                    st.session_state["equipos_expandidos_bri"] = set(equipos_disp_bri)
                st.rerun()
    else:
        eq_objetivo_bri = None

    sub_eq_bri = (
        datos_filtrados[datos_filtrados["Equipo"].replace("", "SIN EQUIPO") == eq_objetivo_bri]
        if (eq_objetivo_bri and eq_objetivo_bri != "Todos los equipos")
        else datos_filtrados
    )

    df_eq_bri, _ = construir_equipos_con_brigadas(
        datos_filtrados,
        st.session_state["equipos_expandidos_bri"],
        equipo_seleccionado=eq_objetivo_bri,
    )
    mostrar_equipos_con_brigadas(
        df_eq_bri,
        "equipos_y_brigadas",
        datos_subconjunto=sub_eq_bri,
        raw_df=raw,
        mapeo=mapeo,
        etiqueta_contexto=eq_objetivo_bri or "Todos los equipos",
    )
    st.divider()
    renderizar_modulo_desglose_prof_estado(
        datos_df=datos_filtrados,
        raw_df=raw,
        mapeo=mapeo,
    )

with tab_eq_est:
    st.markdown(
        '<div class="barra-azul">EXPEDIENTES POR EQUIPO Y ESTADO</div>',
        unsafe_allow_html=True,
    )
    if "equipos_expandidos_est" not in st.session_state:
        st.session_state["equipos_expandidos_est"] = set()

    equipos_disp_est = sorted(
        datos_filtrados["Equipo"].replace("", "SIN EQUIPO").unique().tolist(),
        key=clave_alfabetica,
    )
    if equipos_disp_est:
        col_sel_e, col_btn_e = st.columns([3.5, 1.5])
        with col_sel_e:
            eq_objetivo_est = st.selectbox(
                "Seleccionar equipo (muestra su contenido; elige 'Todos los equipos' para ver todos)",
                options=["Todos los equipos"] + equipos_disp_est,
                key="sel_eq_est",
            )
        with col_btn_e:
            st.write("")
            if st.button(
                "Expandir / Contraer todos",
                key="btn_todos_est",
                width="stretch",
                disabled=(eq_objetivo_est != "Todos los equipos"),
            ):
                if len(st.session_state["equipos_expandidos_est"]) == len(equipos_disp_est):
                    st.session_state["equipos_expandidos_est"] = set()
                else:
                    st.session_state["equipos_expandidos_est"] = set(equipos_disp_est)
                st.rerun()
    else:
        eq_objetivo_est = None

    sub_eq_est = (
        datos_filtrados[datos_filtrados["Equipo"].replace("", "SIN EQUIPO") == eq_objetivo_est]
        if (eq_objetivo_est and eq_objetivo_est != "Todos los equipos")
        else datos_filtrados
    )

    df_eq_est, _ = construir_equipos_con_estados(
        datos_filtrados,
        st.session_state["equipos_expandidos_est"],
        equipo_seleccionado=eq_objetivo_est,
    )
    mostrar_equipos_con_estados(
        df_eq_est,
        "equipos_y_estados",
        datos_subconjunto=sub_eq_est,
        raw_df=raw,
        mapeo=mapeo,
        etiqueta_contexto=eq_objetivo_est or "Todos los equipos",
    )

with tab_mensual:
    st.markdown(
        '<div class="barra-azul">EXPEDIENTES CREADOS VS. CERRADOS (MENSUAL)</div>',
        unsafe_allow_html=True,
    )
    anios_mensual = sorted(
        datos["Año"].dropna().unique().astype(int).tolist(), reverse=True
    )
    anio_mensual = st.selectbox(
        "Selecciona el año de análisis",
        options=anios_mensual,
        index=0,
        key="anio_mensual_sel",
    )
    tiene_cierre = bool(col_fecha_cierre)
    serie_mensual, modo_cierre, exp_mensual = construir_resumen_mensual(
        datos, anio_mensual, tiene_cierre
    )
    st.caption(f"Criterio de cierre: *{modo_cierre}*")
    st.altair_chart(crear_grafico_lineas_mensual(serie_mensual), width="stretch")
    mostrar_tabla(
        serie_mensual,
        "No hay datos mensuales para el año seleccionado.",
        f"creados_vs_cerrados_{anio_mensual}",
        datos_subconjunto=exp_mensual,
        raw_df=raw,
        mapeo=mapeo,
        etiqueta_contexto=f"año {anio_mensual}",
    )

with tab_proyecciones:
    renderizar_pestana_proyecciones(
        datos,
        meses_nombres=NOMBRES_MESES,
        raw_df=raw,
        mapeo=mapeo,
    )

with tab_calidad:
    st.markdown(
        '<div class="barra-azul">RESUMEN DE CALIDAD Y LIMPIEZA DE DATOS</div>',
        unsafe_allow_html=True,
    )
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Filas en hoja origen", f"{calidad['filas_origen']:,}")
    c2.metric(
        "Expedientes duplicados eliminados", f"{calidad['duplicados_expediente']:,}"
    )
    c3.metric(
        "Fechas de creación no reconocidas", f"{calidad['fechas_invalidas']:,}"
    )
    c4.metric("Filas descartadas sin año", f"{calidad['sin_anio']:,}")
    st.dataframe(datos_filtrados.head(100), width="stretch", hide_index=True)
    boton_descarga_listado_expedientes(
        datos_df=datos_filtrados,
        raw_df=raw,
        mapeo=mapeo,
        nombre_base="calidad_datos",
        clave_unica="calidad_datos",
        etiqueta_contexto="expedientes filtrados",
    )
