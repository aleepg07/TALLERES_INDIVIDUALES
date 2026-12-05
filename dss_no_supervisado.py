"""
Sistema de Soporte a la Toma de Decisiones (DSS) Completo — ML No Supervisado
Conectado en vivo a MongoDB Atlas (ecommerce_taller: ordenes + clientes) y al
pipeline serializado en modelo_no_supervisado.joblib (Taller 3).
"""

import joblib
import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st
from pymongo import MongoClient
from pymongo.errors import PyMongoError
from sklearn.cluster import KMeans
from sklearn.metrics import silhouette_score

# ==============================================================================
# CONFIGURACIÓN DE PÁGINA Y CONSTANTES
# ==============================================================================
st.set_page_config(
    page_title="DSS E-Commerce | ML No Supervisado",
    page_icon="📊",
    layout="wide",
    initial_sidebar_state="expanded",
)

MONGO_URI = "mongodb+srv://estudiante_taller:claseIA@cluster0.wrt7oj0.mongodb.net/"
DB_NAME = "ecommerce_taller"
COLLECTION_ORDENES = "ordenes"
COLLECTION_CLIENTES = "clientes"
MODEL_PATH = "modelo_no_supervisado.joblib"

MESES = {
    1: "Enero", 2: "Febrero", 3: "Marzo", 4: "Abril",
    5: "Mayo", 6: "Junio", 7: "Julio", 8: "Agosto",
    9: "Septiembre", 10: "Octubre", 11: "Noviembre", 12: "Diciembre",
}

COLORES_ANOMALIA = {"Normal": "#64748b", "Atípica": "#dc2626"}


# ==============================================================================
# CARGA DE ARTEFACTOS Y DATOS EN VIVO
# ==============================================================================
@st.cache_resource
def cargar_artefactos(path: str = MODEL_PATH) -> dict | None:
    try:
        return joblib.load(path)
    except FileNotFoundError:
        return None


@st.cache_data(ttl=300)
def cargar_datos_mongodb() -> pd.DataFrame:
    client = MongoClient(MONGO_URI, serverSelectionTimeoutMS=8000)
    db = client[DB_NAME]
    ordenes = list(db[COLLECTION_ORDENES].find({}))
    clientes = list(db[COLLECTION_CLIENTES].find({}, {"_id": 1, "segmento": 1, "direccion.pais": 1}))
    client.close()

    if not ordenes:
        return pd.DataFrame()

    df_ord = pd.DataFrame(ordenes)
    if clientes:
        df_cli = pd.DataFrame(clientes)
        df_cli["pais"] = df_cli["direccion"].apply(
            lambda d: d.get("pais", "Desconocido") if isinstance(d, dict) else "Desconocido"
        )
        df_cli = df_cli.rename(columns={"_id": "id_cliente", "segmento": "segmento_cliente"})[
            ["id_cliente", "segmento_cliente", "pais"]
        ]
        df_ord = df_ord.merge(df_cli, on="id_cliente", how="left")
    else:
        df_ord["segmento_cliente"] = "Desconocido"
        df_ord["pais"] = "Desconocido"

    return df_ord


@st.cache_data
def calcular_curvas_validacion(X_scaled_bytes: bytes, shape: tuple[int, int]) -> pd.DataFrame:
    X_arr = np.frombuffer(X_scaled_bytes, dtype=np.float64).reshape(shape)
    filas = []
    for k in range(2, 9):
        km = KMeans(n_clusters=k, random_state=42, n_init=10)
        etiquetas = km.fit_predict(X_arr)
        filas.append({
            "k": k,
            "Inercia": round(float(km.inertia_), 2),
            "Silueta": round(float(silhouette_score(X_arr, etiquetas)), 4),
        })
    return pd.DataFrame(filas)


