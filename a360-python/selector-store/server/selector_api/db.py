"""DB 연결 얇은 층. SQLite(시험용)와 PostgreSQL(운영)을 같은 SQL로 다룬다.

    sqlite:///C:/data/selectors.db      또는  sqlite:///:memory: 는 쓰지 않는다(요청마다 새 연결)
    postgresql://user:pw@host:5432/db

SQL은 자리표시자를 ? 로 쓰고, PostgreSQL일 때 %s 로 바꾼다.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator


class Tx:
    def __init__(self, conn: Any, kind: str):
        self.conn, self.kind = conn, kind

    def q(self, sql: str, params: tuple = ()) -> list[dict[str, Any]]:
        if self.kind == "postgres":
            sql = sql.replace("?", "%s")
        cur = self.conn.cursor()
        cur.execute(sql, params)
        if cur.description is None:
            return []
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]

    def one(self, sql: str, params: tuple = ()) -> dict[str, Any] | None:
        rows = self.q(sql, params)
        return rows[0] if rows else None


class DB:
    def __init__(self, url: str):
        self.url = url
        if url.startswith("sqlite:///"):
            self.kind, self.path = "sqlite", url[len("sqlite:///"):]
        elif url.startswith(("postgresql://", "postgres://")):
            self.kind = "postgres"
        else:
            raise ValueError("지원하는 DB 주소는 sqlite:///경로 또는 postgresql://... 입니다.")

    def _connect(self) -> Any:
        if self.kind == "sqlite":
            conn = sqlite3.connect(self.path, timeout=10)
            conn.execute("PRAGMA foreign_keys = ON")
            return conn
        import psycopg  # 선택 의존성: pip install "selector-api[postgres]"

        return psycopg.connect(self.url)

    @contextmanager
    def tx(self) -> Iterator[Tx]:
        """요청 하나가 트랜잭션 하나. 예외가 나면 전부 되돌린다."""
        conn = self._connect()
        try:
            yield Tx(conn, self.kind)
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_schema(self, schema_file: str | Path | None = None) -> None:
        here = Path(__file__).resolve().parent.parent.parent
        path = Path(schema_file) if schema_file else here / f"schema.{self.kind}.sql"
        sql = path.read_text(encoding="utf-8")
        conn = self._connect()
        try:
            if self.kind == "sqlite":
                conn.executescript(sql)
            else:
                conn.execute(sql)
            conn.commit()
        finally:
            conn.close()


def loads(v: Any) -> Any:
    """jsonb는 드라이버가 이미 풀어 주고, SQLite는 문자열로 준다."""
    if v is None or isinstance(v, (dict, list)):
        return v
    return json.loads(v)


def dumps(v: Any) -> str:
    return json.dumps(v, ensure_ascii=False)
