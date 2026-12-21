"""Translate a small PostgreSQL SELECT grammar to a parameterized projection."""

from decimal import Decimal

import sqlglot
from psycopg import sql
from sqlglot import exp
from sqlglot.optimizer.normalize_identifiers import normalize_identifiers

from .db import TECH


def only(node, *fields):
    if any(
        k not in fields and v not in (None, False, []) for k, v in node.args.items()
    ):
        raise ValueError("Неподдерживаемая конструкция " + node.key)


def parse(statement):
    trees = sqlglot.parse(statement, read="postgres")
    if len(trees) != 1 or not isinstance(trees[0], exp.Select):
        raise ValueError("Требуется один SELECT")
    q = normalize_identifiers(trees[0], dialect="postgres")
    only(q, "expressions", "from_", "where", "group", "order")
    source = q.args.get("from_")
    if not source or not isinstance(source.this, exp.Table):
        raise ValueError("Нужна одна базовая таблица")
    table = source.this
    only(table, "this", "db", "alias")
    if not all(isinstance(p, exp.Identifier) for p in table.parts):
        raise ValueError("Недопустимое имя таблицы")
    if table.args.get("alias"):
        only(table.args["alias"], "this")
    return q, table


def projection(q, table, columns):
    def col(node):
        if not isinstance(node, exp.Column) or not isinstance(
            node.this, exp.Identifier
        ):
            raise ValueError("Ожидается столбец")
        only(node, "this", "table", "db")
        if (node.table and node.table != table.alias_or_name) or (
            node.db and node.db != table.db
        ):
            raise ValueError("Неизвестное имя таблицы")
        if node.name not in columns or node.name in TECH:
            raise ValueError("Недоступный столбец: " + node.name)
        return node.name

    params = []

    def operand(node):
        if isinstance(node, exp.Column):
            return sql.Identifier("t", col(node))
        sign = -1 if isinstance(node, exp.Neg) else 1
        if sign < 0:
            node = node.this
        if not isinstance(node, exp.Literal) or (sign < 0 and node.is_string):
            raise ValueError("В условии ожидается столбец или константа")
        params.append(node.this if node.is_string else sign * Decimal(node.this))
        return sql.Placeholder()

    def predicate(node):
        ops = {
            exp.EQ: "=",
            exp.NEQ: "<>",
            exp.GT: ">",
            exp.GTE: ">=",
            exp.LT: "<",
            exp.LTE: "<=",
        }
        if isinstance(node, exp.Paren):
            return predicate(node.this)
        if type(node) in (exp.And, exp.Or):
            return sql.SQL("({} {} {})").format(
                predicate(node.this), sql.SQL(node.key), predicate(node.expression)
            )
        if type(node) in ops:
            return sql.SQL("({} {} {})").format(
                operand(node.this), sql.SQL(ops[type(node)]), operand(node.expression)
            )
        if isinstance(node, exp.Is) and isinstance(node.expression, exp.Null):
            return sql.SQL("({} IS NULL)").format(operand(node.this))
        if isinstance(node, exp.In) and node.expressions:
            only(node, "this", "expressions")
            return sql.SQL("({} IN ({}))").format(
                operand(node.this), sql.SQL(",").join(map(operand, node.expressions))
            )
        if isinstance(node, exp.Between):
            only(node, "this", "low", "high")
            return sql.SQL("({} BETWEEN {} AND {})").format(
                operand(node.this),
                operand(node.args["low"]),
                operand(node.args["high"]),
            )
        raise ValueError("Неподдерживаемое условие WHERE")

    group = None
    if q.args.get("group"):
        g = q.args["group"]
        only(g, "expressions")
        if len(g.expressions) != 1:
            raise ValueError("Разрешён один ключ GROUP BY")
        group = col(g.expressions[0])
    aggregates = []
    labels = set()
    group_names = {group} if group else set()
    for item in q.expressions:
        node = item.unalias()
        label = item.alias
        if isinstance(node, exp.Column) and col(node) == group:
            label = label or group
            group_names.add(label)
        elif type(node) in (exp.Count, exp.Sum, exp.Avg):
            only(node, "this", "big_int")
            op = node.key.upper()
            if isinstance(node.this, exp.Star) and op == "COUNT":
                only(node.this)
                name = None
            else:
                name = col(node.this)
                if op != "COUNT" and columns[name] not in (
                    "integer",
                    "bigint",
                    "smallint",
                    "double precision",
                    "real",
                    "numeric",
                ):
                    raise ValueError("SUM/AVG требуют числовой столбец")
            label = label or node.sql(dialect="postgres")
            aggregates.append((op, name, label))
        else:
            raise ValueError("Разрешены ключ группы и агрегаты COUNT/SUM/AVG")
        if label in labels:
            raise ValueError("Укажите различные алиасы")
        labels.add(label)
    if not aggregates:
        raise ValueError("Нужен хотя бы один агрегат")
    order = []
    if q.args.get("order"):
        for item in q.args["order"].expressions:
            only(item, "this", "desc", "nulls_first")
            key = item.this
            if not isinstance(key, exp.Column) or key.name not in labels | group_names:
                raise ValueError("ORDER BY требует имя результата")
            order.append(
                (
                    key.name,
                    key.name in group_names,
                    bool(item.args.get("desc")),
                    item.args.get("nulls_first"),
                )
            )
    where = q.args.get("where")
    condition = predicate(where.this) if where else sql.SQL("TRUE")
    return aggregates, group, order, condition, params
