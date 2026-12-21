import argparse

import psycopg
from fastimate.db import prepare

if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Подготовка статической копии таблицы (подключение через PG*)"
    )
    parser.add_argument("relation")
    parser.add_argument("stratum")
    args = parser.parse_args()
    with psycopg.connect() as connection:
        print(prepare(connection, args.relation, args.stratum))
