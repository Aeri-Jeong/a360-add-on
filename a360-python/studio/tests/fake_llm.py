"""TEST용 가짜 LLM 서버. OpenAI 호환(/chat/completions)과 Anthropic(/v1/messages) 형식을 흉내 낸다.

정해 둔 답(answer)을 돌려주고, 받은 요청 본문을 requests에 쌓는다. 스트리밍 요청이면 SSE로 보낸다.
"""
from __future__ import annotations

import http.server
import json
import threading
from typing import Any


class FakeLLM:
    def __init__(self, answer: str):
        self.answer = answer
        self.requests: list[dict[str, Any]] = []
        self.inhouse_style = "openai"
        self.need_ticket: str | None = None
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a: Any) -> None:
                pass

            def _send(self, code: int, body: bytes, ctype: str = "application/json") -> None:
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:
                if self.path.rstrip("/").endswith("/models"):
                    self._send(200, json.dumps({"object": "list", "data": [{"id": "fake", "object": "model"}]}).encode())
                else:
                    self._send(404, b"{}")

            def do_HEAD(self) -> None:
                self._send(200, b"")

            def do_POST(self) -> None:
                n = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(n) if n else b"{}"
                try:
                    body = json.loads(raw or b"{}")
                except ValueError:
                    body = {}
                path = self.path.split("?")[0]
                if path.endswith("/chat/completions"):
                    outer.requests.append({"path": path, "body": body})
                    self._openai(body)
                elif path.endswith("/messages"):
                    outer.requests.append({"path": path, "body": body})
                    self._anthropic(body)
                elif path.endswith("/inhouse"):
                    # 사내 게이트웨이 형식 흉내: 헤더를 기록하고, inhouse_style에 따라 다른 모양으로 답한다
                    outer.requests.append({"path": path, "body": body, "headers": dict(self.headers)})
                    if outer.need_ticket and self.headers.get("x-dep-ticket") != outer.need_ticket:
                        self._send(401, b'{"error": "ticket"}')
                    elif outer.inhouse_style == "openai":
                        self._send(200, json.dumps({"choices": [{"message": {"role": "assistant", "content": outer.answer}}]}).encode())
                    else:
                        self._send(200, json.dumps({"code": 200, "data": {"answer": outer.answer}}).encode())
                else:
                    self._send(404, b'{"error": "not found"}')

            def _sse(self, events: list[tuple[str | None, dict[str, Any] | str]]) -> None:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "close")
                self.end_headers()
                for name, data in events:
                    chunk = (f"event: {name}\n" if name else "") + "data: " + (data if isinstance(data, str) else json.dumps(data)) + "\n\n"
                    self.wfile.write(chunk.encode("utf-8"))
                    self.wfile.flush()
                self.close_connection = True

            def _openai(self, body: dict[str, Any]) -> None:
                if body.get("stream"):
                    base = {"id": "c1", "object": "chat.completion.chunk", "created": 0, "model": body.get("model", "fake")}
                    self._sse([(None, {**base, "choices": [{"index": 0, "delta": {"role": "assistant", "content": outer.answer}, "finish_reason": None}]}),
                               (None, {**base, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                                       "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}),
                               (None, "[DONE]")])
                else:
                    self._send(200, json.dumps({"id": "c1", "object": "chat.completion", "model": body.get("model", "fake"),
                                                "choices": [{"index": 0, "message": {"role": "assistant", "content": outer.answer},
                                                             "finish_reason": "stop"}],
                                                "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}).encode())

            def _anthropic(self, body: dict[str, Any]) -> None:
                model = body.get("model", "fake")
                usage = {"input_tokens": 1, "output_tokens": 1}
                if body.get("stream"):
                    self._sse([
                        ("message_start", {"type": "message_start", "message": {"id": "m1", "type": "message", "role": "assistant",
                                                                               "model": model, "content": [], "stop_reason": None,
                                                                               "stop_sequence": None, "usage": usage}}),
                        ("content_block_start", {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}}),
                        ("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": outer.answer}}),
                        ("content_block_stop", {"type": "content_block_stop", "index": 0}),
                        ("message_delta", {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None}, "usage": usage}),
                        ("message_stop", {"type": "message_stop"}),
                    ])
                else:
                    self._send(200, json.dumps({"id": "m1", "type": "message", "role": "assistant", "model": model,
                                                "content": [{"type": "text", "text": outer.answer}], "stop_reason": "end_turn",
                                                "stop_sequence": None, "usage": usage}).encode())

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
