"""SQL Server에서 `col.is_(True)`·`col.is_(1)`이 `col IS 1`로 나가는 문제를 막는다.

SQLite는 `IS 1`을 받지만 SQL Server에서는 문법 오류다(`IS`는 NULL 비교에만 쓴다).
NULL이 아닌 값에 대한 `is_`·`is_not`은 SQLite의 `IS`와 같은 뜻(NULL 안전 비교)으로 풀어 쓴다.
  col IS 1      ->  col = 1
  col IS NOT 1  ->  (col <> 1 OR col IS NULL)
`is_(None)`은 그대로 `IS NULL`이다. SQLite 쪽 SQL은 바뀌지 않는다.
"""
from __future__ import annotations

from sqlalchemy.dialects.mssql.base import MSSQLCompiler
from sqlalchemy.sql import elements


def _is_null(expr) -> bool:
    if isinstance(expr, elements.Null):
        return True
    return isinstance(expr, elements.BindParameter) and expr.value is None and expr.callable is None


def _visit_is(self, binary, operator, **kw):
    if _is_null(binary.right):
        return f"{self.process(binary.left, **kw)} IS {self.process(binary.right, **kw)}"
    return f"{self.process(binary.left, **kw)} = {self.process(binary.right, **kw)}"


def _visit_is_not(self, binary, operator, **kw):
    if _is_null(binary.right):
        return f"{self.process(binary.left, **kw)} IS NOT {self.process(binary.right, **kw)}"
    left = self.process(binary.left, **kw)
    return f"({left} <> {self.process(binary.right, **kw)} OR {left} IS NULL)"


MSSQLCompiler.visit_is__binary = _visit_is
MSSQLCompiler.visit_is_not_binary = _visit_is_not


# SQL Server는 `SELECT EXISTS (...)`를 받지 않는다. 열 자리(select 목록)에 오는 EXISTS는 CASE로 감싼다.
# WHERE 안의 EXISTS는 그대로다.
from sqlalchemy.ext.compiler import compiles  # noqa: E402
from sqlalchemy.sql.selectable import Exists  # noqa: E402


@compiles(Exists, "mssql")
def _compile_exists(element, compiler, **kw):
    sql = compiler.visit_unary(element, **kw)
    if kw.get("within_columns_clause"):
        return f"CASE WHEN {sql} THEN 1 ELSE 0 END"
    return sql
