"""@task: 과제 진입점 표시. 한 스크립트에 하나만 둔다."""
from __future__ import annotations

from typing import Any, Callable

TaskFn = Callable[..., "dict[str, Any] | None"]
_registry: list[TaskFn] = []


def task(fn: TaskFn) -> TaskFn:
    fn.__a360kit_task__ = True  # type: ignore[attr-defined]
    _registry.append(fn)
    return fn


def registered() -> list[TaskFn]:
    return list(_registry)


def _reset() -> None:  # 테스트용
    _registry.clear()
