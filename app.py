"""
Aplicación Web Interactiva - Predictor Inteligente del Estado de Pedidos
Conectada a MongoDB Atlas (ecommerce_taller.ordenes) y al modelo supervisado
serializado en modelo_taller.joblib (Taller 2).
"""

import joblib
import numpy as np
import pandas as pd
import plotly.express as px
import streamlit as st
from pymongo import MongoClient
from pymongo.errors import PyMongoError

# ==============================================================================
# CONFIGURACIÓN DE PÁGINA
# ==============================================================================
st.set_page_config(
    page_title="Predictor de Órdenes | E-Commerce ML",
    page_icon="📦",
    layout="wide",
    initial_sidebar_state="expanded",
)

MONGO_URI = "mongodb+srv://estudiante_taller:claseIA@cluster0.wrt7oj0.mongodb.net/"
DB_NAME = "ecommerce_taller"
COLLECTION_NAME = "ordenes"
MODEL_PATH = "modelo_taller.joblib"

MESES = {
    1: "Enero", 2: "Febrero", 3: "Marzo", 4: "Abril",
    5: "Mayo", 6: "Junio", 7: "Julio", 8: "Agosto",
    9: "Septiembre", 10: "Octubre", 11: "Noviembre", 12: "Diciembre",
}

COLORES_ESTADO = {
    "Entregada": "#16a34a",
    "Devuelta": "#d97706",
    "Cancelada": "#dc2626",
}


# ==============================================================================
# CARGA DE ARTEFACTOS Y DATOS
# ==============================================================================
@st.cache_resource
def cargar_modelo(path: str = MODEL_PATH) -> dict | None:
    try:
        return joblib.load(path)
    except FileNotFoundError:
        return None


@st.cache_data(ttl=300)
def cargar_ordenes_mongodb() -> pd.DataFrame:
    client = MongoClient(MONGO_URI, serverSelectionTimeoutMS=8000)
    registros = list(client[DB_NAME][COLLECTION_NAME].find({}))
    client.close()
    if not registros:
        return pd.DataFrame()
    df = pd.DataFrame(registros)
    df["mes_orden"] = pd.to_datetime(df.get("fecha_orden"), errors="coerce").dt.month
    df["cantidad_items"] = df.get("items", pd.Series(dtype=object)).apply(
        lambda x: len(x) if isinstance(x, (list, tuple)) else 0
    )
    df["tiene_resena"] = df.get("resena", pd.Series(dtype=object)).notnull().astype(int)
    df["total_orden"] = pd.to_numeric(df.get("total_orden"), errors="coerce")
    df["tiempo_entrega_dias"] = pd.to_numeric(df.get("tiempo_entrega_dias"), errors="coerce")
    return df


def construir_vector_entrada(
    encoder_columns: list[str],
    target_column: str,
    tiempo_entrega: float,
    total_orden: float,
    mes_orden: int,
    cantidad_items: int,
    tiene_resena: int,
    canal_venta: str,
    metodo_pago: str,
) -> pd.DataFrame:
    """Construye la fila exacta con las columnas codificadas que espera el modelo."""
    fila = {col: 0.0 for col in encoder_columns if col != target_column}
    fila["tiempo_entrega_dias"] = float(tiempo_entrega)
    fila["total_orden"] = float(total_orden)
    fila["mes_orden"] = float(mes_orden)
    fila["cantidad_items"] = float(cantidad_items)
    fila["tiene_resena"] = float(tiene_resena)

    col_canal = f"canal_venta_{canal_venta}"
    if col_canal in fila:
        fila[col_canal] = 1.0

    col_pago = f"metodo_pago_{metodo_pago}"
    if col_pago in fila:
        fila[col_pago] = 1.0

    ordered_cols = [c for c in encoder_columns if c != target_column]
    return pd.DataFrame([fila])[ordered_cols]


# ==============================================================================
# INICIALIZACIÓN
# ==============================================================================
artifact = cargar_modelo()
if artifact is None:
    st.error(f"No se encontró `{MODEL_PATH}` en el repositorio.")
    st.stop()

model = artifact["model"]
scaler = artifact["scaler"]
encoder_columns = list(artifact["encoder_columns"])
target_column = artifact["target_column"]
num_cols = list(scaler.feature_names_in_)

