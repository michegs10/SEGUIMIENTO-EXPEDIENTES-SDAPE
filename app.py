except Exception as exc:
    st.error(
        "No se pudo conectar con Google Sheets. Revisa que el ID sea correcto, que exista la pestaña "
        "indicada y que hayas compartido la hoja con el correo de la cuenta de servicio como Lector. "
        f"Detalle técnico: {type(exc).__name__}."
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

with st.sidebar.expander("Configurar columnas del origen", expanded=False):
    st.caption("El panel intenta reconocer los encabezados automáticamente. Puedes corregirlos aquí.")
    col_exp = seleccionar_columna(columnas, sugerencias["expediente"], "map_exp", "Expediente")
    col_fecha = seleccionar_columna(columnas, sugerencias["fecha_creacion"], "map_fecha", "Fecha de creación", True)
    col_anio = seleccionar_columna(columnas, sugerencias["anio_creacion"], "map_anio", "Año de creación (alternativo)", True)
    col_proc = seleccionar_columna(columnas, sugerencias["procedimiento"], "map_proc", "Procedimiento")
    col_equipo = seleccionar_columna(columnas, sugerencias["equipo"], "map_equipo", "Equipo")
    col_estado = seleccionar_columna(columnas, sugerencias["estado"], "map_estado", "Estado")

mapeo = {
    "expediente": col_exp,
    "fecha_creacion": col_fecha,
    "anio_creacion": col_anio,
    "procedimiento": col_proc,
    "equipo": col_equipo,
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


# =============================================================================
# FILTROS Y RESUMEN DE CALIDAD
# =============================================================================
st.markdown("#### Estado de los expedientes")
f1, f2, f3 = st.columns([1.2, 1.2, 3.6])
with f1:
    incluir_sin = st.checkbox("Sin Resolución", value=True, key="filtro_sin_resolucion")
with f2:
    incluir_con = st.checkbox("Con Resolución", value=True, key="filtro_con_resolucion")
with f3:
    st.markdown(
        '<p class="nota">Las categorías reconocen variantes con o sin tildes, mayúsculas y espacios repetidos.</p>',
        unsafe_allow_html=True,
    )

filtrados = filtrar_por_estado(datos, incluir_sin, incluir_con)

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

estados_fuera = datos.loc[
    datos["Categoría de estado"].eq(CATEGORIA_NO_CLASIFICADO), "Estado"
].value_counts()
if not estados_fuera.empty:
    with st.expander(f"Estados fuera de las dos categorías ({int(estados_fuera.sum()):,} expedientes)"):
        st.dataframe(estados_fuera.rename("Cantidad").to_frame(), use_container_width=True)

m1, m2, m3, m4 = st.columns(4)
m1.metric("Expedientes del origen", f"{len(datos):,}")
m2.metric("Expedientes filtrados", f"{len(filtrados):,}")
m3.metric("Años identificados", f"{datos['Año'].nunique():,}")
m4.metric("Procedimientos", f"{datos['Procedimiento'].nunique():,}")


# =============================================================================
# TRES PESTAÑAS DEL PANEL
# =============================================================================
tab_resumen, tab_procedimiento, tab_equipos = st.tabs(
    ["📊 Resumen General", "📋 Por Procedimiento", "🏢 Comparativo por Equipos"]
)

with tab_resumen:
    st.markdown(
        f'<div class="barra-azul">TOTAL DE EXPEDIENTES POR AÑO: {len(filtrados):,}</div>',
        unsafe_allow_html=True,
    )
    tabla_anual = construir_resumen_anual(filtrados)
    mostrar_tabla(tabla_anual, "No hay expedientes para los estados seleccionados.")

with tab_procedimiento:
    st.markdown('<div class="barra-azul">EXPEDIENTES POR PROCEDIMIENTO Y AÑO</div>', unsafe_allow_html=True)
    matriz_procedimiento = construir_matriz(filtrados, "Procedimiento")
    mostrar_tabla(matriz_procedimiento, "No hay expedientes para los estados seleccionados.")

with tab_equipos:
    st.markdown('<div class="barra-azul">COMPARATIVO DE EXPEDIENTES POR EQUIPO Y AÑO</div>', unsafe_allow_html=True)
    matriz_equipos = construir_matriz(filtrados, "Equipo")
    mostrar_tabla(matriz_equipos, "No hay expedientes para los estados seleccionados.")

st.divider()
st.caption(
    f"Versión didáctica {APP_VERSION} · Fuente: Google Sheets · "
    "Los filtros de estado afectan exclusivamente a estas tres pestañas."
)