def preprocesar_ordenes(
    df_raw: pd.DataFrame, columnas_modelo: list[str], medianas: dict | None = None
) -> tuple[pd.DataFrame, pd.DataFrame]:
    df = df_raw.copy()
    df["id_orden_ref"] = df["_id"].astype(str) if "_id" in df.columns else df.index.astype(str)

    fecha_dt = pd.to_datetime(df.get("fecha_orden"), errors="coerce")
    df["fecha_orden_dt"] = fecha_dt
    df["anio_mes"] = fecha_dt.dt.strftime("%Y-%m").fillna("Sin fecha")
    df["mes_orden"] = fecha_dt.dt.month

    df["cantidad_items"] = df.get("items", pd.Series(dtype=object)).apply(
        lambda x: len(x) if isinstance(x, (list, tuple)) else np.nan
    )
    df["tiene_resena"] = df.get("resena", pd.Series(dtype=object)).apply(
        lambda x: 1 if (x is not None and pd.notna(x) and str(x).strip() != "") else 0
    )

    for col in ["total_orden", "tiempo_entrega_dias"]:
        df[col] = pd.to_numeric(df[col], errors="coerce") if col in df.columns else np.nan

    # Conservar columnas de auditoría / negocio para análisis cruzado
    df["estado_real"] = df.get("estado", "Desconocido").fillna("Desconocido")
    df["canal_venta"] = df.get("canal_venta", "Desconocido").fillna("Desconocido")
    df["metodo_pago"] = df.get("metodo_pago", "Desconocido").fillna("Desconocido")
    df["segmento_cliente"] = df.get("segmento_cliente", "Desconocido").fillna("Desconocido")
    df["pais"] = df.get("pais", "Desconocido").fillna("Desconocido")

    # Indicadores de calidad de datos observados en el dataset
    df["flag_entrega_negativa"] = df["tiempo_entrega_dias"] < 0
    df["flag_total_nulo"] = df["total_orden"].isna()

    df_modelo = df.drop(columns=[c for c in ["_id", "id_cliente", "estado"] if c in df.columns])
    for col in columnas_modelo:
        if col not in df_modelo.columns:
            df_modelo[col] = np.nan

    X = df_modelo[columnas_modelo].copy()
    for col in columnas_modelo:
        mediana_val = medianas.get(col) if medianas else None
        if mediana_val is None or pd.isna(mediana_val):
            mediana_val = X[col].median()
        if pd.isna(mediana_val):
            mediana_val = 0.0
        X[col] = X[col].fillna(mediana_val)

    meta_cols = [
        "id_orden_ref", "fecha_orden_dt", "anio_mes", "estado_real",
        "canal_venta", "metodo_pago", "segmento_cliente", "pais",
        "flag_entrega_negativa", "flag_total_nulo",
    ]
    return df[meta_cols].copy(), X


def asignar_etiquetas_negocio(resumen_clusters: pd.DataFrame) -> dict[int, str]:
    etiquetas = {}
    med_total = resumen_clusters["total_orden"].median()
    med_entrega = resumen_clusters["tiempo_entrega_dias"].median()
    med_items = resumen_clusters["cantidad_items"].median()

    for cluster_id, row in resumen_clusters.iterrows():
        alto_valor = row["total_orden"] >= med_total
        entrega_lenta = row["tiempo_entrega_dias"] > med_entrega
        alto_volumen = row["cantidad_items"] >= med_items

        if alto_valor and not entrega_lenta:
            etiquetas[cluster_id] = f"Clúster {cluster_id}: VIP / Alto Valor Eficiente"
        elif alto_valor and entrega_lenta:
            etiquetas[cluster_id] = f"Clúster {cluster_id}: Alto Valor con Riesgo Logístico"
        elif not alto_valor and entrega_lenta:
            etiquetas[cluster_id] = f"Clúster {cluster_id}: Logística Crítica / Demora Alta"
        elif alto_volumen:
            etiquetas[cluster_id] = f"Clúster {cluster_id}: Volumen Estándar / Multi-ítem"
        else:
            etiquetas[cluster_id] = f"Clúster {cluster_id}: Ticket Bajo / Compra Rápida"

    return etiquetas


