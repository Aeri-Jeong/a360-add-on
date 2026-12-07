import ast
import json
from pathlib import Path

import pytest

from a360convert.generate import convert_bot, convert_file

SAMPLES = Path(__file__).parent / "samples"


def _bot(nodes, variables=()):
    return {"nodes": nodes, "variables": list(variables)}


def _n(pkg, cmd, attrs=None, **extra):
    node = {"packageName": pkg, "commandName": cmd,
            "attributes": [{"name": k, "value": v} for k, v in (attrs or {}).items()]}
    node.update(extra)
    return node


@pytest.mark.parametrize("name", [p.name for p in sorted(SAMPLES.glob("*.json"))])
def test_public_samples_produce_valid_python(name, tmp_path):
    report = convert_file(SAMPLES / name, tmp_path)
    assert report["syntax_ok"], report.get("syntax_error")
    ast.parse((tmp_path / "main.py").read_text(encoding="utf-8"))
    assert report["coverage_pct"] >= 90
    saved = json.loads((tmp_path / "conversion_report.json").read_text(encoding="utf-8"))
    assert saved["total_actions"] == report["total_actions"]


def test_unsupported_action_fails_loudly_not_silently():
    code, report, _ = convert_bot(_bot([_n("Excel_MS", "OpenSpreadsheet", {"path": {"type": "STRING", "string": "a.xlsx"}})]))
    assert report["unsupported"] == {"Excel_MS.OpenSpreadsheet": 1}
    assert "raise NotImplementedError('Excel_MS.OpenSpreadsheet')" in code
    assert "TODO(convert)" in code and "a.xlsx" in code
    assert report["syntax_ok"]


def test_unsupported_condition_raises_at_runtime():
    cond = {"name": "condition", "attributes": [], "value": {"type": "CONDITIONAL", "conditionalName": "windowExists", "packageName": "Window"}}
    node = {"packageName": "If", "commandName": "if", "attributes": [cond], "children": []}
    code, report, _ = convert_bot(_bot([node]))
    assert "compat.unsupported_condition('Window.windowExists'" in code
    assert report["syntax_ok"] and report["unsupported"]


def test_if_else_try_catch_and_io_variables():
    cond = {"name": "condition", "value": {"type": "CONDITIONAL", "conditionalName": "stringVariable", "packageName": "String"},
            "attributes": [{"name": "variable", "value": {"type": "STRING", "expression": "$sIn$"}},
                           {"name": "operator", "value": {"type": "STRING", "string": "EQ"}},
                           {"name": "value", "value": {"type": "STRING", "string": "x"}}]}
    assign = lambda v: _n("String", "assign", {"sourceString": {"type": "STRING", "string": v}},
                          returnTo={"type": "VARIABLE", "variableName": "sOut"})
    if_node = {"packageName": "If", "commandName": "if", "attributes": [cond], "children": [assign("yes")],
               "branches": [{"packageName": "If", "commandName": "else", "children": [assign("no")]}]}
    try_node = {"packageName": "ErrorHandler", "commandName": "try", "children": [if_node],
                "branches": [{"packageName": "ErrorHandler", "commandName": "catch", "attributes": [], "children": [assign("err")]}]}
    variables = [{"name": "sIn", "type": "STRING", "input": True, "output": False},
                 {"name": "sOut", "type": "STRING", "input": False, "output": True}]
    code, report, _ = convert_bot(_bot([try_node], variables))
    assert report["coverage_pct"] == 100.0
    ns: dict = {}
    # a360kit 없이 로직만 검증: 데코레이터와 ctx를 대체
    src = code.replace("from a360kit import task", "task = lambda f: f")
    exec(compile(src, "gen", "exec"), ns)
    assert ns["run"](None, {"sIn": "x"}) == {"sOut": "yes"}
    assert ns["run"](None, {"sIn": "y"}) == {"sOut": "no"}


def test_disabled_action_is_skipped():
    code, report, _ = convert_bot(_bot([_n("Delay", "delay", {}, disabled=True)]))
    assert report["total_actions"] == 0 and "비활성" in code


def test_wait_visible_and_select_value_become_screen_checks():
    uwa = "Universal Web Automation"
    wait = _n(uwa, "Wait", {"waitType": {"type": "STRING", "string": "element_visible"},
                            "selectorType": {"type": "STRING", "string": "css"},
                            "condition": {"type": "STRING", "string": "#result"},
                            "seconds": {"type": "NUMBER", "number": "10"}})
    sel = _n(uwa, "SelectDropdown", {"mode": {"type": "STRING", "string": "value"},
                                     "selectorType": {"type": "STRING", "string": "css"},
                                     "selectorValue": {"type": "STRING", "string": "#company"},
                                     "option": {"type": "STRING", "string": "C01"}})
    code, report, _ = convert_bot(_bot([wait, sel]))
    assert ".expect(visible='css=' + '#result'" in code
    assert ".expect(value=('css=' + '#company', compat.to_str('C01')))" in code
    assert report["syntax_ok"] and report["coverage_pct"] == 100.0