# Cargar datos en vivo (opcionalmente tolerante si falla la red)
df_live = pd.DataFrame()
mongo_error = None
try:
    df_live = cargar_ordenes_mongodb()
except PyMongoError as exc:
    mongo_error = str(exc)

# ==============================================================================
# SIDEBAR
# ==============================================================================
with st.sidebar:
    st.header("⚙️ Información del Modelo")
    st.markdown(f"**Algoritmo activo:** `{type(model).__name__}`")
    st.markdown(f"**Variable objetivo:** `{target_column}`")
    st.markdown("**Clases:** " + ", ".join(f"`{c}`" for c in model.classes_))
    st.markdown(f"**Variables de entrada:** `{len(encoder_columns) - 1}`")
    st.divider()
    st.subheader("🗄️ Fuente de Datos")
    if not df_live.empty:
        st.success(f"Conectado a MongoDB Atlas\n\n`{DB_NAME}.{COLLECTION_NAME}` ({len(df_live):,} órdenes)")
    else:
        st.warning("Modo solo predicción (sin conexión a MongoDB Atlas).")
    st.caption("Taller 2 — Modelos Supervisados | Especialización en Ciencia de Datos")

# ==============================================================================
# ENCABEZADO Y KPIs EJECUTIVOS
# ==============================================================================
st.title("📦 Predictor Inteligente del Estado de Pedidos")
st.caption(
    "Analítica predictiva supervisada conectada a MongoDB Atlas (`ecommerce_taller.ordenes`) "
    "para estimar probabilidad de entrega, devolución o cancelación."
)

if not df_live.empty:
    total_ordenes = len(df_live)
    ticket_prom = df_live["total_orden"].mean()
    entrega_prom = df_live["tiempo_entrega_dias"].mean()
    tasa_entrega = (df_live["estado"] == "Entregada").mean() * 100

    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Total Órdenes Históricas", f"{total_ordenes:,}")
    k2.metric("Ticket Promedio", f"${ticket_prom:,.2f}")
    k3.metric("Entrega Promedio", f"{entrega_prom:.1f} días")
    k4.metric("Tasa de Entrega Exitosa", f"{tasa_entrega:.1f}%")
elif mongo_error:
    st.info(f"No se pudieron cargar métricas en vivo de MongoDB: {mongo_error}")

# ==============================================================================
# PESTAÑAS PRINCIPALES
# ==============================================================================
tab1, tab2, tab3, tab4 = st.tabs([
    "🔮 Predictor Interactivo",
    "📊 Exploración en Vivo (EDA)",
    "🧠 Explicabilidad del Modelo",
    "🔍 Probar con Órdenes Reales",
])

