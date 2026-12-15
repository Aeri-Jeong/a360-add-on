"""여러 대상(사이트 + 데스크톱 프로그램)을 섞은 과제 TEST. 실제 Windows 화면 대신 가짜 프로그램(fake_desktop)을 쓴다.

여기서 확인하는 것: 대상 여러 개의 녹화 -> 코드와 셀렉터, 말로 지시하기에서 대상 바꾸기, LLM 초안/고치기 질문,
만들어진 코드가 a360kit(web + desktop)으로 끝까지 도는 것.
실제 UI Automation 조작(UiaBackend)은 사내 Windows PC에서만 확인할 수 있다.
"""
import functools
import http.server
import json
import re
import threading

import pytest

from a360kit import desktop as kit_desktop
from a360kit.runner import execute

from a360studio import author, desk, recording
from a360studio.engine import Engine
from a360studio.session import clean_targets

from fake_desktop import LOGIN, VOUCHER, FakeApp, FakeDesktop, FakeSpec
from test_studio import SHOP

ACC_PATH = r"C:\Program Files\Acc\acc.exe"


@pytest.fixture
def eng(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("A360KIT_HEADLESS", "1")
    fake = FakeDesktop()
    e = Engine(headless=True, desktop_factory=lambda: fake, brain_factory=lambda: GuideLLM())
    e.fake = fake
    yield e
    e.stop()


def _serve():
    h = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(SHOP))
    h.log_message = lambda *a: None
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), h)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


@pytest.fixture
def sites():
    a, b = _serve(), _serve()
    yield a[1], b[1]
    a[0].shutdown(); b[0].shutdown()


def _run_generated(task, monkeypatch, tmp_path, secrets=None, inputs=None):
    """만들어진 main.py를 a360kit 실행기로 돌린다. desktop.attach만 가짜 프로그램에 붙게 바꾼다 (웹은 실제 브라우저)."""
    apps: dict[str, FakeApp] = {}
    calls = []

    def attach(ctx, *, path=None, title_re=None, selectors=None, **kw):
        calls.append((path, title_re))
        spec = FakeSpec(apps.setdefault(path, FakeApp()), title_re)
        spec.wait("visible")
        win = kit_desktop.Window(ctx, spec, selectors)
        ctx.add_capturer(lambda c, step: [win.dump(c.artifact_path("fail_x_controls.txt"))])
        return win

    monkeypatch.setattr(kit_desktop, "attach", attach)
    sample = json.loads((task / "input.sample.json").read_text(encoding="utf-8"))
    if secrets:
        sample["secrets"] = secrets
    if inputs:
        sample["inputs"].update(inputs)
    sample["artifacts_dir"] = str(tmp_path / "art")
    inp, out = tmp_path / "in.json", tmp_path / "out.json"
    inp.write_text(json.dumps(sample, ensure_ascii=False), encoding="utf-8")
    execute(task / "main.py", inp, out)
    return json.loads(out.read_text(encoding="utf-8")), apps.get(ACC_PATH), calls


def test_facts_and_candidates():
    f = desk.make_facts("Edit", "비밀번호", "txtPw", "Edit", password=True, index=1)
    assert f["tag"] == "input" and f["input_type"] == "password" and f["type"] == "password" and f["id"] == "txtPw"
    c = [json.loads(x["value"]) for x in desk.uia_candidates(f)]
    # 입력칸은 이름(title) 후보를 만들지 않는다: pywinauto는 입력칸의 title을 '들어 있는 값'과 비교한다
    assert c == [{"auto_id": "txtPw", "control_type": "Edit"},
                 {"class_name": "Edit", "control_type": "Edit", "found_index": 1}]
    b = [json.loads(x["value"]) for x in desk.uia_candidates(desk.make_facts("Button", "저장 ", "", "Button", index=2))]
    assert b[0] == {"title": "저장 ", "control_type": "Button"}  # 이름은 글자 그대로 (앞뒤 빈칸 포함)
    assert desk.literal_keys("100%(주)a+b") == "100{%}{(}주{)}a{+}b" and kit_desktop.literal_keys("~{x}") == "{~}{{}x{}}"
    assert all(kit_desktop.parse_criteria(x) for x in c)  # a360kit이 받는 조건만 쓴다
    assert "id" not in desk.make_facts("Button", "확인", "1001", "Button")  # 숫자뿐인 ID는 이름으로 쓰지 않는다
    url = desk.win_url("ACC", "전표 입력 - 회계/1")
    assert desk.app_of(url) == "ACC" and desk.title_of(url) == "전표 입력 - 회계/1" and recording.screen_of(url) == "전표_입력_-_회계_1"
    els = desk.parse_controls_dump('   | child_window(title="저장", auto_id="btnSave", control_type="Button")\n'
                                   '   | child_window(title="", control_type="Pane")\n'
                                   '   | child_window(title="저장되었습니다", control_type="Text")')
    assert [e["label"] for e in els] == ["저장", "저장되었습니다"] and els[0]["uia"]["auto_id"] == "btnSave"
    # 실패 화면 파일에서 입력칸의 title은 그때 들어 있던 값(로그인 ID 등)이다. LLM에 가지 않게 버린다
    leak = desk.parse_controls_dump('   | child_window(title="kim", auto_id="txtUser", control_type="Edit")')
    assert leak[0]["label"] == "" and "kim" not in json.dumps(leak, ensure_ascii=False)