def explicar_desviacion(row: pd.Series, medias: pd.Series, stds: pd.Series) -> str:
    motivos = []
    if row.get("flag_entrega_negativa", False):
        motivos.append(f"Dato corrupto: entrega negativa ({row['tiempo_entrega_dias']:.0f} d)")
    if row.get("flag_total_nulo", False):
        motivos.append("Dato faltante: total_orden nulo (imputado)")

    for col, nombre in [
        ("total_orden", "Monto"),
        ("tiempo_entrega_dias", "Días de entrega"),
        ("cantidad_items", "Cantidad de ítems"),
    ]:
        std_val = stds[col] if stds[col] > 0 else 1.0
        z = (row[col] - medias[col]) / std_val
        if z > 1.8:
            motivos.append(f"{nombre} muy superior al promedio ({row[col]:.1f} vs {medias[col]:.1f})")
        elif z < -1.8:
            motivos.append(f"{nombre} muy inferior al promedio ({row[col]:.1f} vs {medias[col]:.1f})")

    if not motivos:
        motivos.append("Combinación atípica de variables respecto al patrón global")
    return " | ".join(motivos)


# ==============================================================================
# CARGA Y EJECUCIÓN DEL PIPELINE
# ==============================================================================
artefactos = cargar_artefactos()
if artefactos is None:
    st.error(f"No se encontró `{MODEL_PATH}`. Ejecuta primero el notebook `Taller_ML_no_supervisado..ipynb`.")
    st.stop()

try:
    df_raw = cargar_datos_mongodb()
except PyMongoError as e:
    st.error(f"Error de conexión con MongoDB Atlas: {e}")
    st.stop()

if df_raw.empty:
    st.warning("La colección `ordenes` está vacía.")
    st.stop()

scaler = artefactos["scaler"]
kmeans = artefactos["kmeans"]
iso_forest = artefactos["isolation_forest"]
pca = artefactos["pca"]
columnas_modelo = artefactos["columnas_modelo"]
medianas_entrenamiento = artefactos.get("medianas")

df_meta, X_limpio = preprocesar_ordenes(df_raw, columnas_modelo, medianas_entrenamiento)
X_scaled = scaler.transform(X_limpio)

df_completo = pd.concat([df_meta, X_limpio], axis=1)
df_completo["Cluster"] = kmeans.predict(X_scaled)
df_completo["Anomalia"] = np.where(iso_forest.predict(X_scaled) == -1, "Atípica", "Normal")
df_completo["Score_Anomalia"] = iso_forest.decision_function(X_scaled)

pca_coords = pca.transform(X_scaled)
df_completo["PCA_1"] = pca_coords[:, 0]
df_completo["PCA_2"] = pca_coords[:, 1]

resumen_global = (
    df_completo.groupby("Cluster")
    .agg(
        Ordenes=("Cluster", "count"),
        total_orden=("total_orden", "mean"),
        tiempo_entrega_dias=("tiempo_entrega_dias", "mean"),
        cantidad_items=("cantidad_items", "mean"),
        tasa_resenas=("tiene_resena", "mean"),
        pct_anomalias=("Anomalia", lambda s: (s == "Atípica").mean() * 100),
    )
    .round(2)
)
etiquetas_negocio = asignar_etiquetas_negocio(resumen_global)
df_completo["Segmento"] = df_completo["Cluster"].map(etiquetas_negocio)

# ==============================================================================
# SIDEBAR: FILTROS GLOBALES E INFORMACIÓN DEL PIPELINE
# ==============================================================================
with st.sidebar:
    st.header("🎛️ Filtros de Análisis")
    canales_disp = sorted(df_completo["canal_venta"].unique().tolist())
    estados_disp = sorted(df_completo["estado_real"].unique().tolist())
    seg_cli_disp = sorted(df_completo["segmento_cliente"].unique().tolist())

    canales_sel = st.multiselect("Canal de venta:", canales_disp, default=canales_disp)
    estados_sel = st.multiselect("Estado de orden:", estados_disp, default=estados_disp)
    seg_cli_sel = st.multiselect("Segmento de cliente:", seg_cli_disp, default=seg_cli_disp)

    min_t, max_t = float(df_completo["total_orden"].min()), float(df_completo["total_orden"].max())
    rango_total = st.slider("Rango de monto ($):", min_value=min_t, max_value=max_t, value=(min_t, max_t))

    if st.button("🔄 Actualizar datos desde MongoDB", use_container_width=True):
        cargar_datos_mongodb.clear()
        st.rerun()

    st.divider()
    st.subheader("🧠 Arquitectura del Pipeline")
    var_pca = pca.explained_variance_ratio_.sum() * 100
    st.markdown(
        f"- **Clustering:** K-Means (`k={kmeans.n_clusters}`)\n"
        f"- **Anomalías:** Isolation Forest (`5%`)\n"
        f"- **Escalado:** `RobustScaler`\n"
        f"- **PCA 2D:** `{var_pca:.1f}%` varianza explicada\n"
        f"- **Fuente:** `{DB_NAME}.{COLLECTION_ORDENES}`"
    )

