"""a360studio TEST. 앞부분은 브라우저 없이, 뒷부분은 로컬 모의 쇼핑몰에서 실제 브라우저로 녹화 -> 생성 -> 실행까지 본다.

브라우저: A360KIT_BROWSER_EXECUTABLE 또는 A360KIT_BROWSER_CHANNEL(msedge/chrome)로 지정할 수 있다.
"""
import functools
import http.server
import json
import os
import re
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from a360studio import codegen, guide, recording

HERE = Path(__file__).parent
SHOP = HERE.parents[1] / "converter" / "tests" / "fixtures" / "mockshop"


def _el(**kw):
    base = {"tag": "input", "type": "", "role": "textbox", "label": "", "text": "", "placeholder": "", "name": "",
            "id": "", "css": "", "xpath": "/html/body/x", "input_type": "text"}
    base.update(kw)
    return base


def test_build_rules():
    u = "https://erp.example.internal/login.do"
    ev = [
        {"kind": "nav", "url": u, "t": 0},
        {"kind": "click", "el": _el(id="uid", css="#uid"), "url": u, "t": 10},  # 입력칸 클릭은 무시
        {"kind": "input", "el": _el(id="uid", css="#uid"), "value": "h", "url": u, "t": 11},
        {"kind": "input", "el": _el(id="uid", css="#uid"), "value": "hong", "url": u, "t": 12},  # 합쳐짐
        {"kind": "input", "el": _el(id="pw", css="#pw", type="password", input_type="password"), "secret": True,
         "value": None, "url": u, "t": 13},
        {"kind": "click", "el": _el(tag="button", role="button", text="로그인", css="#go", input_type=""), "url": u, "t": 20},
        {"kind": "nav", "url": "https://erp.example.internal/main.do", "t": 900},
        {"kind": "click", "el": _el(tag="button", role="button", text="결재 상신", css="#ok", input_type=""),
         "url": "https://erp.example.internal/main.do", "t": 2000},
    ]
    b = recording.build(ev, "ERP")
    acts = b.actions
    assert [a["do"] for a in acts] == ["fill", "fill", "click", "click"]
    assert acts[0]["secret"] == "user" and acts[1]["secret"] == "password"
    assert acts[2]["url_after"].endswith("/main.do") and acts[2]["critical"] is False
    assert acts[3]["critical"] is True
    assert set(b.selectors) == {"ERP.login.uid", "ERP.login.pw", "ERP.login.로그인", "ERP.main.결재_상신"}  # 한글 키도 저장소 형식에 맞음
    assert b.selectors["ERP.login.uid"]["candidates"][0] == {"type": "css", "value": "#uid"}
    src, inputs, _ = codegen.render(b, mode="record", task_name="t")
    assert "ctx.secret('ERP').password" in src and "hong" not in src and inputs == {}
    assert "page.expect(url='/main.do')" in src and "critical=True" in src
    compile(src, "main.py", "exec")


def test_parse_answer_and_direct():
    a = guide.parse_answer('설명입니다\n```json\n{"say": "ok", "actions": [{"do": "click", "el": 3}]}\n```')
    assert a["actions"] == [{"do": "click", "el": 3}]
    with pytest.raises(ValueError):
        guide.parse_answer('{"actions": [{"do": "click"}]}')
    with pytest.raises(ValueError):
        guide.parse_answer('{"actions": [{"do": "delete_all", "el": 1}]}')
    assert guide.parse_direct("입력 5 홍 길동") == [{"do": "fill", "el": 5, "value": "홍 길동"}]
    assert guide.parse_direct("비번 6") == [{"do": "fill", "el": 6, "value": "{{secret}}"}]
    assert guide.parse_direct("확인 조회 결과") == [{"do": "expect", "text": "조회 결과"}]
    assert guide.parse_direct("로그인 해줘") is None
    assert guide.parse_direct("클릭 abc") == []


# ---- 실제 브라우저 ---------------------------------------------------------------
pw = pytest.importorskip("playwright")


@pytest.fixture(scope="module")
def shop_url():
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(SHOP))
    handler.log_message = lambda *a, **k: None
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


@pytest.fixture
def session(shop_url, monkeypatch):
    monkeypatch.setenv("A360KIT_HEADLESS", "1")
    from a360studio.browser import Session

    s = Session(shop_url + "/index.html", headless=True)
    yield s
    s.close()


def _run_task(task: Path, user="standard_user", password="secret_sauce"):
    sample = json.loads((task / "input.sample.json").read_text(encoding="utf-8"))
    sample["secrets"] = {k: {"user": user, "password": password} for k in sample.get("secrets", {})}
    sample["artifacts_dir"] = str(task / "artifacts")
    (task / "in.json").write_text(json.dumps(sample), encoding="utf-8")
    env = dict(os.environ, A360KIT_HEADLESS="1")
    subprocess.run([sys.executable, "-m", "a360kit.runner", "--script", str(task / "main.py"),
                    "--input", str(task / "in.json"), "--output", str(task / "out.json")], env=env, timeout=120)
    return json.loads((task / "out.json").read_text(encoding="utf-8"))


