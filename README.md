# Fastimate

Локальный сервис оценки COUNT, SUM и AVG на статическом снимке PostgreSQL. Для запуска нужны Python 3.11+ и доступ к подготовленной базе.

```sh
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
streamlit run app.py
```

На стенде укажите localhost, порт 5432, базу fastimate_research и пользователя fastimate_reader. Поля можно заполнить переменными PGHOST, PGPORT, PGDATABASE, PGUSER. Пароль вводится на странице подключения при необходимости.

### Подготовка своей таблицы

Владелец создаёт отдельную статическую копию исходной таблицы в PostgreSQL. Задайте подключение владельца через переменные libpq и выполните, подставив имя этой копии и категориальный столбец:

```sh
python prepare.py public.sales_snapshot category
```

Утилита блокирует запись, добавляет dense_id, stratum_id, local_rank, проверяет непрерывность нумерации, создаёт два уникальных индекса и записывает размеры страт. Триггер защищает снимок от изменения строк. Для новой версии данных подготовьте новую копию. Выдайте отдельной роли приложения USAGE на схемы таблицы и fastimate_meta, SELECT на таблицу и fastimate_meta.snapshots. Используйте роль только для чтения.

### Запрос

```sql
SELECT category, COUNT(*) AS num, SUM(amount) AS total, AVG(amount) AS mean
FROM public.synthetic_normal WHERE filter_u < 0.1
GROUP BY category ORDER BY total DESC;
```

Допускается один SELECT к одной подготовленной таблице, сравнения, AND/OR, IN, BETWEEN, IS NULL, один ключ группировки и сортировка по выходному имени. Поддерживаются COUNT(*) и COUNT(столбец), SUM/AVG по числовой колонке. Общие настройки находятся в fastimate/config.toml. Внешние программы вызывают fastimate.service.approximate_query с открытым соединением вне текущей транзакции. На каждый вызов создаётся read-only транзакция.

Зелёный статус означает достаточное по эвристике число совпадений и узкий интервал. При редких событиях или тяжёлом хвосте фактическое покрытие может быть низким. Если в выборке отсутствуют значения для суммы или среднего, ячейка оценки остаётся пустой.


## Запуск через Docker

### Требования

- Docker.
- Docker Compose.
- Доступная PostgreSQL с подготовленной таблицей.

### Сборка и запуск

```bash
docker compose up --build -d
```

Приложение доступно по адресу `http://localhost:8501`.

Для подключения к PostgreSQL, расположенной на хосте macOS или Windows с Docker Desktop, используйте `host.docker.internal` вместо `localhost`.

### Остановка приложения

```bash
docker compose down
```

### Просмотр логов

```bash
docker compose logs -f
```

Fastimate использует внешнюю PostgreSQL. База данных и её содержимое не включаются в Docker-образ.

Python-зависимости устанавливаются через uv с использованием зафиксированных версий из `uv.lock`.