mask_filt = (
    df_completo["canal_venta"].isin(canales_sel)
    & df_completo["estado_real"].isin(estados_sel)
    & df_completo["segmento_cliente"].isin(seg_cli_sel)
    & df_completo["total_orden"].between(rango_total[0], rango_total[1])
)
df_analisis = df_completo[mask_filt].copy()

# ==============================================================================
# ENCABEZADO Y KPIs EJECUTIVOS
# ==============================================================================
st.title("📊 Sistema de Soporte a la Toma de Decisiones (DSS)")
st.caption(
    "Segmentación comercial, auditoría de anomalías y simulación prescriptiva con ML No Supervisado "
    "| Fuente en vivo: MongoDB Atlas (`ecommerce_taller`)"
)

if df_analisis.empty:
    st.warning("No hay órdenes que coincidan con los filtros seleccionados en la barra lateral.")
    st.stop()

resumen_clusters = (
    df_analisis.groupby("Cluster")
    .agg(
        Ordenes=("Cluster", "count"),
        Ingreso_Total=("total_orden", "sum"),
        total_orden=("total_orden", "mean"),
        tiempo_entrega_dias=("tiempo_entrega_dias", "mean"),
        cantidad_items=("cantidad_items", "mean"),
        tasa_resenas=("tiene_resena", "mean"),
        tasa_cancelacion=("estado_real", lambda s: (s == "Cancelada").mean() * 100),
        pct_anomalias=("Anomalia", lambda s: (s == "Atípica").mean() * 100),
    )
    .round(2)
)

n_total = len(df_analisis)
ingreso_total = df_analisis["total_orden"].sum()
n_anom = int((df_analisis["Anomalia"] == "Atípica").sum())
monto_riesgo = df_analisis.loc[df_analisis["Anomalia"] == "Atípica", "total_orden"].sum()
n_neg = int(df_analisis["flag_entrega_negativa"].sum())

c1, c2, c3, c4, c5, c6 = st.columns(6)
c1.metric("Órdenes Filtradas", f"{n_total:,}", f"{n_total / len(df_completo) * 100:.0f}% del total")
c2.metric("Facturación Analizada", f"${ingreso_total:,.0f}")
c3.metric("Ticket Promedio", f"${df_analisis['total_orden'].mean():,.2f}")
c4.metric("Entrega Promedio", f"{df_analisis['tiempo_entrega_dias'].mean():.1f} d", f"{n_neg} negativas", delta_color="off")
c5.metric("Órdenes Atípicas", f"{n_anom:,}", f"{n_anom / n_total * 100:.1f}%", delta_color="inverse")
c6.metric("Monto en Riesgo", f"${monto_riesgo:,.0f}")

# ==============================================================================
# PESTAÑAS DEL DSS
# ==============================================================================
tab1, tab2, tab3, tab4, tab5 = st.tabs([
    "🗺️ Segmentación y Perfiles",
    "🎯 Estrategia Prescriptiva y ROI",
    "🚨 Auditoría y Calidad de Datos",
    "⚡ Clasificador en Tiempo Real",
    "📈 Validación Técnica del Modelo",
])

