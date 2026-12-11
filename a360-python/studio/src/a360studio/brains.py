"""LLM 연결부. 사내 LLM 형식이 정해지지 않았으므로 갈아 끼울 수 있게 둔다.

    --llm api     OpenAI 호환 API (a360kit.llm.LLMClient, 환경 변수 A360KIT_LLM_BASE_URL / _MODEL / _API_KEY)
    --llm paste   API가 없고 채팅 화면만 있을 때. 질문을 파일과 화면에 보여 주면 사람이 채팅창에 붙여 넣고,
                  LLM의 답을 다시 터미널에 붙여 넣는다
    --llm none    LLM 없이 직접 명령(클릭 3, 입력 5 값 ...)만 쓴다
    --llm 모듈:클래스   사내 LLM API 형식이 OpenAI와 다를 때 직접 만든 클래스. ask(system, prompt) -> str 하나만 있으면 된다
"""
from __future__ import annotations

import importlib
import os
from pathlib import Path
from typing import Any, Protocol


class NoLLM(RuntimeError):
    """LLM이 연결되지 않음. 직접 명령을 써야 한다."""


class Brain(Protocol):
    def ask(self, system: str, prompt: str) -> str: ...


class ApiBrain:
    def __init__(self) -> None:
        from a360kit.llm import LLMClient

        self.client = LLMClient(timeout=120)
        # 사내 LLM이 response_format(JSON 강제)을 모르면 A360STUDIO_LLM_JSON_MODE=0
        self.json_mode = os.environ.get("A360STUDIO_LLM_JSON_MODE", "1") not in ("0", "false", "off")

    def ask(self, system: str, prompt: str) -> str:
        return self.client.chat(prompt, system=system, json_mode=self.json_mode)


class PasteBrain:
    """채팅 화면만 있는 LLM용: 질문을 보여 주고, 사람이 붙여 넣은 답을 받는다."""

    def __init__(self, console: Any, folder: Path):
        self.console, self.folder = console, Path(folder)

    def ask(self, system: str, prompt: str) -> str:
        self.folder.mkdir(parents=True, exist_ok=True)
        path = self.folder / "llm_question.txt"
        path.write_text(system + "\n\n" + prompt, encoding="utf-8")
        self.console.say(f"\n아래 질문을 사내 LLM 채팅창에 붙여 넣으세요. 같은 내용이 파일에도 있습니다: {path}")
        self.console.say("-" * 60 + "\n" + system + "\n\n" + prompt + "\n" + "-" * 60)
        self.console.say("LLM의 답(JSON)을 붙여 넣고, 마지막 줄에 '끝'만 입력하세요.")
        lines: list[str] = []
        while True:
            line = self.console.ask("")
            if line.strip() == "끝":
                break
            lines.append(line)
        return "\n".join(lines)


class NoBrain:
    def ask(self, system: str, prompt: str) -> str:
        raise NoLLM("LLM이 연결되지 않았습니다 (--llm none). '도움'으로 직접 명령을 보세요.")


class ScriptedBrain:
    """시험용: 정해 둔 답을 차례로 돌려준다. 받은 질문은 prompts에 쌓인다."""

    def __init__(self, answers: list[str]):
        self.answers, self.prompts = list(answers), []

    def ask(self, system: str, prompt: str) -> str:
        self.prompts.append(prompt)
        if not self.answers:
            raise NoLLM("준비된 답이 없습니다")
        return self.answers.pop(0)


def load(spec: str, console: Any, folder: Path) -> Brain:
    spec = (spec or "none").strip()
    if spec == "api":
        return ApiBrain()
    if spec == "paste":
        return PasteBrain(console, folder)
    if spec == "none":
        return NoBrain()
    if ":" in spec:
        mod, _, cls = spec.partition(":")
        return getattr(importlib.import_module(mod), cls)()
    raise ValueError(f"--llm 값을 알 수 없습니다: {spec} (api, paste, none, 모듈:클래스)")
