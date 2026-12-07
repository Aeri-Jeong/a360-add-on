"""JSON Lines 구조화 로그. 사람이 읽기보다 LLM과 진단 도구가 읽기 쉬운 형태를 우선한다."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any, TextIO


class JsonLogger:
    def __init__(self, path: Path | None, run_id: str, echo: TextIO | None = sys.stderr):
        self.path = path
        self.run_id = run_id
        self.echo = echo
        self._fh = open(path, "a", encoding="utf-8") if path else None

    def _write(self, level: str, event: str, **fields: Any) -> None:
        rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "run_id": self.run_id,
               "level": level, "event": event, **fields}
        line = json.dumps(rec, ensure_ascii=False, default=str)
        if self._fh:
            self._fh.write(line + "\n")
            self._fh.flush()
        if self.echo:
            print(line, file=self.echo)

    def info(self, event: str, **fields: Any) -> None:
        self._write("INFO", event, **fields)

    def warning(self, event: str, **fields: Any) -> None:
        self._write("WARN", event, **fields)

    def error(self, event: str, **fields: Any) -> None:
        self._write("ERROR", event, **fields)

    def close(self) -> None:
        if self._fh:
            self._fh.close()
            self._fh = None
