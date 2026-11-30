from __future__ import annotations

import hashlib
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
APP_VERSION = "1.20.4"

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

    return pd.DataFrame(filas), modo_cierre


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
        x=alt.X("Mes:N", sort=orden