# --- TAB 1: SEGMENTACIÓN Y PERFILES ---
with tab1:
    st.subheader("Proyección PCA y Comparativa Multivariable de Clústeres")
    g_left, g_right = st.columns([3, 2])

    with g_left:
        fig_pca = px.scatter(
            df_analisis,
            x="PCA_1",
            y="PCA_2",
            color="Segmento",
            symbol="Anomalia",
            symbol_map={"Normal": "circle", "Atípica": "x"},
            hover_data={
                "id_orden_ref": True,
                "estado_real": True,
                "canal_venta": True,
                "total_orden": ":,.2f",
                "tiempo_entrega_dias": ":.1f",
                "cantidad_items": True,
                "PCA_1": False,
                "PCA_2": False,
            },
            title=f"Mapa Bidimensional PCA ({pca.explained_variance_ratio_[0]*100:.1f}% + {pca.explained_variance_ratio_[1]*100:.1f}% var.)",
            height=480,
        )
        fig_pca.update_traces(marker=dict(size=8, opacity=0.82))
        st.plotly_chart(fig_pca, use_container_width=True)

    with g_right:
        # Gráfico Radar normalizado 0-1 por clúster
        medias_radar = df_analisis.groupby("Segmento")[columnas_modelo].mean()
        rango_cols = medias_radar.max() - medias_radar.min()
        norm_radar = (medias_radar - medias_radar.min()) / rango_cols.replace(0, 1)

        fig_radar = go.Figure()
        etiquetas_eje = ["Ticket ($)", "Días Entrega", "Ítems", "Mes", "Tasa Reseña"]
        for seg, row in norm_radar.iterrows():
            vals = row.tolist()
            fig_radar.add_trace(go.Scatterpolar(
                r=vals + [vals[0]],
                theta=etiquetas_eje + [etiquetas_eje[0]],
                fill="toself",
                name=seg.split(":")[0],
                opacity=0.65,
            ))
        fig_radar.update_layout(
            polar=dict(radialaxis=dict(visible=True, range=[0, 1])),
            title="Perfil Relativo por Clúster (Radar 0–1)",
            height=480,
            legend=dict(orientation="h", yanchor="bottom", y=-0.22),
        )
        st.plotly_chart(fig_radar, use_container_width=True)

    st.subheader("Tabla Comparativa de Perfiles por Clúster")
    tabla_mostrar = resumen_clusters.copy()
    tabla_mostrar.insert(0, "Etiqueta_Negocio", [etiquetas_negocio[c] for c in tabla_mostrar.index])
    tabla_mostrar["Participacion_%"] = (tabla_mostrar["Ordenes"] / n_total * 100).round(1).astype(str) + "%"
    tabla_mostrar["tasa_resenas"] = (tabla_mostrar["tasa_resenas"] * 100).round(1).astype(str) + "%"
    tabla_mostrar["tasa_cancelacion"] = tabla_mostrar["tasa_cancelacion"].astype(str) + "%"
    tabla_mostrar["pct_anomalias"] = tabla_mostrar["pct_anomalias"].astype(str) + "%"
    st.dataframe(tabla_mostrar, use_container_width=True)

    csv_seg = df_analisis.drop(columns=["fecha_orden_dt"]).to_csv(index=False).encode("utf-8")
    st.download_button(
        "⬇️ Descargar dataset segmentado (.csv)",
        data=csv_seg,
        file_name="ordenes_segmentadas_dss.csv",
        mime="text/csv",
    )

