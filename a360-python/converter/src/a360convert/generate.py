"""bot JSON 하나를 a360kit 과제 main.py로 만든다."""
from __future__ import annotations

import ast
import json
from pathlib import Path
from typing import Any

from .convert import Emitter
from .expr import pyname

_DEFAULTS = {"STRING": "''", "NUMBER": "0", "BOOLEAN": "False", "LIST": "[]", "DICTIONARY": "{}",
             "DATETIME": "None", "ANY": "None", "RECORD": "[]", "TABLE": "[]", "FILE": "None"}


def _default(e: Emitter, var: dict[str, Any]) -> str:
    dv = var.get("defaultValue")
    if dv and any(k in dv for k in ("string", "number", "boolean", "expression", "list", "dictionary")):
        try:
            return e.x.value(dv)
        except Exception:
            pass
    return _DEFAULTS.get(var.get("type", ""), "None")


def convert_bot(bot: dict[str, Any], name: str = "bot", system: str | None = None) -> tuple[str, dict[str, Any], list[dict]]:
    e = Emitter(bot)
    e.system = system  # type: ignore[attr-defined]  셀렉터 키의 시스템 이름 (예: ERP)
    e.recorder_targets = []  # type: ignore[attr-defined]
    body_start = len(e.lines)
    e.block(bot.get("nodes", []), 2)  # try 블록 안
    body = e.lines[body_start:]
    e.lines = []

    variables = bot.get("variables", [])
    inputs = [v for v in variables if v.get("input")]
    outputs = [v for v in variables if v.get("output")]
    others = [v for v in variables if not v.get("input")]

    kit = sorted({"task"} | ({"step", "BusinessError"} & e.imports) | ({"web", "compat"} & e.imports))
    std = sorted({"json", "datetime"} & e.imports)
    head = [f'"""A360 bot \'{name}\'에서 자동 변환된 과제 (a360convert).',
            "",
            "검토 포인트: '# TODO(convert)' 표시와 NotImplementedError가 남은 곳은 수동으로 옮겨야 한다.",
            '"""']
    head += [f"import {m}" for m in std]
    head.append(f"from a360kit import {', '.join(kit)}")
    head += ["", "", "@task", "def run(ctx, inputs):"]
    out = list(head)
    out.append("    # ---- 입력 변수 (A360 input) ----")
    for v in inputs:
        out.append(f"    {pyname(v['name'])} = inputs.get({v['name']!r}, {_default(e, v)})")
    out.append("    # ---- 내부/출력 변수 ----")
    for v in others:
        out.append(f"    {pyname(v['name'])} = {_default(e, v)}")
    if "web" in e.imports:
        out.append("    _browsers = {}")
    if "json" in e.imports:
        out.append("    _json_sessions = {}")
    out.append("    try:")
    out += body or ["        pass"]
    out.append("    finally:")
    out.append("        pass")
    out.append("    # ---- 출력 변수 (A360 output) ----")
    out.append("    return {" + ", ".join(f"{v['name']!r}: {pyname(v['name'])}" for v in outputs) + "}")
    code = "\n".join(out) + "\n"
    report = e.report.to_dict()
    try:
        ast.parse(code)
        report["syntax_ok"] = True
    except SyntaxError as exc:
        report["syntax_ok"] = False
        report["syntax_error"] = f"{exc.msg} (line {exc.lineno})"
    report["recorder_targets"] = len(e.recorder_targets)  # type: ignore[attr-defined]
    return code, report, e.recorder_targets  # type: ignore[attr-defined]


def convert_file(src: Path, out_dir: Path, system: str | None = None) -> dict[str, Any]:
    bot = json.loads(Path(src).read_text(encoding="utf-8"))
    if "nodes" not in bot:
        raise ValueError(f"taskbot JSON이 아닙니다 (nodes 없음): {src}")
    code, report, targets = convert_bot(bot, Path(src).stem, system)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "main.py").write_text(code, encoding="utf-8")
    if targets:
        # 키는 저장소 형식(시스템.화면.요소), 지문은 a360kit.healing 형식. import_selectors에 그대로 넣을 수 있다
        sel = {t["key"]: {"candidates": t["candidates"], "fingerprint": t["fingerprint"],
                          "meta": {"uid": t["uid"], "kind": t["kind"], "action": t["action"]}}
               for t in targets}
        (out_dir / "selectors.json").write_text(json.dumps(sel, ensure_ascii=False, indent=2), encoding="utf-8")
    report["source"] = str(src)
    (out_dir / "conversion_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report
