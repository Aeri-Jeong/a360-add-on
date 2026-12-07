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