# --- TAB 2: MOTOR DE ESTRATEGIA PRESCRIPTIVA Y ROI ---
with tab2:
    st.subheader("Diagnóstico, Cruce Operativo y Simulador de Impacto Financiero")
    clusters_disp = sorted(resumen_clusters.index.tolist())
    cluster_sel = st.selectbox(
        "Selecciona un clúster para analizar:",
        options=clusters_disp,
        format_func=lambda c: etiquetas_negocio[c],
    )

    df_clu = df_analisis[df_analisis["Cluster"] == cluster_sel]
    perfil = resumen_clusters.loc[cluster_sel]
    global_avg = df_analisis[["total_orden", "tiempo_entrega_dias", "cantidad_items", "tiene_resena"]].mean()

    m1, m2, m3, m4, m5 = st.columns(5)
    m1.metric("Ticket Promedio", f"${perfil['total_orden']:,.2f}", f"{perfil['total_orden'] - global_avg['total_orden']:+.2f} vs global")
    m2.metric("Tiempo de Entrega", f"{perfil['tiempo_entrega_dias']:.1f} d", f"{perfil['tiempo_entrega_dias'] - global_avg['tiempo_entrega_dias']:+.1f} d", delta_color="inverse")
    m3.metric("Ítems por Orden", f"{perfil['cantidad_items']:.1f}", f"{perfil['cantidad_items'] - global_avg['cantidad_items']:+.1f}")
    m4.metric("Tasa de Reseñas", f"{perfil['tasa_resenas'] * 100:.1f}%", f"{(perfil['tasa_resenas'] - global_avg['tiene_resena']) * 100:+.1f}%")
    m5.metric("Tasa Cancelación", f"{perfil['tasa_cancelacion']:.1f}%")

    ch1, ch2 = st.columns(2)
    with ch1:
        dist_est = df_clu["estado_real"].value_counts().reset_index()
        dist_est.columns = ["Estado", "Ordenes"]
        fig_est = px.bar(
            dist_est, x="Estado", y="Ordenes", color="Estado",
            title="Distribución Real de Estados en este Clúster",
            color_discrete_map={"Entregada": "#16a34a", "Devuelta": "#d97706", "Cancelada": "#dc2626"},
            height=330,
        )
        st.plotly_chart(fig_est, use_container_width=True)
    with ch2:
        dist_canal = df_clu["canal_venta"].value_counts().reset_index()
        dist_canal.columns = ["Canal", "Ordenes"]
        fig_can = px.pie(
            dist_canal, names="Canal", values="Ordenes", hole=0.45,
            title="Participación por Canal de Venta en este Clúster",
            height=330,
        )
        st.plotly_chart(fig_can, use_container_width=True)

    st.markdown("### Plan de Acción Recomendado")
    if perfil["total_orden"] >= global_avg["total_orden"]:
        st.success("**Estrategia Comercial (Alto Valor):** Programa de fidelización VIP, envío prioritario y acceso anticipado a lanzamientos.")
    else:
        st.info("**Estrategia Comercial (Crecimiento de Ticket):** Venta cruzada (cross-selling) y paquetes por volumen (bundles).")

    if perfil["tiempo_entrega_dias"] > global_avg["tiempo_entrega_dias"]:
        st.warning("**Plan de Choque Logístico:** Auditar transportadoras, renegociar SLA de última milla y activar alertas proactivas.")
    else:
        st.success("**Desempeño Logístico Óptimo:** Mantener acuerdos de despacho actuales y destacar velocidad de entrega en campañas.")

    st.markdown("### 💰 Simulador de Impacto Financiero (Proyección Gerencial)")
    s1, s2 = st.columns(2)
    red_cancel = s1.slider("Reducción esperada en cancelaciones (%):", 0, 50, 15)
    inc_ticket = s2.slider("Incremento de ticket por cross-selling (%):", 0, 30, 8)

    ing_canceladas = df_clu.loc[df_clu["estado_real"] == "Cancelada", "total_orden"].sum()
    ing_validas = df_clu.loc[df_clu["estado_real"] != "Cancelada", "total_orden"].sum()
    ahorro_cancel = ing_canceladas * (red_cancel / 100.0)
    uplift_ticket = ing_validas * (inc_ticket / 100.0)
    impacto_total = ahorro_cancel + uplift_ticket

    r1, r2, r3 = st.columns(3)
    r1.metric("Ingresos Recuperados (Cancelaciones)", f"${ahorro_cancel:,.2f}")
    r2.metric("Ingreso Incremental (Ticket)", f"${uplift_ticket:,.2f}")
    r3.metric("Impacto Financiero Total Estimado", f"${impacto_total:,.2f}")