def test_clean_targets():
    t = clean_targets([{"kind": "web", "name": "", "url": "erp.example.internal/login"}, {"kind": "web"},
                       {"kind": "desktop", "name": "", "path": '"C:\\Apps\\Sap Gui\\saplogon.exe"'}])
    assert t == [{"kind": "web", "name": "erp", "url": "https://erp.example.internal/login"},
                 {"kind": "desktop", "name": "saplogon", "path": "C:\\Apps\\Sap Gui\\saplogon.exe"}]
    with pytest.raises(ValueError, match="겹칩니다"):
        clean_targets([{"kind": "web", "name": "A", "url": "http://a"}, {"kind": "desktop", "name": "a", "path": "x.exe"}])
    with pytest.raises(ValueError, match="영어"):
        clean_targets([{"kind": "web", "name": "회계", "url": "http://a"}])
    with pytest.raises(ValueError, match="하나 이상"):
        clean_targets([])


def _web(eng, name, fn):
    eng.call(lambda e: (fn(e.session.web.tabs[name]), e.session.web.pump(300)))


def test_record_two_sites_and_a_program(eng, sites, tmp_path, monkeypatch):
    """사이트 2개와 프로그램 1개를 오가며 녹화 -> 대상마다 변수, 셀렉터 이름, 계정이 나뉜 코드 -> 끝까지 실행."""
    shop, mall = sites
    eng.submit("start", {"name": "주문 전표", "mode": "record", "out": str(tmp_path / "task"), "targets": [
        {"kind": "web", "name": "SHOP", "url": shop + "/index.html"},
        {"kind": "desktop", "name": "ACC", "path": ACC_PATH},
        {"kind": "web", "name": "MALL", "url": mall + "/index.html"}]})
    st = eng.wait_idle()
    assert st["phase"] == "recording" and [t["name"] for t in st["targets"]] == ["SHOP", "ACC", "MALL"]

    def login(p):
        p.fill("#user-name", "standard_user"); p.fill("#password", "secret_sauce"); p.click("#login-button")
        p.wait_for_selector(".inventory_item")

    def u(*args):  # 프로그램에서 한 조작. 스튜디오가 바로 읽어 가게 한다 (실제로는 0.1초 안에 읽는다)
        eng.fake.user(*args)
        eng.call(lambda e: e.session.pump(60))

    _web(eng, "SHOP", login)                                                    # 사이트 1
    u("ACC", "fill", "txtUser", "kim"); u("ACC", "fill", "txtPw", "pw!"); u("ACC", "click", "btnLogin")  # 프로그램
    u("ACC", "select", "cboType", "지출"); u("ACC", "fill", "금액", "15000")
    eng.wait_idle()
    _web(eng, "MALL", login)                                                    # 사이트 2
    u("ACC", "click", "btnSave")                                                # 다시 프로그램
    eng.wait_idle()
    _web(eng, "SHOP", lambda p: p.select_option(".product_sort_container", "hilo"))  # 다시 사이트 1
    for _ in range(50):
        if len(eng.snapshot()["live"]) == 13:
            break
        threading.Event().wait(0.1)
    st = eng.snapshot()
    live = st["live"]
    assert len(live) == 13 and live[0].startswith("[SHOP] 입력") and live[4] == "[ACC] 입력: 비밀번호 <- (비밀번호)", live
    assert next(t["name"] for t in st["targets"] if t["active"]) == "SHOP"  # 마지막으로 만진 대상을 따라간다
    eng.submit("save")
    st = eng.wait_idle()
    task = tmp_path / "task"
    code = (task / "main.py").read_text(encoding="utf-8")
    assert "from a360kit import desktop, step, task, web" in code
    assert f"SHOP_URL = '{shop}/index.html'" in code and 'ACC_PATH = r"C:\\Program Files\\Acc\\acc.exe"' in code
    assert "page_shop = web.open(ctx, SHOP_URL, selectors=selectors)" in code
    assert "page_mall = page_shop.new_tab(MALL_URL)" in code
    assert "win = desktop.attach(ctx, path=ACC_PATH, selectors=selectors)" in code
    assert "win = desktop.attach(ctx, path=ACC_PATH, title_re='^전표\\\\ 입력\\\\ \\\\-\\\\ 회계$', launch=False, selectors=selectors)" in code
    assert "page_shop.fill('SHOP.index.user-name', ctx.secret('SHOP').user)" in code
    assert "page_mall.fill('MALL.index.password', ctx.secret('MALL').password)" in code
    assert "win.type('ACC.로그인_-_회계.txtPw', ctx.secret('ACC').password)" in code
    assert "win.front()" in code and "page_shop.bring_to_front()" in code
    assert "win.click('ACC.전표_입력_-_회계.btnSave', critical=True)" in code
    for v in ("pw!", "kim", "secret_sauce", "standard_user", "15000"):
        assert v not in code and v not in (task / "recording.json").read_text(encoding="utf-8")
    order = [m.start() for m in (re.search(p, code) for p in ("SHOP 열기", "ACC 프로그램 창 찾기", "MALL 열기")) if m]
    assert len(order) == 3 and order == sorted(order)  # 처음 쓰는 순서대로 연다
    sample = json.loads((task / "input.sample.json").read_text(encoding="utf-8"))
    assert sorted(sample["secrets"]) == ["ACC", "MALL", "SHOP"] and st["result"]["secrets"] == ["SHOP", "ACC", "MALL"]
    assert json.loads((task / "recording.json").read_text(encoding="utf-8"))["targets"][1]["path"] == ACC_PATH
    sel = json.loads((task / "selectors.json").read_text(encoding="utf-8"))
    assert {k.split(".")[0] for k in sel} == {"SHOP", "ACC", "MALL"}
    errs, _ = author.validate(code, set(sel), task, ["SHOP", "ACC", "MALL"])
    assert errs == []

    web_acct = {"user": "standard_user", "password": "secret_sauce"}
    secrets = {"SHOP": web_acct, "MALL": web_acct, "ACC": {"user": "kim", "password": "pw!"}}
    res, app, calls = _run_generated(task, monkeypatch, tmp_path, secrets)
    assert res["status"] == "success", res
    assert app.saved == [{"cboType": "지출", "금액": "15000"}] and app.fronted >= 1
    assert calls[0] == (ACC_PATH, None) and calls[1][1].startswith("^전표")
    assert sorted(k for k in res["steps"][-1]["screen"]) == ["web", "web2"]  # 탭 2개가 같은 브라우저에서 돌았다
    secrets["ACC"] = {"user": "kim", "password": "wrong"}
    res, _, _ = _run_generated(task, monkeypatch, tmp_path, secrets)
    assert res["status"] == "error" and "ACC" in res["error"]["step"]


