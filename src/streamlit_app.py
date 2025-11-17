import streamlit as st
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import requests
import json
import base64
import hmac
import hashlib
import urllib.parse
from datetime import datetime, timedelta
import sqlite3
import os
from typing import Optional, Dict, List
import httpx
import folium
from streamlit_folium import st_folium
import polyline

# Конфигурация страницы
st.set_page_config(
    page_title="Тренировочный дневник",
    page_icon="🏃",
    layout="wide",
    initial_sidebar_state="expanded"
)

# Стили CSS
st.markdown("""
<style>
    .main-header {
        font-size: 2.5rem;
        color: #1f77b4;
        text-align: center;
        margin-bottom: 2rem;
    }
    .stat-card {
        background: white;
        padding: 1.5rem;
        border-radius: 10px;
        box-shadow: 0 2px 4px rgba(0,0,0,0.1);
        text-align: center;
        border-left: 4px solid #1f77b4;
    }
    .stat-value {
        font-size: 2rem;
        font-weight: bold;
        color: #1f77b4;
    }
    .stat-label {
        color: #666;
        margin-top: 0.5rem;
    }
    .training-card {
        background: white;
        padding: 1rem;
        margin: 0.5rem 0;
        border-radius: 8px;
        box-shadow: 0 1px 3px rgba(0,0,0,0.1);
        border-left: 4px solid #1f77b4;
    }
    .polar-connected {
        background: #28a745;
        color: white;
        padding: 0.5rem 1rem;
        border-radius: 5px;
        display: inline-block;
    }
    .polar-disconnected {
        background: #dc3545;
        color: white;
        padding: 0.5rem 1rem;
        border-radius: 5px;
        display: inline-block;
    }
</style>
""", unsafe_allow_html=True)

