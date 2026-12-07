"""A360 action을 Python으로 옮길 때 쓰는 호환 함수. 변환기가 생성한 코드가 사용한다.

사람이 새로 짜는 과제는 이 모듈보다 일반 Python 코드를 쓰는 것이 낫다.
"""
from __future__ import annotations

import datetime as _dt
import getpass
import os
import platform
import time
from pathlib import Path
from typing import Any

from .context import TaskContext


def sysvar(name: str) -> Any:
    """A360 System 변수 대응 ($System:Date$ 등)."""
    ctx = TaskContext.current()
    n = name.lower()
    now = _dt.datetime.now()
    table = {
        "date": now,
        "year": now.year, "month": now.month, "day": now.day,
        "hour": now.hour, "minute": now.minute, "second": now.second,
        "aataskname": ctx.task_name,
        "machine": platform.node(),
        "username": getpass.getuser(),
        "os": platform.platform(),
        "aacrurl": os.environ.get("A360_CONTROL_ROOM_URL", ""),
    }
    if n not in table:
        raise NotImplementedError(f"System 변수 '{name}'는 아직 대응되지 않았습니다")
    return table[n]


def to_number(value: Any) -> float | int:
    """A360 Number 대응. 정수면 int, 아니면 float."""
    if isinstance(value, (int, float)):
        return value
    s = str(value).strip().replace(",", "")
    f = float(s)
    return int(f) if f.is_integer() and "." not in s else f


def to_str(value: Any) -> str:
    """A360의 문자열 변환 규칙과 비슷하게: 정수형 float는 소수점 없이."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, _dt.datetime):
        return value.isoformat(sep=" ", timespec="seconds")
    return "" if value is None else str(value)


def delay(amount: float, unit: str = "SECONDS") -> None:
    secs = float(amount) / 1000 if unit.upper().startswith("MILLI") else float(amount)
    time.sleep(secs)


def file_path(value: str) -> Path:
    """A360 FILE 값 ('file://C:/a/b.txt')을 Path로."""
    return Path(value[7:] if value.lower().startswith("file://") else value)


def message_box(title: str, content: Any) -> None:
    """무인 실행에서는 메시지 박스를 띄우지 않고 로그로 남긴다."""
    TaskContext.current().log.info("message_box", title=title, content=to_str(content))


def unsupported_condition(name: str, detail: str = "") -> bool:
    """변환기가 옮기지 못한 A360 조건. 잘못된 분기로 조용히 진행하지 않도록 바로 실패시킨다."""
    raise NotImplementedError(f"변환되지 않은 조건: {name} {detail}")
