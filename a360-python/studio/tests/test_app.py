"""앱 TEST: 엔진 + 앱 서버를 띄우고, 실제 브라우저로 앱 화면을 눌러 과제를 끝까지 만든다.

업무 화면 브라우저(엔진)와 앱 화면 브라우저(사람 역할)를 각각 띄운다. 둘 다 창 없이(headless) 돈다.
"""
import json
import threading
import time
import urllib.request

import pytest

pytest.importorskip("playwright")

from test_studio import SHOP, FakeLLM, shop_url  # noqa: E402,F401

from a360studio.engine import Engine  # noqa: E402
from a360studio.server import make_server  # noqa: E402


@pytest.fixture
def app(monkeypatch, tmp_path):
    monkeypatch.setenv("A360KIT_HEADLESS", "1")
    monkeypatch.setenv("HOME", str(tmp_path))
    llm = FakeLLM()
    eng = Engine(headless=True, brain_factory=lambda: llm)
    srv, token = make_server(eng)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield {"url": f"http://127.0.0.1:{srv.server_address[1]}/", "token": token, "engine": eng, "llm": llm}
    srv.shutdown()
    eng.stop()


def _get(app, path, token=None):
    req = urllib.request.Request(app["url"].rstrip("/") + path, headers={"X-Studio-Token": token or app["token"]})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())


def test_api_needs_token(app):
    with pytest.raises(urllib.error.HTTPError) as e:
        _get(app, "/api/state", token="wrong")
    assert e.value.code == 403
    assert _get(app, "/api/state")["phase"] == "idle"


@pytest.fixture
def ui():
    from playwright.sync_api import sync_playwright
    import os

    pw = sync_playwright().start()
    opts = {"headless": True}
    if os.environ.get("A360KIT_BROWSER_EXECUTABLE"):
        opts["executable_path"] = os.environ["A360KIT_BROWSER_EXECUTABLE"]
    br = pw.chromium.launch(**opts)
    page = br.new_page(viewport={"width": 1400, "height": 900})
    yield page
    br.close()
    pw.stop()


def _shot(page, tmp_path, name):
    page.screenshot(path=str(tmp_path / f"{name}.png"))


def test_guide_in_app(app, ui, shop_url, tmp_path):
    page = ui
    page.goto(app["url"])
    page.fill("input[name=name]", "쇼핑몰 TEST")
    page.fill("input[name=url]", shop_url + "/index.html")
    page.fill("input[name=system]", "SHOP")
    page.fill("input[name=out]", str(tmp_path / "task"))
    _shot(page, tmp_path, "1_home")
    page.click(".mode[data-mode=guide]")
    page.wait_for_selector("#panelGuide:not([hidden])")
    page.wait_for_function("document.getElementById('scrTitle').textContent === 'Swag Labs'")

    # 1단계: 말로 지시 -> 계획 -> 값 넣기 -> 실행 -> 맞음
    page.fill("#askText", "로그인해줘")
    page.click("#btnAsk")
    page.wait_for_selector("#cardPlan:not([hidden])")
    needs = page.locator("#planNeeds input")
    assert needs.count() == 2 and needs.nth(1).get_attribute("type") == "password"
    needs.nth(0).fill("standard_user")
    needs.nth(1).fill("secret_sauce")
    _shot(page, tmp_path, "2_plan")
    page.click("#btnRun")
    page.wait_for_selector("#cardConfirm:not([hidden])")
    page.wait_for_function("document.getElementById('scrUrl').textContent.endsWith('/inventory.html')")
    _shot(page, tmp_path, "3_confirm")
    page.click("#btnYes")
    page.wait_for_function("document.querySelectorAll('#stepList > li').length === 1")

    # 2단계: 화면 요소 목록에서 직접 고르기 (LLM 없이)
    page.click("#elBox > summary")
    page.click("#btnEls")
    page.wait_for_selector("#elList input[data-val]")
    page.fill("#elFilter", "선택상자")
    page.locator("#elList input[data-val]").first.fill("Price (high to low)")
    page.locator("#elList button[data-act=select]").first.click()
    page.wait_for_selector("#cardPlan:not([hidden])")
    page.click("#btnRun")
    page.wait_for_selector("#cardConfirm:not([hidden])")
    page.fill("#stepName", "가격 높은 순 정렬")
    page.click("#btnYes")
    page.wait_for_function("document.querySelectorAll('#stepList > li').length === 2")

    # 3단계: 틀린 단계는 버린다
    page.fill("#askText", "첫 상품 담아")
    page.click("#btnAsk")
    page.wait_for_selector("#cardPlan:not([hidden])")
    page.click("#btnRun")
    page.wait_for_selector("#cardConfirm:not([hidden])")
    page.click("#btnNo")
    page.wait_for_selector("#cardConfirm", state="hidden")
    time.sleep(0.5)
    assert page.locator("#stepList > li").count() == 2
    _shot(page, tmp_path, "4_steps")

    # 코드 만들기 -> 결과 화면 -> TEST 실행
    page.click("#btnSave")
    page.wait_for_selector("#viewResult:not([hidden])")
    code = page.text_content("#fileView")
    assert "with step('2. 가격 높은 순 정렬')" in code and "secret_sauce" not in code and "Add_to_cart" not in code
    page.click("#btnToTest")  # 3. 단계별 설정 -> 4. TEST 실행
    page.wait_for_selector("#btnTest", state="visible")
    page.fill("#testSecrets input[data-f=user]", "standard_user")
    page.fill("#testSecrets input[data-f=password]", "secret_sauce")
    page.click("#btnTest")
    page.wait_for_selector("#testList li", timeout=120000)
    page.wait_for_function("document.querySelector('#testList').textContent.includes('TEST 실행')", timeout=120000)
    _shot(page, tmp_path, "5_result")
    assert "TEST 실행 성공" in page.inner_text("#testList"), page.inner_text("#testList")
    assert "secret_sauce" not in json.dumps(_get(app, "/api/state"), ensure_ascii=False)


