"""단계 기록. 실패하면 어느 단계에서 멈췄는지와 그 순간의 아티팩트가 남는다."""
from __future__ import annotations

import time
from contextlib import contextmanager
from typing import Iterator

from .context import StepRecord, TaskContext


@contextmanager
def step(name: str) -> Iterator[StepRecord]:
    ctx = TaskContext.current()
    rec = StepRecord(name=name)
    ctx.steps.append(rec)
    ctx.log.info("step_start", step=name)
    try:
        yield rec
    except BaseException as exc:
        rec.screen = ctx.probe()
        rec.status = "failed"
        rec.error = f"{type(exc).__name__}: {exc}"
        rec.elapsed_ms = int((time.monotonic() - rec.started) * 1000)
        # 같은 예외가 바깥 단계로 전파될 때 아티팩트를 중복 수집하지 않는다.
        if not getattr(exc, "_a360kit_captured", False):
            saved = ctx.capture_failure(name)
            try:
                exc._a360kit_captured = True  # type: ignore[attr-defined]
                exc._a360kit_step = name  # type: ignore[attr-defined]
            except Exception:
                pass
            ctx.log.error("step_failed", step=name, error=rec.error, artifacts=[str(p) for p in saved])
        raise
    else:
        rec.screen = ctx.probe()
        rec.status = "success"
        rec.elapsed_ms = int((time.monotonic() - rec.started) * 1000)
        ctx.log.info("step_end", step=name, elapsed_ms=rec.elapsed_ms)


class SkipItem(Exception):
    """반복 안에서 '이 건은 그만두고 다음 건으로'를 뜻한다. 반복문이 받아서 다음 줄로 넘어간다."""


class _Attempt:
    def __init__(self, name: str, last: bool, on_fail: str):
        self.name, self.last, self.on_fail = name, last, on_fail
        self.ok = False
        self.done = False  # 더 시도하지 않는다 (성공했거나, 건너뛰기로 끝냄)
        self._cm = None
        self._rec = None

    def __enter__(self):
        self._cm = step(self.name)
        self._rec = self._cm.__enter__()
        return self._rec

    def __exit__(self, et, ev, tb):
        from .errors import BusinessError

        if et is None:
            self._cm.__exit__(None, None, None)
            self.ok = self.done = True
            return False
        try:
            self._cm.__exit__(et, ev, tb)
        except BaseException:
            pass  # step이 기록을 남기고 같은 예외를 다시 던진다. 어떻게 할지는 아래에서 정한다
        from .errors import DryRunStop

        # 끄기 신호, TEST 실행의 제출 직전 멈춤, 이미 '다음 건으로'가 정해진 것은 그대로 내보낸다
        if not issubclass(et, Exception) or issubclass(et, (DryRunStop, SkipItem)):
            return False
        ctx = TaskContext.current()
        # 업무 규칙상 실패(조회 결과 없음 등)는 다시 해도 같으므로 다시 시도하지 않고 바로 '안 되면' 처리로 간다
        if not self.last and not issubclass(et, BusinessError):
            ctx.log.info("step_retry", step=self.name, error=f"{et.__name__}")
            return True
        if self.on_fail == "skip":
            self._rec.status = "skipped"
            self.done = True
            ctx.log.info("step_skipped", step=self.name)
            return True
        if self.on_fail == "next":
            self._rec.status = "skipped"
            raise SkipItem(self.name) from ev
        return False


def attempts(name: str, retries: int = 0, on_fail: str = "stop") -> Iterator[_Attempt]:
    """실패하면 다시 시도하는 단계.

        for attempt in step.attempts("3. 조회", retries=2, on_fail="skip"):
            with attempt:
                page.click(...)

    retries: 다시 시도할 횟수 (0~3). 2초, 4초, 5초 쉬고 다시 한다 (환경 변수 A360KIT_RETRY_WAIT_S로 바꿀 수 있다).
    on_fail: 끝까지 안 되면 "stop" 멈춤 / "skip" 이 단계만 건너뜀 / "next" 이 건은 그만두고 다음 건(반복 안에서, SkipItem).
    """
    import os

    retries = max(0, min(int(retries or 0), 3))
    waits = (2, 4, 5)
    fixed = os.environ.get("A360KIT_RETRY_WAIT_S")
    for i in range(retries + 1):
        a = _Attempt(name if i == 0 else f"{name} (다시 시도 {i})", i == retries, on_fail)
        yield a
        if a.done:
            return
        time.sleep(float(fixed) if fixed not in (None, "") else waits[min(i, len(waits) - 1)])


step.attempts = attempts  # type: ignore[attr-defined]