def _regulation(task: Path):
    pytest.importorskip("yaml")
    policy = task / "regulation" / "policy.yaml"
    r = subprocess.run([sys.executable, str(task / "regulation" / "check.py"), "--policy", str(policy), "--root", str(task)],
                       capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr


def test_record_then_run(session, tmp_path):
    p = session.page
    p.click("#user-name")
    p.fill("#user-name", "standard_user")
    p.fill("#password", "secret_sauce")
    p.click("#login-button")
    session.settle()
    p.wait_for_selector(".inventory_item")
    p.select_option(".product_sort_container", "hilo")
    p.click("text=Add to cart >> nth=0")
    p.click(".shopping_cart_link")
    session.settle()
    events = list(session.events)
    b = recording.build(events, "SHOP")
    task = tmp_path / "shop_task"
    res = codegen.write_task(b, task, mode="record", events=events)
    src = (task / "main.py").read_text(encoding="utf-8")
    assert "secret_sauce" not in src and "standard_user" not in src
    assert "secret_sauce" not in (task / "recording.json").read_text(encoding="utf-8")
    assert "standard_user" not in (task / "recording.json").read_text(encoding="utf-8")
    assert res["inputs"] == ["product_sort_container"]
    assert json.loads((task / "input.sample.json").read_text(encoding="utf-8"))["inputs"] == {
        "product_sort_container": "Price (high to low)"}
    assert (task / "regulation" / "check.py").exists()  # 과제 템플릿이 함께 복사됨
    out = _run_task(task)
    assert out["status"] == "success", out.get("error")
    assert [s["status"] for s in out["steps"]] == ["success"] * 3
    # 비밀번호가 틀리면 로그인 뒤 화면 확인(page.expect)에서 바로 멈춘다
    bad = _run_task(task, password="wrong")
    assert bad["status"] == "error" and bad["error"]["type"] == "ScreenMismatchError"
    code, text = _regulation(task)
    assert code == 0, text
    # PyRunner "Python 파일 실행" 액션과 같은 방식(표준 입력 JSON, A360PY_OUT 결과 파일)으로 실행
    sample = json.loads((task / "input.sample.json").read_text(encoding="utf-8"))
    payload = {"inputs": sample["inputs"], "secrets": {"SHOP": {"user": "standard_user", "password": "secret_sauce"}}}
    res_file = tmp_path / "pyrunner_out.json"
    subprocess.run([sys.executable, str(task / "pyrunner_run.py")], input=json.dumps(payload), text=True, timeout=120,
                   env=dict(os.environ, A360KIT_HEADLESS="1", A360PY_OUT=str(res_file)), check=True)
    res = json.loads(res_file.read_text(encoding="utf-8"))
    assert res["status"] == "success" and res["steps_done"].count(":success") == 3


class FakeLLM:
    """화면 요소 목록에서 이름으로 번호를 찾아 답하는 가짜 LLM."""

    def __init__(self):
        self.prompts = []

    @staticmethod
    def idx(prompt, kind, name):
        m = re.search(r"\[(\d+)\] " + kind + r' "' + re.escape(name) + '"', prompt)
        assert m, f"{kind} {name} not in prompt"
        return int(m.group(1))

    def ask(self, system, prompt):
        self.prompts.append(prompt)
        if "로그인" in prompt.split("사람의 지시:")[-1]:
            return json.dumps({"say": "로그인합니다", "actions": [
                {"do": "fill", "el": self.idx(prompt, "입력칸", "Username"), "value": "{{ask:아이디}}"},
                {"do": "fill", "el": self.idx(prompt, "입력칸", "Password"), "value": "{{secret}}"},
                {"do": "click", "el": self.idx(prompt, "버튼", "Login")},
                {"do": "expect", "text": "Products"}]}, ensure_ascii=False)
        if "정렬" in prompt.split("사람의 지시:")[-1]:
            return json.dumps({"say": "정렬", "actions": [
                {"do": "select", "el": self.idx(prompt, "선택상자", r"Name (A to Z)Name (Z to A) Price (low to high)Price (high to low)"[:60]),
                 "value": "{{ask:정렬 기준}}"}]})
        return json.dumps({"say": "담기", "actions": [{"do": "click", "el": self.idx(prompt, "버튼", "Add to cart")}]})


def test_guide_step_by_step(session, tmp_path):
    from a360studio.guide import Guide, ScriptedConsole

    session.settle()
    llm = FakeLLM()
    answers = [
        "로그인해줘", "", "standard_user", "secret_sauce", "",   # 지시, 실행 승인, 아이디, 비밀번호, 단계 맞음
        "가격 높은순 정렬", "", "Price (high to low)", "",         # 지시, 실행 승인, 값, 단계 맞음
        "첫 상품 담아", "", "n",                                   # 실행했지만 틀렸다고 함 -> 버리고 되돌리기
        "확인 Products", "",                                     # 직접 명령: 화면 글자 확인 단계
        "끝",
    ]
    con = ScriptedConsole(session, answers)
    task = tmp_path / "guided"
    g = Guide(session, llm, con, task, system="SHOP")
    g.loop()
    assert [s["name"] for s in g.steps] == ["로그인해줘", "가격 높은순 정렬", "확인 Products"]
    assert session.page.url.endswith("/inventory.html")  # 틀린 단계 뒤 화면이 되돌아옴
    assert "secret_sauce" not in "\n".join(llm.prompts)  # 비밀 값은 LLM에 가지 않는다
    src = (task / "main.py").read_text(encoding="utf-8")
    assert "with step('1. 로그인해줘')" in src and "Add_to_cart" not in src
    assert "page.expect(text='Products')" in src
    out = _run_task(task)
    assert out["status"] == "success", out.get("error")
    assert len(out["steps"]) == 4
