"""과제 실행기. PyRunner/launcher가 하위 프로세스로 호출한다.

    python -m a360kit.runner --script main.py --input in.json --output out.json

입력 파일 (in.json)
    {"run_id": "...", "task": "invoice_download", "inputs": {...},
     "secrets": {"ERP": {"user": "...", "password": "..."}},
     "artifacts_dir": "C:/a360py/runs/<run_id>"}

출력 파일 (out.json) - 성공이든 실패든 항상 쓴다.
    {"status": "success" | "error", "result": {...}, "error": {...} | null,
     "steps": [...], "artifacts": [...], "elapsed_ms": 1234, "a360kit": "0.1.0"}

종료 코드: 0 성공, 1 과제 오류, 2 규약/설정 오류
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import sys
import time
import traceback
import uuid
from pathlib import Path
from typing import Any

from . import __version__
from .context import TaskContext
from .errors import BusinessError, ContractError
from .task import _reset, registered

EXIT_OK, EXIT_TASK_ERROR, EXIT_CONTRACT_ERROR = 0, 1, 2


def _load_task(script: Path):
    if not script.is_file():
        raise ContractError(f"과제 스크립트가 없습니다: {script}")
    _reset()
    sys.path.insert(0, str(script.parent))
    spec = importlib.util.spec_from_file_location("a360_task_main", script)
    if spec is None or spec.loader is None:
        raise ContractError(f"스크립트를 불러올 수 없습니다: {script}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    fns = registered()
    if len(fns) != 1:
        raise ContractError(f"@task 함수는 정확히 1개여야 합니다 (현재 {len(fns)}개): {script}")
    return fns[0]


def _error_dict(exc: BaseException, kind: str) -> dict[str, Any]:
    tb = traceback.extract_tb(exc.__traceback__)
    # 과제 코드 쪽 마지막 프레임 (a360kit 내부 프레임 제외)
    user_frames = [f for f in tb if "a360kit" not in Path(f.filename).parts]
    where = user_frames[-1] if user_frames else (tb[-1] if tb else None)
    return {
        "kind": kind,  # task | business | contract
        "type": type(exc).__name__,
        "message": str(exc),
        "code": getattr(exc, "code", None),
        "step": getattr(exc, "_a360kit_step", None),
        "file": where.filename if where else None,
        "line": where.lineno if where else None,
        "traceback": "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)),
    }


def _scrub(error: dict[str, Any] | None, secrets: Any) -> None:
    """오류 글과 traceback에 비밀 값(비밀번호 등)이 섞여 있으면 가린다. 결과 파일은 로그와 LLM 고치기에 쓰인다."""
    if not error or not isinstance(secrets, dict):
        return
    words = sorted({str(v) for s in secrets.values() if isinstance(s, dict) for k, v in s.items()
                    if isinstance(v, (str, int)) and len(str(v)) >= 3 and k != "user"}, key=len, reverse=True)
    for field in ("message", "traceback"):
        text = error.get(field)
        if isinstance(text, str):
            for w in words:
                text = text.replace(w, "***")
            error[field] = text


def execute(script: Path, input_path: Path, output_path: Path) -> int:
    started = time.monotonic()
    payload: dict[str, Any] = {}
    out: dict[str, Any] = {"status": "error", "result": None, "error": None, "steps": [],
                           "artifacts": [], "elapsed_ms": 0, "a360kit": __version__}
    ctx: TaskContext | None = None
    code = EXIT_CONTRACT_ERROR
    try:
        try:
            payload = json.loads(Path(input_path).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ContractError(f"입력 파일을 읽을 수 없습니다: {input_path} ({exc})") from exc
        run_id = payload.get("run_id") or uuid.uuid4().hex[:12]
        artifacts_dir = Path(payload.get("artifacts_dir") or Path(output_path).parent / "artifacts")
        ctx = TaskContext(run_id=run_id, task_name=payload.get("task") or script.stem,
                          artifacts_dir=artifacts_dir, secrets=payload.get("secrets"))
        token = ctx.activate()
        try:
            fn = _load_task(script)
            ctx.log.info("task_start", task=ctx.task_name, script=str(script))
            result = fn(ctx, payload.get("inputs") or {})
            if result is not None and not isinstance(result, dict):
                raise ContractError(f"@task 함수는 dict 또는 None을 반환해야 합니다 (현재 {type(result).__name__})")
            out.update(status="success", result=result or {})
            code = EXIT_OK
        finally:
            ctx.run_cleanups()
    except ContractError as exc:
        out["error"] = _error_dict(exc, "contract")
        code = EXIT_CONTRACT_ERROR
    except BusinessError as exc:
        out["error"] = _error_dict(exc, "business")
        code = EXIT_TASK_ERROR
    except Exception as exc:
        # step 밖에서 난 오류도 아티팩트를 남긴다
        if ctx is not None and not getattr(exc, "_a360kit_captured", False):
            ctx.capture_failure("(step 밖)")
        out["error"] = _error_dict(exc, "task")
        code = EXIT_TASK_ERROR
    finally:
        out["elapsed_ms"] = int((time.monotonic() - started) * 1000)
        _scrub(out["error"], payload.get("secrets") if isinstance(payload, dict) else None)
        if ctx is not None:
            out["steps"] = [s.to_dict() for s in ctx.steps]
            if ctx.healing_events:
                # 셀렉터 저장소 갱신 제안의 근거가 된다
                hp = ctx.artifacts_dir / "healing.json"
                hp.write_text(json.dumps(ctx.healing_events, ensure_ascii=False, indent=2), encoding="utf-8")
                ctx.artifacts.append(hp)
                out["healing"] = ctx.healing_events
            out["artifacts"] = [str(p) for p in ctx.artifacts] + [str(ctx.artifacts_dir / "run.log.jsonl")]
            ctx.log.info("task_end", status=out["status"], elapsed_ms=out["elapsed_ms"])
            ctx.log.close()
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        Path(output_path).write_text(json.dumps(out, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    return code


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="a360kit")
    p.add_argument("--script", required=True, type=Path)
    p.add_argument("--input", required=True, type=Path)
    p.add_argument("--output", required=True, type=Path)
    a = p.parse_args(argv)
    return execute(a.script, a.input, a.output)


if __name__ == "__main__":
    sys.exit(main())
