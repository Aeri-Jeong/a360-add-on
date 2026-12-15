"""LLM이 시연 전체로 코드를 쓰고(초안), TEST 실행에서 실패한 단계만 고치는 흐름 TEST."""
import json
import re
import shutil
import threading

import pytest

from a360studio import author, codegen, recording

from test_studio import _el  # noqa: E402


def _builder():
    u = "https://erp.example.internal/login.do"
    ev = [{"kind": "nav", "url": u, "t": 0},
          {"kind": "input", "el": _el(id="uid", css="#uid"), "value": "hong", "url": u, "t": 1},
          {"kind": "input", "el": _el(id="pw", css="#pw", type="password", input_type="password"), "secret": True, "value": None, "url": u, "t": 2},
          {"kind": "input", "el": _el(id="cust", css="#cust", label="거래처"), "value": "삼성상사", "url": u, "t": 3},
          {"kind": "click", "el": _el(tag="button", role="button", text="조회", css="#q", input_type=""), "url": u, "t": 4}]
    return recording.build(ev, "ERP")


def test_draft_prompt_has_no_recorded_values(tmp_path):
    b = _builder()
    codegen.write_task(b, tmp_path / "t")
    code = (tmp_path / "t" / "main.py").read_text(encoding="utf-8")
    p = author.draft_prompt("거래처별로 조회", b, code, "ERP")
    assert "hong" not in p and "삼성상사" not in p
    assert "inputs['cust']" in p and "ctx.secret().password" in p and "ERP.login.조회" in p


def test_parse_and_validate(tmp_path):
    a = author.parse_code_answer('설명 {"code": "x = 1", "notes": "n"}')
    assert a["code"] == "x = 1\n" and a["new_selectors"] == {}
    assert author.parse_code_answer("```python\nprint(1)\n```")["code"] == "print(1)\n"
    with pytest.raises(ValueError):
        author.parse_code_answer("모르겠습니다")
    b = _builder()
    task = tmp_path / "t"
    codegen.write_task(b, task)
    good = (task / "main.py").read_text(encoding="utf-8")
    errs, _ = author.validate(good, set(b.selectors), task, "ERP")
    assert errs == []
    errs, _ = author.validate(good.replace("ERP.login.조회", "ERP.login.nope"), set(b.selectors), task, "ERP")
    assert any("ERP.login.nope" in e for e in errs)
    errs, _ = author.validate("import os\n" + good + "\nos.system('x')\n", set(b.selectors), task, "ERP")
    if shutil.which("python") and _has_yaml():
        assert any("os.system" in e for e in errs)
    errs, _ = author.validate("def run(ctx, inputs):\n    return {}\n", set(), task, "ERP")
    assert any("@task" in e for e in errs)


def _has_yaml():
    try:
        import yaml  # noqa: F401
        return True
    except ImportError:
        return False


# ---- 앱에서 끝까지 ------------------------------------------------------------------
pytest.importorskip("playwright")

from test_app import _shot, ui  # noqa: E402,F401
from test_studio import shop_url  # noqa: E402,F401

from a360studio.engine import Engine  # noqa: E402
from a360studio.server import make_server  # noqa: E402

DRAFT_BAD_KEY = '''from pathlib import Path
from a360kit import step, task, web
from a360kit.selectors import FileSelectorProvider

START_URL = "{url}"


@task
def run(ctx, inputs):
    selectors = FileSelectorProvider(Path(__file__).with_name("selectors.json"))
    with step("브라우저 열기"):
        page = web.open(ctx, START_URL, selectors=selectors)
    with step("1. 로그인"):
        page.fill("SHOP.index.user-name", ctx.secret("SHOP").user)
        page.fill("SHOP.index.password", ctx.secret("SHOP").password)
        page.click("SHOP.index.login-button")
        page.expect(url="/inventory.html", text="{title}")
    with step("2. 정렬"):
        page.locate("SHOP.inventory.product_sort_container").select_option(label=inputs["product_sort_container"])
    with step("3. 결과 읽기"):
        heading = {heading}
    return {{"heading": heading}}
'''