# --- TAB 1: PREDICTOR INTERACTIVO ---
with tab1:
    st.subheader("Simulador de Nueva Orden")
    st.write("Ajusta las características comerciales y logísticas del pedido para calcular el estado más probable.")

    with st.form("form_prediccion"):
        c1, c2, c3 = st.columns(3)
        tiempo_entrega = c1.slider("Tiempo estimado de entrega (días)", min_value=1, max_value=120, value=18)
        total_orden = c2.number_input("Total de la orden ($ USD)", min_value=5.0, max_value=25000.0, value=2500.0, step=50.0)
        cantidad_items = c3.slider("Cantidad de ítems distintos", min_value=1, max_value=15, value=3)

        c4, c5, c6 = st.columns(3)
        canal_venta = c4.selectbox("Canal de venta", options=["Web", "Mobile", "Store"])
        metodo_pago = c5.selectbox(
            "Método de pago",
            options=["Tarjeta", "PSE", "Efectivo", "TC", "tarjeta_credito", "pse"],
        )
        mes_orden = c6.selectbox(
            "Mes de la orden",
            options=list(MESES.keys()),
            format_func=lambda m: f"{m} - {MESES[m]}",
            index=5,
        )

        tiene_resena = st.toggle("¿El pedido cuenta con reseña registrada?", value=True)
        submit = st.form_submit_button("🚀 Predecir Estado de la Orden", use_container_width=True)

    if submit:
        df_input = construir_vector_entrada(
            encoder_columns=encoder_columns,
            target_column=target_column,
            tiempo_entrega=tiempo_entrega,
            total_orden=total_orden,
            mes_orden=mes_orden,
            cantidad_items=cantidad_items,
            tiene_resena=1 if tiene_resena else 0,
            canal_venta=canal_venta,
            metodo_pago=metodo_pago,
        )
        df_scaled = df_input.copy()
        df_scaled[num_cols] = scaler.transform(df_scaled[num_cols])

        pred = model.predict(df_scaled)[0]

        res_col1, res_col2 = st.columns([1, 2])
        with res_col1:
            st.markdown("### Resultado de la Predicción")
            if pred == "Entregada":
                st.success(f"### ✅ {pred}")
                st.write("**Acción sugerida:** Procesar por flujo estándar y enviar notificación de seguimiento al cliente.")
            elif pred == "Devuelta":
                st.warning(f"### ⚠️ {pred}")
                st.write("**Acción sugerida:** Verificar calidad del empaque/referencia y confirmar datos de contacto antes del despacho.")
            else:
                st.error(f"### 🚨 {pred}")
                st.write("**Acción sugerida:** Activar validación preventiva de pago y alerta logística por posible cancelación.")

        with res_col2:
            if hasattr(model, "predict_proba"):
                probs = model.predict_proba(df_scaled)[0]
                df_probs = pd.DataFrame({
                    "Estado": model.classes_,
                    "Probabilidad (%)": np.round(probs * 100, 2),
                }).sort_values("Probabilidad (%)", ascending=True)

                fig_prob = px.bar(
                    df_probs,
                    x="Probabilidad (%)",
                    y="Estado",
                    orientation="h",
                    text="Probabilidad (%)",
                    color="Estado",
                    color_discrete_map=COLORES_ESTADO,
                    title="Probabilidad Estimada por Clase",
                    height=300,
                )
                fig_prob.update_traces(texttemplate="%{text:.1f}%", textposition="outside")
                fig_prob.update_layout(showlegend=False, xaxis_range=[0, 108])
                st.plotly_chart(fig_prob, use_container_width=True)

# --- TAB 2: EXPLORACIÓN EN VIVO ---
with tab2:
    st.subheader("Panorama Histórico en MongoDB Atlas")
    if df_live.empty:
        st.warning("No hay datos disponibles desde MongoDB Atlas en este momento.")
    else:
        g1, g2 = st.columns(2)
        with g1:
            conteo_estado = df_live["estado"].value_counts().reset_index()
            conteo_estado.columns = ["estado", "ordenes"]
            fig_pie = px.pie(
                conteo_estado,
                names="estado",
                values="ordenes",
                hole=0.45,
                color="estado",
                color_discrete_map=COLORES_ESTADO,
                title="Distribución de Órdenes por Estado",
            )
            st.plotly_chart(fig_pie, use_container_width=True)

        with g2:
            resumen_canal = (
                df_live.groupby(["canal_venta", "estado"], as_index=False)
                .agg(ordenes=("_id", "count"), ingreso_total=("total_orden", "sum"))
            )
            fig_canal = px.bar(
                resumen_canal,
                x="canal_venta",
                y="ordenes",
                color="estado",
                barmode="group",
                color_discrete_map=COLORES_ESTADO,
                title="Órdenes por Canal de Venta y Estado",
            )
            st.plotly_chart(fig_canal, use_container_width=True)

        g3, g4 = st.columns(2)
        with g3:
            fig_box = px.box(
                df_live.dropna(subset=["tiempo_entrega_dias"]),
                x="estado",
                y="tiempo_entrega_dias",
                color="estado",
                color_discrete_map=COLORES_ESTADO,
                title="Tiempo de Entrega (días) por Estado",
            )
            st.plotly_chart(fig_box, use_container_width=True)

        with g4:
            fig_hist = px.histogram(
                df_live.dropna(subset=["total_orden"]),
                x="total_orden",
                color="estado",
                nbins=30,
                barmode="overlay",
                opacity=0.65,
                color_discrete_map=COLORES_ESTADO,
                title="Distribución de Montos por Estado ($ USD)",
            )
            st.plotly_chart(fig_hist, use_container_width=True)

