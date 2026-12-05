import streamlit as st
import joblib
import pandas as pd

# Cargar modelo y pre-procesamiento
artifact = joblib.load('modelo_taller.joblib')
model = artifact['model']
scaler = artifact['scaler']
encoder_columns = artifact['encoder_columns']
target_column = artifact['target_column']

st.set_page_config(page_title='Predicción Estado de Órdenes', page_icon='📦')
st.title('📦 Predictor Inteligente del Estado de Pedidos (E-Commerce)')
st.write('Ingresa las características de la orden para predecir su estado y consultar las probabilidades por clase:')

input_data = {}
for col in encoder_columns:
    if col == target_column:
        continue
    val = st.number_input(f'Valor para {col}', value=0.0)
    input_data[col] = val

if st.button('Predecir Estado'):
    try:
        df_input = pd.DataFrame([input_data])
        num_cols = list(scaler.feature_names_in_)
        df_input[num_cols] = scaler.transform(df_input[num_cols])
        pred = model.predict(df_input)
        st.success(f'Predicción del estado: **{pred[0]}**')
        if hasattr(model, 'predict_proba'):
            probs = model.predict_proba(df_input)[0]
            df_probs = pd.DataFrame({
                'Estado': model.classes_,
                'Probabilidad (%)': (probs * 100).round(2)
            }).sort_values('Probabilidad (%)', ascending=False)
            st.subheader('Probabilidades por Clase')
            st.dataframe(df_probs, use_container_width=True)
            st.bar_chart(df_probs.set_index('Estado'))
    except Exception as e:
        st.error(f'Error al predecir: {e}')