# Инициализация базы данных
def init_db():
    conn = sqlite3.connect('training_diary.db')
    c = conn.cursor()
    
    # Таблица пользователей
    c.execute('''
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            telegram_id TEXT UNIQUE,
            username TEXT,
            full_name TEXT,
            role TEXT DEFAULT 'athlete',
            polar_access_token TEXT,
            polar_refresh_token TEXT,
            polar_user_id TEXT,
            polar_expires_at DATETIME,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    
    # Таблица тренировок
    c.execute('''
        CREATE TABLE IF NOT EXISTS training_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            start_time DATETIME NOT NULL,
            duration_seconds INTEGER,
            sport_type TEXT,
            distance_meters REAL,
            avg_heart_rate INTEGER,
            max_heart_rate INTEGER,
            calories INTEGER,
            notes TEXT,
            source TEXT DEFAULT 'manual',
            polar_training_id TEXT,
            gps_data TEXT,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users (id)
        )
    ''')
    
    # Таблица планов тренировок
    c.execute('''
        CREATE TABLE IF NOT EXISTS training_plans (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            coach_id INTEGER,
            user_id INTEGER,
            title TEXT,
            description TEXT,
            week_start DATETIME,
            week_end DATETIME,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (coach_id) REFERENCES users (id),
            FOREIGN KEY (user_id) REFERENCES users (id)
        )
    ''')
    
    conn.commit()
    conn.close()

# Модели данных
class PolarAPI:
    def __init__(self):
        self.client_id = st.secrets.get("POLAR_CLIENT_ID", "")
        self.client_secret = st.secrets.get("POLAR_CLIENT_SECRET", "")
        self.redirect_uri = st.secrets.get("POLAR_REDIRECT_URI", "http://localhost:8501")
    
    def get_auth_url(self):
        base_url = "https://flow.polar.com/oauth2/authorization"
        params = {
            'response_type': 'code',
            'client_id': self.client_id,
            'redirect_uri': self.redirect_uri,
            'scope': 'accesslink.read_all'
        }
        return f"{base_url}?{urllib.parse.urlencode(params)}"
    
    async def exchange_code_for_token(self, code: str):
        async with httpx.AsyncClient() as client:
            auth_header = base64.b64encode(f"{self.client_id}:{self.client_secret}".encode()).decode()
            response = await client.post(
                "https://polarremote.com/v2/oauth2/token",
                data={
                    'grant_type': 'authorization_code',
                    'code': code,
                    'redirect_uri': self.redirect_uri
                },
                headers={
                    'Authorization': f'Basic {auth_header}',
                    'Content-Type': 'application/x-www-form-urlencoded'
                }
            )
            return response.json() if response.status_code == 200 else None
    
    async def get_user_id(self, access_token: str):
        async with httpx.AsyncClient() as client:
            response = await client.get(
                "https://www.polaraccesslink.com/v3/users",
                headers={'Authorization': f'Bearer {access_token}'}
            )
            if response.status_code == 200:
                data = response.json()
                return data[0]['member-id'] if data else None
            return None
    
    async def get_exercises(self, access_token: str, user_id: str, after: str = None):
        async with httpx.AsyncClient() as client:
            url = f"https://www.polaraccesslink.com/v3/users/{user_id}/exercises"
            if after:
                url += f"?after={after}"
            
            response = await client.get(
                url,
                headers={'Authorization': f'Bearer {access_token}'}
            )
            return response.json() if response.status_code == 200 else []
    
    async def get_exercise_transaction(self, access_token: str, user_id: str, transaction_id: str):
        async with httpx.AsyncClient() as client:
            response = await client.get(
                f"https://www.polaraccesslink.com/v3/users/{user_id}/exercise-transactions/{transaction_id}",
                headers={'Authorization': f'Bearer {access_token}'}
            )
            return response.json() if response.status_code == 200 else None
    
    async def get_gps_data(self, access_token: str, user_id: str, transaction_id: str):
        async with httpx.AsyncClient() as client:
            response = await client.get(
                f"https://www.polaraccesslink.com/v3/users/{user_id}/exercise-transactions/{transaction_id}/gps",
                headers={'Authorization': f'Bearer {access_token}'}
            )
            return response.json() if response.status_code == 200 else None
    
    async def commit_exercise_transaction(self, access_token: str, user_id: str, transaction_id: str):
        async with httpx.AsyncClient() as client:
            response = await client.put(
                f"https://www.polaraccesslink.com/v3/users/{user_id}/exercise-transactions/{transaction_id}",
                headers={'Authorization': f'Bearer {access_token}'}
            )
            return response.status_code == 204

# Функции работы с базой данных
def get_db_connection():
    return sqlite3.connect('training_diary.db', check_same_thread=False)

def get_user_stats(user_id):
    conn = get_db_connection()
    
    # Общая статистика
    total_stats = conn.execute('''
        SELECT 
            COUNT(*) as total_trainings,
            COALESCE(SUM(duration_seconds), 0) as total_duration,
            COALESCE(SUM(distance_meters), 0) as total_distance
        FROM training_sessions 
        WHERE user_id = ?
    ''', (user_id,)).fetchone()
    
    # Статистика по неделям
    weekly_stats = conn.execute('''
        SELECT 
            strftime('%Y-%W', start_time) as week,
            COUNT(*) as trainings,
            COALESCE(SUM(duration_seconds), 0) as duration,
            COALESCE(SUM(distance_meters), 0) as distance
        FROM training_sessions 
        WHERE user_id = ?
        GROUP BY week
        ORDER BY week DESC
        LIMIT 8
    ''', (user_id,)).fetchall()
    
    # Распределение по видам спорта
    sport_distribution = conn.execute('''
        SELECT sport_type, COUNT(*) as count
        FROM training_sessions 
        WHERE user_id = ?
        GROUP BY sport_type
    ''', (user_id,)).fetchall()
    
    conn.close()
    
    return {
        "total_trainings": total_stats[0],
        "total_duration_hours": round(total_stats[1] / 3600, 1),
        "total_distance_km": round(total_stats[2] / 1000, 1),
        "weekly_stats": weekly_stats,
        "sport_distribution": sport_distribution
    }

def get_user_trainings(user_id):
    conn = get_db_connection()
    trainings = conn.execute('''
        SELECT * FROM training_sessions 
        WHERE user_id = ? 
        ORDER BY start_time DESC
    ''', (user_id,)).fetchall()
    conn.close()
    return trainings

def save_training(user_id, training_data):
    conn = get_db_connection()
    cursor = conn.cursor()
    
    cursor.execute('''
        INSERT INTO training_sessions 
        (user_id, start_time, duration_seconds, sport_type, distance_meters, avg_heart_rate, notes, source)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    ''', (
        user_id,
        training_data['start_time'],
        training_data['duration_minutes'] * 60,
        training_data['sport_type'],
        training_data['distance_km'] * 1000,
        training_data['avg_heart_rate'],
        training_data['notes'],
        'manual'
    ))
    
    conn.commit()
    conn.close()

def get_polar_status(user_id):
    conn = get_db_connection()
    user = conn.execute('''
        SELECT polar_access_token, polar_user_id, polar_expires_at 
        FROM users WHERE id = ?
    ''', (user_id,)).fetchone()
    conn.close()
    
    if user and user[0]:
        return {
            "connected": True,
            "user_id": user[1],
            "expires_at": user[2]
        }
    return {"connected": False}

# Функции для визуализации
def create_weekly_chart(weekly_stats):
    if not weekly_stats:
        return None
    
    weeks = [f"Неделя {i+1}" for i in range(len(weekly_stats))]
    trainings = [row[1] for row in weekly_stats]
    
    fig = go.Figure(data=[
        go.Bar(x=weeks, y=trainings, marker_color='#1f77b4')
    ])
    fig.update_layout(
        title="Тренировки по неделям",
        xaxis_title="Недели",
        yaxis_title="Количество тренировок",
        height=300
    )
    return fig

def create_sport_chart(sport_distribution):
    if not sport_distribution:
        return None
    
    sports = [row[0] for row in sport_distribution]
    counts = [row[1] for row in sport_distribution]
    
    fig = go.Figure(data=[
        go.Pie(labels=sports, values=counts)
    ])
    fig.update_layout(
        title="Распределение по видам спорта",
        height=300
    )
    return fig

def create_training_map(gps_data):
    """Создает карту с треком тренировки"""
    if not gps_data:
        return None
    
    try:
        # Парсим GPS данные из Polar
        if 'points' in gps_data:
            points = gps_data['points']
            if points:
                lats = [point['latitude'] for point in points]
                lons = [point['longitude'] for point in points]
                
                # Создаем карту
                center_lat = sum(lats) / len(lats)
                center_lon = sum(lons) / len(lons)
                
                m = folium.Map(location=[center_lat, center_lon], zoom_start=13)
                
                # Добавляем трек
                folium.PolyLine(
                    list(zip(lats, lons)),
                    color='red',
                    weight=5,
                    opacity=0.7
                ).add_to(m)
                
                # Добавляем маркеры начала и конца
                folium.Marker(
                    [lats[0], lons[0]],
                    popup='Начало',
                    icon=folium.Icon(color='green')
                ).add_to(m)
                
                folium.Marker(
                    [lats[-1], lons[-1]],
                    popup='Конец',
                    icon=folium.Icon(color='red')
                ).add_to(m)
                
                return m
    except Exception as e:
        st.error(f"Ошибка при создании карты: {e}")
    
    return None

# Основное приложение
def main():
    init_db()
    
    # Инициализация сессии
    if 'user' not in st.session_state:
        st.session_state.user = None
    if 'current_view' not in st.session_state:
        st.session_state.current_view = 'dashboard'
    if 'polar_api' not in st.session_state:
        st.session_state.polar_api = PolarAPI()
    
    # Заголовок приложения
    st.markdown('<h1 class="main-header">🏃 Тренировочный дневник</h1>', unsafe_allow_html=True)
    
    # Если пользователь не авторизован
    if not st.session_state.user:
        show_login_screen()
    else:
        show_main_app()

def show_login_screen():
    st.markdown("""
    <div style='text-align: center; padding: 2rem;'>
        <h2>Добро пожаловать в тренировочный дневник!</h2>
        <p style='color: #666; margin: 1rem 0;'>Войдите чтобы начать отслеживать свои тренировки</p>
    </div>
    """, unsafe_allow_html=True)
    
    col1, col2, col3 = st.columns([1, 2, 1])
    
    with col2:
        with st.container():
            st.markdown("### 🔐 Авторизация")
            
            # Упрощенная авторизация для демо
            full_name = st.text_input("Ваше имя")
            role = st.selectbox("Роль", ["Спортсмен", "Тренер"])
            
            if st.button("Войти", type="primary", use_container_width=True):
                if full_name:
                    st.session_state.user = {
                        'id': 1,
                        'full_name': full_name,
                        'role': 'athlete' if role == "Спортсмен" else 'coach'
                    }
                    st.rerun()
            
            st.markdown("---")
            st.markdown("""
            ### 📱 Возможности:
            - 📊 **Дашборд с аналитикой** тренировок
            - 📝 **Удобное добавление** тренировок
            - 🔗 **Синхронизация с Polar Flow**
            - 🗺️ **Просмотр треков** на картах
            - 📈 **Визуализация прогресса**
            - 📅 **Планы тренировок**
            """)

def show_main_app():
    user = st.session_state.user
    
    # Информация о пользователе
    col1, col2, col3 = st.columns([2, 1, 1])
    
    with col1:
        st.subheader(f"Привет, {user['full_name']}!")
    
    with col2:
        polar_status = get_polar_status(user['id'])
        if polar_status['connected']:
            st.markdown('<div class="polar-connected">🔗 Polar подключен</div>', unsafe_allow_html=True)
        else:
            st.markdown('<div class="polar-disconnected">❌ Polar не подключен</div>', unsafe_allow_html=True)
    
    with col3:
        role_display = "👨‍💻 Тренер" if user['role'] == 'coach' else "🏃 Спортсмен"
        st.markdown(f"**{role_display}**")
    
    # Навигация
    st.markdown("---")
    
    nav_cols = st.columns(5)
    views = ['dashboard', 'trainings', 'maps', 'polar', 'plans']
    view_labels = ['📊 Дашборд', '📝 Тренировки', '🗺️ Карты', '🔗 Polar', '📅 Планы']
    
    for i, (view, label) in enumerate(zip(views, view_labels)):
        with nav_cols[i]:
            if st.button(label, use_container_width=True, type="primary" if st.session_state.current_view == view else "secondary"):
                st.session_state.current_view = view
    
    # Отображение текущего раздела
    st.markdown("---")
    
    if st.session_state.current_view == 'dashboard':
        show_dashboard()
    elif st.session_state.current_view == 'trainings':
        show_trainings()
    elif st.session_state.current_view == 'maps':
        show_maps()
    elif st.session_state.current_view == 'polar':
        show_polar_integration()
    elif st.session_state.current_view == 'plans':
        show_plans()

def show_dashboard():
    user_id = st.session_state.user['id']
    stats = get_user_stats(user_id)
    
    # Статистические карточки
    col1, col2, col3, col4 = st.columns(4)
    
    with col1:
        st.markdown(f'''
        <div class="stat-card">
            <div class="stat-value">{stats['total_trainings']}</div>
            <div class="stat-label">Всего тренировок</div>
        </div>
        ''', unsafe_allow_html=True)
    
    with col2:
        st.markdown(f'''
        <div class="stat-card">
            <div class="stat-value">{stats['total_duration_hours']}</div>
            <div class="stat-label">Часов тренировок</div>
        </div>
        ''', unsafe_allow_html=True)
    
    with col3:
        st.markdown(f'''
        <div class="stat-card">
            <div class="stat-value">{stats['total_distance_km']}</div>
            <div class="stat-label">Километров</div>
        </div>
        ''', unsafe_allow_html=True)
    
    with col4:
        current_week = stats['weekly_stats'][0][1] if stats['weekly_stats'] else 0
        st.markdown(f'''
        <div class="stat-card">
            <div class="stat-value">{current_week}</div>
            <div class="stat-label">На этой неделе</div>
        </div>
        ''', unsafe_allow_html=True)
    
    # Графики
    col1, col2 = st.columns(2)
    
    with col1:
        weekly_chart = create_weekly_chart(stats['weekly_stats'])
        if weekly_chart:
            st.plotly_chart(weekly_chart, use_container_width=True)
        else:
            st.info("Нет данных для графика тренировок по неделям")
    
    with col2:
        sport_chart = create_sport_chart(stats['sport_distribution'])
        if sport_chart:
            st.plotly_chart(sport_chart, use_container_width=True)
        else:
            st.info("Нет данных для графика распределения по видам спорта")

def show_trainings():
    user_id = st.session_state.user['id']
    
    st.header("📝 Мои тренировки")
    
    # Форма добавления тренировки
    with st.expander("➕ Добавить тренировку", expanded=False):
        with st.form("training_form"):
            col1, col2 = st.columns(2)
            
            with col1:
                sport_type = st.selectbox(
                    "Вид спорта",
                    ["running", "cycling", "swimming", "strength", "yoga", "walking"]
                )
                start_time = st.datetime_input("Дата и время", datetime.now())
                duration_minutes = st.number_input("Длительность (минуты)", min_value=1, value=30)
            
            with col2:
                distance_km = st.number_input("Дистанция (км)", min_value=0.0, value=0.0, step=0.1)
                avg_heart_rate = st.number_input("Средний пульс", min_value=0, value=0)
                notes = st.text_area("Заметки")
            
            if st.form_submit_button("💾 Сохранить тренировку", type="primary"):
                training_data = {
                    'sport_type': sport_type,
                    'start_time': start_time,
                    'duration_minutes': duration_minutes,
                    'distance_km': distance_km,
                    'avg_heart_rate': avg_heart_rate if avg_heart_rate > 0 else None,
                    'notes': notes
                }
                save_training(user_id, training_data)
                st.success("✅ Тренировка добавлена!")
                st.rerun()
    
    # Список тренировок
    st.subheader("История тренировок")
    trainings = get_user_trainings(user_id)
    
    if trainings:
        for training in trainings:
            with st.container():
                col1, col2, col3 = st.columns([2, 2, 1])
                
                with col1:
                    start_time = datetime.strptime(training[2], '%Y-%m-%d %H:%M:%S') if isinstance(training[2], str) else training[2]
                    st.write(f"**{start_time.strftime('%d.%m.%Y %H:%M')}**")
                    sport_label = get_sport_label(training[4])
                    st.write(f"**{sport_label}**")
                    if training[9]:  # notes
                        st.write(f"*{training[9]}*")
                
                with col2:
                    duration_min = training[3] // 60 if training[3] else 0
                    st.write(f"⏱️ **{duration_min}** мин")
                    if training[5]:  # distance
                        st.write(f"📏 **{training[5]/1000:.1f}** км")
                    if training[6]:  # heart rate
                        st.write(f"❤️ **{training[6]}** уд/мин")
                
                with col3:
                    if training[11]:  # gps_data
                        if st.button("🗺️", key=f"map_{training[0]}"):
                            st.session_state.current_view = 'maps'
                            st.session_state.selected_training = training[0]
                            st.rerun()
                
                st.markdown("---")
    else:
        st.info("Пока нет тренировок. Добавьте первую!")

def show_maps():
    st.header("🗺️ Карты тренировок")
    
    user_id = st.session_state.user['id']
    trainings = get_user_trainings(user_id)
    
    # Фильтр тренировок с GPS данными
    gps_trainings = [t for t in trainings if t[11]]  # gps_data column
    
    if not gps_trainings:
        st.info("Нет тренировок с GPS данными. Синхронизируйте с Polar Flow чтобы увидеть треки на картах.")
        return
    
    # Выбор тренировки для отображения
    training_options = {}
    for training in gps_trainings:
        start_time = datetime.strptime(training[2], '%Y-%m-%d %H:%M:%S') if isinstance(training[2], str) else training[2]
        label = f"{start_time.strftime('%d.%m.%Y %H:%M')} - {get_sport_label(training[4])}"
        training_options[label] = training[0]
    
    selected_label = st.selectbox("Выберите тренировку", list(training_options.keys()))
    selected_training_id = training_options[selected_label]
    
    # Получаем данные выбранной тренировки
    selected_training = next(t for t in gps_trainings if t[0] == selected_training_id)
    
    # Парсим GPS данные
    try:
        gps_data = json.loads(selected_training[11])
        training_map = create_training_map(gps_data)
        
        if training_map:
            st_folium(training_map, width=800, height=500)
            
            # Дополнительная информация о тренировке
            col1, col2, col3 = st.columns(3)
            with col1:
                st.metric("Дистанция", f"{selected_training[5]/1000:.1f} км" if selected_training[5] else "N/A")
            with col2:
                duration_min = selected_training[3] // 60 if selected_training[3] else 0
                st.metric("Длительность", f"{duration_min} мин")
            with col3:
                st.metric("Средний пульс", f"{selected_training[6]} уд/мин" if selected_training[6] else "N/A")
        else:
            st.warning("Не удалось создать карту для выбранной тренировки")
    
    except Exception as e:
        st.error(f"Ошибка при отображении карты: {e}")

def show_polar_integration():
    st.header("🔗 Интеграция с Polar Flow")
    
    user_id = st.session_state.user['id']
    polar_status = get_polar_status(user_id)
    
    if not polar_status['connected']:
        st.info("""
        ### 📋 Инструкция по подключению Polar Flow:
        
        1. **Создайте приложение** на [Polar Admin](https://admin.polar.com/)
        2. **Получите Client ID и Client Secret**
        3. **Введите данные ниже**
        4. **Авторизуйтесь** через Polar Flow
        5. **Синхронизируйте** свои тренировки
        """)
        
        with st.form("polar_auth"):
            st.subheader("🔐 Настройка подключения")
            
            client_id = st.text_input("Client ID", placeholder="Введите ваш Client ID")
            client_secret = st.text_input("Client Secret", type="password", placeholder="Введите ваш Client Secret")
            
            if st.form_submit_button("🔗 Подключить Polar Flow", type="primary"):
                if client_id and client_secret:
                    # В реальном приложении здесь будет сохранение в БД
                    # и перенаправление на авторизацию
                    st.success("Настройки сохранены! Для полной интеграции необходимо настроить callback URL.")
                else:
                    st.error("Заполните все поля")
        
        # Демо-режим для тестирования
        st.markdown("---")
        st.subheader("🔄 Демо-синхронизация")
        
        if st.button("Синхронизировать демо-данные", type="secondary"):
            # Добавляем демо-тренировки с GPS данными
            add_demo_trainings(user_id)
            st.success("Демо-данные синхронизированы! Перейдите в раздел 'Карты' чтобы увидеть треки.")
            st.rerun()
    
    else:
        st.success("✅ Polar Flow подключен!")
        
        col1, col2 = st.columns(2)
        
        with col1:
            st.metric("Polar User ID", polar_status['user_id'])
            if polar_status['expires_at']:
                expires = datetime.strptime(polar_status['expires_at'], '%Y-%m-%d %H:%M:%S')
                st.metric("Токен истекает", expires.strftime('%d.%m.%Y'))
        
        with col2:
            if st.button("🔄 Синхронизировать сейчас", type="primary"):
                with st.spinner("Синхронизация с Polar Flow..."):
                    # Здесь будет вызов реальной синхронизации
                    st.info("В реальном приложении здесь будет синхронизация с Polar API")
        
        st.markdown("---")
        st.subheader("📊 Статус подключения")
        
        # Информация о последних синхронизированных тренировках
        conn = get_db_connection()
        polar_trainings = conn.execute('''
            SELECT COUNT(*) FROM training_sessions 
            WHERE user_id = ? AND source = 'polar'
        ''', (user_id,)).fetchone()[0]
        conn.close()
        
        st.metric("Синхронизировано тренировок", polar_trainings)

def show_plans():
    st.header("📅 Планы тренировок")
    
    if st.session_state.user['role'] == 'coach':
        st.subheader("👨‍💻 Панель тренера")
        
        with st.form("plan_form"):
            st.write("Создать новый план тренировок")
            
            title = st.text_input("Название плана")
            description = st.text_area("Описание")
            col1, col2 = st.columns(2)
            with col1:
                week_start = st.date_input("Неделя с")
            with col2:
                week_end = st.date_input("По")
            
            if st.form_submit_button("Создать план"):
                if title and week_start and week_end:
                    st.success("План тренировок создан!")
                else:
                    st.error("Заполните все обязательные поля")
    
    st.subheader("Мои планы тренировок")
    st.info("Здесь будут отображаться ваши планы тренировок")

# Вспомогательные функции
def get_sport_label(sport_type):
    labels = {
        'running': '🏃 Бег',
        'cycling': '🚴 Велосипед', 
        'swimming': '🏊 Плавание',
        'strength': '💪 Силовая',
        'yoga': '🧘 Йога',
        'walking': '🚶 Ходьба'
    }
    return labels.get(sport_type, sport_type)

def add_demo_trainings(user_id):
    """Добавляет демо-тренировки с GPS данными"""
    conn = get_db_connection()
    cursor = conn.cursor()
    
    # Демо GPS данные (Москва, парк Горького)
    demo_gps_data = {
        "points": [
            {"latitude": 55.7280, "longitude": 37.6020},
            {"latitude": 55.7290, "longitude": 37.6030},
            {"latitude": 55.7300, "longitude": 37.6040},
            {"latitude": 55.7310, "longitude": 37.6050},
            {"latitude": 55.7320, "longitude": 37.6060},
            {"latitude": 55.7330, "longitude": 37.6050},
            {"latitude": 55.7340, "longitude": 37.6040},
            {"latitude": 55.7350, "longitude": 37.6030},
            {"latitude": 55.7360, "longitude": 37.6020},
        ]
    }
    
    # Добавляем несколько демо-тренировок
    demo_trainings = [
        {
            'start_time': datetime.now() - timedelta(days=1),
            'duration_seconds': 2700,
            'sport_type': 'running',
            'distance_meters': 7500,
            'avg_heart_rate': 155,
            'notes': 'Утренняя пробежка',
            'source': 'polar',
            'gps_data': json.dumps(demo_gps_data)
        },
        {
            'start_time': datetime.now() - timedelta(days=3),
            'duration_seconds': 3600,
            'sport_type': 'cycling',
            'distance_meters': 15000,
            'avg_heart_rate': 140,
            'notes': 'Велосипедная тренировка',
            'source': 'polar',
            'gps_data': json.dumps(demo_gps_data)
        }
    ]
    
    for training in demo_trainings:
        cursor.execute('''
            INSERT INTO training_sessions 
            (user_id, start_time, duration_seconds, sport_type, distance_meters, avg_heart_rate, notes, source, gps_data)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (
            user_id,
            training['start_time'],
            training['duration_seconds'],
            training['sport_type'],
            training['distance_meters'],
            training['avg_heart_rate'],
            training['notes'],
            training['source'],
            training['gps_data']
        ))
    
    conn.commit()
    conn.close()

if __name__ == "__main__":
    main()