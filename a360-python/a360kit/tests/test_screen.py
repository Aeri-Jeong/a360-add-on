"""잘못된 화면 조기 발견(page.expect)과 마지막 성공 실행 비교 (실행 중 LLM 없음).

상황: 2단계에서 메뉴를 잘못 골라 엉뚱한 화면으로 들어갔는데 오류는 4단계에서 난다.
- expect를 넣으면 2단계에서 바로 ScreenMismatchError로 멈춘다
- expect가 없어도, 실패 진단이 성공 실행과 비교해 2단계부터 어긋났다고 짚는다
"""
import json
from pathlib import Path

import pytest

from a360kit import diagnose
from a360kit.runner import execute

MENU = """<html><head><title>업무 메뉴</title></head><body>
<a href="invoice.html">청구서 조회</a> <a href="register.html">청구서 등록</a></body></html>"""
INVOICE = """<html><head><title>청구서 조회</title></head><body><input id="q">
<button id="search" onclick="document.getElementById('result').textContent='3건'">조회</button>
<div id="result"></div></body></html>"""
REGISTER = """<html><head><title>청구서 등록</title></head><body><input id="q">
<button id="save">저장</button></body></html>"""

TASK = '''from a360kit import task, step, web

@task
def run(ctx, inputs):
    page = web.open(ctx, inputs["url"], trace=False)
    with step("메뉴 화면"):
        page.locate("text=청구서 조회").wait_for()
    with step("메뉴 선택"):
        page.click("text=" + inputs["menu"])
        if inputs.get("check"):
            page.expect(url="invoice", title="청구서 조회")
    with step("조회 조건 입력"):
        page.fill("#q", "2026-11")
    with step("조회"):
        page.locate("#search").click(timeout=800)
        return {"result": page.text("#result")}
'''


@pytest.fixture()
def site(tmp_path, monkeypatch):
    pytest.importorskip("playwright.sync_api")
    monkeypatch.setenv("A360KIT_HEADLESS", "1")
    d = tmp_path / "site"
    d.mkdir()
    for name, html in (("menu.html", MENU), ("invoice.html", INVOICE), ("register.html", REGISTER)):
        (d / name).write_text(html, encoding="utf-8")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.py").write_text(TASK, encoding="utf-8")
    return tmp_path, (d / "menu.html").as_uri()


def _run(tmp, url, name, **inputs):
    rd = tmp / "runs" / name
    rd.mkdir(parents=True)
    (rd / "in.json").write_text(json.dumps({"run_id": name, "inputs": {"url": url, **inputs},
                                            "artifacts_dir": str(rd / "artifacts")}), encoding="utf-8")
    code = execute(tmp / "src" / "main.py", rd / "in.json", rd / "output.json")
    return rd, code, json.loads((rd / "output.json").read_text(encoding="utf-8"))


def test_steps_record_screen(site):
    tmp, url = site
    _, code, out = _run(tmp, url, "ok", menu="청구서 조회")
    assert code == 0 and out["result"] == {"result": "3건"}
    pick = out["steps"][1]
    assert pick["name"] == "메뉴 선택" and pick["screen"]["web"]["title"] == "청구서 조회"
    assert pick["screen"]["web"]["url"].endswith("invoice.html")


def test_expect_stops_at_the_wrong_step(site):
    tmp, url = site
    _, code, out = _run(tmp, url, "chk", menu="청구서 등록", check=True)
    assert code == 1
    err = out["error"]
    assert err["type"] == "ScreenMismatchError" and err["step"] == "메뉴 선택"
    assert "청구서 등록" in err["message"]  # 실제 화면 제목이 메시지에 들어감


def test_diagnosis_points_to_first_divergent_step(site):
    tmp, url = site
    _, _, good = _run(tmp, url, "good", menu="청구서 조회")
    rd, code, bad = _run(tmp, url, "bad", menu="청구서 등록")
    assert code == 1 and bad["error"]["step"] == "조회"          # 오류는 4단계에서 난다
    (rd / "baseline.json").write_text(json.dumps({"run_id": "good", "tag": "release/0.1.0", "steps": good["steps"]}),
                                      encoding="utf-8")
    res = diagnose.diagnose(rd, tmp / "src", client=None)
    assert res["hint"]["category"] == "wrong_screen"
    assert "'메뉴 선택' 단계부터" in res["hint"]["hint"]
    bundle = json.loads((rd / "diagnosis" / "bundle.json").read_text(encoding="utf-8"))
    first = bundle["divergence"]["first_divergence"]
    assert first["step"] == "메뉴 선택" and {d["what"] for d in first["diffs"]} >= {"web.title"}
    md = (rd / "diagnosis" / "diagnosis.md").read_text(encoding="utf-8")
    assert "마지막 성공 실행과 비교" in md


def test_compare_without_divergence():
    steps = [{"name": "a", "status": "success", "elapsed_ms": 10, "screen": {"web": {"url": "http://x/a?id=1", "title": "A"}}},
             {"name": "b", "status": "failed", "elapsed_ms": 10}]
    base = {"steps": [{"name": "a", "status": "success", "elapsed_ms": 10, "screen": {"web": {"url": "http://x/a?id=9", "title": "A"}}},
                      {"name": "b", "status": "success", "elapsed_ms": 10}]}
    res = diagnose.compare_with_baseline(steps, base)
    assert res["first_divergence"] is None and "실패한 단계 안" in res["summary"]  # 주소의 ?조건 차이는 무시