class GuideLLM:
    label = "TEST용 LLM"

    def __init__(self):
        self.prompts = []

    def ask(self, system, prompt):
        self.prompts.append((system, prompt))

        def idx(name):
            return int(re.search(r'\[(\d+)\] \S+ "' + name + '"', prompt).group(1))

        if "실패한 단계:" in prompt:
            m = re.search(r'\[(\d+)\] [^\n]*"저장되었습니다"', prompt)
            code = self.code.replace("'ACC.x.none'", "'ACC.전표_입력_-_회계.done'")
            return json.dumps({"code": code, "notes": "저장 확인 요소를 고쳤습니다",
                               "new_selectors": {"ACC.전표_입력_-_회계.done": int(m.group(1))}}, ensure_ascii=False)
        if "지금 코드" in prompt:
            self.code = (prompt.split("```python\n")[1].split("```")[0]
                         .replace('    return {"status": "done"}', "    with step('저장 확인'):\n        win.expect(visible='ACC.x.none')\n"
                                                                   '    return {"status": "done"}'))
            return json.dumps({"code": self.code, "notes": "저장 확인을 넣었습니다"}, ensure_ascii=False)
        if '"Username"' in prompt:
            return json.dumps({"say": "쇼핑몰 로그인", "actions": [
                {"do": "fill", "el": idx("Username"), "value": "{{ask:아이디}}"},
                {"do": "fill", "el": idx("Password"), "value": "{{secret}}"},
                {"do": "click", "el": idx("Login")}, {"do": "expect", "text": "Products"}]})
        return json.dumps({"say": "로그인합니다", "actions": [
            {"do": "fill", "el": idx("아이디"), "value": "{{ask:아이디}}"},
            {"do": "fill", "el": idx("비밀번호"), "value": "{{secret}}"},
            {"do": "click", "el": idx("로그인")}, {"do": "expect", "text": "전표 입력"}]}, ensure_ascii=False)


