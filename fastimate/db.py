"""Prepare and describe one static PostgreSQL table."""

import json
import uuid

from psycopg import sql

TECH = {"dense_id", "stratum_id", "local_rank"}


def describe(conn, relation):
    row = conn.execute(
        """
        SELECT c.oid, n.nspname, c.relname FROM pg_class c
        JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE c.oid=to_regclass(%s) AND c.relkind='r'
    """,
        (relation,),
    ).fetchone()
    if not row:
        raise ValueError("Таблица не найдена")
    oid, schema, name = row
    columns = dict(
        conn.execute(
            """
        SELECT attname, atttypid::regtype::text FROM pg_attribute
        WHERE attrelid=%s AND attnum>0 AND NOT attisdropped
    """,
            (oid,),
        ).fetchall()
    )
    return oid, sql.Identifier(schema, name), columns


def prepare(conn, relation, column):
    with conn.transaction():
        oid, table, columns = describe(conn, relation)
        conn.execute(sql.SQL("LOCK TABLE {} IN ACCESS EXCLUSIVE MODE").format(table))
        if column not in columns or column in TECH or TECH.intersection(columns):
            raise ValueError(
                "Нужна исходная таблица без служебных колонок и существующий ключ страт"
            )
        conn.execute("CREATE SCHEMA IF NOT EXISTS fastimate_meta")
        conn.execute("""CREATE TABLE IF NOT EXISTS fastimate_meta.snapshots
            (relation regclass PRIMARY KEY, snapshot uuid NOT NULL, stratum text NOT NULL,
             sizes jsonb NOT NULL, n bigint NOT NULL)""")
        conn.execute(
            sql.SQL("""ALTER TABLE {} ADD dense_id bigint,
            ADD stratum_id bigint, ADD local_rank bigint""").format(table)
        )
        conn.execute(
            sql.SQL("""WITH ranks AS MATERIALIZED (
            SELECT ctid, row_number() OVER w AS dense,
            dense_rank() OVER (ORDER BY {key}) AS stratum,
            row_number() OVER (PARTITION BY {key} ORDER BY ctid) AS local
            FROM {table} WINDOW w AS (ORDER BY {key}, ctid))
            UPDATE {table} t SET dense_id=r.dense, stratum_id=r.stratum, local_rank=r.local
            FROM ranks r WHERE r.ctid=t.ctid""").format(
                table=table, key=sql.Identifier(column)
            )
        )
        for keys in ["dense_id", "stratum_id, local_rank"]:
            conn.execute(
                sql.SQL("CREATE UNIQUE INDEX ON {} ({})").format(table, sql.SQL(keys))
            )
        sizes = {}
        for h, count, low, high in conn.execute(
            sql.SQL("""SELECT stratum_id,count(*),
            min(local_rank),max(local_rank) FROM {} GROUP BY 1 ORDER BY 1""").format(
                table
            )
        ):
            if (low, high) != (1, count):
                raise ValueError("Нарушена нумерация внутри страты")
            sizes[h] = count
        n = sum(sizes.values())
        if not n or conn.execute(
            sql.SQL("SELECT min(dense_id),max(dense_id) FROM {}").format(table)
        ).fetchone() != (1, n):
            raise ValueError("Снимок пуст или нарушена глобальная нумерация")
        conn.execute(
            """INSERT INTO fastimate_meta.snapshots VALUES (%s,%s,%s,%s,%s)
            ON CONFLICT (relation) DO UPDATE SET snapshot=excluded.snapshot,
            stratum=excluded.stratum,sizes=excluded.sizes,n=excluded.n""",
            (oid, uuid.uuid4(), column, json.dumps(sizes), n),
        )
        conn.execute("""CREATE OR REPLACE FUNCTION fastimate_meta.reject_change()
            RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN
            RAISE EXCEPTION 'Fastimate: snapshot is immutable'; END $$""")
        conn.execute(
            sql.SQL("""CREATE TRIGGER fixed_snapshot BEFORE INSERT OR UPDATE OR DELETE OR TRUNCATE
            ON {} FOR EACH STATEMENT EXECUTE FUNCTION fastimate_meta.reject_change()""").format(
                table
            )
        )
        conn.execute(sql.SQL("ANALYZE {}").format(table))
    return sizes