# --- TAB 3: EXPLICABILIDAD DEL MODELO ---
with tab3:
    st.subheader("Influencia de Variables en el Modelo Supervisado")
    feature_names = [c for c in encoder_columns if c != target_column]

    if hasattr(model, "coef_"):
        clase_sel = st.selectbox("Selecciona la clase para inspeccionar sus coeficientes:", options=list(model.classes_))
        idx_clase = list(model.classes_).index(clase_sel)
        coefs = model.coef_[idx_clase]
        df_imp = pd.DataFrame({
            "Variable": feature_names,
            "Coeficiente": coefs,
            "Impacto": np.where(coefs >= 0, "Aumenta probabilidad", "Reduce probabilidad"),
        }).sort_values("Coeficiente", ascending=True)

        fig_coef = px.bar(
            df_imp,
            x="Coeficiente",
            y="Variable",
            orientation="h",
            color="Impacto",
            color_discrete_map={"Aumenta probabilidad": "#16a34a", "Reduce probabilidad": "#dc2626"},
            title=f"Coeficientes del Modelo ({type(model).__name__}) para la clase '{clase_sel}'",
            height=460,
        )
        st.plotly_chart(fig_coef, use_container_width=True)
    elif hasattr(model, "feature_importances_"):
        df_imp = pd.DataFrame({
            "Variable": feature_names,
            "Importancia": model.feature_importances_,
        }).sort_values("Importancia", ascending=True)
        fig_imp = px.bar(
            df_imp,
            x="Importancia",
            y="Variable",
            orientation="h",
            title=f"Importancia de Variables ({type(model).__name__})",
            height=460,
        )
        st.plotly_chart(fig_imp, use_container_width=True)

# --- TAB 4: PROBAR CON ÓRDENES REALES ---
with tab4:
    st.subheader("Validación sobre Órdenes Reales de MongoDB Atlas")
    if df_live.empty:
        st.warning("No se pudieron cargar órdenes reales desde MongoDB.")
    else:
        n_muestra = st.slider("Cantidad de órdenes recientes a evaluar:", min_value=10, max_value=200, value=25, step=5)
        df_sample = df_live.head(n_muestra).copy()

        # Preprocesar exactamente igual que en entrenamiento
        df_eval = df_sample.copy()
        df_eval["total_orden"] = df_eval["total_orden"].fillna(df_live["total_orden"].median())
        df_eval["tiempo_entrega_dias"] = df_eval["tiempo_entrega_dias"].fillna(df_live["tiempo_entrega_dias"].median())
        df_eval["mes_orden"] = df_eval["mes_orden"].fillna(df_live["mes_orden"].median())

        X_eval_rows = [
            construir_vector_entrada(
                encoder_columns=encoder_columns,
                target_column=target_column,
                tiempo_entrega=row["tiempo_entrega_dias"],
                total_orden=row["total_orden"],
                mes_orden=int(row["mes_orden"]),
                cantidad_items=int(row["cantidad_items"]),
                tiene_resena=int(row["tiene_resena"]),
                canal_venta=str(row["canal_venta"]),
                metodo_pago=str(row["metodo_pago"]),
            )
            for _, row in df_eval.iterrows()
        ]
        X_eval = pd.concat(X_eval_rows, ignore_index=True)
        X_eval_scaled = X_eval.copy()
        X_eval_scaled[num_cols] = scaler.transform(X_eval_scaled[num_cols])

        preds = model.predict(X_eval_scaled)
        df_res = pd.DataFrame({
            "ID Orden": df_sample["_id"].values,
            "Canal": df_sample["canal_venta"].values,
            "Método Pago": df_sample["metodo_pago"].values,
            "Total ($)": df_sample["total_orden"].round(2).values,
            "Entrega (días)": df_sample["tiempo_entrega_dias"].values,
            "Estado Real": df_sample["estado"].values,
            "Predicción": preds,
        })
        if hasattr(model, "predict_proba"):
            probs_all = model.predict_proba(X_eval_scaled)
            df_res["Confianza (%)"] = (probs_all.max(axis=1) * 100).round(1)
        df_res["Acierto"] = np.where(df_res["Estado Real"] == df_res["Predicción"], "✅ Sí", "❌ No")

        acc_muestra = (df_res["Estado Real"] == df_res["Predicción"]).mean() * 100
        st.metric("Exactitud en la muestra evaluada", f"{acc_muestra:.1f}%")
        st.dataframe(df_res, use_container_width=True)