# --- TAB 3: AUDITORÍA DE ANOMALÍAS Y CALIDAD DE DATOS ---
with tab3:
    st.subheader("Alerta Temprana: Órdenes Atípicas y Calidad de Datos")

    q1, q2, q3 = st.columns(3)
    q1.info(f"🕒 Entregas negativas (`< 0` días): **{int(df_analisis['flag_entrega_negativa'].sum())}** órdenes")
    q2.info(f"💲 `total_orden` nulo (imputado): **{int(df_analisis['flag_total_nulo'].sum())}** órdenes")
    metodos_sucios = df_analisis["metodo_pago"].isin(["pse", "tarjeta_credito"]).sum()
    q3.info(f"🏷️ Métodos de pago sin normalizar (`pse`, `tarjeta_credito`): **{int(metodos_sucios)}** órdenes")

    df_anom = df_analisis[df_analisis["Anomalia"] == "Atípica"].copy()
    if df_anom.empty:
        st.info("No hay órdenes atípicas dentro de los filtros actuales.")
    else:
        medias_glob = df_analisis[["total_orden", "tiempo_entrega_dias", "cantidad_items"]].mean()
        stds_glob = df_analisis[["total_orden", "tiempo_entrega_dias", "cantidad_items"]].std()
        df_anom["Motivo_Desviacion"] = df_anom.apply(lambda r: explicar_desviacion(r, medias_glob, stds_glob), axis=1)
        df_anom = df_anom.sort_values("Score_Anomalia", ascending=True)

        fig_anom = px.scatter(
            df_analisis,
            x="tiempo_entrega_dias",
            y="total_orden",
            color="Anomalia",
            color_discrete_map=COLORES_ANOMALIA,
            hover_data=["id_orden_ref", "estado_real", "canal_venta", "cantidad_items", "Score_Anomalia"],
            title="Distribución Monto vs. Días de Entrega (Anomalías en Rojo)",
            height=420,
        )
        st.plotly_chart(fig_anom, use_container_width=True)

        cols_mostrar = [
            "id_orden_ref", "Segmento", "estado_real", "canal_venta",
            "total_orden", "tiempo_entrega_dias", "cantidad_items",
            "Score_Anomalia", "Motivo_Desviacion",
        ]
        st.dataframe(df_anom[cols_mostrar].round({"Score_Anomalia": 4, "total_orden": 2}), use_container_width=True)

        csv_anom = df_anom[cols_mostrar].to_csv(index=False).encode("utf-8")
        st.download_button(
            "⬇️ Descargar reporte de anomalías (.csv)",
            data=csv_anom,
            file_name="auditoria_anomalias_dss.csv",
            mime="text/csv",
        )

