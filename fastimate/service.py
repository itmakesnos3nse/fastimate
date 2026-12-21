import secrets
from time import perf_counter

import numpy as np
from psycopg import sql as pgsql
from psycopg.pq import TransactionStatus

from . import CONFIG
from .db import describe
from .query import parse, projection
from .sampling import draw
from .statistics import estimate


def approximate_query(
    connection,
    sql,
    method,
    fraction,
    ci_method,
    seed=None,
    *,
    paired=False,
    census=False,
    replicates=None,
):
    started = perf_counter()
    if fraction not in CONFIG["fractions"] and not (census and fraction == 1):
        raise ValueError("Недопустимая доля")
    if ci_method not in ("clt", "bootstrap"):
        raise ValueError("Неизвестный метод интервала")
    if connection.info.transaction_status != TransactionStatus.IDLE:
        raise ValueError("Завершите предыдущую транзакцию")
    seed = secrets.randbits(63) if seed is None else seed
    sampling_seed, bootstrap_seed = np.random.SeedSequence(seed).spawn(2)
    q, source = parse(sql)
    with connection.transaction():
        connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        name = pgsql.Identifier(*(p.name for p in source.parts)).as_string(connection)
        oid, table, columns = describe(connection, name)
        meta = connection.execute(
            """SELECT snapshot,n,sizes FROM fastimate_meta.snapshots
            WHERE relation=%s""",
            (oid,),
        ).fetchone()
        if not meta:
            raise ValueError("Таблица не подготовлена")
        snapshot, N, sizes = meta
        aggregates, group, order, condition, params = projection(q, source, columns)
        before_ids = perf_counter()
        sizes, ids = draw(
            {
                int(h): s
                for h, s in sorted(sizes.items(), key=lambda pair: int(pair[0]))
            },
            fraction,
            method,
            np.random.default_rng(sampling_seed),
        )
        names = list(dict.fromkeys(col for _, col, _ in aggregates if col))
        fields = [pgsql.SQL("({}) IS TRUE").format(condition)]
        if group:
            fields.append(pgsql.Identifier("t", group))
        fields.extend(pgsql.Identifier("t", col) for col in names)
        if method == "srs":
            fields.insert(0, pgsql.SQL("0"))
            access = pgsql.SQL("WHERE t.dense_id=ANY(%s::bigint[]) ORDER BY t.dense_id")
            params.append(ids[0].tolist())
        else:
            fields.insert(0, pgsql.SQL("t.stratum_id"))
            access = pgsql.SQL("""JOIN unnest(%s::bigint[],%s::bigint[]) k(h,i)
                ON (t.stratum_id,t.local_rank)=(k.h,k.i) ORDER BY t.stratum_id,t.local_rank""")
            params.extend(
                (
                    [h for h in ids for _ in ids[h]],
                    [int(i) for ranks in ids.values() for i in ranks],
                )
            )
        before_db = perf_counter()
        rows = connection.execute(
            pgsql.SQL("SELECT {} FROM {} t {}").format(
                pgsql.SQL(",").join(fields), table, access
            ),
            params,
        ).fetchall()
    after_db = perf_counter()
    design = [(size, len(ids[h])) for h, size in sizes.items()]
    pos = 0
    for h, ranks in ids.items():
        if any(row[0] != h for row in rows[pos : pos + len(ranks)]):
            raise ValueError("Нарушена квота снимка")
        pos += len(ranks)
    if len(rows) != pos:
        raise ValueError("Нарушен размер выборки")
    values = {
        name: [row[index] for row in rows]
        for index, name in enumerate(names, start=2 + bool(group))
    }
    matched = [r[1] for r in rows]
    groups = [r[2] for r in rows] if group else []
    shared = perf_counter() - started
    outputs = {}
    for ci in ["clt", "bootstrap"] if paired else [ci_method]:
        t = perf_counter()
        result = estimate(
            values,
            matched,
            groups,
            bool(group),
            aggregates,
            design,
            [ci],
            np.random.default_rng(bootstrap_seed),
            not q.args.get("where") and not group,
            replicates,
        )[ci]
        if group and order:
            grouped = {}
            for row in result:
                grouped.setdefault(row["group"], {})[row["aggregate"]] = row
            keys = list(grouped)
            for label, is_group, desc, nulls_first in reversed(order):

                def value(k):
                    return k if is_group else grouped[k][label]["estimate"]

                keys = (
                    ([k for k in keys if value(k) is None] if nulls_first else [])
                    + sorted(
                        (k for k in keys if value(k) is not None),
                        key=value,
                        reverse=desc,
                    )
                    + ([] if nulls_first else [k for k in keys if value(k) is None])
                )
            result = [r for k in keys for r in grouped[k].values()]
        stats = perf_counter() - t
        outputs[ci] = dict(
            snapshot=str(snapshot),
            seed=seed,
            N=N,
            n=pos,
            fraction=pos / N,
            rows=result,
            strata=[dict(N=a, n=b, f=b / a) for a, b in design],
            ids_ms=(before_db - before_ids) * 1000,
            db_ms=(after_db - before_db) * 1000,
            stats_ms=stats * 1000,
            total_ms=(shared + stats) * 1000,
            warning="В выборке могут отсутствовать группы"
            if group and pos < N
            else None,
        )
    return outputs if paired else outputs[ci_method]