class AuthorLLM:
    """초안 1: 없는 셀렉터 키 -> 검사에서 막혀 자동으로 다시 묻는다. 초안 2: 화면 글자 확인이 틀림 -> TEST 실패 -> 고치기."""

    label = "TEST용 LLM"

    def __init__(self, url):
        self.url, self.calls = url, []

    def ask(self, system, prompt):
        self.calls.append(prompt)
        if "실패한 단계:" in prompt:
            m = re.search(r'\[(\d+)\] [^\n]*"Products"', prompt)
            assert m, "실패 화면 요소 목록에 Products가 있어야 함"
            code = DRAFT_BAD_KEY.format(url=self.url, title="Products", heading='page.text("SHOP.inventory.title")')
            return json.dumps({"code": code, "notes": "화면 제목 글자를 고쳤습니다", "new_selectors": {"SHOP.inventory.title": int(m.group(1))}},
                              ensure_ascii=False)
        if "셀렉터 목록에 없는 키" in prompt:
            code = DRAFT_BAD_KEY.format(url=self.url, title="Produkte", heading='"?"')
            return json.dumps({"code": code, "notes": "초안", "questions": ["정렬 기준은 매번 같나요?"]}, ensure_ascii=False)
        code = DRAFT_BAD_KEY.format(url=self.url, title="Produkte", heading='page.text("SHOP.inventory.nope")')
        return "초안입니다\n" + json.dumps({"code": code, "notes": "초안"}, ensure_ascii=False)


def test_draft_then_repair_in_app(monkeypatch, tmp_path, shop_url, ui):  # noqa: F811
    monkeypatch.setenv("A360KIT_HEADLESS", "1")
    monkeypatch.setenv("HOME", str(tmp_path))
    llm = AuthorLLM(shop_url + "/index.html")
    eng = Engine(headless=True, brain_factory=lambda: llm)
    srv, token = make_server(eng)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        page = ui
        page.goto(f"http://127.0.0.1:{srv.server_address[1]}/")
        page.fill("input[name=name]", "초안 TEST")
        page.fill("input[name=url]", shop_url + "/index.html")
        page.fill("input[name=system]", "SHOP")
        page.fill("input[name=out]", str(tmp_path / "task"))
        page.click(".mode[data-mode=record]")
        page.wait_for_selector("#panelRecord:not([hidden])")
        eng.wait_idle()

        def demo(e):
            p = e.session.page
            p.fill("#user-name", "standard_user")
            p.fill("#password", "secret_sauce")
            p.click("#login-button")
            e.session.settle()
            p.wait_for_selector(".inventory_item")
            p.select_option(".product_sort_container", "hilo")

        eng.call(demo)
        page.wait_for_function("document.querySelectorAll('#stepList > li').length === 4")
        page.click("#btnRecDone")
        page.wait_for_selector("#viewResult:not([hidden])")

        # 초안: 첫 답은 없는 키 -> 자동으로 다시 물음 -> 두 번째 답이 제안으로 보인다
        page.click("#btnToTest")  # 3. 단계별 설정 -> 4. TEST 실행
        page.wait_for_selector("#btnTest", state="visible")
        page.fill("#taskDesc", "로그인하고 정렬한 뒤 화면 제목을 돌려준다")
        page.click("#btnDraft")
        page.wait_for_selector("#propBox:not([hidden])", timeout=60000)
        assert len(llm.calls) == 2 and "SHOP.inventory.nope" in llm.calls[1]
        assert "standard_user" not in "".join(llm.calls) and "secret_sauce" not in "".join(llm.calls)
        assert "정렬 기준은 매번 같나요?" in page.inner_text("#propQs")
        assert "Produkte" in page.inner_text("#propView")  # 바뀐 부분 보기
        _shot(page, tmp_path, "8_draft")
        page.fill("#testSecrets input[data-f=user]", "standard_user")
        page.fill("#testSecrets input[data-f=password]", "secret_sauce")
        page.click("#btnApply")  # 적용하고 TEST 실행
        page.wait_for_selector("#btnRepair:not([hidden])", timeout=120000)
        assert "실패 · 1. 로그인" in page.inner_text("#testList")
        assert list((tmp_path / "task" / ".studio" / "history").glob("main_*.py"))  # 이전 코드 보관

        # 실패한 단계 고치기: 실패 순간 화면 요소를 보고 새 셀렉터까지 만든다
        page.click("#btnRepair")
        page.wait_for_selector("#propBox:not([hidden])", timeout=60000)
        assert "새 셀렉터: SHOP.inventory.title" in page.inner_text("#propWarns")
        _shot(page, tmp_path, "9_repair")
        page.click("#btnApply")
        page.wait_for_function("document.querySelector('#testList').textContent.includes('TEST 실행 성공')", timeout=120000)
        sel = json.loads((tmp_path / "task" / "selectors.json").read_text(encoding="utf-8"))
        assert "SHOP.inventory.title" in sel and sel["SHOP.inventory.title"]["fingerprint"]["text"] == "Products"
        out = json.loads((tmp_path / "task" / ".studio" / "test_output.json").read_text(encoding="utf-8"))
        assert out["result"] == {"heading": "Products"}
        _shot(page, tmp_path, "10_repaired")
    finally:
        srv.shutdown()
        eng.stop()