# --- TAB 4: CLASIFICADOR EN TIEMPO REAL ---
with tab4:
    st.subheader("Simulador y Clasificador de Nuevas Órdenes en Tiempo Real")
    with st.form("form_nueva_orden"):
        fc1, fc2, fc3 = st.columns(3)
        total_in = fc1.number_input("Total de la orden ($ USD)", min_value=0.0, value=4500.0, step=50.0)
        entrega_in = fc2.slider("Tiempo de entrega (días)", min_value=0, max_value=120, value=25)
        items_in = fc3.slider("Cantidad de ítems", min_value=1, max_value=15, value=4)

        fc4, fc5 = st.columns(2)
        mes_in = fc4.selectbox("Mes de la orden", options=list(MESES.keys()), format_func=lambda m: f"{m} - {MESES[m]}", index=5)
        resena_in = fc5.toggle("¿El cliente dejó reseña?", value=True)
        submitted = st.form_submit_button("⚡ Evaluar Orden en Tiempo Real", use_container_width=True)

    if submitted:
        datos_nuevo = pd.DataFrame([{
            "total_orden": float(total_in),
            "tiempo_entrega_dias": float(entrega_in),
            "cantidad_items": float(items_in),
            "mes_orden": float(mes_in),
            "tiene_resena": 1.0 if resena_in else 0.0,
        }])[columnas_modelo]

        datos_scaled = scaler.transform(datos_nuevo)
        cluster_pred = int(kmeans.predict(datos_scaled)[0])
        anom_pred = int(iso_forest.predict(datos_scaled)[0])
        score_nuevo = float(iso_forest.decision_function(datos_scaled)[0])
        distancias = kmeans.transform(datos_scaled)[0]
        pca_nuevo = pca.transform(datos_scaled)[0]

        res1, res2, res3 = st.columns(3)
        res1.success(f"**Segmento Asignado:**\n\n{etiquetas_negocio.get(cluster_pred, f'Clúster {cluster_pred}')}")
        if anom_pred == -1:
            res2.error(f"**Estado de Anomalía:**\n\n🚨 ATÍPICA (Score: `{score_nuevo:.4f}`)")
        else:
            res2.info(f"**Estado de Anomalía:**\n\n✅ NORMAL (Score: `{score_nuevo:.4f}`)")
        res3.metric("Distancia al Centroide Asignado", f"{distancias[cluster_pred]:.3f}")

        if anom_pred == -1:
            st.warning("**Protocolo Operativo:** Retener despacho automático, validar facturación/fraude y confirmar disponibilidad logística.")
        else:
            st.success("**Protocolo Operativo:** Procesar por flujo estándar correspondiente al segmento asignado.")

        v1, v2 = st.columns(2)
        with v1:
            df_dist = pd.DataFrame({
                "Clúster": [etiquetas_negocio.get(i, f"Clúster {i}") for i in range(len(distancias))],
                "Distancia": np.round(distancias, 3),
            }).sort_values("Distancia", ascending=True)
            fig_dist = px.bar(
                df_dist, x="Distancia", y="Clúster", orientation="h", text="Distancia",
                title="Distancia Euclidiana Escalar a cada Centroide (menor = más afín)",
                height=360,
            )
            st.plotly_chart(fig_dist, use_container_width=True)

        with v2:
            fig_pos = px.scatter(
                df_analisis, x="PCA_1", y="PCA_2", color="Segmento", opacity=0.45,
                title="Ubicación de la Orden Simulada en el Mapa PCA",
                height=360,
            )
            fig_pos.add_trace(go.Scatter(
                x=[pca_nuevo[0]], y=[pca_nuevo[1]],
                mode="markers+text",
                marker=dict(size=18, color="#facc15", symbol="star", line=dict(width=2, color="#0f172a")),
                name="Nueva Orden",
                text=["Nueva Orden"],
                textposition="top center",
            ))
            st.plotly_chart(fig_pos, use_container_width=True)

# --- TAB 5: VALIDACIÓN TÉCNICA Y EVOLUCIÓN TEMPORAL ---
with tab5:
    st.subheader("Evaluación Matemática del Clustering y Tendencia Temporal")
    df_val = calcular_curvas_validacion(np.ascontiguousarray(X_scaled, dtype=np.float64).tobytes(), X_scaled.shape)

    vc1, vc2 = st.columns(2)
    with vc1:
        fig_codo = px.line(df_val, x="k", y="Inercia", markers=True, title="Método del Codo (Inercia por k)")
        fig_codo.add_vline(x=kmeans.n_clusters, line_dash="dash", line_color="#dc2626", annotation_text=f"k elegido = {kmeans.n_clusters}")
        st.plotly_chart(fig_codo, use_container_width=True)

    with vc2:
        fig_sil = px.line(df_val, x="k", y="Silueta", markers=True, title="Puntaje de Silueta (Separación de Clústeres)")
        fig_sil.add_vline(x=kmeans.n_clusters, line_dash="dash", line_color="#dc2626", annotation_text=f"k elegido = {kmeans.n_clusters}")
        st.plotly_chart(fig_sil, use_container_width=True)

    st.subheader("Evolución Mensual de Facturación por Segmento")
    df_trend = (
        df_analisis[df_analisis["anio_mes"] != "Sin fecha"]
        .groupby(["anio_mes", "Segmento"], as_index=False)["total_orden"]
        .sum()
        .sort_values("anio_mes")
    )
    if not df_trend.empty:
        fig_trend = px.area(
            df_trend,
            x="anio_mes",
            y="total_orden",
            color="Segmento",
            title="Ingresos Mensuales por Segmento de Orden ($ USD)",
            labels={"anio_mes": "Año-Mes", "total_orden": "Ingresos ($)"},
            height=400,
        )
        st.plotly_chart(fig_trend, use_container_width=True)
