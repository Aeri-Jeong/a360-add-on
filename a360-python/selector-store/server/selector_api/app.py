"""HTTP 서버 (표준 라이브러리만 사용).

    GET  /healthz
    GET  /v1/selectors/{key}                 과제 실행 중 조회
    GET  /v1/selectors?prefix=ERP.login      묶음 조회
    POST /v1/events                          실행 이벤트 (fallback | healed | not_found)
    POST /v1/proposals                       변경 제안 (시연 툴, 변환기, 수동)
    GET  /v1/proposals?status=pending        [관리자]
    POST /v1/proposals/{id}/approve|reject   [관리자] 본문 {"decided_by": "이름"}
    GET  /admin                              승인 화면

인증: Authorization: Bearer <토큰>
    SELECTOR_API_TOKEN        조회, 이벤트, 제안용 (Runner와 도구가 사용)
    SELECTOR_API_ADMIN_TOKEN  승인/반려용
    둘 다 비어 있으면 인증 없이 동작한다(로컬 시험 전용).
"""
from __future__ import annotations

import hmac
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from .db import DB
from .store import BadRequest, NotFound, Store

MAX_BODY = 1_000_000
ADMIN_HTML = Path(__file__).with_name("admin.html")


class HttpError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


def make_handler(store: Store, token: str | None, admin_token: str | None) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = "selector-api/0.1"

        def log_message(self, fmt: str, *args: Any) -> None:  # 토큰이 찍히지 않게 경로와 상태만
            sys.stderr.write(f"{self.address_string()} {fmt % args}\n")

        # ---- 공통 -----------------------------------------------------------
        def _send(self, status: int, body: Any, content_type: str = "application/json; charset=utf-8") -> None:
            data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False, default=str).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _auth(self, admin: bool = False) -> None:
            if not token and not admin_token:
                return
            got = self.headers.get("Authorization", "")
            got = got[7:] if got.startswith("Bearer ") else ""
            ok_admin = bool(admin_token) and hmac.compare_digest(got.encode(), admin_token.encode())
            ok_read = bool(token) and hmac.compare_digest(got.encode(), token.encode())
            if admin and not ok_admin:
                raise HttpError(403 if ok_read else 401, "관리자 토큰이 필요합니다.")
            if not admin and not (ok_read or ok_admin):
                raise HttpError(401, "토큰이 없거나 틀립니다.")

        def _body(self) -> dict[str, Any]:
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0 or n > MAX_BODY:
                raise HttpError(400, "본문이 없거나 너무 큽니다.")
            try:
                body = json.loads(self.rfile.read(n).decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                raise HttpError(400, "본문이 JSON이 아닙니다.")
            if not isinstance(body, dict):
                raise HttpError(400, "본문은 JSON 객체여야 합니다.")
            return body

        def _run(self, method: str) -> None:
            try:
                url = urlparse(self.path)
                parts = [unquote(p) for p in url.path.strip("/").split("/") if p]
                query = {k: v[0] for k, v in parse_qs(url.query).items()}
                status, body = self._route(method, parts, query)
                self._send(status, body)
            except HttpError as e:
                self._send(e.status, {"error": e.message})
            except BadRequest as e:
                self._send(400, {"error": str(e)})
            except NotFound as e:
                self._send(404, {"error": str(e)})
            except Exception as e:  # 내부 오류는 내용을 밖으로 내보내지 않는다
                sys.stderr.write(f"internal error: {type(e).__name__}: {e}\n")
                self._send(500, {"error": "서버 내부 오류"})

        def do_GET(self) -> None:
            if urlparse(self.path).path.rstrip("/") == "/admin":
                return self._send(200, ADMIN_HTML.read_bytes(), "text/html; charset=utf-8")
            self._run("GET")

        def do_POST(self) -> None:
            self._run("POST")

        # ---- 경로 -----------------------------------------------------------
        def _route(self, method: str, parts: list[str], query: dict[str, str]) -> tuple[int, Any]:
            if parts == ["healthz"] and method == "GET":
                return 200, {"ok": True, **store.stats()}
            if parts[:1] != ["v1"]:
                raise HttpError(404, "없는 경로입니다.")
            rest = parts[1:]
            if rest == ["selectors"] and method == "GET":
                self._auth()
                return 200, {"items": store.list(query.get("prefix", ""))}
            if len(rest) == 2 and rest[0] == "selectors" and method == "GET":
                self._auth()
                return 200, store.get(rest[1])
            if rest == ["events"] and method == "POST":
                self._auth()
                return 201, store.add_event(self._body())
            if rest == ["proposals"] and method == "POST":
                self._auth()
                return 201, store.create_proposal(self._body())
            if rest == ["proposals"] and method == "GET":
                self._auth(admin=True)
                return 200, {"items": store.list_proposals(query.get("status", "pending"))}
            if len(rest) == 3 and rest[0] == "proposals" and rest[2] in ("approve", "reject") and method == "POST":
                self._auth(admin=True)
                if not rest[1].isdigit():
                    raise HttpError(400, "제안 번호가 숫자가 아닙니다.")
                body = self._body()
                return 200, store.decide(int(rest[1]), rest[2] == "approve", str(body.get("decided_by") or ""))
            raise HttpError(404, "없는 경로입니다.")

    return Handler


def make_server(db_url: str, host: str = "127.0.0.1", port: int = 8700, token: str | None = None,
                admin_token: str | None = None) -> ThreadingHTTPServer:
    store = Store(DB(db_url))
    return ThreadingHTTPServer((host, port), make_handler(store, token, admin_token))


def main(argv: list[str] | None = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(prog="selector_api", description="셀렉터 저장소 조회 API")
    ap.add_argument("--db", default=os.environ.get("SELECTOR_DB_URL", "sqlite:///selectors.db"))
    ap.add_argument("--host", default=os.environ.get("SELECTOR_API_HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("SELECTOR_API_PORT", "8700")))
    ap.add_argument("--init-db", action="store_true", help="스키마를 만들고 끝낸다")
    args = ap.parse_args(argv)
    if args.init_db:
        DB(args.db).init_schema()
        print("스키마를 만들었습니다.")
        return 0
    token, admin = os.environ.get("SELECTOR_API_TOKEN"), os.environ.get("SELECTOR_API_ADMIN_TOKEN")
    if not token and not admin:
        print("경고: 토큰이 설정되지 않아 인증 없이 동작합니다. 로컬 시험에만 쓰세요.", file=sys.stderr)
        if args.host not in ("127.0.0.1", "localhost"):
            print("토큰 없이 외부 주소로는 띄우지 않습니다.", file=sys.stderr)
            return 2
    srv = make_server(args.db, args.host, args.port, token, admin)
    print(f"selector-api http://{args.host}:{args.port} (DB: {DB(args.db).kind})")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0