def test_record_in_app(app, ui, shop_url, tmp_path):
    page = ui
    page.goto(app["url"])
    page.fill("input[name=name]", "녹화 TEST")
    page.fill("input[name=url]", shop_url + "/index.html")
    page.fill("input[name=system]", "SHOP")
    page.fill("input[name=out]", str(tmp_path / "rec"))
    page.click(".mode[data-mode=record]")
    page.wait_for_selector("#panelRecord:not([hidden])")
    app["engine"].wait_idle()

    def demo(e):  # 사람이 업무 브라우저에서 하는 조작 (엔진 스레드에서 실행해야 함)
        p = e.session.page
        p.fill("#user-name", "standard_user")
        p.fill("#password", "secret_sauce")
        p.click("#login-button")
        e.session.settle()
        p.wait_for_selector(".inventory_item")
        p.select_option(".product_sort_container", "hilo")

    app["engine"].call(demo)
    page.wait_for_function("document.querySelectorAll('#stepList > li').length === 4")
    _shot(page, tmp_path, "6_record")
    assert "(비밀번호)" in page.inner_text("#stepList")
    page.click("#btnRecDone")
    page.wait_for_selector("#viewResult:not([hidden])")
    assert "ctx.secret('SHOP').password" in page.text_content("#fileView")
    assert (tmp_path / "rec" / "pyrunner_run.py").exists()


def test_paste_flow_and_settings(monkeypatch, tmp_path, shop_url, ui):
    """자동 연결되는 LLM이 없을 때: 질문을 화면에 보여 주고, 붙여 넣은 답으로 계획을 만든다."""
    from a360studio.engine import UiPaste

    monkeypatch.setenv("A360KIT_HEADLESS", "1")
    monkeypatch.setenv("HOME", str(tmp_path))
    eng = Engine(headless=True, brain_factory=UiPaste)
    srv, token = make_server(eng)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        page = ui
        page.goto(f"http://127.0.0.1:{srv.server_address[1]}/")
        page.fill("input[name=name]", "붙여넣기")
        page.fill("input[name=url]", shop_url + "/index.html")
        page.fill("input[name=out]", str(tmp_path / "p"))
        page.click(".mode[data-mode=guide]")
        page.wait_for_selector("#panelGuide:not([hidden])")
        page.fill("#askText", "로그인 버튼 눌러줘")
        page.click("#btnAsk")
        page.wait_for_selector("#cardPaste:not([hidden])")
        q = page.input_value("#pasteQ")
        assert "사람의 지시: 로그인 버튼 눌러줘" in q and '[2] 버튼 "Login"' in q
        page.fill("#pasteA", '여기 답입니다 {"say": "로그인 버튼", "actions": [{"do": "click", "el": 2}]}')
        page.click("#btnPasteSend")
        page.wait_for_selector("#cardPlan:not([hidden])")
        assert "Login" in page.inner_text("#planList")
        # LLM 설정 창: 저장하면 사용자 폴더에 설정 파일이 생기고, 토큰 값 칸은 없다
        page.click("#btnSettings")
        page.wait_for_selector("#dlgSettings[open]")
        page.fill("input[name='api.base_url']", "http://127.0.0.1:9/v1")
        page.fill("input[name='api.model']", "m")
        page.click("#btnCfgSave")
        page.wait_for_selector("#checkOut .bad", timeout=60000)
        page.screenshot(path=str(tmp_path / "7_settings.png"))
        saved = json.loads((tmp_path / ".a360studio.json").read_text(encoding="utf-8"))
        assert saved["api"] == {"base_url": "http://127.0.0.1:9/v1", "model": "m"}
    finally:
        srv.shutdown()
        eng.stop()
