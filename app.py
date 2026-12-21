import os

import pandas as pd
import psycopg
import streamlit as st
from sqlglot.errors import SqlglotError

from fastimate import CONFIG
from fastimate.service import approximate_query

st.set_page_config(page_title="Fastimate", layout="centered")
state = st.session_state


def disconnect():
    conn = state.pop("connection", None)
    if conn:
        conn.close()
    state.pop("result", None)


def connection_page():
    st.title("Подключение")
    if state.get("connection"):
        st.success(f"Подключено к {state.connection.info.dbname}")
        left, right = st.columns(2)
        if left.button("К запросам"):
            st.switch_page(queries)
        right.button("Отключиться", on_click=disconnect)
    with st.form("connect", clear_on_submit=True):
        left, right = st.columns([3, 1])
        host = left.text_input(
            "Хост", os.getenv("PGHOST", CONFIG["connection"]["host"])
        )
        port = right.number_input(
            "Порт", 1, 65535, int(os.getenv("PGPORT", CONFIG["connection"]["port"]))
        )
        db = st.text_input("База данных", os.getenv("PGDATABASE", ""))
        user = st.text_input("Пользователь", os.getenv("PGUSER", ""))
        password = st.text_input("Пароль", type="password")
        submitted = st.form_submit_button("Подключиться", type="primary")
    if submitted:
        try:
            if not db or not user:
                raise ValueError("Введите базу данных и пользователя")
            conn = psycopg.connect(
                host=host,
                port=port,
                dbname=db,
                user=user,
                password=password or None,
                autocommit=True,
                connect_timeout=5,
            )
        except psycopg.Error:
            st.error("Не удалось подключиться. Проверьте адрес, базу и учётные данные.")
        except ValueError as err:
            st.error(str(err))
        else:
            disconnect()
            state.connection = conn
            state.open_queries = True
            st.rerun()


def query_page():
    conn = state.connection
    st.caption(f"{conn.info.dbname} · Подключено")
    with st.form("query"):
        statement = st.text_area("SQL", height=165, key="statement")
        a, b, c = st.columns(3)
        methods = ["srs", "stratified"]
        intervals = ["clt", "bootstrap"]
        method = a.selectbox(
            "Выборка",
            methods,
            index=methods.index(CONFIG["method"]),
            format_func={"srs": "Случайная", "stratified": "Стратифицированная"}.get,
        )
        fraction = b.selectbox(
            "Доля",
            CONFIG["fractions"],
            index=CONFIG["fractions"].index(CONFIG["fraction"]),
            format_func=lambda x: f"{100 * x:g}%",
        )
        ci = c.selectbox(
            "Интервал",
            intervals,
            index=intervals.index(CONFIG["ci_method"]),
            format_func={"clt": "ЦПТ", "bootstrap": "Bootstrap"}.get,
        )
        submitted = st.form_submit_button("Выполнить приближённо", type="primary")
    if submitted:
        state.pop("result", None)
        try:
            state.result = approximate_query(conn, statement, method, fraction, ci)
        except ValueError as error:
            st.error(str(error))
        except SqlglotError:
            st.error("Проверьте синтаксис SQL.")
        except psycopg.Error:
            st.error(
                "Ошибка PostgreSQL. Проверьте соединение, доступ к таблице и подготовку снимка."
            )
    result = state.get("result")
    if result:
        rows = pd.DataFrame(result["rows"])
        if not rows.empty:
            labels = {
                "aggregate": "Агрегат",
                "estimate": "Оценка",
                "ci_lower": "Нижняя граница 95%",
                "ci_upper": "Верхняя граница 95%",
            }
            if result["warning"] or rows["group"].notna().any():
                labels = {"group": "Группа", **labels}
            st.dataframe(rows[list(labels)].rename(columns=labels), hide_index=True)
            if (rows.status == "red").any():
                st.warning("Для части оценок мало совпадений или интервал недоступен.")
            elif (rows.status == "yellow").any():
                st.warning("У части оценок мало наблюдений или широкий интервал.")
        else:
            st.info("В выборке отсутствуют совпадения.")
        if result["warning"]:
            st.warning(result["warning"])
        st.caption(
            f"{result['total_ms']:.1f} мс · Выбрано {result['n']:,} из {result['N']:,} строк"
        )


connect = st.Page(connection_page, title="Подключение", default=True)
queries = st.Page(query_page, title="Запросы", url_path="queries")
page = st.navigation(
    [connect, queries] if state.get("connection") else [connect], position="top"
)
if state.pop("open_queries", False):
    st.switch_page(queries)
page.run()
