"""데스크톱 프로그램 지원 시험. 실제 Windows 화면 대신 가짜 프로그램(fake_desktop)을 쓴다.

여기서 확인하는 것: 녹화 이벤트 -> 코드와 셀렉터, 말로 지시하기, LLM 초안/고치기 질문, 만들어진 코드가
a360kit.desktop을 통해 끝까지 도는 것. 실제 UI Automation 조작(UiaBackend)은 사내 Windows PC에서만 확인할 수 있다.
"""
import json
import threading

import pytest

from a360kit import desktop as kit_desktop
from a360kit.runner import execute

from a360studio import author, desk, recording
from a360studio.engine import Engine

from fake_desktop import LOGIN, VOUCHER, FakeApp, FakeDesktop, FakeSpec


@pytest.fixture
def eng(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    fake = FakeDesktop()
    e = Engine(desktop_factory=lambda w, s: fake, brain_factory=lambda: GuideLLM())
    e.fake = fake
    yield e
    e.stop()


def _start(e, tmp_path, mode):
    e.submit("start", {"name": "전표 입력", "target": "desktop", "window": "회계", "system": "ACC",
                       "out": str(tmp_path / "task"), "mode": mode})
    return e.wait_idle()


def _run_generated(task, monkeypatch, tmp_path, secrets=None, inputs=None):
    """만들어진 main.py를 a360kit 실행기로 돌린다. desktop.attach만 가짜 프로그램에 붙게 바꾼다."""
    app = FakeApp()

    def attach(ctx, *, title_re=None, start=None, selectors=None, **kw):
        spec = FakeSpec(app, title_re)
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
    return json.loads(out.read_text(encoding="utf-8")), app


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
    n = desk.make_facts("Button", "확인", "1001", "Button")
    assert "id" not in n  # 숫자뿐인 ID는 이름으로 쓰지 않는다 (후보에는 들어감)
    assert recording.screen_of("win://전표 입력 - 회계") == "전표_입력_-_회계" and recording.system_slug(None, "win://x") == "APP"
    els = desk.parse_controls_dump('   | child_window(title="저장", auto_id="btnSave", control_type="Button")\n'
                                   '   | child_window(title="", control_type="Pane")\n'
                                   '   | child_window(title="저장되었습니다", control_type="Text")')
    assert [e["label"] for e in els] == ["저장", "저장되었습니다"] and els[0]["uia"]["auto_id"] == "btnSave"
    # 실패 화면 파일에서 입력칸의 title은 그때 들어 있던 값(로그인 ID 등)이다. LLM에 가지 않게 버린다
    leak = desk.parse_controls_dump('   | child_window(title="kim", auto_id="txtUser", control_type="Edit")')
    assert leak[0]["label"] == "" and "title" not in leak[0]["uia"] and "kim" not in json.dumps(leak, ensure_ascii=False)


def test_record_desktop_to_code_and_run(eng, tmp_path, monkeypatch):
    st = _start(eng, tmp_path, "record")
    assert st["phase"] == "recording" and st["project"]["target"] == "desktop" and st["screen"]["title"] == LOGIN
    u = eng.fake.user
    u("fill", "txtUser", "kim"); u("fill", "txtPw", "pw!"); u("click", "btnLogin")
    u("select", "cboType", "지출"); u("fill", "금액", "15000"); u("click", "btnSave")
    for _ in range(50):
        if len(eng.snapshot()["live"]) == 6:
            break
        threading.Event().wait(0.1)
    live = eng.snapshot()["live"]
    assert live[1] == "입력: 비밀번호 <- (비밀번호)" and live[2].startswith("클릭: 로그인 -> 다음 화면"), live
    eng.submit("save")
    st = eng.wait_idle()
    task = tmp_path / "task"
    code = (task / "main.py").read_text(encoding="utf-8")
    assert "from a360kit import desktop, step, task" in code and "WINDOW_TITLE_RE = '.*회계.*'" in code
    assert "win.type('ACC.로그인_-_회계.txtUser', ctx.secret('ACC').user)" in code
    assert "win.type('ACC.로그인_-_회계.txtPw', ctx.secret('ACC').password)" in code
    assert "win = desktop.attach(ctx, title_re='^전표\\\\ 입력\\\\ \\\\-\\\\ 회계$', selectors=selectors)" in code
    assert "win.locate('ACC.전표_입력_-_회계.cboType').select(inputs['cboType'])" in code
    assert "win.click('ACC.전표_입력_-_회계.btnSave', critical=True)" in code
    assert "pw!" not in code and "kim" not in code and "web.open" not in code
    sel = json.loads((task / "selectors.json").read_text(encoding="utf-8"))
    assert json.loads(sel["ACC.전표_입력_-_회계.금액"]["candidates"][0]["value"]) == {"class_name": "Edit", "control_type": "Edit", "found_index": 0}
    rec = (task / "recording.json").read_text(encoding="utf-8")
    assert "pw!" not in rec and "kim" not in rec and json.loads(rec)["desktop"]["window"] == "회계"
    assert st["result"]["secrets"] == ["ACC"] and any("title_re" in t for t in st["result"]["todos"])
    errs, _ = author.validate(code, set(sel), task, "ACC")
    assert errs == []

    # 만들어진 코드를 a360kit 실행기로 돌린다 (가짜 프로그램)
    res, app = _run_generated(task, monkeypatch, tmp_path, {"ACC": {"user": "kim", "password": "pw!"}})
    assert res["status"] == "success", res
    assert app.saved == [{"cboType": "지출", "금액": "15000"}]
    res, _ = _run_generated(task, monkeypatch, tmp_path, {"ACC": {"user": "kim", "password": "wrong"}})
    assert res["status"] == "error" and res["error"]["step"].startswith("1.")


class GuideLLM:
    label = "시험용 LLM"

    def __init__(self):
        self.prompts = []

    def ask(self, system, prompt):
        import re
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
        return json.dumps({"say": "로그인합니다", "actions": [
            {"do": "fill", "el": idx("아이디"), "value": "{{ask:아이디}}"},
            {"do": "fill", "el": idx("비밀번호"), "value": "{{secret}}"},
            {"do": "click", "el": idx("로그인")}, {"do": "expect", "text": "전표 입력"}]}, ensure_ascii=False)


def test_guide_desktop_then_draft_and_repair(eng, tmp_path, monkeypatch):
    _start(eng, tmp_path, "guide")
    eng.submit("instruct", {"text": "로그인해줘"})
    st = eng.wait_idle()
    assert st["phase"] == "planned" and [n["secret"] for n in st["plan"]["needs"]] == [False, True]
    system, prompt = eng.brain.prompts[0]
    assert "데스크톱 프로그램" in system and '"goto"' not in system and '입력칸 "비밀번호" (비밀번호)' in prompt
    eng.submit("run_plan", {"values": {"0": "kim", "1": "pw!"}})
    st = eng.wait_idle()
    assert st["phase"] == "executed" and st["screen"]["title"] == VOUCHER
    eng.submit("confirm", {"ok": True, "name": "로그인"})
    eng.wait_idle()

    eng.submit("elements")
    els = eng.wait_idle()["elements"]
    combo = next(e for e in els if "구분" in e["text"])
    eng.submit("direct", {"do": "select", "el": combo["idx"], "value": "지출"})
    eng.wait_idle(); eng.submit("run_plan", {}); eng.wait_idle()
    eng.submit("confirm", {"ok": False})  # 틀렸다고 하면 기록만 버린다 (프로그램 화면은 못 되돌림)
    st = eng.wait_idle()
    assert "직접 되돌려" in st["notes"][-1]["text"] and len(st["steps"]) == 1
    eng.submit("elements"); eng.wait_idle()
    for do, name, val in (("select", "구분", "수입"), ("fill", "금액", "700"), ("click", "저장", None)):
        el = next(e for e in eng.snapshot()["elements"] if name in e["text"])
        eng.submit("direct", {"do": do, "el": el["idx"], "value": val})
        eng.wait_idle(); eng.submit("run_plan", {}); eng.wait_idle()
        eng.submit("confirm", {"ok": True, "name": "전표 저장"}); eng.wait_idle()
    assert eng.fake.app.saved == [{"cboType": "수입", "금액": "700"}]
    eng.submit("save")
    st = eng.wait_idle()
    task = tmp_path / "task"
    code = st["result"]["files"]["main.py"]
    assert "win.expect(title='전표 입력')" in code and "지출" not in json.dumps(st["result"]["files"])
    assert code.count("win.click(") == 2 and "pw!" not in code

    # LLM 초안: 질문에 넣은 값이 없고, 데스크톱 규칙이 간다. 없는 셀렉터를 쓴 답은 막힌다
    eng.submit("draft", {"description": "저장한 뒤 '저장되었습니다'가 보이는지 확인한다"})
    st = eng.wait_idle()
    system, prompt = eng.brain.prompts[1]
    assert "desktop.attach" in system and "web.open(ctx" not in system
    assert "kim" not in prompt and "700" not in prompt and "pw!" not in prompt and "처음 창 제목 '로그인 - 회계'" in prompt
    assert any("ACC.x.none" in e for e in st["proposal"]["errors"])

    # 시험 실행이 실패했다고 치고(실패 화면 요소 파일), 고치기: 실패 화면에서 새 셀렉터를 만든다
    art = task / ".studio" / "artifacts"
    art.mkdir(parents=True, exist_ok=True)
    (art / "fail_x_controls.txt").write_text('   | child_window(title="kim", auto_id="txtUser", control_type="Edit")\n'
                                             '   | child_window(title="저장", auto_id="btnSave", control_type="Button")\n'
                                             '   | child_window(title="저장되었습니다", control_type="Text")', encoding="utf-8")
    eng.call(lambda e: setattr(e, "_last_test", {"status": "error", "steps": [{"name": "저장 확인", "status": "error"}],
                                                 "error": {"step": "저장 확인", "type": "LookupError", "message": "없음"}}))
    eng.submit("repair")
    st = eng.wait_idle()
    assert "kim" not in eng.brain.prompts[-1][1]  # 실패 화면의 입력칸 값은 LLM에 가지 않는다
    assert st["proposal"]["errors"] == [] and st["proposal"]["new_selectors"] == ["ACC.전표_입력_-_회계.done"]
    eng.submit("apply_proposal")
    eng.wait_idle()
    sel = json.loads((task / "selectors.json").read_text(encoding="utf-8"))
    assert json.loads(sel["ACC.전표_입력_-_회계.done"]["candidates"][0]["value"]) == {"title": "저장되었습니다", "control_type": "Text"}
    res, app = _run_generated(task, monkeypatch, tmp_path, {"ACC": {"user": "kim", "password": "pw!"}})
    assert res["status"] == "success", res
    assert [s["name"] for s in res["steps"]][-1] == "저장 확인" and app.saved


def test_desktop_needs_window_or_start(eng, tmp_path):
    eng.submit("start", {"name": "x", "target": "desktop", "out": str(tmp_path / "t"), "mode": "record"})
    st = eng.wait_idle()
    assert "창 제목" in st["error"] and st["phase"] == "idle"


def test_uia_backend_says_windows_only():
    import os
    if os.name == "nt":
        pytest.skip("Windows에서는 실제 화면이 필요하다")
    with pytest.raises(RuntimeError, match="Windows"):
        desk.UiaBackend("메모장")


# ---- 앱 화면에서 ------------------------------------------------------------------------
pytest.importorskip("playwright")

from test_app import ui  # noqa: E402,F401

from a360studio.server import make_server  # noqa: E402


def test_desktop_in_app(eng, ui, tmp_path):  # noqa: F811
    srv, token = make_server(eng)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        page = ui
        page.goto(f"http://127.0.0.1:{srv.server_address[1]}/")
        assert page.locator("#fldDesk").is_hidden()
        page.click("#targetSeg label:has(input[value=desktop])")
        assert page.locator("#fldUrl").is_hidden() and page.locator("#fldDesk").is_visible()
        page.fill("input[name=name]", "전표 입력")
        page.fill("input[name=window]", "회계")
        page.fill("input[name=system]", "ACC")
        page.fill("input[name=out]", str(tmp_path / "task"))
        page.click(".mode[data-mode=record]")  # 시작 주소 없이도 시작된다
        page.wait_for_selector("#panelRecord:not([hidden])")
        assert "연결한 프로그램 창" in page.inner_text("#panelRecord") and "데스크톱" in page.inner_text("#projName")
        eng.wait_idle()
        u = eng.fake.user
        u("fill", "txtUser", "kim"); u("fill", "txtPw", "pw!"); u("click", "btnLogin"); u("click", "btnSave")
        page.wait_for_function("document.querySelectorAll('#stepList > li').length === 4")
        assert page.inner_text("#scrTitle") == VOUCHER
        page.screenshot(path=str(tmp_path / "11_desktop_record.png"))
        page.click("#btnRecDone")
        page.wait_for_selector("#viewResult:not([hidden])")
        assert "desktop.attach(ctx, title_re=WINDOW_TITLE_RE" in page.inner_text("#fileView")
        assert "프로그램을 처음 화면으로" in page.inner_text("#testHint")
        page.screenshot(path=str(tmp_path / "12_desktop_result.png"))
    finally:
        srv.shutdown()
