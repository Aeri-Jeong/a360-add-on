"""과제 실행 중 공유되는 컨텍스트: 입력, 비밀값, 로그, 단계 기록, 실패 아티팩트."""
from __future__ import annotations

import contextvars
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .errors import ContractError
from .log import JsonLogger

# 실패 시 호출되는 수집기. (ctx, 실패 단계 이름) -> 저장된 파일 경로 목록
Capturer = Callable[["TaskContext", str], list[Path]]
# 단계가 끝날 때마다 호출되는 화면 상태 수집기. 예: {"url": ..., "title": ...}
Probe = Callable[[], dict[str, Any]]

_current: contextvars.ContextVar["TaskContext | None"] = contextvars.ContextVar("a360kit_ctx", default=None)


class _Secret:
    """repr/log에 값이 찍히지 않는 비밀값 래퍼."""

    def __init__(self, data: dict[str, str]):
        self._data = dict(data)

    def __getattr__(self, name: str) -> str:
        try:
            return self._data[name]
        except KeyError as exc:
            raise AttributeError(name) from exc

    def __getitem__(self, name: str) -> str:
        return self._data[name]

    def __repr__(self) -> str:
        return f"<Secret keys={sorted(self._data)}>"


@dataclass
class StepRecord:
    name: str
    status: str = "running"
    started: float = field(default_factory=time.monotonic)
    elapsed_ms: int = 0
    error: str | None = None
    screen: dict[str, Any] = field(default_factory=dict)  # 단계가 끝난 순간의 화면 (URL, 제목, 창 이름)

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {"name": self.name, "status": self.status, "elapsed_ms": self.elapsed_ms}
        if self.error:
            d["error"] = self.error
        if self.screen:
            d["screen"] = self.screen
        return d


class TaskContext:
    def __init__(self, run_id: str, task_name: str, artifacts_dir: Path,
                 secrets: dict[str, dict[str, str]] | None = None,
                 logger: JsonLogger | None = None):
        self.run_id = run_id
        self.task_name = task_name
        self.artifacts_dir = Path(artifacts_dir)
        self.artifacts_dir.mkdir(parents=True, exist_ok=True)
        self._secrets = {k: _Secret(v) for k, v in (secrets or {}).items()}
        self.log = logger or JsonLogger(self.artifacts_dir / "run.log.jsonl", run_id)
        self.steps: list[StepRecord] = []
        self.artifacts: list[Path] = []
        self.healing_events: list[dict[str, Any]] = []  # 셀렉터 자동 복구 기록 (성공, 실패 모두)
        self._capturers: list[Capturer] = []
        self._probes: dict[str, Probe] = {}
        self._cleanups: list[Callable[[], None]] = []

    # ---- 비밀값 -------------------------------------------------------
    def secret(self, name: str) -> _Secret:
        """A360 Credential Vault에서 넘어온 크리덴셜. 예: ctx.secret("ERP").user"""
        try:
            return self._secrets[name]
        except KeyError as exc:
            raise ContractError(f"크리덴셜 '{name}'이 입력에 없습니다. A360 bot의 PyRunner 입력을 확인하세요.") from exc

    # ---- 실패 수집기 / 정리 ---------------------------------------------
    def add_capturer(self, fn: Capturer) -> None:
        self._capturers.append(fn)

    def add_probe(self, name: str, fn: Probe) -> None:
        """브라우저, 창마다 하나. 단계가 끝날 때 화면 상태를 기록해 성공한 실행과 비교하는 데 쓴다."""
        self._probes[name] = fn

    def probe(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for name, fn in self._probes.items():
            try:
                val = fn()
            except Exception:  # 화면 기록 실패가 과제를 멈추면 안 된다
                continue
            if val:
                out[name] = val
        return out

    def add_cleanup(self, fn: Callable[[], None]) -> None:
        self._cleanups.append(fn)

    def artifact_path(self, name: str) -> Path:
        return self.artifacts_dir / name

    def capture_failure(self, step_name: str) -> list[Path]:
        saved: list[Path] = []
        for cap in self._capturers:
            try:
                saved.extend(cap(self, step_name))
            except Exception as exc:  # 수집 실패가 원래 오류를 가리면 안 된다
                self.log.warning("capture_failed", capturer=getattr(cap, "__name__", str(cap)), error=str(exc))
        self.artifacts.extend(saved)
        return saved

    def run_cleanups(self) -> None:
        while self._cleanups:
            fn = self._cleanups.pop()
            try:
                fn()
            except Exception as exc:
                self.log.warning("cleanup_failed", error=str(exc))

    # ---- 현재 컨텍스트 ----------------------------------------------------
    def activate(self) -> contextvars.Token:
        return _current.set(self)

    @staticmethod
    def current() -> "TaskContext":
        ctx = _current.get()
        if ctx is None:
            raise ContractError("a360kit 컨텍스트 밖에서 호출됐습니다. @task 함수 안에서 사용하세요.")
        return ctx
