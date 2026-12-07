"""사내 LLM 클라이언트 (OpenAI 호환 Chat Completions 엔드포인트 가정).

환경 변수
    A360KIT_LLM_BASE_URL   예: https://llm.internal.example/v1
    A360KIT_LLM_MODEL      예: internal-chat
    A360KIT_LLM_API_KEY    (선택) 토큰. A360 Credential Vault → PyRunner 입력으로 넘기는 것을 권장

사내 LLM의 실제 API 형식이 다르면 _post()만 바꾸면 된다.
"""
from __future__ import annotations

import json
import os
import urllib.request
from typing import Any, Sequence

from .errors import ContractError


class LLMClient:
    def __init__(self, base_url: str | None = None, model: str | None = None,
                 api_key: str | None = None, timeout: float = 60.0):
        self.base_url = (base_url or os.environ.get("A360KIT_LLM_BASE_URL", "")).rstrip("/")
        self.model = model or os.environ.get("A360KIT_LLM_MODEL", "")
        self.api_key = api_key or os.environ.get("A360KIT_LLM_API_KEY")
        self.timeout = timeout
        if not self.base_url or not self.model:
            raise ContractError("사내 LLM 설정이 없습니다 (A360KIT_LLM_BASE_URL, A360KIT_LLM_MODEL).")

    def _post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        req = urllib.request.Request(self.base_url + path, data=json.dumps(body).encode("utf-8"),
                                     headers={"Content-Type": "application/json"}, method="POST")
        if self.api_key:
            req.add_header("Authorization", f"Bearer {self.api_key}")
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def chat(self, prompt: str, system: str | None = None, temperature: float = 0.0,
             json_mode: bool = False) -> str:
        messages = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
        body: dict[str, Any] = {"model": self.model, "messages": messages, "temperature": temperature}
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        data = self._post("/chat/completions", body)
        return data["choices"][0]["message"]["content"]

    def ask_json(self, prompt: str, schema_hint: str, system: str | None = None) -> dict[str, Any]:
        """JSON으로만 답하게 하고 파싱한다. 실패 시 1회 재요청."""
        sys_msg = (system or "") + f"\n반드시 다음 형태의 JSON 하나로만 답하세요: {schema_hint}"
        last = ""
        for _ in range(2):
            last = self.chat(prompt, system=sys_msg.strip(), json_mode=True)
            try:
                return json.loads(_strip_fence(last))
            except json.JSONDecodeError:
                prompt = prompt + "\n\n(이전 응답이 JSON이 아니었습니다. JSON만 출력하세요.)"
        raise ValueError(f"LLM 응답을 JSON으로 해석하지 못했습니다: {last[:200]}")

    # typesafe-package의 "타입이 정해진 질문" 패턴을 사내 LLM으로 대체
    def ask_choice(self, text: str, question: str, choices: Sequence[str]) -> dict[str, Any]:
        res = self.ask_json(f"질문: {question}\n선택지: {list(choices)}\n본문:\n{text}",
                            '{"choice": "<선택지 중 하나>", "confidence": 0~1 숫자, "reason": "짧은 근거"}')
        if res.get("choice") not in choices:
            raise ValueError(f"선택지 밖의 답: {res.get('choice')}")
        return res

    def ask_bool(self, text: str, question: str) -> dict[str, Any]:
        return self.ask_json(f"질문(예/아니오): {question}\n본문:\n{text}",
                             '{"answer": true 또는 false, "confidence": 0~1 숫자, "reason": "짧은 근거"}')


def _strip_fence(s: str) -> str:
    s = s.strip()
    if s.startswith("```"):
        s = s.split("\n", 1)[1] if "\n" in s else ""
        if s.rstrip().endswith("```"):
            s = s.rstrip()[:-3]
    return s.strip()