def test_guide_switching_targets_then_draft_and_repair(eng, sites, tmp_path, monkeypatch):
    """말로 지시하기: 프로그램에서 시작 -> 작업 중에 사이트를 대상으로 더함 -> 대상을 바꿔 가며 단계 쌓기 -> LLM 초안, 고치기."""
    eng.submit("start", {"name": "전표 입력", "mode": "guide", "out": str(tmp_path / "task"),
                         "targets": [{"kind": "desktop", "name": "ACC", "path": ACC_PATH}]})
    st = eng.wait_idle()
    assert st["screen"] == {"url": "", "title": LOGIN, "target": "ACC"}
    eng.submit("instruct", {"text": "로그인해줘"})
    st = eng.wait_idle()
    assert st["phase"] == "planned" and [n["secret"] for n in st["plan"]["needs"]] == [False, True]
    system, prompt = eng.brain.prompts[0]
    assert "데스크톱 프로그램" in system and '"goto"' not in system and '입력칸 "비밀번호" (비밀번호)' in prompt
    eng.submit("run_plan", {"values": {"0": "kim", "1": "pw!"}})
    st = eng.wait_idle()
    assert st["phase"] == "executed" and st["screen"]["title"] == VOUCHER
    eng.submit("confirm", {"ok": True, "name": "회계 로그인"}); eng.wait_idle()

    # 작업 중에 사이트를 더한다 -> 그 사이트가 지금 대상이 된다
    eng.submit("add_target", {"kind": "web", "name": "SHOP", "url": sites[0] + "/index.html"})
    st = eng.wait_idle()
    assert [(t["name"], t["active"]) for t in st["targets"]] == [("ACC", False), ("SHOP", True)]
    assert st["screen"]["title"] == "Swag Labs"
    eng.submit("instruct", {"text": "로그인해줘"})
    st = eng.wait_idle()
    assert "웹 업무" in eng.brain.prompts[1][0]  # 지금 대상이 사이트면 웹 규칙으로 묻는다
    eng.submit("run_plan", {"values": {"0": "standard_user", "1": "secret_sauce"}}); eng.wait_idle()
    eng.submit("confirm", {"ok": True, "name": "쇼핑몰 로그인"}); eng.wait_idle()

    # 다시 프로그램으로 바꿔서
    eng.submit("use_target", {"name": "ACC"})
    st = eng.wait_idle()
    assert st["screen"]["title"] == VOUCHER
    eng.submit("elements")
    els = eng.wait_idle()["elements"]
    combo = next(e for e in els if "구분" in e["text"])
    eng.submit("direct", {"do": "select", "el": combo["idx"], "value": "지출"})
    eng.wait_idle(); eng.submit("run_plan", {}); eng.wait_idle()
    eng.submit("confirm", {"ok": False})  # 틀렸다고 하면 기록만 버린다 (프로그램 화면은 못 되돌림)
    st = eng.wait_idle()
    assert "직접 되돌려" in st["notes"][-1]["text"] and len(st["steps"]) == 2
    eng.submit("elements"); eng.wait_idle()
    for do, name, val in (("select", "구분", "수입"), ("fill", "금액", "700"), ("click", "저장", None)):
        el = next(e for e in eng.snapshot()["elements"] if name in e["text"])
        eng.submit("direct", {"do": do, "el": el["idx"], "value": val})
        eng.wait_idle(); eng.submit("run_plan", {}); eng.wait_idle()
        eng.submit("confirm", {"ok": True, "name": "전표 저장"}); eng.wait_idle()
    assert eng.fake.apps["ACC"].saved == [{"cboType": "수입", "금액": "700"}]
    st = eng.snapshot()
    assert [s["name"] for s in st["steps"]] == ["회계 로그인", "쇼핑몰 로그인", "전표 저장"]
    assert st["steps"][1]["actions"][0].startswith("[SHOP] 입력")
    eng.submit("save")
    st = eng.wait_idle()
    task = tmp_path / "task"
    code = st["result"]["files"]["main.py"]
    assert "win.expect(title='전표 입력')" in code and "page.expect(text='Products')" in code
    assert "page = web.open(ctx, SHOP_URL, selectors=selectors)" in code and "win.front()" in code
    assert "지출" not in json.dumps(st["result"]["files"], ensure_ascii=False) and "pw!" not in code

    # LLM 초안: 질문에 넣은 값이 없고, 웹 + 데스크톱 + 섞어 쓰는 규칙이 간다. 없는 셀렉터를 쓴 답은 막힌다
    eng.submit("draft", {"description": "저장한 뒤 '저장되었습니다'가 보이는지 확인한다"})
    st = eng.wait_idle()
    system, prompt = eng.brain.prompts[-2]
    assert "desktop.attach(ctx, path=" in system and "web.open" in system and "여러 대상을 오가는" in system
    for v in ("kim", "700", "pw!", "standard_user", "secret_sauce"):
        assert v not in prompt
    assert "- ACC: 데스크톱 프로그램, 처음 창 제목 '로그인 - 회계'" in prompt and "- SHOP: 사이트" in prompt
    assert "[ACC] 클릭" in prompt and "[SHOP] 클릭" in prompt
    assert any("ACC.x.none" in e for e in st["proposal"]["errors"])

    # TEST 실행이 실패했다고 치고(실패 화면 요소 파일), 고치기: 실패 화면에서 새 셀렉터를 만든다
    art = task / ".studio" / "artifacts"
    art.mkdir(parents=True, exist_ok=True)
    (art / "fail_x_controls.txt").write_text('   | child_window(title="kim", auto_id="txtUser", control_type="Edit")\n'
                                             '   | child_window(title="저장", auto_id="btnSave", control_type="Button")\n'
                                             '   | child_window(title="저장되었습니다", control_type="Text")', encoding="utf-8")
    (art / "fail_x.html").write_text("<html><title>Swag</title><body><button id='b1'>Checkout</button></body></html>", encoding="utf-8")
    eng.call(lambda e: setattr(e, "_last_test", {"status": "error", "steps": [{"name": "저장 확인", "status": "error"}],
                                                 "error": {"step": "저장 확인", "type": "LookupError", "message": "없음"}}))
    eng.submit("repair")
    st = eng.wait_idle()
    prompt = eng.brain.prompts[-1][1]
    assert "kim" not in prompt  # 실패 화면의 입력칸 값은 LLM에 가지 않는다
    assert "-- 사이트 화면" in prompt and "-- 프로그램 창" in prompt and '"Checkout"' in prompt  # 탭과 창의 실패 화면이 모두 간다
    assert st["proposal"]["errors"] == [] and st["proposal"]["new_selectors"] == ["ACC.전표_입력_-_회계.done"]
    eng.submit("apply_proposal"); eng.wait_idle()
    sel = json.loads((task / "selectors.json").read_text(encoding="utf-8"))
    assert json.loads(sel["ACC.전표_입력_-_회계.done"]["candidates"][0]["value"]) == {"title": "저장되었습니다", "control_type": "Text"}
    eng.submit("close"); eng.wait_idle()  # 스튜디오의 브라우저를 닫고, 만들어진 코드를 따로 돌린다
    res, app, _ = _run_generated(task, monkeypatch, tmp_path, {"ACC": {"user": "kim", "password": "pw!"},
                                                               "SHOP": {"user": "standard_user", "password": "secret_sauce"}})
    assert res["status"] == "success", res
    assert [s["name"] for s in res["steps"]][-1] == "저장 확인" and app.saved


