"""Small async adapter around the Cloudflare D1 Workers binding.

The adapter deliberately accepts a duck-typed binding so it can be unit-tested
outside the Workers runtime. SQL values must be supplied through bind parameters;
callers must never interpolate user-controlled values into SQL.
"""
from __future__ import annotations

from typing import Any, Iterable

try:  # Available inside Pyodide-backed Python Workers.
    from pyodide.ffi import to_py as _to_py
except ImportError:  # Local unit tests use ordinary Python values.
    _to_py = None


def _native(value: Any) -> Any:
    if _to_py is None:
        return value
    try:
        return _to_py(value)
    except (TypeError, ValueError):
        return value


class D1Database:
    """Async query facade for a Cloudflare D1 binding."""

    def __init__(self, binding: Any) -> None:
        if binding is None or not callable(getattr(binding, "prepare", None)):
            raise ValueError("a valid Cloudflare D1 binding is required")
        self._binding = binding

    def _statement(self, sql: str, params: Iterable[Any] = ()) -> Any:
        if not isinstance(sql, str) or not sql.strip():
            raise ValueError("SQL must be a non-empty string")
        statement = self._binding.prepare(sql)
        values = tuple(params)
        if values:
            binder = getattr(statement, "bind", None)
            if not callable(binder):
                raise TypeError("D1 prepared statement does not support bind()")
            statement = binder(*values)
        return statement

    async def batch(
        self, statements: Iterable[tuple[str, Iterable[Any]]]
    ) -> list[Any]:
        """Execute a sequence of prepared statements atomically with D1 batch()."""
        prepared = [self._statement(sql, params) for sql, params in statements]
        if not prepared:
            raise ValueError("D1 batch must contain at least one statement")
        runner = getattr(self._binding, "batch", None)
        if not callable(runner):
            raise TypeError("D1 binding does not support atomic batch()")
        result = await runner(prepared)
        native = _native(result)
        return list(native or [])

    async def execute(self, sql: str, params: Iterable[Any] = ()) -> dict[str, Any]:
        """Execute INSERT/UPDATE/DELETE/DDL and return D1 metadata."""
        result = await self._statement(sql, params).run()
        return _native(result)

    async def fetch_all(
        self, sql: str, params: Iterable[Any] = ()
    ) -> list[dict[str, Any]]:
        """Fetch rows from a SELECT using a prepared statement."""
        result = await self._statement(sql, params).all()
        rows = _native(getattr(result, "results", []))
        return list(rows or [])

    async def fetch_one(
        self, sql: str, params: Iterable[Any] = ()
    ) -> dict[str, Any] | None:
        """Fetch at most one row; returns None when no row matches."""
        row = await self._statement(sql, params).first()
        return _native(row) if row is not None else None