def test_bad_targets_are_refused(eng, tmp_path):
    eng.submit("start", {"name": "x", "out": str(tmp_path / "t"), "mode": "record", "targets": [{"kind": "desktop"}]})
    st = eng.wait_idle()
    assert "대상을 하나 이상" in st["error"] and st["phase"] == "idle"
    eng.submit("start", {"name": "x", "out": str(tmp_path / "t"), "mode": "record",
                         "targets": [{"kind": "desktop", "name": "A", "path": "메모장"}]})
    st = eng.wait_idle()
    assert ".exe" in st["error"] and st["phase"] == "idle"


def test_uia_backend_says_windows_only():
    import os
    if os.name == "nt":
        pytest.skip("Windows에서는 실제 화면이 필요하다")
    with pytest.raises(RuntimeError, match="Windows"):
        desk.UiaBackend()


# ---- 앱 화면에서 ------------------------------------------------------------------------
pytest.importorskip("playwright")

from test_app import ui  # noqa: E402,F401

from a360studio.server import make_server  # noqa: E402


def test_targets_in_app(eng, ui, sites, tmp_path):  # noqa: F811
    srv, token = make_server(eng)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        page = ui
        page.goto(f"http://127.0.0.1:{srv.server_address[1]}/")
        page.fill("input[name=name]", "주문 전표")
        page.fill("input[name=system]", "SHOP")
        page.fill("input[name=url]", sites[0] + "/index.html")
        page.click("#btnAddDesk")
        row = page.locator("#targetRows .trow").nth(1)
        row.locator(".t-name").fill("ACC")
        row.locator(".t-where").fill(ACC_PATH)
        page.click("#btnAddWeb")
        assert page.locator("#targetRows .trow").count() == 3
        page.locator("#targetRows .trow").nth(2).locator(".t-del").click()  # 잘못 더한 줄은 뺀다
        page.fill("input[name=out]", str(tmp_path / "task"))
        page.screenshot(path=str(tmp_path / "11_targets_home.png"))
        page.click(".mode[data-mode=guide]")
        page.wait_for_selector("#panelGuide:not([hidden])")
        page.wait_for_function("document.querySelectorAll('#targetChips .chip').length === 2")
        assert "대상 2개" in page.inner_text("#projName")
        assert page.inner_text("#targetChips .chip.on").endswith("SHOP")
        # 대상을 프로그램으로 바꾸면 화면 요소가 프로그램 것으로 나온다
        page.click("#targetChips .chip[data-name=ACC]")
        page.wait_for_function("document.querySelector('#targetChips .chip.on').dataset.name === 'ACC'")
        page.wait_for_function(f"document.getElementById('scrTitle').textContent === '{LOGIN}'")
        page.click("#elBox > summary")
        page.click("#btnEls")
        page.wait_for_selector("#elList button[data-act=click]")
        assert "로그인" in page.inner_text("#elList")
        # 작업 중에 대상 더하기
        page.click("#btnAddTarget")
        page.select_option("#addTargetForm select[name=kind]", "web")
        page.fill("#addTargetForm input[name=name]", "MALL")
        page.fill("#addTargetForm input[name=where]", sites[1] + "/index.html")
        page.click("#addTargetForm button.primary")
        page.wait_for_function("document.querySelectorAll('#targetChips .chip').length === 3")
        page.wait_for_function("document.querySelector('#targetChips .chip.on').dataset.name === 'MALL'")
        page.wait_for_function("document.getElementById('scrTitle').textContent === 'Swag Labs'")
        page.screenshot(path=str(tmp_path / "12_targets_work.png"))
    finally:
        srv.shutdown()
